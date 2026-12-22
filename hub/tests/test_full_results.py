"""A result that names machines reaches the chat in full (D112 and D65 as amended 2026-12-22), and
what holds for it: no internal name or address of it goes into a web query or URL, an order of a
confidential Akte stays a reference, a run that read the screen is no way around D131. That
secrets are masked is in test_result_forms.py and test_secretary.py."""

import base64
import time
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from tests.conftest import AUTH, TEST_DB_URL
from tests.test_chat_tools import ask_with, world  # noqa: F401 - the fixture
from tests.test_secretary import _akte, _chat, _hand_on, _hand_on_into, _service, _task
from tests.test_web_access import web_node  # noqa: F401 - the fixture
from tests.users import make_user
from topcoat_hub import akten, check_run, internal_names, machines, secretary, web_access
from topcoat_hub.chat_store import ChatStore, set_hub_setting
from topcoat_hub.models import (
    DEV_ADMIN_ID,
    AgentTask,
    CheckRun,
    Order,
    Project,
    ProjectNode,
    ToolCall,
)
from topcoat_hub.project_events import Actor
from topcoat_hub.project_store import ProjectStore
from topcoat_hub.tools import ToolError

SUMMARY = (
    "Two of three machines are fine. pve1 (root@pve1, 10.0.0.7) has a full disk, its backup goes "
    "to nas7.lan; jellyfin.lan answers."
)


async def _deliver(
    client: TestClient, handed: secretary.HandedOn, fake: Any, summary: str = SUMMARY
) -> None:
    service = _service(client, fake)
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    await service.on_task_event(DEV_ADMIN_ID, request.task_id, "started")
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    await service.deliver_result(
        DEV_ADMIN_ID, request, summary=summary, claims=[], evidence=[],
        task=await _task(client, request.task_id),
    )  # fmt: skip


def _search(client: TestClient, node_id: str, query: str, headers: dict[str, str] = AUTH) -> Any:
    return client.post(
        f"/api/nodes/{node_id}/capabilities/web.search",
        headers=headers,
        json={"input": {"query": query}},
    )


# --- nothing of it reaches the web -------------------------------------------------------------


@pytest.mark.parametrize(
    "query",
    [
        "pve1 disk full",
        "PVE1.example.com smart error",
        "backup x_pve1_y fails",
        "pve%31 disk full",
        "p\u200bve1 disk full",
        "nas7 smb slow",
        "10.0.0.7 refused",
        "10-0-0-7 refused",
        "nas7.lan smb",
        "cellar crashes",  # the machine behind the node tools-cellar
        "tools cellar crashes",
        "the old barn crashes",  # its display name
    ],
)
async def test_after_a_result_no_name_or_address_of_it_reaches_the_web(
    client: TestClient,
    web_node,  # noqa: F811
    query: str,
) -> None:
    from tests.test_secretary import _node

    node_id, node = web_node
    async with client.app.state.sessionmaker() as db:
        db.add(_node("tools-cellar"))
        await set_hub_setting(
            db,
            machines.SETTING_KEY,
            {"machines": [{"key": "cellar", "name": "Old Barn", "kind": "physical"}]},
        )
        await db.commit()
    handed, fake, _ = await _hand_on(client)
    await _deliver(client, handed, fake)
    r = _search(client, node_id, query)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "private_data", r.text
    url = f"https://search.example.org/?q={query.replace(' ', '+')}"
    r = client.post(
        f"/api/nodes/{node_id}/capabilities/web.fetch",
        headers=AUTH,
        json={"input": {"url": url}},
    )
    assert r.status_code == 422 and r.json()["detail"]["code"] == "private_data", r.text
    assert node.capability_calls == []  # nothing was sent


async def test_a_result_filed_after_an_earlier_search_counts_and_public_words_still_pass(
    client: TestClient,
    web_node,  # noqa: F811
) -> None:
    node_id, node = web_node
    assert _search(client, node_id, "pve1 disk full").status_code == 200  # nobody named it yet
    handed, fake, _ = await _hand_on(client)
    await _deliver(client, handed, fake)
    assert _search(client, node_id, "pve1 disk full").status_code == 422
    # what a follow-up needs from the web: the software, the hardware, the error
    for query in (
        "jellyfin transcoding fails",
        "proxmox disk full lvm-thin",
        "seagate st8000 smart",
    ):
        assert _search(client, node_id, query).status_code == 200, query
    assert len(node.capability_calls) == 4


async def test_the_names_of_a_result_are_the_persons_own(client: TestClient) -> None:
    handed, fake, _ = await _hand_on(client)
    await _deliver(client, handed, fake)
    other, _ = make_user(TEST_DB_URL, f"names-{uuid.uuid4().hex[:6]}")
    results = internal_names.ResultHosts()
    async with client.app.state.sessionmaker() as db:
        assert {"pve1", "nas7"} <= await internal_names.read(db, results, DEV_ADMIN_ID)
        assert "pve1" not in await internal_names.read(db, results, other)


def test_hosts_are_read_where_only_a_host_stands() -> None:
    text = (
        r"ssh root@pve1, \\vault9\films, http://srv-02:8006, Rechner „kino3“, "
        "db.cellar.lan, status.example.net"
    )
    found = internal_names.hosts_in(text, ["example.net"])
    assert found == {"pve1", "vault9", "srv-02", "kino3", "cellar"}
    clean = (
        "http://plex:32400 and http://web:80, react@18.2, actions/checkout@v4, me@example.org, "
        "the server llama-server, PC 2026, getty@tty1.service, jellyfin.lan, laptop.lan"
    )
    assert internal_names.hosts_in(clean) == set()


# --- the chat's model reads it ------------------------------------------------------------------


async def test_the_next_answer_of_the_chat_sees_the_whole_result(
    client: TestClient,
    world,  # noqa: F811
) -> None:
    _, _, model = world
    conv = _chat(client)
    handed, fake, _ = await _hand_on(client, report=False)
    await _deliver(client, handed, fake)
    async with client.app.state.sessionmaker() as db:
        order = await db.get(Order, handed.order.id)
        order.conversation_id = uuid.UUID(conv)
        await db.commit()
    status, events, _ = ask_with(client, conv, "Which of the three was it again?", tools="off")
    assert status == 200 and events[-1][0] == "done"
    sent = base64.b64decode(model.proxy_requests[-1]["body"]["body"]).decode()
    assert "pve1" in sent and "10.0.0.7" in sent and "nas7.lan" in sent


async def test_a_result_of_a_run_that_read_the_screen_stays_out_of_an_unmarked_chat(
    client: TestClient,
) -> None:
    """D131: such a text may not reach a turn that can still use the web."""
    handed, fake, conv = await _hand_on(client, report=False)
    await _deliver(client, handed, fake)
    sm = client.app.state.sessionmaker
    assert "pve1" in await secretary.results_block(sm, DEV_ADMIN_ID, conv)
    request = await _service(client, fake).store.get_node(DEV_ADMIN_ID, handed.message.id)
    async with sm() as db:
        db.add(
            ToolCall(
                user_id=DEV_ADMIN_ID, node_name="n", input={}, via="agent",
                capability="desktop.windows", task_id=request.task_id, ok=True,
            )
        )  # fmt: skip
        await db.commit()
    assert await secretary.results_block(sm, DEV_ADMIN_ID, conv) == ""
    async with sm() as db:  # a marked chat sends nothing to the internet: it may read it
        await ChatStore(db, DEV_ADMIN_ID).add_message(conv, "assistant", "seen", screen_read=True)
        await db.commit()
    assert "pve1" in await secretary.results_block(sm, DEV_ADMIN_ID, conv)


# --- a confidential Akte ------------------------------------------------------------------------


async def test_the_card_of_a_check_shows_nothing_of_a_confidential_akte(
    client: TestClient,
) -> None:
    akte = await _akte(client)
    handed, fake, conv = await _hand_on_into(client, akte.id)
    await _deliver(client, handed, fake)
    sm = client.app.state.sessionmaker

    async def card() -> dict[str, Any]:
        async with sm() as db:
            order = await db.scalar(select(Order).where(Order.id == handed.order.id))
            run = CheckRun(
                id=uuid.uuid4(), user_id=DEV_ADMIN_ID, conversation_id=conv, message_id=1,
                status="running",
                parts=[{"kind": "research", "question": "q", "order_id": str(order.id)}],
            )  # fmt: skip
            return await check_run.view(db, DEV_ADMIN_ID, run)

    assert (await card())["parts"][0]["summary"] == SUMMARY
    r = client.put(
        f"/api/project/projects/{akte.id}/confidential",
        headers=AUTH,
        json={"revision": akte.revision, "on": True},
    )
    assert r.status_code == 200, r.text
    part = (await card())["parts"][0]
    assert part["state"] == "done" and part["summary"] is None


@pytest.mark.parametrize(
    "query",
    [
        "pve 1 disk full",  # as a spoken question is written down
        "PVE-1 disk full",
        "p-v-e-1 disk full",
        "p v e 1 disk full",
        "%25252570ve1 disk full",
        "pve&#49; disk full",
        "cHZlMQ== disk full",  # base64
        "70766531 disk full",  # hex
        "10[.]0[.]0[.]7 refused",
    ],
)
async def test_a_name_written_apart_or_encoded_is_still_a_name(query: str) -> None:
    async def names(_: uuid.UUID | None) -> tuple[list[str], list[str], list[str]]:
        return ["pve1"], [], []

    with pytest.raises(ToolError) as refused:
        await web_access.guard("web.search", {"query": query}, names)
    assert refused.value.code == "private_data"


def test_public_words_in_a_host_place_do_not_end_every_search_about_them() -> None:
    public = (
        "metadata.google.internal, kubernetes.default.svc.cluster.local, settings.local.json, "
        "docker-compose.local.yml, /etc/fail2ban/jail.local, vite@beta, this PC i9-14900K runs "
        "hot, host RTX4090, machine x86-64, computer qwen3-9b"
    )
    assert internal_names.hosts_in(public) == set()
    # the same shapes with a name of the person
    assert internal_names.hosts_in("node3.lan. and pc kino-07") == {"node3", "kino-07"}


def test_reading_hosts_out_of_a_long_text_takes_no_time() -> None:
    started = time.monotonic()
    for piece in ("a.", "a-", "a@", "host ", "a"):
        internal_names.hosts_in(piece * 30000, ["example.net"])
    assert time.monotonic() - started < 3  # it was 6 s for the first piece alone


async def test_a_deleted_result_is_still_known_from_its_report(client: TestClient) -> None:
    """The report stays in the conversation, so the next turns still read the name."""
    handed, fake, _ = await _hand_on(client, report=True)
    await _deliver(client, handed, fake)
    async with client.app.state.sessionmaker() as db:
        await db.execute(delete(ProjectNode).where(ProjectNode.message_type == "research.result"))
        await db.commit()
        # a hub that starts afterwards has nothing kept from before
        known = await internal_names.read(db, internal_names.ResultHosts(), DEV_ADMIN_ID)
    assert {"pve1", "nas7"} <= known


async def test_the_state_of_an_order_that_read_the_screen_has_no_brief_in_an_unmarked_chat(
    client: TestClient,
) -> None:
    """D131: "how far is it?" and the Kurzlage write into an answer that carries no mark."""
    akte = await _akte(client)
    handed, fake, conv = await _hand_on_into(client, akte.id)
    await _deliver(client, handed, fake)
    sm = client.app.state.sessionmaker

    async def told() -> tuple[str, str]:
        async with sm() as db:
            lines = await secretary.kurzlage_lines(db, DEV_ADMIN_ID, akte.id)
        return await secretary.status_lines(sm, DEV_ADMIN_ID, conv), "\n".join(lines)

    assert all("Two of three machines" in text for text in await told())
    request = await _service(client, fake).store.get_node(DEV_ADMIN_ID, handed.message.id)
    async with sm() as db:
        db.add(
            ToolCall(
                user_id=DEV_ADMIN_ID, node_name="n", input={}, via="agent",
                capability="desktop.windows", task_id=request.task_id, ok=True,
            )
        )  # fmt: skip
        await db.commit()
    for text in await told():
        assert "Two of three machines" not in text and "done" in text
    async with sm() as db:
        await ChatStore(db, DEV_ADMIN_ID).add_message(conv, "assistant", "seen", screen_read=True)
        await db.commit()
    assert "Two of three machines" in (await told())[0]


async def test_reading_an_akte_gives_the_state_of_an_entry_that_read_the_screen(
    client: TestClient,
) -> None:
    """D131: the entries and the Verlauf of one Akte go into an answer that carries no mark."""
    akte = await _akte(client)
    handed, fake, _ = await _hand_on_into(client, akte.id)
    await _deliver(client, handed, fake)
    sm = client.app.state.sessionmaker

    async def read(marked: bool = False) -> str:
        async with sm() as db:
            return await akten.read_block(db, DEV_ADMIN_ID, akte.id, marked=marked)

    assert "Two of three machines" in await read()
    request = await _service(client, fake).store.get_node(DEV_ADMIN_ID, handed.message.id)
    async with sm() as db:
        db.add(
            ToolCall(
                user_id=DEV_ADMIN_ID, node_name="n", input={}, via="agent",
                capability="desktop.windows", task_id=request.task_id, ok=True,
            )
        )  # fmt: skip
        await db.commit()
    text = await read()
    assert "Two of three machines" not in text and "research.result: (from the screen" in text
    assert "Two of three machines" in await read(marked=True)


async def test_reading_an_akte_keeps_what_no_marked_run_wrote_and_masks_secrets(
    client: TestClient,
) -> None:
    akte = await _akte(client)
    handed, fake, conv = await _hand_on_into(client, akte.id)
    await _deliver(client, handed, fake)
    service = _service(client, fake)
    await service.store.create_node(
        DEV_ADMIN_ID, akte.id, title="Router: password = hunter2x", kind="task"
    )
    sm = client.app.state.sessionmaker
    async with sm() as db:
        await ChatStore(db, DEV_ADMIN_ID).add_message(conv, "assistant", "seen", screen_read=True)
        await db.commit()
        text = await akten.read_block(db, DEV_ADMIN_ID, akte.id)
    # the chat that handed the order on is marked: its wording and its result stay out
    assert "Two of three machines" not in text and "Compare two backup tools" not in text
    assert "Router:" in text and "hunter2x" not in text


async def _marked_task(client: TestClient) -> uuid.UUID:
    """A run that read the screen."""
    async with client.app.state.sessionmaker() as db:
        task = AgentTask(
            user_id=DEV_ADMIN_ID, title="t", prompt="p", scope={"screen_read": True}, status="done"
        )
        db.add(task)
        await db.commit()
        return task.id


async def _read(client: TestClient, akte_id: uuid.UUID, marked: bool = False) -> str:
    async with client.app.state.sessionmaker() as db:
        return await akten.read_block(db, DEV_ADMIN_ID, akte_id, marked=marked)


async def test_an_entry_keeps_the_mark_when_its_order_joins_an_akte(client: TestClient) -> None:
    """The line that names the run stays in the project the entry was written in."""
    akte = await _akte(client)
    handed, _, _ = await _hand_on(client)
    store = ProjectStore(client.app.state.sessionmaker)
    writer = store.with_actor(Actor("agent", agent_task_id=await _marked_task(client)))
    note = await writer.create_node(
        DEV_ADMIN_ID, handed.message.project_id, kind="task", title="Seen in the window"
    )
    async with client.app.state.sessionmaker() as db:
        row = await db.get(ProjectNode, note.id)
        assert row is not None
        row.chain_id = handed.message.chain_id
        order = await db.get(Order, handed.order.id)
        target = await db.get(Project, akte.id)
        assert order is not None and target is not None
        assert await akten._move_chain(db, DEV_ADMIN_ID, order, target, Actor("person")) == 2
        await db.commit()
    text = await _read(client, akte.id)
    assert "Seen in the window" not in text and "Compare two backup tools" in text
    assert "Seen in the window" in await _read(client, akte.id, marked=True)


async def test_what_lies_below_a_marked_task_follows_it(client: TestClient) -> None:
    akte = await _akte(client)
    store = ProjectStore(client.app.state.sessionmaker)
    topic = await store.create_node(DEV_ADMIN_ID, akte.id, kind="topic", title="Folder")

    async def add(title: str, kind: str, parent: Any) -> Any:
        extra = {"report_kind": "document"} if kind == "report" else {}
        return await store.create_node(
            DEV_ADMIN_ID, akte.id, kind=kind, title=title, body=title, parent_id=parent.id, **extra
        )

    work = await add("Work item", "task", topic)
    result = await add("Run result", "report", work)
    await add("Run document", "report", work)
    await add("Other item", "task", topic)
    async with client.app.state.sessionmaker() as db:
        row = await db.get(ProjectNode, result.id)
        assert row is not None
        row.run_id = await _marked_task(client)  # the task itself names no run any more
        await db.commit()
    text = await _read(client, akte.id)
    assert not [t for t in ("Work item", "Run result", "Run document") if t in text]
    assert "Folder" in text and "Other item" in text


async def test_the_task_made_of_a_marked_proposal_is_marked(client: TestClient) -> None:
    service = _service(client, None)
    payload = {"title": "Tidy the window list", "why": "It was open", "steps": ["Look"]}
    for run in (await _marked_task(client), None):
        node = await service.receive_unsolicited(
            DEV_ADMIN_ID, sender="research", kind="proposal", payload=payload, agent_task_id=run
        )
        await service.decide_proposal(DEV_ADMIN_ID, node.id, accept=True)
    tasks = [n for n in await service.store.tree(DEV_ADMIN_ID, node.project_id) if n.kind == "task"]
    assert sorted(bool((t.stats or {}).get("screen_read")) for t in tasks) == [False, True]


async def test_the_kurzlage_masks_a_task_and_keeps_its_mark_without_the_chat(
    client: TestClient,
) -> None:
    akte = await _akte(client)
    handed, _, _ = await _hand_on_into(client, akte.id)
    sm = client.app.state.sessionmaker
    async with sm() as db:
        order = await db.get(Order, handed.order.id)
        assert order is not None
        order.topic = "Router: password = hunter2x"
        await db.commit()
        lines = "\n".join(await secretary.kurzlage_lines(db, DEV_ADMIN_ID, akte.id))
    assert "Router:" in lines and "hunter2x" not in lines
    async with sm() as db:
        request = await db.get(ProjectNode, handed.message.id)
        order = await db.get(Order, handed.order.id)
        assert request is not None and order is not None
        request.stats = {**(request.stats or {}), "screen_read": True}
        order.conversation_id = None  # the chat was deleted
        await db.commit()
        lines = "\n".join(await secretary.kurzlage_lines(db, DEV_ADMIN_ID, akte.id))
    assert "Router:" not in lines and akten.SCREEN_TEXT in lines
