"""Names a file of a fix draft defines twice, found from its text alone, before any test run.

Live 2026-12-27: one answer held two edit blocks, each with its own whole ``tesseract()``; both
fitted, and no repair could name one of the two any more. A finding names both places, so the step
or the repair can take one of them out.

Python: a function or class defined again in the same body before anything used the first one
(ruff F811, and mypy's no-redef for a private name: the workshop's gate refuses both). TypeScript
and Go: a name of the top level, which the compiler refuses. No model, no network."""

from __future__ import annotations

import ast

from topcoat_hub import code_symbols

_WEB = (".ts", ".tsx", ".js", ".jsx", ".mjs")
# the words that define a name a web file may hold only once (interfaces and enums merge)
_DEFINES_ONCE = ("function", "function*", "class", "const", "let", "var", "type")
_GO_MANY = ("init", "_")  # what a Go file may define as often as it likes

# (kind, name) -> the 1-based lines of its definitions; a name of another kind is another name
Places = dict[tuple[str, str], list[int]]


def doubled_definitions(path: str, text: str, before: str | None = None) -> list[str]:
    """The names ``text`` defines more than once, each with its places. ``before``: the text the
    draft started from; what it had doubled already is not the draft's."""
    had = {key: len(lines) for key, lines in _places(path, before or "").items()}
    file = path.rsplit("/", 1)[-1]
    out: list[str] = []
    for key, lines in _places(path, text).items():
        if len(lines) <= max(had.get(key, 0), 1):
            continue
        others = " and ".join(f"{file}:{n}" for n in lines[:-1])
        out.append(
            f"{path}:{lines[-1]}: {key[1]} is defined {len(lines)} times, also at {others}; "
            "keep one definition of it and take the rest out"
        )
    return out


def _places(path: str, text: str) -> Places:
    if path.endswith(".py"):
        return _python(text)
    if path.endswith(_WEB):
        return _web(path, text)
    if path.endswith(".go"):
        return _go(path, text)
    return {}


def _python(text: str) -> Places:
    out: Places = {}
    try:
        tree = code_symbols.parse_python(text)
    except (SyntaxError, ValueError):
        return out  # told by draft_checks.syntax_problems

    def body(statements: list[ast.stmt], prefix: str) -> None:
        unused: dict[str, int] = {}  # a name defined and not used since -> its line
        for node in statements:
            for name in _names_now(node):  # also "@p.setter", which goes on with the first p
                unused.pop(name, None)
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                continue
            if node.name in unused:
                places = out.setdefault(("", prefix + node.name), [])
                if unused[node.name] not in places:  # a third one names the second again
                    places.append(unused[node.name])
                places.append(node.lineno)
            again = node.name == "_" or any(
                _last_name(d) == "overload" for d in node.decorator_list
            )
            if not again:
                unused[node.name] = node.lineno
            if isinstance(node, ast.ClassDef):
                body(node.body, f"{prefix}{node.name}.")

    body(tree.body, "")
    return out


def _last_name(node: ast.expr) -> str:
    return node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", "")


def _names_now(node: ast.AST) -> set[str]:
    """The names a statement reads or sets when it runs: not those in the body of a function,
    which runs later and sees the last definition."""
    found: set[str] = set()
    todo = [node]
    while todo:
        at = todo.pop()
        if isinstance(at, ast.Name):
            found.add(at.id)
        inner: list[ast.AST] = list(ast.iter_child_nodes(at))
        if isinstance(at, ast.FunctionDef | ast.AsyncFunctionDef):
            inner = [*at.decorator_list, at.args, *([at.returns] if at.returns else [])]
        todo += inner
    return found


def _web(path: str, text: str) -> Places:
    """What TypeScript allows twice is not counted: the signatures of an overload, a type beside
    a value of the same name, and interfaces, which merge."""
    lines = text.splitlines()
    out: Places = {}
    for s in code_symbols.symbols(path, text):
        # a symbol starts at its doc comment: its definition is the first line that is one,
        # whatever that line defines (a misread end may take in the definitions below)
        at, head = next(
            (
                (n, m)
                for n, ln in enumerate(lines[s.start : s.end], s.start + 1)
                if (m := code_symbols.TS_DECL.match(ln))
            ),
            (0, None),
        )
        if s.kind == code_symbols.IMPORTS or "." in s.name or head is None:
            continue
        # what stands further in is local to its block (two tests of one file may each have
        # their own ``view``), or a name of an import list
        indent, word = head[1], head[2]
        if indent or word not in _DEFINES_ONCE or s.name == "enum":  # "const enum X"
            continue
        last = lines[s.end - 1].split("//", 1)[0].rstrip()
        if word.startswith("function") and last.endswith(";"):
            continue  # an overload's signature: no body
        out.setdefault(("type" if word == "type" else "", s.name), []).append(at)
    return out


def _go(path: str, text: str) -> Places:
    out: Places = {}
    lines = text.splitlines()
    for s in code_symbols.symbols(path, text):
        # a comment above belongs to the symbol; a name inside "var (" may be a misread line
        own = enumerate(lines[s.start : s.end], s.start + 1)
        at, head = next(((n, ln) for n, ln in own if not ln.startswith("//")), (0, ""))
        if s.name not in _GO_MANY and head.startswith(("func ", "type ")):
            out.setdefault(("", s.name), []).append(at)
    return out
