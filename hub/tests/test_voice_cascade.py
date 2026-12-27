"""The live voice with one mind (D127, route ``cascade``), against fakes."""

import asyncio
import base64
import json
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.fakenode import msg, online_node
from tests.policy_helpers import use_model_everywhere
from tests.test_voice import AUTH, LOUD, QUIET, eventually, opened, voice_node
from tests.test_wake import FakeWake
from tests.users import make_user
from topcoat_hub import voice_cascade
from topcoat_hub.api import node as node_api
from topcoat_hub.chat_store import ChatStore
from topcoat_hub.models import Conversation
from topcoat_hub.secretary import OrderStore
from topcoat_hub.voice import wav
from topcoat_hub.voice_agent import DETAILS, FILLER, READY, Floor, Handoff
from topcoat_hub.voice_cascade import (
    CascadeDialogue,
    backchannel,
    echo_of,
    note,
    part_of,
    small_talk,
    wants_quiet,
)

RATE = 16000


@pytest.mark.parametrize("said", ["Stopp.", "Halt!", "ok, stop bitte", "Sei still", "das reicht"])
def test_a_person_can_ask_for_silence(said: str) -> None:
    assert wants_quiet(said)


@pytest.mark.parametrize(
    "said", ["Stopp den Dienst nginx", "Halt mir einen Platz frei", "Reicht der Speicher?"]
)
def test_a_request_that_begins_like_it_is_no_wish_for_silence(said: str) -> None:
    assert not wants_quiet(said)


def test_small_talk_is_only_greetings_and_thanks_never_a_yes() -> None:
    assert all(
        small_talk(s)
        for s in (
            "Guten Morgen",
            "Bis morgen",
            "Wie geht's?",
            "Hallo!",
            "Hallo, wie geht es dir heute?",
            "Vielen Dank",
            "good morning",
        )
    )
    for said in (
        "Ja bitte.",
        "ja",
        "Hallo, wie spät ist es?",
        "danke, und was steht morgen an",
        "Und morgen?",
        "Und heute Abend?",
        "Geht es?",
        "",
    ):
        assert not small_talk(said)


def test_an_echo_is_what_the_voice_just_said_and_two_words_prove_nothing() -> None:
    spoken = ["Im Projekt Umzug stehen drei Aufgaben.", "Die erste ist das Packen."]
    assert echo_of("Projekt Umzug stehen drei Aufgaben die", spoken)
    assert not echo_of("Und was ist die zweite Aufgabe davon?", spoken)
    assert not echo_of("drei Aufgaben", spoken)
    assert backchannel("mhm") and backchannel("Ja, genau.") and not backchannel("ja mach das")


@pytest.mark.parametrize(
    ("line", "heard"),
    [
        ("Vier Aufgaben sind offen.", "4 Aufgaben"),
        ("Der Kapo sitzt im zweiten Bund.", "Der Capo"),
        ("Es sind zwei Dateien mehr.", "2 Dateien mehr"),
        ("There are 3 files left.", "three files left"),
        ("It is two semitones up.", "2 semitone up"),
        ("Das sind zwei Halbtöne höher.", "2 Halbton höher"),
    ],
)
def test_a_number_and_its_word_are_the_same_when_heard_back(line: str, heard: str) -> None:
    assert echo_of(heard, [line]) or part_of(heard, line)
    assert not part_of("5 Aufgaben", line) and not echo_of("5 andere Dateien", [line])


def test_the_note_says_how_much_was_heard_only_after_a_cut() -> None:
    assert "unterbrochen" not in note("de")
    assert "„Es ist drei.“" in note("de", "Es ist drei.")
    assert "nothing" in note("fr", "")


class Talk:
    """A cascade whose ears, agent and loudspeaker are fakes."""

    def __init__(self, answers: dict[str, Any], seconds: float = 0.4, **kw: Any) -> None:
        self.answers = answers
        self.seconds = seconds
        self.kw = kw
        self.heard_next: list[str] = []
        self.asked: list[tuple[str, str | None]] = []
        self.said: list[str] = []
        self.played: list[str] = []
        self.actions: list[str] = []
        self.stopped: list[int] = []
        self.routes: list[str] = []
        self.outs: list[dict[str, Any]] = []
        self.floor = Floor()
        self.dialogue = CascadeDialogue(
            RATE, "de", self.read, self.make, self.floor, self.on_said, self.playback,
            self.on_answer, self.stop, lambda h: None, pause_ms=200, diag=self.diag,
        )  # fmt: skip

    async def read(self, pcm: bytes, rate: int, language: str) -> str:
        return self.heard_next.pop(0)

    def make(self, heard: str | None) -> Handoff:
        async def answer(said: str) -> AsyncIterator[tuple[str, Any]]:
            self.asked.append((said, heard))
            for step in self.answers[said]:
                if isinstance(step, float):
                    await asyncio.sleep(step)
                else:
                    yield step

        return Handoff(answer, self.speak, self.play, "de", floor=self.floor, **self.kw)

    async def speak(self, text: str) -> bytes:
        return wav(b"\x00\x00" * int(RATE * self.seconds), RATE)

    async def play(self, audio: bytes, text: str, seq: int) -> None:
        self.played.append(text)

    async def on_said(self, who: str, text: str) -> None:
        self.said.append(text)

    async def playback(self, action: str) -> None:
        self.actions.append(action)

    async def on_answer(self, out: dict[str, Any]) -> None:
        self.outs.append(out)

    async def stop(self, message_id: int) -> None:
        self.stopped.append(message_id)

    async def diag(self, event: dict[str, Any]) -> None:
        if event["event"] == "utterance":
            self.routes.append(event["route"])

    async def person(self, text: str, ms: int = 300) -> None:
        """The person says ``text`` for ``ms`` and pauses."""
        before = len(self.routes)
        self.heard_next.append(text)
        for _ in range(ms // 100):
            await self.dialogue.audio(b"\x00\x40" * (RATE // 10))
        for _ in range(4):
            await self.dialogue.audio(b"\x00\x00" * (RATE // 10))
        await until(lambda: len(self.routes) > before)


async def until(there: Callable[[], bool], seconds: float = 5.0) -> None:
    end = time.monotonic() + seconds
    while not there():
        assert time.monotonic() < end, "it never came"
        await asyncio.sleep(0.005)


def run(talk: Talk, script: Callable[[], Awaitable[None]]) -> None:
    async def go() -> None:
        await talk.dialogue.begin()
        try:
            await script()
        finally:
            await talk.dialogue.cancel()

    asyncio.run(go())


def said_whole(*sentences: str) -> list[Any]:
    text = " ".join(sentences)
    return [("run", 7), ("delta", text), ("done", {"content": text})]


def test_nothing_is_said_until_the_person_asks_and_then_the_agent_answers() -> None:
    talk = Talk({"Wie spät ist es?": said_whole("Es ist drei.")})

    async def script() -> None:
        for _ in range(10):
            await talk.dialogue.audio(b"\x00\x00" * (RATE // 10))
        await asyncio.sleep(0.05)
        assert talk.played == []  # Haru filled this silence
        await talk.person("Wie spät ist es?")
        await until(lambda: bool(talk.outs))

    run(talk, script)
    assert talk.said == ["Wie spät ist es?"] and talk.played == ["Es ist drei."]
    assert talk.routes == ["agent"] and talk.actions == ["stop"]  # only the end stops the player


def test_words_of_the_person_stop_the_answer_and_the_next_turn_knows_what_was_heard() -> None:
    long = [("run", 7), ("delta", "Erstens das hier. Zweitens dies. Und dann"), 30.0]
    talk = Talk({"Erzähl mir alles": long, "Nein, nur das Erste": said_whole("Gut.")}, seconds=0.3)

    async def script() -> None:
        await talk.person("Erzähl mir alles")
        await until(lambda: len(talk.played) == 2)
        await asyncio.sleep(0.2)  # the first sentence is over half heard, the second not begun
        await talk.person("Nein, nur das Erste", ms=600)
        await until(lambda: "Gut." in talk.played)

    run(talk, script)
    assert talk.stopped == [7]
    assert talk.actions[:2] == ["pause", "stop"]
    assert talk.asked[1] == ("Nein, nur das Erste", "Erstens das hier.")


def test_what_the_person_says_is_answered_although_the_old_answer_cannot_be_stopped() -> None:
    long = [("run", 7), ("delta", "Erstens das hier. Und dann"), 30.0]
    talk = Talk({"Erzähl mir alles": long, "Nein, nur das Erste": said_whole("Gut.")}, seconds=0.3)

    async def broken(message_id: int) -> None:
        talk.stopped.append(message_id)
        raise RuntimeError("no database")

    talk.dialogue.stop_answer = broken

    async def script() -> None:
        await talk.person("Erzähl mir alles")
        await until(lambda: len(talk.played) == 1)
        await talk.person("Nein, nur das Erste", ms=600)
        await until(lambda: "Gut." in talk.played)

    run(talk, script)
    assert talk.stopped == [7] and talk.routes == ["agent", "agent"]


def test_an_echo_and_a_hum_let_the_voice_go_on_and_two_echoes_end_the_pausing() -> None:
    line = "Im Projekt Umzug stehen heute drei Aufgaben."
    talk = Talk({"Was steht an?": said_whole(line)}, seconds=30.0)

    async def script() -> None:
        await talk.person("Was steht an?")
        await until(lambda: bool(talk.outs))
        await talk.person("mhm", ms=600)
        await talk.person("Umzug stehen heute drei Aufgaben", ms=600)
        await talk.person("Projekt Umzug stehen heute drei", ms=600)
        assert talk.actions == ["pause", "resume"] * 3
        await talk.person("stehen heute drei Aufgaben", ms=600)
        assert talk.actions == ["pause", "resume"] * 3  # the loudspeaker is in the room

    run(talk, script)
    assert talk.routes == ["agent", "backchannel", "echo", "echo", "echo"]
    assert talk.said == ["Was steht an?"] and talk.stopped == []


def test_an_echo_that_the_pause_cut_short_is_not_the_person() -> None:
    line = "Drei Aufgaben sind noch offen, die erste ist das Packen."
    talk = Talk(
        {"Was steht an?": said_whole(line), "Und danach?": said_whole("Gut.")}, seconds=30.0
    )

    async def script() -> None:
        await talk.person("Was steht an?")
        await until(lambda: bool(talk.outs))
        await talk.person("3 Aufgaben", ms=600)  # what the held player let through
        assert talk.actions == ["pause", "resume"] and talk.stopped == []
        await talk.person("Und danach?", ms=600)
        await until(lambda: len(talk.outs) == 2)

    run(talk, script)
    assert talk.routes == ["agent", "echo", "agent"]
    assert talk.said == ["Was steht an?", "Und danach?"]


def test_the_last_words_of_a_sentence_are_compared_until_it_ends() -> None:
    line = "Es sind noch vier Aufgaben."
    talk = Talk({"Wie viele?": said_whole(line)})

    async def script() -> None:
        await talk.person("Wie viele?")
        await until(lambda: bool(talk.outs))
        end = talk.floor.until
        assert talk.dialogue._route("4 Aufgaben", end - 0.3, end + 1.0) == "echo"
        assert talk.dialogue._route("5 Aufgaben", end - 0.3, end + 1.0) == "agent"
        assert talk.dialogue._route("4 Aufgaben", end + 0.1, end + 1.0) == "agent"

    run(talk, script)


def test_a_few_words_are_compared_with_every_sentence_that_played_meanwhile() -> None:
    lines = ["Das Lied steht in G-Dur.", "Es hat vier Strophen.", "Möglich wäre Capo drei."]
    talk = Talk({"Welcher Capo?": said_whole(*lines)}, seconds=10.0)

    async def script() -> None:
        await talk.person("Welcher Capo?")
        await until(lambda: bool(talk.outs))
        began = talk.floor.until - 30.0
        route = talk.dialogue._route
        assert route("Capo 3", began, began + 28.0) == "echo"
        assert route("4 Strophen", began, began + 28.0) == "echo"
        assert route("Capo 5", began, began + 28.0) == "agent"
        assert route("Capo 3", began, began + 15.0) == "agent"  # not said yet
        assert route("Capo 3", began + 21.0, began + 23.0) == "echo"
        assert route("4 Strophen", began + 21.0, began + 23.0) == "agent"  # said before
        # a player that is held says nothing more
        talk.dialogue._paused_at = began + 5.0
        assert route("Capo 3", began + 4.0, began + 28.0) == "agent"
        talk.dialogue._paused_at = None

    run(talk, script)


def test_sentences_that_a_stop_cut_off_are_not_compared() -> None:
    lines = ["Das Lied steht in G-Dur.", "Es hat vier Strophen.", "Möglich wäre Capo drei."]
    talk = Talk({"Welcher Capo?": said_whole(*lines)}, seconds=1.0)

    async def script() -> None:
        await talk.person("Welcher Capo?")
        await until(lambda: bool(talk.outs))
        talk.dialogue.echoes = 2  # the player is not held
        began = talk.floor.until - 3.0
        await asyncio.sleep(0.5)
        await talk.dialogue._interrupt()
        assert talk.dialogue._route("G-Dur", began, began + 4.0) == "echo"
        # these would have played by now
        assert talk.dialogue._route("Capo 3", began, began + 4.0) == "agent"
        assert talk.dialogue._route("4 Strophen", began, began + 4.0) == "agent"

    run(talk, script)


def test_an_utterance_over_two_answers_is_compared_with_both() -> None:
    line = "Es sind noch vier Aufgaben."
    talk = Talk({"Wie viele?": said_whole(line)}, seconds=10.0)

    async def script() -> None:
        await talk.person("Wie viele?")
        await until(lambda: bool(talk.outs))
        first = talk.floor.until  # its end; what is announced plays right after it
        talk.dialogue.announce("Möglich wäre auch Capo drei.")
        await until(lambda: len(talk.played) == 3)
        route = talk.dialogue._route
        assert route("Capo 3", first - 5.0, first + 15.0) == "echo"
        assert route("4 Aufgaben", first - 5.0, first + 15.0) == "echo"
        assert route("Aufgaben möglich wäre auch Capo 3", first - 5.0, first + 15.0) == "echo"
        assert route("Capo 3", first - 5.0, first + 5.0) == "agent"  # not said yet
        assert route("Setz bitte den Capo auf 5", first - 5.0, first + 15.0) == "agent"
        assert route("Stopp", first - 5.0, first + 15.0) == "quiet"
        assert route("ja", first - 5.0, first + 15.0) == "backchannel"
        assert route("Ja bitte", first - 5.0, first + 15.0) == "agent"

    run(talk, script)


def test_an_answer_that_still_plays_is_compared_whatever_else_waits() -> None:
    talk = Talk({"Wie viele?": said_whole("Es sind noch vier Aufgaben.")}, seconds=10.0)

    async def script() -> None:
        await talk.person("Wie viele?")
        await until(lambda: bool(talk.outs))
        began = talk.floor.until - 5.0
        for n in range(6):
            talk.dialogue.announce(f"Bericht {n} liegt bereit.")
        assert talk.dialogue._route("4 Aufgaben", began, began + 2.0) == "echo"

    run(talk, script)


def test_stop_only_silences_and_asks_nobody() -> None:
    talk = Talk({"Was steht an?": said_whole("Drei Dinge.")}, seconds=30.0)

    async def script() -> None:
        await talk.person("Was steht an?")
        await until(lambda: bool(talk.outs))
        await talk.person("Stopp.")

    run(talk, script)
    assert talk.routes == ["agent", "quiet"] and talk.said == ["Was steht an?"]
    assert "stop" in talk.actions


def test_a_yes_to_a_question_of_the_voice_is_an_answer_and_a_hum_in_silence_is_not() -> None:
    talk = Talk(
        {"Prüf das": said_whole("Soll ich es genauer ansehen?"), "Ja.": said_whole("Mache ich.")},
        seconds=0.2,
    )

    async def script() -> None:
        await talk.person("Prüf das")
        await until(lambda: bool(talk.outs))
        await talk.person("Ja.")  # a little early, into the end of the question
        await until(lambda: len(talk.outs) == 2)
        await asyncio.sleep(0.3)
        await talk.person("mhm")

    run(talk, script)
    assert talk.said == ["Prüf das", "Ja."] and talk.routes == ["agent", "agent", "backchannel"]


def test_an_utterance_nobody_can_read_costs_nothing() -> None:
    talk = Talk({"Hallo": said_whole("Hallo.")})

    async def broken(pcm: bytes, rate: int, language: str) -> str:
        talk.dialogue.transcribe = talk.read
        raise RuntimeError("the node is gone")

    async def script() -> None:
        talk.dialogue.transcribe = broken
        await talk.person("")
        talk.heard_next.clear()
        await talk.person("Hallo")
        await until(lambda: bool(talk.outs))

    run(talk, script)
    assert talk.routes == ["unread", "agent"] and talk.played == ["Hallo."]


def test_hanging_up_is_silence_and_the_answer_goes_on_in_the_chat() -> None:
    talk = Talk({"Erzähl": [("run", 7), ("delta", "Eins. Zwei. Und"), 30.0]})

    async def script() -> None:
        await talk.person("Erzähl")
        await until(lambda: len(talk.played) == 2)
        await talk.dialogue.hang_up()

    run(talk, script)
    assert talk.dialogue.ended.is_set() and talk.actions == ["stop"] and talk.stopped == []


def test_a_long_answer_is_spoken_in_part_and_points_to_the_chat() -> None:
    whole = said_whole("Eins ist da.", "Zwei ist da.", "Drei ist da.", "Vier ist da.")
    talk = Talk({"Alles": whole}, seconds=0.0, max_pieces=2)

    async def script() -> None:
        await talk.person("Alles")
        await until(lambda: bool(talk.outs))

    run(talk, script)
    assert talk.played == ["Eins ist da.", "Zwei ist da.", DETAILS["de"]]


def test_what_came_into_the_chat_is_announced_and_can_be_cut_off() -> None:
    talk = Talk({}, seconds=30.0)

    async def script() -> None:
        talk.dialogue.announce("Alle vier Nodes sind online.")
        await until(lambda: len(talk.played) == 2)
        await talk.person("Stopp.", ms=600)

    run(talk, script)
    assert talk.played == [READY["de"], "Alle vier Nodes sind online."]
    assert talk.routes == ["quiet"] and "stop" in talk.actions and talk.said == []


# --- over the socket ----------------------------------------------------------------------------


def messages_until(ws: Any, kind: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    while not out or out[-1]["type"] != kind:
        m = ws.receive_json()
        if m.get("bytes"):
            assert ws.receive_bytes()[:4] == b"RIFF"
        out.append(m)
    return out


@pytest.fixture
def cascade(client: TestClient) -> TestClient:
    client.app.state.settings.voice_route = "cascade"  # type: ignore[attr-defined]
    return client


def test_a_live_talk_needs_no_dialogue_node_and_the_agent_answers_every_utterance(
    cascade: TestClient, connect: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(voice_cascade, "FILLER_AFTER", 3600)
    model = online_node(cascade, connect, "node-a", loaded=["small"])
    use_model_everywhere(cascade, "small")
    # no word of it names data or a tool: the speech model would have answered this itself
    node = voice_node(cascade, connect, transcript="Was hältst du von Regen?")
    conv = cascade.post("/api/conversations", headers=AUTH, json={}).json()
    with opened(cascade) as ws:
        assert ws.receive_json()["dialogue"] is True
        live = {"type": "live", "id": "l1", "language": "de", "conversation_id": conv["id"]}
        ws.send_text(json.dumps(live))
        messages_until(ws, "live_ready")
        ws.send_bytes(LOUD)
        ws.send_bytes(QUIET)
        got = messages_until(ws, "agent_answer")
        assert [m["text"] for m in got if m["type"] == "said"] == ["Was hältst du von Regen?"]
        spoken = [m["text"] for m in got if m["type"] == "agent_audio"]
        assert spoken and FILLER["de"] not in spoken and "error" not in got[-1]
        ws.send_text(json.dumps({"type": "live_end", "id": "l1"}))
        end = messages_until(ws, "live_ended")
        assert {"type": "playback", "id": "l1", "action": "stop"} in end and "error" not in end[-1]
    assert not node.dialogues  # no speech model was opened
    full = cascade.get(f"/api/conversations/{conv['id']}", headers=AUTH).json()
    assert [m["content"] for m in full["messages"] if m["role"] == "user"] == [
        "Was hältst du von Regen?"  # the note for the model is not part of what the person said
    ]
    sent = [
        json.loads(base64.b64decode(r["body"]["body"]))["messages"] for r in model.proxy_requests
    ]
    assert any("gesprochenes Gespräch" in json.dumps(m, ensure_ascii=False) for m in sent)


@pytest.mark.parametrize("more", [{}, {"incognito": True}])
def test_without_a_chat_to_write_into_it_says_so(
    cascade: TestClient, connect: Any, more: dict[str, Any]
) -> None:
    voice_node(cascade, connect)
    with opened(cascade) as ws:
        ws.receive_json()
        ws.send_text(json.dumps({"type": "live", "id": "l1", **more}))
        assert messages_until(ws, "live_ended")[-1]["error"]["code"] == "needs_chat"


def test_an_answer_the_hub_writes_at_once_is_spoken_too(
    cascade: TestClient, connect: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A task handed on, a node woken: such an answer has no delta (live 2026-12-23: the voice
    said "one moment" and nothing more)."""
    monkeypatch.setattr(voice_cascade, "FILLER_AFTER", 3600)
    model = online_node(cascade, connect, "node-a", loaded=["small"])
    use_model_everywhere(cascade, "small")
    voice_node(cascade, connect, transcript="Weck node-a")
    conv = cascade.post("/api/conversations", headers=AUTH, json={}).json()
    with opened(cascade) as ws:
        ws.receive_json()
        live = {"type": "live", "id": "l1", "language": "de", "conversation_id": conv["id"]}
        ws.send_text(json.dumps(live))
        messages_until(ws, "live_ready")
        ws.send_bytes(LOUD)
        ws.send_bytes(QUIET)
        got = messages_until(ws, "agent_answer")
        assert any("node-a" in m["text"] for m in got if m["type"] == "agent_audio")
    assert not model.proxy_requests


def test_the_answer_of_an_employee_is_told_while_the_talk_goes_on(
    cascade: TestClient, connect: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(voice_cascade, "ORDERS_EVERY", 0.05)
    voice_node(cascade, connect)
    conv = cascade.post("/api/conversations", headers=AUTH, json={}).json()
    with opened(cascade) as ws:
        ws.receive_json()
        live = {"type": "live", "id": "l1", "language": "de", "conversation_id": conv["id"]}
        ws.send_text(json.dumps(live))
        messages_until(ws, "live_ready")

        async def report() -> None:
            async with cascade.app.state.sessionmaker() as db:  # type: ignore[attr-defined]
                owner = (await db.get(Conversation, uuid.UUID(conv["id"]))).user_id
                order = await OrderStore(db, owner).add(
                    conversation_id=uuid.UUID(conv["id"]),
                    target="admin",
                    message_id=None,  # type: ignore[arg-type]
                    topic="Nodes",
                    status="done",
                    report_when_done=True,
                )
                order.reported_at = datetime.now(UTC)
                await db.commit()
                chats = ChatStore(db, owner)
                await chats.add_message(uuid.UUID(conv["id"]), "assistant", "Alle sind online.")
                await db.commit()

        assert cascade.portal is not None
        cascade.portal.call(report)
        got = messages_until(ws, "agent_answer")
        assert [m["text"] for m in got if m["type"] == "agent_audio"] == [
            READY["de"],
            "Alle sind online.",
        ]
        assert got[-1]["background"] == "done"


def test_a_talk_wakes_the_sleeping_node_that_listens_and_speaks(
    cascade: TestClient, connect: Any
) -> None:
    cascade.app.state.settings.wake_timeout_seconds = 20  # type: ignore[attr-defined]
    cascade.app.state.wake = wake = FakeWake()  # type: ignore[attr-defined]
    first = voice_node(cascade, connect)
    inventory, node_id, key = first.inventory, first.node_id, first.pair_key  # type: ignore[attr-defined]
    first.close()
    conv = cascade.post("/api/conversations", headers=AUTH, json={}).json()

    def asleep() -> None:
        assert not cascade.get(f"/api/nodes/{node_id}", headers=AUTH).json()["connected"]

    eventually(asleep)
    with opened(cascade) as ws:
        ready = ws.receive_json()
        assert ready["dialogue"] is True and ready["transcribe"] is False
        assert wake.sent == []  # looking wakes nothing, talking does
        # the client asks the person first, so it hears which node a talk would wake
        assert cascade.get("/api/voice", headers=AUTH).json()["asleep"] == node_name(cascade)
        live = {"type": "live", "id": "l1", "language": "de", "conversation_id": conv["id"]}
        ws.send_text(json.dumps(live))

        def woken() -> None:
            assert wake.sent

        eventually(woken)
        packets = len(wake.sent)
        with opened(cascade) as other:  # a second tap while the node wakes: refused at once
            other.receive_json()
            other.send_text(json.dumps({**live, "id": "l2"}))
            assert messages_until(other, "live_ended")[-1]["error"]["code"] == "busy"
        assert len(wake.sent) == packets
        second = connect(node_id, key)
        second.inventory = inventory
        second.handshake()
        second.serve()
        assert "error" not in messages_until(ws, "live_ready")[-1]


def test_a_node_that_does_not_wake_ends_the_start_and_only_its_people_hear_its_name(
    cascade: TestClient, connect: Any, clean_db: str
) -> None:
    cascade.app.state.settings.wake_timeout_seconds = 1  # type: ignore[attr-defined]
    cascade.app.state.wake = wake = FakeWake()  # type: ignore[attr-defined]
    voice_node(cascade, connect).close()

    def asleep() -> None:
        assert cascade.get("/api/voice", headers=AUTH).json()["asleep"] == node_name(cascade)

    eventually(asleep)
    _, stranger = make_user(clean_db, "bob")  # may use no node: nothing to ask, nothing named
    status = cascade.get("/api/voice", headers=stranger).json()
    assert status["asleep"] is None and status["dialogue"] is False
    conv = cascade.post("/api/conversations", headers=AUTH, json={}).json()
    with opened(cascade) as ws:
        ws.receive_json()
        live = {"type": "live", "id": "l1", "language": "de", "conversation_id": conv["id"]}
        began = time.monotonic()
        ws.send_text(json.dumps(live))
        assert messages_until(ws, "live_ended")[-1]["error"]["code"] == "no_voice_node"
        assert wake.sent and time.monotonic() - began < 10


def node_name(client: TestClient) -> str:
    return str(client.get("/api/nodes", headers=AUTH).json()[0]["name"])


def test_a_node_that_says_it_sleeps_is_asleep_before_its_connection_breaks(
    cascade: TestClient, connect: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A frozen machine closes nothing (live 2026-12-23: "Live" pressed half a minute after
    node-nvidia fell asleep woke nobody, the hub still took it for connected)."""
    monkeypatch.setattr(node_api, "ASLEEP_AFTER", 0.05)
    cascade.app.state.settings.wake_timeout_seconds = 20  # type: ignore[attr-defined]
    cascade.app.state.wake = FakeWake()  # type: ignore[attr-defined]
    node = voice_node(cascade, connect)
    assert cascade.get("/api/voice", headers=AUTH).json()["asleep"] is None
    node.send(msg("event", {"kind": "sleeping", "data": {"reason": "idle"}}))

    def asleep() -> None:
        status = cascade.get("/api/voice", headers=AUTH).json()
        assert status["asleep"] == node_name(cascade) and status["dialogue"] is True

    eventually(asleep)


def test_a_node_whose_sleep_failed_stays(
    cascade: TestClient, connect: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(node_api, "ASLEEP_AFTER", 0.3)
    node = voice_node(cascade, connect)
    node.send(msg("event", {"kind": "sleeping", "data": {"reason": "idle"}}))
    node.send(msg("event", {"kind": "error", "data": {"message": "sleep failed: held"}}))
    time.sleep(0.6)
    assert cascade.get("/api/voice", headers=AUTH).json()["transcribe"] is True


def test_a_node_nobody_can_wake_offers_no_talk(cascade: TestClient, connect: Any) -> None:
    node = voice_node(cascade, connect)
    node.close()

    def gone() -> None:
        assert cascade.get("/api/voice", headers=AUTH).json()["dialogue"] is False

    eventually(gone)  # the tests switch waking on demand off
