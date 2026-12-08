"""The maintainer's scripts in scripts/dev that use hub internals still match the hub (#595).

A renamed hub function would otherwise break a live script without any check going red: every
``topcoat_hub`` import in a script (also one inside a function) must resolve, and a script that
imports the hub at module level and only runs under ``__main__`` must import.
"""

import ast
import importlib
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts" / "dev"


def _trees() -> dict[str, ast.Module]:
    # keyed by the path below scripts/dev without .py: the judges in dev-cases/ import hub names too
    return {
        p.relative_to(SCRIPTS).with_suffix("").as_posix(): ast.parse(p.read_text(encoding="utf-8"))
        for p in sorted(SCRIPTS.rglob("*.py"))
    }


def _hub_imports(tree: ast.Module) -> list[tuple[str, list[str]]]:
    found: list[tuple[str, list[str]]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "topcoat_hub":
            found.append((node.module or "", [a.name for a in node.names]))
        elif isinstance(node, ast.Import):
            found += [(a.name, []) for a in node.names if a.name.split(".")[0] == "topcoat_hub"]
    return found


def _runs_only_as_main(tree: ast.Module) -> bool:
    return any(isinstance(n, ast.If) and "__main__" in ast.unparse(n.test) for n in tree.body)


TREES = _trees()
USING_THE_HUB = sorted(name for name, tree in TREES.items() if _hub_imports(tree))


def test_some_scripts_use_the_hub() -> None:
    # the glob found the folder: an empty list would make the checks below pass on nothing
    assert len(USING_THE_HUB) >= 5, USING_THE_HUB


@pytest.mark.parametrize("script", USING_THE_HUB)
def test_every_hub_import_of_a_script_resolves(script: str) -> None:
    missing = []
    for module, names in _hub_imports(TREES[script]):
        mod = importlib.import_module(module)
        for name in names:
            if not hasattr(mod, name):
                try:
                    importlib.import_module(f"{module}.{name}")
                except ModuleNotFoundError:
                    missing.append(f"{module}.{name}")
    assert not missing, f"scripts/dev/{script}.py imports what the hub no longer has: {missing}"


@pytest.mark.parametrize(
    "script",
    [
        s
        for s in USING_THE_HUB
        if "/" not in s  # the dev-cases judges run inside the hub's pytest, not on their own
        and _runs_only_as_main(TREES[s])
        and any(isinstance(n, ast.ImportFrom | ast.Import) for n in TREES[s].body)
    ],
)
def test_a_script_that_imports_the_hub_imports(
    script: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.syspath_prepend(str(SCRIPTS))
    try:
        importlib.import_module(script)
    finally:
        sys.modules.pop(script, None)
