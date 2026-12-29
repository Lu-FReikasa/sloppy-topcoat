"""What a sheet is checked for, and which verses are usually sung (invented texts only)."""

import time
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


def with_choruses(order: str) -> str:
    """``V`` a verse, ``C`` the chorus written out in full, ``P`` its pre-chorus, ``R`` a repeat."""
    parts, n = {}, 0
    parts["C"] = "{soc}\n[F]sing it all together now\n[C]until the morning comes\n{eoc}"
    parts["P"] = "{start_of_pre_chorus}\n[Am]and then we hear them say\n{end_of_pre_chorus}"
    parts["S"] = "{start_of_solo}\n[Am] [F] [C]\n{end_of_solo}"
    parts["R"] = "{chorus}"
    out = []
    for c in order:
        if c == "V":
            out.append(f"{{sov: Verse {n + 1}}}\n[C]{LINES[n]}\n[G]and so it goes again\n{{eov}}")
            n += 1
        else:
            out.append(parts[c])
    return "{title: Invented}\n\n" + "\n\n".join(out)


def kept_order(order: str, *places: int) -> str:
    """The parts left when only the verses at ``places`` stay, read back from the text."""
    sheet = chordpro.parse(with_choruses(order))
    parts = verses.verse_parts(sheet)
    text = chordpro.write(verses.keep(sheet, [parts[p] for p in places], "x"))
    letters = {"verse": "V", "chorus": "C", "pre_chorus": "P", "solo": "S"}
    sections = chordpro.parse(text).sections
    assert all(s.lines or s.repeat_of is not None for s in sections)
    return "".join("R" if s.repeat_of is not None else letters[s.kind] for s in sections)


def test_a_chorus_written_out_after_a_dropped_verse_goes_with_it() -> None:
    assert kept_order("VCVCVCVCVC", 0, 1, 2) == "VCVCVC"
    assert kept_order("VPCVPCVPCVPCVPC", 0, 1) == "VPCVPC"
    assert kept_order("VCVRVRVRVR", 0, 1) == "VCVR"
    assert kept_order("VCVCVCVCVC", 1, 4) == "CVCVC"  # its first time it stays
    assert kept_order("VCVCVSCVC", 0, 1) == "VCVCSC"  # after another part it is a part of its own
    assert kept_order("VCVCVR", 0, 2) == "VCVR"  # the repeat of a copy that went


def test_what_the_reference_sings_is_no_leftover() -> None:
    text = "{title: T}\n\n[C]Come on, play the game\n[G]and let it ring out\n"
    ref = {"chosen": True, "reference": {"lyrics": "Come on play the game\nand let it ring out"}}
    assert found(text, [ref, {}]) == []
    assert "leftover_lines" in found(text)


def test_a_band_with_such_a_name_is_no_placeholder() -> None:
    for artist in ("Unknown Mortal Orchestra", "Various Cruelties", "Anonymous 4"):
        assert found(f"{{title: T}}\n{{artist: {artist}}}\n\n[C]hello\n") == []
    for artist in ("Unknown", "Unknown Artist", "Various Artists", "Unbekannter Interpret"):
        assert found(f"{{title: T}}\n{{artist: {artist}}}\n\n[C]hello\n") == ["placeholder_artist"]


def test_an_answer_made_on_an_older_version_is_named_as_such(client: TestClient) -> None:
    made = client.post("/api/sheets", headers=AUTH, json={"text": song(6)}).json()
    url = f"/api/sheets/{made['id']}"
    text = "{title: Invented}\n\n[C]something else\n"
    client.patch(url, headers=AUTH, json={"text": text, "base_version": 1})
    got = client.post(f"{url}/verses", headers=AUTH, json={"keep": [5], "base_version": 1})
    assert got.status_code == 409 and got.json()["detail"]["code"] == "sheet_changed"
    got = client.post(f"{url}/verses", headers=AUTH, json={"keep": [5], "base_version": 2})
    assert got.status_code == 422


def test_a_repeat_still_plays_its_own_chorus_after_a_copy_of_it_went() -> None:
    def verse(n: int) -> str:
        return f"{{sov: Verse {n + 1}}}\n[C]{LINES[n]}\n{{eov}}\n"

    first = "{soc: Chorus A}\n[F]sing it all together now\n{eoc}\n"
    other = "{soc: Chorus B}\n[F]until the morning comes\n{eoc}\n"
    text = verse(0) + first + verse(1) + other + verse(2) + first + verse(3) + "{chorus}\n"
    sheet = chordpro.parse("{title: T}\n" + text)
    parts = verses.verse_parts(sheet)
    kept = verses.keep(sheet, [parts[0], parts[1], parts[3]], "3/4")
    last = chordpro.parse(chordpro.write(kept)).sections[-1]
    assert last.repeat_of is None and last.lines[0].lyrics == "sing it all together now"


def test_parts_that_hold_only_a_comment_are_not_taken_for_each_other() -> None:
    text = "{title: T}\n{start_of_intro}\n{c: slowly}\n{end_of_intro}\n" + song(2)
    text += "{start_of_intro}\n{c: twice as fast}\n{end_of_intro}\n"
    sheet = chordpro.parse(text)
    kept = chordpro.write(verses.keep(sheet, verses.verse_parts(sheet)[:1], "1/2"))
    assert "slowly" in kept and "twice as fast" in kept


def test_verses_in_another_script_are_counted() -> None:
    lines = ("белый снег", "тихий дом", "старый мост", "синий лес", "ранний гость")
    parts = [f"{{sov}}\n[C]{ln}\n{{eov}}" for ln in lines]
    sheet = chordpro.parse("{title: T}\n" + "\n".join(parts))
    assert len(verses.verse_parts(sheet)) == 5
    refs = [{"artist": a, "lyrics": "\n".join(lines[:3])} for a in ("Anna", "Boris", "Vera")]
    assert verses.use(sheet, refs).usual() == [0, 1, 2]


def test_words_of_other_languages_are_no_written_out_umlauts() -> None:
    for line in ("Fuera de mi vida, más fuerte", "la fuerza que fueron", "on Blueberry Hill"):
        assert found(f"{{title: T}}\n\n[C]{line}\n") == []
    assert found("{title: T}\n\n[C]dafuer und darueber\n") == ["ascii_umlauts"]


def test_counting_the_verses_of_long_recordings_stays_quick() -> None:
    long = " ".join(LINES) * 100
    text = "".join(f"{{sov}}\n[C]{ln} {long}\n{{eov}}\n" for ln in LINES)
    sheet = chordpro.parse("{title: T}\n" + text)
    refs = [
        {"artist": f"a{n}", "lyrics": f"x{n} {long[n:]}\n" + "la la la\n" * 9000} for n in range(20)
    ]
    start = time.process_time()
    verses.use(sheet, refs)
    assert time.process_time() - start < 5


def test_a_single_chord_left_as_the_only_word_of_a_line_is_found() -> None:
    assert found("{title: T}\n\n Bm      [Em]\n[C]a golden lantern\n") == ["chords_in_lyrics"]
    assert found("{title: T}\n\n[C]Am [G]Ende\n[D]Oh\n") == []
