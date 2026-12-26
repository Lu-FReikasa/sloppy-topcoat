"""What a sheet is checked for, and which verses are usually sung (invented texts only)."""

import uuid

from fastapi.testclient import TestClient

from tests.conftest import AUTH
from topcoat_hub.sheets import checks, chordpro, verses

LINES = [
    "the little boat is sailing home",
    "a golden lantern lights the shore",
    "the miller counts his sacks of grain",
    "the baker wakes before the sun",
    "a sparrow sleeps beneath the eaves",
    "the river freezes by the mill",
]


def song(count: int, meta: str = "") -> str:
    parts = [
        f"{{start_of_verse: Verse {i + 1}}}\n[C]{LINES[i]}\n[G]and so it goes again\n"
        "{end_of_verse}\n"
        for i in range(count)
    ]
    return "{title: Invented}\n{artist: Someone}\n" + meta + "\n".join(parts)


def recording(artist: str, *which: int) -> dict[str, str]:
    lyrics = "\n".join(f"{LINES[i]}\nand so it goes again" for i in which)
    return {"title": "Invented", "artist": artist, "lyrics": lyrics}


def found(text: str, sources: list | None = None) -> list[str]:
    return [f["code"] for f in checks.findings(chordpro.parse(text), sources or [])]


def test_a_clean_sheet_with_two_sources_has_no_findings() -> None:
    ref = recording("A", 0, 1)
    sources = [{"chosen": True, "reference": ref}, {"chosen": False}]
    assert found(song(2), sources) == []


def test_what_the_sources_do_not_vouch_for_is_said() -> None:
    assert found(song(2), [{"chosen": True, "reference": None}]) == [
        "single_source",
        "no_reference",
    ]
    ruled_out = [{"chosen": True, "excluded": True, "reference": recording("A", 0, 1)}, {}]
    assert "unverified" in found(song(2), ruled_out)
    assert found(song(2)) == []  # pasted: there is nothing to have checked


def test_words_that_differ_from_the_reference_are_named() -> None:
    sources = [{"chosen": True, "reference": recording("A", 0, 1)}, {}]
    changed = song(2).replace("golden lantern", "silver lantern")
    (f,) = checks.findings(chordpro.parse(changed), sources)
    assert f["code"] == "lyrics_differ" and f["detail"] == ["silver → golden"]


def test_noise_in_the_lyrics_is_found() -> None:
    text = (
        "{title: T}\n{artist: Misc Christmas}\n\n[C]ein schoenes Maedchen fuer mich\n"
        "Solo: play it again\n[G]F      G      then ring out\n"
    )
    assert set(found(text)) == {
        "placeholder_artist",
        "ascii_umlauts",
        "leftover_lines",
        "chords_in_lyrics",
    }
    assert found("{title: T}\n\n[C]A new blue Feuerwerk, am Ende\n") == []


def test_the_usual_verses_need_three_recordings_that_agree() -> None:
    sheet = chordpro.parse(song(6))
    refs = [recording("A", 0, 1, 2), recording("B", 0, 1, 2), recording("C", 0, 1, 2, 5)]
    use = verses.use(sheet, refs)
    assert use.recordings == 3 and use.sung == [3, 3, 3, 0, 0, 1]
    assert use.usual() == [0, 1, 2]
    assert verses.use(sheet, refs[:2]).usual() is None  # too few
    half = [*refs, recording("D", 0, 1, 2, 5)]
    assert verses.use(sheet, half).usual() is None  # one verse sung by half of them
    # the same artist twice is one recording; one verse alone says nothing about the others
    again = [refs[0], refs[0], recording("E", 0)]
    assert verses.use(sheet, again).recordings == 1
    assert verses.use(chordpro.parse(song(4)), refs).usual() is None  # four verses are fine


def test_keeping_verses() -> None:
    sheet = chordpro.parse(song(6))
    kept = chordpro.write(verses.keep(sheet, [0, 1, 5], "3/6"))
    assert "{x_verses: 3/6}" in kept and LINES[5] in kept and LINES[2] not in kept
    assert "shortened" in found(kept)
    assert "many_verses" not in found(chordpro.write(verses.keep(sheet, range(6), "all")))
    assert found(song(6)) == ["many_verses"]


def test_the_person_decides_about_the_verses(client: TestClient) -> None:
    made = client.post("/api/sheets", headers=AUTH, json={"text": song(6)}).json()
    assert [f["code"] for f in made["checks"]] == ["many_verses"]
    choice = made["verse_choice"]
    assert [v["keep"] for v in choice["verses"]] == [True] * 6
    url = f"/api/sheets/{made['id']}/verses"
    keep = [v["index"] for v in choice["verses"][:3]]
    body = {"keep": keep, "base_version": made["version"]}
    got = client.post(url, headers=AUTH, json=body).json()
    assert got["version"] == 2 and got["verse_choice"] is None
    assert [f["code"] for f in got["checks"]] == ["shortened"]
    assert client.post(url, headers=AUTH, json=body).status_code == 409  # moved on
    bad = client.post(url, headers=AUTH, json={"keep": [], "base_version": 2})
    assert bad.status_code == 422
    missing = f"/api/sheets/{uuid.uuid4()}/verses"
    assert client.post(missing, headers=AUTH, json=body).status_code == 404


def test_umlauts_written_out_are_found_beside_real_ones() -> None:
    (f,) = checks.findings(
        chordpro.parse("{title: T}\n\n[C]die gruenen Blaetter, schön am neuen Feuer\n"), []
    )
    assert f == {"code": "ascii_umlauts", "detail": ["gruenen", "Blaetter"]}


def test_a_song_cut_into_single_lines_is_found() -> None:
    text = "{title: T}\n\n" + "\n\n".join(f"[C]{ln}" for ln in LINES)
    assert "fragmented" in found(text)


def test_a_chorus_that_swallowed_a_verse_is_found() -> None:
    long = "\n".join(f"[C]{ln}" for ln in LINES * 2)
    assert "long_chorus" in found(f"{{title: T}}\n\n{{soc}}\n{long}\n{{eoc}}\n")
    assert found(f"{{title: T}}\n\n{{soc}}\n[C]{LINES[0]}\n{LINES[1]}\n{{eoc}}\n") == []


def test_a_numbered_heading_is_a_verse() -> None:
    assert chordpro.kind_of("1. Strophe") == "verse" and chordpro.kind_of("2. Refrain:") == "chorus"
    assert chordpro.kind_of("1. Advent") is None


def test_unnamed_verses_count_and_a_repeated_part_does_not() -> None:
    def part(first: str) -> str:
        return f"[C]{first}\n[G]and so it goes again\n[F]until the morning comes\n"

    chorus = "sing it all together now"
    body = "\n".join(part(ln) + "\n" + part(chorus) for ln in LINES[:5])
    sheet = chordpro.parse("{title: T}\n\n" + body)
    assert [verses.first_line(sheet.sections[i]) for i in verses.verse_parts(sheet)] == LINES[:5]


def test_the_wish_for_all_verses_is_kept() -> None:
    assert verses.wants_all("bitte alle Strophen") and verses.wants_all("with all verses")
    assert not verses.wants_all("live version")
