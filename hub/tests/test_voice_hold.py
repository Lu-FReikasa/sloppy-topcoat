"""One answer per utterance (D127 "One conversation" V2, #438): Haru's frames wait for the route of
the person's utterance, against fakes. Real audio is UNVERIFIED on real hardware."""

import asyncio
import base64
import json
import struct
import time
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.test_voice import agent_messages, live_messages, opened, voice_node
from topcoat_hub.voice import wav
from topcoat_hub.voice_agent import Floor, Handoff
from topcoat_hub.voice_cascade import heard_back
from topcoat_hub.voice_dialogue import LiveDialogue, Segmenter

RATE = 16000
LOUD = struct.pack("<h", 3000) * (RATE * 4 // 10)  # 400 ms of speech
SHORT_QUIET = b"\x00\x00" * (RATE // 10)  # 100 ms: the person pauses
QUIET = b"\x00\x00" * (RATE * 8 // 10)  # 800 ms: the utterance is over (pause 700 ms)


def frame(seq: int, text: str = "", loud: bool = True) -> dict[str, Any]:
    pcm = (struct.pack("<h", 4000) if loud else b"\x00\x00") * 3200
    return {"seq": seq, "text": text, "pcm": base64.b64encode(pcm).decode()}


class Session:
    async def send(self, msg: dict[str, Any]) -> None:
        return None


class Talk:
    """A dialogue with the hold on, a transcript and an agent, all fakes."""

    def __init__(self, said: str, hold_ms: int = 2000, agent: bool = True) -> None:
        self.heard: list[str] = []  # the texts of Haru's frames the client got
        self.asked: list[str] = []  # what the agent was asked
        self.events: list[dict[str, Any]] = []
        self.said = said
        self.gate = asyncio.Event()
        self.gate.set()

        async def on_frame(seq: int, pcm: bytes, text: str, rate: int) -> None:
            self.heard.append(text or "_")

        async def nothing(*_: Any) -> None:
            return None

        async def transcribe(pcm: bytes, rate: int, language: str) -> str:
            await self.gate.wait()
            return self.said

        async def answer(text: str, ended_at: float) -> dict[str, Any]:
            self.asked.append(text)
            return {"first_word_ms": 700, "filler": False}

        async def diag(event: dict[str, Any]) -> None:
            self.events.append(event)

        self.d = LiveDialogue(
            Session(), "s", RATE, "de", uuid.uuid4(), False, on_frame, nothing, nothing,  # type: ignore[arg-type]
            transcribe, agent=answer if agent else None, diag=diag, hold_ms=hold_ms,
        )  # fmt: skip
        self.d.segmenter = Segmenter(RATE, 700)

    def utterances(self) -> list[dict[str, Any]]:
        return [e for e in self.events if e["event"] == "utterance"]

    async def settle(self) -> None:
        for _ in range(5):
            await asyncio.sleep(0.01)
        if self.d._tasks:
            await asyncio.gather(*self.d._tasks)


def test_haru_is_not_heard_answering_what_the_agent_takes() -> None:
    t = Talk("Topcoat, welche Nodes laufen gerade?")

    async def go() -> None:
        await t.d._frame(frame(0, "Mhm"))  # a backchannel while the person speaks: passes
        await t.d.audio(LOUD)
        await t.d.audio(SHORT_QUIET)  # the person pauses: Haru answers at once
        await t.d._frame(frame(1, "Hallo, "))
        await t.d._frame(frame(2, "mir geht's gut."))
        await t.d.audio(QUIET)  # the utterance ends, is read and goes to the agent
        await t.settle()

    asyncio.run(go())
    assert t.heard == ["Mhm"] and t.asked == ["Topcoat, welche Nodes laufen gerade?"]
    [u] = t.utterances()
    assert u["route"] == "agent" and u["reason"] == "wake" and u["held_ms"] >= 0
    assert u["haru_dropped"] == 2 and "Hallo" not in t.d.said


def test_haru_keeps_an_utterance_that_stays_its_own_and_gets_back_in_step() -> None:
    t = Talk("Wie geht es dir?")

    async def go() -> None:
        await t.d.audio(LOUD)
        await t.d.audio(SHORT_QUIET)
        await t.d._frame(frame(0, "", loud=False))  # silent frames of the backlog are skipped
        await t.d._frame(frame(1, "Gut, "))
        await t.d._frame(frame(2, "", loud=False))
        await t.d._frame(frame(3, "danke."))
        assert t.heard == []  # held while the route is open
        await t.d.audio(QUIET)
        await t.settle()
        assert t.heard == ["Gut, ", "danke."]
        # two frames behind: the next two silent ones are skipped, then it is in step
        for seq in (4, 5, 6):
            await t.d._frame(frame(seq, "", loud=False))
        await t.d._frame(frame(7, "Und dir?"))

    asyncio.run(go())
    assert t.heard == ["Gut, ", "danke.", "_", "Und dir?"] and t.asked == []
    [u] = t.utterances()
    assert u["route"] == "haru" and u["reason"] == "small_talk"
    assert t.d.skipped_silent == 4


def test_an_utterance_whose_route_came_too_late_stays_harus() -> None:
    t = Talk("Was steht im Projekt Umzug?", hold_ms=50)
    t.gate.clear()  # whisper is slow

    async def go() -> None:
        await t.d.audio(LOUD)
        await t.d.audio(SHORT_QUIET)
        await t.d._frame(frame(0, "Das "))
        await t.d.audio(QUIET)
        await asyncio.sleep(0.1)  # the hold times out: Haru is heard
        assert t.heard == ["Das "]
        await t.d._frame(frame(1, "weiß ich nicht."))
        t.gate.set()
        await t.settle()

    asyncio.run(go())
    assert t.heard == ["Das ", "weiß ich nicht."]
    assert t.asked == []  # never a second answer to what Haru already answered
    [u] = t.utterances()
    assert u["route"] == "haru" and u["reason"] == "timeout"


def test_without_an_agent_turn_nothing_is_held() -> None:
    t = Talk("Topcoat, wie spät ist es?", agent=False)

    async def go() -> None:
        await t.d.audio(LOUD)
        await t.d.audio(SHORT_QUIET)
        await t.d._frame(frame(0, "Hallo"))
        assert t.heard == ["Hallo"]
        await t.d.audio(QUIET)
        await t.settle()

    asyncio.run(go())
    assert t.utterances()[0]["held_ms"] == 0


def test_the_person_speaking_again_keeps_the_hold_until_the_whole_turn_is_routed() -> None:
    t = Talk("Wie geht es dir?")

    async def go() -> None:
        await t.d.audio(LOUD)
        await t.d.audio(SHORT_QUIET)
        await t.d._frame(frame(0, "Ja?"))
        await t.d.audio(LOUD)  # goes on speaking
        await t.d._frame(frame(1, "Mhm"))
        assert t.heard == []
        await t.d.audio(QUIET)
        await t.settle()

    asyncio.run(go())
    assert t.heard == ["Ja?", "Mhm"]


def test_a_route_that_meets_the_time_out_at_the_gate_never_gives_two_answers() -> None:
    """The hold times out while a frame is being passed on (the gate is busy) and whisper ends
    just then: whichever wins the gate, the utterance gets one answer, not Haru's and the
    agent's."""
    t = Talk("Topcoat, was steht im Projekt Umzug?", hold_ms=50)
    t.gate.clear()  # whisper is slow

    async def go() -> None:
        await t.d.audio(LOUD)
        await t.d.audio(SHORT_QUIET)
        await t.d._frame(frame(0, "Das "))  # held
        await t.d.audio(QUIET)  # the utterance is cut and read
        await t.d._gate.acquire()  # a frame is being passed on to a slow client
        await asyncio.sleep(0.1)  # the hold times out and waits for the gate
        t.gate.set()  # whisper is done: the route waits for the gate too
        for _ in range(5):
            await asyncio.sleep(0)
        t.d._gate.release()
        await t.settle()

    asyncio.run(go())
    assert not (t.heard and t.asked), (t.heard, t.asked)


def test_a_pause_in_mid_sentence_does_not_eat_the_hold_of_the_utterance() -> None:
    """Any quiet chunk starts the hold; when the person goes on speaking, the time the route has
    counts again from the next pause, so a long sentence is not given to Haru by a time-out."""
    t = Talk("Topcoat, was steht im Projekt Umzug?", hold_ms=300)

    async def go() -> None:
        await t.d.audio(LOUD)
        await t.d.audio(SHORT_QUIET)  # a short pause in mid-sentence: the hold starts
        await t.d._frame(frame(0, "Ja?"))
        await asyncio.sleep(0.2)
        await t.d.audio(LOUD)  # goes on speaking
        await t.d.audio(SHORT_QUIET)  # the clock starts anew here
        await asyncio.sleep(0.2)  # past the first pause's 300 ms, inside the second's
        assert t.heard == []
        await t.d.audio(QUIET)  # the utterance ends and goes to the agent in time
        await t.settle()

    asyncio.run(go())
    assert t.heard == [] and t.asked == ["Topcoat, was steht im Projekt Umzug?"]
    [u] = t.utterances()
    assert u["route"] == "agent" and u["haru_dropped"] == 1


# --- a transcript and what the agent's voice was saying ------------------------------------------

# "Capo drei wäre auch möglich." plays from 10 to 12, "Welcher Capo, 3 oder vier?" from 12 to 14
PLAYED = [(10.0, 12.0, "Capo drei wäre auch möglich."), (12.0, 14.0, "Welcher Capo, 3 oder vier?")]


@pytest.mark.parametrize(
    ("text", "began", "ended"),
    [
        ("Capo drei", 10.2, 11.5),
        ("Kapo 3", 10.2, 11.5),  # as a transcript may write it
        ("kapo drei", 9.8, 11.2),  # the quiet before it belongs to the utterance
        ("Kapo 3 wäre auch möglich", 10.0, 12.9),
        ("möglich welcher kapo drei oder 4", 11.5, 14.9),  # over two sentences
        ("oder 4", 13.5, 14.8),  # the last words, up to the end
        ("Welcher Capo, drei oder vier", 14.2, 15.9),  # the client plays a little later
        ("oder vier", 10.1, 14.8),  # all that was read of both sentences
        ("Capo 3", 8.0, 12.8),  # a noise before it
    ],
)
def test_what_the_agents_voice_said_is_not_the_person(
    text: str, began: float, ended: float
) -> None:
    assert heard_back(text, began, ended, PLAYED)


@pytest.mark.parametrize(
    ("text", "began", "ended"),
    [
        ("Capo 5", 10.2, 11.5),
        ("Nein, vier", 12.5, 14.0),
        ("Stopp, mach lieber Capo fünf", 11.0, 13.0),
        ("Topcoat, welche Nodes laufen?", 11.0, 13.0),
        ("Vier", 14.3, 15.5),  # the answer to the question
        ("Kapo 3", 14.3, 15.5),
        ("Ja", 14.2, 15.2),
        ("Capo drei", 5.0, 6.3),  # before the voice said anything, read later
        ("Capo drei", 8.7, 10.3),  # the voice began in the pause after it
        ("Setz Capo drei, möglich wäre das", 7.0, 9.9),
        ("Capo drei wäre auch möglich", 20.0, 22.0),  # long after it
    ],
)
def test_the_persons_words_stay_theirs(text: str, began: float, ended: float) -> None:
    assert not heard_back(text, began, ended, PLAYED)
    assert not heard_back(text, began, ended, [])


def test_a_long_answer_is_compared_from_its_first_sentence_on() -> None:
    """Its sentences are sent much faster than they play."""
    sent: list[str] = []

    async def answer(_said: str) -> Any:
        yield "done", {"content": " ".join(f"Das Lied Nummer {n} ist fertig." for n in range(200))}

    async def speak(_text: str) -> bytes:
        return wav(b"\x00\x00" * RATE, RATE)

    async def play(_audio: bytes, text: str, _seq: int) -> None:
        sent.append(text)

    floor = Floor()
    began = time.monotonic()
    asyncio.run(Handoff(answer, speak, play, "de", floor=floor).run("Welche Lieder?"))
    assert len(sent) == 200
    assert heard_back("Lied Nummer 3", began + 3.2, began + 4.9, floor.played)


def test_an_answer_plays_after_the_frames_of_the_model_the_client_still_has(
    client: TestClient, connect: Any
) -> None:
    voice = client.app.state.voice  # type: ignore[attr-defined]

    async def answer(user: Any, conv: Any, said: str) -> Any:
        yield "done", {"content": "Wäre Capo drei recht?"}

    voice.answer = answer
    node = voice_node(client, connect, transcript="Topcoat, änder den Capo", dialogue=True)
    second = base64.b64encode(wav(b"\x00\x00" * 8000, 8000)).decode()
    node.capability_answers["voice.speak"] = {"audio_base64": second, "format": "wav"}
    node.dialogue_texts = ["Hm. "] * 20
    node.FRAME_PCM = b"\x10\x00" * 3200  # 133 ms at 24 kHz, as the model sends them
    conv = client.post("/api/conversations", headers=AUTH, json={}).json()

    def utterance(ws: Any) -> dict[str, Any]:
        ws.send_bytes(LOUD)
        ws.send_bytes(QUIET)
        while True:
            last = agent_messages(ws, "diag")[-1]
            if last["event"] == "utterance":
                return last

    with opened(client) as ws:
        ws.receive_json()
        live = {"type": "live", "id": "l1", "language": "de", "conversation_id": conv["id"]}
        ws.send_text(json.dumps(live))
        live_messages(ws, "live_ready")
        for _ in range(20):  # 20 frames of 133 ms at once: the answer plays after them
            ws.send_bytes(b"\x00\x00" * 160)
        for _ in range(20):
            live_messages(ws, "live_audio")
        assert utterance(ws)["route"] == "agent"
        time.sleep(3.6)  # what is sent at once below lasts 1.2 s, all of it under the answer
        node.capability_answers["voice.transcribe"] = {"text": "Kapo 3", "language": "de"}
        assert utterance(ws)["reason"] == "echo"
        ws.send_text(json.dumps({"type": "live_end", "id": "l1"}))
        agent_messages(ws, "live_ended")


def test_the_agents_own_words_ask_the_agent_nothing_and_the_person_still_does(
    client: TestClient, connect: Any
) -> None:
    voice = client.app.state.voice  # type: ignore[attr-defined]
    asked: list[str] = []

    async def answer(user: Any, conv: Any, said: str) -> Any:
        asked.append(said)
        yield "done", {"content": "Wäre Capo drei recht?"}

    voice.answer = answer
    node = voice_node(client, connect, transcript="Topcoat, änder den Capo", dialogue=True)
    # the sentence plays for 20 s; the model says something with every piece it hears
    long = base64.b64encode(wav(b"\x00\x00" * 8000 * 20, 8000)).decode()
    node.capability_answers["voice.speak"] = {"audio_base64": long, "format": "wav"}
    node.dialogue_texts = ["Hm. "] * 20
    conv = client.post("/api/conversations", headers=AUTH, json={}).json()
    got: list[dict[str, Any]] = []

    def says(ws: Any, text: str) -> dict[str, Any]:
        node.capability_answers["voice.transcribe"] = {"text": text, "language": "de"}
        ws.send_bytes(LOUD)
        ws.send_bytes(QUIET)
        while True:
            got.extend(agent_messages(ws, "diag"))
            if got[-1]["event"] == "utterance":
                return got[-1]

    with opened(client) as ws:
        ws.receive_json()
        live = {"type": "live", "id": "l1", "language": "de", "conversation_id": conv["id"]}
        ws.send_text(json.dumps(live))
        live_messages(ws, "live_ready")
        assert says(ws, "Topcoat, änder den Capo")["route"] == "agent"
        got.clear()
        time.sleep(1.4)  # what is sent at once below lasts 1.3 s, all of it under the answer
        heard = says(ws, "Kapo 3")
        assert (heard["route"], heard["reason"]) == ("none", "echo")
        # the model yields until the answer was played
        assert heard["haru_passed"] == 0 and heard["haru_dropped"] > 0
        assert not [m for m in got if m["type"] in ("live_audio", "said")]
        assert says(ws, "und jetzt Kapo 5")["route"] == "agent"
        ws.send_text(json.dumps({"type": "live_end", "id": "l1"}))
        agent_messages(ws, "live_ended")
    assert asked == ["Topcoat, änder den Capo", "und jetzt Kapo 5"]
