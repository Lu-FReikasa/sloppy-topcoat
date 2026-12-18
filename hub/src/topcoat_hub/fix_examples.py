"""Real examples for the test step of a fix in steps: tests that exist already for the modules the
draft changes or builds on, cut out whole, so the new test takes its data and expectations from
them instead of guessing (live 2026-12-18, issue 2.56: four new tests guessed the ChordPro format,
``{capo: 3}`` for ``{x_capo: 3}`` and a ``{chord:C}`` line no parser reads; the step had seen the
signatures but no value the functions really take or give).

The tests of a module are found by name (``nearest_tests``) and by a search of ``hub/tests`` for an
import of it (the tests of ``sheets/chordpro.py`` stand in ``tests/test_sheets.py``). Of each file
the short test functions that use the most of what the draft uses are shown. Deterministic, no
model, nothing run."""

import ast
import re
from collections.abc import Awaitable, Callable

PACKAGE = "topcoat_hub"
SRC = "hub/src/"
TESTS = "hub/tests"
MODULES = 4  # modules looked at, at most
FILES_PER_MODULE = 2
EXAMPLES_PER_FILE = 3
EXAMPLE_LINES = 25  # a longer test function is no example
EXAMPLE_CHARS = 5000  # all examples together

Read = Callable[[list[str]], Awaitable[dict[str, str | None]]]
Search = Callable[[str, str], Awaitable[list[str]]]  # (extended regex, path) -> files


def module_of(path: str) -> str:
    """``hub/src/topcoat_hub/sheets/chordpro.py`` -> ``topcoat_hub.sheets.chordpro`` ("" else)."""
    if not (path.startswith(SRC + PACKAGE + "/") and path.endswith(".py")):
        return ""
    return path[len(SRC) : -3].replace("/", ".").removesuffix(".__init__")


def path_of(module: str) -> str:
    return SRC + module.replace(".", "/") + ".py"


def _parse(text: str) -> ast.Module | None:
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError):
        return None


def _attrs_on(tree: ast.AST, local: str) -> set[str]:
    """The attributes the code takes of the name ``local`` (``chordpro.parse`` -> parse)."""
    return {
        n.attr
        for n in ast.walk(tree)
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == local
    }


def used_modules(text: str) -> dict[str, set[str]]:
    """The package's modules a file imports, each with the names it uses of it. ``from a import
    b`` counts as the module ``a.b`` when the code takes attributes of ``b``, else as ``a``."""
    tree = _parse(text)
    out: dict[str, set[str]] = {}
    if tree is None:
        return out
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith(PACKAGE + "."):
                    local = alias.asname or alias.name
                    out.setdefault(alias.name, set()).update(_attrs_on(tree, local))
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if not (node.module == PACKAGE or node.module.startswith(PACKAGE + ".")):
                continue
            for alias in node.names:
                attrs = _attrs_on(tree, alias.asname or alias.name)
                if attrs:
                    out.setdefault(f"{node.module}.{alias.name}", set()).update(attrs)
                elif node.module != PACKAGE:
                    out.setdefault(node.module, set()).add(alias.name)
    return out


def import_pattern(module: str) -> str:
    """An extended regex for a line that imports ``module`` (``from a import b``, ``a.b``); a
    longer name it also matches is sorted out by :func:`pick_examples`, which reads the imports."""
    parent, _, leaf = module.rpartition(".")
    return f"{re.escape(parent)}(\\.{leaf}| import .*{leaf})"


def _bindings(tree: ast.AST, module: str) -> tuple[set[str], dict[str, str]]:
    """How a test file names ``module``: ``(names whose attributes are its names, {local name:
    its name})``."""
    parent, _, leaf = module.rpartition(".")
    whole: set[str] = set()
    direct: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            whole.update(a.asname for a in node.names if a.name == module and a.asname)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            for a in node.names:
                if node.module == parent and a.name == leaf:
                    whole.add(a.asname or a.name)
                elif node.module == module:
                    direct[a.asname or a.name] = a.name
    return whole, direct


def _uses(fn: ast.AST, whole: set[str], direct: dict[str, str]) -> set[str]:
    used: set[str] = set()
    for n in ast.walk(fn):
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in whole:
            used.add(n.attr)
        elif isinstance(n, ast.Name) and n.id in direct:
            used.add(direct[n.id])
    return used


def _constants(tree: ast.Module, lines: list[str]) -> dict[str, str]:
    """The short module-level assignments of a test file by name (sample texts like ``SHEET =
    '''...'''``: a test that uses one shows its format only together with it)."""
    out: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            last = node.end_lineno or node.lineno
            if last - node.lineno + 1 > EXAMPLE_LINES:
                continue
            for t in targets:
                if isinstance(t, ast.Name):
                    out[t.id] = "\n".join(lines[node.lineno - 1 : last])
    return out


def pick_examples(text: str, module: str, wanted: set[str]) -> list[str]:
    """The short test functions of ``text`` that use ``module`` and assert something, those that
    use the most of ``wanted`` first, each as it stands (decorators included), after the short
    module-level constants they read."""
    tree = _parse(text)
    if tree is None:
        return []
    whole, direct = _bindings(tree, module)
    if not whole and not direct:
        return []
    lines = text.splitlines()
    constants = _constants(tree, lines)
    ranked: list[tuple[int, int, str, list[str]]] = []
    for fn in tree.body:
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not fn.name.startswith("test"):
            continue
        used = _uses(fn, whole, direct)
        if not used or not any(isinstance(n, ast.Assert) for n in ast.walk(fn)):
            continue
        first = min([fn.lineno, *(d.lineno for d in fn.decorator_list)])
        last = fn.end_lineno or fn.lineno
        if last - first + 1 > EXAMPLE_LINES:
            continue
        read = sorted({n.id for n in ast.walk(fn) if isinstance(n, ast.Name)} & set(constants))
        source = "\n".join(lines[first - 1 : last])
        ranked.append((-len(used & wanted), last - first, source, read))
    ranked.sort(key=lambda r: (r[0], r[1]))
    top = ranked[:EXAMPLES_PER_FILE]
    given = dict.fromkeys(name for r in top for name in r[3])  # each constant once, first
    return [constants[name] for name in given] + [r[2] for r in top]


def wanted_modules(
    steps: list[tuple[str, str, str]], state: dict[str, str | None]
) -> dict[str, set[str]]:
    """``{module: names}`` to find examples for, from the plan's steps ``(path, symbol, where)``:
    each changed module with its symbols, and what a NEW module of the draft imports."""
    out: dict[str, set[str]] = {}
    for path, symbol, where in steps:
        module = module_of(path)
        if not module:
            continue
        if where == "file":
            for used, names in used_modules(state.get(path) or "").items():
                out.setdefault(used, set()).update(names)
        else:
            out.setdefault(module, set()).add(symbol.split(".")[-1])
    new = {module_of(p) for p, _, w in steps if w == "file"}
    return dict([(m, n) for m, n in out.items() if m not in new][:MODULES])


async def tests_of(module: str, search: Search | None, near: list[str]) -> list[str]:
    found = list(near)
    if search is not None:
        found += await search(import_pattern(module), TESTS)
    return list(dict.fromkeys(found))


async def example_sections(
    steps: list[tuple[str, str, str]],
    state: dict[str, str | None],
    read: Read,
    search: Search | None,
    near: Callable[[str], list[str]],
    exclude: str,
) -> list[str]:
    """The sections of real examples for the test step's context ([] when none are found)."""
    parts: list[str] = []
    left = EXAMPLE_CHARS
    for module, names in wanted_modules(steps, state).items():
        files = [f for f in await tests_of(module, search, near(path_of(module))) if f != exclude]
        texts = await read(files[:FILES_PER_MODULE]) if files else {}
        for file in files[:FILES_PER_MODULE]:
            shown = pick_examples(texts.get(file) or "", module, names)
            body = "\n\n".join(shown)
            if not shown or len(body) > left:
                continue
            left -= len(body)
            parts.append(
                f"### Real examples from {file} (existing tests of {module}): the formats and "
                "values these functions really take and give. Build the new test's data and "
                f"expectations like these; never guess a format\n```python\n{body}\n```"
            )
    return parts
