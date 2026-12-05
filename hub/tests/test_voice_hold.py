"""One answer per utterance (D127 "One conversation" V2, #438): Haru's frames wait for the route of
the person's utterance, against fakes. Real audio is UNVERIFIED on real hardware."""

import asyncio
import base64
import struct
import uuid
from typing import Any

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
