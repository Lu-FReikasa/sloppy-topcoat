"""Static checks of a fix draft, in the hub, in seconds, before the workshop's test run.

Live 2026-12-10 (issues 2.28-2.35, ~45 drafts): a third of the red test runs were faults a reader
finds without running anything: an import that is never used, a name imported from a module that
does not define it (``FakeTools`` from ``topcoat_hub.issue_fixes``), a GUI function imported that
its module does not export, a JSON catalogue with a key twice, the English and German catalogues
apart, a test that reads source code as text instead of testing behaviour. Each cost a whole
workshop run (~15 min) and a new draft. Here they are found from the texts alone; a problem names
the file and the line, so the step that wrote it can be asked again with exactly that.

No model, no network: the texts of the draft and of the live files it imports (``read``)."""

from __future__ import annotations

import ast
import builtins
import contextlib
import difflib
import json
import posixpath
import re
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from topcoat_hub import draft_lint
from topcoat_hub.code_symbols import MASKED, parse_python
from topcoat_hub.doubled_definitions import doubled_definitions

Read = Callable[[list[str]], Awaitable[dict[str, str | None]]]
Search = Callable[[str, str], Awaitable[list[str]]]  # (extended regex, path) -> live files

CATALOGUES = ("web/src/i18n/en.json", "web/src/i18n/de.json")
HUB_SRC = "hub/src/"
HUB_TESTS = "hub/tests/"
TS_EXTENSIONS = (".ts", ".tsx")
MAX_LISTED = 8


def is_test_file(path: str) -> bool:
    name = posixpath.basename(path)
    return (
        (path.startswith(HUB_TESTS) and name.startswith("test_") and name.endswith(".py"))
        or (path.startswith("web/") and re.search(r"\.test\.tsx?$", name) is not None)
        or (path.startswith("node/") and name.endswith("_test.go"))
    )


# --- one file ------------------------------------------------------------------------------------


SHOWN_LINE = 160  # characters of a broken line said with its syntax error


_MARKER = re.compile(r"^(?:<{7}|>{7})(?: |$)|^={7}$")
_UNDERLINED = (".md", ".rst", ".txt")  # "=======" underlines a heading there


def marker_lines(path: str, lines: list[str]) -> list[int]:
    """The (0-based) lines that are left over from an edit block or a merge conflict."""
    found = [i for i, line in enumerate(lines) if _MARKER.match(line)]
    if path.endswith(_UNDERLINED):
        found = [i for i in found if not lines[i].startswith("=")]
    return found


def _marker_problems(path: str, text: str, before: str | None) -> list[str]:
    """Live 2026-12-29: markers stayed in a TypeScript file, and only the workshop saw it."""
    lines = text.splitlines()
    kept = set((before or "").splitlines())
    return [
        f"{path}:{i + 1}: a conflict marker is left in the file ({lines[i][:12]!r}); give each "
        "edit block its own OLD, ======= and NEW"
        for i in marker_lines(path, lines)
        if lines[i] not in kept
    ]


def syntax_problems(path: str, text: str) -> list[str]:
    """A Python file that does not parse; a JSON file that does not parse or has a key twice."""
    if path.endswith(".py"):
        try:
            # a value the node masked counts as a name, as in code_symbols.parse_python
            compile(MASKED.sub("__masked__", text), path, "exec", dont_inherit=True)
        except SyntaxError as exc:
            # the line itself goes with it: "line 49: invalid syntax" alone left the repair to
            # guess, and it wrote the next broken line (live 2026-12-18, 2.56)
            lines = text.splitlines()
            shown = ""
            if exc.lineno and 0 < exc.lineno <= len(lines):
                shown = f" (the line: {lines[exc.lineno - 1].strip()[:SHOWN_LINE]!r})"
            return [f"{path}:{exc.lineno}: syntax error: {exc.msg}{shown}"]
        return []
    if path.endswith(".json"):
        twice: list[str] = []

        def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
            seen: set[str] = set()
            for key, _ in items:
                if key in seen:
                    twice.append(key)
                seen.add(key)
            return dict(items)

        try:
            json.loads(text, object_pairs_hook=pairs)
        except ValueError as exc:
            return [f"{path}: not valid JSON: {exc}"]
        if twice:
            keys = ", ".join(sorted(set(twice))[:MAX_LISTED])
            return [
                f"{path}: the key(s) {keys} stand twice in one object; the second one replaces "
                "the first (add to the existing block instead of writing a new one)"
            ]
    return []


def _word_count(text: str, name: str) -> int:
    return len(re.findall(rf"(?<![\w$]){re.escape(name)}(?![\w$])", text))


_DOC_OWNERS = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def _py_used_names(tree: ast.AST) -> set[str]:
    """The names a module uses, as ruff counts them for F401: every name in the code, and to stay
    safe every word of a string that is no docstring (a quoted annotation, ``__all__``). Docstrings
    and comments do not count (live 2026-12-18, 2.56: ``chords`` stood in a docstring, the unused
    import stayed, and ruff failed the workshop's gate)."""
    docs: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, _DOC_OWNERS) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docs.add(id(first.value))
    used: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            used.add(node.id)
        elif (
            isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs
        ):
            used.update(re.findall(r"[A-Za-z_]\w*", node.value))
    return used


def _py_imports(tree: ast.AST) -> list[tuple[str, str, int, ast.stmt]]:
    """``(bound name, module, line, node)`` of every import (``module`` "" for ``import x``)."""
    out: list[tuple[str, str, int, ast.stmt]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                out.append((alias.asname or alias.name.split(".")[0], "", node.lineno, node))
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for alias in node.names:
                if alias.name != "*":
                    out.append((alias.asname or alias.name, node.module, node.lineno, node))
    return out


def unused_imports(path: str, text: str) -> list[str]:
    """Imports a file never uses (ruff F401 / eslint no-unused-vars fail the workshop's gate)."""
    lines = text.splitlines()
    unused: list[str] = []
    if path.endswith(".py"):
        if posixpath.basename(path) == "__init__.py":
            return []  # re-exports
        try:
            tree = parse_python(text)
        except SyntaxError:
            return []
        used = _py_used_names(tree)
        for name, _, line, _ in _py_imports(tree):
            if "noqa" in (lines[line - 1] if line <= len(lines) else ""):
                continue
            if name != "annotations" and name not in used:
                unused.append(f"{path}:{line}: {name} is imported but never used")
        return unused
    if path.endswith(TS_EXTENSIONS):
        for spec, line in _ts_imports(text):
            for name in spec:
                if _word_count(text, name) <= 1:
                    unused.append(f"{path}:{line}: {name} is imported but never used")
    return unused


_TS_IMPORT = re.compile(
    r"^import\s+(?:type\s+)?(?P<what>[^'\";]*?)\s+from\s+['\"](?P<src>[^'\"]+)['\"]",
    re.MULTILINE | re.DOTALL,
)


def _ts_bindings(what: str) -> tuple[list[str], list[str]]:
    """``(local names, imported names)`` of an import clause: ``A, { b as c, type D }``."""
    local: list[str] = []
    named: list[str] = []
    braces = re.search(r"\{([^}]*)\}", what)
    head = what[: braces.start()] if braces else what
    for part in head.split(","):
        part = part.strip()
        if not part:
            continue
        star = re.match(r"\*\s+as\s+([\w$]+)", part)
        local.append(star.group(1) if star else part)
    if braces:
        for part in braces.group(1).split(","):
            part = re.sub(r"^type\s+", "", part.strip())
            if not part:
                continue
            name, _, alias = part.partition(" as ")
            local.append((alias or name).strip())
            named.append(name.strip())
    return local, named


def _ts_imports(text: str) -> list[tuple[list[str], int]]:
    out = []
    for m in _TS_IMPORT.finditer(text):
        local, _ = _ts_bindings(m.group("what"))
        out.append((local, text.count("\n", 0, m.start()) + 1))
    return out


def without_unused_imports(path: str, text: str) -> tuple[str, list[str]]:
    """``text`` with the imports it never uses taken out, and their names, as ``ruff --fix`` and
    ESLint's fixer would (live 2026-12-11, 2.32: a test step was refused twice for one unused
    import; the fault is mechanical, so the hub mends it instead of asking again)."""
    if path.endswith(".py"):
        return _py_without_unused(text)
    if path.endswith(TS_EXTENSIONS):
        return _ts_without_unused(text)
    return text, []


def _py_without_unused(text: str) -> tuple[str, list[str]]:
    try:
        tree = parse_python(text)
    except SyntaxError:
        return text, []
    lines = text.splitlines(keepends=True)
    dropped: list[str] = []
    used = _py_used_names(tree)
    # from the bottom up, so the line numbers above stay right
    nodes = sorted(
        (n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))),
        key=lambda n: n.lineno,
        reverse=True,
    )
    for node in nodes:
        if isinstance(node, ast.ImportFrom) and (node.module == "__future__" or node.level):
            continue
        first, last = node.lineno - 1, (node.end_lineno or node.lineno) - 1
        if any("noqa" in lines[i] for i in range(first, last + 1)):
            continue
        keep: list[ast.alias] = []
        gone: list[ast.alias] = []
        for alias in node.names:
            bound = alias.asname or alias.name.split(".")[0]
            unused = alias.name != "*" and bound not in used
            (gone if unused else keep).append(alias)
        if not gone:
            continue
        dropped += [a.asname or a.name for a in gone]
        indent = lines[first][: len(lines[first]) - len(lines[first].lstrip())]
        names = [f"{a.name} as {a.asname}" if a.asname else a.name for a in keep]
        new: list[str]
        if not keep:
            new = []
        elif isinstance(node, ast.Import):
            new = [f"{indent}import {', '.join(names)}\n"]
        elif len(indent) + len(node.module or "") + sum(len(n) + 2 for n in names) < 80:
            new = [f"{indent}from {node.module} import {', '.join(names)}\n"]
        else:
            new = [f"{indent}from {node.module} import (\n"]
            new += [f"{indent}    {n},\n" for n in names] + [f"{indent})\n"]
        lines[first : last + 1] = new
    return "".join(lines), sorted(set(dropped))


_TRAILING = re.compile(r"[ \t]+$", re.MULTILINE)


def without_trailing_spaces(text: str) -> str:
    """``text`` without spaces at line ends (ruff W291/W293): mechanical, never worth a run."""
    return _TRAILING.sub("", text)


# The characters ruff calls ambiguous (RUF001-003) that a model copies from German text, with what
# ruff means (live 2026-12-15/16: an en dash in docstrings and test strings of the sheets and the
# passages drafts, ten findings, each a failed workshop run). The quotes only in a comment line:
# in a string one could end it ('it' U+2019 's' would become 'it's'). Checked against ruff 0.17:
# the em dash and the German quotes are not reported.
CONFUSABLES = {
    "\u2013": "-",  # en dash
    "\u2212": "-",  # minus sign
    "\u2011": "-",  # non-breaking hyphen
    "\u2010": "-",  # hyphen
    "\u00d7": "x",  # multiplication sign
    "\u00a0": " ",  # no-break space
}
COMMENT_CONFUSABLES = {"\u2018": "'", "\u2019": "'"}
_CONFUSABLE = re.compile("[" + "".join(CONFUSABLES) + "]")
_COMMENT_CONFUSABLE = re.compile("[" + "".join(COMMENT_CONFUSABLES) + "]")


def mechanical_line(path: str, line: str) -> str:
    """One line of a draft as the mechanical fixes leave it: no spaces at its end, and in Python no
    character ruff calls ambiguous. A line with ``noqa`` is left as it was meant."""
    line = line.rstrip(" \t")
    if not path.endswith(".py") or "noqa" in line:
        return line
    line = _CONFUSABLE.sub(lambda m: CONFUSABLES[m.group(0)], line)
    if line.lstrip().startswith("#"):
        line = _COMMENT_CONFUSABLE.sub(lambda m: COMMENT_CONFUSABLES[m.group(0)], line)
    return line


def mechanical(path: str, text: str) -> str:
    """:func:`mechanical_line` for every line of ``text``."""
    return "".join(
        mechanical_line(path, ln.rstrip("\n")) + "\n"
        if ln.endswith("\n")
        else mechanical_line(path, ln)
        for ln in text.splitlines(keepends=True)
    )


def without_unused_unpacked(path: str, text: str) -> tuple[str, list[str]]:
    """``(text, names)``: in the functions of a Python file, a name bound by unpacking (``a, b =
    ...``, ``for a, b in ...``) and never read in that function gets a leading underscore (ruff
    RUF059; live 2026-12-11, 2.46: three workshop runs refused for it). Unchanged when the file
    does not parse."""
    if not path.endswith(".py"):
        return text, []
    try:
        tree = parse_python(text)
    except SyntaxError:
        return text, []
    spots: dict[int, list[tuple[int, str]]] = {}  # line -> (column, name)
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        read = {
            n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
        }
        declared = {
            name
            for n in ast.walk(fn)
            if isinstance(n, (ast.Global, ast.Nonlocal))
            for name in n.names
        }
        targets: list[ast.Tuple | ast.List] = []
        for n in ast.walk(fn):
            if isinstance(n, ast.Assign):
                targets += [t for t in n.targets if isinstance(t, (ast.Tuple, ast.List))]
            elif isinstance(n, (ast.For, ast.AsyncFor)) and isinstance(
                n.target, (ast.Tuple, ast.List)
            ):
                targets.append(n.target)
        for target in targets:
            for el in target.elts:
                if (
                    isinstance(el, ast.Name)
                    and not el.id.startswith("_")
                    and el.id not in read
                    and el.id not in declared
                ):
                    spots.setdefault(el.lineno, []).append((el.col_offset, el.id))
    if not spots:
        return text, []
    lines = text.splitlines(keepends=True)
    renamed: list[str] = []
    for line, cols in spots.items():
        row = lines[line - 1]
        for col, name in sorted(set(cols), reverse=True):
            if (
                row[col : col + len(name)] == name
            ):  # the column counts characters here (ASCII names)
                row = row[:col] + "_" + row[col:]
                renamed.append(name)
        lines[line - 1] = row
    return "".join(lines), sorted(set(renamed))


def with_raise_causes(path: str, text: str) -> tuple[str, int]:
    """``(text, count)``: a ``raise X`` inside ``except`` names its cause (ruff B904; live
    2026-12-12, 2.54): ``from <the caught name>``, else ``from None``. Unchanged when the file does
    not parse."""
    if not path.endswith(".py"):
        return text, 0
    try:
        tree = parse_python(text)
    except SyntaxError:
        return text, 0
    spots: list[tuple[int, int, str]] = []  # end line, end column (bytes), cause
    for handler in ast.walk(tree):
        if not isinstance(handler, ast.ExceptHandler):
            continue
        todo: list[ast.AST] = list(handler.body)
        while todo:
            node = todo.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                continue
            if isinstance(node, ast.ExceptHandler):
                continue  # its own turn, with its own name
            if isinstance(node, ast.Raise) and node.exc is not None and node.cause is None:
                if node.end_lineno is not None and node.end_col_offset is not None:
                    spots.append((node.end_lineno, node.end_col_offset, handler.name or "None"))
                continue
            todo.extend(ast.iter_child_nodes(node))
    lines = text.splitlines(keepends=True)
    for line, col, cause in sorted(spots, reverse=True):
        row = lines[line - 1].encode()
        lines[line - 1] = (row[:col] + f" from {cause}".encode() + row[col:]).decode()
    return "".join(lines), len(spots)


# --- imports the draft forgot --------------------------------------------------------------------

_HUB_SOURCE = "hub/src/"


def _top_names(tree: ast.Module) -> set[str]:
    """The names a module binds at its top level by a definition or an assignment."""
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names.update(t.id for t in targets if isinstance(t, ast.Name))
    return {n for n in names if not n.startswith("_")}


def _unbound_names(tree: ast.Module) -> set[str]:
    """The names a module reads and binds nowhere (no import, definition, assignment or
    parameter at any depth): certain to be undefined."""
    read: set[str] = set()
    bound: set[str] = set(dir(builtins))
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            (read if isinstance(node.ctx, ast.Load) else bound).add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, ast.alias):
            bound.add(node.asname or node.name.split(".")[0])
        elif (isinstance(node, ast.ExceptHandler) and node.name) or (
            isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name
        ):
            bound.add(node.name)
    return read - bound


# Where a name a model often reads without importing comes from: said in the finding, so the mend
# writes the import instead of guessing (live 2026-12-12: MagicMock twice; 2026-12-16: logger in
# 2.58, GatewayError in three drafts of the reserve fallback).
KNOWN_SOURCES = {
    "MagicMock": "import it: from unittest.mock import MagicMock",
    "AsyncMock": "import it: from unittest.mock import AsyncMock",
    "patch": "import it: from unittest.mock import patch",
    "SimpleNamespace": "import it: from types import SimpleNamespace",
    "Any": "import it: from typing import Any",
    "pytest": "import it: import pytest",
    "GatewayError": "import it: from topcoat_hub.gateway import GatewayError",
    "logger": "the hub's modules log with log = logging.getLogger(__name__), write log",
}


def new_undefined_names(
    path: str, text: str, before: str | None, known: Mapping[str, str] | None = None
) -> list[str]:
    """Names the draft reads and binds nowhere that the file did not have ``before`` (ruff F821):
    certain to fail the workshop's gate. ``known``: name -> the import that binds it, from the hub
    modules the file already imports from (:func:`importable_names`)."""
    if not path.endswith(".py"):
        return []
    try:
        tree = parse_python(text)
    except SyntaxError:
        return []
    old_unbound: set[str] = set()
    if before:
        with contextlib.suppress(SyntaxError):
            old_unbound = _unbound_names(parse_python(before))
    unbound = _unbound_names(tree) - old_unbound
    first: dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in unbound:
            first[node.id] = min(first.get(node.id, node.lineno), node.lineno)
    found: list[str] = []
    for name, line in sorted(first.items(), key=lambda x: x[1]):
        if known and name in known:
            hint = f": import it: {known[name]}"
        else:
            hint = f": {KNOWN_SOURCES[name]}" if name in KNOWN_SOURCES else ""
        found.append(f"{path}:{line}: name {name} is not defined (no import or definition){hint}")
    return found


async def importable_names(
    path: str, text: str, files: Mapping[str, str], read: Read
) -> dict[str, str]:
    """The public top-level names of the hub modules ``path`` imports from, each with the import
    that binds it: what the file most likely meant by a name it reads undefined (live 2026-12-18,
    2.56: ``parse`` and ``render`` read without import; ``parse`` is in the
    ``topcoat_hub.sheets.chordpro`` the file already used)."""
    try:
        tree = parse_python(text)
    except SyntaxError:
        return {}
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module.startswith("topcoat_hub"):
                modules.add(node.module)
                # ``from topcoat_hub.sheets import chordpro``: the submodule too
                modules.update(f"{node.module}.{a.name}" for a in node.names if a.name.islower())
        elif isinstance(node, ast.Import):
            modules.update(a.name for a in node.names if a.name.startswith("topcoat_hub."))
    paths = {m: c[0] for m in modules if (c := _py_module_paths(m))}
    need = sorted(p for p in paths.values() if p not in files and p != path)
    texts: dict[str, str | None] = {**(await read(need) if need else {}), **files}
    out: dict[str, str] = {}
    for module, mpath in sorted(paths.items()):
        if mpath == path or not (source := texts.get(mpath)):
            continue
        try:
            mtree = parse_python(source)
        except SyntaxError:
            continue
        for node in mtree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if not node.name.startswith("_"):
                out.setdefault(node.name, f"from {module} import {node.name}")
    return out


MAX_OFFERED = 6  # names shown instead of one that does not exist
_MODEL_INTERNALS = frozenset({"metadata", "registry"})  # SQLAlchemy's, not a row's columns


def _signature(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    returns = f" -> {ast.unparse(fn.returns)}" if fn.returns else ""
    return f"{fn.name}({ast.unparse(fn.args)}){returns}"


def offered_instead(source: str, wanted: str) -> str:
    """For a name a module does not have: the public names of the module closest to it, else its
    public functions, with signatures; the mend then takes one that exists instead of guessing
    again (live 2026-12-18, 2.56: transpose_chordpro after from_chordpro, both invented)."""
    try:
        tree = parse_python(source)
    except SyntaxError:
        return ""
    defs = {
        n.name: n
        for n in tree.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and not n.name.startswith("_")
    }
    close = difflib.get_close_matches(wanted, sorted(defs), n=3, cutoff=0.6)
    picked = (
        close
        or [n for n, d in defs.items() if isinstance(d, (ast.FunctionDef, ast.AsyncFunctionDef))][
            :MAX_OFFERED
        ]
    )
    shown = [
        _signature(d) if isinstance(d := defs[n], (ast.FunctionDef, ast.AsyncFunctionDef)) else n
        for n in picked
    ]
    # always, and first: a close name may only look alike (parse_chord for transpose_chord)
    methods = methods_for(tree, defs, wanted)
    return f"; it has: {'; '.join(methods + shown)}" if methods or shown else ""


def _words(name: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])", name)}


def methods_for(tree: ast.Module, defs: Mapping[str, ast.stmt], wanted: str) -> list[str]:
    """Methods whose class and name say what a missing module function's name says, with the
    module functions that give an object of the class (live 2026-12-18, 2.56: the draft imported
    ``transpose_chord`` from chords.py, which has ``Chord.transpose`` and ``parse_chord(text) ->
    Chord``; offered only the module's functions, the mend did not find it)."""
    want = _words(wanted)
    ranked: list[tuple[int, str]] = []
    for cname, cls in defs.items():
        if not isinstance(cls, ast.ClassDef):
            continue
        for m in cls.body:
            if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and not m.name.startswith(
                "_"
            ):
                hit = len(want & (_words(cname) | _words(m.name)))
                if hit and want & _words(m.name):
                    ranked.append((-hit, f"{cname}.{_signature(m)}{_maker(tree, cname)}"))
    ranked.sort()
    best = ranked[0][0] if ranked else 0
    return [text for score, text in ranked if score == best][:3]


def _maker(tree: ast.Module, cname: str) -> str:
    """`` (a Chord comes from parse_chord(...))``: a module function that returns the class."""
    word = re.compile(rf"\b{re.escape(cname)}\b")
    for n in tree.body:
        if (
            isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and n.returns is not None
            and not n.name.startswith("_")
            and word.search(ast.unparse(n.returns))
        ):
            return f" (a {cname} comes from {_signature(n)})"
    return ""


def class_companions(tree: ast.Module, cname: str, attrs: set[str]) -> str:
    """For an attribute a class does not have: its public attributes and the functions of its
    module that give or take one (live 2026-12-18, 2.56: Sheet.from_chordpro and Sheet.to_str,
    where chordpro.py has parse(text) -> Sheet and write(sheet) -> str)."""
    word = re.compile(rf"\b{re.escape(cname)}\b")
    funcs = [
        _signature(n)
        for n in tree.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        and not n.name.startswith("_")
        and word.search(ast.unparse(n.args) + " " + (ast.unparse(n.returns) if n.returns else ""))
    ][:MAX_OFFERED]
    public = sorted(a for a in attrs if not a.startswith("_") and a not in _MODEL_INTERNALS)
    public = public[: MAX_OFFERED * 2]
    out = f"; {cname} has: {', '.join(public)}" if public else ""
    if funcs:
        out += f"; functions of its module that give or take a {cname}: {'; '.join(funcs)}"
    return out


def new_name_problems(
    path: str, text: str, before: str | None, known: Mapping[str, str] | None = None
) -> list[str]:
    """Names the draft reads and binds nowhere, and imports it never uses, that the file did not
    have ``before`` (ruff F821 / F401 in the workshop's gate). Live 2026-12-16: 2.58 used
    ``logger`` without defining it, 2.56 imported ``parse`` and ``write`` unused; the check after
    the steps saw neither, so the whole draft failed for a line."""
    if not path.endswith(".py"):
        return []
    old_unused: set[str] = set()
    if before:
        old_unused = {p.split(": ", 1)[1] for p in unused_imports(path, before)}
    found = new_undefined_names(path, text, before, known)
    found += [p for p in unused_imports(path, text) if p.split(": ", 1)[1] not in old_unused]
    return found


def _import_statement(module: str, names: list[str]) -> str:
    # ruff's order inside one import: CONSTANTS, Classes, functions
    names = sorted(names, key=lambda n: (0 if n.isupper() else 1 if n[0].isupper() else 2, n))
    line = f"from {module} import {', '.join(names)}\n"
    if len(line) <= 101:
        return line
    return f"from {module} import (\n" + "".join(f"    {n},\n" for n in names) + ")\n"


def _import_edit(text: str, module: str, names: list[str]) -> tuple[str, str] | None:
    """``(old, new)``: an edit that adds the import among the module's imports, in its sorted
    place; ``None`` when the module imports nothing to stand beside."""
    imports = [n for n in parse_python(text).body if isinstance(n, (ast.Import, ast.ImportFrom))]
    if not imports:
        return None
    ours = [
        n
        for n in imports
        if isinstance(n, ast.ImportFrom) and (n.module or "").split(".")[0] == "topcoat_hub"
    ]
    lines = text.splitlines(keepends=True)
    statement = _import_statement(module, names)
    later = next((n for n in ours if (n.module or "") > module), None)
    if later is not None:  # before the first one that sorts after it
        start, end = later.lineno - 1, later.end_lineno or later.lineno
        new_lines = statement + "".join(lines[start:end])
    else:
        anchor = (ours or imports)[-1]
        start, end = anchor.lineno - 1, anchor.end_lineno or anchor.lineno
        # a first import of the hub opens its own block
        new_lines = "".join(lines[start:end]) + ("" if ours else "\n") + statement
    old = "".join(lines[start:end])
    while text.count(old) != 1 and start > 0:
        start -= 1
        old, new_lines = lines[start] + old, lines[start] + new_lines
    return old, new_lines


def _imported_by_draft(texts: Mapping[str, str | None]) -> dict[str, set[str]]:
    """Name -> the hub modules the draft's files import it from (``from topcoat_hub.x import N``,
    no alias): a name one file imports and another uses unbound has one obvious source."""
    known: dict[str, set[str]] = {}
    for path, text in texts.items():
        if text is None or not path.endswith(".py"):
            continue
        try:
            tree = parse_python(text)
        except SyntaxError:
            continue
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and node.level == 0:
                module = node.module or ""
                if module.split(".")[0] != "topcoat_hub":
                    continue
                for a in node.names:
                    if a.asname is None and a.name != "*":
                        known.setdefault(a.name, set()).add(module)
    return known


def _joined_import_edit(text: str, module: str, names: list[str]) -> tuple[str, str] | None:
    """``(old, new)``: the names added to the file's own ``from module import ...`` (one import
    per module, as ruff sorts them); ``None`` when it has none without an alias."""
    for node in parse_python(text).body:
        if (
            isinstance(node, ast.ImportFrom)
            and node.level == 0
            and node.module == module
            and all(a.asname is None for a in node.names)
        ):
            lines = text.splitlines(keepends=True)
            old = "".join(lines[node.lineno - 1 : node.end_lineno or node.lineno])
            if text.count(old) != 1:
                return None
            had = [a.name for a in node.names]
            return old, _import_statement(module, had + [n for n in names if n not in had])
    return None


def add_missing_imports(
    edits: list[dict[str, str]],
    files: list[dict[str, str]],
    after: Mapping[str, str | None],
) -> tuple[list[dict[str, str]], dict[str, str], list[str]]:
    """The draft uses a name of a module it writes new, or one another of its files imports from the
    hub, and does not import it (ruff F821; live 2026-12-12, 2.54: ``SheetTools`` of the new
    ``sheet_tools.py`` in ``agent_service.py``): the hub writes the import. ``after``: the
    edited files as the edits leave them. Returns the edits (with one more per file it mends),
    the texts it changed (of new and edited files) and notes."""
    owners: dict[str, list[str]] = {}
    for f in files:
        path = f.get("path", "")
        if not (path.startswith(_HUB_SOURCE) and path.endswith(".py")) or is_test_file(path):
            continue
        module = path.removeprefix(_HUB_SOURCE).removesuffix(".py").replace("/", ".")
        try:
            tree = parse_python(f.get("content", ""))
        except SyntaxError:
            continue
        for name in _top_names(tree):
            owners.setdefault(name, []).append(module)
    standing = {e.get("path", ""): after.get(e.get("path", "")) for e in edits}
    standing |= {f.get("path", ""): f.get("content", "") for f in files}
    known = _imported_by_draft(standing)
    if not owners and not known:
        return edits, {}, []
    out = list(edits)
    changed: dict[str, str] = {}
    notes: list[str] = []
    new_paths = {f.get("path", "") for f in files}
    for path, text in standing.items():
        if text is None or not path.endswith(".py"):
            continue
        try:
            unbound = _unbound_names(parse_python(text))
        except SyntaxError:
            continue
        wanted: dict[str, list[str]] = {}
        for name in sorted(unbound):
            if len(owners.get(name, [])) == 1:  # two new modules define it: not to be told
                wanted.setdefault(owners[name][0], []).append(name)
            elif name not in owners and len(known.get(name, ())) == 1:
                # another file of the draft imports it from the hub (live 2026-12-16, 2.58:
                # GatewayError in api/chat.py, imported by pipeline.py; four rounds red on F821)
                wanted.setdefault(next(iter(known[name])), []).append(name)
        for module, names in sorted(wanted.items()):
            edit = _joined_import_edit(text, module, names) or _import_edit(text, module, names)
            if edit is None:
                continue
            old, new = edit
            text = text.replace(old, new, 1)
            changed[path] = text
            if path not in new_paths:
                out.append({"path": path, "old": old, "new": new})
            notes.append(f"{path}: import of {', '.join(names)} added")
    return out, changed, notes


def tidy(path: str, text: str) -> tuple[str, list[str]]:
    """The mechanical lint fixes of a file the draft writes whole: ``(text, notes)``."""
    if not path.endswith((".py", ".ts", ".tsx")):
        return text, []
    notes: list[str] = []
    clean = mechanical(path, text)
    if clean != text:
        notes.append(f"{path}: spaces at line ends and ambiguous characters removed")
    clean, renamed = without_unused_unpacked(path, clean)
    if renamed:
        notes.append(f"{path}: unused unpacked names marked with _ ({', '.join(renamed)})")
    clean, caused = with_raise_causes(path, clean)
    if caused:
        notes.append(f"{path}: {caused} raise in except given its cause")
    return clean, notes


def _ts_without_unused(text: str) -> tuple[str, list[str]]:
    dropped: list[str] = []
    out = text
    for m in reversed(list(_TS_IMPORT.finditer(text))):
        what = m.group("what")
        type_only = re.match(r"import\s+type\s", m.group(0)) is not None
        braces = re.search(r"\{([^}]*)\}", what)
        default = (what[: braces.start()] if braces else what).strip().rstrip(",").strip()
        items = [i.strip() for i in braces.group(1).split(",") if i.strip()] if braces else []

        def local(item: str) -> str:
            name, _, alias = re.sub(r"^type\s+", "", item).partition(" as ")
            return (alias or name).strip()

        star = re.match(r"\*\s+as\s+([\w$]+)", default)
        default_name = star.group(1) if star else default
        keep_default = bool(default) and _word_count(text, default_name) > 1
        keep_items = [i for i in items if _word_count(text, local(i)) > 1]
        gone = ([default_name] if default and not keep_default else []) + [
            local(i) for i in items if i not in keep_items
        ]
        if not gone:
            continue
        dropped += gone
        start, end = m.start(), m.end()
        semi = ""
        if out[end : end + 1] == ";":
            semi, end = ";", end + 1
        if not keep_default and not keep_items:
            if out[end : end + 1] == "\n":
                end += 1
            out = out[:start] + out[end:]
            continue
        kind = "import type " if type_only else "import "
        lead = default if keep_default else ""
        src = m.group("src")
        if keep_items:
            head = kind + (lead + ", " if lead else "")
            one = f'{head}{{ {", ".join(keep_items)} }} from "{src}"{semi}'
            if len(one) > 80:
                body = "".join(f"  {i},\n" for i in keep_items)
                one = f'{head}{{\n{body}}} from "{src}"{semi}'
        else:
            one = f'{kind}{lead} from "{src}"{semi}'
        out = out[:start] + one + out[end:]
    return out, sorted(set(dropped))


def source_text_tests(path: str, text: str) -> list[str]:
    """A test that reads source code as text tests the spelling, not the behaviour (live
    2026-12-10, 2.31: a Python test that greps a .tsx file for a word)."""
    if not is_test_file(path):
        return []
    hits: list[str] = []
    for n, line in enumerate(text.splitlines(), 1):
        reads = re.search(r"read_text\(|readFileSync\(|open\(", line)
        source = re.search(r"\.tsx?\b|\.py\b|topcoat_hub|src/", line)
        if reads and source:
            hits.append(
                f"{path}:{n}: the test reads source code as text; test what the code does "
                "(render it, call it), not how it is written"
            )
    return hits


# --- what the workshop's commit check reads as a secret (node/internal/tools/mask.go) -----------

# kept in step with node/internal/secretkey/secretkey.go by hand, like memory_filter.py
_SECRET_PARTS = {
    "pass", "pw", "pwd", "auth", "authorization", "authorisation", "salt", "jwt", "dsn", "psk",
    "token",
}  # fmt: skip
_SECRET_SUBSTRINGS = (
    "password", "passwd", "passphrase", "secret", "credential", "privatekey", "apikey",
    "accesskey", "signingkey", "encryptionkey", "licensekey", "bearer", "cookie", "webhook",
    "connectionstring", "basicauth", "digestauth", "accesstoken", "refreshtoken", "authtoken",
    "apitoken", "idtoken", "bottoken",
)  # fmt: skip
_AUTH_SCHEMES = {"bearer", "basic", "token", "digest", "negotiate", "ntlm"}
_INLINE_PAIR = re.compile(
    r"(^|[^A-Za-z0-9_.\-])(\\*[\"']?)([A-Za-z0-9_.\-]+)(\\*[\"']?)(\s*[=:]\s*)"
    r"(\"(?:[^\"\\]|\\.)*\"|'[^']*'|\\+[\"']?[^\s\"'\;&]*|[^\s\"';&]+|[\"'][^\s\"']*)"
)


def is_secret_key(key: str) -> bool:
    """secretkey.Is of the node: a key name that says its value is a secret."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", key).lower()
    parts = [p for p in re.split(r"[^a-z0-9]+", spaced) if p]
    joined = "".join(parts)
    return any(p in _SECRET_PARTS for p in parts) or any(w in joined for w in _SECRET_SUBSTRINGS)


def _harmless(value: str) -> bool:
    v = value.strip().strip("\"'")
    if v.lower() in ("", "null", "~", "|", ">", "|-", ">-", "|+", ">+", "[]", "{}"):
        return True
    if v.startswith("${") and v.endswith("}") and v.count("${") == 1:
        return True
    if v.startswith("$") and not any(c in v[1:] for c in " /:="):
        return True
    return v.startswith("«masked:")


def secret_lookalikes(path: str, lines: list[str]) -> list[str]:
    """Lines the workshop's commit check would mask as a secret (``auth=AUTH``, ``"token": "t"``):
    it then refuses the whole change (live 2026-12-11, 2.32: a test's ``auth=AUTH`` cost the
    draft). ``lines``: the lines the draft adds."""
    found: list[str] = []
    for line in lines:
        pos = 0
        while pos < len(line):
            m = _INLINE_PAIR.search(line, pos)
            if m is None:
                break
            if not is_secret_key(m.group(3)):
                pos = m.end(5)
                continue
            value = m.group(6)
            pos = m.end(6)
            if value.lower() in _AUTH_SCHEMES or _harmless(value):
                continue
            found.append(
                f"{path}: `{m.group(0).strip()[:80]}` reads as a secret to the workshop's commit "
                "check, which then keeps nothing of the change; write it so that no name with "
                "auth, token, pass, secret, key or similar is followed by = or : and a value "
                "(pass it positionally, or name the variable differently, e.g. headers=HEADERS)"
            )
            break
    return found


# values a test writes that can be nothing but a stand-in
_PLACEHOLDERS = frozenset(
    {
        "t",
        "x",
        "a",
        "abc",
        "tok",
        "tk",
        "token",
        "test",
        "testing",
        "test-token",
        "test-key",
        "dummy",
        "fake",
        "example",
        "changeme",
        "pw",
        "pass",
        "password",
        "secret",
        "key",
    }
)


def plain_secrets(text: str, only: frozenset[str] | None = None) -> str:
    """``text`` with the quoted values the commit check would read as a secret emptied
    (:func:`secret_lookalikes`): all of them, for a template shown to a model, or ``only`` these."""

    def empty(m: re.Match[str]) -> str:
        value = m.group(6)
        if value[:1] not in "\"'" or not is_secret_key(m.group(3)):
            return m.group(0)
        masked = value[1:-1].startswith("«masked:")  # the node's stand-in, never valid code
        if not masked and (value.lower() in _AUTH_SCHEMES or _harmless(value)):
            return m.group(0)
        if only is not None and not masked and value[1:-1].lower() not in only:
            return m.group(0)
        return m.group(0)[: m.start(6) - m.start(0)] + value[0] * 2

    return "".join(_INLINE_PAIR.sub(empty, line) for line in text.splitlines(keepends=True))


def without_test_secrets(path: str, text: str, before: str = "") -> tuple[str, str]:
    """A test the draft writes with its plain placeholders (``token: "t"``) emptied, and a note.
    Refusing them costs the draft: the real tests write them, and the model writes them again. Only
    lines ``before`` (the live file) does not have. Any other value, and code that is no test, is
    left to :func:`secret_lookalikes`, which refuses it."""
    if not is_test_file(path):
        return text, ""
    kept = set(before.splitlines(keepends=True))
    mended = "".join(
        line if line in kept else plain_secrets(line, _PLACEHOLDERS)
        for line in text.splitlines(keepends=True)
    )
    return mended, "" if mended == text else f"{path}: dummy values a secret check reads emptied"


# --- across files --------------------------------------------------------------------------------


def _py_module_paths(module: str) -> list[str]:
    parts = module.split(".")
    if parts[0] == "topcoat_hub":
        base = HUB_SRC + "/".join(parts)
    elif parts[0] == "tests":
        base = "hub/" + "/".join(parts)
    else:
        return []
    return [base + ".py", base + "/__init__.py"]


def _py_defined(text: str) -> set[str] | None:
    """The names a module defines at its top level; ``None``: it cannot be told (``__getattr__``,
    a star import, no parse)."""
    try:
        tree = parse_python(text)
    except SyntaxError:
        return None
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                names.update(n.id for n in ast.walk(target) if isinstance(n, ast.Name))
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            if any(a.name == "*" for a in node.names):
                return None
            names.update(a.asname or a.name.split(".")[0] for a in node.names)
        elif isinstance(node, (ast.If, ast.Try, ast.With)):
            # names bound inside (TYPE_CHECKING, optional imports): counted, never refused
            for sub in ast.walk(node):
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    names.add(sub.name)
                elif isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
                    names.add(sub.id)
                elif isinstance(sub, (ast.Import, ast.ImportFrom)):
                    names.update(a.asname or a.name.split(".")[0] for a in sub.names)
    if "__getattr__" in names:
        return None
    return names


def _ts_candidates(importer: str, spec: str) -> list[str]:
    base = posixpath.normpath(posixpath.join(posixpath.dirname(importer), spec))
    if spec.endswith(TS_EXTENSIONS):
        return [base]
    return [base + ".ts", base + ".tsx", base + "/index.ts", base + "/index.tsx"]


def _ts_exports(text: str, name: str) -> bool | None:
    """Whether a module exports ``name``; ``None`` when a star re-export hides it."""
    decl = (
        r"export\s+(?:declare\s+)?(?:default\s+)?(?:async\s+)?(?:abstract\s+)?"
        r"(?:function\*?|const|let|var|class|type|interface|enum|namespace)\s+"
        + re.escape(name)
        + r"(?![\w$])"
    )
    if re.search(decl, text):
        return True
    for block in re.finditer(r"export\s+(?:type\s+)?\{([^}]*)\}", text):
        for part in block.group(1).split(","):
            part = re.sub(r"^type\s+", "", part.strip())
            exported = part.partition(" as ")[2].strip() or part.strip()
            if exported == name:
                return True
    if re.search(r"export\s+\*\s+from", text):
        return None
    return False


WEB_PACKAGES = "web/package.json"
# Node's own modules, which need no "node:" in front ("fs/promises" counts by its first part)
_NODE_BUILTINS = {
    "assert", "async_hooks", "buffer", "child_process", "cluster", "console", "constants",
    "crypto", "dgram", "diagnostics_channel", "dns", "domain", "events", "fs", "http", "http2",
    "https", "inspector", "module", "net", "os", "path", "perf_hooks", "process", "punycode",
    "querystring", "readline", "repl", "stream", "string_decoder", "sys", "timers", "tls",
    "trace_events", "tty", "url", "util", "v8", "vm", "wasi", "worker_threads", "zlib",
}  # fmt: skip
# comments and template literals (they may quote code), and strings, so that neither is looked
# for inside a string
_TS_QUIET = re.compile(
    r"""//[^\n]*|/\*.*?(?:\*/|\Z)|`(?:\\.|[^`\\])*`|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'""",
    re.DOTALL,
)
# the specifier of an import or re-export, a side-effect import and ``import("x")``. Between the
# word and ``from`` stands only what a clause may hold: text of a component says "from" too. The
# bound keeps a long answer of nothing but "import" lines from being searched for seconds
_TS_SPECIFIER = re.compile(
    r"""^[ \t]*import\b(?:[\w$\s,*]|\{[^{}'"]*\}){0,400}?\bfrom\s*['"]([^'"\n]+)['"]"""
    r"""|^[ \t]*export\s*(?:type\s*)?(?:\*(?:\s*as\s+[\w$]+)?|\{[^{}'"]*\})\s*"""
    r"""from\s*['"]([^'"\n]+)['"]"""
    r"""|^[ \t]*import\s*['"]([^'"\n]+)['"]"""
    r"""|^[^\n'"]*?\bimport\(\s*['"]([^'"\n]+)['"]""",
    re.MULTILINE,
)


def _ts_code(text: str) -> str:
    """``text`` with its comments and template literals blanked, every line where it was."""
    return _TS_QUIET.sub(lambda m: m[0] if m[0][0] in "'\"" else re.sub(r"[^\n]", " ", m[0]), text)


def _package_of(spec: str) -> str | None:
    """The npm package a specifier names; ``None``: a file of the repository, one of Node's
    modules or an address (``node:fs``, ``virtual:x``, ``https://…``)."""
    parts = spec.split("?")[0].split("/")
    if spec.startswith((".", "/")) or ":" in parts[0] or parts[0] in _NODE_BUILTINS:
        return None
    return "/".join(parts[:2]) if spec.startswith("@") else parts[0]


def _listed_packages(text: str | None) -> set[str] | None:
    try:
        manifest = json.loads(text or "")
        keys = ("dependencies", "devDependencies", "peerDependencies")
        return {name for key in keys for name in manifest.get(key, {})}
    except (ValueError, AttributeError, TypeError):
        return None  # not read or not readable: the workshop finds out


async def package_problems(path: str, text: str, read: Read) -> list[str]:
    """Packages a GUI file imports that web/package.json does not list (live 2.87: a Vue hook in
    the React GUI passed every step). ``read`` gives the draft's package.json if it changes it."""
    if not (path.startswith("web/") and path.endswith(TS_EXTENSIONS)):
        return []
    found = []
    code = _ts_code(text)
    for m in _TS_SPECIFIER.finditer(code):
        group = m.lastindex or 0
        package = _package_of(m.group(group))
        if package:
            found.append((code.count("\n", 0, m.start(group)) + 1, package))
    if not found:
        return []
    listed = _listed_packages((await read([WEB_PACKAGES])).get(WEB_PACKAGES))
    if listed is None:
        return []
    return [
        f"{path}:{line}: there is no package '{package}' here (web/package.json does not list "
        "it; the GUI is React with TypeScript, use what the code already imports)"
        for line, package in found
        if package not in listed
    ]


_IMPORT_ERRORS = frozenset({"ImportError", "ModuleNotFoundError", "Exception", "BaseException"})


def _may_fail(node: ast.AST) -> list[ast.stmt]:
    """The statements in which an import may fail: the body of a ``try`` that catches it, and of
    ``with pytest.raises(ImportError)`` or ``suppress(ImportError)``."""

    def catches(kinds: list[ast.expr]) -> bool:
        named = [n for kind in kinds for n in ast.walk(kind)]
        return any(isinstance(n, ast.Name) and n.id in _IMPORT_ERRORS for n in named)

    if isinstance(node, ast.Try):
        caught = any(h.type is None or catches([h.type]) for h in node.handlers)
        return node.body if caught else []
    if isinstance(node, (ast.With, ast.AsyncWith)):
        calls = [i.context_expr for i in node.items if isinstance(i.context_expr, ast.Call)]
        return node.body if any(catches(c.args) for c in calls) else []
    return []


def _imported_modules(tree: ast.AST) -> list[tuple[str, int]]:
    """``(module, line)`` of every import of the repository's own Python packages that has to
    work."""
    out: list[tuple[str, int]] = []
    optional = {id(n) for w in ast.walk(tree) for part in _may_fail(w) for n in ast.walk(part)}
    for node in ast.walk(tree):
        if id(node) in optional:
            continue
        if isinstance(node, ast.Import):
            out += [(alias.name, node.lineno) for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            out.append((node.module, node.lineno))
    return [(module, line) for module, line in out if _py_module_paths(module)]


async def missing_modules(files: Mapping[str, str], read: Read) -> list[str]:
    """Modules of the hub and its tests that are imported and do not exist (live 2.85: a test
    imported topcoat_hub.settings). A module that could not be read is left to the workshop."""
    wanted: list[tuple[str, int, str]] = []
    for path, text in files.items():
        if path.endswith(".py"):
            try:
                tree = parse_python(text)
            except SyntaxError:
                continue
            wanted += [(path, line, module) for module, line in _imported_modules(tree)]
    modules = {m for *_, m in wanted if "." in m}
    looked = modules | {m.rpartition(".")[0] for m in modules}
    need = sorted({c for m in looked for c in _py_module_paths(m)} - set(files))
    texts: dict[str, str | None] = {**(await read(need) if need else {}), **files}

    def gone(module: str) -> bool:
        return all(c in texts and texts[c] is None for c in _py_module_paths(module))

    def there(package: str) -> bool:  # without its parent a miss says nothing
        return any(texts.get(c) is not None for c in _py_module_paths(package))

    again = sorted({c for m in modules if gone(m) for c in _py_module_paths(m)})
    if again:  # the live reader says None for a failed call too: only a second None counts
        texts = {p: t for p, t in texts.items() if p not in again} | dict(await read(again))

    return list(
        dict.fromkeys(
            f"{path}:{line}: there is no module {module!r}"
            for path, line, module in wanted
            if module in modules and gone(module) and there(module.rpartition(".")[0])
        )
    )


async def import_problems(files: Mapping[str, str], read: Read) -> list[str]:
    """What a file of the draft imports that does not exist: a package, a module, or a name its
    module does not define or export. The module is taken from the draft when the draft changes
    it, else from the live code."""

    async def standing(paths: list[str]) -> dict[str, str | None]:
        fresh = [p for p in paths if p not in files]
        live = await read(fresh) if fresh else {}
        return {p: files[p] if p in files else live[p] for p in paths if p in files or p in live}

    problems = await missing_modules(files, read)
    for path, text in files.items():
        problems += await package_problems(path, text, standing)
    return problems + await _name_problems(files, read)


def _named_imports(files: Mapping[str, str]) -> list[tuple[str, int, str, list[str], list[str]]]:
    """``(path, line, module, names, files the module may be)`` of every import by name."""
    wanted: list[tuple[str, int, str, list[str], list[str]]] = []
    for path, text in files.items():
        if path.endswith(".py"):
            try:
                tree = parse_python(text)
            except SyntaxError:
                continue
            for node in tree.body + [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]:
                if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    names = [a.name for a in node.names if a.name != "*"]
                    cands = _py_module_paths(node.module)
                    if names and cands:
                        wanted.append((path, node.lineno, node.module, names, cands))
        elif path.endswith(TS_EXTENSIONS):
            for m in _TS_IMPORT.finditer(text):
                spec = m.group("src")
                if not spec.startswith("."):
                    continue
                _, named = _ts_bindings(m.group("what"))
                if named:
                    line = text.count("\n", 0, m.start()) + 1
                    wanted.append((path, line, spec, named, _ts_candidates(path, spec)))
    return wanted


async def _name_problems(files: Mapping[str, str], read: Read) -> list[str]:
    wanted = _named_imports(files)
    seen: set[tuple[str, int, str]] = set()
    unique = []
    for item in wanted:
        if (item[0], item[1], item[2]) not in seen:
            seen.add((item[0], item[1], item[2]))
            unique.append(item)
    need_set = {c for *_, cands in unique for c in cands if c not in files}
    for path, _, _module, names, cands in unique:
        if path.endswith(".py"):  # a name of a package may be its submodule (topcoat_hub.clock)
            pkg = cands[0].removesuffix(".py")
            need_set |= {f"{pkg}/{n}.py" for n in names} | {f"{pkg}/{n}/__init__.py" for n in names}
    need = sorted(need_set - set(files))
    live = await read(need) if need else {}
    texts: dict[str, str | None] = {**live, **files}
    problems: list[str] = []
    for path, line, module, names, cands in unique:
        found = next(((c, t) for c in cands if (t := texts.get(c)) is not None), None)
        if found is None:
            if all(c in texts for c in cands) and path.endswith(TS_EXTENSIONS):
                problems.append(f"{path}:{line}: there is no module {module!r}")
            continue  # not read: the workshop finds out
        where, text = found
        if where.endswith(".py"):
            defined = _py_defined(text)
            if defined is None:
                continue
            for name in names:
                if name in defined:
                    continue
                if where.endswith("__init__.py"):  # the name may be a submodule of the package
                    pkg = where.rsplit("/", 1)[0]
                    sub = [f"{pkg}/{name}.py", f"{pkg}/{name}/__init__.py"]
                    if any(texts.get(c) is not None for c in sub):
                        continue  # it is one
                    if not all(c in texts for c in sub):
                        continue  # not read: the workshop finds out
                problems.append(
                    f"{path}:{line}: {module} has no {name}"
                    + offered_instead(text, name)
                    + (
                        " (a fake or helper of the tests stands in a test file; write it in "
                        "your test or import it from tests.<file>)"
                        if module.startswith("topcoat_hub") and is_test_file(path)
                        else ""
                    )
                )
        else:
            for name in names:
                if _ts_exports(text, name) is False:
                    problems.append(f"{path}:{line}: {module} does not export {name}")
    return problems


# --- attributes and keyword arguments ------------------------------------------------------------
#
# Live 2026-12-11: after the planner saw the places of the named files, the drafts still failed on
# names that do not exist: ``self._gateway`` in RunService (2.34), ``NodeEvent.created_at`` (the
# column is ``ts``) and ``node_summary(wakerable=...)`` (2.37). mypy in the workshop found them a
# minute later; here they are named in seconds, with the names that do exist. Only what is certain
# is said: a class with a base that cannot be read, a ``__getattr__``, a decorated function or a
# ``**kwargs`` is left to the workshop.

# bases whose attributes are known without reading them (anything else: the class is not judged)
_KNOWN_BASES: dict[str, frozenset[str]] = {
    "object": frozenset(),
    "DeclarativeBase": frozenset({"metadata", "registry", "__table__", "__mapper__"}),
    "Exception": frozenset({"args", "with_traceback", "add_note"}),
    "RuntimeError": frozenset({"args", "with_traceback", "add_note"}),
    "ValueError": frozenset({"args", "with_traceback", "add_note"}),
}
# decorators that leave a function's parameters as they are
_PLAIN_DECORATORS = {"staticmethod", "classmethod", "property", "cache", "lru_cache", "override"}


def _walk_own(node: ast.AST) -> list[ast.AST]:
    """``ast.walk`` without going into a nested class: its ``self`` is another one."""
    out: list[ast.AST] = []
    todo = list(ast.iter_child_nodes(node))
    while todo:
        n = todo.pop()
        out.append(n)
        if not isinstance(n, ast.ClassDef):
            todo.extend(ast.iter_child_nodes(n))
    return out


def _base_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Subscript):  # Generic[T]
        node = node.value
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _own_attrs(cls: ast.ClassDef) -> set[str] | None:
    """The names a class body and its methods bind; ``None`` when they cannot be told."""
    names: set[str] = set()
    for stmt in cls.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(stmt.name)
        elif isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                names.update(n.id for n in ast.walk(target) if isinstance(n, ast.Name))
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            names.add(stmt.target.id)
    if "__getattr__" in names or "__getattribute__" in names:
        return None
    for node in _walk_own(cls):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.ctx, ast.Store)
            and isinstance(node.value, ast.Name)
            and node.value.id in ("self", "cls")
        ):
            names.add(node.attr)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "setattr"
        ):
            return None
    return names


def _class_attrs(
    name: str, classes: Mapping[str, ast.ClassDef], seen: frozenset[str] = frozenset()
) -> set[str] | None:
    """Every attribute of the class ``name`` of a module, its bases in the module included;
    ``None``: a base, a metaclass or the body make it unknowable."""
    cls = classes.get(name)
    if cls is None or name in seen or cls.keywords:
        return None
    own = _own_attrs(cls)
    if own is None:
        return None
    for base in cls.bases:
        bname = _base_name(base)
        if bname is None:
            return None
        if bname in classes:
            inherited = _class_attrs(bname, classes, seen | {name})
            if inherited is None:
                return None
            own |= inherited
        elif bname in _KNOWN_BASES:
            own |= _KNOWN_BASES[bname]
        else:
            return None
    return own


def _classes(tree: ast.Module) -> dict[str, ast.ClassDef]:
    return {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}


def _functions(tree: ast.Module) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    return {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def _keywords_of(
    fn: ast.FunctionDef | ast.AsyncFunctionDef, method: bool = False
) -> set[str] | None:
    """The keyword names ``fn`` takes; ``None``: any (``**kwargs``) or not to be told (a
    decorator that may change them)."""
    for dec in fn.decorator_list:
        if _base_name(dec.func if isinstance(dec, ast.Call) else dec) not in _PLAIN_DECORATORS:
            return None
    if fn.args.kwarg is not None:
        return None
    params = [*fn.args.posonlyargs, *fn.args.args]
    if method and params:
        params = params[1:]
    return {a.arg for a in [*params, *fn.args.kwonlyargs]} - {a.arg for a in fn.args.posonlyargs}


def _dataclass_fields(cls: ast.ClassDef) -> list[tuple[str, bool]] | None:
    """``(name, required)`` of the fields a plain ``@dataclass`` takes in ``__init__``, in order;
    ``None`` when the class is no such dataclass or its constructor cannot be told (a base, an own
    ``__init__``, ``init=False``, a field from a function)."""
    plain = False
    for dec in cls.decorator_list:
        target = dec.func if isinstance(dec, ast.Call) else dec
        if _base_name(target) != "dataclass":
            return None
        if isinstance(dec, ast.Call) and any(k.arg in ("init", "kw_only") for k in dec.keywords):
            return None
        plain = True
    if not plain or cls.bases or cls.keywords:
        return None
    fields: list[tuple[str, bool]] = []
    for stmt in cls.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and stmt.name == "__init__":
            return None
        if not (isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name)):
            continue
        annotation = ast.unparse(stmt.annotation)
        if "InitVar" in annotation:
            return None
        if "ClassVar" in annotation:
            continue  # no field
        required = stmt.value is None
        if isinstance(stmt.value, ast.Call) and _base_name(stmt.value.func) == "field":
            kws = {k.arg: k.value for k in stmt.value.keywords}
            if None in kws:
                return None  # field(**options)
            init = kws.get("init")
            if isinstance(init, ast.Constant) and init.value is False:
                continue
            required = "default" not in kws and "default_factory" not in kws
        fields.append((stmt.target.id, required))
    return fields


def _constructor_problem(fields: list[tuple[str, bool]], call: ast.Call) -> str | None:
    """What is wrong with ``call`` of a dataclass with ``fields`` (None: nothing that can be
    told; a call with ``*args`` or ``**kwargs`` cannot be told)."""
    if any(isinstance(a, ast.Starred) for a in call.args) or any(
        k.arg is None for k in call.keywords
    ):
        return None
    names = [n for n, _ in fields]
    if len(call.args) > len(names):
        return f"takes at most {len(names)} positional arguments, {len(call.args)} given"
    given = set(names[: len(call.args)])
    unknown = [k.arg for k in call.keywords if k.arg not in names]
    if unknown:
        return f"has no field {', '.join(str(u) for u in unknown)}"
    given |= {str(k.arg) for k in call.keywords}
    missing = [n for n, req in fields if req and n not in given]
    if missing:
        return f"misses the required field(s) {', '.join(missing)}"
    return None


def _near(name: str, known: set[str]) -> str:

    close = difflib.get_close_matches(name, sorted(known), n=3, cutoff=0.75)
    return f" (did you mean {', '.join(close)}?)" if close else ""


async def attribute_problems(
    files: Mapping[str, str],
    read: Read,
    before: Mapping[str, str | None] | None = None,
) -> list[str]:
    """Attributes the draft's Python code reads that their class does not have (``self.x`` in a
    method, ``Model.x`` of a class of the hub), and keyword arguments a known function does not
    take. Only lines the draft adds are judged: a fault the live code already has is not its."""
    trees: dict[str, ast.Module] = {}
    for path, text in files.items():
        if path.endswith(".py"):
            try:
                trees[path] = parse_python(text)
            except SyntaxError:
                continue  # reported on its own
    # the hub modules the draft's files import names or modules from
    bound: dict[str, dict[str, tuple[str, str | None]]] = {}  # path -> local -> (module, name)
    modules: set[str] = set()
    for path, tree in trees.items():
        local: dict[str, tuple[str, str | None]] = {}
        for stmt in tree.body:
            if isinstance(stmt, ast.ImportFrom) and stmt.level == 0 and stmt.module:
                for a in stmt.names:
                    if stmt.module.startswith("topcoat_hub"):
                        if stmt.module == "topcoat_hub":  # from topcoat_hub import views
                            local[a.asname or a.name] = (f"topcoat_hub.{a.name}", None)
                            modules.add(f"topcoat_hub.{a.name}")
                        else:
                            local[a.asname or a.name] = (stmt.module, a.name)
                            modules.add(stmt.module)
            elif isinstance(stmt, ast.Import):
                for a in stmt.names:
                    if a.name.startswith("topcoat_hub.") and a.asname:
                        local[a.asname] = (a.name, None)
                        modules.add(a.name)
        bound[path] = local
    wanted = {m: _py_module_paths(m)[0] for m in modules if _py_module_paths(m)}
    need = sorted(p for p in wanted.values() if p not in files)
    live = await read(need) if need else {}
    texts = {**live, **files}
    parsed: dict[str, ast.Module] = {}
    for module, mpath in wanted.items():
        source = texts.get(mpath)
        if source is None:
            continue
        try:
            parsed[module] = parse_python(source)
        except SyntaxError:
            continue

    def lookup(path: str, local: str) -> tuple[ast.Module, str | None] | None:
        """The module tree and the name a local name stands for (None: the module itself)."""
        where = bound[path].get(local)
        if where is None or where[0] not in parsed:
            return None
        return parsed[where[0]], where[1]

    def defined_in(path: str, local: str) -> str:
        """`` (defined in hub/src/...)`` for a name a file imports from the hub: the next plan
        reads that file's places (project_runs._named_places takes paths from the feedback), so a
        new parameter can be added where it belongs (live 2026-12-11, 2.37)."""
        where = bound[path].get(local)
        mpath = wanted.get(where[0]) if where else None
        return f" (defined in {mpath})" if mpath else ""

    problems: list[str] = []
    for path, tree in trees.items():
        old = before.get(path) if before else None
        kept = set(old.splitlines()) if old is not None else set()
        lines = files[path].splitlines()

        def add(
            line: int,
            text: str,
            _lines: list[str] = lines,
            _kept: set[str] = kept,
            _path: str = path,
        ) -> None:
            if 0 < line <= len(_lines) and _lines[line - 1] in _kept:
                return  # a line the live code has: not the draft's
            problems.append(f"{_path}:{line}: {text}")

        own_classes = _classes(tree)
        own_functions = _functions(tree)
        # self.x in the methods of the file's classes
        for cname, cls in own_classes.items():
            attrs = _class_attrs(cname, own_classes)
            for meth in cls.body:
                if not isinstance(meth, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if not meth.args.args or any(
                    _base_name(d) == "staticmethod" for d in meth.decorator_list
                ):
                    continue
                me = meth.args.args[0].arg
                for node in _walk_own(meth):
                    if not (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)):
                        continue
                    if node.value.id != me or not isinstance(node.ctx, ast.Load):
                        continue
                    if (
                        attrs is not None
                        and not node.attr.startswith("__")
                        and (node.attr not in attrs)
                    ):
                        add(
                            node.lineno,
                            f"{cname} has no attribute {node.attr}{_near(node.attr, attrs)}",
                        )
        for node in ast.walk(tree):
            # Model.x of a class the file imports from the hub
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and isinstance(node.ctx, ast.Load)
                and not node.attr.startswith("__")
            ):
                found = lookup(path, node.value.id)
                if found is not None and found[1] is not None:
                    classes = _classes(found[0])
                    if found[1] in classes:
                        attrs = _class_attrs(found[1], classes)
                        if attrs is not None and node.attr not in attrs:
                            add(
                                node.lineno,
                                f"{found[1]} has no attribute {node.attr}"
                                + (
                                    _near(node.attr, attrs)
                                    or class_companions(found[0], found[1], attrs)
                                )
                                + defined_in(path, node.value.id),
                            )
            # keyword arguments of a known function
            if not isinstance(node, ast.Call):
                continue
            # a dataclass of the file or of the hub built with fields it does not have, or
            # without one it needs (live 2026-12-11, 2.48: five drafts built fix_steps.Plan
            # wrong, each found only by a workshop run of seven minutes)
            built: ast.ClassDef | None = None
            cls_label, cls_source = "", ""
            if isinstance(node.func, ast.Name):
                if node.func.id in own_classes:
                    built, cls_label = own_classes[node.func.id], node.func.id
                else:
                    found = lookup(path, node.func.id)
                    if found is not None and found[1] is not None:
                        built, cls_label = _classes(found[0]).get(found[1]), found[1]
                        cls_source = defined_in(path, node.func.id)
            elif isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                found = lookup(path, node.func.value.id)
                if found is not None and found[1] is None:  # module.Class(...)
                    built = _classes(found[0]).get(node.func.attr)
                    cls_label = f"{node.func.value.id}.{node.func.attr}"
                    cls_source = defined_in(path, node.func.value.id)
            fields = _dataclass_fields(built) if built is not None else None
            if fields is not None:
                wrong = _constructor_problem(fields, node)
                if wrong:
                    shown = ", ".join(n if req else f"{n}=…" for n, req in fields)
                    add(
                        node.lineno,
                        f"{cls_label}(...) {wrong} (its fields: {shown}){cls_source}",
                    )
                continue
            given = [k for k in node.keywords if k.arg is not None]
            if not given:
                continue
            fn: ast.FunctionDef | ast.AsyncFunctionDef | None = None
            label = ""
            source = ""  # where an imported function is defined
            method = False
            func = node.func
            if isinstance(func, ast.Name):
                if func.id in own_functions:
                    fn, label = own_functions[func.id], func.id
                else:
                    found = lookup(path, func.id)
                    if found is not None and found[1] is not None:
                        fn, label = _functions(found[0]).get(found[1]), found[1]
                        source = defined_in(path, func.id)
            elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                found = lookup(path, func.value.id)
                if found is not None and found[1] is None:  # module.function(...)
                    fn, label = _functions(found[0]).get(func.attr), f"{func.value.id}.{func.attr}"
                    source = defined_in(path, func.value.id)
                elif func.value.id == "self":  # a method of the class it stands in
                    for cname, cls in own_classes.items():
                        if cls.lineno <= node.lineno <= (cls.end_lineno or cls.lineno):
                            if node not in _walk_own(cls):  # in a class nested in it
                                break
                            if _class_attrs(cname, own_classes) is None:
                                break
                            meths = {
                                m.name: m
                                for m in cls.body
                                if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
                            }
                            fn, label, method = meths.get(func.attr), f"{cname}.{func.attr}", True
                            break
            if fn is None:
                continue
            takes = _keywords_of(fn, method)
            if takes is None:
                continue
            for kw in given:
                if kw.arg not in takes:
                    add(
                        node.lineno,
                        f"{label}() takes no keyword argument {kw.arg}"
                        f" (it takes: {', '.join(sorted(takes)) or 'none'}){source}",
                    )

    def place(problem: str) -> tuple[str, int]:  # in the order of the code, file by file
        path, line, _ = problem.split(":", 2)
        return path, int(line)

    return sorted(dict.fromkeys(problems), key=place)


def _flat(doc: Any, prefix: str = "") -> set[str]:
    if not isinstance(doc, dict):
        return {prefix}
    out: set[str] = set()
    for key, value in doc.items():
        out |= _flat(value, f"{prefix}.{key}" if prefix else key)
    return out


async def catalogue_problems(files: Mapping[str, str], read: Read) -> list[str]:
    """The English and German catalogues must have the same keys (a CI test fails otherwise)."""
    if not any(p in files for p in CATALOGUES):
        return []
    live = await read([p for p in CATALOGUES if p not in files])
    texts = {**live, **files}
    try:
        en, de = (_flat(json.loads(texts[p] or "")) for p in CATALOGUES)
    except (KeyError, ValueError):
        return []  # a syntax problem is reported on its own
    problems = []
    for here, there, missing in ((en, de, "de"), (de, en, "en")):
        gone = sorted(here - there)
        if gone:
            problems.append(
                f"web/src/i18n/{missing}.json lacks {len(gone)} key(s) the other catalogue has: "
                + ", ".join(gone[:MAX_LISTED])
            )
    return problems


# --- the draft ----------------------------------------------------------------------------------


def file_problems(
    path: str, text: str, *, new: bool = False, before: str | None = None
) -> list[str]:
    """What is wrong with one finished file by itself (``new``: a file the draft writes, where a
    test that reads source text is refused; an existing test may do so for a reason). ``before``:
    the live text; a fault it already had is not the draft's."""
    had = set()
    if before is not None:
        had = {
            p.split(": ", 1)[1]
            for p in syntax_problems(path, before) + unused_imports(path, before)
        }
    added = text.splitlines()
    if (
        before is not None
    ):  # only what the draft adds: a line the live file has is committed already
        kept = set(before.splitlines())
        added = [ln for ln in added if ln not in kept]
    found = [
        *_marker_problems(path, text, before),
        *syntax_problems(path, text),
        *unused_imports(path, text),
        *(source_text_tests(path, text) if new else []),
        *secret_lookalikes(path, added),
    ]
    found = [p for p in found if p.split(": ", 1)[1] not in had]
    return found + doubled_definitions(path, text, before)


# --- new services nobody builds -------------------------------------------------------------------

UNWIRED = "is never constructed"


def unwired_problems(files: Mapping[str, str], new: set[str] | frozenset[str]) -> list[str]:
    """A class with an ``__init__`` that the draft writes in a new module and that no code of the
    draft, tests aside, ever uses beyond a type: it would never run (live 2026-12-12, 2.54: green
    tests, and ``SheetTools`` was built nowhere). Only code the draft writes is read, which is all
    there is: the module is new."""
    uses: set[str] = set()
    for path, text in files.items():
        if not path.endswith(".py") or is_test_file(path):
            continue
        try:
            tree = parse_python(text)
        except SyntaxError:
            return []
        typed: set[int] = set()
        for node in ast.walk(tree):
            hints = []
            if isinstance(node, (ast.arg, ast.AnnAssign)):
                hints.append(node.annotation)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                hints.append(node.returns)
            for hint in hints:
                if hint is not None:
                    typed.update(id(n) for n in ast.walk(hint))
        uses |= {
            n.id
            for n in ast.walk(tree)
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and id(n) not in typed
        }
        uses |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    problems: list[str] = []
    for path in sorted(new):
        written = files.get(path)
        if written is None or not path.startswith("hub/src/") or not path.endswith(".py"):
            continue
        try:
            tree = parse_python(written)
        except SyntaxError:
            continue
        for cls in tree.body:
            if (
                isinstance(cls, ast.ClassDef)
                and not cls.bases
                and not cls.decorator_list
                and any(isinstance(f, ast.FunctionDef) and f.name == "__init__" for f in cls.body)
                and cls.name not in uses
            ):
                problems.append(
                    f"{path}:{cls.lineno}: the class {cls.name} {UNWIRED}: no code outside the "
                    "tests builds it, so it never runs. Plan the step that builds it and passes it "
                    "on where its peers are built (the application is put together in "
                    "hub/src/topcoat_hub/main.py)."
                )
    return problems


# --- new parameters nobody passes ---------------------------------------------------------------

NEVER_PASSED = "is passed by no caller"
# a parameter with one of these, as its default or in ``Annotated``: FastAPI calls the function (a
# dependency has no decorator) and fills its parameters from the request
_FILLED_BY_FASTAPI = frozenset(
    {"Body", "Cookie", "Depends", "File", "Form", "Header", "Path", "Query", "Security"}
)


def _fastapi_calls(args: ast.arguments) -> bool:
    parts = [*args.defaults, *(d for d in args.kw_defaults if d)]
    parts += [
        a.annotation for a in [*args.posonlyargs, *args.args, *args.kwonlyargs] if a.annotation
    ]
    return any(
        isinstance(n, ast.Call) and _base_name(n.func) in _FILLED_BY_FASTAPI
        for part in parts
        for n in ast.walk(part)
    )


def _functions_by_name(tree: ast.Module) -> dict[str, tuple[ast.arguments, ast.stmt, str, bool]]:
    """``name`` / ``Class.name`` -> (arguments, node, the name a call uses, a method), of the
    functions whose parameters only their callers fill: no decorator that hands them in, no
    dependency FastAPI calls, and no method of a class with a base (another caller knows the
    interface)."""
    out: dict[str, tuple[ast.arguments, ast.stmt, str, bool]] = {}
    for top in tree.body:
        cls = top if isinstance(top, ast.ClassDef) else None
        if cls is not None and (cls.bases or cls.decorator_list):
            continue
        for fn in cls.body if cls is not None else [top]:
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            decorators = {_base_name(d) for d in fn.decorator_list}
            if decorators - _PLAIN_DECORATORS or _fastapi_calls(fn.args):
                continue
            called = cls.name if cls is not None and fn.name == "__init__" else fn.name
            method = cls is not None and "staticmethod" not in decorators
            name = f"{cls.name}.{fn.name}" if cls is not None else fn.name
            out[name] = (fn.args, fn, called, method)
    return out


def _added_parameters(
    had: ast.arguments, args: ast.arguments, method: bool
) -> list[tuple[str, int, ast.expr]]:
    """``(name, position in a call or -1, default)`` of the parameters with a default that
    ``args`` has and ``had`` has not, and that no call written for ``had`` can fill: one that took
    ``**`` took every name, and a renamed parameter still gets the values of its place. One put
    before a parameter that is still there is no renamed one."""
    if had.kwarg is not None:
        return []
    places = [a.arg for a in [*had.posonlyargs, *had.args]]
    known = {*places, *(a.arg for a in had.kwonlyargs)}
    positional = [*args.posonlyargs, *args.args]
    now = {a.arg for a in [*positional, *args.kwonlyargs]}
    first = len(positional) - len(args.defaults)
    added = [
        (a.arg, i - method, d)
        for i, (a, d) in enumerate(zip(positional[first:], args.defaults, strict=True), first)
        if had.vararg is None and (i >= len(places) or places[i] in now)
    ]
    added += [(a.arg, -1, d) for a, d in zip(args.kwonlyargs, args.kw_defaults, strict=True) if d]
    return [entry for entry in added if entry[0] not in known]


def _switched_off(default: ast.expr) -> bool:
    """Whether a default says "nothing given": ``None``, ``False``, 0 or something empty. With any
    other value the parameter works without a caller (``first=3.0`` of ``AutoEmbedder.watch``)."""
    if isinstance(default, ast.Constant):
        return not default.value
    if isinstance(default, (ast.Tuple, ast.List)):
        return not default.elts
    if isinstance(default, ast.Dict):
        return not default.keys
    return (
        isinstance(default, ast.Call)
        and not default.args
        and not default.keywords
        and _base_name(default.func) in {"dict", "frozenset", "list", "set", "tuple"}
    )


def _imported_as(tree: ast.Module) -> dict[str, str]:
    """The names a module imports under another name -> the name each has at home."""
    return {
        alias.asname: alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
        if alias.asname
    }


_OWN_CLASS = frozenset({"cls", "type(self)", "self.__class__"})


def _calls_by_name(tree: ast.Module) -> list[tuple[str, ast.Call]]:
    """The calls of a module with the name of what they call: an import under another name as the
    name it has at home, and ``cls(...)`` or ``type(self)(...)`` in a class as the class."""
    home = _imported_as(tree)
    own = {
        id(call.func): cls.name
        for cls in ast.walk(tree)
        if isinstance(cls, ast.ClassDef)
        for call in _walk_own(cls)
        if isinstance(call, ast.Call) and ast.unparse(call.func) in _OWN_CLASS
    }
    out: list[tuple[str, ast.Call]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = own.get(id(node.func)) or _base_name(node.func)
            if isinstance(node.func, ast.Name):
                name = home.get(name or "", name)
            if name:
                out.append((name, node))
    return out


def _dead_parameters(
    files: Mapping[str, str], before: Mapping[str, str | None]
) -> list[tuple[str, str, str]]:
    """``(name a call uses, parameter, problem)`` of :func:`unpassed_parameters`, as far as the
    files of the draft tell."""
    trees: dict[str, ast.Module] = {}
    for path, text in files.items():
        if path.endswith(".py") and not is_test_file(path):
            try:
                trees[path] = parse_python(text)
            except SyntaxError:
                return []  # reported on its own
    calls: dict[str, list[ast.Call]] = {}
    handed_on: set[str] = set()  # read but not called: a callback, whose calls are not seen
    for tree in trees.values():
        called: set[int] = set()
        for callee, call in _calls_by_name(tree):
            calls.setdefault(callee, []).append(call)
            called.add(id(call.func))
        names = {
            name
            for node in ast.walk(tree)
            if isinstance(node, (ast.Name, ast.Attribute))
            and isinstance(node.ctx, ast.Load)
            and id(node) not in called
            and (name := _base_name(node))
        }
        home = _imported_as(tree)
        handed_on |= names | {home[n] for n in names if n in home}
    dead: list[tuple[str, str, str]] = []
    for path, tree in trees.items():
        was = before.get(path)
        if not was or not path.startswith(HUB_SRC):
            continue
        try:
            old = _functions_by_name(parse_python(was))
        except SyntaxError:
            continue
        for name, (args, fn, called_as, method) in _functions_by_name(tree).items():
            if name not in old or called_as in handed_on:
                continue
            for arg, index, default in _added_parameters(old[name][0], args, method):
                if not _switched_off(default):
                    continue
                if any(
                    any(k.arg in (arg, None) for k in call.keywords)
                    or any(isinstance(a, ast.Starred) for a in call.args)
                    or (index >= 0 and len(call.args) > index)
                    for call in calls.get(called_as, [])
                ):
                    continue
                problem = (
                    f"{path}:{fn.lineno}: the new parameter {arg} of {name} {NEVER_PASSED}: "
                    "outside the tests nothing sets it, so the change has no effect. Change the "
                    "place that calls it, too, or compute the value inside the function."
                )
                dead.append((called_as, arg, problem))
    return dead


MAX_CALLERS_READ = 20  # files; a name called in more of them says too little about who calls it


async def _live_code_passes(
    callee: str, arg: str, files: Mapping[str, str], read: Read, search: Search
) -> bool:
    """Whether a file the draft leaves alone calls ``callee`` with ``arg`` or with ``**``: a draft
    may add the very parameter a call already names (a ``TypeError`` so far), or a field to the
    dict or model a call hands on whole."""
    found = await search(rf"(^|[^A-Za-z0-9_]){callee}\(", HUB_SRC.rstrip("/"))
    others = [p for p in found if p.endswith(".py") and p not in files]
    if len(others) > MAX_CALLERS_READ:
        return True
    texts = await read(others) if others else {}
    for text in texts.values():
        try:
            tree = parse_python(text or "")
        except SyntaxError:
            continue
        for name, call in _calls_by_name(tree):
            if name == callee and any(k.arg in (arg, None) for k in call.keywords):
                return True
    return False


async def unpassed_parameters(
    files: Mapping[str, str],
    before: Mapping[str, str | None],
    read: Read,
    search: Search | None = None,
) -> list[str]:
    """A parameter the draft adds to a function the live code has, whose default says "nothing
    given" and that no code, tests aside, passes: the change never takes effect (live 2026-12-25,
    DF3). ``search`` finds the callers the draft leaves alone."""
    return [
        problem
        for callee, arg, problem in _dead_parameters(files, before)
        if search is None or not await _live_code_passes(callee, arg, files, read, search)
    ]


# --- new web files nobody imports ---------------------------------------------------------------

_WEB_CODE = (".ts", ".tsx")


def unimported_web_files(files: Mapping[str, str], new: set[str] | frozenset[str]) -> list[str]:
    """New code files under ``web/src/`` that no file of the draft imports. The workshop's web gate
    (knip) refuses them as "Unused files", and a file nothing imports does nothing: the draft goes
    on without them (live 2026-12-16, 2.58: a new ChatMessage.tsx no step wired in turned three
    otherwise whole drafts red). The file is new, so only the draft's own files can import it."""
    out: list[str] = []
    for path in sorted(new):
        if not path.startswith("web/src/") or not path.endswith(_WEB_CODE):
            continue
        if is_test_file(path):
            continue  # nothing imports a test: vitest finds it by its name
        stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        imported = re.compile(
            r"""(?:from|import)\s*\(?\s*["'][^"']*/"""
            + re.escape(stem)
            + r"""(?:\.tsx?|\.js)?["']"""
        )
        if not any(imported.search(text) for other, text in files.items() if other != path):
            out.append(path)
    return out


async def draft_problems(
    files: Mapping[str, str],
    read: Read,
    new: frozenset[str] | set[str] = frozenset(),
    before: Mapping[str, str | None] | None = None,
    *,
    whole: bool = True,
    search: Search | None = None,
) -> list[str]:
    """Every problem of the draft's files as they will stand (``files``: path -> text after the
    draft; ``new``: the paths it creates; ``before``: their live texts). ``read`` gives live texts
    of the modules they import. ``whole``: False when a file the draft edits could not be read and
    is missing from ``files``; what only the whole draft can show is not checked then.
    ``search`` finds live files by a pattern."""
    problems: list[str] = []
    for path, text in files.items():
        was = (before or {}).get(path)
        problems += file_problems(path, text, new=path in new, before=was)
        # what the workshop's ruff refuses for certain, over the WHOLE draft: the checks after the
        # steps see only this round's steps (live 2026-12-16: a draft built on an earlier one used
        # GatewayError without importing it; its steps had nothing to do, nothing was checked)
        known = await importable_names(path, text, files, read) if path.endswith(".py") else {}
        problems += new_undefined_names(path, text, was, known)
        problems += draft_lint.new_ruff_problems(path, text, was)
    problems += await import_problems(files, read)
    problems += await attribute_problems(files, read, before)
    problems += await catalogue_problems(files, read)
    problems += unwired_problems(files, new)
    if whole:  # the file that is missing may be the one that passes it
        problems += await unpassed_parameters(files, before or {}, read, search)
    return problems
