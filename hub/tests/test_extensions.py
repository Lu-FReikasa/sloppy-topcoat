"""Hub extensions (D156) with a made-up one, ``demo``: what it registers reaches the agent and the
card's click, and the core keeps its own checks."""

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from topcoat_hub import app_scope, extensions, screen_reads, tool_groups
from topcoat_hub.auth import CurrentUser
from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.tools import Caller, ToolError

SCHEMA = {
    "type": "object",
    "properties": {"name": {"type": "string"}},
    "required": ["name"],
    "additionalProperties": False,
}
APPLIED: list[tuple[uuid.UUID, dict[str, Any], bool]] = []


async def _list(sessionmaker: Any, user_id: uuid.UUID, given: dict[str, Any]) -> dict[str, Any]:
    return {"owner": str(user_id), "name": given["name"]}


async def _prepare(
    sessionmaker: Any, user_id: uuid.UUID, given: dict[str, Any], language: str
) -> extensions.Prepared:
    return extensions.Prepared(
        input=given, preview=f"+{given['name']}", effect="adds it", who_notices="you", way_back="-"
    )


async def _apply(
    sessionmaker: Any, user_id: uuid.UUID, given: dict[str, Any], screen_read: bool
) -> dict[str, Any]:
    APPLIED.append((user_id, given, screen_read))
    return {"ok": True, "output": given}


async def _marked(db: Any, user_id: uuid.UUID, capability: str, given: Any, got: Any) -> bool:
    return got == {"screen": True}


def demo(**changed: Any) -> extensions.Extension:
    fields: dict[str, Any] = {
        "name": "demo",
        "label": "a made-up list",
        "applications": ("chat", None),
        "tools": (extensions.Tool("demo.list", "Lists.", SCHEMA, _list),),
        "cards": (
            extensions.Card(
                kind="x_demo_add",
                capability="demo.add",
                description="Adds.",
                input_schema=SCHEMA,
                prepare=_prepare,
                apply=_apply,
                title=lambda given, preview, lang: f"Add {given['name']}",
                target="name",
            ),
        ),
        "screen_marked": _marked,
    }
    return extensions.Extension(**{**fields, **changed})


@pytest.fixture
def installed() -> Iterator[extensions.Extension]:
    ext = demo()
    extensions.install(ext)
    APPLIED.clear()
    yield ext
    extensions.uninstall("demo")


def caller(application: str | None) -> Caller:
    return Caller(DEV_ADMIN_ID, True, "agent", application)


def call(client: TestClient, fn: Any, *args: Any) -> Any:
    return client.portal.call(lambda: fn(*args))


@pytest.mark.parametrize(
    "changed",
    [
        {"name": "sheets"},
        {"name": "docker"},
        {"name": "Demo"},
        {"screen_marked": None},
        {"tools": (extensions.Tool("other.list", "x", SCHEMA, _list),)},
    ],
)
def test_an_extension_that_breaks_a_rule_is_not_installed(changed: dict[str, Any]) -> None:
    before = tool_groups.KEYS
    with pytest.raises(extensions.ExtensionError):
        extensions.install(demo(**changed))
    assert before == tool_groups.KEYS


def test_uninstalling_takes_the_group_away(installed: extensions.Extension) -> None:
    assert "demo" in tool_groups.SELECTABLE and tool_groups.group_of("demo.list") == "demo"
    extensions.uninstall("demo")
    assert "demo" not in tool_groups.KEYS and "demo" not in tool_groups.HUB_VIEWS


def test_its_read_tool_is_offered_and_checked(
    client: TestClient, installed: extensions.Extension
) -> None:
    adapter = client.app.state.agents.tools
    offered = {t["capability"] for t in call(client, adapter.available, caller("chat"))}
    assert "demo.list" in offered
    other = {t["capability"] for t in call(client, adapter.available, caller("dev"))}
    assert "demo.list" not in other

    def run(application: str, given: dict[str, Any]) -> Any:
        return client.portal.call(
            lambda: adapter.invoke(caller(application), installed.node_id, "demo.list", given, None)
        )

    assert run("chat", {"name": "a"})["output"] == {"owner": str(DEV_ADMIN_ID), "name": "a"}
    with pytest.raises(ToolError, match="not allowed"):
        run("dev", {"name": "a"})
    with pytest.raises(ToolError) as bad:
        run("chat", {"name": 1})
    assert bad.value.code == "bad_input"


def test_the_chat_program_keeps_the_group(
    client: TestClient, installed: extensions.Extension
) -> None:
    async def ceiling() -> dict[str, Any]:
        async with client.app.state.sessionmaker() as db:
            user = CurrentUser(str(DEV_ADMIN_ID), "dev", "admin")
            return await app_scope.ceiling(db, user, "chat")

    groups = client.portal.call(ceiling)["groups"]
    assert groups is None or "demo" in groups


def test_its_results_go_through_its_screen_check(
    client: TestClient, installed: extensions.Extension
) -> None:
    async def marked(got: Any) -> bool:
        async with client.app.state.sessionmaker() as db:
            return await screen_reads.result_marked(db, DEV_ADMIN_ID, "demo.list", {}, got)

    assert screen_reads.reads_stored("demo.list")
    assert call(client, marked, {"screen": True}) is True
    assert call(client, marked, {"screen": False}) is False


def card(client: TestClient, given: dict[str, Any], reason: str = "asked for it") -> tuple:
    proposals = client.app.state.proposals
    chat = caller("chat")
    proposable = call(client, client.app.state.tools.proposable_tools, chat)
    item = {"node": "demo", "capability": "demo.add", "input": given, "reason": reason}
    call(client, proposals._extension_prepare, chat, [item], proposable, "en")
    return proposals._check(chat, None, item, proposable, {}, {}, "en")


def store(client: TestClient, row: Any) -> None:
    async def add() -> None:
        async with client.app.state.sessionmaker() as db:
            db.add(row)
            await db.commit()

    client.portal.call(add)


def test_a_card_changes_nothing_until_the_click(
    client: TestClient, installed: extensions.Extension, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client.app.state.settings, "proposals_enabled", True)
    p, why = card(client, {"name": "a"})
    assert why == "" and p is not None
    assert (p.kind, p.node_id, p.node_name, p.preview) == ("x_demo_add", None, "demo", "+a")
    store(client, p)
    assert APPLIED == []
    r = client.post(f"/api/agent/proposals/{p.id}/execute", headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "executed", r.json()
    assert APPLIED == [(DEV_ADMIN_ID, {"name": "a"}, False)]


def test_bad_input_or_no_reason_makes_no_card(
    client: TestClient, installed: extensions.Extension
) -> None:
    p, why = card(client, {"nope": 1})
    assert p is None and "does not fit" in why
    p, why = card(client, {"name": "a"}, reason="")
    assert p is None and "missing reason" in why


def test_a_card_of_a_removed_extension_is_not_run(
    client: TestClient, installed: extensions.Extension, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client.app.state.settings, "proposals_enabled", True)
    p, _ = card(client, {"name": "a"})
    store(client, p)
    extensions.uninstall("demo")
    r = client.post(f"/api/agent/proposals/{p.id}/execute", headers=AUTH)
    assert r.status_code == 409 and "extension_missing" in r.text, r.text
    extensions.install(installed)
    r = client.post(f"/api/agent/proposals/{p.id}/execute", headers=AUTH)
    assert r.json()["status"] == "executed", r.text
