"""The steps around the issue programs are an administrator's too: the person's own plan, the check
and the filing of a brief, splitting a large task and one step of its run. Reading stays open."""

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH, TEST_DB_URL
from tests.users import make_user
from topcoat_hub.api import vorhaben as large_tasks
from topcoat_hub.project_store import ProjectStore

PLAN = {
    "summary": "",
    "steps": [{"path": "hub/src/x.py", "symbol": "parse", "do": "refuse empty texts"}],
    "test": {"path": "hub/tests/test_x.py", "do": "empty is refused"},
}
BRIEF = {"text": "# Brief for Claude: Search\n"}
STEPS = [
    ("plan", PLAN),
    ("brief/check", BRIEF),
    ("brief", BRIEF),
    ("decompose", None),
    ("large-task/tick", None),
]


def own_issue(client: TestClient, user: uuid.UUID) -> uuid.UUID:
    store = ProjectStore(client.app.state.sessionmaker)  # type: ignore[attr-defined]

    async def make() -> uuid.UUID:
        project = await store.create_project(user, title=f"Akte{uuid.uuid4().hex[:6]}")
        node = await store.create_node(
            user, project.id, kind="task", title="Search", body="Nichts.\n\nArt: issue\n"
        )
        return node.id

    out: uuid.UUID = client.portal.call(make)  # type: ignore[union-attr]
    return out


@pytest.mark.parametrize(("step", "body"), STEPS)
def test_a_user_is_refused_on_an_own_task_before_anything_runs(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, step: str, body: Any
) -> None:
    def reached(*_a: Any, **_k: Any) -> None:
        raise AssertionError(f"{step} went on")

    runs = client.app.state.project_runs  # type: ignore[attr-defined]
    for name in ("given_plan", "newest_brief", "check_brief", "file_brief"):
        monkeypatch.setattr(runs, name, reached)
    monkeypatch.setattr(large_tasks, "coordinator", reached)
    user, headers = make_user(TEST_DB_URL, f"user-{uuid.uuid4().hex[:6]}", "user")
    node = own_issue(client, user)
    r = client.post(f"/api/project/nodes/{node}/{step}", json=body, headers=headers)
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["code"] == "admin_only"


@pytest.mark.parametrize(("step", "body"), STEPS)
def test_an_administrator_gets_through(client: TestClient, step: str, body: Any) -> None:
    """To the task itself: one that does not exist is not found."""
    url = f"/api/project/nodes/{uuid.uuid4()}/{step}"
    assert client.post(url, json=body, headers=AUTH).status_code == 404
    _, key = make_user(TEST_DB_URL, f"admin-{uuid.uuid4().hex[:6]}", "admin")
    # an administrator's API key too, except for the brief, which takes the person's click (D15)
    assert client.post(url, json=body, headers=key).status_code == (403 if step == "brief" else 404)


def test_a_user_still_reads_the_brief_and_the_large_task(client: TestClient) -> None:
    user, headers = make_user(TEST_DB_URL, f"user-{uuid.uuid4().hex[:6]}", "user")
    node = own_issue(client, user)
    for view in ("brief", "large-task"):
        r = client.get(f"/api/project/nodes/{node}/{view}", headers=headers)
        assert r.status_code == 200, r.text
