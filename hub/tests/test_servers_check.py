"""The chat's quick look at every server (servers_check.py): fixed rules, no agent run."""

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from tests.conftest import AUTH
from tests.test_chat_tools import ask_with, new_conv, sent_messages, world  # noqa: F401
from topcoat_hub import servers_check

NOW = datetime(2026, 12, 23, 18, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    "said",
    [
        "Laufen alle Server wie gewollt?",
        "Kannst du mir sagen, wie der Status meiner Server gerade ist?",
        "Ist bei den Servern alles in Ordnung?",
        "sind alle Rechner online",
        "Are all my servers fine?",
        "How are my machines doing?",
    ],
)
def test_the_plain_question_is_seen(said: str) -> None:
    assert servers_check.asks(said)


@pytest.mark.parametrize(
    "said",
    [
        "Warum laufen meine Server so langsam?",
        "Starte alle Server neu, wenn es ok ist",
        "Welche Server laufen auf meinen Rechnern?",
        "Gab es gestern Fehler auf den Servern, läuft alles?",
        "Hallo, hörst du mich gut?",
        "Erklär mir den Status der Server",
    ],
)
def test_a_question_that_needs_more_is_left_alone(said: str) -> None:
    assert not servers_check.asks(said)


def tool(node: str, capability: str) -> dict[str, Any]:
    return {
        "node": node,
        "node_id": str(uuid.uuid5(uuid.NAMESPACE_DNS, node)),
        "capability": capability,
    }


TOOLS = [
    tool("tools-a", "health.check"),
    tool("tools-a", "kuma.monitors"),
    tool("tools-b", "health.check"),
    tool("tools-b", "docker.ps"),
]


def reads(problems: list[str], down: tuple[str, ...] = (), broken: str = "") -> Any:
    async def read(node_id: uuid.UUID, capability: str, _args: dict[str, Any]) -> dict[str, Any]:
        if broken and str(node_id) == tool(broken, "")["node_id"]:
            raise RuntimeError("gone")
        if capability == "kuma.monitors":
            rows = [{"name": n, "status": "down"} for n in down]
            return {"ok": True, "output": {"monitors": rows}}
        on_a = str(node_id) == tool("tools-a", "")["node_id"]
        return {"ok": True, "output": {"problems": problems if on_a else []}}

    return read


@pytest.mark.asyncio
async def test_all_is_well_in_one_line() -> None:
    found = await servers_check.look(TOOLS, reads([]))
    said = servers_check.text(found, {}, [], [])
    assert said.startswith("VERDICT: everything looks normal.\n")
    assert "Checked just now: tools-a, tools-b" in said


@pytest.mark.asyncio
async def test_what_is_known_for_long_is_no_news_and_what_is_new_is() -> None:
    found = await servers_check.look(TOOLS, reads(["unit failed: x.service"], ("Scan",)))
    unit, scan = (f["fingerprint"] for f in found[0].findings)
    old = (NOW - timedelta(days=5)).isoformat()
    digests = [SimpleNamespace(findings=[{"fingerprint": unit, "first_seen": old}])]
    known = servers_check.known_since(digests, NOW)
    said = servers_check.text(found, known, [], [])
    assert "servers look normal; 1 new thing(s) need a look, on " in said
    assert '"Scan"' in said and "x.service" not in said and "unchanged, no alarm: 1 issue" in said
    # the person asks which ones
    said = servers_check.text(found, known, [], [], details=True)
    assert "x.service" in said and "since 2026-12-18" in said
    known = {unit: "2026-12-18", scan: "2026-12-18"}
    assert "everything looks normal, nothing new" in servers_check.text(found, known, [], [])


@pytest.mark.asyncio
async def test_a_server_that_does_not_answer_is_never_normal() -> None:
    found = await servers_check.look(TOOLS, reads([], broken="tools-b"))
    said = servers_check.text(found, {}, [], [])
    assert (
        "; 1 new thing(s) need a look, on tools-b." in said and "tools-b: could not be read" in said
    )
    alone = servers_check.text([], {}, [], ["tools-c"])
    assert alone.startswith("VERDICT: 0 of 1 servers look normal; 1 new thing(s)")
    calm = [servers_check.Server("tools-a"), servers_check.Server("tools-b", problem="timeout")]
    assert servers_check.text(calm, {}, [], []).startswith("VERDICT: 1 of 2 servers look normal;")
    # a machine asleep by its own rule is no fault
    fine = await servers_check.look(TOOLS, reads([]))
    said = servers_check.text(fine, {}, ["tools-c"], [])
    assert said.startswith("VERDICT: everything looks normal.") and "Asleep" in said


def test_the_chat_answers_it_with_one_model_call_and_no_run(
    client: Any,
    world: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, tnode, model = world
    # the canned node offers no health.check: any tool of it stands in for it here
    monkeypatch.setattr(servers_check, "HEALTH", "system.info")
    monkeypatch.setattr(servers_check, "WINDOW", {})
    tnode.capability_answers["system.info"] = {"problems": []}
    before = len(model.proxy_requests)
    conv = new_conv(client)
    # as the one chat is set up: its tool groups leave the machines to Verwaltung (D149)
    scope = {"nodes": None, "groups": ["notes", "topcoat"], "internet": None}
    done = client.patch(f"/api/conversations/{conv}", headers=AUTH, json={"tool_scope": scope})
    assert done.status_code == 200, done.text
    ask_with(client, conv, "Laufen alle Server wie gewollt?")
    assert len(model.proxy_requests) == before + 1
    said = sent_messages(model)[-1]["content"]
    assert "[E1] servers_overview (live)" in said and "VERDICT: everything looks normal." in said
    # one question, one answer: no second row is left "running"
    rows = client.get(f"/api/conversations/{conv}", headers=AUTH).json()["messages"]
    assert [(m["role"], m["status"]) for m in rows] == [
        ("user", "complete"),
        ("assistant", "complete"),
    ]
    assert client.get("/api/agent/tasks", headers=AUTH).json() in ([], {"tasks": []})
