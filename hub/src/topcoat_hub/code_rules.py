"""Three code rules after Holzmann's "Power of Ten" (NASA/JPL), checked from the text alone.

Decided 2026-12-16: the rules that a tool can check and that matched the faults
of the last weeks, translated to Python:

- ``long-function`` (rule 4): a function has at most :data:`MAX_LINES` lines, docstring not counted.
  A function longer than that is hard to read as a unit, for a person and even more for a local
  model that sees it through a 16k window.
- ``open-loop`` (rule 2): ``while True`` says on its own line, in a comment, what ends it (a count,
  a deadline, the end of a stream). Unbounded waits on a model, node or network hung runs before.
- ``broad-except`` (rule 7): ``except Exception`` (or a bare ``except``) re-raises, logs, or says
  on its own line, in a comment, why swallowing is right. Several bugs were a failure reported as
  an empty result ("failed: ok" #984, a failed reader as "nothing found").

Applied two ways: :func:`new_problems` compares a fix draft with the file before it (only what
the draft added counts, :mod:`topcoat_hub.fix_steps`), and ``scripts/code_rules_baseline.py`` holds
the hub's own code to a baseline (existing findings stay listed, new ones fail ``make lint``).

Pure functions on texts; no I/O."""

from __future__ import annotations

import ast
import io
import tokenize
from collections import Counter
from dataclasses import dataclass

from topcoat_hub.code_symbols import parse_python

MAX_LINES = 60
# a listed long function may grow by this many lines before it counts again: a fix may add a few
# lines, a new feature belongs in a function of its own
GROWTH = 20
LOG_METHODS = frozenset({"exception", "error", "warning", "info", "debug", "critical", "log"})
BROAD = frozenset({"Exception", "BaseException"})


@dataclass(frozen=True)
class Problem:
    path: str
    line: int
    rule: str  # long-function | open-loop | broad-except
    where: str  # qualified name of the function (or "<module>"), stable when lines move
    length: int = 0  # long-function: the function's lines

    def key(self) -> str:
        return f"{self.path}: {self.rule} {self.where}"

    def message(self) -> str:
        if self.rule == "long-function":
            return (
                f"{self.path}:{self.line}: function {self.where} has {self.length} lines "
                f"(at most {MAX_LINES}): move a part into a function of its own"
            )
        if self.rule == "open-loop":
            return (
                f"{self.path}:{self.line}: 'while True' in {self.where} without a comment on its "
                "line that says what ends it (count, deadline, end of stream)"
            )
        return (
            f"{self.path}:{self.line}: broad 'except' in {self.where} neither re-raises nor "
            "logs, and no comment on its line says why swallowing is right"
        )


def _comment_lines(text: str) -> set[int]:
    lines: set[int] = set()
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == tokenize.COMMENT:
                lines.add(tok.start[0])
    except (tokenize.TokenError, IndentationError, SyntaxError):
        pass
    return lines


def _length(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    end = fn.end_lineno or fn.lineno
    total = end - fn.lineno + 1
    first = fn.body[0] if fn.body else None
    if (
        isinstance(first, ast.Expr)
        and isinstance(first.value, ast.Constant)
        and isinstance(first.value.value, str)
    ):
        total -= (first.end_lineno or first.lineno) - first.lineno + 1
    return total


def _is_broad(handler: ast.ExceptHandler) -> bool:
    kind = handler.type
    if kind is None:
        return True
    names = kind.elts if isinstance(kind, ast.Tuple) else [kind]
    return any(isinstance(n, ast.Name) and n.id in BROAD for n in names)


def _handles(handler: ast.ExceptHandler) -> bool:
    """The handler re-raises or logs (``log.warning(...)``, ``logger.exception(...)``)."""
    for node in ast.walk(handler):
        if isinstance(node, ast.Raise):
            return True
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in LOG_METHODS
            and "log" in ast.unparse(node.func.value).lower()
        ):
            return True
    return False


def _is_open_loop(node: ast.While) -> bool:
    return isinstance(node.test, ast.Constant) and bool(node.test.value) is True


class _Walker(ast.NodeVisitor):
    def __init__(self, path: str, comments: set[int]) -> None:
        self.path = path
        self.comments = comments
        self.stack: list[str] = []
        self.found: list[Problem] = []

    def _where(self) -> str:
        return ".".join(self.stack) or "<module>"

    def _scope(self, node: ast.AST, name: str) -> None:
        self.stack.append(name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._scope(node, node.name)

    def _function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        length = _length(node)
        if length > MAX_LINES:
            where = ".".join([*self.stack, node.name])
            self.found.append(Problem(self.path, node.lineno, "long-function", where, length))
        self._scope(node, node.name)

    visit_FunctionDef = _function
    visit_AsyncFunctionDef = _function

    def visit_While(self, node: ast.While) -> None:
        if _is_open_loop(node) and node.lineno not in self.comments:
            self.found.append(Problem(self.path, node.lineno, "open-loop", self._where()))
        self.generic_visit(node)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if _is_broad(node) and node.lineno not in self.comments and not _handles(node):
            self.found.append(Problem(self.path, node.lineno, "broad-except", self._where()))
        self.generic_visit(node)


def problems(path: str, text: str) -> list[Problem]:
    """All findings of the three rules in one Python file; none for other files or broken syntax."""
    if not path.endswith(".py"):
        return []
    try:
        tree = parse_python(text)
    except SyntaxError:
        return []
    walker = _Walker(path, _comment_lines(text))
    walker.visit(tree)
    return walker.found


def over(found: list[Problem], allowed: Counter[str], lengths: dict[str, int]) -> list[Problem]:
    """The findings beyond what ``allowed`` lists (key -> count). A long function that is listed
    with its length counts again when it grew by more than :data:`GROWTH` lines."""
    seen: Counter[str] = Counter()
    out: list[Problem] = []
    for p in found:
        k = p.key()
        seen[k] += 1
        if seen[k] > allowed.get(k, 0) or (
            p.rule == "long-function" and p.length > lengths.get(k, p.length) + GROWTH
        ):
            out.append(p)
    return out


def new_problems(path: str, text: str, before: str | None) -> list[str]:
    """Findings that a draft added to ``path`` (``before`` is the file as it was; None for a new
    file), as ``path:line: message`` lines like the other draft checks."""
    old = problems(path, before) if before else []
    allowed = Counter(p.key() for p in old)
    lengths = {p.key(): p.length for p in old if p.rule == "long-function"}
    return [p.message() for p in over(problems(path, text), allowed, lengths)]
