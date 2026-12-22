"""The marks of a checked answer leave its text and are listed under it (origin_marks.py)."""

import time
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from topcoat_hub import origin_marks, unchecked_advice, voice
from topcoat_hub.answer_guard import unbacked_advice
from topcoat_hub.chat_engine.common import message_view
from topcoat_hub.models import Message
from topcoat_hub.origin_marks import CheckedFilter, source

SOURCES = {
    "E1": source("docker.ps", "node-amd"),
    "E2": source("knowledge.read", "knowledge", {"path": "services/plex.md"}, "doc"),
    "E3": source("web.fetch", "node-amd", {"url": "https://example.org/a"}, "web"),
    "E4": source("kb.lookup", "topcoat", {"name": "backup"}),
    "E7": source("logs.search", "node-nvidia"),
}


def streamed(written: str, size: int = 1) -> str:
    f = CheckedFilter(SOURCES)
    out = "".join(f.feed(written[i : i + size]) for i in range(0, len(written), size)) + f.flush()
    assert f.written == written
    return out


@pytest.mark.parametrize(
    ("written", "shown"),
    [
        ("Plex läuft [live E1, E2].", "Plex läuft."),
        ("Plex läuft [live] (E1).", "Plex läuft."),
        ("Plex läuft [live](E1).", "Plex läuft."),
        ("Plex läuft **[Live: E1]**, sagt [doc] die Seite.", "Plex läuft, sagt die Seite."),
        ("- [live] **web** läuft [E1\u2013E3]\n- alt [assumption]", "- **web** läuft\n- alt"),
        (f"Alles läuft [live {', '.join(f'E{i}' for i in range(1, 15))}].", "Alles läuft."),
        ("Die Tonart ist Am.\n\n[Basis: E1, E2]", "Die Tonart ist Am.\n\n"),
        ("Steht dort [doc: services/plex.md].", "Steht dort."),
        ("Siehe [web https://example.org/a].", "Siehe."),
        ("Der Dienst (siehe E1) läuft [E1].", "Der Dienst läuft."),
        # what holds or joins marks only goes with them, and an emphasis stays one
        ("Plex läuft (E1), (E2).", "Plex läuft."),
        ("Plex läuft [live E1], [doc] und [web].", "Plex läuft."),
        ("Plex läuft ([live E1], [doc]).", "Plex läuft."),
        ("Plex läuft [live (E1)] und Jellyfin (live E1) auch.", "Plex läuft und Jellyfin auch."),
        ("- **[live] (E1) Plex** läuft", "- **Plex** läuft"),
        ("**Plex**[live] läuft", "**Plex** läuft"),
        # the words of an assumption are its statement
        ("Ursache [assumption: der RAM ist defekt].", "Ursache (der RAM ist defekt)."),
        ("Alt [assumption, not verified].", "Alt (not verified)."),
        ("[E7/9]Dust und (E7/9)", "[E7/9]Dust und (E7/9)"),
        # no marks: chords, links, table cells, brackets and code of the answer itself
        ("[E7]Dust in the [Am]wind", "[E7]Dust in the [Am]wind"),
        ("der Akkord (E9) und Feld (E12)", "der Akkord (E9) und Feld (E12)"),
        ("siehe [E1](https://hub.example.lan)", "siehe [E1](https://hub.example.lan)"),
        ("die [doc](https://hub.example.lan/x) dazu", "die [doc](https://hub.example.lan/x) dazu"),
        ("ein [live server] (exakt) und [docs]", "ein [live server] (exakt) und [docs]"),
        ("offen [live", "offen [live"),
        # a page of the knowledge base shown as it is keeps its marks
        (
            "Seite [doc]:\n```\nverified: [live]\n```\nok [live]",
            "Seite:\n```\nverified: [live]\n```\nok",
        ),
        ("Die Marke `[live]` heißt geprüft [doc].", "Die Marke `[live]` heißt geprüft."),
        ("ein ` allein\nläuft [live]", "ein ` allein\nläuft"),
    ],
)
def test_the_marks_leave_the_answer_however_it_streams(written: str, shown: str) -> None:
    for size in (1, 2, 3, 7, 1000):
        assert streamed(written, size) == shown, size
    assert origin_marks.strip(written, SOURCES) == shown


def test_ordinary_text_is_not_held_back() -> None:
    f = CheckedFilter(SOURCES)
    assert f.feed("Der Dienst (seit gestern abend") == "Der Dienst (seit gestern abend"
    assert f.feed(" aktiv") == " aktiv"


def test_a_model_that_repeats_its_marks_does_not_block_the_hub() -> None:
    for piece in ("[live] ", "(E1), ", " ", "[live, "):
        f = CheckedFilter(SOURCES)
        start = time.monotonic()
        for _ in range(4000):
            f.feed(piece)
        assert time.monotonic() - start < 10, piece


def test_a_model_that_judges_the_answer_sees_what_was_assumed() -> None:
    found = [{"from": "assumption", "items": ["Die Platte ist alt."], "more": 0}]
    assert origin_marks.assumed_line({"origins": found}).endswith(
        "not checked: Die Platte ist alt."
    )
    assert origin_marks.assumed_line(None) == origin_marks.assumed_line({"origins": []}) == ""


def test_a_long_answer_is_filtered_quickly() -> None:
    for piece in ("[live ", "(E1 ", "[E1, ", "* _ ", "[live, live ", "` ", "**[live]", " \t"):
        text = piece * (40_000 // len(piece))
        start = time.monotonic()
        origin_marks.origins(text, origin_marks.strip(text, SOURCES), SOURCES)
        assert time.monotonic() - start < 5, piece


def under(written: str, shown: str | None = None) -> dict[str, list[str]]:
    text = origin_marks.strip(written, SOURCES) if shown is None else shown
    return {o["from"]: o["items"] for o in origin_marks.origins(written, text, SOURCES)}


def test_the_list_names_what_the_answer_cites() -> None:
    assert under("Plex läuft [live E1]. Backup nachts [doc E2]. Neu ist 2.0 (E3).") == {
        "live": ["docker.ps @ node-amd"],
        "doc": ["services/plex.md"],
        "web": ["https://example.org/a"],
    }
    # the hub knows where a result came from, whatever the model calls it
    assert under("Nachts um drei [live E4].") == {"doc": ["backup"]}
    # a mark that names no result stands for all of its kind; a page it names itself is taken over
    assert under("Alles läuft [live].") == {
        "live": ["docker.ps @ node-amd", "logs.search @ node-nvidia"]
    }
    assert under("So steht es da [doc: x.md].") == {"doc": ["x.md"]}
    assert under("Nur Allgemeinwissen.") == {}
    assert origin_marks.origins("Alt [doc].", "Alt.", {}) == [
        {"from": "doc", "items": [], "more": 0}
    ]


def test_a_long_list_is_counted_not_shown() -> None:
    many = {f"E{i}": source("docker.logs", f"node-{i}") for i in range(1, 13)}
    [live] = origin_marks.origins("Alles läuft [live].", "Alles läuft.", many)
    assert len(live["items"]) == 8 and live["more"] == 4


@pytest.mark.parametrize(
    ("written", "sentence"),
    [
        ("Plex läuft [live]. Die Platte ist alt [assumption]. Ende.", "Die Platte ist alt."),
        ("Plex läuft. Die Platte ist alt. [assumption] Ende gut.", "Die Platte ist alt."),
        ("- [live] Plex läuft.\n- [assumption] Die **Platte** ist alt.", "Die Platte ist alt."),
        ("[live] Plex läuft. [assumption] Die Platte ist alt.", "Die Platte ist alt."),
        ("Es liegt z. B. an der Platte [assumption].", "Es liegt z. B. an der Platte."),
    ],
)
def test_an_assumption_is_listed_with_its_sentence(written: str, sentence: str) -> None:
    assert under(written)["assumption"] == [sentence]


def test_an_assumption_the_hub_cut_is_not_listed() -> None:
    assert under("Läuft. Soll ich neu starten [assumption]?", "Läuft.") == {}


def test_the_guards_still_know_what_was_marked() -> None:
    written = "Du solltest den Treiber tauschen [live E1]. Vielleicht könnte es heiß sein (E1)."
    assert unbacked_advice(origin_marks.strip(written, SOURCES), written) == []
    assert unbacked_advice("Du solltest es tauschen.", "Du solltest es tauschen.")
    advice = "Öffne Settings → Client event logging [assumption]."
    shown = origin_marks.strip(advice)
    assert unchecked_advice.mark(shown, "", "de")[1]
    assumed = origin_marks.assumed(advice)
    assert unchecked_advice.mark(shown, "", "de", assumed) == (shown, [])


def test_a_voice_does_not_read_the_marks() -> None:
    assert voice.pieces("Plex läuft [live E1]. Die Platte `[doc]` ist alt [assumption].") == [
        "Plex läuft.",
        "Die Platte ist alt.",
    ]


def stored(content: str, **fields: Any) -> dict[str, Any]:
    tool = {"kind": "tool", "status": "ok", "title": "docker.ps @ node-amd", "data": {"ref": "E1"}}
    row = Message(id=1, role="assistant", kind="say", content=content, activity=[tool])
    row.agent_task_id = uuid.uuid4()
    for key, value in fields.items():
        setattr(row, key, value)
    return message_view(row)


def test_an_answer_stored_with_its_marks_is_shown_without_them() -> None:
    view = stored("Plex läuft [live]. Ok (E1).")
    assert view["content"] == "Plex läuft. Ok."
    assert view["report"]["origins"][0]["items"] == ["docker.ps @ node-amd"]
    # what the person wrote, a report card and an answer without a check stay as they are
    assert stored("a [live]", role="user")["content"] == "a [live]"
    assert stored("a [live]", kind="report")["content"] == "a [live]"
    plain = stored("a [live]", agent_task_id=None)
    assert plain["content"] == "a [live]" and plain["report"] is None


def test_the_results_of_a_check_become_sources() -> None:
    rows = [
        SimpleNamespace(
            ref="E1", tag="live", source={"capability": "topcoat.state", "node": "topcoat"}
        ),
        SimpleNamespace(
            ref="E2",
            tag="doc",
            source={
                "capability": "knowledge.search",
                "node": "knowledge",
                "input": {"query": "plex"},
            },
        ),
    ]
    found = origin_marks.of_evidence(rows)
    assert (found["E1"].kind, found["E1"].name) == ("live", "topcoat.state")
    assert (found["E2"].kind, found["E2"].name) == ("doc", "“plex”")
