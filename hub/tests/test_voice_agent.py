"""The hand-over of the live voice to the text agent (#253), against fakes."""

import asyncio
import time
from collections.abc import AsyncIterator
from typing import Any

import pytest

from topcoat_hub import voice_agent
from topcoat_hub.voice import wav
from topcoat_hub.voice_agent import Handoff, card_of, needs_agent, wav_seconds
from topcoat_hub.voice_dialogue import LiveDialogue


@pytest.mark.parametrize(
    "said",
    [
        "Was steht im Projekt Umzug?",
        "wie viele Nodes laufen gerade",
        "search the wiki for backups",
        "Topcoat, erinnere mich morgen an den Termin",
        "Topcoat wie spät ist es",
        "Kannst du in meinen Notizen nachsehen, was ich zum Server geschrieben habe?",
    ],
)
def test_what_needs_knowledge_or_a_tool_goes_to_the_agent(said: str) -> None:
    assert needs_agent(said)


@pytest.mark.parametrize(
    "said",
    ["", "wie geht's dir?", "erzähl mir einen Witz", "Ich bin müde.", "Das Projekt war toll."],
)
def test_small_talk_stays_with_the_speech_model(said: str) -> None:
    assert not needs_agent(said)


def test_only_a_card_with_buttons_is_named_and_advice_alone_is_not() -> None:
    advice = {"report": {"proposal": {"text": "Neu starten", "advice_only": True}}}
    assert card_of(advice) is None
    assert card_of({"report": {"proposals_for": "t1", "proposal": {"text": "Neu starten"}}}) == (
        "Neu starten"
    )
    assert card_of({"report": {"changes_for": "t1"}}) == ""
    assert card_of({"content": "hi"}) is None


def stream(*events: tuple[str, Any], pause: float = 0.0) -> Any:
    async def answer(_: str) -> AsyncIterator[tuple[str, Any]]:
        if pause:
            await asyncio.sleep(pause)
        for e in events:
            yield e

    return answer


class Speaker:
    def __init__(self, seconds: float = 0.0) -> None:
        self.seconds = seconds
        self.played: list[tuple[str, int]] = []

    async def speak(self, text: str) -> bytes:
        return wav(b"\x00\x00" * int(16000 * self.seconds), 16000)

    async def play(self, audio: bytes, text: str, seq: int) -> None:
        self.played.append((text, seq))


def test_the_answer_is_spoken_sentence_by_sentence_as_it_is_written() -> None:
    sp = Speaker()
    answer = stream(
        ("delta", "Im Projekt Umzug stehen drei Aufgaben. "),
        ("delta", "Die erste ist "),
        ("delta", "das Packen."),
        ("done", {"content": "Im Projekt Umzug stehen drei Aufgaben. Die erste ist das Packen."}),
    )
    h = Handoff(answer, sp.speak, sp.play, "de")
    out = asyncio.run(h.run("Was steht im Projekt Umzug?"))
    assert sp.played == [
        ("Im Projekt Umzug stehen drei Aufgaben.", 0),
        ("Die erste ist das Packen.", 1),
    ]
    assert out["filler"] is False and isinstance(out["first_word_ms"], int)
    assert "card" not in out and "error" not in out


def test_a_slow_answer_gets_a_filler_that_does_not_count_as_its_first_word(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(voice_agent, "FILLER_AFTER", 0.01)
    sp = Speaker()
    answer = stream(("delta", "Zwei Nodes laufen."), ("done", {}), pause=0.1)
    out = asyncio.run(Handoff(answer, sp.speak, sp.play, "de").run("wie viele Nodes laufen"))
    assert [t for t, _ in sp.played] == [voice_agent.FILLER["de"], "Zwei Nodes laufen."]
    assert out["filler"] is True and out["first_word_ms"] >= 100


def test_a_card_is_named_and_a_spoken_yes_is_said_not_to_count() -> None:
    sp = Speaker()
    report = {"report": {"proposals_for": "t1", "proposal": {"text": "die Datei umbenennen"}}}
    answer = stream(("report", report), ("delta", "Ich habe es vorbereitet."), ("done", {}))
    out = asyncio.run(Handoff(answer, sp.speak, sp.play, "de").run("mach das"))
    last = sp.played[-1][0]
    assert "die Datei umbenennen" in last and "Klick" in last
    assert out["card"] is True


def test_a_failed_answer_says_so_and_unmutes_after_it() -> None:
    sp = Speaker()
    h = Handoff(stream(("error", "no model")), sp.speak, sp.play, "en")
    out = asyncio.run(h.run("check the logs"))
    assert sp.played == [(voice_agent.FAILED["en"], 0)] and out["error"] == "no model"
    assert out["first_word_ms"] is None and not h.muted()


def test_the_speech_model_yields_until_the_answer_has_played() -> None:
    sp = Speaker(seconds=0.5)
    h = Handoff(stream(("delta", "Eins."), ("done", {})), sp.speak, sp.play, "de")
    before = time.monotonic()
    asyncio.run(h.run("Was steht im Projekt?"))
    assert h.muted()
    assert h.mute_until == pytest.approx(before + 0.5, abs=0.2)
    assert wav_seconds(wav(b"\x00\x00" * 8000, 16000)) == pytest.approx(0.5)


def test_frames_of_the_speech_model_are_dropped_while_it_yields() -> None:
    heard: list[str] = []
    yielding = [True]

    async def on_frame(seq: int, pcm: bytes, text: str, rate: int) -> None:
        heard.append(text)

    async def nothing(*_: Any) -> None:
        return None

    d = LiveDialogue(
        None, "s", 16000, "de", None, False, on_frame, nothing, nothing, None,  # type: ignore[arg-type]
        muted=lambda: yielding[0],
    )  # fmt: skip

    async def go() -> None:
        await d._frame({"seq": 0, "text": "ich weiß nicht", "pcm": ""})
        yielding[0] = False
        await d._frame({"seq": 1, "text": "Gern.", "pcm": ""})

    asyncio.run(go())
    assert heard == ["Gern."] and d.said == ["Gern."] and d.dropped == 1


def test_the_speech_model_takes_over_again_when_the_answer_breaks_off() -> None:
    """An answer that raises (a database error, a socket that went away while a sentence was
    sent) must not leave the speech model muted for the rest of the dialogue."""

    async def broken(_: str) -> AsyncIterator[tuple[str, Any]]:
        yield "delta", "Eins. "
        raise RuntimeError("lost")

    sp = Speaker()
    h = Handoff(broken, sp.speak, sp.play, "de")
    with pytest.raises(RuntimeError):
        asyncio.run(h.run("Was steht im Projekt?"))
    assert not h.muted()

    async def gone(audio: bytes, text: str, seq: int) -> None:
        raise ConnectionError("socket closed")

    h = Handoff(stream(("delta", "Eins. Zwei."), ("done", {})), sp.speak, gone, "de")
    with pytest.raises(ConnectionError):
        asyncio.run(h.run("Was steht im Projekt?"))
    assert not h.muted()


def test_a_prepared_hand_over_is_named_as_a_card_too() -> None:
    sp = Speaker()
    answer = stream(
        ("delta", "Ich habe eine Übergabe vorbereitet."), ("handover", ""), ("done", {})
    )
    out = asyncio.run(Handoff(answer, sp.speak, sp.play, "de").run("schick das an die Buchhaltung"))
    assert "Klick" in sp.played[-1][0] and out["card"] is True
