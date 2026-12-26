"""The tools of an application are a ceiling (app_scope.py): a conversation may switch tools off,
never on beyond what its application allows; the picker offers only those."""

import uuid
from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.test_plugin_registry import research_version
from tests.test_tools import tools_node
from tests.users import make_user
from topcoat_hub import app_scope, tool_groups
from topcoat_hub.agent_store import AgentStore
from topcoat_hub.auth import CurrentUser
from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.tools import Caller

ADMIN = CurrentUser(id=str(DEV_ADMIN_ID), name="admin", role="admin")


def settled(groups: list[str] | None = None, internet: bool = True, nodes=None) -> dict[str, Any]:
    return {"nodes": nodes, "groups": groups, "internet": internet}


def test_a_scope_is_narrowed_to_the_ceiling_and_nothing_comes_back() -> None:
    limit = {"nodes": None, "groups": ["notes"], "internet": True}
    assert app_scope.cap(settled(None), limit)["groups"] == ["notes"]
    assert app_scope.cap(settled(["docker", "notes"]), limit)["groups"] == ["notes"]
    assert app_scope.cap(settled(["docker"]), limit)["groups"] == []
    # a switch the conversation turned off stays off
    assert app_scope.cap(settled(None, internet=False), limit)["internet"] is False
    assert app_scope.cap(settled(None), {**limit, "internet": False})["internet"] is False
    # no ceiling: the scope as it was
    free = {"nodes": None, "groups": None, "internet": None}
    assert app_scope.cap(settled(["docker"]), free) == settled(["docker"])


def test_nodes_are_narrowed_too() -> None:
    limit = {"nodes": ["vm-a"], "groups": None, "internet": None}
    assert app_scope.cap(settled(None, nodes=["vm-a", "vm-b"]), limit)["nodes"] == ["vm-a"]
    assert app_scope.cap(settled(None), limit)["nodes"] == ["vm-a"]


def ceiling(client: TestClient, application: str | None) -> dict[str, Any]:
    async def read() -> dict[str, Any]:
        async with client.app.state.sessionmaker() as db:
            return await app_scope.ceiling(db, ADMIN, application)

    return client.portal.call(read)


def test_the_built_in_applications_keep_to_what_they_need(client: TestClient) -> None:
    chat = ceiling(client, "chat")
    assert (
        chat["groups"] == ["notes", "topcoat", "project", "wiki", "sheets"]
        and chat["internet"] is True
    )
    assert ceiling(client, "research")["groups"] == ["notes", "wiki"]
    dev = ceiling(client, "dev")
    assert sorted(dev["groups"]) == ["github", "notes", "trace", "wiki", "workshop"]
    assert dev["internet"] is False
    admin = ceiling(client, "admin")
    assert "docker" in admin["groups"] and "workshop" not in admin["groups"]
    # a program keeps its own tools whatever its choice of groups (2.70: Sheets stood at [])
    assert ceiling(client, "sheets")["groups"] == ["sheets"]
    # an application that does not exist allows nothing; no application: only the grants
    assert ceiling(client, "nowhere") == app_scope.NOTHING
    assert ceiling(client, None)["groups"] is None


def test_a_profile_decides_on_the_tools_of_every_application(
    client: TestClient, clean_db: str
) -> None:
    """A group a profile takes away is away in every application, also in the one it belongs to;
    what the profile leaves, an application keeps whatever its choice of groups says."""
    uid, headers = make_user(clean_db, "user-b")
    person = CurrentUser(id=str(uid), name="user-b", role="user")
    offered = [
        {"kind": "workspace", "key": k, "effect": "allow"}
        for k in ("chat", "sheets", "project", "wiki")
    ]

    def profile(*denied: str) -> None:
        lines = [{"kind": "tool", "key": k, "effect": "deny"} for k in denied]
        r = client.put(
            "/api/ui/profiles/default",
            headers=AUTH,
            json={"default": True, "grants": [*offered, *lines]},
        )
        assert r.status_code == 200, r.text

    async def of(application: str) -> list[str]:
        async with client.app.state.sessionmaker() as db:
            return (await app_scope.ceiling(db, person, application))["groups"]

    async def run_scope() -> dict[str, Any] | None:
        return await client.app.state.agents._within_application(person, "sheets", None)

    own = {"sheets": "sheets", "project": "project", "wiki": "wiki"}
    profile()
    for application, group in own.items():
        assert group in client.portal.call(of, application)
    assert client.portal.call(run_scope) is None  # an order to Sheets: as it was

    profile(*own.values())
    for application in (*own, "chat"):
        assert not set(own.values()) & set(client.portal.call(of, application))
    scope = client.portal.call(run_scope)
    assert scope is not None and "sheets" not in scope["groups"] and "notes" in scope["groups"]
    picker = client.get("/api/chat/tools?application=sheets", headers=headers).json()
    assert "sheets" not in [g["key"] for g in picker["groups"]]
    # an admin is not limited by a profile
    assert "sheets" in ceiling(client, "sheets")["groups"]


def test_a_profile_decides_on_work_of_no_application(
    client: TestClient, clean_db: str, monkeypatch
) -> None:
    """A task or a conversation that names no application, and a task that is continued, have what
    the profile leaves at that time."""
    uid, headers = make_user(clean_db, "user-b")
    person = CurrentUser(id=str(uid), name="user-b", role="user")
    agents = client.app.state.agents

    def profile(*denied: str) -> None:
        lines = [{"kind": "tool", "key": k, "effect": "deny"} for k in denied]
        r = client.put(
            "/api/ui/profiles/default", headers=AUTH, json={"default": True, "grants": lines}
        )
        assert r.status_code == 200, r.text

    def scope_of(who: CurrentUser, scope: dict[str, Any] | None = None) -> Any:
        return client.portal.call(agents._within_application, who, None, scope)

    profile()
    assert scope_of(person) is None
    profile("web")  # no group is away: a capability that is in none stays
    assert scope_of(person) == {"nodes": None, "groups": None, "internet": False}
    profile("sheets", "web")
    left = scope_of(person)
    assert "sheets" not in left["groups"] and "notes" in left["groups"]
    assert left["internet"] is False
    look = scope_of(person, {"groups": ["sheets", "notes"], "read_only": True})
    assert look["groups"] == ["notes"] and look["read_only"] is True
    assert scope_of(ADMIN) is None

    async def of_none() -> dict[str, Any]:
        async with client.app.state.sessionmaker() as db:
            return await app_scope.ceiling(db, person, None)

    assert client.portal.call(of_none) == {k: left[k] for k in ("nodes", "groups", "internet")}

    async def available(_caller: Caller) -> list[dict[str, Any]]:
        names = ("sheets.list", "knowledge.search", "web.search")
        return [{"node": "nas", "node_id": "n", "capability": c} for c in names]

    monkeypatch.setattr(agents.tools, "available", available)
    picker = client.get("/api/chat/tools", headers=headers).json()
    assert [g["key"] for g in picker["groups"]] == ["notes"]
    assert picker["internet"]["node"] is None
    everything = client.get("/api/chat/tools", headers=AUTH).json()
    assert [g["key"] for g in everything["groups"]] == ["notes", "sheets"]


def test_a_continued_task_has_what_the_profile_leaves_now(
    client: TestClient, clean_db: str, monkeypatch
) -> None:
    uid, _ = make_user(clean_db, "user-b")
    agents = client.app.state.agents
    monkeypatch.setattr(agents, "_schedule", lambda *_: None)
    marks = {"screen_read": True, "groups": ["notes", "sheets"], "nodes": None, "internet": None}

    async def continued(user_id: uuid.UUID) -> dict[str, Any]:
        async with client.app.state.sessionmaker() as db:
            store = AgentStore(db, user_id)
            task = await store.create_task("Look", None, "gui", "tasks", dict(marks))
            await store.set_status(task, "failed", stop_reason="error")
            await db.commit()
            task_id = task.id
        # as the hub continues a stuck task by itself: it names no role
        by_hub = CurrentUser(id=str(user_id), name="", role="user")
        return (await agents.resume(by_hub, task_id)).scope

    line = {"kind": "tool", "key": "sheets", "effect": "deny"}
    r = client.put(
        "/api/ui/profiles/default", headers=AUTH, json={"default": True, "grants": [line]}
    )
    assert r.status_code == 200, r.text
    assert client.portal.call(continued, uid) == {**marks, "groups": ["notes"]}
    assert client.portal.call(continued, DEV_ADMIN_ID) == marks


def test_no_picture_is_fetched_while_the_internet_is_off() -> None:
    offered = [
        {"node": "messages", "node_id": "m", "capability": c}
        for c in ("research.report.section", "research.report.image")
    ]
    on, off = settled(["notes"]), settled(["notes"], internet=False)
    assert tool_groups.apply_scope(offered, on) == offered
    assert tool_groups.apply_scope(offered, off) == offered[:1]


def test_the_picker_offers_only_what_the_application_allows(client: TestClient, connect) -> None:
    tools_node(client, connect, "vm-docker")
    everything = client.get("/api/chat/tools", headers=AUTH).json()
    assert "docker" in [g["key"] for g in everything["groups"]]
    chat = client.get("/api/chat/tools?application=chat", headers=AUTH).json()
    assert "docker" not in [g["key"] for g in chat["groups"]]
    assert all("docker" not in n["groups"] for n in chat["nodes"])
    admin = client.get("/api/chat/tools?application=admin", headers=AUTH).json()
    assert "docker" in [g["key"] for g in admin["groups"]]
    dev = client.get("/api/chat/tools?application=dev", headers=AUTH).json()
    assert dev["internet"]["node"] is None  # Development has no web


def test_a_conversation_of_chat_cannot_reach_the_servers(client: TestClient, connect) -> None:
    """The ceiling holds whatever scope the conversation stores: asked about containers, Chat has
    no docker tool to offer the model."""
    tools_node(client, connect, "vm-docker")
    conv = client.post("/api/conversations", headers=AUTH, json={"application": "chat"}).json()
    client.patch(
        f"/api/conversations/{conv['id']}",
        headers=AUTH,
        json={"tool_scope": {"nodes": None, "groups": ["docker"], "internet": True}},
    )

    async def turn_scope() -> dict[str, Any]:
        async with client.app.state.sessionmaker() as db:
            limit = await app_scope.ceiling(db, ADMIN, "chat")
        stored = {"nodes": None, "groups": ["docker"], "internet": True}
        return app_scope.cap(tool_groups.resolve_scope(stored, True), limit)

    scope = client.portal.call(turn_scope)
    assert scope["groups"] == []
    available = client.portal.call(
        client.app.state.agents.tools.available,
        Caller.of(ADMIN, "agent"),
    )
    left = tool_groups.apply_scope(available, scope)
    assert not [t for t in left if tool_groups.group_of(t["capability"]) == "docker"]


def test_a_conversation_without_an_application_belongs_to_chat_unless_a_key_made_it(
    client: TestClient,
) -> None:
    """A browser session that names no workspace gets Chat's ceiling; a program with an API key
    that names none is limited by the person's profile and grants alone (D20)."""
    made = client.post("/api/conversations", headers=AUTH, json={"title": "no app"})
    assert made.status_code == 200 or made.status_code == 201, made.text
    assert made.json()["application"] == "chat"
    named = client.post("/api/conversations", headers=AUTH, json={"application": "dev"})
    assert named.json()["application"] == "dev"

    key = client.post("/api/keys", headers=AUTH, json={"name": "script"}).json()["key"]
    bearer = {"Authorization": f"Bearer {key}"}
    by_key = client.post("/api/conversations", headers=bearer, json={"title": "from a script"})
    assert by_key.status_code in (200, 201), by_key.text
    assert by_key.json()["application"] is None


def test_a_copy_keeps_the_own_tools_of_the_application(client: TestClient) -> None:
    """They go by the key of the application, which its copy does not have: the copy names them."""
    for key, own in (("wiki", "wiki"), ("sheets", "sheets")):
        r = client.post(
            f"/api/ui/templates/{key}/duplicate", headers=AUTH, json={"key": f"{key}-2"}
        )
        assert r.status_code == 201, r.text
        assert own in ceiling(client, f"{key}-2")["groups"]


def test_a_copy_never_has_more_tools_than_the_application(client: TestClient) -> None:
    """Also when the plug-in of the application narrowed it (D105)."""
    r = client.post(
        "/api/plugins/research/versions", headers=AUTH, json=research_version("1.1.0", ["wiki"])
    )
    assert r.status_code == 201, r.text
    for key in ("chat", "research", "project", "sheets", "wiki", "admin", "dev", "settings"):
        r = client.post(
            f"/api/ui/templates/{key}/duplicate", headers=AUTH, json={"key": f"{key}-3"}
        )
        assert r.status_code == 201, r.text
        assert ceiling(client, f"{key}-3") == ceiling(client, key), key
    assert ceiling(client, "research-3")["groups"] == ["wiki"]
