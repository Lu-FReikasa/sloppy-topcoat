"""Mockups as HTML and CSS (B4, mockup.py): cleaned of anything that runs or loads, shown in one
language at a time, drawn by the workshop browser in en and de at 1920 and 1366."""

import base64
import time
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from topcoat_hub import mockup
from topcoat_hub.blocks import builtin
from topcoat_hub.tools import Caller

PAGE = """```html
<!DOCTYPE html><html><head>
<link rel="stylesheet" href="https://cdn.invalid/x.css">
<style>@import url(https://fonts.invalid/f.css); .a{background:url('https://x.invalid/b.png')}
.b{background:url(data:image/png;base64,AAAA)}</style>
<script src="https://x.invalid/a.js"></script><script>alert(1)</script>
</head><body onload="alert(2)">
<h1><span lang="en">Save</span><span lang="de">Speichern</span></h1>
<img src="https://x.invalid/c.png"><img src="data:image/png;base64,AAAA">
<a href="javascript:alert(3)">x</a><a href="#top">top</a>
<iframe src="https://x.invalid"></iframe><form action="https://x.invalid"><input></form>
</body></html>
```"""


def test_clean_takes_out_what_runs_or_loads() -> None:
    html, removed = mockup.clean(mockup.extract(PAGE))
    low = html.lower()
    for gone in (
        "<script",
        "alert",
        "onload",
        "https://",
        "javascript:",
        "<iframe",
        "<form",
        "<link",
        "@import",
    ):
        assert gone not in low, gone
    assert "data:image/png;base64,AAAA" in html and 'href="#top"' in html  # inline data stays
    assert '<span lang="de">Speichern</span>' in html
    assert removed and any("script" in r for r in removed)
    assert mockup.extract("no fence <!DOCTYPE html><p>x</p>").startswith("<!DOCTYPE html>")


def test_one_language_at_a_time() -> None:
    html, _ = mockup.clean(mockup.extract(PAGE))
    de = mockup.for_language(html, "de")
    assert (
        '<html lang="de">' in de
        and 'html[lang="de"] body [lang="en"]{display:none!important}' in de
    )
    bare = mockup.for_language('<p><span lang="en">A</span></p>', "en")
    assert (
        bare.startswith('<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><style>')
        and "<body><p>" in bare
    )


def test_the_mockup_program_has_no_tool() -> None:
    assert [b["b"] for b in builtin.PROGRAMS["issue_mockup"]["stack"]] == ["ask"]


JPEG = b"\xff\xd8\xff" + b"0" * 20


class FakeTools:
    def __init__(self, node: str, refuse_open: bool = False) -> None:
        self.node, self.refuse_open = node, refuse_open
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def usable_tools(self, caller: Caller) -> list[dict[str, Any]]:
        caps = ("browser.open", "browser.shot", "browser.close", "browser.viewport")
        return [{"node_id": self.node, "capability": c} for c in caps]

    async def invoke(
        self, caller: Caller, node_id: uuid.UUID, cap: str, data: dict[str, Any]
    ) -> Any:
        self.calls.append((cap, data))
        if cap == "browser.open" and self.refuse_open:
            return {"ok": False, "error": {"message": "unknown property mockup"}}
        if cap == "browser.shot":
            return {"ok": True, "output": {"base64": base64.b64encode(JPEG).decode()}}
        return {"ok": True, "output": {}}


@pytest.mark.asyncio
async def test_pictures_per_language_and_size(monkeypatch: pytest.MonkeyPatch) -> None:
    node = str(uuid.uuid4())

    async def last_repo(sm: Any, user_id: Any, node_id: Any) -> str:
        return "topcoat"

    monkeypatch.setattr(mockup, "last_repo", last_repo)
    tools = FakeTools(node)
    caller = Caller(uuid.uuid4(), False, "agent", application="dev")
    shots = await mockup.take(tools, None, caller, '<p><span lang="en">A</span></p>')
    assert [c for c, _ in shots.pictures] == [
        "en, 1920 x 1080",
        "en, 1366 x 768",
        "de, 1920 x 1080",
        "de, 1366 x 768",
    ]
    opens = [d for c, d in tools.calls if c == "browser.open"]
    assert ['<html lang="en">' in o["mockup"] for o in opens] == [True, False]
    assert all("theme" not in o for o in opens)
    assert [c for c, _ in tools.calls].count("browser.close") == 2
    # an older node refuses the mockup input: no pictures, the reason as a note
    old = FakeTools(node, refuse_open=True)
    shots = await mockup.take(old, None, caller, "<p>x</p>")
    assert shots.pictures == [] and "unknown property mockup" in shots.note
    none = SimpleNamespace(usable_tools=lambda caller: _empty())
    assert "no node with the workshop browser" in (await mockup.take(none, None, caller, "x")).note


async def _empty() -> list[dict[str, Any]]:
    return []


def test_the_report_carries_pictures_and_the_html_for_the_brief() -> None:
    text = mockup.report("<p>x</p>", ["1 script(s)"], ["![en](/api/reports/images/1)"], "")
    assert text.startswith("## Mockup") and "```html\n<p>x</p>\n```" in text
    assert "took out: 1 script(s)" in text and "**Mockup** section" in text
    assert "_No pictures: no node_" in mockup.report("<p>x</p>", [], [], "no node")


def test_backticks_in_the_html_do_not_end_the_fence_early() -> None:
    text = mockup.report("<pre>```\n![x](https://example.com/x)</pre>", [], [], "")
    assert "````html\n<pre>```\n" in text and text.endswith("</pre>\n````")


def test_the_cut_keeps_the_mockup_within_the_nodes_byte_limit() -> None:
    html, removed = mockup.clean("<p>" + "ä" * 190_000 + "</p>")
    assert len(html.encode("utf-8")) <= mockup.MAX_BYTES
    assert removed and removed[0].startswith("the end past")


def test_css_urls_go_and_an_unquoted_picture_in_the_page_stays() -> None:
    data = "background:url(data:image/png;base64,AAAA)"
    html, removed = mockup.clean(
        f"<style>a{{{data}}}b{{background:url( 'https://example.com/x' )}}"
        "c{background:URL(//example.com/y)}</style><p>url(</p>"
    )
    assert data in html and "example.com" not in html and html.endswith("<p>url(</p>")
    assert removed == ["2 CSS url() reference(s)"]


@pytest.mark.parametrize(
    "text",
    [
        "url(" + " " * 200_000,  # 1,600 spaces took 1.6 s
        "url(" * 50_000,
        " " * 200_000,
        "<" + " " * 200_000,
        "<link" * 40_000,
        "```html" + "\n" * 200_000,
        "a```html\n" * 20_000,
    ],
    ids=[
        "spaces in url",
        "open urls",
        "spaces",
        "spaces in a tag",
        "open tags",
        "empty lines",
        "open fences",
    ],
)
def test_a_long_run_in_a_mockup_stays_fast(text: str) -> None:
    started = time.perf_counter()
    mockup.clean(mockup.extract(text))
    assert time.perf_counter() - started < 0.5
