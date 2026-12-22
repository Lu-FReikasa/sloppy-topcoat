"""Module cards: what a hub module offers, read from its code by the hub, without a model.

Decision 2026-12-11 (core digest + wiki on demand): a card per module holds its signatures, class
attributes and constants, so that for every change it is plain *where* the code is and *what* it
takes. Live 2026-12-11 the fix drafts failed on names outside the files they changed:
``node_summary(wakerable=...)`` (2.37: the function is in views.py, which the plan never showed)
and ``NodeEvent.created_at`` (the column is ``ts``). The planner now also gets the signatures of
the hub names the issue's files import (an Aider-style repo map, narrowed to what is used).

Pure functions on texts the hub read itself; no I/O. Python only: a TS file keeps the named places
of :mod:`topcoat_hub.code_symbols`.
"""

from __future__ import annotations

import ast

from topcoat_hub.code_symbols import parse_python

HUB_SRC = "hub/src/"
HUB_ROOT = "hub/"
# the test helpers another test module imports (``from tests.test_secretary import _hand_on``):
# live 2026-12-20 (issue 2.77) the draft of a test knew none of them and invented its setup
TESTS = "tests"
MAX_ANNOTATION = 60  # an annotation longer than this is cut (a card is read, not type-checked)
MAX_ATTRIBUTES = 40


def module_path(module: str) -> str | None:
    """``topcoat_hub.views`` -> ``hub/src/topcoat_hub/views.py``, ``tests.test_x`` ->
    ``hub/tests/test_x.py``; None outside the hub and its tests."""
    if module.startswith(f"{TESTS}."):
        return HUB_ROOT + module.replace(".", "/") + ".py"
    if module != "topcoat_hub" and not module.startswith("topcoat_hub."):
        return None
    return HUB_SRC + module.replace(".", "/") + ".py"


def _short(node: ast.expr | None) -> str:
    if node is None:
        return ""
    text = ast.unparse(node)
    return text if len(text) <= MAX_ANNOTATION else text[: MAX_ANNOTATION - 1] + "…"


def signature(fn: ast.FunctionDef | ast.AsyncFunctionDef, owner: str = "") -> str:
    """``async def Class.name(a, b: int = …, *, c: str | None = …) -> R`` (``self``/``cls`` left
    out, defaults shown as ``…``: a card says *that* there is a default, not which)."""
    args = fn.args
    method = bool(owner) and not any(
        isinstance(d, ast.Name) and d.id == "staticmethod" for d in fn.decorator_list
    )
    positional = [*args.posonlyargs, *args.args]
    first_default = len(positional) - len(args.defaults)
    parts: list[str] = []
    for i, a in enumerate(positional):
        if method and i == 0:
            continue
        part = a.arg + (f": {_short(a.annotation)}" if a.annotation else "")
        if i >= first_default:
            part += " = …"
        parts.append(part)
        if args.posonlyargs and i == len(args.posonlyargs) - 1:
            parts.append("/")
    if args.vararg is not None:
        parts.append(f"*{args.vararg.arg}")
    elif args.kwonlyargs:
        parts.append("*")
    for a, default in zip(args.kwonlyargs, args.kw_defaults, strict=True):
        part = a.arg + (f": {_short(a.annotation)}" if a.annotation else "")
        parts.append(part + (" = …" if default is not None else ""))
    if args.kwarg is not None:
        parts.append(f"**{args.kwarg.arg}")
    ret = f" -> {_short(fn.returns)}" if fn.returns else ""
    prefix = "async def" if isinstance(fn, ast.AsyncFunctionDef) else "def"
    name = f"{owner}.{fn.name}" if owner else fn.name
    return f"{prefix} {name}({', '.join(parts)}){ret}"


def attributes(cls: ast.ClassDef) -> list[str]:
    """The data a class holds: names its body binds (columns, fields, constants) and what any of
    its methods sets on ``self``; methods and nested classes are not data."""
    seen: dict[str, None] = {}
    for stmt in cls.body:
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            seen[stmt.target.id] = None
        elif isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                if isinstance(target, ast.Name):
                    seen[target.id] = None
    for stmt in cls.body:
        if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        me = stmt.args.args[0].arg if stmt.args.args else None
        if me is None:
            continue
        for node in ast.walk(stmt):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.ctx, ast.Store)
                and isinstance(node.value, ast.Name)
                and node.value.id == me
            ):
                seen[node.attr] = None
    return [n for n in seen if not n.startswith("__")]


def _class_lines(cls: ast.ClassDef, methods: bool = True) -> list[str]:
    bases = ", ".join(ast.unparse(b) for b in cls.bases)
    head = f"class {cls.name}({bases})" if bases else f"class {cls.name}"
    attrs = attributes(cls)
    if attrs:
        more = f", … {len(attrs) - MAX_ATTRIBUTES} more" if len(attrs) > MAX_ATTRIBUTES else ""
        head += f": attributes {', '.join(attrs[:MAX_ATTRIBUTES])}{more} (no other attribute)"
    lines = [head]
    if methods:
        for stmt in cls.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if stmt.name.startswith("__") and stmt.name != "__init__":
                    continue
                lines.append("  " + signature(stmt, cls.name))
    return lines


def _parse(path: str, text: str) -> ast.Module | None:
    if not path.endswith(".py"):
        return None
    try:
        return parse_python(text)
    except SyntaxError:
        return None


def card(path: str, text: str) -> list[str]:
    """The card of a Python module: a line per top-level function, class (with its attributes and
    methods) and constant, in the order of the file. [] for another file kind or no parse."""
    tree = _parse(path, text)
    if tree is None:
        return []
    lines: list[str] = []
    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            lines.append(signature(stmt))
        elif isinstance(stmt, ast.ClassDef):
            lines += _class_lines(stmt)
        elif isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            for t in targets:
                if isinstance(t, ast.Name) and t.id.isupper():
                    lines.append(f"constant {t.id}")
    return lines


def hub_uses(path: str, text: str) -> dict[str, list[str]]:
    """The hub names a Python file uses, by the module that defines them: ``from topcoat_hub.x
    import a`` gives ``a`` (``from tests.x import a``: the helper of another test module);
    ``from topcoat_hub import x`` / ``import topcoat_hub.x as x`` give the names read off ``x``
    (``x.a``). Imports inside functions count too (the hub imports late to
    avoid cycles)."""
    tree = _parse(path, text)
    if tree is None:
        return {}
    uses: dict[str, dict[str, None]] = {}
    aliases: dict[str, str] = {}  # local name -> module
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module == "topcoat_hub":
                for a in node.names:
                    aliases[a.asname or a.name] = f"topcoat_hub.{a.name}"
            elif node.module.startswith(("topcoat_hub.", f"{TESTS}.")):
                for a in node.names:
                    if a.name != "*":
                        uses.setdefault(node.module, {})[a.name] = None
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name.startswith("topcoat_hub.") and a.asname:
                    aliases[a.asname] = a.name
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id in aliases
        ):
            uses.setdefault(aliases[node.value.id], {})[node.attr] = None
    return {m: list(names) for m, names in uses.items()}


def lines_for(path: str, text: str, names: list[str]) -> list[str]:
    """The card lines of ``names`` in a module: a function's signature, a class with its attributes
    and the signatures of its methods, a constant. A name the module does not define is left out
    (it may be a submodule or a re-export)."""
    tree = _parse(path, text)
    if tree is None:
        return []
    wanted = set(names)
    lines: list[str] = []
    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and stmt.name in wanted:
            lines.append(signature(stmt))
        elif isinstance(stmt, ast.ClassDef) and stmt.name in wanted:
            lines += _class_lines(stmt)
        elif isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            lines += [
                f"constant {t.id}" for t in targets if isinstance(t, ast.Name) and t.id in wanted
            ]
    return lines
