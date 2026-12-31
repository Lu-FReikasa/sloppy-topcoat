"""What a research corrects by itself, and the sources it names for it (invented texts only)."""

import json
import time
import uuid
from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.test_sheets_research import UG1, FakeWeb, ug_page
from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.sheets import author as authors
from topcoat_hub.sheets import checks, chordpro, correct, research
from topcoat_hub.sheets.research import Job, Request

SONG = (
    "{title: Invented}\n{artist: Someone}\n\n[C]The mo[G]on is shining on him tonight\n"
    "[C]Ein gla[G]enzendes Licht faellt herein\n"
)
RIGHT = "The moon is shining on me tonight\nEin glänzendes Licht fällt herein"


def heard(by: str, lyrics: str = RIGHT) -> correct.Witness:
    return correct.Witness(by, f"{by} - Invented (lrclib.net)", f"https://example.org/{by}", lyrics)


def fixed(*witnesses: correct.Witness, text: str = SONG) -> tuple[str, dict[str, Any]]:
    sheet = chordpro.parse(text)
    done, _ = correct.words(sheet, list(witnesses))
    return chordpro.write(sheet), {f"{c.old} → {c.new}": c for c in done}


def test_a_written_out_umlaut_is_corrected_from_one_source_and_the_chord_stays() -> None:
    text, done = fixed(heard("a"))
    assert "[C]Ein glä[G]nzendes Licht fällt herein" in text
    assert set(done) == {"glaenzendes → glänzendes", "faellt → fällt"}
    assert done["faellt → fällt"].sources == [
        {"title": "a - Invented (lrclib.net)", "url": "https://example.org/a"}
    ]


def test_an_umlaut_is_found_in_a_word_others_write_in_two() -> None:
    text = "{title: T}\n\n[C]mit hellgla[G]enzendem Strahl\n"
    out, done = fixed(heard("a", "mit hell glänzendem Strahl"), text=text)
    assert "[C]mit hellglä[G]nzendem Strahl" in out
    assert set(done) == {"hellglaenzendem → hellglänzendem"}


def test_a_word_needs_two_sources_and_none_that_sings_it_as_printed() -> None:
    assert "on him tonight" in fixed(heard("a"))[0]
    assert "on him tonight" in fixed(heard("a"), heard("a"))[0]  # the same artist twice
    printed = heard("c", "The moon is shining on him tonight")
    assert "on him tonight" in fixed(heard("a"), heard("b"), printed)[0]
    text, done = fixed(heard("a"), heard("b"))
    assert "on me tonight" in text and "[G]on is shining" in text
    assert len(done["him → me"].sources) == 2


def test_without_a_source_nothing_changes() -> None:
    assert fixed()[1] == {} and fixed(heard("a", "other words altogether"))[1] == {}
    # plain spelling is what most of them have: a name, not an umlaut
    plain = [heard(b, "Goethe is walking home") for b in "ab"]
    text = "{title: T}\n\n[C]Goethe is walking home\n"
    assert fixed(heard("c", "Göthe is walking home"), *plain, text=text)[1] == {}


def test_a_place_the_song_sings_in_several_ways_is_left() -> None:
    text = "{title: T}\n\n[C]on the first day of winter\non the second day of winter\n"
    lyrics = "on the first day of winter\non the third day of winter"
    assert fixed(heard("a", lyrics), heard("b", lyrics), text=text)[1] == {}


def test_a_place_is_found_when_the_words_after_it_are_split_or_another_line_follows() -> None:
    text = "{title: T}\n\n[C]there in the [G]glow brightshining\nyou left him apart\nmaybe later\n"
    split = heard("a", "there in the glimmer bright shining\nyou left me apart\noh oh oh")
    whole = heard("b", "there in the glimmer brightshining\nyou left me apart\nla la la")
    out, done = fixed(split, whole, text=text)
    assert "[G]glimmer brightshining" in out and "left me apart" in out
    assert set(done) == {"glow → glimmer", "him → me"}


def test_a_word_that_is_right_in_one_place_stays_a_doubt_in_another() -> None:
    text = "{title: T}\n\n[C]you left him apart again\nand sang to him gladly all night\n"
    typo = heard("a", "you left me apart again\nand sang to hin gladly all night")
    right = [heard(b, "and sang to him gladly all night") for b in "bc"]
    _, vouched = correct.words(chordpro.parse(text), [typo, *right])
    assert vouched == []


def test_a_word_next_to_a_corrected_one_is_vouched_for() -> None:
    text = "{title: T}\n\n[C]there in the glow brightshining over the hill\n"
    odd = heard("a", "there in the glimmer brightshunning over the hill")
    right = [heard(b, "there in the glimmer bright shining over the hill") for b in "bc"]
    sheet = chordpro.parse(text)
    _, vouched = correct.words(sheet, [odd, *right])
    assert vouched == ["brightshining"]


def test_a_single_copy_of_the_printed_word_does_not_outweigh_many() -> None:
    text = "{title: T}\n\n[C]there in the glow of morning\n"
    many = [heard(b, "there in the glimmer of morning") for b in "abc"]
    copy = heard("page", "there in the glow of morning")
    assert "glimmer" in fixed(*many, copy, text=text)[0]
    assert "glimmer" not in fixed(*many[:2], copy, text=text)[0]


def test_one_odd_transcription_of_an_artist_is_no_vote_against() -> None:
    text = "{title: T}\n\n[C]you left him apart again\n"
    same = [heard("a", "you left me apart again")] * 3
    odd, page = heard("a", "you left him apart again"), heard("page", "you left me apart again")
    assert "left me" in fixed(*same, odd, page, text=text)[0]
    assert "left him" in fixed(same[0], odd, page, text=text)[0]


def test_a_verse_the_sources_leave_out_is_not_overwritten_by_another() -> None:
    text = "{title: T}\n\n[C]here in my heart tonight\nhere in my head tonight\n"
    lyrics = "here in my head tonight"
    assert fixed(heard("a", lyrics), heard("b", lyrics), text=text)[1] == {}


def test_a_typo_of_the_reference_is_no_doubt() -> None:
    sheet = chordpro.parse("{title: T}\n{artist: S}\n\n[C]asleep on the straw in the night\n")
    typo = heard("a", "asleep on the sraw in the night")
    right = [heard(b, "asleep on the straw in the night") for b in "bc"]
    _, vouched = correct.words(sheet, [typo, *right])
    assert vouched == ["straw"]
    source = {"chosen": True, "reference": {"lyrics": typo.lyrics}}
    assert [f["code"] for f in checks.findings(sheet, [source, {}])] == ["lyrics_differ"]
    assert checks.findings(sheet, [{**source, "vouched": vouched}, {}]) == []


def test_long_repetitive_texts_stay_quick() -> None:
    line = "la la la oh la la\n"
    start = time.monotonic()
    fixed(*[heard(str(i), line * 3000) for i in range(20)], text="{title: T}\n\n" + line * 1000)
    assert time.monotonic() - start < 5


# --- the artist ------------------------------------------------------------------

WIKI = "https://en.wikipedia.org/wiki/Invented_(carol)"
ARTICLE = "Invented is a carol. The words are by Ada Example, the tune is by Bert Sample, 1811."


async def author(answer: dict[str, Any], article: str = ARTICLE) -> correct.Correction | None:
    async def judge(_: str) -> str:
        return json.dumps(answer)

    web = FakeWeb({WIKI: article}, [WIKI])
    return await authors.find(web, judge, "Invented", "", "Misc Christmas", [], print)


async def test_a_placeholder_artist_is_replaced_by_what_a_page_says() -> None:
    quote = "The words are by Ada Example, the tune is by Bert Sample"
    got = await author({"names": ["Ada Example", "Bert Sample"], "quote": quote})
    assert got is not None and got.new == "Ada Example / Bert Sample"
    assert got.old == "Misc Christmas" and got.sources[0]["url"] == WIKI


async def test_an_author_the_page_does_not_name_is_not_taken() -> None:
    assert await author({"names": ["Carl Madeup"], "quote": "by Carl Madeup, 1811"}) is None
    assert await author({"names": ["Carl Madeup"], "quote": "The words are by Ada Example"}) is None
    assert await author({"names": [], "quote": "Invented is a carol."}) is None


async def test_a_traditional_song_is_called_so_when_the_page_says_it() -> None:
    article = "Invented is a traditional carol from the north."
    said = {"names": [], "traditional": True, "quote": "Invented is a traditional carol"}
    got = await author(said, article)
    assert got is not None and got.new == "Traditional"
    assert await author({**said, "quote": "Invented is a carol."}) is None


async def test_the_artist_the_person_named_replaces_the_placeholder_without_a_search() -> None:
    web = FakeWeb({}, [])
    got = await authors.find(web, None, "Invented", "Ada Example", "Misc Christmas", [], print)
    assert got is not None and got.new == "Ada Example" and got.sources == []
    assert web.fetched == []


# --- the whole run ------------------------------------------------------------------


def test_the_sheet_names_each_correction_with_its_source(client: TestClient) -> None:
    page = (
        "[Verse 1]\n[tab][ch]C[/ch]   [ch]G[/ch]\nThe moon is shining on him tonight[/tab]\n"
        "[tab][ch]C[/ch]   [ch]G[/ch]\nEin glaenzendes Licht faellt herein[/tab]\n"
    )
    web = FakeWeb({UG1: ug_page(page, song="Invented", artist="Someone")}, [UG1])
    answer = json.dumps([
        {"id": n, "trackName": "Invented", "artistName": a, "plainLyrics": RIGHT}
        for n, a in ((7, "A"), (8, "B"))
    ])  # fmt: skip

    async def fetch(url: str, markup: bool, built: bool = False) -> dict[str, Any]:
        if url.startswith("https://lrclib.net/"):
            return {"url": url, "text": answer}
        return await FakeWeb.fetch(web, url, markup, built)

    web.fetch = fetch  # type: ignore[method-assign]
    job = Job(uuid.uuid4(), DEV_ADMIN_ID, Request("Invented"))

    async def go() -> str:
        out = await research.research(web, job.request)
        await client.app.state.sheet_research.file(job, out, "de")
        return research.report(out, "de")

    report = client.portal.call(go)
    assert "glaenzendes → glänzendes" in report and "https://lrclib.net/api/get/7" in report
    url = f"/api/sheets/{job.sheet_id}"
    sheet = client.get(url, headers=AUTH).json()
    by = {c["new"]: c for c in sheet["corrections"]}
    assert set(by) == {"me", "glänzendes", "fällt"}
    assert by["me"]["old"] == "him" and by["me"]["kind"] == "word"
    assert [s["url"] for s in by["me"]["sources"]] == [
        "https://lrclib.net/api/get/7",
        "https://lrclib.net/api/get/8",
    ]
    assert "ascii_umlauts" not in [c["code"] for c in sheet["checks"]]
    versions = client.get(f"{url}/history", headers=AUTH).json()["versions"]
    assert [v["number"] for v in versions] == [2, 1] and "him → me" in versions[0]["reason"]
    printed = client.get(f"{url}/history/1", headers=AUTH).json()
    assert "faellt" in printed["chordpro"]
    # the page's text again: what is not in the sheet any more is not claimed
    r = client.post(f"{url}/history/1/restore", headers=AUTH, json={"base_version": 2})
    assert r.status_code == 200, r.text
    assert client.get(url, headers=AUTH).json()["corrections"] == []
