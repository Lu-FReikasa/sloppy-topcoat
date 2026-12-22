"""The turns find their place by themselves (D138 step 5): a measured model that is loaded and free
files them in their order, what the person decided stays, nothing is loaded for it, and only a turn
that just ended wakes the node that holds the model.

The model is a fake gateway (which models are loaded where, what they answer); the filings, the desk
and the Verlauf are the real ones on the test database."""

import asyncio
import json
import uuid
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from topcoat_hub import akten, akten_sorter
from topcoat_hub.akten_sorter import KEEP, TRIES, AktenSorter
from topcoat_hub.chat_review import BLOCKED_STATES
from topcoat_hub.chat_store import ChatStore
from topcoat_hub.clock import hub_now
from topcoat_hub.gateway import GatewayError, may_wake
from topcoat_hub.models import DEV_ADMIN_ID, Conversation, TurnFiling
from topcoat_hub.node_policy import NodePolicy
from topcoat_hub.project_store import ProjectStore


class FakeGateway:
    """``loaded``: model -> node. ``places``: what the model answers to a message."""

    def __init__(self, loaded: dict[str, str], places: dict[str, str]) -> None:
        self.loaded, self.places = loaded, places
        self.busy: list[str] = []
        self.allowed: set[str] | None = None
        self.state = "available"
        self.asked: list[tuple[str, str]] = []  # (model, the question)
        self.policy = NodePolicy()
        self.asleep: dict[str, str] = {}  # node -> the model it holds once it is awake
        self.comes = True  # a woken node connects
        self.failed: set[str] = set()
        self.woken: list[str] = []
        self.paused = False
        self.by_itself = True  # why it sleeps: its own idle rule

    def sleep(self) -> None:
        """node-nvidia goes to standby; the measured model is its house model."""
        self.policy = NodePolicy(house={"node-nvidia": "big-model-q4", "node-amd": "small-model"})
        self.loaded, self.asleep = {}, {"node-nvidia": "big-model-q4"}

    def wake_failed_lately(self, name: str) -> bool:
        return name in self.failed

    async def offline_nodes(self, requested: str) -> list[str]:
        if self.paused:
            raise GatewayError(503, "background_paused", "background work is paused by an admin")
        node = requested.partition("@")[2]
        return [node] if node in self.asleep else []

    async def fell_asleep_by_itself(self, name: str) -> bool:
        return self.by_itself

    async def route(self, requested: str) -> None:
        """As the real one: wakes for work the person asked for, returns once it is connected."""
        model, _, node = requested.partition("@")
        assert may_wake()
        self.woken.append(node)
        if not self.comes:
            self.failed.add(node)
            raise GatewayError(503, "wake_timeout", "did not come")
        del self.asleep[node]
        # connected first, the house model is loaded a moment later
        asyncio.get_running_loop().call_later(0.05, self.loaded.__setitem__, model, node)

    def background_allowed(self) -> set[str] | None:
        return self.allowed

    def activity(self) -> list[dict[str, Any]]:
        return [{"node": n} for n in self.busy]

    async def list_models(self) -> list[dict[str, Any]]:
        return [
            {"id": "big-model", "topcoat": {"nodes": [{"node": "node-off", "loaded": False}]}},
            *(
                {
                    "id": m,
                    "topcoat": {"nodes": [{"node": n, "loaded": True, "state": self.state}]},
                }
                for m, n in self.loaded.items()
            ),
        ]

    async def call(self, model: str, path: str, body: dict[str, Any], label: str) -> Any:
        question = body["messages"][1]["content"]
        self.asked.append((model, question))
        message = question.rpartition("Message:\n")[2]
        place = self.places[message]
        if place == "?":
            return {"choices": [{"message": {"content": "no idea"}}]}
        said = {"subject": "s", "kind": "case", "place": place, "new_title": "", "read": False}
        return {"model": model, "choices": [{"message": {"content": json.dumps(said)}}]}


class Bus:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []

    def publish(self, event: str, data: dict[str, Any]) -> None:
        self.sent.append((event, data))


class World:
    """A conversation of three turns, an Ablage with an Akte, and the sorter."""

    def __init__(self, client: TestClient, places: dict[str, str]) -> None:
        self.sm = client.app.state.sessionmaker
        self.store = ProjectStore(self.sm)
        self.gateway = FakeGateway({"big-model-q4": "node-nvidia"}, places)
        self.bus = Bus()
        self.sorter = AktenSorter(
            self.sm,
            self.gateway,
            SimpleNamespace(akten_file_models="big-model-q4", akten_file_turns=False),
            self.bus,
        )
        self.filings = akten.TurnFilings(self.sm)

    async def build(self, *texts: str) -> "World":
        self.ablage = await self.store.create_project(DEV_ADMIN_ID, title="Homelab S")
        self.akte = await self.store.create_project(
            DEV_ADMIN_ID, title="Backup S", parent_id=self.ablage.id
        )
        self.answers: list[int] = []
        async with self.sm() as db:
            chats = ChatStore(db, DEV_ADMIN_ID)
            self.conv = (await chats.create_conversation(application="chat")).id
            for text in texts:
                await chats.add_message(self.conv, "user", text)
                self.answers.append((await chats.add_message(self.conv, "assistant", "Ok.")).id)
            await db.commit()
        return self

    def turn(self, n: int) -> None:
        self.sorter.after_turn(DEV_ADMIN_ID, self.conv, self.answers[n])

    async def rest(self) -> None:
        """Until the sorter has nothing it could do now."""
        for _ in range(200):
            await asyncio.sleep(0.02)
            if not self.sorter._running:
                return
        raise AssertionError("the sorter never rested")

    async def places(self) -> dict[int, tuple[str, str]]:
        rows = await self.filings.of_conversation(DEV_ADMIN_ID, self.conv)
        return {self.answers.index(r["message_id"]): (r["state"], r["title"]) for r in rows}


KEY = "akte-backup-s"


async def test_a_measured_model_files_the_turns_in_their_order(client: TestClient) -> None:
    w = await World(client, {"The backup failed": KEY, "And now?": KEY, "Thanks": "keine"}).build(
        "The backup failed", "And now?", "Thanks"
    )
    await w.filings.file(
        DEV_ADMIN_ID, w.conv, w.answers[0], w.ablage.id, by="routing", suggest=True
    )
    for n in (0, 1, 2):
        w.turn(n)
    await w.rest()
    assert await w.places() == {0: ("filed", "Backup S"), 1: ("filed", "Backup S"), 2: ("none", "")}
    assert {m for m, _ in w.gateway.asked} == {"big-model-q4@node-nvidia"}
    # each turn is asked with the place the conversation had then, and with what was said before
    first, second, _ = (q for _, q in w.gateway.asked)
    assert "conversation now: none yet" in first and "Conversation so far" not in first
    assert f"conversation now: {KEY}" in second and "user: The backup failed" in second
    lines = [e for e in await w.store.timeline(DEV_ADMIN_ID, w.akte.id) if e.kind == "turn.filed"]
    assert len(lines) == 2 and {e.actor_kind for e in lines} == {"app"}
    # the open page is told, and only the person's own
    assert [e for e, _ in w.bus.sent] == ["turn_filed"] * 3
    assert {d["_user"] for _, d in w.bus.sent} == {str(DEV_ADMIN_ID)}


async def test_what_the_person_decided_stays(client: TestClient) -> None:
    w = await World(client, {"One": KEY, "Two": KEY}).build("One", "Two")
    await w.filings.file(DEV_ADMIN_ID, w.conv, w.answers[0], w.ablage.id)
    await w.filings.file(DEV_ADMIN_ID, w.conv, w.answers[1], None)  # undone by hand
    w.turn(0)
    w.turn(1)
    await w.rest()
    assert await w.places() == {0: ("filed", "Homelab S"), 1: ("none", "")}
    assert w.gateway.asked == [] and w.bus.sent == []


async def test_a_click_while_the_model_answers_wins(client: TestClient) -> None:
    w = await World(client, {"One": KEY}).build("One")
    asked = w.gateway.call

    async def call(*args: Any, **kwargs: Any) -> Any:
        await w.filings.file(DEV_ADMIN_ID, w.conv, w.answers[0], w.ablage.id)
        return await asked(*args, **kwargs)

    w.gateway.call = call  # type: ignore[method-assign]
    w.turn(0)
    await w.rest()
    assert await w.places() == {0: ("filed", "Homelab S")} and w.bus.sent == []


@pytest.mark.parametrize("why", ["not loaded", "busy", "not for background work", "in a game"])
async def test_a_turn_waits_until_the_model_is_free(client: TestClient, why: str) -> None:
    w = await World(client, {"One": KEY}).build("One")
    loaded = dict(w.gateway.loaded)
    if why == "not loaded":
        w.gateway.loaded = {"small-model": "node-amd"}
    elif why == "busy":
        w.gateway.busy = ["node-nvidia"]
    elif why == "in a game":
        w.gateway.state = sorted(BLOCKED_STATES)[0]
    else:
        w.gateway.allowed = {"node-amd"}
    w.turn(0)
    await w.rest()
    assert w.gateway.asked == [] and await w.places() == {}
    w.gateway.loaded, w.gateway.busy, w.gateway.allowed = loaded, [], None
    w.gateway.state = "available"
    w.sorter.kick()  # a place freed, a node connected
    await w.rest()
    assert await w.places() == {0: ("filed", "Backup S")}


async def test_an_unusable_answer_is_tried_again_and_then_left(client: TestClient) -> None:
    w = await World(client, {"One": "?"}).build("One")
    w.turn(0)
    await w.rest()
    assert len(w.gateway.asked) == TRIES and await w.places() == {}
    w.sorter.kick()
    await w.rest()
    assert len(w.gateway.asked) == TRIES


async def test_a_restart_picks_up_what_was_only_suggested(client: TestClient) -> None:
    w = await World(client, {"One": KEY, "Two": KEY}).build("One", "Two")
    await w.filings.file(
        DEV_ADMIN_ID, w.conv, w.answers[1], w.ablage.id, by="routing", suggest=True
    )
    assert await w.sorter.catch_up() == 1
    await w.rest()
    assert await w.places() == {1: ("filed", "Backup S")}
    # not an old one, and not one of a test chat
    async with w.sm() as db:
        await db.execute(sa.update(TurnFiling).values(state="suggested", by="routing"))
        await db.execute(sa.update(TurnFiling).values(created_at=hub_now() - timedelta(days=2)))
        await db.commit()
    assert await w.sorter.catch_up() == 0
    async with w.sm() as db:
        await db.execute(sa.update(TurnFiling).values(created_at=hub_now()))
        await db.execute(sa.update(Conversation).values(title="TEST x"))
        await db.commit()
    assert await w.sorter.catch_up() == 0
    # with no measured model nothing waits
    w.sorter.settings.akten_file_models = ""
    assert await w.sorter.catch_up() == 0
    w.turn(0)
    assert w.sorter._waiting == {}


async def test_a_deleted_conversation_is_dropped(client: TestClient) -> None:
    w = await World(client, {"One": KEY}).build("One")
    w.sorter.after_turn(DEV_ADMIN_ID, uuid.uuid4(), w.answers[0])
    await w.rest()
    assert w.gateway.asked == [] and w.sorter._waiting == {}


async def test_a_turn_that_waited_too_long_keeps_its_suggestion(client: TestClient) -> None:
    """The model comes back after days: only what a restart would pick up as well is filed."""
    w = await World(client, {"One": KEY, "Two": KEY}).build("One", "Two")
    loaded, w.gateway.loaded = w.gateway.loaded, {}
    w.turn(0)
    w.turn(1)
    await w.rest()
    w.sorter._waiting[w.answers[0]].since -= KEEP
    w.gateway.loaded = loaded
    w.sorter.kick()
    await w.rest()
    assert await w.places() == {1: ("filed", "Backup S")} and w.sorter._waiting == {}


async def test_one_turn_in_trouble_does_not_hold_up_the_others(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = await World(client, {"One": KEY, "Two": KEY}).build("One", "Two")
    file = akten.TurnFilings.file_undecided

    async def broken(self: Any, user: Any, conv: Any, message_id: int, *args: Any) -> Any:
        if message_id == w.answers[0]:
            raise RuntimeError("this turn cannot be written")
        return await file(self, user, conv, message_id, *args)

    monkeypatch.setattr(akten.TurnFilings, "file_undecided", broken)
    w.turn(0)
    w.turn(1)
    await w.rest()
    assert await w.places() == {1: ("filed", "Backup S")} and w.sorter._waiting == {}


async def test_a_turn_filed_in_a_confidential_akte_leaves_the_summary(client: TestClient) -> None:
    """The chat's summary may be written before the turn is filed: the digest looks again."""
    w = await World(client, {"One": KEY, "Two": "ablage-homelab-s"}).build("One", "Two")
    await w.store.set_confidential(DEV_ADMIN_ID, w.akte.id, revision=w.akte.revision, on=True)
    queued: list[uuid.UUID] = []
    w.sorter.digester = SimpleNamespace(after_answer=lambda _user, conv: queued.append(conv))
    w.turn(0)
    w.turn(1)
    await w.rest()
    assert await w.places() == {0: ("filed", "Backup S"), 1: ("filed", "Homelab S")}
    assert queued == [w.conv]


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(akten_sorter, "LOAD_POLL_SECONDS", 0.01)
    monkeypatch.setattr(akten_sorter, "LOAD_SECONDS", 1.0)


async def test_a_finished_turn_wakes_the_node_that_holds_the_model(
    client: TestClient, quick: None
) -> None:
    w = await World(client, {"One": KEY, "Two": KEY}).build("One", "Two")
    w.gateway.sleep()
    w.turn(0)
    w.turn(1)
    await w.rest()
    assert w.gateway.woken == ["node-nvidia"]  # once for both
    assert await w.places() == {0: ("filed", "Backup S"), 1: ("filed", "Backup S")}


@pytest.mark.parametrize("why", ["restart", "a place freed", "a node connected later"])
async def test_only_a_turn_that_just_ended_wakes(client: TestClient, quick: None, why: str) -> None:
    """A hub that restarts at night or a machine that starts must not pull another one up."""
    w = await World(client, {"One": KEY}).build("One")
    if why == "restart":
        await w.filings.file(
            DEV_ADMIN_ID, w.conv, w.answers[0], w.ablage.id, by="routing", suggest=True
        )
        w.gateway.sleep()
        assert await w.sorter.catch_up() == 1
    else:
        w.gateway.busy = ["node-nvidia"]  # up, with other work, when the turn ends
        w.turn(0)
        await w.rest()
        w.gateway.busy = []
        w.gateway.sleep()
        w.sorter.kick()
    await w.rest()
    assert w.gateway.woken == [] and len(w.sorter._waiting) == 1


@pytest.mark.parametrize("why", ["thanks", "decided", "on demand", "not allowed", "failed", "up"])
async def test_nothing_is_woken_without_need(client: TestClient, quick: None, why: str) -> None:
    text = "Danke!" if why == "thanks" else "One"
    w = await World(client, {text: KEY}).build(text)
    w.gateway.sleep()
    if why == "decided":
        await w.filings.file(DEV_ADMIN_ID, w.conv, w.answers[0], None)
    elif why == "on demand":  # it would come up without the model
        house = {"node-nvidia": "big-model-q4"}
        w.gateway.policy = NodePolicy(house=house, on_demand=("node-nvidia",))
    elif why == "not allowed":
        w.gateway.allowed = {"node-amd"}
    elif why == "failed":
        w.gateway.failed = {"node-nvidia"}
    elif why == "up":  # awake, its model is not loaded
        w.gateway.asleep = {}
    w.turn(0)
    await w.rest()
    assert w.gateway.woken == [] and w.gateway.asked == []


async def test_a_node_that_does_not_come_leaves_the_suggestion(
    client: TestClient, quick: None
) -> None:
    w = await World(client, {"One": KEY}).build("One")
    w.gateway.sleep()
    w.gateway.comes = False
    w.turn(0)
    await w.rest()
    assert w.gateway.woken == ["node-nvidia"] and w.gateway.asked == []
    # it starts later on its own: the turn is still there and is filed then
    w.gateway.asleep, w.gateway.loaded = {}, {"big-model-q4": "node-nvidia"}
    w.sorter.kick()
    await w.rest()
    assert await w.places() == {0: ("filed", "Backup S")}


@pytest.mark.parametrize("before", ["restart", "busy"])
async def test_a_thanks_wakes_nothing_for_an_older_turn(
    client: TestClient, quick: None, before: str
) -> None:
    """The right to wake is the turn's own: one that waited before does not pass it on."""
    w = await World(client, {"One": KEY, "Danke!": "keine", "Two": KEY}).build(
        "One", "Danke!", "Two"
    )
    if before == "restart":
        await w.filings.file(
            DEV_ADMIN_ID, w.conv, w.answers[0], w.ablage.id, by="routing", suggest=True
        )
        w.gateway.sleep()
        assert await w.sorter.catch_up() == 1
    else:
        w.gateway.busy = ["node-nvidia"]
        w.turn(0)
        await w.rest()
        w.gateway.busy = []
        w.gateway.sleep()
    await w.rest()
    w.turn(1)
    await w.rest()
    assert w.gateway.woken == [] and len(w.sorter._waiting) == 2
    # a turn that needs the question wakes, and the ones that waited are filed along
    w.turn(2)
    await w.rest()
    assert w.gateway.woken == ["node-nvidia"] and w.sorter._waiting == {}
    assert (await w.places())[0] == ("filed", "Backup S")


async def test_a_pause_of_background_work_wakes_nothing(
    client: TestClient, quick: None, caplog: pytest.LogCaptureFixture
) -> None:
    w = await World(client, {"One": KEY}).build("One")
    w.gateway.sleep()
    w.gateway.paused = True
    w.turn(0)
    await w.rest()
    assert w.gateway.woken == [] and len(w.sorter._waiting) == 1
    assert "filing the turns stopped" not in caplog.text


async def test_a_turn_that_cannot_be_read_does_not_keep_the_node_asleep(
    client: TestClient, quick: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = await World(client, {"One": KEY, "Two": KEY}).build("One", "Two")
    w.gateway.sleep()
    question = w.sorter._question

    async def broken(message_id: int, turn: Any) -> Any:
        if message_id == w.answers[0]:
            raise RuntimeError("this turn cannot be read")
        return await question(message_id, turn)

    monkeypatch.setattr(w.sorter, "_question", broken)
    w.turn(0)
    w.turn(1)
    await w.rest()
    assert w.gateway.woken == ["node-nvidia"]
    assert await w.places() == {1: ("filed", "Backup S")} and w.sorter._waiting == {}


async def test_a_node_that_did_not_fall_asleep_by_itself_stays_off(
    client: TestClient, quick: None
) -> None:
    """Put to sleep by hand, or gone for a reason nobody knows: the turn waits until it is back."""
    w = await World(client, {"One": KEY}).build("One")
    w.gateway.sleep()
    w.gateway.by_itself = False
    w.turn(0)
    await w.rest()
    assert w.gateway.woken == [] and len(w.sorter._waiting) == 1
    w.gateway.asleep, w.gateway.loaded = {}, {"big-model-q4": "node-nvidia"}
    w.sorter.kick()  # it is back
    await w.rest()
    assert await w.places() == {0: ("filed", "Backup S")}
