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
import json
import posixpath
import re
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

Read = Callable[[list[str]], Awaitable[dict[str, str | None]]]

CATALOGUES = ("web/src/i18n/en.json", "web/src/i18n/de.json")
HUB_SRC = "hub/src/"
HUB_TESTS = "hub/tests/"
TS_EXTENSIONS = (".ts", ".tsx")
MAX_LISTED = 8


def is_test_file(path: str) -> bool:
    name = posixpath.basename(path)
    return (path.startswith(HUB_TESTS) and name.startswith("test_") and name.endswith(".py")) or (
        path.startswith("web/") and re.search(r"\.test\.tsx?$", name) is not None
    )


# --- one file ------------------------------------------------------------------------------------


def syntax_problems(path: str, text: str) -> list[str]:
    """A Python file that does not parse; a JSON file that does not parse or has a key twice."""
    if path.endswith(".py"):
        try:
            compile(text, path, "exec", dont_inherit=True)
        except SyntaxError as exc:
            return [f"{path}:{exc.lineno}: syntax error: {exc.msg}"]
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
            tree = ast.parse(text)
        except SyntaxError:
            return []
        for name, _, line, _ in _py_imports(tree):
            if "noqa" in (lines[line - 1] if line <= len(lines) else ""):
                continue
            if name != "annotations" and _word_count(text, name) <= 1:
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
        tree = ast.parse(text)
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


async def import_problems(files: Mapping[str, str], read: Read) -> list[str]:
    """Names a file of the draft imports that their module does not define or export. The module
    is taken from the draft when the draft changes it, else from the live code."""
    wanted: list[tuple[str, int, str, list[str], list[str]]] = []
    for path, text in files.items():
        if path.endswith(".py"):
            try:
                tree = ast.parse(text)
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
    seen: set[tuple[str, int, str]] = set()
    unique = []
    for item in wanted:
        if (item[0], item[1], item[2]) not in seen:
            seen.add((item[0], item[1], item[2]))
            unique.append(item)
    need = sorted({c for *_, cands in unique for c in cands if c not in files})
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
                submodule = where.rsplit("/", 1)[0] + f"/{name}.py"
                if name not in defined and not (
                    where.endswith("__init__.py") and texts.get(submodule) is not None
                ):
                    problems.append(
                        f"{path}:{line}: {module} has no {name}"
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
    found = [
        *syntax_problems(path, text),
        *unused_imports(path, text),
        *(source_text_tests(path, text) if new else []),
    ]
    return [p for p in found if p.split(": ", 1)[1] not in had]


async def draft_problems(
    files: Mapping[str, str],
    read: Read,
    new: frozenset[str] | set[str] = frozenset(),
    before: Mapping[str, str | None] | None = None,
) -> list[str]:
    """Every problem of the draft's files as they will stand (``files``: path -> text after the
    draft; ``new``: the paths it creates; ``before``: their live texts). ``read`` gives live texts
    of the modules they import."""
    problems: list[str] = []
    for path, text in files.items():
        problems += file_problems(path, text, new=path in new, before=(before or {}).get(path))
    problems += await import_problems(files, read)
    problems += await catalogue_problems(files, read)
    return problems
