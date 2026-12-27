"""Two changes of one case at the same moment (project_base.lock_nodes): each waits for the other,
sees what it did and is answered. Real calls at once against the real database; every case runs
several rounds, because the two may also happen to come one after the other."""

import asyncio
import uuid
from collections.abc import Awaitable
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from topcoat_hub import screen_reads
from topcoat_hub.akten import TurnFilings
from topcoat_hub.message_service import MessageService
from topcoat_hub.models import (
    DEV_ADMIN_ID,
    Conversation,
    Message,
    Order,
    Project,
    ProjectNode,
)
from topcoat_hub.project_iterations import IterationStore
from topcoat_hub.project_runs import RunStore
from topcoat_hub.project_store import Conflict, Invalid, NotFound, ProjectStore
from topcoat_hub.secretary import waiting_room

ROUNDS = 8
ME = DEV_ADMIN_ID


@pytest.fixture
def store(client: TestClient) -> ProjectStore:
    return ProjectStore(client.app.state.sessionmaker)


@pytest.fixture
async def case(store: ProjectStore) -> Project:
    return await store.create_project(ME, title="Case")


async def at_once(*calls: Awaitable[Any]) -> list[Any]:
    return await asyncio.gather(*calls, return_exceptions=True)


def refusals(results: list[Any]) -> list[type]:
    return [type(r) for r in results if isinstance(r, BaseException)]


async def task(store: ProjectStore, case: Project, title: str = "t", **more: Any) -> ProjectNode:
    return await store.create_node(ME, case.id, kind="task", title=title, **more)


# --- one entry, two changes with the same revision ---


@pytest.mark.parametrize(
    ("one", "two"),
    [
        ({"status": "in_progress"}, {"status": "done"}),
        ({"title": "A"}, {"title": "B"}),
        ({"body": "A"}, {"body": "B"}),
        ({"title": "A"}, {"status": "done"}),
    ],
)
async def test_the_second_of_two_edits_is_told_that_the_entry_changed(
    store: ProjectStore, case: Project, one: dict[str, str], two: dict[str, str]
) -> None:
    for _ in range(ROUNDS):
        node = await task(store, case)
        results = await at_once(
            store.update_node(ME, node.id, revision=node.revision, **one),
            store.update_node(ME, node.id, revision=node.revision, **two),
        )
        assert refusals(results) == [Conflict], results
        kept = one if isinstance(results[1], Conflict) else two
        now = await store.get_node(ME, node.id)
        assert {k: getattr(now, k) for k in kept} == kept
        assert now.revision == node.revision + 1


async def test_the_second_of_two_moves_is_told_that_the_entry_changed(
    store: ProjectStore, case: Project
) -> None:
    left, right = await task(store, case, "left"), await task(store, case, "right")
    for _ in range(ROUNDS):
        node = await task(store, case)
        results = await at_once(
            store.move_node(ME, node.id, revision=node.revision, parent_id=left.id),
            store.move_node(ME, node.id, revision=node.revision, parent_id=right.id),
        )
        assert refusals(results) == [Conflict], results


async def test_an_entry_goes_to_the_trash_and_comes_back_once(
    store: ProjectStore, case: Project
) -> None:
    for _ in range(ROUNDS):
        node = await task(store, case)
        for change in (store.trash_node, store.restore_node):
            results = await at_once(change(ME, node.id), change(ME, node.id))
            assert refusals(results) == [Invalid], results


async def test_a_report_is_replaced_by_one_other(store: ProjectStore, case: Project) -> None:
    async def report(title: str) -> ProjectNode:
        return await store.create_node(ME, case.id, kind="report", report_kind="fact", title=title)

    for _ in range(ROUNDS):
        old, one, two = [await report(t) for t in ("old", "one", "two")]
        results = await at_once(
            store.supersede_report(ME, old.id, by_id=one.id),
            store.supersede_report(ME, old.id, by_id=two.id),
        )
        assert refusals(results) == [Invalid], results


# --- different writers on one entry ---


async def test_a_run_a_new_child_and_an_edit_of_one_entry_all_get_through(
    client: TestClient, store: ProjectStore, case: Project
) -> None:
    runs = RunStore(client.app.state.sessionmaker)
    for _ in range(ROUNDS * 2):
        node = await task(store, case)
        results = await at_once(
            runs.set_run(ME, node.id, status="in_progress", task_id=None),
            task(store, case, "child", parent_id=node.id),
            store.update_node(ME, node.id, revision=node.revision, body="x"),
        )
        # the edit may come after the run changed the entry; nothing else is refused
        assert refusals(results) in ([], [Conflict]), results
        assert not isinstance(results[0], BaseException)
        assert (await store.get_node(ME, node.id)).status == "in_progress"


async def test_a_status_the_hub_sets_holds_beside_an_edit(
    store: ProjectStore, case: Project
) -> None:
    open_ = ("todo", "in_progress")
    for _ in range(ROUNDS):
        node = await task(store, case)
        results = await at_once(
            store.settle_status(ME, node.id, "done", only_from=open_),
            store.update_node(ME, node.id, revision=node.revision, body="x"),
        )
        assert refusals(results) in ([], [Conflict])
        assert (await store.get_node(ME, node.id)).status == "done"
        # one that is elsewhere by now stays there
        assert await store.settle_status(ME, node.id, "in_progress", only_from=open_) is None


async def test_iterations_and_other_changes_of_the_task_all_get_through(
    client: TestClient, store: ProjectStore, case: Project
) -> None:
    iterations = IterationStore(client.app.state.sessionmaker)
    for _ in range(ROUNDS):
        node = await task(store, case)
        result = await store.create_node(
            ME, case.id, kind="report", report_kind="document", title="r", parent_id=node.id
        )
        results = await at_once(
            iterations.file(ME, node.id, result.id),
            task(store, case, "child", parent_id=node.id),
            iterations.begin(ME, node.id, based_on=None, feedback="darker", keep=True),
            store.set_node_labels(ME, node.id),
        )
        assert refusals(results) == [], results
        now = await store.get_node(ME, node.id)
        results = await at_once(
            iterations.set_requirements(ME, node.id, ["one"], revision=now.revision),
            iterations.set_requirements(ME, node.id, ["two"], revision=now.revision),
            task(store, case, "child", parent_id=node.id),
        )
        assert refusals(results) == [Conflict], results


async def test_a_message_moves_on_while_the_case_gets_entries(
    store: ProjectStore, case: Project
) -> None:
    for _ in range(ROUNDS):
        message = await store.add_message(
            ME, case.id, type="research.proposal", sender="research", receiver="project",
            payload={"title": "Do it", "why": "because", "steps": ["one"]},
            state="awaiting_click",
        )  # fmt: skip
        results = await at_once(
            store.set_message_state(ME, message.id, "accepted", expect="awaiting_click"),
            store.set_message_state(ME, message.id, "rejected", expect="awaiting_click"),
            task(store, case, "below", parent_id=None),
            store.trash_node(ME, message.id),
        )
        assert refusals(results) == [Invalid], results


async def test_a_message_keeps_its_screen_mark_while_its_state_moves(
    store: ProjectStore, case: Project
) -> None:
    service = MessageService(store, None)
    for _ in range(ROUNDS * 2):
        message = await store.add_message(
            ME, case.id, type="research.proposal", sender="research", receiver="project",
            payload={"title": "Do it", "why": "because", "steps": ["one"]},
            state="awaiting_click",
        )  # fmt: skip
        results = await at_once(
            service._mark_node(ME, message),
            store.set_message_state(ME, message.id, "accepted", stats={"mandate_id": "m"}),
        )
        assert refusals(results) == [], results
        stats = (await store.get_node(ME, message.id)).stats or {}
        assert stats == {"mandate_id": "m", screen_reads.SCOPE_KEY: True}


async def test_a_reminder_is_removed_once(store: ProjectStore, case: Project) -> None:
    for _ in range(ROUNDS):
        node = await task(store, case, fields={"due_at": datetime(2030, 1, 1, tzinfo=UTC)})
        reminder = await store.add_reminder(ME, node.id, relative_to="due", offset_seconds=-3600)
        results = await at_once(*(store.remove_reminder(ME, reminder.id) for _ in range(3)))
        assert refusals(results) == [NotFound, NotFound], results
    lines = await store.timeline(ME, case.id, kinds=["reminder.removed"], limit=200)
    assert len(lines) == ROUNDS


async def test_a_conversation_between_applications_stops_once(
    store: ProjectStore, case: Project
) -> None:
    for _ in range(ROUNDS):
        chain = await store.start_chain(ME, case.id, title="c")
        await at_once(*(store.stop_chain(ME, chain.id) for _ in range(3)))
        lines = await store.timeline(ME, case.id, kinds=["chain.stopped"], limit=200)
        assert len([e for e in lines if e.chain_id == chain.id]) == 1


# --- two cases in one change ---


async def test_changes_between_two_cases_in_both_directions_get_through(
    store: ProjectStore,
) -> None:
    for n in range(ROUNDS):
        a, b = [await store.create_project(ME, title=f"{n}{side}") for side in "ab"]
        links = await at_once(
            store.link_projects(ME, a.id, b.id, "refers_to"),
            store.link_projects(ME, b.id, a.id, "refers_to"),
        )
        assert refusals(links) == [], links
        ended = await at_once(*(store.end_project_link(ME, link.id) for link in links))
        assert refusals(ended) == [], ended
        x, y = await task(store, a), await task(store, b)
        pair = await at_once(
            store.add_relation(ME, x.id, y.id, "duplicate_of"),
            store.add_relation(ME, y.id, x.id, "duplicate_of"),
            store.update_node(ME, x.id, revision=x.revision, body="x"),
            store.update_node(ME, y.id, revision=y.revision, body="y"),
        )
        assert refusals(pair) == [], pair
        merged = await at_once(
            store.merge_project(ME, a.id, b.id, revision=a.revision, reason="same"),
            store.merge_project(ME, b.id, a.id, revision=b.revision, reason="same"),
        )
        assert refusals(merged) == [Invalid], merged


class Turn:
    """A turn of a chat with one order that waits in ``room``."""

    def __init__(self, client: TestClient, store: ProjectStore) -> None:
        self.sm, self.store = client.app.state.sessionmaker, store
        self.filings = TurnFilings(self.sm)

    async def make(self, room: Project) -> tuple[uuid.UUID, int, uuid.UUID]:
        node = await task(self.store, room, "order")
        async with self.sm() as db:
            chat = Conversation(user_id=ME, title="c")
            db.add(chat)
            await db.flush()
            answer = Message(
                user_id=ME, conversation_id=chat.id, role="assistant", content="x",
                status="complete",
            )  # fmt: skip
            db.add(answer)
            await db.flush()
            db.add(
                Order(
                    user_id=ME, conversation_id=chat.id, chat_message_id=answer.id,
                    target="admin", message_id=node.id, topic="t", status="sent",
                    report_when_done=False,
                )
            )  # fmt: skip
            await db.commit()
            return chat.id, answer.id, node.id


async def test_a_turn_is_filed_while_its_case_gets_an_entry(
    client: TestClient, store: ProjectStore
) -> None:
    room = await store.create_project(ME, title="Secretary")
    case = await store.create_project(ME, title="Case")
    turn = Turn(client, store)
    for _ in range(ROUNDS):
        chat, answer, node = await turn.make(room)
        results = await at_once(
            turn.filings.file(ME, chat, answer, case.id), task(store, case, "new")
        )
        assert refusals(results) == [], results
        assert (await store.get_node(ME, node)).project_id == case.id
    numbers = [n.number for n in await store.tree(ME, case.id)]
    assert sorted(numbers, key=int) == [str(n + 1) for n in range(2 * ROUNDS)]


async def test_two_turns_change_places_and_an_order_moves_on_meanwhile(
    client: TestClient, store: ProjectStore
) -> None:
    a, b = [await store.create_project(ME, title=t) for t in "ab"]
    turn = Turn(client, store)
    runs = RunStore(client.app.state.sessionmaker)
    for _ in range(ROUNDS):
        (c1, m1, n1), (c2, m2, n2) = await turn.make(a), await turn.make(b)
        results = await at_once(
            turn.filings.file(ME, c1, m1, b.id),
            turn.filings.file(ME, c2, m2, a.id),
            runs.set_run(ME, n1, status="in_progress", task_id=None),
        )
        assert refusals(results) == [], results
        now = await store.get_node(ME, n1)
        assert (now.project_id, now.status) == (b.id, "in_progress")
        assert (await store.get_node(ME, n2)).project_id == a.id
    for case in (a, b):
        assert await store.verify_chain(ME, case.id) == []


async def test_an_order_follows_the_later_of_two_filings_of_its_turn(
    client: TestClient, store: ProjectStore
) -> None:
    room, a, b = [await store.create_project(ME, title=t) for t in ("room", "a", "b")]
    turn = Turn(client, store)
    for _ in range(ROUNDS):
        chat, answer, node = await turn.make(room)
        await turn.filings.file(ME, chat, answer, room.id)
        results = await at_once(
            turn.filings.file(ME, chat, answer, a.id), turn.filings.file(ME, chat, answer, b.id)
        )
        assert refusals(results) == [], results
        place = await turn.filings.project_of(ME, answer)
        assert (await store.get_node(ME, node)).project_id == place


# --- a click, twice ---


async def test_a_proposal_accepted_twice_makes_one_task(
    client: TestClient, store: ProjectStore
) -> None:
    service = MessageService(store, None)
    for n in range(ROUNDS):
        node = await service.receive_unsolicited(
            ME, sender="research", kind="proposal",
            payload={"title": f"Do {n}", "why": "because it helps", "steps": ["one"]},
        )  # fmt: skip
        results = await at_once(
            service.decide_proposal(ME, node.id, accept=True),
            service.decide_proposal(ME, node.id, accept=True),
            service.decide_proposal(ME, node.id, accept=False),
        )
        assert refusals(results) == [Invalid, Invalid], results
        async with client.app.state.sessionmaker() as db:
            made = await db.scalar(
                select(func.count())
                .select_from(ProjectNode)
                .where(ProjectNode.kind == "task", ProjectNode.title == f"Do {n}")
            )
        state = (await store.get_node(ME, node.id)).msg_state
        assert made == (1 if state == "accepted" else 0)


async def test_a_proposal_whose_task_cannot_be_made_still_waits(
    store: ProjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = MessageService(store, None)
    node = await service.receive_unsolicited(
        ME, sender="research", kind="proposal",
        payload={"title": "Do it", "why": "because it helps", "steps": ["one"]},
    )  # fmt: skip

    async def fails(*_: Any, **__: Any) -> None:
        raise Invalid("no")

    monkeypatch.setattr(ProjectStore, "create_node", fails)
    with pytest.raises(Invalid):
        await service.decide_proposal(ME, node.id, accept=True)
    assert (await store.get_node(ME, node.id)).msg_state == "awaiting_click"


async def test_a_mandate_is_taken_back_while_it_is_used(store: ProjectStore, case: Project) -> None:
    for n in range(ROUNDS):
        mandate = await store.create_mandate(
            ME, case.id, repo="app", branch=f"topcoat/{n}", actions=["fix"]
        )
        results = await at_once(
            store.use_mandate(ME, mandate.id, what="order"),
            store.revoke_mandate(ME, mandate.id),
            store.revoke_mandate(ME, mandate.id),
            store.use_mandate(ME, mandate.id, what="order"),
        )
        assert set(refusals(results)) <= {Invalid}, results
        uses = len([r for r in (results[0], results[3]) if not isinstance(r, Invalid)])
        now = await store.get_mandate(ME, mandate.id)
        assert now.revoked_at is not None and now.uses == uses
    lines = await store.timeline(ME, case.id, kinds=["mandate.revoked"], limit=200)
    assert len(lines) == ROUNDS


async def test_the_first_messages_at_once_share_one_inbox_and_one_secretary(
    client: TestClient, store: ProjectStore
) -> None:
    service = MessageService(store, None)
    inboxes = await at_once(*(service.inbox_project(ME) for _ in range(4)))
    assert refusals(inboxes) == [] and len(set(inboxes)) == 1, inboxes
    rooms = await at_once(*(waiting_room(store, ME) for _ in range(4)))
    assert refusals(rooms) == [] and len(set(rooms)) == 1, rooms
    assert len(await store.list_projects(ME)) == 2
