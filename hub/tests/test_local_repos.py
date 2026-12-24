"""Local repositories of the dev workshop (ARCHITECTURE D76): a repository is external (it lives
on GitHub, the assistant reads it) or local (its origin is in the workshop of a dev node, the
assistant edits and tests it there). The person creates one, clones an external one, makes
branches, takes a branch into the default branch, publishes and pulls — each a click on the hub's
page that runs on the node through ``workshop.manage``, which no assistant can reach."""

import asyncio
import threading
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from tests.conftest import AUTH, TEST_DB_URL
from tests.fakenode import FakeNode, eventually, pair
from tests.test_dev_workshop import DIFF, TOKEN, _schema, dev_inventory
from tests.test_tools import set_config
from tests.users import make_user
from topcoat_hub import devrepos
from topcoat_hub.tools import Caller

MANAGE = [
    (
        "workshop.create",
        _schema(
            ["repo"],
            branch={"type": "string"},
            title={"type": "string"},
            description={"type": "string"},
        ),
    ),
    ("workshop.clone", _schema(["repo"])),
    (
        "workshop.branch",
        _schema(["repo", "name"], name={"type": "string"}, **{"from": {"type": "string"}}),
    ),
    (
        "workshop.merge",
        _schema(
            ["repo", "branch"],
            branch={"type": "string"},
            into={"type": "string"},
            message={"type": "string"},
        ),
    ),
    ("workshop.publish", _schema(["repo", "branch"], branch={"type": "string"})),
    ("workshop.pull", _schema(["repo", "branch"], branch={"type": "string"})),
    ("workshop.remove", _schema(["repo", "confirm"], confirm={"const": True})),
]
CAPS = [
    "repo.read", "repo.sync", "repo.edit", "repo.diff", "repo.push", "repo.branches", "repo.commit",
    *[name for name, _ in MANAGE],
]  # fmt: skip


def local_inventory() -> dict[str, Any]:
    inv = dev_inventory()
    inv["capabilities"] += [
        {
            "name": "repo.branches",
            "description": "branches",
            "read_only": True,
            "input_schema": _schema(["repo"]),
        },
        {
            "name": "repo.commit",
            "description": "commit",
            "read_only": False,
            "scratch": True,
            "input_schema": _schema(["repo", "message"], message={"type": "string"}),
        },
        *[
            {"name": n, "description": n, "read_only": False, "manage": True, "input_schema": s}
            for n, s in MANAGE
        ],
    ]
    return inv


def dev_node(client: TestClient, connect: Any, name: str = "dev-alpha") -> tuple[str, FakeNode]:
    node_id, key = pair(client, name, role="dev")
    node = connect(node_id, key)
    node.inventory = local_inventory()
    node.capability_answers.update(
        {
            "workshop.create": lambda i: {
                "repo": i["repo"],
                "default_branch": i.get("branch") or "main",
                "commit": "c0ffee",
            },
            "workshop.clone": lambda i: {
                "repo": i["repo"],
                "default_branch": "trunk",
                "branches": 3,
            },
            "workshop.branch": lambda i: {"repo": i["repo"], "branch": i["name"], "created": True},
            "workshop.merge": lambda i: {"repo": i["repo"], "merged": True, "into": i.get("into")},
            "workshop.publish": lambda i: {
                "repo": i["repo"],
                "published": True,
                "branch": i["branch"],
            },
            "workshop.pull": lambda i: {"repo": i["repo"], "updated": True, "branch": i["branch"]},
            "workshop.remove": lambda i: {"repo": i["repo"], "removed": True},
            "repo.branches": {
                "repo": "notes",
                "default_branch": "main",
                "branches": [
                    {"name": "main", "default": True, "work": False, "ahead": 0, "behind": 0},
                    {
                        "name": "topcoat/todo",
                        "default": False,
                        "work": True,
                        "ahead": 1,
                        "behind": 0,
                    },
                ],
            },
            "repo.sync": {"head": "abc123"},
        }
    )
    node.handshake()
    node.serve()

    def stored() -> None:
        assert client.get(f"/api/nodes/{node_id}/capabilities", headers=AUTH).json()["offered"]

    eventually(stored)
    set_config(client, node_id, lambda cfg: cfg.update(capabilities=CAPS))
    return node_id, node


@pytest.fixture
def external(client: TestClient):
    """An external repository straight in the database (the add dialog needs GitHub)."""
    box = client.app.state.devrepos.box
    engine = create_engine(TEST_DB_URL)
    rid = str(uuid.uuid4())
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO dev_repos (id, user_id, name, full_name, default_branch, mode, "
                "test_template, token_enc) VALUES (:i, :u, 'upstream-app', 'acme/app', 'trunk', "
                "'read', 'pytest', :k)"
            ),
            {"i": rid, "u": "00000000-0000-4000-8000-000000000001", "k": box.encrypt(TOKEN)},
        )
    engine.dispose()
    return rid


def repos(client: TestClient) -> dict[str, dict[str, Any]]:
    r = client.get("/api/dev/repos", headers=AUTH)
    assert r.status_code == 200, r.text
    return {x["name"]: x for x in r.json()["repos"]}


def test_a_new_local_repository_lives_in_the_workshop_of_its_dev_node(
    client: TestClient, connect
) -> None:
    node_id, node = dev_node(client, connect)
    r = client.post(
        "/api/dev/repos/local",
        headers=AUTH,
        json={
            "name": "notes",
            "title": "Notes",
            "description": "A small tool",
            "test_template": "pytest",
        },
    )
    assert r.status_code == 201, r.text
    made = r.json()
    assert made["kind"] == "local" and made["node_id"] == node_id and made["full_name"] == ""
    (call,) = node.manage_calls
    assert call["capability"] == "workshop.create"
    assert call["input"] == {
        "repo": "notes",
        "branch": "main",
        "title": "Notes",
        "description": "A small tool",
    }
    listed = client.get("/api/dev/repos", headers=AUTH).json()
    assert listed["nodes"] == [{"id": node_id, "name": "dev-alpha", "online": True}]
    assert repos(client)["notes"]["node"] == "dev-alpha"
    again = client.post("/api/dev/repos/local", headers=AUTH, json={"name": "notes"})
    assert again.status_code == 409 and again.json()["detail"]["code"] == "name_taken"


def test_without_a_dev_node_there_is_no_local_repository(client: TestClient) -> None:
    r = client.post("/api/dev/repos/local", headers=AUTH, json={"name": "notes"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "no_dev_node"


def test_a_local_clone_of_an_external_repository_keeps_it_as_its_upstream(
    client: TestClient, connect, external: str
) -> None:
    _, node = dev_node(client, connect)
    r = client.post(f"/api/dev/repos/{external}/clone", headers=AUTH, json={"name": "app"})
    assert r.status_code == 201, r.text
    clone = r.json()
    assert clone["kind"] == "local" and clone["upstream_id"] == external
    assert clone["default_branch"] == "trunk" and clone["test_template"] == "pytest"
    (call,) = node.manage_calls
    # the node gets the remote's address and token with this call only ...
    assert call["repo"] == {
        "url": "https://github.com/acme/app.git",
        "branch": "trunk",
        "token": TOKEN,
    }
    # ... and the audit keeps the input, never the token
    engine = create_engine(TEST_DB_URL)
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT input::text FROM tool_calls WHERE capability = 'workshop.clone'")
        ).all()
    engine.dispose()
    assert rows and TOKEN not in rows[0][0]
    listed = repos(client)
    assert listed["upstream-app"]["clones"] == [clone["id"]]
    # a local repository is not cloned again
    r = client.post(f"/api/dev/repos/{clone['id']}/clone", headers=AUTH, json={"name": "app2"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_external"


def test_branches_merge_publish_and_pull_are_the_persons_steps(
    client: TestClient, connect, external: str
) -> None:
    _, node = dev_node(client, connect)
    client.post("/api/dev/repos/local", headers=AUTH, json={"name": "notes"})
    got = client.get("/api/dev/repos/notes/branches", headers=AUTH).json()
    assert [b["name"] for b in got["branches"]] == ["main", "topcoat/todo"]
    r = client.post(
        "/api/dev/repos/notes/branches", headers=AUTH, json={"name": "feature", "from": "main"}
    )
    assert r.status_code == 201, r.text
    r = client.post("/api/dev/repos/notes/merge", headers=AUTH, json={"branch": "topcoat/todo"})
    assert r.status_code == 200 and r.json()["merged"] is True
    steps = [(c["capability"], c["input"]) for c in node.manage_calls]
    assert steps[1:] == [
        ("workshop.branch", {"repo": "notes", "name": "feature", "from": "main"}),
        ("workshop.merge", {"repo": "notes", "branch": "topcoat/todo", "into": "main"}),
    ]
    # publishing needs a connected remote
    r = client.post("/api/dev/repos/notes/publish", headers=AUTH, json={"branch": "main"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "no_upstream"
    r = client.put("/api/dev/repos/notes/upstream", headers=AUTH, json={"upstream": "notes"})
    assert r.status_code == 422  # a local repository is no remote
    r = client.put("/api/dev/repos/notes/upstream", headers=AUTH, json={"upstream": external})
    assert r.status_code == 200 and r.json()["upstream_id"] == external
    r = client.post("/api/dev/repos/notes/publish", headers=AUTH, json={"branch": "main"})
    assert r.status_code == 200 and r.json()["published"] is True
    assert node.manage_calls[-1]["repo"]["token"] == TOKEN
    r = client.post("/api/dev/repos/notes/pull", headers=AUTH, json={})
    assert r.status_code == 200 and node.manage_calls[-1]["input"] == {
        "repo": "notes",
        "branch": "main",
    }
    # an external repository has no branches of the workshop
    r = client.get(f"/api/dev/repos/{external}/branches", headers=AUTH)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_local"


def test_the_branches_say_which_hold_work_of_a_run_that_read_the_screen(
    client: TestClient, connect
) -> None:

    node_id, node = dev_node(client, connect)
    client.post("/api/dev/repos/local", headers=AUTH, json={"name": "notes"})
    names = ["main", "topcoat/todo", "topcoat/other", "feature"]
    node.capability_answers["repo.branches"] = {
        "repo": "notes",
        "default_branch": "main",
        # the hub's word counts, not the node's
        "branches": [{"name": n, "screen_read": n == "topcoat/other"} for n in names],
    }

    def marked() -> list[str]:
        got = client.get("/api/dev/repos/notes/branches", headers=AUTH).json()
        assert [b["name"] for b in got["branches"]] == names
        return [b["name"] for b in got["branches"] if b["screen_read"]]

    def step(path: str, body: dict[str, str]) -> None:
        r = client.post(f"/api/dev/repos/notes/{path}", headers=AUTH, json=body)
        assert r.status_code in (200, 201), r.text

    assert marked() == []
    node.capability_answers["repo.commit"] = {"branch": "topcoat/todo", "kept": True}
    admin = Caller(
        user_id=uuid.UUID("00000000-0000-4000-8000-000000000001"), admin=True, via="agent"
    )

    async def commit() -> Any:
        return await client.app.state.tools.invoke(
            admin,
            uuid.UUID(node_id),
            "repo.commit",
            {"repo": "notes", "message": "Add it"},
            offline=True,
        )

    assert client.portal.call(commit)["ok"] is True
    assert marked() == ["topcoat/todo"]
    # the default branch has it all: taken in by a step whose answer the hub never got
    answer = node.capability_answers["repo.branches"]
    counts = {"main": {"default": True}, "topcoat/todo": {"ahead": 0, "behind": 1}}
    node.capability_answers["repo.branches"] = {
        **answer,
        "branches": [{**b, **counts.get(b["name"], {})} for b in answer["branches"]],
    }
    assert marked() == ["main", "topcoat/todo"]
    node.capability_answers["repo.branches"] = answer
    # a conflict takes nothing over, neither does a branch without the mark
    node.capability_answers["workshop.merge"] = {"merged": False, "conflicts": ["a.py"]}
    step("merge", {"branch": "topcoat/todo"})
    step("branches", {"name": "feature"})
    assert marked() == ["topcoat/todo"]
    node.capability_answers["workshop.merge"] = {"merged": True, "into": "main"}
    step("merge", {"branch": "topcoat/other"})
    assert marked() == ["topcoat/todo"]
    step("branches", {"name": "feature", "from": "topcoat/todo"})
    assert marked() == ["topcoat/todo", "feature"]
    step("merge", {"branch": "topcoat/todo"})
    assert marked() == ["main", "topcoat/todo", "feature"]


def test_a_removed_local_repository_is_deleted_in_its_workshop(client: TestClient, connect) -> None:
    node_id, node = dev_node(client, connect)
    client.post("/api/dev/repos/local", headers=AUTH, json={"name": "tmp"})
    copy = (uuid.UUID("00000000-0000-4000-8000-000000000001"), uuid.UUID(node_id), "tmp")
    devrepos = client.app.state.devrepos
    client.portal.call(
        devrepos.note_worktree, *copy, lambda _: {"changed": True, "branches": ["main"]}
    )
    assert client.delete("/api/dev/repos/tmp", headers=AUTH).status_code == 204
    assert client.portal.call(devrepos.worktree_marked, *copy) is True  # until a new repo.start
    assert node.manage_calls[-1]["input"] == {"repo": "tmp", "confirm": True}
    assert "tmp" not in repos(client)
    # a new repository of that name: the copy is as it was, the old one's branches are gone
    assert (
        client.post("/api/dev/repos/local", headers=AUTH, json={"name": "tmp"}).status_code == 201
    )
    assert client.portal.call(devrepos.worktree_marked, *copy) is True
    listed = client.get("/api/dev/repos/tmp/branches", headers=AUTH).json()["branches"]
    assert [b["screen_read"] for b in listed if b["name"] == "main"] == [False]


def test_no_assistant_and_no_api_key_reaches_a_workshop_step(
    client: TestClient, connect, clean_db: str
) -> None:
    from tests.test_tools import run

    node_id, node = dev_node(client, connect)
    admin = Caller(user_id=uuid.UUID("00000000-0000-4000-8000-000000000001"), admin=True, via="gui")
    tools = client.app.state.tools

    async def offered() -> tuple[set[str], set[str]]:
        usable = {t["capability"] for t in await tools.usable_tools(admin)}
        proposable = {t["capability"] for t in await tools.proposable_tools(admin)}
        return usable, proposable

    usable, proposable = client.portal.call(offered)
    steps = {n for n, _ in MANAGE}
    assert not steps & usable and not steps & proposable
    assert {"repo.branches", "repo.commit"} <= usable
    # a plain call of a step is refused before it reaches the node
    r = run(client, node_id, "workshop.create", {"repo": "x"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "needs_confirmation"
    assert node.manage_calls == []
    # another user may not manage repositories (the page is the admin's)
    _, other = make_user(clean_db, "user-b")
    assert client.post("/api/dev/repos/local", headers=other, json={"name": "x"}).status_code == 403


def test_the_agent_works_on_a_local_repository_on_its_own_node(client: TestClient, connect) -> None:
    from tests.test_tools import run

    node_id, node = dev_node(client, connect)
    other_id, _ = dev_node(client, connect, "dev-beta")
    r = client.post(
        "/api/dev/repos/local", headers=AUTH, json={"name": "notes", "node_id": node_id}
    )
    assert r.status_code == 201, r.text
    r = run(client, node_id, "repo.sync", {"repo": "notes"})
    assert r.status_code == 200, r.text
    call = node.capability_calls[-1]
    assert call["repo"] == {
        "url": "",
        "branch": "main",
        "template": "none",
        "token": "",
        "local": True,
    }
    wrong = run(client, other_id, "repo.sync", {"repo": "notes"})
    assert wrong.status_code == 409 and wrong.json()["detail"]["code"] == "wrong_node"
    # the agent learns the local repository from the node that holds it

    admin = Caller(user_id=uuid.UUID("00000000-0000-4000-8000-000000000001"), admin=True, via="gui")

    async def described() -> dict[str, str]:
        tools = await client.app.state.agents.tools.available(admin)
        return {t["node_id"]: t["description"] for t in tools if t["capability"] == "repo.sync"}

    sync = client.portal.call(described)
    assert "notes" in sync[node_id] and "notes" not in sync[other_id]


def test_a_dev_node_is_paired_with_the_workshop_steps(client: TestClient) -> None:
    node_id, _ = pair(client, "dev-new", role="dev")
    cfg = client.get(f"/api/nodes/{node_id}", headers=AUTH).json()
    config = cfg.get("config") or cfg.get("desired_config") or {}
    assert "workshop.manage" in config["allowed_actions"]
    assert {"workshop.create", "repo.branches", "repo.commit"} <= set(config["capabilities"])


def _slow_clone(node: FakeNode, runs: int) -> list[dict[str, Any]]:
    """A node that knows ``wait_seconds``: it answers "running" so many times, then the clone."""
    seen: list[dict[str, Any]] = []

    def answer(i: dict[str, Any]) -> dict[str, Any]:
        seen.append(i)
        if len(seen) <= runs:
            return {"repo": i["repo"], "running": True, "job_id": "a" * 24, "elapsed_ms": 10}
        return {"repo": i["repo"], "default_branch": "trunk", "branches": 3}

    node.capability_answers["workshop.clone"] = answer
    return seen


@pytest.fixture
def slow_node(client: TestClient, connect, monkeypatch: pytest.MonkeyPatch):
    integer = {"type": "integer"}
    slow = _schema(["repo"], wait_seconds=integer, job_id={"type": "string"})
    monkeypatch.setattr(
        "tests.test_local_repos.MANAGE",
        [(n, slow if n == "workshop.clone" else s) for n, s in MANAGE],
    )
    return dev_node(client, connect)


def test_a_long_clone_is_asked_for_until_it_is_done(
    client: TestClient, slow_node, external: str
) -> None:
    seen = _slow_clone(slow_node[1], 2)
    r = client.post(f"/api/dev/repos/{external}/clone", headers=AUTH, json={"name": "app"})
    assert r.status_code == 201 and r.json()["default_branch"] == "trunk", r.text
    assert [i.get("job_id") for i in seen] == [None, "a" * 24, "a" * 24]
    assert all(i["wait_seconds"] == devrepos.CLONE_STEP_S for i in seen)


def test_a_clone_nobody_waits_for_is_saved_all_the_same(
    client: TestClient, slow_node, external: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = slow_node[1]
    go = threading.Event()

    def answer(i: dict[str, Any]) -> dict[str, Any]:
        go.wait(20)
        return {"repo": i["repo"], "default_branch": "trunk", "branches": 3}

    node.capability_answers["workshop.clone"] = answer
    monkeypatch.setattr(devrepos, "CLONE_ANSWER_S", 0.2)
    url = f"/api/dev/repos/{external}/clone"
    for _ in range(2):  # the second request joins the first
        r = client.post(url, headers=AUTH, json={"name": "app"})
        assert r.status_code == 202 and r.json() == {"running": True, "name": "app"}, r.text
    go.set()
    eventually(lambda: _is("app" in repos(client)))
    assert len(node.manage_calls) == 1
    # whoever comes back for it gets the repository, not "exists already"
    monkeypatch.setattr(devrepos, "CLONE_ANSWER_S", 10.0)
    r = client.post(url, headers=AUTH, json={"name": "app"})
    assert r.status_code == 201 and r.json()["id"] == repos(client)["app"]["id"]
    assert client.post(url, headers=AUTH, json={"name": "app"}).status_code == 409


def test_a_long_clone_outlives_a_lost_answer_and_reports_its_failure(
    client: TestClient, slow_node, external: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(devrepos, "CLONE_RETRY_S", 0.01)
    steps: list[dict[str, Any]] = [
        {"running": True, "job_id": "b" * 24},
        {"error": {"code": "timeout", "message": "late"}},
        {"error": {"code": "capability_failed", "message": "clone failed: no such repository"}},
    ]
    slow_node[1].capability_answers["workshop.clone"] = lambda i: steps.pop(0)
    r = client.post(f"/api/dev/repos/{external}/clone", headers=AUTH, json={"name": "app"})
    assert r.status_code == 502 and "no such repository" in r.json()["detail"]["message"], r.text
    assert steps == [] and "app" not in repos(client)


def test_a_name_belongs_to_the_clone_that_is_on_its_way(
    client: TestClient, slow_node, external: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    go = threading.Event()

    def answer(i: dict[str, Any]) -> dict[str, Any]:
        go.wait(20)
        return {"repo": i["repo"], "default_branch": "trunk", "branches": 3}

    slow_node[1].capability_answers["workshop.clone"] = answer
    monkeypatch.setattr(devrepos, "CLONE_ANSWER_S", 0.2)
    url = f"/api/dev/repos/{external}/clone"
    assert client.post(url, headers=AUTH, json={"name": "app"}).status_code == 202
    r = client.post("/api/dev/repos/local", headers=AUTH, json={"name": "app"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "name_taken", r.text
    # another person's clone of the same name would be the same repository on the node
    store = client.app.state.devrepos
    ((user, name), run) = next(iter(store.clones.items()))
    store.clones = {(uuid.uuid4(), name): run}
    r = client.post(url, headers=AUTH, json={"name": "app"})
    assert r.status_code == 409 and "another clone" in r.json()["detail"]["message"], r.text
    store.clones = {(user, name): run}
    go.set()
    eventually(lambda: _is("app" in repos(client)))


def test_a_clone_that_was_removed_again_is_made_anew(
    client: TestClient, slow_node, external: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = slow_node[1]
    monkeypatch.setattr(devrepos, "CLONE_ANSWER_S", 0.0)
    url = f"/api/dev/repos/{external}/clone"
    assert client.post(url, headers=AUTH, json={"name": "app"}).status_code == 202
    eventually(lambda: _is("app" in repos(client)))  # nobody came back for the answer
    first = repos(client)["app"]["id"]
    assert client.delete(f"/api/dev/repos/{first}", headers=AUTH).status_code in (200, 204)
    monkeypatch.setattr(devrepos, "CLONE_ANSWER_S", 10.0)
    r = client.post(url, headers=AUTH, json={"name": "app"})
    assert r.status_code == 201 and r.json()["id"] != first, r.text
    assert [c["capability"] for c in node.manage_calls].count("workshop.clone") == 2


def test_two_requests_for_a_removed_clone_make_one(
    client: TestClient, slow_node, external: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = slow_node[1]
    monkeypatch.setattr(devrepos, "CLONE_ANSWER_S", 0.0)
    url = f"/api/dev/repos/{external}/clone"
    assert client.post(url, headers=AUTH, json={"name": "app"}).status_code == 202
    eventually(lambda: _is("app" in repos(client)))
    first = repos(client)["app"]["id"]
    assert client.delete(f"/api/dev/repos/{first}", headers=AUTH).status_code in (200, 204)
    store = client.app.state.devrepos
    taken = store._taken
    begun = asyncio.Event()
    looks: list[int] = []

    async def slow_look(user: uuid.UUID, name: str) -> bool:
        looks.append(1)
        if len(looks) == 2:  # the second request looks until the first has begun a new clone
            await begun.wait()
        return await taken(user, name)

    make = store._clone

    async def clone(*a: Any) -> Any:
        begun.set()
        return await make(*a)

    monkeypatch.setattr(store, "_taken", slow_look)
    monkeypatch.setattr(store, "_clone", clone)
    monkeypatch.setattr(devrepos, "CLONE_ANSWER_S", 10.0)
    admin = Caller(user_id=uuid.UUID("00000000-0000-4000-8000-000000000001"), admin=True, via="gui")

    async def both() -> list[Any]:
        ask = [store.clone_local(admin, external, name="app", node_id=None) for _ in range(2)]
        return await asyncio.gather(*ask)

    one, two = client.portal.call(both)
    assert one.id == two.id != uuid.UUID(first)
    assert [c["capability"] for c in node.manage_calls].count("workshop.clone") == 2


def _is(ok: bool) -> None:
    assert ok


def test_a_push_is_read_on_the_node_the_repository_lives_on(client: TestClient, connect) -> None:
    """With two development nodes the card holds the change of the repository's own node, not of
    the first one that can push."""
    client.app.state.settings.proposals_enabled = True
    try:
        nodes = dict(dev_node(client, connect, name) for name in ("dev-alpha", "dev-beta"))
        for node in nodes.values():
            node.capability_answers["repo.diff"] = DIFF
        for i, home in enumerate(nodes):
            body = {"name": f"notes-{i}", "node_id": home}
            assert client.post("/api/dev/repos/local", headers=AUTH, json=body).status_code == 201
            r = client.post(
                f"/api/dev/repos/notes-{i}/push-proposal", headers=AUTH, json={"message": "Add it"}
            )
            assert r.status_code == 200, r.text
            asked = {n for n, node in nodes.items() if node.capability_calls}
            assert asked == {home}
            nodes[home].capability_calls.clear()
    finally:
        client.app.state.settings.proposals_enabled = False


def test_the_test_command_of_a_local_repository_can_be_changed(
    client: TestClient, connect, clean_db: str
) -> None:
    from tests.test_tools import run

    node_id, node = dev_node(client, connect)
    client.post("/api/dev/repos/local", headers=AUTH, json={"name": "notes"})
    r = client.patch("/api/dev/repos/notes", headers=AUTH, json={"test_template": "pytest"})
    assert r.status_code == 200 and r.json()["test_template"] == "pytest", r.text
    assert repos(client)["notes"]["test_template"] == "pytest"
    # the next step on the node runs with it
    assert run(client, node_id, "repo.sync", {"repo": "notes"}).status_code == 200
    assert node.capability_calls[-1]["repo"]["template"] == "pytest"
    for body, code in (
        ({"test_template": "rm -rf /"}, "invalid_template"),
        ({"mode": "read"}, "local_repo"),
        ({"token": "github_pat_x"}, "local_repo"),
    ):
        r = client.patch("/api/dev/repos/notes", headers=AUTH, json=body)
        assert r.status_code == 422 and r.json()["detail"]["code"] == code, r.text
    assert repos(client)["notes"]["test_template"] == "pytest"
    # only the admin on the page: no API key, not even one of an admin
    _, key = make_user(clean_db, "guest", role="admin")
    for headers, status in ((key, 403), ({}, 401)):
        body = {"test_template": "make-check"}
        r = client.patch("/api/dev/repos/notes", headers=headers, json=body)
        assert r.status_code == status, r.text
    assert repos(client)["notes"]["test_template"] == "pytest"
