"""The transcript of the live dialogue per turn (D127 "One conversation" V3, #438), against fakes:
a turn is everything one side says until the other has a real utterance."""

import asyncio
import uuid
from typing import Any

import pytest

from topcoat_hub.voice_dialogue import LiveDialogue, Segmenter, artefact


class Talk:
    def __init__(self, *heard: str, agent: bool = False) -> None:
        self.lines: list[tuple[str, str]] = []  # (role, text) as written into the conversation
        self.asked: list[str] = []
        self.events: list[dict[str, Any]] = []
        self.heard = list(heard)  # what whisper reads, one per utterance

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
            transcribe, agent=answer if agent else None, diag=diag,
        )  # fmt: skip
        self.d.segmenter = Segmenter(16000)

    async def haru(self, *pieces: str) -> None:
        for i, piece in enumerate(pieces):
            await self.d._frame({"seq": i, "text": piece, "pcm": ""})

    async def person(self) -> None:
        """The person ends an utterance (what whisper reads is the next of ``heard``)."""
        self.d._utterance(b"\x00\x00")
        await asyncio.gather(*self.d._tasks)
        for _ in range(3):
            await asyncio.sleep(0)
        await asyncio.gather(*self.d._side)


def test_each_side_is_one_message_per_turn_not_per_pause() -> None:
    t = Talk("Gut.", "und dir?")

    async def go() -> None:
        await t.haru("Hallo, ", "wie geht ", "es dir?")
        await t.person()
        await t.person()  # a second cut while nobody answered: the same turn
        await t.haru("Mir ", "geht es ", "prima.")
        await t.d._finish()

    asyncio.run(go())
    assert t.lines == [
        ("assistant", "Hallo, wie geht es dir?"),
        ("user", "Gut. und dir?"),
        ("assistant", "Mir geht es prima."),
    ]


def test_a_reaction_of_a_word_or_two_is_no_turn() -> None:
    t = Talk("Ich war heute im Garten.", "Da war es schön.")

    async def go() -> None:
        await t.person()
        await t.haru("Mhm.")  # a reaction between the person's cuts: counted, not written
        await t.person()
        await t.haru("Das klingt ", "schön!")
        await t.d._finish()

    asyncio.run(go())
    assert t.lines == [
        ("user", "Ich war heute im Garten. Da war es schön."),
        ("assistant", "Das klingt schön!"),
    ]
    assert t.events[-1]["event"] == "end" and t.events[-1]["fragments"] == 1


def test_a_cut_still_being_read_keeps_the_persons_turn_together() -> None:
    """Whisper is slower than the talk: Haru's words after a cut that is not read yet answer that
    cut, not the one before, so a reaction before it is still no turn of its own."""
    t = Talk("Ich war heute im Garten.", "Da war es schön.")

    async def go() -> None:
        reading = asyncio.Event()
        read = t.d.transcribe

        async def slow(pcm: bytes, rate: int, language: str) -> str:
            await reading.wait()
            return await read(pcm, rate, language)  # type: ignore[misc]

        t.d.transcribe = slow
        t.d._utterance(b"\x00\x00")
        await t.haru("Mhm, ")
        t.d._utterance(b"\x00\x00")
        await t.haru("das klingt ", "schön.")
        reading.set()
        await asyncio.gather(*t.d._tasks)
        for _ in range(3):
            await asyncio.sleep(0)
        await asyncio.gather(*t.d._side)
        await t.d._finish()

    asyncio.run(go())
    assert t.lines == [
        ("user", "Ich war heute im Garten. Da war es schön."),
        ("assistant", "das klingt schön."),
    ]


def test_noise_whisper_wrote_is_not_the_persons_turn() -> None:
    t = Talk("Untertitel im Auftrag des ZDF, 2020", "?", "Wie spät ist es?")

    async def go() -> None:
        await t.haru("Ich bin ", "da, sag ", "einfach was.")
        await t.person()
        await t.person()
        await t.person()
        await t.d._finish()

    asyncio.run(go())
    assert t.lines == [
        ("assistant", "Ich bin da, sag einfach was."),
        ("user", "Wie spät ist es?"),
    ]
    reasons = [e["reason"] for e in t.events if e["event"] == "utterance"]
    assert reasons == ["artefact", "artefact", "small_talk"]


def test_the_agent_hears_the_whole_question_the_person_said_in_pieces() -> None:
    t = Talk("Kannst du mal", "im Projekt Umzug nachsehen?", agent=True)

    async def go() -> None:
        await t.person()
        await t.person()
        await t.d._finish()

    asyncio.run(go())
    assert t.asked == ["Kannst du mal im Projekt Umzug nachsehen?"]
    assert t.lines == []  # the chat turn of the agent stores the person's message itself


@pytest.mark.parametrize(
    ("text", "noise"),
    [
        ("?", True),
        ("...", True),
        ("Untertitelung des ZDF für funk, 2017", True),
        ("Vielen Dank fürs Zuschauen!", True),
        ("Thanks for watching.", True),
        ("[Musik]", True),
        ("*Lachen*", True),
        ("Vielen Dank, das hilft mir.", False),
        ("Ja.", False),
    ],
)
def test_what_whisper_writes_for_noise_is_known(text: str, noise: bool) -> None:
    assert artefact(text) is noise
