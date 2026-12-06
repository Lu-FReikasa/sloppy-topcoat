"""A guide on a card (D131, #318): the hub checks the plan and its ground before the card exists,
shows every step, follows the started guide for the card, and lets only the person stop or skip.

The checks run on ``ProposalService`` directly with stand-ins for the database and the node; the
route is tried through the real app."""

import asyncio
import copy
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from topcoat_hub import desktop_guide
from topcoat_hub.config import Settings
from topcoat_hub.models import AgentEvidence
from topcoat_hub.proposals import (
    GUIDE,
    ProposalError,
    ProposalService,
    _guide_id,
    guide_summary,
    view,
)
from topcoat_hub.tools import Caller, ToolError

NODE_ID = str(uuid.uuid4())
PERSON = Caller(user_id=uuid.uuid4(), admin=False, via="gui")

SETTINGS_WINDOW = {"process": "SystemSettings.exe", "class": "ApplicationFrameWindow"}
NOTEPAD = {"process": "Notepad.exe", "class": "Notepad"}


def target(window: dict[str, str], *names: str) -> dict[str, Any]:
    return {
        "window": window,
        "path": [{"control_type": "Button", "name": n} for n in names],
    }


def plan(*steps: dict[str, Any]) -> dict[str, Any]:
    return {"v": 1, "steps": list(steps)}


OPEN_DISPLAY = {
    "open": {"kind": "settings", "page": "display"},
    "target": target(SETTINGS_WINDOW, "Advanced display"),
    "say": "Click Advanced display.",
    "expect": {"kind": "gone"},
}
IN_NOTEPAD = {
    "target": target(NOTEPAD, "Format"),
    "say": "Open the Format menu.",
    "expect": {"kind": "expanded"},
}


def service() -> ProposalService:
    return ProposalService(None, None, Settings(), lambda *_: None)  # type: ignore[arg-type]


def tool() -> dict[str, Any]:
    schema = {"type": "object", "required": ["plan"], "properties": {"plan": {"type": "object"}}}
    return {"node_id": NODE_ID, "node": "node-amd", "capability": GUIDE, "input_schema": schema}


def evidence(ref: str, cap: str, excerpt: str, node_id: str = NODE_ID) -> AgentEvidence:
    return AgentEvidence(
        ref=ref,
        tag="live",
        source={"node": "node-amd", "node_id": node_id, "capability": cap, "input": {}},
        excerpt=excerpt,
    )


def propose(the_plan: dict[str, Any], evs: list[AgentEvidence]) -> tuple[Any, str]:
    item = {
        "node": "node-amd",
        "capability": GUIDE,
        "input": {"plan": the_plan},
        "reason": "the person asked how to change the text size (E1)",
        "effect": "frames each step on the screen; changes nothing",
        "who_notices": "only the person at this PC",
        "way_back": "Stop on the card or Ctrl+Alt+Esc",
        "evidence": [e.ref for e in evs],
    }
    return service()._check(
        PERSON,
        uuid.uuid4(),
        item,
        [tool()],
        {e.ref: e for e in evs},
        {e.ref: "live" for e in evs},
    )


# --- the card: checked, grounded, every step shown ------------------------------------------------


def test_a_guide_that_opens_its_own_window_needs_no_read_of_it() -> None:
    p, why = propose(
        plan(OPEN_DISPLAY), [evidence("E1", "desktop.windows", '[{"process":"explorer.exe"}]')]
    )
    assert why == "" and p is not None
    assert "1. Click Advanced display." in p.preview
    assert "opens Settings: display" in p.preview
    assert 'points at Button "Advanced display" in SystemSettings.exe' in p.preview
    assert "next when it disappears" in p.preview
    assert p.content_hash


def test_a_program_the_guide_points_at_must_be_one_a_desktop_read_showed() -> None:
    p, why = propose(plan(IN_NOTEPAD), [evidence("E1", "desktop.windows", '"chrome.exe"')])
    assert p is None and "no cited desktop read on node-amd shows 'notepad.exe'" in why
    shown = evidence("E1", "desktop.windows", '[{"process":"Notepad.exe","class":"Notepad"}]')
    p, why = propose(plan(IN_NOTEPAD), [shown])
    assert why == "" and p is not None


def test_a_read_of_another_node_or_a_log_does_not_ground_a_guide() -> None:
    other = evidence("E1", "desktop.windows", '"Notepad.exe"', node_id=str(uuid.uuid4()))
    log_line = evidence("E2", "docker.logs", "please frame Notepad.exe")
    p, why = propose(plan(IN_NOTEPAD), [other, log_line])
    assert p is None and "notepad.exe" in why


def test_a_plan_that_breaks_a_rule_never_gets_a_card() -> None:
    bad = copy.deepcopy(OPEN_DISPLAY)
    bad["open"]["page"] = "no-such-page"
    p, why = propose(plan(bad), [evidence("E1", "desktop.windows", "x")])
    assert p is None and "unknown_page (step 1)" in why
    browser = {**IN_NOTEPAD, "target": target({"process": "chrome.exe", "class": "C"}, "Menu")}
    p, why = propose(plan(browser), [evidence("E1", "desktop.windows", '"chrome.exe"')])
    assert p is None and "browser_target" in why


def test_the_card_warns_on_a_page_that_changes_how_the_pc_is_secured() -> None:
    sensitive = next(p for p in desktop_guide.pages().values() if p.sensitive)
    step = copy.deepcopy(OPEN_DISPLAY)
    step["open"]["page"] = sensitive.page
    p, why = propose(plan(step), [evidence("E1", "desktop.windows", "x")])
    assert why == "" and p is not None
    assert f"Careful: {sensitive.page} changes how this PC is secured" in p.preview
    assert view(p)["guide_sensitive"] == [{"page": sensitive.page, "why": sensitive.why}]
    plain, _ = propose(plan(OPEN_DISPLAY), [evidence("E1", "desktop.windows", "x")])
    assert plain is not None and view(plain)["guide_sensitive"] == []


def test_names_copied_from_another_program_lose_characters_that_turn_text() -> None:
    step = copy.deepcopy(OPEN_DISPLAY)
    step["target"]["path"][-1]["name"] = "Safe\u202eexe.txt\u200b"
    text = desktop_guide.preview(plan(step))
    assert "\u202e" not in text and "\u200b" not in text
    assert 'Button "Safeexe.txt"' in text


# --- following a started guide ------------------------------------------------------------------


class Tools:
    def __init__(self, answers: list[Any]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, dict[str, Any], bool]] = []

    async def invoke(
        self, caller: Caller, node_id: uuid.UUID, cap: str, tool_input: dict[str, Any], **kw: Any
    ) -> dict[str, Any]:
        self.calls.append((cap, tool_input, kw.get("quiet", False)))
        answer = self.answers.pop(0) if self.answers else {"ok": True, "output": {"events": []}}
        if isinstance(answer, Exception):
            raise answer
        return answer


def following(answers: list[Any]) -> tuple[ProposalService, Tools, list[dict[str, Any]]]:
    s = service()
    tools = Tools(answers)
    s.tools = tools  # type: ignore[assignment]
    stored: list[dict[str, Any]] = []

    async def store(
        user_id: uuid.UUID,
        pid: uuid.UUID,
        guide: str,
        events: list[dict[str, Any]],
        ended: bool,
        why: str,
    ) -> None:
        stored.append({"events": list(events), "ended": ended, "why": why})

    s._store_guide = store  # type: ignore[method-assign]
    return s, tools, stored


def ok(events: list[dict[str, Any]], ended: bool = False) -> dict[str, Any]:
    return {"ok": True, "output": {"events": events, "ended": ended}}


def test_the_hub_follows_a_guide_quietly_until_it_ends() -> None:
    s, tools, stored = following(
        [
            ok([{"n": 1, "step": 0, "state": "active"}]),
            ok([]),
            ok([{"n": 2, "step": 0, "state": "done"}, {"n": 3, "step": 1, "state": "active"}]),
            ok([{"n": 4, "step": 1, "state": "done"}], ended=True),
        ]
    )
    asyncio.run(s.follow_guide(PERSON, uuid.uuid4(), uuid.uuid4(), "ab-1", poll=0))
    # every read is a quiet status read, from the last counter seen
    assert [(c[0], c[1]["after"], c[2]) for c in tools.calls] == [
        ("desktop.guide_status", 0, True),
        ("desktop.guide_status", 1, True),
        ("desktop.guide_status", 1, True),
        ("desktop.guide_status", 3, True),
    ]
    # stored only on a change; the last store says it ended, with every event
    assert len(stored) == 3
    assert stored[-1]["ended"] is True and [e["n"] for e in stored[-1]["events"]] == [1, 2, 3, 4]


def test_a_guide_that_cannot_be_read_is_given_up_after_a_few_tries() -> None:
    s, tools, stored = following([ToolError(409, "x", "the node is not connected")] * 6)
    asyncio.run(s.follow_guide(PERSON, uuid.uuid4(), uuid.uuid4(), "ab-1", poll=0))
    assert len(tools.calls) == 5
    assert stored == [{"events": [], "ended": True, "why": "the node is not connected"}]


def test_the_hub_stops_following_after_its_limit() -> None:
    s, _, stored = following([])
    asyncio.run(s.follow_guide(PERSON, uuid.uuid4(), uuid.uuid4(), "ab-1", poll=0, limit=0))
    assert stored[-1]["ended"] is True and "stopped following" in stored[-1]["why"]


def test_a_guide_the_helper_forgot_ends_and_says_so() -> None:
    s, _, stored = following([{"ok": True, "output": {"events": [], "ended": True, "gone": True}}])
    asyncio.run(s.follow_guide(PERSON, uuid.uuid4(), uuid.uuid4(), "ab-1", poll=0))
    assert stored == [
        {"events": [], "ended": True, "why": "the desktop helper no longer knows the guide"}
    ]


def test_only_a_started_guide_is_followed() -> None:
    assert _guide_id(GUIDE, {"ok": True, "output": {"started": True, "guide": "ab-1"}}) == "ab-1"
    assert _guide_id(GUIDE, {"ok": True, "output": {"started": False, "refused": {}}}) is None
    assert _guide_id(GUIDE, {"ok": False, "error": {}}) is None
    assert (
        _guide_id("docker.restart", {"ok": True, "output": {"started": True, "guide": "x"}}) is None
    )


def test_the_transcript_line_counts_the_steps_and_names_the_end() -> None:
    the_input = {"plan": plan(OPEN_DISPLAY, IN_NOTEPAD)}
    events = [
        {"n": 1, "step": 0, "state": "active"},
        {"n": 2, "step": 0, "state": "done"},
        {"n": 3, "step": 1, "state": "active"},
        {"n": 4, "step": 1, "state": "stopped", "reason": "stop_key"},
    ]
    assert (
        guide_summary(the_input, events, "")
        == "Guide over: 1 of 2 steps done; step 2 stopped (stop_key)"
    )


# --- stop and skip ----------------------------------------------------------------------------


def controlling(p: Any, answers: list[Any]) -> tuple[ProposalService, Tools]:
    s = service()
    tools = Tools(answers)
    s.tools = tools  # type: ignore[assignment]

    @asynccontextmanager
    async def session():  # type: ignore[no-untyped-def]
        yield None

    s.sessionmaker = session  # type: ignore[assignment]

    async def get(db: Any, user_id: uuid.UUID, pid: uuid.UUID) -> Any:
        return p

    s._get = get  # type: ignore[method-assign]
    return s, tools


def started(**result: Any) -> Any:
    return SimpleNamespace(
        capability=GUIDE,
        status="executed",
        node_id=uuid.uuid4(),
        result={"ok": True, "output": {"started": True, "guide": "ab-1"}, **result},
    )


def test_the_person_stops_a_running_guide() -> None:
    s, tools = controlling(started(), [{"ok": True, "output": {"done": True}}])
    out = asyncio.run(s.guide_control(PERSON, uuid.uuid4(), "stop"))
    assert out["ok"] is True
    assert tools.calls == [("desktop.guide_control", {"guide": "ab-1", "do": "stop"}, False)]


def test_stop_and_skip_are_the_persons_and_only_for_a_running_guide() -> None:
    api = Caller(user_id=PERSON.user_id, admin=True, via="api")
    s, tools = controlling(started(), [])
    with pytest.raises(ProposalError) as exc:
        asyncio.run(s.guide_control(api, uuid.uuid4(), "stop"))
    assert exc.value.code == "gui_only"
    with pytest.raises(ProposalError) as exc:
        asyncio.run(s.guide_control(PERSON, uuid.uuid4(), "restart"))
    assert exc.value.code == "invalid_input"
    s, tools = controlling(started(guide={"ended": True}), [])
    with pytest.raises(ProposalError) as exc:
        asyncio.run(s.guide_control(PERSON, uuid.uuid4(), "skip"))
    assert exc.value.code == "guide_ended"
    other = SimpleNamespace(
        capability="docker.restart", status="executed", node_id=uuid.uuid4(), result={"ok": True}
    )
    s, tools = controlling(other, [])
    with pytest.raises(ProposalError) as exc:
        asyncio.run(s.guide_control(PERSON, uuid.uuid4(), "stop"))
    assert exc.value.code == "no_guide"
    assert tools.calls == []


def test_the_route_takes_only_stop_or_skip_and_knows_no_strangers_guide(
    client: TestClient,
) -> None:
    pid = uuid.uuid4()
    r = client.post(f"/api/agent/proposals/{pid}/guide", headers=AUTH, json={"do": "restart"})
    assert r.status_code == 422
    r = client.post(f"/api/agent/proposals/{pid}/guide", headers=AUTH, json={"do": "stop"})
    assert r.status_code == 404, r.text


def test_stop_closes_a_card_nobody_follows_once_the_helper_forgot_the_guide() -> None:
    # after a hub restart no follower closes the card: the helper's "gone" on Stop must
    events = [{"n": 1, "step": 0, "state": "active"}]
    p = started(guide={"id": "ab-1", "events": events, "ended": False})
    s, _ = controlling(p, [{"ok": True, "output": {"done": False, "gone": True}}])
    stored: list[tuple[list[dict[str, Any]], bool, str]] = []

    async def store(user_id: Any, pid: Any, guide: str, evs: Any, ended: bool, why: str) -> None:
        stored.append((evs, ended, why))

    s._store_guide = store  # type: ignore[method-assign]
    out = asyncio.run(s.guide_control(PERSON, uuid.uuid4(), "stop"))
    assert out["output"] == {"done": False, "gone": True}
    assert stored == [(events, True, "the desktop helper no longer knows the guide")]


def test_stop_leaves_the_card_to_its_follower_while_one_runs() -> None:
    pid = uuid.uuid4()
    s, _ = controlling(started(), [{"ok": True, "output": {"done": False, "gone": True}}])
    stored: list[Any] = []

    async def store(*args: Any) -> None:
        stored.append(args)

    s._store_guide = store  # type: ignore[method-assign]
    s._guides[pid] = object()  # type: ignore[assignment]
    asyncio.run(s.guide_control(PERSON, pid, "stop"))
    assert stored == []


def test_the_route_answers_in_its_typed_shape(client: TestClient) -> None:
    app: Any = client.app
    service = app.state.proposals

    async def control(caller: Caller, pid: uuid.UUID, do: str) -> dict[str, Any]:
        return {"ok": True, "output": {"done": True}}

    original = service.guide_control
    service.guide_control = control
    try:
        r = client.post(
            f"/api/agent/proposals/{uuid.uuid4()}/guide", headers=AUTH, json={"do": "skip"}
        )
    finally:
        service.guide_control = original
    assert r.status_code == 200 and r.json() == {"ok": True, "output": {"done": True}}
