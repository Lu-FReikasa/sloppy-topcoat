"""Block programs through the hub: validation, a run on fake nodes, rights."""

import json
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from tests.conftest import AUTH, TEST_DB_URL
from tests.fakenode import online_node

PROGRAM: dict[str, Any] = {
    "name": "write_and_check",
    "inputs": {"question": "text"},
    "stack": [
        {"b": "ask", "prompt": "{{question}}", "pick": {"rank": "largest"}, "out": "draft"},
        {"b": "check", "in": "draft", "question": "question", "out": "v"},
        {
            "b": "repeat_until",
            "cond": "v.ok",
            "stack": [
                {"b": "revise", "draft": "draft", "issues": "v", "out": "draft"},
                {"b": "check", "in": "draft", "question": "question", "out": "v"},
            ],
        },
    ],
}


def wait_done(client: TestClient, run_id: str, seconds: float = 20.0) -> dict[str, Any]:
    end = time.time() + seconds
    while time.time() < end:
        view = client.get(f"/api/blocks/runs/{run_id}", headers=AUTH).json()
        if view["status"] != "running":
            return view  # type: ignore[no-any-return]
        time.sleep(0.05)
    raise AssertionError("the run did not finish")


def test_catalogue_programs_and_validation(client: TestClient) -> None:
    cat = client.get("/api/blocks/catalogue", headers=AUTH).json()
    assert "compare" in cat["blocks"] and "text" in cat["types"]
    names = [p["name"] for p in client.get("/api/blocks/programs", headers=AUTH).json()]
    assert "research_report" in names
    ok = client.post("/api/blocks/validate", headers=AUTH, json={"program": PROGRAM}).json()
    assert ok["ok"] is True
    bad = {**PROGRAM, "stack": [{"b": "check", "in": "nothing", "out": "v"}]}
    res = client.post("/api/blocks/validate", headers=AUTH, json={"program": bad}).json()
    assert res["ok"] is False and "nothing" in res["error"]


def test_a_program_runs_on_the_pool_and_revises_until_the_check_is_satisfied(
    client: TestClient, connect
) -> None:
    node = online_node(client, connect, "node-a", loaded=["small", "big"])
    seen: list[str] = []

    def answer(req: dict[str, Any]) -> str | None:
        system = req["messages"][0]["content"]
        user = req["messages"][-1]["content"]
        seen.append(req.get("model", ""))
        if system.startswith("You check"):
            return json.dumps(
                {"ok": "second" in user, "issues": [] if "second" in user else ["too thin"]}
            )
        if system.startswith("You revise"):
            return "second version"
        return "first version"

    node.answer_fn = answer
    node.stream_text_fn = answer  # the hub streams its own requests
    started = client.post(
        "/api/blocks/runs", headers=AUTH, json={"program": PROGRAM, "inputs": {"question": "why?"}}
    )
    assert started.status_code == 202, started.text
    view = wait_done(client, started.json()["id"])
    assert view["status"] == "ok", view
    assert view["variables"]["draft"] == "second version"
    assert view["variables"]["v"]["ok"] is True
    assert view["authors"]["draft"] == "big"  # the reviser is the author's model
    events = [s["event"] for s in view["steps"]]
    assert events[0] == "step" and events[-1] == "run"
    # a stranger cannot read the run
    assert client.get(f"/api/blocks/runs/{view['id']}").status_code in (401, 403)
    # every model call left its record under the run's own id (block_steps.py)
    with create_engine(TEST_DB_URL).connect() as db:
        rows = db.execute(
            text("SELECT program, answer FROM block_steps WHERE run_id = :r ORDER BY id"),
            {"r": view["id"]},
        ).all()
    assert {r.program for r in rows} == {"write_and_check"}
    # written, checked, revised, checked again
    assert [r.answer for r in rows[::2]] == ["first version", "second version"] and len(rows) == 4


def test_a_bad_program_or_name_is_refused(client: TestClient) -> None:
    r = client.post("/api/blocks/runs", headers=AUTH, json={"name": "nope", "inputs": {}})
    assert r.status_code == 404
    r = client.post("/api/blocks/runs", headers=AUTH, json={"inputs": {}})
    assert r.status_code == 422
    r = client.post(
        "/api/blocks/runs",
        headers=AUTH,
        json={
            "program": {"name": "x", "inputs": {"q": "text"}, "stack": [{"b": "nope"}]},
            "inputs": {"q": "a"},
        },
    )
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_program"


def test_a_run_without_a_pool_model_fails_with_a_reason(client: TestClient) -> None:
    started = client.post(
        "/api/blocks/runs", headers=AUTH, json={"program": PROGRAM, "inputs": {"question": "q"}}
    )
    view = wait_done(client, started.json()["id"])
    assert view["status"] == "failed" and "no model" in view["error"]


def test_an_exclusive_pick_unloads_the_other_models_of_the_node(
    client: TestClient, connect
) -> None:
    node = online_node(client, connect, "node-a", loaded=["small", "big"])
    node.answer_fn = lambda req: "an answer"
    node.stream_text_fn = lambda req: "an answer"
    program = {
        "name": "exclusive",
        "inputs": {"question": "text"},
        "stack": [
            {
                "b": "ask",
                "prompt": "{{question}}",
                "pick": {"fixed": "big@node-a", "exclusive": True},
                "out": "a",
            }
        ],
    }
    r = client.post(
        "/api/blocks/runs", headers=AUTH, json={"program": program, "inputs": {"question": "q"}}
    )
    view = wait_done(client, r.json()["id"])
    assert view["status"] == "ok", view
    loaded = {
        m["name"]: m["loaded"]
        for m in client.get("/api/scheduling/pools", headers=AUTH).json()["nodes"][0]["models"]
    }
    assert loaded["small"] is False and loaded["big"] is True


def test_an_exclusive_check_takes_an_empty_node_and_leaves_the_author_loaded(
    client: TestClient, connect
) -> None:
    """#571: the author's model stays loaded on its node; the check goes to the node that can load
    the check model without unloading anything (before, the pick's node lost the author)."""
    free = online_node(client, connect, "node-a", loaded=[])
    author = online_node(client, connect, "node-b", loaded=["small"])
    asked: dict[str, list[str]] = {"node-a": [], "node-b": []}
    for name, node in (("node-a", free), ("node-b", author)):

        def answer(req: dict[str, Any], name: str = name) -> str:
            asked[name].append(req.get("model", ""))
            return json.dumps({"ok": True, "issues": []}) if "check" in str(req) else "a draft"

        node.answer_fn = answer
        node.stream_text_fn = answer
    program = {
        "name": "exclusive_check",
        "inputs": {"question": "text"},
        "stack": [
            {"b": "ask", "prompt": "{{question}}", "pick": {"fixed": "small@node-b"}, "out": "d"},
            {
                "b": "check",
                "in": "d",
                "question": "question",
                "pick": {"other_than": ["d"], "exclusive": True},
                "out": "v",
            },
        ],
    }
    r = client.post(
        "/api/blocks/runs", headers=AUTH, json={"program": program, "inputs": {"question": "q"}}
    )
    view = wait_done(client, r.json()["id"])
    assert view["status"] == "ok", view
    pick = [s for s in view["steps"] if s["event"] == "pick"][-1]
    assert (pick["model"], pick["node"]) == ("big", "node-a"), pick
    # the draft ran on node-b, the check on node-a only
    assert set(asked["node-b"]) == {"small"} and set(asked["node-a"]) == {"big"}
    nodes = client.get("/api/scheduling/pools", headers=AUTH).json()["nodes"]
    on_b = next(n for n in nodes if n["node"] == "node-b")
    assert {m["name"]: m["loaded"] for m in on_b["models"]}["small"] is True


def test_programs_are_saved_listed_run_by_name_and_deleted(client: TestClient) -> None:
    copy = {**PROGRAM, "name": "my_copy", "title": "My copy"}
    r = client.put("/api/blocks/programs/my_copy", headers=AUTH, json={"program": copy})
    assert r.status_code == 200, r.text
    listed = client.get("/api/blocks/programs", headers=AUTH).json()
    mine = next(p for p in listed if p["name"] == "my_copy")
    assert mine["builtin"] is False and mine["title"] == "My copy"
    assert next(p for p in listed if p["name"] == "research_report")["builtin"] is True
    # it runs by name (no pool here, so it fails for want of a model, but it started)
    started = client.post(
        "/api/blocks/runs", headers=AUTH, json={"name": "my_copy", "inputs": {"question": "q"}}
    )
    assert started.status_code == 202
    # a shipped program is not overwritten, a name must match, an invalid program is refused
    assert (
        client.put(
            "/api/blocks/programs/research_report", headers=AUTH, json={"program": copy}
        ).status_code
        == 409
    )
    assert (
        client.put("/api/blocks/programs/other", headers=AUTH, json={"program": copy}).status_code
        == 422
    )
    bad = {**copy, "stack": [{"b": "nope"}]}
    assert (
        client.put("/api/blocks/programs/my_copy", headers=AUTH, json={"program": bad}).status_code
        == 422
    )
    assert client.delete("/api/blocks/programs/my_copy", headers=AUTH).status_code == 200
    assert client.delete("/api/blocks/programs/my_copy", headers=AUTH).status_code == 404
    assert all(
        p["name"] != "my_copy" for p in client.get("/api/blocks/programs", headers=AUTH).json()
    )


def test_the_catalogue_tells_the_editor_what_it_needs_for_typed_fields(client: TestClient) -> None:
    cat = client.get("/api/blocks/catalogue", headers=AUTH).json()
    assert cat["hook_booleans"] == ["step_check", "claims", "second_reader"]
    assert cat["hook_numbers"]["repeat_guard"] == [1, 20]
    assert "research" in cat["applications"] and "thorough" in cat["depths"]
    assert cat["blocks"]["check"] == {
        "required": ["in", "out"],
        "optional": ["question", "pick", "think", "lint", "decides", "max_tokens"],
    }


# The editor of the web page applies the same typing rules (web/src/blocks/edit.ts, `analyze`) so
# that a move which cannot work is refused before it snaps into place. These cases are in both test
# suites (edit.test.ts, "agrees with the hub"): the same program, the same verdict.
RULE_CASES: list[tuple[dict[str, Any], str | None]] = [
    ({"inputs": {"q": "text"}, "stack": [{"b": "set", "value": "{{q}}", "out": "a"}]}, None),
    (
        {"inputs": {"q": "text"}, "stack": [{"b": "check", "in": "nothing", "out": "v"}]},
        "nothing is not defined",
    ),
    (
        {
            "inputs": {"q": "text"},
            "stack": [
                {"b": "check", "in": "q", "out": "v"},
                {"b": "file_report", "in": "v"},
            ],
        },
        "v is verdict, this block needs text",
    ),
    (
        {
            "inputs": {"q": "text"},
            "stack": [
                {"b": "check", "in": "q", "out": "v"},
                {
                    "b": "repeat_until",
                    "cond": "v",
                    "stack": [{"b": "set", "value": "{{q}}", "out": "x"}],
                },
            ],
        },
        "use v.ok here",
    ),
    (
        {
            "inputs": {"q": "text"},
            "stack": [
                {"b": "check", "in": "q", "out": "v"},
                {"b": "repeat_until", "cond": "v.ok", "stack": []},
            ],
        },
        "must write a variable",
    ),
    (
        {
            "inputs": {"q": "text"},
            "stack": [
                {
                    "b": "parallel",
                    "lanes": [
                        [{"b": "set", "value": "{{q}}", "out": "a"}],
                        [{"b": "set", "value": "{{q}}", "out": "a"}],
                    ],
                }
            ],
        },
        "both write a",
    ),
    # #665: a lane with a for_each hands on the gathered list, not the names inside the loop
    (
        {
            "inputs": {"q": "text", "items": "texts"},
            "stack": [
                {
                    "b": "parallel",
                    "lanes": [
                        [
                            {
                                "b": "for_each",
                                "in": "items",
                                "as": "it",
                                "collect": "row",
                                "into": "rows",
                                "stack": [{"b": "set", "value": "{{it}}", "out": "row"}],
                            }
                        ],
                        [{"b": "set", "value": "{{q}}", "out": "other"}],
                    ],
                },
                {"b": "set", "value": "{{rows}}", "out": "y"},
            ],
        },
        None,
    ),
    (
        {
            "inputs": {"q": "text", "items": "texts"},
            "stack": [
                {
                    "b": "parallel",
                    "lanes": [
                        [
                            {
                                "b": "for_each",
                                "in": "items",
                                "as": "it",
                                "collect": "row",
                                "into": "rows",
                                "stack": [{"b": "set", "value": "{{it}}", "out": "row"}],
                            }
                        ],
                        [{"b": "set", "value": "{{q}}", "out": "other"}],
                    ],
                },
                {"b": "set", "value": "{{row}}", "out": "y"},
            ],
        },
        "{{row}} is not defined",
    ),
    # #689: an ask that answers with a list feeds a for_each, in the editor too
    (
        {
            "inputs": {"q": "text"},
            "stack": [
                {"b": "ask", "prompt": "{{q}}", "as": "texts", "out": "items"},
                {
                    "b": "for_each",
                    "in": "items",
                    "as": "it",
                    "stack": [{"b": "set", "value": "{{it}}", "out": "row"}],
                },
            ],
        },
        None,
    ),
    (
        {
            "inputs": {"q": "text"},
            "stack": [{"b": "ask", "prompt": "{{q}}", "as": "list", "out": "items"}],
        },
        "one of text, texts",
    ),
    # review of #704: a list can be avoided as its author and tested for items
    (
        {
            "inputs": {"q": "text"},
            "stack": [
                {"b": "ask", "prompt": "{{q}}", "as": "texts", "out": "subs"},
                {
                    "b": "if",
                    "cond": "not subs",
                    "then": [{"b": "set", "value": "{{q}}", "out": "none"}],
                    "else": [],
                },
                {"b": "ask", "prompt": "{{q}}", "pick": {"other_than": ["subs"]}, "out": "second"},
            ],
        },
        None,
    ),
    (
        {
            "inputs": {"q": "text"},
            "stack": [{"b": "ask", "prompt": "{{q}}", "max_items": 3, "out": "items"}],
        },
        "only for as: texts",
    ),
    # #688: two lanes whose loops use the same item name share it at run time
    (
        {
            "inputs": {"items": "texts"},
            "stack": [
                {
                    "b": "parallel",
                    "lanes": [
                        [
                            {
                                "b": "for_each",
                                "in": "items",
                                "as": "it",
                                "collect": "a",
                                "into": "as_a",
                                "stack": [{"b": "set", "value": "{{it}}", "out": "a"}],
                            }
                        ],
                        [
                            {
                                "b": "for_each",
                                "in": "items",
                                "as": "it",
                                "collect": "b",
                                "into": "as_b",
                                "stack": [{"b": "set", "value": "{{it}}", "out": "b"}],
                            }
                        ],
                    ],
                }
            ],
        },
        "both write it",
    ),
]


@pytest.mark.parametrize(("program", "problem"), RULE_CASES)
def test_the_hub_judges_the_shared_rule_cases(
    client: TestClient, program: dict[str, Any], problem: str | None
) -> None:
    res = client.post(
        "/api/blocks/validate", headers=AUTH, json={"program": {"name": "case", **program}}
    ).json()
    if problem is None:
        assert res["ok"] is True, res
    else:
        assert res["ok"] is False and problem in res["error"], res


def test_stopping_a_run_answers_stopped_and_a_finished_one_is_refused(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import uuid

    from topcoat_hub.services import services_of

    blocks = services_of(client.app).blocks
    gone = client.post(f"/api/blocks/runs/{uuid.uuid4()}/stop", headers=AUTH)
    assert gone.status_code == 409 and gone.json()["detail"]["code"] == "not_running"

    async def stopped(user_id: Any, run_id: Any, wait: float = 10.0) -> bool:
        return True

    monkeypatch.setattr(blocks, "stop", stopped)
    r = client.post(f"/api/blocks/runs/{uuid.uuid4()}/stop", headers=AUTH)
    assert r.status_code == 200 and r.json() == {"stopped": True}


def test_a_title_that_is_no_text_is_refused_and_a_stored_one_does_not_break_the_list(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from topcoat_hub.api import blocks as blocks_api

    odd = {**PROGRAM, "name": "odd", "title": 5}
    r = client.put("/api/blocks/programs/odd", headers=AUTH, json={"program": odd})
    assert r.status_code == 422 and "title" in r.json()["detail"]["message"], r.text

    async def stored(_db: Any) -> dict[str, Any]:  # saved before titles were checked
        return {"odd": {**PROGRAM, "name": "odd", "title": None}}

    monkeypatch.setattr(blocks_api, "_custom", stored)
    listed = client.get("/api/blocks/programs", headers=AUTH)
    assert listed.status_code == 200, listed.text
    assert next(p for p in listed.json() if p["name"] == "odd")["title"] == "odd"
