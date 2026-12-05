"""Which utterance of the live voice goes to the agent (D127, #253), with the cases of the live
test of 2026-12-05: a request in mid-sentence, a spoken "yes, do it" to the request before, and
the start of a sentence that must not get lost. Against fakes."""

import asyncio
import struct
import uuid
from typing import Any

import pytest

from topcoat_hub.voice_agent import agent_reason, is_confirmation
from topcoat_hub.voice_dialogue import LiveDialogue, Segmenter


@pytest.mark.parametrize(
    ("said", "reason"),
    [
        # shaped like the live test, where all four went to Haru
        ("Hallo, wie läuft's?", None),
        ("rausfinden, was die Nodes gerade machen.", "rule:node"),  # its start was lost
        ("Ok, mach das gerne.", None),  # judged alone it asks for nothing (see the yes below)
        ("Wieso bist du denn so müde?", None),
        # a request in mid-sentence or after a filler
        ("Kannst du mal rausfinden, was die Nodes gerade machen?", "rule:node"),
        ("Ich möchte wissen, wie es den Nodes geht", "rule:node"),
        ("Clipper, kannst du mal in meine Notizen schauen", "rule:notiz"),
        ("und wie viele Nodes laufen gerade", "rule:node"),
        ("ok, zeig mal die Logs von heute", "rule:log"),
        ("I want to know if the server is up", "rule:server"),
        # telling is not asking
        ("Ich hab heute einen Bericht geschrieben.", None),
        ("Der Server im Keller ist laut.", None),
        ("I wrote a long report today.", None),
        ("So mache ich das immer mit dem Server.", None),
        ("Ja, sag ich doch, der Server war aus.", None),
        ("Das musst du wissen, mein Server ist alt.", None),
        ("Ich bin erfahren mit Servern.", None),
        ("Ich würde gern mal wissen, ob der Server läuft", "rule:server"),
        ("Was ich fragen wollte, wie laufen die Server", "rule:server"),
        # the second live test of 2026-12-05: all three went to Haru
        ("Kannst du mir sagen, welche Container gerade laufen?", "rule:container"),
        ("hat der Verwaltungsagent schon geantwortet.", "rule:verwaltung"),
        ("Hast du Zugriff auf das Internet?", "rule:internet"),
        ("Was kannst du mir über mich sagen?", "rule:über mich"),
        ("Ist der Docker-Container von Plex abgestürzt", "rule:docker"),
        # telling stays telling, also with the new words
        ("Ist das ein Nein?", None),
        ("Der Container im Keller ist voll.", None),
        ("Ich habe heute im Internet gelesen, dass es regnet.", None),
    ],
)
def test_a_request_counts_wherever_it_stands_in_the_sentence(said: str, reason: str | None) -> None:
    assert agent_reason(said) == reason


@pytest.mark.parametrize(
    "said", ["Ok, mach das gerne.", "ja, tu das", "Ja bitte!", "yes please, go ahead", "Gerne."]
)
def test_a_spoken_yes_to_go_ahead(said: str) -> None:
    assert is_confirmation(said)


@pytest.mark.parametrize(
    "said",
    ["", "Das", "Ja, aber erst morgen und nicht so laut", "Nein, lass mal.", "ja, der Server",
     "Ja, ich war heute im Garten."],
)  # fmt: skip
def test_a_yes_with_more_in_it_is_no_go_ahead(said: str) -> None:
    assert not is_confirmation(said)


class Talk:
    """A dialogue with fakes: what whisper reads per utterance, what the agent was asked."""

    def __init__(self, *heard: str) -> None:
        self.lines: list[tuple[str, str]] = []
        self.asked: list[str] = []
        self.events: list[dict[str, Any]] = []
        self.heard = list(heard)

        async def nothing(*_: Any) -> None:
            return None

        async def write(role: str, text: str) -> None:
            self.lines.append((role, text))

        async def transcribe(pcm: bytes, rate: int, language: str) -> str:
            return self.heard.pop(0)

        async def answer(text: str, ended_at: float) -> dict[str, Any]:
            self.asked.append(text)
            return {}

        async def diag(event: dict[str, Any]) -> None:
            self.events.append(event)

        self.d = LiveDialogue(
            None, "s", 16000, "de", uuid.uuid4(), False, nothing, nothing, write,  # type: ignore[arg-type]
            transcribe, agent=answer, diag=diag,
        )  # fmt: skip
        self.d.segmenter = Segmenter(16000)

    async def haru(self, *pieces: str) -> None:
        for i, piece in enumerate(pieces):
            await self.d._frame({"seq": i, "text": piece, "pcm": ""})

    async def person(self) -> None:
        self.d._utterance(b"\x00\x00")
        await asyncio.gather(*self.d._tasks)
        for _ in range(3):
            await asyncio.sleep(0)
        await asyncio.gather(*self.d._side)

    def routes(self) -> list[tuple[str, str]]:
        return [(e["route"], e["reason"]) for e in self.events if e["event"] == "utterance"]


def test_a_yes_hands_the_request_before_to_the_agent() -> None:
    t = Talk("Die Server laufen heute komisch.", "Ok, mach das gerne.")

    async def go() -> None:
        await t.person()  # names the servers, asks for nothing: Haru's
        await t.haru("Soll ich ", "mal nach den ", "Servern schauen?")
        await t.person()  # the yes: the agent gets what it means

    asyncio.run(go())
    assert t.routes() == [("haru", "small_talk"), ("agent", "confirm:server")]
    assert t.asked == ["Die Server laufen heute komisch. Ok, mach das gerne."]


def test_a_yes_with_nothing_for_the_agent_before_stays_with_haru() -> None:
    t = Talk("Ich bin müde.", "Ja, bitte.", "Der Server ist laut.", "Wie war dein Tag?", "Ja.")

    async def go() -> None:
        for _ in range(5):
            await t.person()

    asyncio.run(go())
    assert t.asked == []  # a yes only counts right after the request (not after other words)
    assert [r for _, r in t.routes()] == ["small_talk"] * 5


def test_a_yes_after_a_request_whose_route_came_late_hands_it_over() -> None:
    t = Talk("Kannst du nachsehen, wie die Server laufen?", "Ja, mach das.")

    async def go() -> None:
        t.d._timed_out.add(1)  # Haru answered the request already: the hold timed out
        await t.person()
        await t.person()

    asyncio.run(go())
    assert t.routes() == [("haru", "timeout"), ("agent", "confirm:nachseh")]
    assert t.asked == ["Kannst du nachsehen, wie die Server laufen? Ja, mach das."]


def test_a_request_routed_to_the_agent_is_not_handed_over_again_by_a_yes() -> None:
    t = Talk("Kannst du nachsehen, wie die Server laufen?", "Ja, bitte.")

    async def go() -> None:
        await t.person()
        await t.person()

    asyncio.run(go())
    assert t.asked == ["Kannst du nachsehen, wie die Server laufen?"]
    assert t.routes()[1] == ("haru", "small_talk")


RATE = 16000


def loud(ms: int) -> bytes:
    return struct.pack("<h", 3000) * (RATE * ms // 1000)


def soft(ms: int) -> bytes:
    return struct.pack("<h", 200) * (RATE * ms // 1000)  # under SILENCE_LEVEL


def quiet(ms: int) -> bytes:
    return b"\x00\x00" * (RATE * ms // 1000)


def test_a_short_start_and_a_pause_to_think_begin_the_next_utterance() -> None:
    seg = Segmenter(RATE, 700)
    assert seg.feed(loud(250)) is None  # "Kannst du mal …": too short to be an utterance alone
    assert seg.feed(quiet(900)) is None  # a pause to think
    assert seg.feed(quiet(1000)) is None
    assert seg.feed(loud(1800)) is None  # "… rausfinden, was die Nodes machen"
    done = seg.feed(quiet(800))
    assert done is not None and done.startswith(loud(250))
    assert seg.last_speech_ms == pytest.approx(2050) and seg.last_carried_ms == pytest.approx(250)
    assert seg.lost == 0


def test_a_cough_long_before_the_next_sentence_is_dropped() -> None:
    seg = Segmenter(RATE, 700)
    seg.feed(loud(100))
    seg.feed(quiet(900))
    for _ in range(3):
        seg.feed(quiet(1000))  # longer than CARRY_MS: nothing followed the cough
    seg.feed(loud(1000))
    done = seg.feed(quiet(800))
    assert done is not None and not done.startswith(loud(100))
    assert seg.last_carried_ms == 0 and seg.lost == 1


def test_a_soft_first_sound_before_the_speech_is_kept() -> None:
    seg = Segmenter(RATE, 700)
    seg.feed(quiet(1000))
    seg.feed(soft(200))  # the soft "K" of "Kannst", under the level
    seg.feed(loud(1000))
    done = seg.feed(quiet(800))
    assert done is not None and done.startswith(quiet(100) + soft(200) + loud(1000))
