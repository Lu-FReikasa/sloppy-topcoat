"""What a research must not do silently: trust the wrong reference, choose from ruled-out sources,
lose what a page said, or keep a page's noise in the sheet (invented texts only)."""

import asyncio
import json
import time
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.test_sheets_checks import recording
from tests.test_sheets_research import REFERENCE, UG1, VERSE, FakeWeb, run, ug_page, world
from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.sheets import chordpro, plaintext, research, rules, sources
from topcoat_hub.sheets.research import Job


def hits(*items: tuple[str, str, str]) -> str:
    return json.dumps([{"trackName": t, "artistName": a, "plainLyrics": x} for t, a, x in items])


def test_a_reference_of_another_title_is_not_taken() -> None:
    raw = hits(("Crafting Song", "Kids", "glue and paint"), ("Example Song", "Band", "right one"))
    refs = sources.lrclib_hits(raw, "Example Song")
    assert [r["lyrics"] for r in refs] == ["right one"]
    assert sources.lrclib_hits(raw, "Unknown Title") == []
    assert [r["artist"] for r in sources.lrclib_hits(raw, "Example Song (Live)", "")] == ["Band"]


@pytest.mark.parametrize(
    ("song", "artist", "track", "by"),
    [
        ("Walking On The Example Road", "Band", "(Walking On) The Example Road", "Band"),
        ("The Example Road", "Band", "(Walking On) The Example Road", "The Band"),
        ("Песня примера", "Группа", "Песня примера", "Группа"),
        ("Cafe Reve", "Band", "Café Rêve - 2011 Remaster", "Band"),
        ("Example Song", "Band", "Example Song", "(Band)"),
        ("I'm It", "Band", "I\u2019m It", "Band"),
    ],
)
def test_the_same_title_written_otherwise_is_found(
    song: str, artist: str, track: str, by: str
) -> None:
    assert len(sources.lrclib_hits(hits((track, by, "words")), song, artist)) == 1


def test_a_named_artist_must_match_in_any_script() -> None:
    raw = hits(("Example Song", "Somebody", "words"))
    assert sources.lrclib_hits(raw, "Example Song", "Группа") == []
    assert sources.lrclib_hits(raw, "Example Song", "!!!") == []


def test_a_recording_with_a_few_words_is_not_the_reference() -> None:
    sheet = chordpro.parse("[C]Today is the day we [G]sing\n[C]All the words we never [G]knew")
    src = research.Source(sources.Found("u", "s", "t"), sheet)
    whole = {"lyrics": "Today was a day we sang\nAll the words we never knew"}
    assert research._best_reference([{"lyrics": "Today"}, whole], [src]) is whole
    assert research._best_reference([], [src]) is None


def test_the_reference_that_fits_the_sources_wins() -> None:
    web = world()
    other = "completely different words in another language entirely"
    answer = hits(("Example Song", "A", other), ("Example Song", "B", REFERENCE))

    async def fetch(url: str, markup: bool, built: bool = False) -> dict[str, Any]:
        if url.startswith("https://lrclib.net/"):
            return {"url": url, "text": answer}
        return await FakeWeb.fetch(web, url, markup, built)

    web.fetch = fetch  # type: ignore[method-assign]
    out = asyncio.run(research.research(web, research.Request("Example Song")))
    assert out.reference is not None and out.reference["artist"] == "B"


async def test_all_sources_ruled_out_is_said() -> None:
    web = FakeWeb({UG1: ug_page(VERSE)}, [UG1], lyrics="nothing alike at all here, not one word")
    out = await run(web)
    assert out.main is not None and out.main.excluded and out.unverified
    assert "ungeprüft" in research.report(out, "de").lower()


async def test_the_page_text_and_the_reference_are_kept() -> None:
    out = await run(world())
    assert out.main is not None
    stored = out.stored()
    chosen = [s for s in stored if s["chosen"]]
    assert len(chosen) == 1 and chosen[0]["reference"]["lyrics"] == REFERENCE
    assert all("Today is the day we sing" in s["raw"] for s in stored)
    assert "Em7     0-2-2-0-3-3" in stored[0]["raw"]  # as the page had it, uncleaned


async def test_the_search_also_asks_in_german() -> None:
    web = world()
    asked: list[str] = []
    search = web.search

    async def spy(query: str) -> list[dict[str, Any]]:
        asked.append(query)
        return await search(query)

    web.search = spy  # type: ignore[method-assign]
    await run(web)
    assert "Example Band Example Song akkorde" in asked


def test_pre_blocks_keeps_all_blocks_as_raw() -> None:
    page = "<pre>Intro only here</pre><pre>C       G\nfirst line of words\nF\nmore</pre>"
    found = sources.pre_blocks("https://example.org/x_crd", page)
    assert found is not None and "Intro only here" in found.raw


def test_a_chord_line_with_a_remark_on_a_chord_is_a_chord_line() -> None:
    out = plaintext.to_chordpro("          F      G(let it ring, then stop)\nsing a happy song")
    assert "[F]" in out and "[G]" in out and "(let it ring, then stop)" in out
    assert "{comment: (let it ring, then stop)}" in out
    assert plaintext.chord_lines("C(add9)   G") == 1
    assert "[C(add9)]" in plaintext.to_chordpro("C(add9)\nwords")


def test_a_long_bracket_that_never_closes_is_read_at_once() -> None:
    start = time.monotonic()
    assert plaintext.chord_lines("G(" + "la " * 4000) == 0  # took minutes
    assert time.monotonic() - start < 2


def cleaned(text: str) -> str:
    sheet = chordpro.parse(text)
    rules.apply(sheet)
    out = chordpro.write(sheet)
    again = chordpro.parse(out)
    rules.apply(again)
    assert chordpro.write(again) == out  # running twice changes nothing
    return out


def test_tips_separators_and_rating_pleas_go() -> None:
    out = cleaned(
        "====================\nTip for playing along: take the last chord slowly\n[G] [C]\n"
        "====================\n\n{start_of_verse}\n[G]first words\n=====\n{end_of_verse}\n\n"
        "------------\nPLEASE RATE MY TABS\n\n{start_of_verse}\nplease stay with me [C]tonight\n"
        "{end_of_verse}\n"
    )
    assert "Tip for" not in out and "====" not in out and "RATE" not in out
    assert "first words" in out and "please stay with me" in out


def test_a_research_shortens_to_the_usual_verses_and_keeps_all_in_the_history(
    client: TestClient,
) -> None:
    lines = recording("A", *range(6))["lyrics"].split("\n")[::2]
    page = "".join(f"[tab][ch]C[/ch]   [ch]G[/ch]\n{ln}[/tab]\n\n" for ln in lines)
    page = "".join(f"[Verse {i + 1}]\n{p}\n\n" for i, p in enumerate(page.split("\n\n")[:6]))
    web = FakeWeb({UG1: ug_page(page, song="Invented", artist="Someone")}, [UG1])
    answer = json.dumps([
        {"trackName": "Invented", "artistName": a, "plainLyrics": recording(a, 0, 1, 2)["lyrics"]}
        for a in ("A", "B", "C")
    ])  # fmt: skip
    plain = web.fetch

    async def fetch(url: str, markup: bool, built: bool = False) -> dict[str, Any]:
        if url.startswith("https://lrclib.net/"):
            return {"url": url, "text": answer}
        return await plain(url, markup, built)

    web.fetch = fetch  # type: ignore[method-assign]
    service = client.app.state.sheet_research
    job = Job(uuid.uuid4(), DEV_ADMIN_ID, research.Request("Invented", "", "guitar"))

    async def go() -> None:
        out = await research.research(web, job.request)
        await service.file(job, out, "de")

    client.portal.call(go)
    sheet = client.get(f"/api/sheets/{job.sheet_id}", headers=AUTH).json()
    assert sheet["version"] == 2
    assert [f["code"] for f in sheet["checks"]] == ["single_source", "shortened"]
    first = client.get(f"/api/sheets/{job.sheet_id}/history/1", headers=AUTH).json()
    assert "river freezes by the mill" in json.dumps(first)


def test_a_sung_part_between_rulers_stays() -> None:
    ruler = "==========\n"
    out = cleaned(f"{ruler}[C]I got a hint of [G]summer\n[C]Second line [G]here\n{ruler}")
    assert "hint of" in out and "Second line" in out and "===" not in out
    out = cleaned(f"[C]One [G]more\n\n{ruler}words without chords\nonly a hint of rain\n{ruler}")
    assert "a hint of rain" in out


def test_a_sung_line_that_starts_like_a_plea_stays() -> None:
    out = cleaned("[C]First [G]line\nThanks for watching over me\nThanks for watching!\n")
    assert "watching over me" in out and "watching!" not in out


def test_a_lyric_with_the_word_tip_between_rulers_stays_without_chords_too() -> None:
    ruler = "==========\n"
    out = cleaned(f"[C]One [G]more\n\n{ruler}On the tip of my tongue\nI hold a word\n{ruler}")
    assert "tip of my tongue" in out and "I hold a word" in out


@pytest.mark.parametrize(
    ("line", "chords"),
    [
        ("(Am*)  G", ["Am", "G"]),
        ("Gm7*  (C)", ["Gm7", "C"]),
        ("(C(add9))  C(add9)*", ["C(add9)", "C(add9)"]),
    ],
)
def test_what_stands_around_a_chord_goes_its_own_brackets_stay(
    line: str, chords: list[str]
) -> None:
    assert [name for _, name in plaintext._chord_tokens(line) or []] == chords
    sheet = chordpro.parse(f"{line}\nwords of a song")
    rules.apply(sheet)
    assert [c.name() for c in sheet.sections[0].lines[0].chords] == chords


def test_what_the_database_refuses_is_left_out() -> None:
    refs = sources.lrclib_hits(hits(("Example Song", "Band", "one\x00 two\ud800")), "Example Song")
    assert refs[0]["lyrics"] == "one two?"
    page = "<pre>C       G\nfirst\x00 line\nF\nmore</pre>"
    found = sources.pre_blocks("https://example.org/x", page)
    assert found is not None and "\x00" not in found.raw + found.text


def test_a_chord_in_brackets_at_the_end_of_a_chord_line_is_read() -> None:
    # a page marks the chord played before the next line: "Bm      [ Em ]"
    for line in ("Bm                [ Em ]", "Bm                [Em]", "Bm   A          [ Em  D ]"):
        sheet = chordpro.parse(plaintext.to_chordpro(line + "\n a lantern lights the shore\n"))
        lines = [ln for sec in sheet.sections for ln in sec.lines]
        assert len(lines) == 1, line
        assert lines[0].lyrics.split() == ["a", "lantern", "lights", "the", "shore"]
        assert lines[0].chords[0].name() == "Bm" and "Em" in [c.name() for c in lines[0].chords]


def test_brackets_that_hold_no_chord_of_the_line_stay() -> None:
    assert "[Am]hello [C]you" in plaintext.to_chordpro("[Am]hello [C]you\n")
    assert "{x_part: Slow down}" in plaintext.to_chordpro("[Slow down]\nC  G\nwords here\n")
    assert "[C]A new [G]day" in plaintext.to_chordpro("[C]A new [G]day\n")


async def test_without_an_artist_the_recordings_are_asked_for_by_title() -> None:
    # a search over everything also matches artist and album and fills the answer with other songs
    web = FakeWeb({}, [])
    await research.research(web, research.Request("Example Song", "", "guitar", ""))
    (url,) = [u for u, _ in web.fetched if "lrclib.net" in u]
    assert url == "https://lrclib.net/api/search?track_name=Example%20Song"
