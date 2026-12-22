import pytest

from topcoat_hub.sheets.chordpro import parse
from topcoat_hub.sheets.edits import apply_edit

SONG = "{title: Probe}\n[C]Hallo [G]Welt\n"


def _chords(text: str) -> list[str]:
    return [c.name() for c in parse(text).chords()]


def test_a_passage_that_occurs_once_is_replaced() -> None:
    assert apply_edit("Am St. G", {"kind": "replace", "old": "Am", "new": "Em"}) == "Em St. G"


@pytest.mark.parametrize(
    ("text", "match"), [("Am Am", "2 times"), ("G D", "not in the sheet")]
)  # fmt: skip
def test_a_passage_twice_or_missing_is_refused(text: str, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        apply_edit(text, {"kind": "replace", "old": "Am", "new": "Em"})


@pytest.mark.parametrize(("semitones", "want"), [(2, ["D", "A"]), (-1, ["B", "F#"])])
def test_a_transposition_moves_every_chord(semitones: int, want: list[str]) -> None:
    assert _chords(apply_edit(SONG, {"kind": "transpose", "semitones": semitones})) == want


def test_a_capo_is_set_and_the_sounding_chords_stay() -> None:
    out = apply_edit(SONG, {"kind": "capo", "capo": 3})
    assert parse(out).capo == 3 and _chords(out) == ["C", "G"]


@pytest.mark.parametrize(
    "edit",
    [{"kind": "capo", "capo": 13}, {"kind": "capo", "capo": "2"}, {"kind": "transpose"},
     {"kind": "delete"}],
)  # fmt: skip
def test_an_edit_out_of_range_or_unknown_is_refused(edit: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        apply_edit(SONG, edit)
