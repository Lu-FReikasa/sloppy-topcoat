"""The hand-over of the live voice to the text agent (#253), against fakes."""

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest

from topcoat_hub import voice_agent
from topcoat_hub.voice import wav
from topcoat_hub.voice_agent import Handoff, agent_reason, card_of, wav_seconds
from topcoat_hub.voice_dialogue import LiveDialogue


@pytest.mark.parametrize(
    "said",
    [
        "Was steht im Projekt Umzug?",
        "wie viele Nodes laufen gerade",
        "search the wiki for backups",
        "Was steht im Handbuch über Sheets?",
        "Topcoat, erinnere mich morgen an den Termin",
        "Topcoat wie spät ist es",
        "Setz bei Hold the Line den Kapo auf 2",
        "Transpose Hold the Line down one semitone",
        "Und jetzt Kapo drei",
        "Kannst du in meinen Notizen nachsehen, was ich zum Server geschrieben habe?",
    ],
)
def test_what_needs_knowledge_or_a_tool_goes_to_the_agent(said: str) -> None:
    assert agent_reason(said) is not None


@pytest.mark.parametrize(
    "said",
    [
        "",
        "wie geht's dir?",
        "erzähl mir einen Witz",
        "Ich bin müde.",
        "Das Projekt war toll.",
        "Der Kapo ist kaputt.",
    ],
)
def test_small_talk_stays_with_the_speech_model(said: str) -> None:
    assert agent_reason(said) is None


def test_only_a_card_with_buttons_is_named_and_advice_alone_is_not() -> None:
    advice = {"report": {"proposal": {"text": "Neu starten", "advice_only": True}}}
    assert card_of(advice) is None
    # a change saved under the person's scope (D150) waits for no click
    decided = {"proposals_for": "t1", "proposals_decided": True}
    assert card_of({"report": decided}) is None
    assert card_of({"report": {**decided, "changes_for": "t1"}}) is not None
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


def test_a_prepared_order_is_named_as_a_card_too() -> None:
    sp = Speaker()
    answer = stream(("delta", "Ich habe einen Auftrag vorbereitet."), ("order", ""), ("done", {}))
    out = asyncio.run(Handoff(answer, sp.speak, sp.play, "de").run("schick das an die Buchhaltung"))
    assert "Klick" in sp.played[-1][0] and out["card"] is True


# --- long answers go on in the background (D127, the maintainer's note of 2026-12-04) -----------


LONG = "Drei Nodes laufen. Einer ist voll. Die Platte hat noch zwei Prozent. Mehr steht im Chat."


def test_a_quick_answer_stays_in_the_foreground_under_the_bound() -> None:
    sp = Speaker()
    answer = stream(("delta", "Zwei Nodes laufen."), ("done", {}))
    h = Handoff(answer, sp.speak, sp.play, "de", background_after=5.0)
    out = asyncio.run(h.run("wie viele Nodes laufen"))
    assert [t for t, _ in sp.played] == ["Zwei Nodes laufen."]
    assert "background" not in out and h.later is None


def test_an_answer_without_a_first_sentence_in_time_goes_on_and_is_announced() -> None:
    sp = Speaker()
    answer = stream(("delta", LONG), ("done", {"content": LONG}), pause=0.3)
    h = Handoff(answer, sp.speak, sp.play, "de", background_after=0.05)

    async def go() -> tuple[dict[str, Any], bool, dict[str, Any] | None]:
        out = await h.run("prüf die Nodes")
        free = not h.muted()  # the speech model has the floor again while the answer runs
        assert h.later is not None
        return out, free, await h.later

    moved, free, done = asyncio.run(go())
    assert moved["background"] == "moved" and moved["first_word_ms"] is None and free
    # said once that it reports back; later: that it is there, its first sentences, the chat
    assert [t for t, _ in sp.played] == [
        voice_agent.BACKGROUND["de"],
        voice_agent.READY["de"],
        "Drei Nodes laufen.",
        "Einer ist voll.",
        voice_agent.DETAILS["de"],
    ]
    assert done is not None and done["background"] == "done"
    assert isinstance(done["first_word_ms"], int) and not h.muted()


def test_a_late_answer_after_the_dialogue_ended_is_told_another_way() -> None:
    sp = Speaker()
    told: list[tuple[str, dict[str, Any]]] = []

    async def tell(asked: str, out: dict[str, Any]) -> None:
        told.append((asked, out))

    report = {"report": {"proposals_for": "t1", "proposal": {"text": "die Platte aufräumen"}}}
    answer = stream(
        ("run", 7), ("report", report), ("delta", LONG), ("done", {"content": LONG}), pause=0.3
    )
    h = Handoff(
        answer, sp.speak, sp.play, "en", background_after=0.05, live=lambda: False, told=tell
    )

    async def go() -> dict[str, Any] | None:
        await h.run("check the nodes")
        assert h.later is not None
        return await h.later

    assert asyncio.run(go()) is None
    assert [t for t, _ in sp.played] == [voice_agent.BACKGROUND["en"]]  # nothing spoken late
    [(asked, out)] = told
    assert asked == "check the nodes" and out["content"] == LONG and out["card"] is True
    assert out["message_id"] == 7


def test_a_sentence_voiced_while_the_answer_moves_is_not_played_out_of_order() -> None:
    """The first sentence is being voiced when the bound passes: it is not played after the line
    that the answer went on (the announcement starts from the beginning anyway)."""
    voicing = asyncio.Event()

    class Slow(Speaker):
        async def speak(self, text: str) -> bytes:
            if text == "Drei Nodes laufen.":
                voicing.set()
                await asyncio.sleep(0.2)
            return await super().speak(text)

    sp = Slow()
    answer = stream(("delta", "Drei Nodes laufen. Einer"), ("done", {"content": LONG}))
    h = Handoff(answer, sp.speak, sp.play, "de", background_after=0.1)

    async def go() -> None:
        await h.run("prüf die Nodes")
        assert h.later is not None
        await h.later

    asyncio.run(go())
    played = [t for t, _ in sp.played]
    assert played[0] == voice_agent.BACKGROUND["de"] and played.count("Drei Nodes laufen.") == 1
    assert played[1] == voice_agent.READY["de"]


def test_a_late_answer_waits_until_the_one_that_plays_now_is_done() -> None:
    sp = Speaker()
    floor = voice_agent.Floor()
    slow = stream(("delta", "Spät. "), ("done", {"content": "Spät."}), pause=0.2)
    quick = stream(("delta", "Eins. Zwei. Drei."), ("done", {"content": "Eins. Zwei. Drei."}))
    first = Handoff(slow, sp.speak, sp.play, "de", background_after=0.05, floor=floor)

    async def go() -> None:
        await first.run("prüf das Log")
        second = Handoff(quick, sp.speak, sp.play, "de", floor=floor)
        assert first.later is not None
        await asyncio.gather(second.run("was steht im Projekt"), first.later)

    asyncio.run(go())
    played = [t for t, _ in sp.played]
    ready = played.index(voice_agent.READY["de"])
    # the late one never cuts into the sentences of the answer that holds the floor
    assert played[1:4] == ["Eins.", "Zwei.", "Drei."] and ready == 4


def test_a_late_answer_the_client_could_not_hear_is_left_in_the_inbox() -> None:
    """The socket closes before the dialogue has ended (the node still has to stop it): the
    announcement fails although ``live()`` still says yes, and the answer must not be lost."""
    told: list[str] = []

    class Gone(Speaker):
        async def play(self, audio: bytes, text: str, seq: int) -> None:
            if text == voice_agent.READY["de"]:
                raise RuntimeError("the socket is closed")
            await super().play(audio, text, seq)

    async def tell(asked: str, out: dict[str, Any]) -> None:
        told.append(out["content"])

    sp = Gone()
    answer = stream(("delta", LONG), ("done", {"content": LONG}), pause=0.2)
    h = Handoff(answer, sp.speak, sp.play, "de", background_after=0.05, told=tell)

    async def go() -> dict[str, Any] | None:
        await h.run("prüf die Nodes")
        assert h.later is not None
        return await h.later

    assert asyncio.run(go()) is None
    assert told == [LONG] and not h.muted()


def test_a_late_answer_whose_dialogue_ended_while_it_waited_for_the_floor_is_not_spoken() -> None:
    sp = Speaker()
    floor = voice_agent.Floor()
    told: list[str] = []
    live = [True]

    async def tell(asked: str, out: dict[str, Any]) -> None:
        told.append(asked)

    slow = stream(("delta", "Spät. "), ("done", {"content": "Spät."}), pause=0.1)
    first = Handoff(
        slow,
        sp.speak,
        sp.play,
        "de",
        background_after=0.05,
        floor=floor,
        live=lambda: live[0],
        told=tell,
    )

    async def go() -> None:
        await first.run("prüf das Log")
        assert first.later is not None
        async with floor.lock:  # another answer holds the floor ...
            await asyncio.sleep(0.2)  # ... while the late one is ready and waits
            live[0] = False  # and the dialogue ends meanwhile
        await first.later

    asyncio.run(go())
    assert [t for t, _ in sp.played] == [voice_agent.BACKGROUND["de"]]
    assert told == ["prüf das Log"]


# --- diagnostics (D127 "One conversation" V4, #438) ---------------------------------------------


def test_the_reason_names_the_rule_never_the_persons_word() -> None:
    from topcoat_hub.voice_agent import agent_reason

    assert agent_reason("Topcoat, wie spät ist es") == "wake"
    assert agent_reason("Was steht im Projekt Umzug?") == "rule:projekt"
    assert agent_reason("Was steht in der Projektplanung?") == "rule:projekt"
    assert agent_reason("kannst du das schnell nachschauen?") == "rule:nachschau"
    assert agent_reason("wie geht's dir?") is None and agent_reason("") is None


def test_an_utterance_the_agent_answers_reports_its_first_word_and_what_haru_lost() -> None:
    events: list[dict[str, Any]] = []
    yielding = [False]

    async def nothing(*_: Any) -> None:
        return None

    async def transcribe(pcm: bytes, rate: int, language: str) -> str:
        return "Topcoat, was steht im Projekt Umzug?"

    async def agent(text: str, ended_at: float) -> dict[str, Any]:
        return {"first_word_ms": 900, "filler": True}

    async def diag(event: dict[str, Any]) -> None:
        events.append(event)

    d = LiveDialogue(
        None, "stream-1234", 16000, "de", uuid.uuid4(), False, nothing, nothing, nothing,  # type: ignore[arg-type]
        transcribe, agent=agent, muted=lambda: yielding[0], diag=diag,
    )  # fmt: skip

    async def go() -> None:
        await d._frame({"seq": 0, "text": "Hm", "pcm": ""})
        yielding[0] = True
        await d._frame({"seq": 1, "text": "Also", "pcm": ""})
        await d._frame({"seq": 2, "text": "ja", "pcm": ""})
        await d._read(1, 1200, 0, b"\x00\x00", time.monotonic())

    asyncio.run(go())
    [event] = events
    assert event == {
        "event": "utterance",
        "dialogue": "stream-1",
        "n": 1,
        "speech_ms": 1200,
        "route": "agent",
        "reason": "wake",
        "whisper_ms": event["whisper_ms"],
        "words": 6,
        "first_word_ms": 900,
        "filler": True,
        "background": None,
        "error": None,
        "held_ms": 0,
        "haru_passed": 1,
        "haru_dropped": 2,
    }


def test_an_utterance_whisper_could_not_read_is_reported_as_such() -> None:
    events: list[dict[str, Any]] = []

    async def nothing(*_: Any) -> None:
        return None

    async def broken(pcm: bytes, rate: int, language: str) -> str:
        raise RuntimeError("node_offline")

    async def diag(event: dict[str, Any]) -> None:
        events.append(event)

    d = LiveDialogue(
        None, "s", 16000, "de", None, False, nothing, nothing, nothing, broken,  # type: ignore[arg-type]
        diag=diag,
    )  # fmt: skip
    asyncio.run(d._read(3, 500, 0, b"\x00\x00", time.monotonic()))
    assert events[0]["route"] == "none" and events[0]["reason"] == "no_transcript"
    assert events[0]["n"] == 3


def test_a_log_line_of_the_diagnostics_stays_one_line_of_pairs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO", logger="topcoat_hub.voice_dialogue")

    async def nothing(*_: Any) -> None:
        return None

    async def transcribe(pcm: bytes, rate: int, language: str) -> str:
        return "Kannst du mal schauen nach dem Log?"

    async def agent(text: str, ended_at: float) -> dict[str, Any]:
        return {"first_word_ms": None, "filler": False, "error": "the answer\nfailed"}

    d = LiveDialogue(
        None, "s", 16000, "de", uuid.uuid4(), False, nothing, nothing, nothing,  # type: ignore[arg-type]
        transcribe, agent=agent,
    )  # fmt: skip
    asyncio.run(d._read(1, 900, 0, b"\x00\x00", time.monotonic()))
    lines = [r.getMessage() for r in caplog.records]
    [line] = [m for m in lines if "voice dialogue utterance" in m]
    assert "\n" not in line
    assert "reason='rule:schau nach'" in line and "error='the answer\\nfailed'" in line
    assert "Log" not in line.replace("voice dialogue", "")


# --- one voice (D127 "One conversation" V1, #438) -----------------------------------------------


def test_the_agents_answers_are_spoken_on_the_dialogues_own_node_when_it_can() -> None:
    from types import SimpleNamespace

    from topcoat_hub.voice import SPEAK, VoiceService

    other, own = uuid.uuid4(), uuid.uuid4()

    class Tools:
        async def usable_tools(self, caller: Any) -> list[dict[str, str]]:
            return [
                {"capability": SPEAK, "node_id": str(other)},  # listed first
                {"capability": SPEAK, "node_id": str(own)},
                {"capability": "voice.dialogue", "node_id": str(own)},
            ]

    service = VoiceService(None, Tools())  # type: ignore[arg-type]

    async def none_closed(_caller: Any) -> set[uuid.UUID]:
        return set()  # node ownership (D157) is test_node_access.py's

    service._closed = none_closed  # type: ignore[method-assign]
    caller = SimpleNamespace(user_id=uuid.uuid4())

    async def go() -> list[uuid.UUID | None]:
        return [
            await service._node(caller, SPEAK, prefer=own),  # type: ignore[arg-type]
            await service._node(caller, SPEAK),  # type: ignore[arg-type]
            await service._node(caller, SPEAK, prefer=uuid.uuid4()),  # type: ignore[arg-type]
        ]

    assert asyncio.run(go()) == [own, other, other]
