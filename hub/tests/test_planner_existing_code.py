"""The planners see the code that exists and do not build it a second time (live 2026-12-16/17:
issue 2.56 planned an existing module as a new file, and the decomposition of 2.63 planned an
existing API anew at a path outside the hub's package)."""

import json
from typing import Any

from topcoat_hub import decompose as dc
from topcoat_hub import fix_steps as fs
from topcoat_hub.vorhaben import Coordinator

PKG = "hub/src/topcoat_hub"
CODE = {
    f"{PKG}/api/thing.py": "def router():\n    pass\n",
    f"{PKG}/thing_store.py": "class ThingStore:\n    def get(self):\n        pass\n",
    "docs/decisions/D900.md": f"# D900\nCode: `{PKG}/thing_tools.py` and `{PKG}/api/thing.py`.\n",
}


async def read(paths: list[str]) -> dict[str, str | None]:
    return {p: CODE.get(p) for p in paths}


def sub(**kw: Any) -> dict[str, Any]:
    base = {
        "id": "s1",
        "title": "Teil",
        "goal": "one sentence",
        "layer": "api",
        "files": [],
        "symbols": [],
        "new_files": [f"{PKG}/api/thing_read.py", "hub/tests/test_thing_read.py"],
        "accept": ["test:hub/tests/test_thing_read.py::test_it"],
        "depends_on": [],
    }
    return {**base, **kw}


def answer(*subs: dict[str, Any]) -> str:
    return json.dumps({"summary": "s", "subtasks": list(subs)})


async def test_a_hub_file_outside_the_package_is_refused_with_the_path_it_meant() -> None:
    _, problems = await dc.check(answer(sub(new_files=["hub/api/thing_read.py"])), read)
    assert any(f"did you mean {PKG}/api/thing_read.py" in p for p in problems), problems
    # inside the package, the tests and the migrations it passes
    ok = sub(new_files=[f"{PKG}/other.py", "hub/migrations/versions/x1_y.py"])
    ok["accept"] = ["endpoint:GET /api/thing"]
    found, problems = await dc.check(answer(ok), read)
    assert found is not None, problems


async def test_a_new_file_that_repeats_an_existing_one_is_refused() -> None:
    existing = {f"{PKG}/api/thing.py", f"{PKG}/thing_store.py"}
    _, problems = await dc.check(answer(sub()), read, existing=existing)
    assert any("looks like a second" in p and "api/thing.py" in p for p in problems), problems
    # a new module beside a store is no twin of it (thing_tools is not thing_store extended)
    other = sub(new_files=[f"{PKG}/thing_tools.py", "hub/tests/test_thing_read.py"])
    found, problems = await dc.check(answer(other), read, existing=existing)
    assert found is not None, problems


def test_routes_and_decisions_in_the_text_point_at_files() -> None:
    hinted = dc.hinted_files("Die API /api/thing und D900 gibt es schon; /api/other-x auch.")
    assert f"{PKG}/api/thing.py" in hinted and f"{PKG}/thing_store.py" in hinted
    assert f"{PKG}/api/other_x.py" in hinted
    assert "docs/decisions/D900.md" in hinted
    assert dc.hinted_files("nothing here") == []


async def test_the_map_holds_the_existing_files_a_task_points_at() -> None:
    async def outline(path: str) -> list[dict[str, Any]]:
        if path not in CODE or path.endswith(".md"):
            return []
        return [{"path": path, "lines": 2, "symbols": [{"name": "x", "start": 1, "end": 2}]}]

    coord = Coordinator.__new__(Coordinator)  # repo_context needs no store
    text, existing = await coord.repo_context("Werkzeug für /api/thing, siehe D900", outline, read)
    assert existing == {f"{PKG}/api/thing.py", f"{PKG}/thing_store.py"}
    assert text.startswith("These parts exist already")
    assert f"`{PKG}/api/thing.py`" in text
    # no outline: no map, nothing known
    assert await coord.repo_context("x /api/thing", None) == ("", set())


def test_a_step_that_writes_an_existing_file_new_appends_to_it() -> None:
    path = f"{PKG}/thing_store.py"
    doc = {
        "summary": "s",
        "steps": [{"path": path, "where": "file", "do": "add the helper", "after": []}],
        "test": {"path": "hub/tests/test_thing_new.py", "do": "it works"},
    }
    plan, refused = fs.parse_plan(json.dumps(doc))
    assert plan is not None, refused
    problems = fs.plan_problems(plan, {path: CODE[path], "hub/tests/test_thing_new.py": None})
    assert problems == []
    step = plan.steps[0]
    assert step.where == "end" and step.anchor == "pass"


def test_a_file_that_does_not_parse_still_shows_its_constants() -> None:
    from topcoat_hub import code_symbols

    text = (
        'LIMIT = 9_000  # a limit\nKINDS: tuple[str, ...] = ("a",)\n'
        "x «masked:secret» y\n\ndef f():\n    pass\n"
    )
    names = {s.name: s.kind for s in code_symbols.symbols(f"{PKG}/x.py", text)}
    assert names.get("LIMIT") == "const" and names.get("KINDS") == "const"
    assert names.get("f") == "function"
    found, _ = code_symbols.find(f"{PKG}/x.py", text, "LIMIT")
    assert [s.name for s in found] == ["LIMIT"]


def test_a_step_that_adds_a_new_method_next_to_an_existing_one_is_placed_not_refused() -> None:
    path = f"{PKG}/thing_store.py"
    doc = {
        "summary": "s",
        "steps": [
            {"path": path, "symbol": "ThingStore.suggest", "near": "ThingStore.get",
             "do": "Neue Methode suggest", "after": []},
            {"path": path, "symbol": "ThingStore.other", "do": "a new helper", "after": []},
            {"path": path, "symbol": "ThingStore.gett", "do": "fix the check", "after": []},
        ],
        "test": {"path": "hub/tests/test_thing_new.py", "do": "it works"},
    }  # fmt: skip
    plan, refused = fs.parse_plan(json.dumps(doc))
    assert plan is not None, refused
    problems = fs.plan_problems(plan, {path: CODE[path], "hub/tests/test_thing_new.py": None})
    first, second, _third = plan.steps
    assert (first.where, first.symbol) == ("after", "ThingStore.get")
    assert second.where == "end"
    # a misnamed existing symbol is still refused, with the nearest names
    assert (
        len(problems) == 1 and "ThingStore.gett" in problems[0] and "ThingStore.get" in problems[0]
    )
