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
