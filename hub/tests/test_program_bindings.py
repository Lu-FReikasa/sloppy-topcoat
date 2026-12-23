"""A function runs the saved program the admin bound to it (D115, X3): only a copy that fits
(same inputs, writes the text ``draft``) can be bound, a bound copy is not broken or deleted
behind the binding's back, and a binding that cannot be used gives the built-in with a note."""

import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from topcoat_hub.blocks import bindings, builtin
from topcoat_hub.blocks.program import ProgramError

# a research in one ask: it takes the built-in's input and writes its result to draft
QUICK: dict[str, Any] = {
    "name": "quick_research",
    "title": "Quick research",
    "inputs": {"question": "text"},
    "stack": [
        {"b": "ask", "prompt": "{{question}}", "pick": {"rank": "largest"}, "out": "draft"},
    ],
}


def test_a_copy_may_use_the_applications_its_built_in_uses() -> None:
    dev = {**QUICK, "stack": [{"b": "agent", "prompt": "{{question}}", "out": "draft"}]}
    bindings.check_fits("research_report", dev)  # an agent without app works for research


def test_every_bindable_built_in_fits_its_own_function() -> None:
    for function in bindings.BINDABLE:
        bindings.check_fits(function, builtin.PROGRAMS[function])


@pytest.mark.parametrize(
    ("function", "program", "why"),
    [
        ("fix_step", QUICK, "cannot be bound"),
        # issue_steps binds since its form (#345): its reads stay Development's
        (
            "issue_steps",
            {**QUICK, "stack": [{"b": "agent", "prompt": "{{question}}", "out": "draft"}]},
            "not for research",
        ),
        ("issue_plan", QUICK, "exactly these inputs: plan: text"),
        ("research_report", {**QUICK, "inputs": {"question": "text", "x": "text"}}, "exactly"),
        (
            "research_report",
            {**QUICK, "stack": [{**QUICK["stack"][0], "out": "answer"}]},
            "variable 'draft'",
        ),
        ("research_report", {**QUICK, "stack": [{"b": "nope"}]}, "nope"),
        # the copy keeps the built-in's tool ceilings: a research may not start a dev agent ...
        (
            "research_report",
            {
                **QUICK,
                "stack": [{"b": "agent", "app": "dev", "prompt": "{{question}}", "out": "draft"}],
            },
            "not for dev",
        ),
        # ... nested blocks count too, and a function without tools may call none
        (
            "issue_plan",
            {
                **QUICK,
                "inputs": {"plan": "text"},
                "stack": [
                    {"b": "check", "in": "plan", "out": "verdict"},
                    {
                        "b": "if",
                        "cond": "verdict.ok",
                        "then": [{"b": "tool", "capability": "repo.read", "out": "draft"}],
                        "else": [{"b": "set", "out": "draft", "value": "{{plan}}"}],
                    },
                ],
            },
            r"applications its built-in uses \(none\), not for research",
        ),
    ],
)
def test_a_program_that_does_not_fit_is_refused_with_why(
    function: str, program: dict[str, Any], why: str
) -> None:
    with pytest.raises(ProgramError, match=why):
        bindings.check_fits(function, program)


def test_a_binding_that_cannot_be_used_gives_the_built_in_and_says_why() -> None:
    shipped = builtin.PROGRAMS["research_report"]
    bound = {"research_report": "quick_research"}
    assert bindings.resolve("research_report", None, None) == (shipped, None)
    program, note = bindings.resolve("research_report", bound, {"quick_research": QUICK})
    assert program["name"] == "quick_research" and note is None
    program, note = bindings.resolve("research_report", bound, {})
    assert program is shipped and note is not None and "gone" in note
    unfit = {**QUICK, "inputs": {"topic": "text"}}
    program, note = bindings.resolve("research_report", bound, {"quick_research": unfit})
    assert program is shipped and note is not None and "does not fit" in note
    # a function that cannot be bound ignores a stored binding
    assert (
        bindings.resolve("fix_step", {"fix_step": "quick_research"}, {"quick_research": QUICK})[0]
        is builtin.PROGRAMS["fix_step"]
    )


def _wait_ended(client: TestClient, run_id: str) -> dict[str, Any]:
    end = time.time() + 20
    while time.time() < end:
        view = client.get(f"/api/blocks/runs/{run_id}", headers=AUTH).json()
        if view["status"] != "running":
            return view  # type: ignore[no-any-return]
        time.sleep(0.05)
    raise AssertionError("the run did not end")


def test_research_runs_the_bound_copy_until_the_built_in_is_given_back(
    client: TestClient,
) -> None:
    put = client.put("/api/blocks/programs/quick_research", headers=AUTH, json={"program": QUICK})
    assert put.status_code == 200, put.text
    r = client.put(
        "/api/blocks/bindings/research_report", headers=AUTH, json={"program": "quick_research"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["bindings"] == {"research_report": "quick_research"}
    listed = {p["name"]: p for p in client.get("/api/blocks/programs", headers=AUTH).json()}
    assert listed["research_report"]["bound"] == "quick_research"
    assert listed["quick_research"]["serves"] == ["research_report"]

    started = client.post("/api/research/runs", headers=AUTH, json={"question": "Was ist neu?"})
    assert started.status_code == 202, started.text
    run_id = started.json()["id"]
    assert _wait_ended(client, run_id)["program"] == "quick_research"
    # the research list finds it by its function, not by the copy's name
    assert run_id in [
        x["id"] for x in client.get("/api/research/runs", headers=AUTH).json()["runs"]
    ]

    # the copy is not changed into something that no longer fits, nor deleted, while bound
    unfit = {
        **QUICK,
        "inputs": {"topic": "text"},
        "stack": [{**QUICK["stack"][0], "prompt": "{{topic}}"}],
    }
    r = client.put("/api/blocks/programs/quick_research", headers=AUTH, json={"program": unfit})
    assert r.status_code == 409 and "research_report" in r.json()["detail"]["message"]
    assert client.delete("/api/blocks/programs/quick_research", headers=AUTH).status_code == 409

    r = client.put("/api/blocks/bindings/research_report", headers=AUTH, json={"program": None})
    assert r.status_code == 200 and r.json()["bindings"] == {}
    started = client.post("/api/research/runs", headers=AUTH, json={"question": "Und jetzt?"})
    assert _wait_ended(client, started.json()["id"])["program"] == "research_report"
    assert client.delete("/api/blocks/programs/quick_research", headers=AUTH).status_code == 200


def test_only_a_fitting_saved_program_is_bound_to_a_bindable_function(client: TestClient) -> None:
    assert client.get("/api/blocks/bindings", headers=AUTH).json()["bindable"] == list(
        bindings.BINDABLE
    )
    assert (
        client.put("/api/blocks/bindings/fix_step", headers=AUTH, json={"program": "x"}).status_code
        == 404
    )
    assert (
        client.put(
            "/api/blocks/bindings/research_report", headers=AUTH, json={"program": "missing"}
        ).status_code
        == 404
    )
    other = {**QUICK, "name": "plan_copy"}
    assert (
        client.put("/api/blocks/programs/plan_copy", headers=AUTH, json={"program": other})
    ).status_code == 200
    r = client.put("/api/blocks/bindings/issue_plan", headers=AUTH, json={"program": "plan_copy"})
    assert r.status_code == 422 and "plan: text" in r.json()["detail"]["message"]
    client.delete("/api/blocks/programs/plan_copy", headers=AUTH)


@pytest.mark.asyncio
async def test_a_project_run_takes_the_bound_program_and_its_note_with_the_function() -> None:
    """Project tasks and the issue rounds ask for a function by its built-in's name; a service
    with bindings answers with the copy, and the run carries the function and why a binding was
    not used. A service without bindings (the tests' fakes) gets the plain call."""
    from types import SimpleNamespace

    from topcoat_hub.project_runs import RunService

    started: list[tuple[str, Any]] = []

    class Blocks:
        def programs(self) -> dict[str, Any]:
            return builtin.PROGRAMS

        async def program_for(self, function: str) -> tuple[dict[str, Any], str | None]:
            return {**QUICK, "name": "copy"}, "a note"

        def start(self, user: Any, program: Any, inputs: Any, **kw: Any) -> None:
            started.append((program["name"], kw))

    class Plain:
        def programs(self) -> dict[str, Any]:
            return builtin.PROGRAMS

        def start(self, user: Any, program: Any, inputs: Any) -> None:
            started.append((program["name"], {}))

    runs: Any = SimpleNamespace(blocks=Blocks())
    program, note = await RunService._program(runs, "issue_investigate")
    assert program is not None and program["name"] == "copy" and note == "a note"
    RunService._start_run(runs, None, "issue_investigate", program, {}, note)  # type: ignore[arg-type]
    # a function that cannot be bound is looked up as before
    fix, _ = await RunService._program(runs, "fix_step")
    assert fix is builtin.PROGRAMS["fix_step"]
    RunService._start_run(runs, None, "fix_step", fix, {}, None)  # type: ignore[arg-type]
    runs.blocks = Plain()
    shipped, none = await RunService._program(runs, "issue_investigate")
    assert shipped is builtin.PROGRAMS["issue_investigate"] and none is None
    RunService._start_run(runs, None, "issue_investigate", shipped, {}, None)  # type: ignore[arg-type]
    assert started == [
        ("copy", {"function": "issue_investigate", "note": "a note"}),
        ("fix_step", {}),
        ("issue_investigate", {}),
    ]
