"""One notice per issue whose drafts stopped (inbox.tell_stopped, inbox.settle_stopped): a later
stop takes its place instead of adding one, and it goes once the issue moved on."""

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.conftest import AUTH
from tests.test_issue_fixes import ADMIN, GOOD, RED_LOG, USER, FakeTools, _issue, _service, settled
from topcoat_hub import inbox
from topcoat_hub import issue_fixes as fx
from topcoat_hub.models import InboxItem, ProjectNode
from topcoat_hub.project_store import ProjectStore
from topcoat_hub.vorhaben import Coordinator


async def items_of(client: TestClient, issue: Any) -> list[InboxItem]:
    """The notices of the issue, as the inbox lists them."""
    async with client.app.state.sessionmaker() as db:
        found = await db.scalars(
            select(InboxItem).where(
                InboxItem.user_id == USER,
                InboxItem.kind == inbox.KIND_BLOCKED,
                InboxItem.ref["node_id"].astext == str(issue.id),
            )
        )
        return [i for i in found if i.read_at is None]


async def stop(client: TestClient, issue: Any, service: fx.FixService, why: str) -> Any:
    fix = await service.create(USER, issue.id, None, why, GOOD["edits"], GOOD["files"])
    await service.refuse_draft(fix.id, why)
    await service._blocked(await service.get(USER, fix.id), why)
    return fix


async def set_status(client: TestClient, issue: Any, status: str) -> None:
    store = ProjectStore(client.app.state.sessionmaker)
    node = await store.get_node(USER, issue.id)
    await store.update_node(USER, node.id, revision=node.revision, status=status)


async def block(client: TestClient, issue: Any, why: str) -> None:
    """The large task cannot go on with this sub-task (vorhaben.py)."""
    store = ProjectStore(client.app.state.sessionmaker)
    coordinator = Coordinator(store, None, None, repo="x")  # type: ignore[arg-type]
    node = await store.get_node(USER, issue.id)
    await coordinator._block(USER, type("I", (), {"node": node})(), why)  # type: ignore[arg-type]


async def look(client: TestClient) -> None:
    await inbox.sync(client.app.state.sessionmaker, USER)


@pytest.mark.asyncio
async def test_a_second_stop_takes_the_place_of_the_first(client: TestClient) -> None:
    issue, other = await _issue(client), await _issue(client)
    service = _service(client, FakeTools())
    await stop(client, issue, service, "3 drafts failed in a row")
    await stop(client, other, service, "3 drafts failed in a row")
    await stop(client, issue, service, "the same failure 2 times in a row")
    await look(client)
    [item] = await items_of(client, issue)
    assert item.summary == "the same failure 2 times in a row"
    assert len(await items_of(client, other)) == 1


@pytest.mark.asyncio
async def test_a_stop_after_the_person_said_seen_is_news_again(client: TestClient) -> None:
    issue = await _issue(client)
    service = _service(client, FakeTools())
    await stop(client, issue, service, "first")
    [item] = await items_of(client, issue)
    assert client.post(f"/api/inbox/{item.id}/resolve", headers=AUTH).status_code == 200
    await look(client)
    assert await items_of(client, issue) == []  # seen is said once
    await stop(client, issue, service, "second")
    await look(client)
    [again] = await items_of(client, issue)
    assert again.summary == "second" and again.created_at > item.created_at


@pytest.mark.asyncio
@pytest.mark.parametrize("click", ["resolve", "open"])
@pytest.mark.parametrize("sub_task", [False, True])
async def test_seen_on_a_card_of_the_first_stop_leaves_the_second(
    client: TestClient, click: str, sub_task: bool
) -> None:
    """An opened card keeps showing what it showed (web WaitingList) while the issue stops again."""
    issue = await _issue(client)
    service = _service(client, FakeTools())

    async def stops(why: str) -> None:
        if sub_task:
            await block(client, issue, why)
        else:
            await stop(client, issue, service, why)

    await stops("first")
    [shown] = await items_of(client, issue)
    if sub_task:
        await set_status(client, issue, "todo")
    await stops("second")
    assert client.post(f"/api/inbox/{shown.id}/{click}", headers=AUTH).status_code == 200
    await look(client)
    assert [i.summary for i in await items_of(client, issue)] == ["second"]


@pytest.mark.asyncio
async def test_a_newer_failed_draft_settles_the_notice_of_the_stop_before(
    client: TestClient,
) -> None:
    """A new start whose first draft was refused: the hub is at the next one, nothing stopped."""
    issue = await _issue(client)
    service = _service(client, FakeTools())
    await stop(client, issue, service, "stopped")
    new = await service.create(USER, issue.id, None, "y", GOOD["edits"], [])
    await service.refuse_draft(new.id, "does not fit")
    await look(client)
    assert await items_of(client, issue) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("read", [False, True])
async def test_the_notices_from_before_become_one(client: TestClient, read: bool) -> None:
    """The hub's inbox holds one item per failed draft from before; when the person has read the
    newest, the older ones are no news either."""
    issue = await _issue(client)
    service = _service(client, FakeTools())
    fix = await stop(client, issue, service, "newest")
    [item] = await items_of(client, issue)
    async with client.app.state.sessionmaker() as db:
        for n in (1, 2):
            db.add(
                InboxItem(
                    user_id=USER,
                    kind=inbox.KIND_BLOCKED,
                    source_type="issue_fix",
                    source_ref=str(uuid.uuid4()),
                    title=f"old {n}",
                    ref=item.ref,
                    created_at=fix.created_at.replace(year=2025, day=n),
                )
            )
        await db.commit()
    assert len(await items_of(client, issue)) == 3
    if read:
        assert client.post(f"/api/inbox/{item.id}/open", headers=AUTH).status_code == 200
    await look(client)
    assert [i.summary for i in await items_of(client, issue)] == ([] if read else ["newest"])


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["new draft", "passed", "discarded", "closed", "trashed"])
async def test_the_notice_goes_once_the_issue_moved_on(client: TestClient, how: str) -> None:
    issue = await _issue(client)
    service = _service(client, FakeTools())
    fix = await stop(client, issue, service, "stopped")
    await look(client)
    assert len(await items_of(client, issue)) == 1  # it stands while nothing happened
    if how == "discarded":
        await service.discard(USER, fix.id)
    elif how == "closed":
        await set_status(client, issue, "done")
    elif how == "trashed":
        async with client.app.state.sessionmaker() as db:
            node = await db.get(ProjectNode, issue.id)
            node.trashed_at = datetime.now(UTC)
            await db.commit()
    else:
        new = await service.create(USER, issue.id, None, "y", GOOD["edits"], [])
        if how == "passed":
            await service.apply(ADMIN, new.id)
            await settled(service)
            assert (await service.get(USER, new.id)).state == "passed"
    await look(client)
    assert await items_of(client, issue) == []


@pytest.mark.asyncio
async def test_a_new_start_that_stops_again_leaves_one_notice(client: TestClient) -> None:
    """Through the pipeline: the drafts stop, the person discards and starts anew, they stop."""
    issue = await _issue(client)
    service = _service(client, FakeTools(test_state="failed", log=RED_LOG))
    for _ in range(2):
        for n in range(fx.REPAIR_SAME_FAILURE_STOP):
            fix = await service.create(USER, issue.id, None, f"d{n}", GOOD["edits"], [])
            await service.apply(ADMIN, fix.id)
            await settled(service)
        assert len(await items_of(client, issue)) == 1
        await service.discard(USER, fix.id)
    await look(client)
    assert await items_of(client, issue) == []


@pytest.mark.asyncio
async def test_a_blocked_sub_task_has_one_notice_for_both_reasons(client: TestClient) -> None:
    issue = await _issue(client)
    service = _service(client, FakeTools())
    await stop(client, issue, service, "drafts")
    await block(client, issue, "failed twice")
    await look(client)
    [item] = await items_of(client, issue)
    assert item.source_type == "large_task" and item.summary == "failed twice"
    await set_status(client, issue, "todo")
    await look(client)
    assert await items_of(client, issue) == []


@pytest.mark.asyncio
async def test_the_notices_of_another_person_are_left_alone(client: TestClient) -> None:
    from topcoat_hub.models import User

    issue = await _issue(client)
    service = _service(client, FakeTools())
    stranger = uuid.uuid4()
    async with client.app.state.sessionmaker() as db:
        db.add(User(id=stranger, name=f"u{stranger.hex[:8]}", role="user"))
        await db.flush()
        db.add(
            InboxItem(
                user_id=stranger,
                kind=inbox.KIND_BLOCKED,
                source_type="issue_fix",
                source_ref="a",
                title="theirs",
                ref={"node_id": str(issue.id)},
            )
        )
        await db.commit()
    await stop(client, issue, service, "mine")
    await look(client)
    async with client.app.state.sessionmaker() as db:
        theirs = await db.scalar(select(InboxItem).where(InboxItem.user_id == stranger))
        assert theirs is not None and theirs.title == "theirs" and theirs.resolved_at is None
