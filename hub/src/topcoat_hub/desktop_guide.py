"""Guides: steps the person does themselves, shown on their screen (D131, #318).

A guide is a fixed plan the agent writes and the person confirms on one card ("Show me"): a place
to open, then steps, each a target element, the text the step says and the change that ends it.
Topcoat itself changes nothing in any app. This module checks a plan before a card exists, with the
same rules as the node and the desktop helper (``proto/desktop/guide-cases.json`` keeps the three
alike): the schema ``proto/desktop/guide.schema.json``, a Settings page of
``proto/desktop/settings-pages.json``, a plain local Explorer path, and no target or awaited window
of a program of ``proto/desktop/deny.json`` (``processes``, ``own``) or of a listed browser.
"""

from __future__ import annotations

import functools
import json
import os
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import jsonschema

from .agent_contract import REPO_ROOT

INVALID_PLAN = "invalid_plan"
UNKNOWN_PAGE = "unknown_page"
BAD_PATH = "bad_path"
DENIED_TARGET = "denied_target"
BROWSER_TARGET = "browser_target"
TOO_LARGE = "too_large"
# A plan, as compact UTF-8 JSON, fits easily in the helper's 128 KiB request line with its envelope
# and the node's escaping; the schema alone would allow far more (16 long names in 24 targets).
MAX_PLAN_BYTES = 64 << 10


@dataclass(frozen=True)
class GuideError:
    code: str
    step: int | None = None  # the index of the first step that breaks a rule; None: the schema
    detail: str = ""


@dataclass(frozen=True)
class Page:
    page: str
    sensitive: bool = False
    why: str = ""


def _desktop() -> Path:
    root = os.environ.get("TOPCOAT_PROTO_ROOT")
    return (Path(root) if root else REPO_ROOT / "proto") / "desktop"


def _read(name: str) -> Any:
    return json.loads((_desktop() / name).read_text(encoding="utf-8"))


def _pattern(
    validator: Any, pattern: str, instance: Any, schema: dict[str, Any]
) -> Iterator[jsonschema.ValidationError]:
    """``pattern`` as ECMA-262, Go and Rust read it: a closing ``$`` is the end of the text.
    Python's ``$`` also matches before a final line break, so ``"keepass.exe\\n"`` would pass
    the schema and then miss the deny list."""
    if not validator.is_type(instance, "string"):
        return
    rx = pattern[:-1] + r"\Z" if pattern.endswith("$") and not pattern.endswith(r"\$") else pattern
    if not re.search(rx, instance):
        yield jsonschema.ValidationError(f"{instance!r} does not match {pattern!r}")


_GuideValidator = jsonschema.validators.extend(
    jsonschema.Draft202012Validator, {"pattern": _pattern}
)


@functools.cache
def _validator() -> Any:
    schema = _read("guide.schema.json")
    jsonschema.Draft202012Validator.check_schema(schema)
    return _GuideValidator(schema)


@functools.cache
def pages() -> dict[str, Page]:
    out = {
        p["page"]: Page(p["page"], bool(p.get("sensitive", False)), p.get("why", ""))
        for p in _read("settings-pages.json")["pages"]
    }
    if not out:
        raise ValueError("proto/desktop/settings-pages.json lists no page")
    return out


@functools.cache
def _deny() -> tuple[frozenset[str], frozenset[str]]:
    d = _read("deny.json")
    denied = frozenset(p.lower() for p in [*d["processes"], *d["own"]])
    return denied, frozenset(p.lower() for p in d["browsers"])


_DRIVE = re.compile(r"^[A-Za-z]:\\")
_FORBIDDEN = set('"*?<>|,/:')


def local_path_ok(path: str) -> bool:
    """A plain absolute path on a drive letter: no UNC or device path (Windows would send the
    person's NTLM hash to a server), no stream, no wildcard, no quote or comma (they would break
    ``explorer.exe /select,"…"``), no ``.``/``..``, no segment Windows would rename (a trailing
    dot or space) and no reserved device name (``NUL``, ``COM1.txt``). Whether the drive is a
    local fixed one and the file exists only the helper can tell."""
    if len(path) > 260 or not _DRIVE.match(path):
        return False
    rest = path[3:]
    if any(ord(c) < 0x20 or c in _FORBIDDEN for c in rest):
        return False
    segments = rest.split("\\") if rest else []
    return not any(
        seg in ("", ".", "..") or seg.endswith((".", " ")) or _device(seg) for seg in segments
    )


# Names Windows keeps for devices in every folder, also with an extension ("NUL.txt") and with
# spaces before it ("aux .txt"); Explorer would open the device, not a file.
_DEVICES = frozenset(
    ["CON", "PRN", "AUX", "NUL"]
    + [f"{p}{d}" for p in ("COM", "LPT") for d in [*"123456789", "\u00b9", "\u00b2", "\u00b3"]]
)


def _device(segment: str) -> bool:
    return segment.split(".", 1)[0].rstrip(" ").upper() in _DEVICES


def _windows(step: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield step["target"]["window"]
    expect = step["expect"]
    if "window" in expect:
        yield expect["window"]
    if "target" in expect:
        yield expect["target"]["window"]


def check(plan: Any, deny: Iterable[str] = ()) -> GuideError | None:
    """None when the plan may go on a card; otherwise the first rule it breaks. ``deny`` is the
    node's own list (``config.tools.desktop_deny``): it only lengthens the fixed one."""
    try:
        size = len(json.dumps(plan, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    except (TypeError, ValueError):
        return GuideError(INVALID_PLAN, None, "not JSON")
    if size > MAX_PLAN_BYTES:
        return GuideError(TOO_LARGE, None, f"{size} bytes")
    errors = sorted(_validator().iter_errors(plan), key=lambda e: list(e.absolute_path))
    if errors:
        return GuideError(INVALID_PLAN, None, errors[0].message[:200])
    denied, browsers = _deny()
    denied = denied | {p.lower() for p in deny}
    for i, step in enumerate(plan["steps"]):
        opened = step.get("open")
        if opened and opened["kind"] == "settings" and opened["page"] not in pages():
            return GuideError(UNKNOWN_PAGE, i, opened["page"])
        if opened and opened["kind"] == "explorer_select" and not local_path_ok(opened["path"]):
            return GuideError(BAD_PATH, i)
        for window in _windows(step):
            process = window["process"].lower()
            if process in denied:
                return GuideError(DENIED_TARGET, i, window["process"])
            if process in browsers:
                return GuideError(BROWSER_TARGET, i, window["process"])
    return None


def sensitive_pages(plan: dict[str, Any]) -> list[Page]:
    """The Settings pages of a (checked) plan that change how the PC is secured: the card shows a
    warning line for each."""
    out: list[Page] = []
    for step in plan["steps"]:
        opened = step.get("open")
        if opened and opened["kind"] == "settings":
            page = pages().get(opened["page"])
            if page and page.sensitive and page not in out:
                out.append(page)
    return out


# What the card may show of a name the agent copied from another program: none of the characters
# a step's line refuses (the schema's say pattern, the node's and the helper's tables): C0 and C1
# controls, the line and paragraph separators and Unicode 15.1 category Cf (zero-width, bidi,
# soft hyphen, invisible operators, tags).
HIDDEN_RANGES = (
    (0x0000, 0x001F),
    (0x007F, 0x009F),
    (0x00AD, 0x00AD),
    (0x0600, 0x0605),
    (0x061C, 0x061C),
    (0x06DD, 0x06DD),
    (0x070F, 0x070F),
    (0x0890, 0x0891),
    (0x08E2, 0x08E2),
    (0x180E, 0x180E),
    (0x200B, 0x200F),
    (0x2028, 0x202E),
    (0x2060, 0x206F),
    (0xFEFF, 0xFEFF),
    (0xFFF9, 0xFFFB),
    (0x110BD, 0x110BD),
    (0x110CD, 0x110CD),
    (0x13430, 0x1343F),
    (0x1BCA0, 0x1BCA3),
    (0x1D173, 0x1D17A),
    (0xE0001, 0xE0001),
    (0xE0020, 0xE007F),
)
_HIDDEN = re.compile("[" + "".join(f"\\U{a:08x}-\\U{b:08x}" for a, b in HIDDEN_RANGES) + "]")
# The program a plan's own ``open`` brings up: a step may wait for its window before any read
# could have seen it.
OPENS = {"settings": "systemsettings.exe", "explorer_select": "explorer.exe"}


def hidden(text: str) -> set[str]:
    """The characters of ``text`` a card cannot show (:data:`HIDDEN_RANGES`)."""
    return set(_HIDDEN.findall(text))


def shown(text: str, limit: int = 120) -> str:
    """A name as the card shows it: hidden characters taken out, cut to ``limit``."""
    clean = _HIDDEN.sub("", text).strip()
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


def processes(plan: dict[str, Any]) -> list[str]:
    """Every program a (checked) plan points at or waits for, lower case, in order."""
    out: list[str] = []
    for step in plan["steps"]:
        for window in _windows(step):
            p = window["process"].lower()
            if p not in out:
                out.append(p)
    return out


def opened(plan: dict[str, Any]) -> set[str]:
    """The programs the plan's own ``open`` steps bring up (lower case)."""
    return {OPENS[s["open"]["kind"]] for s in plan["steps"] if s.get("open")}


def _target(t: dict[str, Any]) -> str:
    last = t["path"][-1]
    name = shown(last["name"], 80)
    what = f'{last["control_type"]} "{name}"' if name else last["control_type"]
    return f"{what} in {shown(t['window']['process'], 60)}"


def _expect(e: dict[str, Any]) -> str:
    kind = e["kind"]
    if kind == "appears":
        return f"{_target(e['target'])} appears"
    if kind == "window":
        return f"a {shown(e['window']['process'], 60)} window comes up"
    own = f" ({_target(e['target'])})" if "target" in e else ""
    if kind == "toggled":
        return f"it is switched {e['state']}{own}"
    words = {"gone": "it disappears", "selected": "it is selected", "expanded": "it is expanded"}
    return words.get(kind, "it has the focus") + own


def preview(plan: dict[str, Any]) -> str:
    """Every step of a (checked) plan in plain words, for the card and its hash. The web card
    shows the same plan in the person's language; this text is what the hash covers and what an
    API reader sees."""
    lines: list[str] = []
    for i, step in enumerate(plan["steps"], 1):
        lines.append(f"{i}. {shown(step['say'])}")
        o = step.get("open")
        if o and o["kind"] == "settings":
            lines.append(f"   opens Settings: {o['page']}")
        elif o:
            lines.append(f"   shows in Explorer: {shown(o['path'], 260)}")
        lines.append(f"   points at {_target(step['target'])}")
        lines.append(f"   next when {_expect(step['expect'])}")
    for page in sensitive_pages(plan):
        lines.append(f"Careful: {page.page} changes how this PC is secured. {page.why}".rstrip())
    return "\n".join(lines)
