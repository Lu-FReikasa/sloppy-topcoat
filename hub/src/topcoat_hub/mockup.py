"""Mockups of a screen as HTML and CSS (B4, local-first workflow, docs/WORKFLOW-LOCAL.md).

A local model writes a mockup of the screen an issue's brief asks for as one HTML document with its
CSS inline (program ``issue_mockup``; no image generation, struck 2026-12-07). The hub cleans it
(:func:`clean`), and the dev node's workshop browser draws it, in English and German, at 1920 x 1080
and 1366 x 768 (the sizes and languages of ``npm run overlay-layout``); the pictures go into the
issue's result, next to the HTML, which the person can put into the brief's Mockup section.

Read-only and sandboxed like the workshop preview of a theme (theme_preview.py): the browser runs in
a container without network, refuses every request that is not the page itself, and serves the
mockup with a Content-Security-Policy that allows no script and nothing from outside. The hub also
takes scripts, event handlers and outside references out of the HTML before it is sent, so the
mockup stays a picture of a screen even where one of those layers is missing.

The two languages: the model writes each visible text twice, ``<span lang="en">…</span><span
lang="de">…</span>``; :func:`for_language` sets the document's language and hides the other one."""

from __future__ import annotations

import base64
import binascii
import logging
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from topcoat_hub.theme_preview import (
    CLOSE,
    OPEN,
    SHOT,
    VIEWPORT,
    _call,
    _error,
    _output,
    browser_node,
    last_repo,
)
from topcoat_hub.tools import Caller

log = logging.getLogger(__name__)

MAX_CHARS = 200_000
# the node takes at most 256 KiB of mockup (browser.open); the language style is added after the cut
MAX_BYTES = 250_000
LANGS = ("en", "de")
SIZES = ((1920, 1080), (1366, 768))

# These patterns read up to 200,000 characters of a model's text: where two repeats that can match
# the same characters meet, a long run of spaces stops the whole hub.
_FENCE = re.compile(r"```(?:html)?[^\S\n]*\n(.*?)\n```", re.S | re.I)
_SCRIPT = re.compile(r"<script\b.*?(</script\s*>|$)", re.S | re.I)
_DANGEROUS_TAGS = re.compile(
    r"<\s*(?:/\s*)?(script|iframe|frame|frameset|object|embed|applet|base|link|meta|form|portal)\b[^>]*>",
    re.I,
)
_HANDLER = re.compile(r"""(?<!\s)\s+on[a-z]+\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)""", re.I)
# a reference that leaves the page: http(s), protocol-relative, javascript:, file:, and the CSS ways
# to load something (url() of a non-data URL, @import)
_OUTSIDE_ATTR = re.compile(
    r"""\s(src|href|srcset|action|formaction|poster|background|xlink:href)\s*=\s*"""
    r"""("[^"]*"|'[^']*'|[^\s>]+)""",
    re.I,
)
_CSS_URL = re.compile(r"url\((?!data:)[^)]*\)", re.I)
_IMPORT = re.compile(r"@import\b[^;]*;?", re.I)


@dataclass
class Shots:
    pictures: list[tuple[str, bytes]] = field(default_factory=list)  # caption, JPEG
    note: str = ""


def extract(text: str) -> str:
    """The HTML document of a model's answer (inside a fence, or the answer itself)."""
    # up to the last closing fence: behind it every opening would be read to the end of the text
    m = _FENCE.search(text, 0, text.rfind("\n```") + 4)
    html = (m.group(1) if m else text).strip()
    start = html.lower().find("<!doctype")
    if start < 0:
        start = html.lower().find("<html")
    return html[start:] if start > 0 else html


def clean(html: str) -> tuple[str, list[str]]:
    """The mockup without anything that runs or loads: scripts, frames, forms, links, event
    handlers, outside references in attributes and CSS. Returns the HTML and what was taken out."""
    removed: list[str] = []

    def count(pattern: re.Pattern[str], text: str, what: str, by: str = "", last: str = "") -> str:
        # ``last``: what a match ends with. Behind the last one nothing matches, and every opening
        # there would be read to the end of the text
        end = text.rfind(last) + 1 if last else len(text)
        out, n = pattern.subn(by, text[:end])
        if n:
            removed.append(f"{n} {what}")
        return out + text[end:]

    html = html.replace("\r\n", "\n")
    cut = html[:MAX_CHARS]
    data = cut.encode("utf-8")
    if len(data) > MAX_BYTES:  # German text, symbols: a character can take several bytes
        cut = data[:MAX_BYTES].decode("utf-8", "ignore")
    if len(cut) < len(html):
        html = cut
        removed.append(f"the end past {len(cut)} characters")
    html = count(_SCRIPT, html, "script(s)")
    html = count(_DANGEROUS_TAGS, html, "frame, form, link or meta tag(s)", last=">")
    html = count(_HANDLER, html, "event handler(s)")

    def attr(m: re.Match[str]) -> str:
        value = m.group(2).strip("\"'").strip().lower()
        if value.startswith("data:image/") or value.startswith("#") or value == "":
            return m.group(0)
        return ""

    before = html
    html = _OUTSIDE_ATTR.sub(attr, html)
    if html != before:
        removed.append("outside reference(s)")
    html = count(_CSS_URL, html, "CSS url() reference(s)", "none", last=")")
    html = count(_IMPORT, html, "CSS @import(s)")
    return html, removed


def for_language(html: str, lang: str) -> str:
    """The document in one language: ``<html lang>`` set, the texts of the other language hidden."""
    other = [x for x in LANGS if x != lang]
    style = (
        "<style>"
        + "".join(f'html[lang="{lang}"] body [lang="{o}"]{{display:none!important}}' for o in other)
        + "</style>"
    )
    if re.search(r"<html\b", html, re.I):
        html = re.sub(r"<html\b[^>]*>", f'<html lang="{lang}">', html, count=1, flags=re.I)
    else:
        html = f'<!DOCTYPE html><html lang="{lang}"><head><meta charset="utf-8"></head>' + (
            f"<body>{html}</body></html>"
        )
    if re.search(r"</head\s*>", html, re.I):
        return re.sub(r"</head\s*>", style + "</head>", html, count=1, flags=re.I)
    return re.sub(r"(<html\b[^>]*>)", r"\1<head>" + style + "</head>", html, count=1, flags=re.I)


def report(html: str, removed: list[str], pictures: list[str], note: str) -> str:
    """The mockup as the issue's result: the pictures, then the HTML for the brief."""
    parts = ["## Mockup"]
    if pictures:
        parts.append("\n\n".join(pictures))
    if note:
        parts.append(f"_No pictures: {note}_" if not pictures else f"_{note}_")
    if removed:
        parts.append("_The hub took out: " + ", ".join(removed) + "._")
    # a fence longer than any run of backticks in the HTML, so the page cannot end it early
    fence = "`" * max(3, max((len(r) for r in re.findall(r"`+", html)), default=0) + 1)
    parts.append(
        "Put the HTML below into the brief's **Mockup** section (or a link to this result).\n\n"
        + fence
        + "html\n"
        + html.strip()
        + "\n"
        + fence
    )
    return "\n\n".join(parts)


async def take(tools: Any, sm: Any, caller: Caller, html: str) -> Shots:
    """Open the workshop browser on the mockup once per language, take a picture per size, close it
    again (also on failure). No node with the browser, or a refusal, leaves a note instead."""
    node = browser_node(await tools.usable_tools(caller))
    if node is None:
        return Shots(note="no node with the workshop browser for this person")
    node_id = uuid.UUID(node)
    repo = await last_repo(sm, caller.user_id, node_id)
    if repo is None:
        return Shots(note="no workshop repository known on the browser's node")
    out = Shots()
    for lang in LANGS:
        opened = await _call(
            tools, caller, node_id, OPEN, {"repo": repo, "mockup": for_language(html, lang)}
        )
        if not opened.get("ok", True):
            out.note = f"the browser did not open: {_error(opened)}"
            break
        try:
            for width, height in SIZES:
                caption = f"{lang}, {width} x {height}"
                res = await _call(
                    tools, caller, node_id, VIEWPORT, {"width": width, "height": height}
                )
                if not res.get("ok", True):
                    out.note = f"{caption}: {_error(res)}"
                    continue
                res = await _call(tools, caller, node_id, SHOT, {"scale": 0.6})
                if not res.get("ok", True):
                    out.note = f"{caption}: {_error(res)}"
                    continue
                try:
                    data = base64.b64decode(str(_output(res).get("base64") or ""), validate=True)
                except (binascii.Error, ValueError):
                    data = b""
                if data[:3] == b"\xff\xd8\xff":  # a JPEG, nothing else is kept
                    out.pictures.append((caption, data))
                else:
                    out.note = f"{caption}: the node sent no picture"
        finally:
            closed = await _call(tools, caller, node_id, CLOSE, {})
            if not closed.get("ok", True):  # the idle limit ends it anyway
                log.warning("browser.close after the mockup pictures: %s", _error(closed))
    return out
