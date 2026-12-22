"""Inputs a model gets slightly wrong, put right before the call (live Verwaltung data 2026-12-06).

Since node build 0.2.23, docker.logs failed on ``lines: 1000`` (the node takes at most 500) and on a
``pattern`` it does not have. Both cost a step and teach the model nothing it can use. Here:

* ``fit_numbers``: a number above the schema's ``maximum`` (or below its ``minimum``) becomes that
  bound, an empty value of an optional number is left out (the tool's default), a number written
  as text becomes the number. Each change is one note the model reads with the result.
* ``blank_text``: an optional text input that is empty or a model's word for nothing ("null",
  "none", "undefined") is left out, so the tool uses its default (live u-d07c: docker.stats with
  ``container: "null"`` failed, the model's retry with ``""`` failed on the name pattern, and the
  run ended without progress). An enum that names such a word keeps it, and so does a text the
  tool searches for or types (``contains``, ``grep``, ``query``: "null" in a log line is a real
  search); there only an empty value is left out.
* ``logs_reroute``: docker.logs with a text filter is the call logs.search makes; when the same
  node offers logs.search in this run, that call is made instead, with a note.
* ``events_fix``: windows.events with a ``preset`` and the ``log``, ``provider`` or ``ids`` the
  preset sets itself (the node refuses that), or with a ``provider`` that is no event source name
  (live Verwaltung runs: a model wrote its own reasoning, question marks included, into the
  provider): those fields are left out, with a note. Leaving out a filter shows more of the same
  read-only log, never anything another call could not show.
* ``wildcard_fix``: a ``pattern`` with ``.*`` or ``.+`` for a tool that reads it as plain text
  unless ``regex`` is true (live U5 u-v1222: four logs.search calls with ``.*`` read 2000 lines of a
  log full of errors, matched none, and the answer said there were none). Hardly any log line holds
  those characters by themselves, so the call is made with ``regex: true``, which the model may set
  itself. An explicit ``regex: false`` and a pattern that is no regular expression stay, and so
  does a files.search with ``all``: ``regex`` counts for those terms too, so "film (1080p)" would
  match nothing (the node reads a ``.*`` in the pattern as a regular expression there anyway).
* ``until_fix`` (#754): a tool that takes ``since`` but not ``until`` (windows.events and
  media.history on nodes before 0.2.29) refused a call with ``until`` although its intent is
  clear. ``until`` is left out and the note says the read runs from since to now, so later
  entries may be in the answer. A tool that takes ``until`` is left alone.
* ``missing_required``: a call without a text input its schema requires (live U1 u-d08d: three
  files.search calls without ``path``, each refused by the node as invalid_input, and the run ended
  without progress). When the run's earlier calls of the same tool group on the same node that
  brought a result used exactly one value for it, that value is filled in, with a note: the call
  then reads where the run already read. Otherwise the hub refuses the call before it goes out,
  naming the missing input with its schema text, the values the run already used there and, for a
  file tool, files.list (which names the released folders).

Nothing here widens what a call may do: the input only gets narrower or moves to another read-only
capability of the same node that the run already has, and the call then passes every check a
model's own call passes (scope, grants, audit)."""

import math
import re
from typing import Any

_NOTHING = frozenset({"", "null", "none", "undefined", "nil"})
# inputs whose text is searched for, matched or typed: the word "null" there is a real value
_FREE_TEXT = frozenset(
    {"contains", "grep", "query", "find", "name_contains", "value", "text", "pattern", "match"}
)


def blank_text(
    capability: str, call_input: dict[str, Any], schema: Any
) -> tuple[dict[str, Any], list[str]]:
    """The input without its optional text fields that say nothing (see the module text)."""
    props = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(props, dict) or not isinstance(call_input, dict):
        return call_input, []
    required = set(schema.get("required") or [])
    out, notes = dict(call_input), []
    for key, value in call_input.items():
        spec = props.get(key)
        if key in required or not isinstance(spec, dict) or spec.get("type") != "string":
            continue
        if value is not None:
            if not isinstance(value, str):
                continue
            word = value.strip().lower()
            if word and (key in _FREE_TEXT or word not in _NOTHING):
                continue
        if isinstance(spec.get("enum"), list) and value in spec["enum"]:
            continue  # a word the tool itself offers
        del out[key]
        notes.append(f"left out the empty {key}: {capability} without it uses its default")
    return out, notes


def _blank(key: str, value: Any, spec: dict[str, Any]) -> bool:
    """A required text input that says nothing. In a text that is searched for or typed, and as
    a word the schema itself offers, "null" or "none" is a real value (as in blank_text)."""
    if value is None:
        return True
    if not isinstance(value, str):
        return False
    word = value.strip().lower()
    if not word:
        return True
    if key in _FREE_TEXT or (isinstance(spec.get("enum"), list) and value in spec["enum"]):
        return False
    return word in _NOTHING


def missing_required(
    capability: str,
    call_input: dict[str, Any],
    schema: Any,
    earlier: list[tuple[str, dict[str, Any]]],
    offered: list[str],
    fill: bool = True,
) -> tuple[dict[str, Any], list[str], str | None]:
    """The input with a missing required text input filled from the run's own earlier calls, its
    notes, and a refusal when one stays missing (see the module text). ``earlier`` are the
    (capability, input) of the run's calls on this node that brought a result, oldest first;
    ``offered`` the capabilities the run has on this node. ``fill`` False (a call that changes
    something) never fills: a change goes only where the model itself aimed it, so it is refused
    with the values the run used instead."""
    props = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(props, dict) or not isinstance(call_input, dict):
        return call_input, [], None
    required = [k for k in schema.get("required") or [] if isinstance(k, str)]
    missing = [
        k
        for k in required
        if isinstance(props.get(k), dict)
        and props[k].get("type") == "string"
        and _blank(k, call_input.get(k), props[k])
    ]
    if not missing:
        return call_input, [], None
    group = capability.split(".", 1)[0] + "."
    out, notes, left = dict(call_input), [], []
    for key in missing:
        used: list[str] = []
        for cap, inp in earlier:
            value = inp.get(key) if cap.startswith(group) and isinstance(inp, dict) else None
            if isinstance(value, str) and value.strip() and value.strip() not in used:
                used.append(value.strip())
        if fill and len(used) == 1:
            out[key] = used[0]
            notes.append(
                f"added {key}={used[0]!r}: {capability} needs a {key} and this run read there"
            )
            continue
        text = " ".join(str(props[key].get("description") or "").split())[:200]
        line = f"{capability} needs the input {key!r}" + (f" ({text})" if text else "")
        if used:
            shown = ", ".join(repr(u[:200]) for u in used[:8])
            line += f"; this run used {shown} on this node"
        left.append(line)
    if not left:
        return out, notes, None
    refusal = "The call was not sent: " + "; ".join(left) + "."
    if group == "files." and "files.list" in offered and capability != "files.list":
        refusal += " files.list without a path names the released folders."
    return out, notes, refusal


_NOT_TIMED = ("github.", "web.", "repo.", "project.")


def time_window(
    capability: str, call_input: dict[str, Any], schema: Any, window: Any
) -> tuple[dict[str, Any], list[str]]:
    """The time range the question names (``question_time.Window``), for a call to a time-filtered
    read that gives none: without it the tool reads its default (often the last 24 hours) and a
    look a day later finds nothing (live U12: a crash the question dated was "not found"). The
    model's own since or until always wins."""
    props = schema.get("properties") if isinstance(schema, dict) else None
    if window is None or not isinstance(props, dict) or not isinstance(call_input, dict):
        return call_input, []
    if capability.startswith(_NOT_TIMED):
        return call_input, []  # code and the web: a date in the question is no log window
    if "since" not in props or call_input.get("since") or call_input.get("until"):
        return call_input, []
    out = {**call_input, "since": window.since_text()}
    added = f"since={out['since']}"
    if "until" in props:
        out["until"] = window.until_text()
        added += f", until={out['until']}"
    return out, [f"added {added}: the question names {window.named}"]


# keys a model uses for a text filter of docker.logs
_FILTER_KEYS = ("pattern", "grep", "filter", "search", "query", "text", "match")
# what logs.search takes from a docker.logs call besides the pattern
_KEPT_FOR_SEARCH = ("since", "until", "regex")


def fit_numbers(
    capability: str, call_input: dict[str, Any], schema: Any
) -> tuple[dict[str, Any], list[str]]:
    props = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(props, dict):
        return call_input, []
    required = set(schema.get("required") or [])
    out, notes = dict(call_input), []
    for key, value in call_input.items():
        spec = props.get(key)
        if not isinstance(spec, dict) or spec.get("type") not in ("integer", "number"):
            continue
        whole = spec["type"] == "integer"
        if isinstance(value, bool):
            continue
        if value is None or (isinstance(value, str) and not value.strip()):
            if key not in required:
                del out[key]
                notes.append(f"left out the empty {key}: the default of {capability} is used")
            continue
        if isinstance(value, str):
            try:
                number: float = float(value.strip())
            except ValueError:
                continue  # not a number: the tool refuses it with its own words
            if not math.isfinite(number):
                continue  # "nan", "inf", "1e400": no bound fits, the tool refuses it
            if whole and number != int(number):
                continue
            value = int(number) if whole else number
            out[key] = value
        if not isinstance(value, (int, float)):
            continue
        top, bottom = spec.get("maximum"), spec.get("minimum")
        if isinstance(top, (int, float)) and value > top:
            out[key] = top
            notes.append(f"{key} {value} is more than {capability} takes: {top} used")
        elif isinstance(bottom, (int, float)) and value < bottom:
            out[key] = bottom
            notes.append(f"{key} {value} is less than {capability} takes: {bottom} used")
    return out, notes


def logs_reroute(
    node: str, capability: str, call_input: dict[str, Any], tools: list[dict[str, Any]]
) -> tuple[str, dict[str, Any], str] | None:
    """docker.logs with a text filter as the logs.search call of the same node, or None (no
    filter, a filter docker.logs knows, or no logs.search on that node in this run)."""
    if capability != "docker.logs" or not isinstance(call_input, dict):
        return None
    docker = next(
        (t for t in tools if t.get("node") == node and t.get("capability") == capability), None
    )
    known = ((docker or {}).get("input_schema") or {}).get("properties") or {}
    key = next(
        (
            k
            for k in _FILTER_KEYS
            if k not in known and isinstance(call_input.get(k), str) and call_input[k].strip()
        ),
        None,
    )
    if key is None:
        return None
    if not any(t.get("node") == node and t.get("capability") == "logs.search" for t in tools):
        return None
    search: dict[str, Any] = {"pattern": call_input[key].strip()[:100], "where": "containers"}
    container = call_input.get("container")
    if isinstance(container, str) and container.strip():
        search["container"] = container.strip()
    for k in _KEPT_FOR_SEARCH:
        if k in call_input:
            search[k] = call_input[k]
    note = (
        f"docker.logs has no text filter; this is the call that has one: logs.search "
        f"{search} on {node}"
    )
    if "since" not in search:
        note += " (it looks back 1 h; give since for longer)"
    return "logs.search", search, note


def until_fix(
    capability: str, call_input: dict[str, Any], schema: Any
) -> tuple[dict[str, Any], list[str]]:
    """The input without an ``until`` its tool does not take (see the module text)."""
    props = schema.get("properties") if isinstance(schema, dict) else None
    if (
        not isinstance(props, dict)
        or not isinstance(call_input, dict)
        or "until" not in call_input
        or "until" in props
        or "since" not in props
    ):
        return call_input, []
    out = dict(call_input)
    until = out.pop("until")
    if until in (None, ""):
        return out, []
    # the model's own text: cut like the node's 40-character until, never echoed at length
    shown = until[:40] if isinstance(until, str) else "(not a time)"
    return out, [
        f"left out until {shown!r}: {capability} on this node takes since but no until, so it "
        "read from since to now; entries after that time can be in the answer, check their times"
    ]


# what the node takes as a provider (cap_winread.go): letters, digits, space, . _ - *, max 100
_PROVIDER = re.compile(r"[A-Za-z0-9 ._*-]{1,100}")
_PRESET_SETS = ("log", "provider", "ids")
# the node's preset enum; an unknown preset is left for the node to refuse, with the fields as given
_PRESETS = {"app_crash", "kernel_power", "system_crash", "disk", "wlan", "windows_update"}


_WILDCARD = re.compile(r"(?<!\\)\.[*+]")


def wildcard_fix(
    capability: str, call_input: dict[str, Any], schema: dict[str, Any] | None
) -> tuple[dict[str, Any], list[str]]:
    """A pattern with ``.*`` read as the regular expression it is (see the module text)."""
    properties = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(properties, dict) or not isinstance(call_input, dict):
        return call_input, []
    pattern = call_input.get("pattern")
    if "regex" not in properties or call_input.get("regex") is not None:
        return call_input, []
    if call_input.get("all"):  # further terms, written as plain text: regex would change them too
        return call_input, []
    if not isinstance(pattern, str) or not _WILDCARD.search(pattern):
        return call_input, []
    try:
        re.compile(pattern)
    except (re.error, OverflowError, RecursionError):  # the last two: a huge count, deep nesting
        return call_input, []
    note = f"{capability} reads pattern as plain text unless regex is true; set regex=true for .*"
    return {**call_input, "regex": True}, [note]


def events_fix(capability: str, call_input: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """windows.events without the fields its node would refuse (see the module text)."""
    if capability != "windows.events" or not isinstance(call_input, dict):
        return call_input, []
    out, notes = dict(call_input), []
    preset = out.get("preset")
    if isinstance(preset, str) and preset in _PRESETS:  # a list or object preset is unhashable
        dropped = [k for k in _PRESET_SETS if out.get(k) not in (None, "", [])]
        for k in _PRESET_SETS:
            out.pop(k, None)
        if dropped:
            notes.append(f"left out {', '.join(dropped)}: the preset {preset} sets them itself")
        return out, notes
    provider = out.get("provider")
    if provider is not None and not (isinstance(provider, str) and _PROVIDER.fullmatch(provider)):
        del out["provider"]
        if isinstance(provider, str) and provider.strip():
            notes.append(
                "left out the provider: it is no event source name (letters, digits, space and "
                ". _ - * only, e.g. Microsoft-Windows-Kernel-Power); filter words with contains"
            )
    return out, notes
