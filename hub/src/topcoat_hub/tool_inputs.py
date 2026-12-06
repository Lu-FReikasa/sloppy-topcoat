"""Inputs a model gets slightly wrong, put right before the call (live Verwaltung data 2026-12-06).

Since node build 0.2.23, docker.logs failed on ``lines: 1000`` (the node takes at most 500) and on a
``pattern`` it does not have. Both cost a step and teach the model nothing it can use. Here:

* ``fit_numbers``: a number above the schema's ``maximum`` (or below its ``minimum``) becomes that
  bound, an empty value of an optional number is left out (the tool's default), a number written
  as text becomes the number. Each change is one note the model reads with the result.
* ``logs_reroute``: docker.logs with a text filter is the call logs.search makes; when the same
  node offers logs.search in this run, that call is made instead, with a note.

Nothing here widens what a call may do: the input only gets narrower or moves to another read-only
capability of the same node that the run already has, and the call then passes every check a
model's own call passes (scope, grants, audit)."""

import math
from typing import Any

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
