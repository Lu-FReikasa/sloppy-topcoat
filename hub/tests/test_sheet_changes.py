"""What changed between two texts of a sheet, as the approval card and the history say it."""

import time
from typing import Any

import pytest

from topcoat_hub.sheets import changes
from topcoat_hub.sheets.store import stored_text

SONG = """{title: Probe}
{artist: Niemand}
{key: C}
{start_of_part: Hinweis}
Nur ein Satz ohne Akkorde
{end_of_part}
{start_of_verse: Strophe 1}
[Am]eins zwei [F]drei
[C]vier fünf [G]sechs
{end_of_verse}
{start_of_chorus: Refrain}
[F]sieben [G]acht
{end_of_chorus}
{start_of_verse: Strophe 2}
[Am]neun [F]zehn
{end_of_verse}
{chorus: Refrain}
"""


def change(old: str, new: str, view: changes.View = changes.View()) -> dict[str, Any]:
    return changes.compare(stored_text(old, "x"), stored_text(new, "x"), view)


def replaced(old: str, new: str) -> dict[str, Any]:
    assert SONG.count(old) == 1
    return change(SONG, SONG.replace(old, new))


def test_the_three_changes_of_the_draft_are_said_one_by_one() -> None:
    new = SONG.replace("{start_of_part: Hinweis}\nNur ein Satz ohne Akkorde\n{end_of_part}\n", "")
    new = new.replace("fünf [G]sechs", "fünf [Em]sechs")
    new = new.replace(
        "{start_of_verse: Strophe 2}",
        "{start_of_interlude: Zwischenspiel}\n[Am] [F] [C]\n{end_of_interlude}\n"
        "{start_of_verse: Strophe 2}",
    )
    c = change(SONG, new)
    removed, chord, added = c["notes"]
    assert (removed["op"], removed["part"], removed["count"]) == ("removed", "Hinweis", 1)
    assert removed["chords"] is False
    assert (removed["side"], removed["near"]) == ("before", "Strophe 1")
    assert (chord["what"], chord["part"], chord["line"]) == ("chords", "Strophe 1", 2)
    assert (chord["old_chords"], chord["new_chords"], chord["count"]) == ("G", "Em", 1)
    assert (added["op"], added["part"], added["count"]) == ("added", "Zwischenspiel", 1)
    assert (added["side"], added["near"], added["chords"]) == ("after", "Refrain", True)
    assert c["same_fields"] == ["title", "artist", "key", "capo"]
    assert c["same_parts"] == 3  # both choruses and the second verse
    assert c["complete"] and not c["sounding"] and c["shift"] == 0


@pytest.mark.parametrize(
    ("old", "new", "want"),
    [
        ("[Am]neun [F]zehn", "[Am]neun [F]elf", {"what": "text", "new": "neun elf"}),
        ("[Am]neun [F]zehn", "[Am]neun ze[F]hn", {"what": "place", "new_chords": "F"}),
        ("[Am]neun [F]zehn", "[Am]neun  [F]zehn", {"what": "spacing"}),
        ("[Am]neun [F]zehn", "[Am]neun [G]elf", {"what": "both", "old_chords": "Am F"}),
        ("[Am]neun [F]zehn", "[Am]neun [F]ze[G]hn", {"what": "chords", "new_chords": "Am F G"}),
        # the words change behind a chord that also moves over words that stayed
        ("[Am]neun [F]zehn", "ne[Am]un [F]elf", {"what": "both"}),
        ("[Am]neun [F]zehn", "[Am]neun [F]zehn\n[C]mehr", {"op": "added", "line": 2}),
        ("[C]vier fünf [G]sechs\n", "", {"op": "removed", "line": 2, "old_chords": "C G"}),
        ("{start_of_verse: Strophe 2}", "{start_of_verse: Vers 2}", {"what": "label"}),
        ("{key: C}", "{key: C}\n{tempo: 90}", {"field": "tempo", "new": "90", "op": "added"}),
        ("{artist: Niemand}", "{artist: Jemand}", {"field": "artist", "old": "Niemand"}),
    ],
)
def test_each_kind_of_change_is_one_note(old: str, new: str, want: dict[str, Any]) -> None:
    c = replaced(old, new)
    assert len(c["notes"]) == 1, c["notes"]
    assert want.items() <= c["notes"][0].items(), c["notes"]
    assert c["complete"]


@pytest.mark.parametrize(
    ("old", "new", "what", "moved"),
    [
        # a chord that crosses a word that stayed, between two corrected ones
        ("[C]eins zwei [G]drei", "[C][G]ens zwei drie", "both", "G"),
        ("[Am]neun [F]zehn", "[Am]neun ze[F]lf", "both", "F"),
        ("[C]eins [G]zwei", "eins [C]zwei[D]", "chords", "C D"),
        ("[C]eins [G]zwei drei", "eins [G]zwei [D]drei", "chords", "D"),
        ("[C]eins zwei [G]drei", "eins [C]zwei [F]und [G]drei", "both", "C"),
        ("[C]eins [G]zwei", "[C]eins z[G]wei", "place", None),
        # nothing moved: a chord came, or went, or the words around it did
        ("[C]eins [G]zwei", "[C]eins [G]zwei [D]", "both", None),
        ("[C]eins [G]zwei", "[C]eins zwei", "chords", None),
        ("[C]eins [G]zwei", "[C]eins [G]neu zwei", "text", None),
        ("[C]eins [G]zwei", "[C]eins neu [G]zwei", "text", None),
        ("[C]eins zwei [G]drei", "[C]ganz andere viele [G]drei", "text", None),
        ("[C] [G]", "[C]   [G]", "spacing", None),
        ("[C]eins und [G]zwei", "[C]ein und [G]drei", "text", None),
    ],
)
def test_a_chord_in_another_place_is_said(old: str, new: str, what: str, moved: str | None) -> None:
    song = "{title: x}\n{key: C}\n{start_of_verse: A}\n[C]Anfang\n%s\n{end_of_verse}\n"
    (note,) = change(song % old, song % new)["notes"]
    assert (note["what"], note.get("moved")) == (what, moved), note
    if what == "place":
        assert note["new_chords"] == "G"  # the first one stands where it stood


def test_some_of_several_alike_chords_are_named_by_the_whole_line() -> None:
    old = SONG.replace("[F]sieben [G]acht", "[G]sieben [C]und [G]acht")
    c = change(old, old.replace("[G]sieben [C]und", "[D]sieben [E]und"))
    assert [(n["old_chords"], n["new_chords"]) for n in c["notes"]] == [("G C G", "D E G")]


def test_the_repeat_of_a_changed_part_is_not_counted_as_the_same() -> None:
    c = replaced("sieben", "nichts")
    assert c["same_parts"] == 3  # the hint and both verses


def test_one_of_several_alike_chords_is_named_by_its_place() -> None:
    old = SONG.replace("[F]sieben [G]acht", "[G]sieben [C]und [G]acht")
    c = change(old, old.replace("und [G]acht", "und [D]acht"))
    assert c["notes"][0]["nth"] == 3


def test_a_transposition_is_one_change_and_what_else_changed_is_said_beside_it() -> None:
    from topcoat_hub.sheets import chordpro

    text = stored_text(SONG, "x")
    up = chordpro.write(chordpro.parse(text).transpose(2))
    c = changes.compare(text, up)
    assert c["shift"] == 2
    assert c["notes"] == [{"op": "changed", "what": "shift", "count": 2, "old": "C", "new": "D"}]
    assert {p["state"] for p in c["parts"]} == {"same"} and "key" not in c["same_fields"]
    # before and after are the real sheets: the old one is not shown moved
    first = [
        s["sections"][1]["lines"][0]["segments"][0]["chord"] for s in (c["before"], c["after"])
    ]
    assert first == ["Am", "Bm"]
    c = changes.compare(text, up.replace("neun", "nein"))
    assert [n["what"] for n in c["notes"]] == ["shift", "text"]


def test_a_new_capo_changes_no_chord_and_the_chords_are_named_as_they_sound() -> None:
    c = change(SONG, SONG.replace("{key: C}", "{key: C}\n{x_capo: 3}"))
    assert [(n["field"], n["old"], n["new"]) for n in c["notes"]] == [("capo", "", "3")]
    assert c["sounding"] and c["same_parts"] == 5


def test_the_chords_are_named_as_the_person_sees_them() -> None:
    song = SONG.replace("{key: C}", "{key: C}\n{x_capo: 3}")
    new = song.replace("fünf [G]sechs", "fünf [Em]sechs")
    assert change(song, new)["notes"][0]["new_chords"] == "C#m"  # the shape under the capo
    seen = change(song, new, changes.View(capo_view=False))
    assert seen["notes"][0]["new_chords"] == "Em"


def test_a_repeat_that_repeats_another_part_now_is_a_change() -> None:
    extra = "{start_of_chorus: Refrain}\n[C]ganz [D]anders [E]jetzt\n{end_of_chorus}\n"
    c = change(SONG, SONG.replace("{chorus: Refrain}", extra + "{chorus: Refrain}"))
    assert [(n["op"], n["what"]) for n in c["notes"]] == [("added", "part"), ("changed", "repeat")]


def test_what_the_reader_cannot_tell_apart_is_not_called_the_same() -> None:
    text = stored_text(SONG, "x")
    c = changes.compare(text, text + "# eine Notiz\n")
    assert c["notes"] == [] and c["complete"] is False


def test_another_order_of_the_head_is_not_passed_over_beside_another_change() -> None:
    old = SONG.replace("{key: C}", "{key: C}\n{tempo: 90}\n{time: 4/4}")
    new = old.replace("{tempo: 90}\n{time: 4/4}", "{time: 4/4}\n{tempo: 90}")
    c = change(old, new.replace("acht", "8"))
    assert [n["what"] for n in c["notes"]] == ["text"] and c["complete"] is False


def test_the_capo_is_named_on_the_piano_too_whose_view_has_none() -> None:
    c = change(SONG, SONG.replace("{key: C}", "{key: C}\n{x_capo: 3}"), changes.View("piano"))
    assert [(n["field"], n["old"], n["new"]) for n in c["notes"]] == [("capo", "", "3")]


def test_a_long_run_of_changes_pairs_no_line_with_a_comment_and_no_part_with_a_repeat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(changes, "MAX_CELLS", 0)
    c = replaced("[C]vier fünf [G]sechs", "{comment: vier fünf sechs}")
    gone, new = c["notes"]
    assert (gone["op"], gone["what"], gone["old_chords"]) == ("removed", "line", "C G")
    assert (new["op"], new["what"], new["new"]) == ("added", "comment", "vier fünf sechs")
    part = "{start_of_verse: Strophe 2}\n[Am]neun [F]zehn\n{end_of_verse}\n"
    c = change(SONG, SONG.replace(part, "{chorus: Noch einmal}\n"))
    assert ("added", "repeat") in [(n["op"], n["what"]) for n in c["notes"]]


def _written(lines: list[dict[str, Any]]) -> list[str]:
    return [
        f"{{comment: {ln['comment']}}}"
        if "comment" in ln
        else "".join(
            ("" if g["chord"] is None else f"[{g['chord']}]") + g["text"] for g in ln["segments"]
        )
        for ln in lines
    ]


def test_a_new_and_a_deleted_part_carry_every_line_of_theirs() -> None:
    lines = [
        "{comment: leise}",
        "[Am]eins  zwei[N.C.]",
        "[F] [C]",
        *(f"[G]w{n}" for n in range(3000)),
    ]
    part = "\n".join(["{start_of_bridge: Neu}", *lines, "{end_of_bridge}", ""])
    with_part = SONG.replace("{start_of_verse: Strophe 2}", part + "{start_of_verse: Strophe 2}")
    for old, new, op in ((SONG, with_part, "added"), (with_part, SONG, "removed")):
        c = change(old, new)
        (note,) = c["notes"]
        assert (note["op"], note["count"]) == (op, len(lines))
        assert _written(note["lines"]) == lines and c["complete"]


def test_a_deleted_part_of_a_song_that_moved_is_named_after_the_move() -> None:
    from topcoat_hub.sheets import chordpro

    gone = SONG.replace("{start_of_verse: Strophe 2}\n[Am]neun [F]zehn\n{end_of_verse}\n", "")
    up = chordpro.write(chordpro.parse(stored_text(gone, "x")).transpose(2))
    shift, note = changes.compare(stored_text(SONG, "x"), up)["notes"]
    assert (shift["what"], note["op"]) == ("shift", "removed")
    assert _written(note["lines"]) == ["[Bm]neun [G]zehn"]


def test_a_repeat_carries_no_lines() -> None:
    (note,) = change(SONG, SONG.replace("{chorus: Refrain}\n", ""))["notes"]
    assert note["what"] == "repeat" and "lines" not in note


def test_every_line_of_both_texts_is_in_the_pairs() -> None:
    new = SONG.replace("[C]vier fünf [G]sechs", "[D]ganz\n[E]neue\n[C]Zeilen").replace("acht", "8")
    c = change(SONG, new)
    for side in ("old", "new"):
        shown = c["before" if side == "old" else "after"]["sections"]
        assert sorted(p[side] for p in c["parts"] if p[side] is not None) == list(range(len(shown)))
        for p in c["parts"]:
            if p[side] is None or p["state"] == "same":
                continue
            lines = [ln[side] for ln in p["lines"] if ln[side] is not None]
            assert lines == list(range(len(shown[p[side]]["lines"])))


def test_a_huge_change_is_still_answered_quickly() -> None:
    def song(word: str) -> str:
        return "{title: x}\n[C]a\n" + "\n".join(f"[G]{word}{n} [C]b" for n in range(4000))

    old, new = song("a"), song("b")
    began = time.monotonic()
    c = changes.compare(old, new)
    assert time.monotonic() - began < 15  # about 2 s alone, more on a busy machine
    assert len(c["notes"]) >= 1
