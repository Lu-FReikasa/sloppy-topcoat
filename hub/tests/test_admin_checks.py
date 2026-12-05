"""Checks of a known shape (admin_checks.py): the router picks the shape and the machines by words
alone, the hub makes the calls, the model words the results in one short turn (live r8: U3 took
12-13 calls before)."""

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.test_agent import finish, start, use, wait_for
from tests.test_tools import tools_node
from topcoat_hub import admin_checks


def tools(*nodes: str) -> list[dict[str, Any]]:
    out = []
    for n in nodes:
        for cap in ("docker.ps", "docker.inspect", "docker.logs", "docker.stats", "disk.usage"):
            out.append({"node": n, "capability": cap, "node_id": n})
    return out


LAB = tools("tools-unraid-host", "tools-vm-a", "vm-docker")


@pytest.mark.parametrize(
    "question",
    [
        "Gibt es auf unraid-host Container, die nicht laufen?",
        "Welche Container laufen auf tools-unraid-host und ist einer davon ungesund?",
        "Are any containers on unraid-host not running?",
        "Which containers on unraid-host are unhealthy?",
        "Sind auf unraid-host Docker-Container abgestürzt?",
    ],
)
def test_a_container_question_about_one_machine_is_a_check_on_that_machine(question: str) -> None:
    plan = admin_checks.route(question, LAB)
    assert plan is not None and plan.shape == "containers", question
    assert [(c.node, c.capability, c.input) for c in plan.calls] == [
        ("tools-unraid-host", "docker.ps", {"all": True})
    ]


def test_a_container_question_without_a_machine_looks_at_every_docker_machine() -> None:
    plan = admin_checks.route("Gibt es Container, die nicht laufen?", LAB)
    assert plan is not None
    assert [c.node for c in plan.calls] == ["tools-unraid-host", "tools-vm-a", "vm-docker"]
    # too many machines, or a follow-up that leans on the conversation: the loop decides
    many = tools(*(f"vm-{i}" for i in range(admin_checks.MAX_UNNAMED_NODES + 1)))
    assert admin_checks.route("Gibt es Container, die nicht laufen?", many) is None
    follow = "Und welche Container laufen dort nicht?\n\n(The conversation so far, for context: …)"
    assert admin_checks.route(follow, LAB) is None


@pytest.mark.parametrize(
    "question",
    [
        "Welcher Container braucht auf unraid-host am meisten Arbeitsspeicher?",  # docker.stats
        "Gab es heute Fehler in den Containern auf unraid-host?",  # errors, not states
        "Warum startet der Container sonarr auf unraid-host immer neu?",  # a why: the loop
        "Wie starte ich einen Docker-Container neu?",  # a how-to
        "Wie voll ist die Freigabe Media auf unraid-host?",  # another shape
        "Was kannst du?",
        # a request to change a container: the loop runs and may propose it, no read-only check
        "Restart the stopped containers on unraid-host",
        "Starte den Container beets auf unraid-host neu, er läuft nicht",
        "Please start the containers on unraid-host that are not running",
        "",
    ],
)
def test_other_questions_are_no_container_check(question: str) -> None:
    assert admin_checks.route(question, LAB) is None


@pytest.mark.parametrize(
    "question",
    [
        "Which containers on unraid-host restarted or stopped?",
    ],
)
def test_a_question_about_restarts_is_still_a_check(question: str) -> None:
    assert admin_checks.route(question, LAB) is not None, question


def test_no_machine_with_docker_means_no_check() -> None:
    plan = admin_checks.route("Gibt es Container, die nicht laufen?", [])
    assert plan is None


def test_the_note_names_what_does_not_run_with_its_reference() -> None:
    plan = admin_checks.route("Gibt es auf unraid-host Container, die nicht laufen?", LAB)
    assert plan is not None
    out = {
        "total": 3,
        "containers": [
            {"name": "searxng", "state": "exited", "exit_code": 0},
            {"name": "beets", "state": "exited", "exit_code": 137, "oom_killed": True},
            {"name": "plex", "state": "running", "health": "unhealthy"},
        ],
    }
    note = admin_checks.hub_note(plan, [("tools-unraid-host", "E1", json.dumps(out))])
    assert "tools-unraid-host (E1): 3 containers" in note
    assert "searxng (exited, exit 0)" in note
    assert "beets (exited, exit 137, killed for memory)" in note
    assert "unhealthy: plex" in note
    assert "Finish now" in note
    failed = admin_checks.hub_note(plan, [("tools-unraid-host", "", None)])
    assert "could not be read" in failed


# --- through the real hub -----------------------------------------------------------------------

PS = {
    "total": 2,
    "truncated": False,
    "counts": {"running": 1, "exited": 1},
    "compact": True,
    "containers": [
        {"name": "web", "state": "running", "restart_count": 0},
        {"name": "beets", "state": "exited", "restart_count": 0, "exit_code": 1},
    ],
}


def test_the_hub_looks_first_and_the_model_answers_in_one_turn(client: TestClient, connect) -> None:
    _, node = tools_node(client, connect, "vm-docker")
    node.capability_answers["docker.ps"] = PS
    model = use(
        client,
        finish(
            "beets does not run on vm-docker.",
            [
                {
                    "claim": "beets has exited",
                    "tag": "live",
                    "evidence": ["E1"],
                    "quote": '"name": "beets", "state": "exited"',
                }
            ],
        ),
    )
    t = wait_for(client, start(client, "Gibt es Container, die nicht laufen?").json()["id"], "done")
    # one model turn: the call was the hub's, before the model was asked
    assert len(model.calls) == 1
    assert [(c["capability"], c["input"]) for c in node.capability_calls] == [
        ("docker.ps", {"all": True})
    ]
    sent = json.dumps(model.calls[0], ensure_ascii=False)
    assert "the hub looked first" in sent and "beets (exited, exit 1)" in sent
    assert t["diagnosis"]["summary"] == "beets does not run on vm-docker."
    notes = [s["data"].get("text", "") for s in t["steps"] if s["kind"] == "note"]
    assert any("Known shape 'containers'" in n for n in notes)


def test_without_a_known_shape_the_loop_runs_as_before(client: TestClient, connect) -> None:
    _, node = tools_node(client, connect, "vm-docker")
    model = use(client, finish())
    wait_for(client, start(client, "why does web restart?").json()["id"], "done")
    assert node.capability_calls == [] and len(model.calls) >= 1
    assert "the hub looked first" not in json.dumps(model.calls[0])


def test_the_check_can_be_switched_off(client: TestClient, connect) -> None:
    _, node = tools_node(client, connect, "vm-docker")
    client.app.state.settings.admin_checks = False
    try:
        use(client, finish())
        wait_for(client, start(client, "Gibt es Container, die nicht laufen?").json()["id"], "done")
        assert node.capability_calls == []
    finally:
        client.app.state.settings.admin_checks = True


def test_with_native_calls_the_short_turn_sees_valid_calls_and_only_the_shapes_tools(
    client: TestClient, connect
) -> None:
    from tests.test_agent_native import call, use_native

    _, node = tools_node(client, connect, "vm-docker")
    node.capability_answers["docker.ps"] = PS
    model = use_native(client, call("finish", summary="beets does not run.", findings=[]))
    wait_for(client, start(client, "Are any containers not running?").json()["id"], "done")
    assert len(model.calls) == 1
    first = model.calls[0]
    names = sorted(d["function"]["name"] for d in first["tools"])
    assert "docker_ps" in names and "finish" in names
    assert "system_info" not in names and "compose_projects" not in names
    # the hub's call is an assistant tool call answered by a tool message, as a model's would be
    calls = [m for m in first["messages"] if m.get("tool_calls")]
    answers = [m for m in first["messages"] if m.get("role") == "tool"]
    assert calls[0]["tool_calls"][0]["function"]["name"] == "docker_ps"
    assert answers[0]["tool_call_id"] == calls[0]["tool_calls"][0]["id"]
