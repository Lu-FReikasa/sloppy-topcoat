"""What a research must not do silently: trust the wrong reference, choose from ruled-out sources,
lose what a page said, or keep a page's noise in the sheet (invented texts only)."""

import asyncio
import json
import uuid
from typing import Any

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
