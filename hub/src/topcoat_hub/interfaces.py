"""The interface sheet of a fix step: what the code a step writes may use, as it stands.

Live 2026-12-12 (issues 2.53, 2.54, ~45 drafts in six hours): most red rounds were interfaces the
writer could not see. A step is shown 60 lines around its anchor, so a method deep in ``FixService``
never saw ``__init__`` and invented ``self._node_service``, ``self.gateway`` and ``self._sleep``;
a new module built ``ToolError("...")`` although it takes ``(code, message)``. Each such guess cost
a workshop round (a model run, a minute of quick check, often seven minutes of suite and the queue
behind it), and the repair, shown only the first 40 lines of the class, guessed the same twice more.

Here the hub writes down, from the texts alone, the outline of the class a step works in (every
attribute its methods bind, every method's signature) and the signatures of the hub names the shown
code and the step's order use (a class with its constructor and attributes, a function with its
parameters). The same outline is what a repair is shown of a class an error names.

Pure functions plus one ``read`` of the modules named; no model, no network.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Awaitable, Callable, Mapping

from topcoat_hub.code_symbols import parse_python

Read = Callable[[list[str]], Awaitable[dict[str, str | None]]]

SHEET_CHARS = 6000  # the whole sheet of one step, at most
MAX_NAMES = 12  # hub names looked up for one step
LINE_CHARS = 160  # one line of an outline
MAX_ATTRS = 40
MAX_METHODS = 45
_WORD = re.compile(r"\b[A-Za-z_]\w*\b")

AGENTS_FILE = "AGENTS.md"
AGENTS_CHARS = 4000  # the house rules of one step, at most
# the sections of an AGENTS.md a step is shown; the rest (layout, checklists) is for people
AGENTS_SECTIONS = ("Conventions", "Code rules", "Don'ts", "Rules", "The format")


def _cut(line: str) -> str:
    line = line.rstrip()
    return line if len(line) <= LINE_CHARS else line[: LINE_CHARS - 1] + "…"


def _parse(text: str) -> ast.Module | None:
    try:
        return parse_python(text)
    except SyntaxError:
        return None


def _signature(fn: ast.FunctionDef | ast.AsyncFunctionDef, indent: str = "") -> str:
    """``def name(params) -> returns`` in one line, as ``ast`` reads it (no body)."""
    head = "async def" if isinstance(fn, ast.AsyncFunctionDef) else "def"
    ret = f" -> {ast.unparse(fn.returns)}" if fn.returns is not None else ""
    decos = [
        d.id
        for d in fn.decorator_list
        if isinstance(d, ast.Name) and d.id in ("staticmethod", "classmethod", "property")
    ]
    pre = "".join(f"@{d} " for d in decos)
    return _cut(f"{indent}{pre}{head} {fn.name}({ast.unparse(fn.args)}){ret}")


def _first_doc_line(node: ast.AST) -> str:
    doc = ast.get_docstring(node, clean=True) if isinstance(node, _DOCUMENTED) else None
    return doc.strip().splitlines()[0] if doc else ""


_DOCUMENTED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)


def _walk_own(node: ast.AST) -> list[ast.AST]:
    """``ast.walk`` without going into a nested class (its ``self`` is another one)."""
    out: list[ast.AST] = []
    todo = list(ast.iter_child_nodes(node))
    while todo:
        n = todo.pop()
        out.append(n)
        if not isinstance(n, ast.ClassDef):
            todo.extend(ast.iter_child_nodes(n))
    return out


def _bound_attrs(cls: ast.ClassDef, lines: list[str]) -> list[str]:
    """``self.x = …`` of the class's methods, each attribute once (where it is first bound, in
    the order of the file), with the line that binds it."""
    seen: dict[str, tuple[int, str]] = {}
    for meth in cls.body:
        if not isinstance(meth, (ast.FunctionDef, ast.AsyncFunctionDef)) or not meth.args.args:
            continue
        me = meth.args.args[0].arg
        for node in _walk_own(meth):
            targets: list[ast.expr] = []
            if isinstance(node, ast.Assign):
                targets = list(node.targets)
            elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
                targets = [node.target]
            for t in targets:
                for a in ast.walk(t):
                    if (
                        isinstance(a, ast.Attribute)
                        and isinstance(a.value, ast.Name)
                        and a.value.id == me
                        and a.attr not in seen
                    ):
                        text = lines[a.lineno - 1].strip() if a.lineno <= len(lines) else ""
                        seen[a.attr] = (a.lineno, f"{meth.name}: {text}")
    return [
        _cut(f"    self.{name}  # {where}")
        for name, (_, where) in sorted(seen.items(), key=lambda kv: kv[1][0])
    ]


def class_outline(text: str, name: str) -> str | None:
    """The outline of the top-level class ``name``: its head, its class-level fields, every
    attribute its methods bind, every method's signature. ``None``: no such class or no parse."""
    tree = _parse(text)
    if tree is None:
        return None
    cls = next((n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == name), None)
    if cls is None:
        return None
    lines = text.splitlines()
    bases = ", ".join(ast.unparse(b) for b in [*cls.bases, *cls.keywords])
    decos = [f"@{ast.unparse(d)}" for d in cls.decorator_list]
    out = [*decos, f"class {cls.name}({bases}):" if bases else f"class {cls.name}:"]
    doc = _first_doc_line(cls)
    if doc:
        out.append(_cut(f'    """{doc}"""'))
    fields = []
    for stmt in cls.body:
        if isinstance(stmt, (ast.AnnAssign, ast.Assign)):
            fields.append(_cut("    " + lines[stmt.lineno - 1].strip()))
    attrs = _bound_attrs(cls, lines)
    methods = [
        _signature(m, "    ")
        for m in cls.body
        if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    if fields:
        out += ["    # fields", *fields[:MAX_ATTRS]]
    if attrs:
        out += ["    # attributes its methods bind (use only these, or bind a new one in __init__)"]
        out += attrs[:MAX_ATTRS]
    if methods:
        out += ["    # methods", *methods[:MAX_METHODS]]
        if len(methods) > MAX_METHODS:
            out.append(f"    # … and {len(methods) - MAX_METHODS} more methods")
    return "\n".join(out)


def function_outline(text: str, name: str) -> str | None:
    """The signature of the top-level function ``name`` and the first line of its docstring."""
    tree = _parse(text)
    if tree is None:
        return None
    fn = next(
        (
            n
            for n in tree.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name
        ),
        None,
    )
    if fn is None:
        return None
    doc = _first_doc_line(fn)
    return _signature(fn) + (f"\n    {_cut(doc)}" if doc else "")


MODULE_LINES = 40  # lines of a module's outline


def module_outline(text: str) -> str | None:
    """What a module offers at its top level: each function's signature, each class's head with
    its methods' signatures. ``None``: no parse. Shown for a name the code imports from a module
    that does not define it (live 2026-12-15, 2.56: ``from topcoat_hub.sheets.chords import
    transpose``; the mend saw nothing of chords.py and could not find ``Chord.transpose``)."""
    tree = _parse(text)
    if tree is None:
        return None
    out: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith(
            "_"
        ):
            out.append(_signature(node))
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            bases = ", ".join(ast.unparse(b) for b in node.bases)
            out.append(f"class {node.name}({bases}):" if bases else f"class {node.name}:")
            out += [
                _signature(m, "    ")
                for m in node.body
                if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
                and (not m.name.startswith("_") or m.name == "__init__")
            ]
    if len(out) > MODULE_LINES:
        out = [*out[:MODULE_LINES], "…"]
    return "\n".join(out) if out else None


def outline(text: str, name: str) -> str | None:
    """The outline of a top-level class or function ``name`` of a Python text."""
    return class_outline(text, name) or function_outline(text, name)


def enclosing_class(text: str, line: int) -> str | None:
    """The top-level class the 0-based ``line`` stands in, ``None`` outside of one."""
    tree = _parse(text)
    if tree is None:
        return None
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            first = min([node.lineno, *(d.lineno for d in node.decorator_list)]) - 1
            if first <= line < (node.end_lineno or node.lineno):
                return node.name
    return None


def module_path(module: str) -> str:
    return "hub/src/" + module.replace(".", "/") + ".py"


def hub_imports(text: str) -> dict[str, tuple[str, str | None]]:
    """``local name -> (module path, name in it)`` of a Python file's hub imports (by ``ast``, so
    an import in parentheses over several lines counts too). ``from topcoat_hub import x`` binds
    the module: its name is ``None``."""
    tree = _parse(text)
    if tree is None:
        return {}
    out: dict[str, tuple[str, str | None]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module == "topcoat_hub":
                for a in node.names:
                    out[a.asname or a.name] = (module_path(f"topcoat_hub.{a.name}"), None)
            elif node.module.startswith("topcoat_hub."):
                for a in node.names:
                    out[a.asname or a.name] = (module_path(node.module), a.name)
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name.startswith("topcoat_hub.") and a.asname:
                    out[a.asname] = (module_path(a.name), None)
    return out


def used_hub_names(
    code: str, imports: Mapping[str, tuple[str, str | None]]
) -> list[tuple[str, str, str]]:
    """``(shown name, module path, name in it)`` for the hub names ``code`` uses, in the order it
    first uses them: an imported class or function by its name, ``module.Name`` of an imported
    module by its attribute."""
    found: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    for m in re.finditer(r"\b([A-Za-z_]\w*)(?:\.([A-Za-z_]\w*))?", code):
        local, attr = m.group(1), m.group(2)
        where = imports.get(local)
        if where is None:
            continue
        path, name = where
        if name is None:  # a module: what of it is used
            if not attr:
                continue
            shown, name = f"{local}.{attr}", attr
        else:
            shown = local
        if (path, name) not in seen:
            seen.add((path, name))
            found.append((shown, path, name))
    return found


async def sheet(
    path: str,
    text: str,
    line: int | None,
    order: str,
    shown: str,
    read: Read,
    state: Mapping[str, str | None] | None = None,
) -> str:
    """The interface sheet of a step that works in ``path`` (its text ``text`` as the steps before
    left it) at the 0-based ``line`` (``None``: a new file): the outline of the class it stands
    in, and the outlines of the hub names that ``shown`` (the code the step is shown) and
    ``order`` (what it is told to do) use. ``state``: files as the steps before left them, read
    before the live code. ``""`` when there is nothing to show (no Python, nothing found)."""
    if not path.endswith(".py"):
        return ""
    parts: list[str] = []
    own = enclosing_class(text, line) if line is not None and text else None
    if own:
        got = class_outline(text, own)
        if got:
            parts.append(f"### The class this step works in ({path})\n{got}")
    imports = hub_imports(text)
    wanted = [
        (shown_name, mpath, name)
        for shown_name, mpath, name in used_hub_names(f"{shown}\n{order}", imports)
        if not (mpath == path and name == own)
    ][:MAX_NAMES]
    # names of the file itself the order or the code uses (a sibling class, a helper)
    if text:
        tree = _parse(text)
        if tree is not None:
            words = set(_WORD.findall(f"{shown}\n{order}"))
            for node in tree.body:
                if (
                    isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name in words
                    and node.name != own
                    and len(wanted) < MAX_NAMES
                ):
                    wanted.append((node.name, path, node.name))
    state = state or {}
    need = sorted({p for _, p, _ in wanted if p != path and state.get(p) is None})
    live = await read(need) if need else {}
    for shown_name, mpath, name in wanted:
        source = text if mpath == path else (state.get(mpath) or live.get(mpath))
        if not source:
            continue
        got = outline(source, name)
        if got:
            parts.append(f"### {shown_name} ({mpath})\n{got}")
        elif mpath != path and (offered := module_outline(source)):
            # a name its module does not have: what the module has instead
            parts.append(
                f"### {mpath} has no {name}; it offers (use one of these, or nothing from it)\n"
                f"{offered}"
            )
    if not parts:
        return ""
    head = (
        "## Interfaces, as the code has them: use exactly these attributes, parameters and "
        "fields; a name that is not here does not exist"
    )
    body = "\n\n".join(parts)
    if len(body) > SHEET_CHARS:
        body = body[:SHEET_CHARS].rsplit("\n", 1)[0] + "\n…"
    return f"{head}\n{body}"


def agents_paths(path: str) -> list[str]:
    """The ``AGENTS.md`` files that apply to ``path``, nearest folder first, the root's last."""
    parts = path.split("/")[:-1]
    return ["/".join([*parts[:i], AGENTS_FILE]) for i in range(len(parts), -1, -1)]


def agents_rules(text: str, hub: bool = True) -> str:
    """The sections of an ``AGENTS.md`` a writer needs (:data:`AGENTS_SECTIONS`), headings kept.
    Without ``hub`` a section whose heading names the hub is left out (live 2026-12-28: a step in
    a TypeScript file was given the Python code rules)."""
    kept: list[str] = []
    keep = False
    for line in text.splitlines():
        if line.startswith("## "):
            keep = line[3:].startswith(AGENTS_SECTIONS) and (hub or "hub" not in line)
        elif line.startswith("# "):
            keep = False
        if keep:
            kept.append(line.rstrip())
    return "\n".join(kept).strip()


async def house_rules(path: str, read: Read) -> str:
    """The house rules for a step in ``path``: the rule sections of every ``AGENTS.md`` from the
    file's folder up to the root (2026-12-16: a step of 2.62 wrote a block program in an invented
    format, ``"type"`` instead of ``"b"``; the folder's AGENTS.md shows the real one). ``""`` when
    there is none."""
    paths = agents_paths(path)
    got = await read(paths)
    parts: list[str] = []
    for where in paths:
        rules = agents_rules(got.get(where) or "", hub=path.startswith("hub/"))
        if rules:
            parts.append(f"### House rules ({where})\n{rules}")
    text = "\n\n".join(parts)
    return text if len(text) <= AGENTS_CHARS else text[: AGENTS_CHARS - 1] + "…"
