"""Gate faults a fix draft makes that the hub finds from the texts, before the workshop runs.

Live 2026-12-16 (issue 2.58, 8 red drafts): four rounds of seven minutes each ended on faults the
workshop's gate names in seconds: a coroutine used without ``await`` (``node_chain.pick(...)``, then
``.model`` on it: mypy), the same exception caught twice (ruff B025), and a ``"%s" % x`` format
(ruff UP031); later a loop variable the loop never reads (B007), a ``with`` nested in another for
nothing (SIM117), and a test that writes its own copy of an exception class the tested code catches.
Found here, they go to the mend of the same round (``fix_steps.settle_static``) instead.

Only what the draft added counts (:func:`new_lint_problems` compares with the file before it). Pure
functions plus one ``read`` of the hub modules a file calls into; no model, no network.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Awaitable, Callable

from topcoat_hub.code_symbols import parse_python

Read = Callable[[list[str]], Awaitable[dict[str, str | None]]]

HUB_SRC = "hub/src/"
# calls that take a coroutine and run it: a coroutine passed to them is not "not awaited"
RUNNERS = frozenset(
    {"create_task", "ensure_future", "gather", "spawn", "wait_for", "shield", "run", "wait"}
)
_LINE = re.compile(r"^(?P<path>[^:]+):\d+: ")


def _tree(text: str) -> ast.Module | None:
    try:
        return parse_python(text)
    except SyntaxError:
        return None


def duplicate_excepts(path: str, tree: ast.Module) -> list[str]:
    """``try`` blocks that catch one exception class twice (ruff B025): the second never runs."""
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Try):
            continue
        seen: set[str] = set()
        for handler in node.handlers:
            kinds = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
            for kind in kinds:
                if kind is None:
                    continue
                name = ast.unparse(kind)
                if name in seen:
                    found.append(
                        f"{path}:{handler.lineno}: {name} is caught twice in one try "
                        "(the second handler never runs): merge the two handlers"
                    )
                seen.add(name)
    return found


def percent_formats(path: str, tree: ast.Module) -> list[str]:
    """``"..." % x`` (ruff UP031): the gate refuses it; an f-string is the house style."""
    return [
        f"{path}:{node.lineno}: '%' string formatting: write an f-string instead"
        for node in ast.walk(tree)
        if isinstance(node, ast.BinOp)
        and isinstance(node.op, ast.Mod)
        and isinstance(node.left, ast.Constant)
        and isinstance(node.left.value, str)
    ]


def unused_loop_variables(path: str, tree: ast.Module) -> list[str]:
    """A ``for`` variable its loop never reads (ruff B007): the gate refuses it; ``_name`` is the
    house form (live 2026-12-16, 2.58: ``for attempt in range(2)`` cost a round)."""
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.For, ast.AsyncFor)) or not isinstance(node.target, ast.Name):
            continue
        name = node.target.id
        if name.startswith("_"):
            continue
        read = any(
            isinstance(n, ast.Name) and n.id == name and isinstance(n.ctx, ast.Load)
            for part in [*node.body, *node.orelse]
            for n in ast.walk(part)
        )
        if not read:
            found.append(
                f"{path}:{node.lineno}: loop variable {name} is not used in the loop: "
                f"name it _{name}"
            )
    return found


def _own_nodes(func: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.AST]:
    """The nodes of the function's own scope, in source order: a class or function inside it binds
    its names there (``class Fake: connected = True`` in a test is an attribute, not a local
    variable)."""
    own: list[ast.AST] = []
    todo: list[ast.AST] = list(reversed(func.body))
    while todo:
        node = todo.pop()
        own.append(node)
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            todo.extend(reversed(list(ast.iter_child_nodes(node))))
    return own


def unused_locals(path: str, tree: ast.Module) -> list[str]:
    """A local variable assigned but never read (ruff F841): the gate refuses it; ``_name`` is the
    house form."""
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        assigned: dict[str, int] = {}
        declared: set[str] = set()
        for child in _own_nodes(node):
            if isinstance(child, ast.Assign):
                for target in child.targets:
                    if isinstance(target, ast.Name):
                        assigned[target.id] = child.lineno
            elif (
                isinstance(child, ast.AnnAssign)
                and child.value is not None
                and isinstance(child.target, ast.Name)
            ):
                assigned[child.target.id] = child.lineno
        read: set[str] = set()
        for child in ast.walk(node):  # an inner function may read or rebind the name
            if isinstance(child, ast.Name) and isinstance(child.ctx, (ast.Load, ast.Del)):
                read.add(child.id)
            elif isinstance(child, ast.AugAssign) and isinstance(child.target, ast.Name):
                read.add(child.target.id)  # ``n += 1`` reads n, and ruff lets it pass
            elif isinstance(child, (ast.Global, ast.Nonlocal)):
                declared.update(child.names)
        if "locals" in read:
            continue  # ``locals()`` reads them all
        for name, lineno in assigned.items():
            if name.startswith("_") or name in declared:
                continue
            if name not in read:
                found.append(
                    f"{path}:{lineno}: local variable {name} is assigned but never used: "
                    f"use it, drop the assignment or name it _{name}"
                )
    return found


def nested_withs(path: str, tree: ast.Module) -> list[str]:
    """A ``with`` whose whole body is another ``with`` of the same kind (ruff SIM117): the gate
    wants one ``with a, b:`` (live 2026-12-16, 2.58: a test's nested ``with`` cost a round)."""
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.With, ast.AsyncWith)) or len(node.body) != 1:
            continue
        inner = node.body[0]
        if type(inner) is type(node):
            found.append(
                f"{path}:{node.lineno}: a with whose whole body is another with: "
                "write one with statement with both contexts"
            )
    return found


def nested_ifs(path: str, tree: ast.Module) -> list[str]:
    """An ``if`` whose whole body is another ``if`` without ``else`` (ruff SIM102): the gate
    wants one ``if a and b:`` instead of nesting."""
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.If) or node.orelse or len(node.body) != 1:
            continue
        if _is_main_guard(node):
            continue
        inner = node.body[0]
        if isinstance(inner, ast.If) and not inner.orelse:
            found.append(
                f"{path}:{node.lineno}: an if whose whole body is another if: "
                "join the two conditions with and"
            )
    return found


def _is_main_guard(node: ast.If) -> bool:
    """True for ``if __name__ == "__main__":``."""
    test = node.test
    return (
        isinstance(test, ast.Compare)
        and isinstance(test.left, ast.Name)
        and test.left.id == "__name__"
        and len(test.ops) == 1
        and isinstance(test.ops[0], ast.Eq)
        and len(test.comparators) == 1
        and isinstance(test.comparators[0], ast.Constant)
        and test.comparators[0].value == "__main__"
    )


def _async_names(tree: ast.Module) -> set[str]:
    """Top-level ``async def`` names and ``Class.method`` of async methods."""
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.AsyncFunctionDef):
            names.add(node.name)
        elif isinstance(node, ast.ClassDef):
            names.update(f"self.{n.name}" for n in node.body if isinstance(n, ast.AsyncFunctionDef))
    return names


def _hub_modules(tree: ast.Module) -> dict[str, str]:
    """Local name -> module for ``from topcoat_hub import x`` and ``import topcoat_hub.x as y``."""
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for a in node.names:
                full = f"{node.module}.{a.name}"
                if full.startswith("topcoat_hub."):
                    out[a.asname or a.name] = full
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name.startswith("topcoat_hub.") and a.asname:
                    out[a.asname] = a.name
    return out


def _module_path(module: str) -> str:
    return HUB_SRC + module.replace(".", "/") + ".py"


def _parents(tree: ast.Module) -> dict[ast.AST, ast.AST]:
    return {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}


def _runs_it(call: ast.Call, parents: dict[ast.AST, ast.AST]) -> bool:
    """The call's coroutine is awaited, returned, or handed to something that runs it."""
    parent = parents.get(call)
    if isinstance(parent, (ast.Await, ast.Return, ast.Yield)):
        return True
    if isinstance(parent, ast.Call) and call in parent.args:
        fn = parent.func
        name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
        return name in RUNNERS
    if isinstance(parent, ast.Assign) and len(parent.targets) == 1:
        target = parent.targets[0]
        if isinstance(target, ast.Name):
            # ``picked = pick(...)`` then ``picked.model``: used as the result, not run
            return not _attribute_read(target.id, _scope(parent, parents))
    # kept for later (a list for gather, a task variable): not judged here
    return isinstance(parent, (ast.Assign, ast.AnnAssign, ast.List, ast.Tuple, ast.ListComp))


def _scope(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> ast.AST:
    """The function (or module) the node stands in."""
    current: ast.AST | None = node
    while current is not None and not isinstance(
        current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)
    ):
        current = parents.get(current)
    return current if current is not None else node


def _attribute_read(name: str, scope: ast.AST) -> bool:
    return any(
        isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == name
        for n in ast.walk(scope)
    )


async def unawaited_calls(path: str, tree: ast.Module, read: Read) -> list[str]:
    """Calls of an ``async def`` whose coroutine is used as if it were the result (``x.model`` of
    ``pick(...)``) or dropped: of this file's own async functions and methods, and of the async
    functions of the hub modules it imports (read live)."""
    local = _async_names(tree)
    modules = _hub_modules(tree)
    texts = await read(sorted({_module_path(m) for m in modules.values()})) if modules else {}
    remote: set[str] = set()
    for alias, module in modules.items():
        other = _tree(texts.get(_module_path(module)) or "")
        if other is not None:
            remote.update(f"{alias}.{n}" for n in _async_names(other) if "." not in n)
    parents = _parents(tree)
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = ast.unparse(node.func)
        if (name in local or name in remote) and not _runs_it(node, parents):
            found.append(
                f"{path}:{node.lineno}: {name}(...) is async and is not awaited: "
                f"write await {name}(...)"
            )
    return found


def _is_test(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return "/tests/" in f"/{path}" or name.startswith("test_")


def _raises_kind(node: ast.ClassDef) -> bool:
    """A class meant to be raised: it derives from an exception class (by name)."""
    return any(
        ast.unparse(b).rsplit(".", 1)[-1].endswith(("Error", "Exception", "Failure", "Timeout"))
        for b in node.bases
    )


def _bound_from(tree: ast.Module) -> dict[str, str]:
    """Top-level names of a module -> where they come from (``from x import N`` or the module)."""
    out: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            for a in node.names:
                out[a.asname or a.name] = f"from {node.module} import {a.name}"
        elif isinstance(node, ast.ClassDef):
            out[node.name] = ""
    return out


async def shadowed_exceptions(path: str, tree: ast.Module, read: Read) -> list[str]:
    """A test that writes its own exception class under the name of one the code it tests uses.
    The code catches (``except``) its own class, never the test's: the test cannot pass. Live
    2026-12-16 (2.58): ``class GatewayError(Exception)`` in the test, ``except GatewayError`` in
    ``chat_engine/pipeline.py``; three rounds red on assertions, not on the gate."""
    if not _is_test(path):
        return []
    mine = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef) and _raises_kind(n)}
    if not mine:
        return []
    modules = sorted(
        {
            n.module
            for n in ast.walk(tree)
            if isinstance(n, ast.ImportFrom) and n.level == 0 and n.module
            if n.module.startswith("topcoat_hub")
        }
    )
    texts = await read([_module_path(m) for m in modules]) if modules else {}
    found: list[str] = []
    reported: set[str] = set()
    for module in modules:
        other = _tree(texts.get(_module_path(module)) or "")
        if other is None:
            continue
        bound = _bound_from(other)
        for name, node in mine.items():
            if name not in bound or name in reported:
                continue
            reported.add(name)
            source = bound[name] or f"from {module} import {name}"
            found.append(
                f"{path}:{node.lineno}: class {name} copies the {name} that {module} uses; "
                f"its except catches only the real one, so this test cannot pass: "
                f"delete the class and write {source}"
            )
    return found


def ruff_problems(path: str, text: str) -> list[str]:
    """The findings of this module that the workshop's ruff refuses as surely (B025, UP031, B007,
    SIM117): a draft with one of them cannot pass the gate, so the hub's last check before the
    workshop refuses it too (issue_fixes.verify). The other findings are heuristics: they only ask
    for a mend (fix_steps.settle_static) and never stop a draft."""
    if not path.endswith(".py"):
        return []
    tree = _tree(text)
    if tree is None:
        return []
    found = duplicate_excepts(path, tree) + percent_formats(path, tree)
    return (
        found
        + unused_loop_variables(path, tree)
        + nested_withs(path, tree)
        + nested_ifs(path, tree)
        + unused_locals(path, tree)
    )


def new_ruff_problems(path: str, text: str, before: str | None) -> list[str]:
    """:func:`ruff_problems` the draft added (one the file had before, any line, is not its)."""
    return _added(ruff_problems(path, text), ruff_problems(path, before) if before else [])


def _added(now: list[str], old: list[str]) -> list[str]:
    known: dict[str, int] = {}
    for p in old:
        known[_without_line(p)] = known.get(_without_line(p), 0) + 1
    out: list[str] = []
    for p in now:
        key = _without_line(p)
        if known.get(key, 0) > 0:
            known[key] -= 1
            continue
        out.append(p)
    return out


async def lint_problems(path: str, text: str, read: Read) -> list[str]:
    """Every finding of this module in one Python file of a draft."""
    if not path.endswith(".py"):
        return []
    tree = _tree(text)
    if tree is None:
        return []
    found = duplicate_excepts(path, tree) + percent_formats(path, tree)
    found += unused_loop_variables(path, tree) + nested_withs(path, tree)
    found += nested_ifs(path, tree)
    found += unused_locals(path, tree)
    found += await shadowed_exceptions(path, tree, read)
    return found + await unawaited_calls(path, tree, read)


def _without_line(problem: str) -> str:
    return _LINE.sub(lambda m: f"{m['path']}: ", problem)


async def new_lint_problems(path: str, text: str, before: str | None, read: Read) -> list[str]:
    """The findings the draft added: one the file had before (same message, any line) is not its."""
    old = await lint_problems(path, before, read) if before else []
    return _added(await lint_problems(path, text, read), old)
