"""The rules of the lab digest (ARCHITECTURE D133 §4, stage 3): what in a digest is a finding. Fixed
rules, no model, pure functions (the run in :mod:`topcoat_hub.lab_digest` hands them the rows).

A finding has a ``kind``, the ``node``, the ``source`` (a log source, ``health`` or ``monitors``), a
``fingerprint`` (what makes it the same finding in the next run), ``evidence`` (the digest id, the
section and the template key or event), ``first_seen`` and ``new``. A fingerprint that was open in
the person's newest earlier digest of the node that read its section is not new again; it closes
when a run that reads the section no longer sees it (an offline run closes nothing).

Kinds for V1: ``new_error_template``, ``error_burst``, ``restart``, ``unhealthy``, ``disk``,
``monitor_down``, ``node_offline``. ``notified`` says whether an inbox item has told the person;
a finding found in the person's quiet hours waits for the first run after them."""

from __future__ import annotations

import re
from datetime import datetime
from statistics import median
from typing import Any

KINDS = (
    "new_error_template",
    "error_burst",
    "restart",
    "unhealthy",
    "disk",
    "monitor_down",
    "node_offline",
)
BURST_FACTOR = 5.0
BURST_RUNS = 24  # the runs a template's usual count is the median of
BURST_MIN_RUNS = 3  # fewer runs with the template: no usual count yet
RESTART_EVENTS = frozenset({"restarted", "exited", "oom_killed", "unit_failed", "unit_restart"})
SECTIONS = ("logs", "health", "monitors")
_DIGITS = re.compile(r"\d+(?:\.\d+)?")


def _ok(sections: dict[str, Any], name: str) -> dict[str, Any] | None:
    sec = sections.get(name)
    if isinstance(sec, dict) and sec.get("status") == "ok" and isinstance(sec.get("data"), dict):
        return sec["data"]
    return None


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _sources(sections: dict[str, Any]) -> list[dict[str, Any]]:
    data = _ok(sections, "logs") or {}
    return [s for s in _list(data.get("sources")) if isinstance(s, dict) and s.get("ok")]


def template_counts(sections: dict[str, Any]) -> dict[tuple[str, str], int]:
    """(source, template key) -> count of one digest's log section."""
    out: dict[tuple[str, str], int] = {}
    for src in _sources(sections):
        for t in _list(src.get("templates")):
            if isinstance(t, dict) and t.get("key"):
                count = t.get("count")
                out[(str(src.get("name")), str(t["key"]))] = count if isinstance(count, int) else 0
    return out


def _all_offline(sections: dict[str, Any]) -> bool:
    secs = [s for s in sections.values() if isinstance(s, dict)]
    return bool(secs) and all(s.get("status") == "offline" for s in secs)


def health_finding(line: str) -> tuple[str, str] | None:
    """(kind, subject) of one ``health.check`` problem line, or ``None`` for a line the log
    section covers better (error lines)."""
    if "error lines in the last" in line:
        return None
    head, _, rest = line.partition(": ")
    if head.startswith("disk "):
        return "disk", head
    if head == "unit failed":
        return "restart", f"{rest.strip()}|unit_failed"
    if head.startswith("container ") or head in ("load", "RAM", "swap"):
        return "unhealthy", head
    return "unhealthy", _DIGITS.sub("N", head)[:80]


def seen(
    node: str,
    digest_id: str,
    sections: dict[str, Any],
    history: list[dict[str, Any]],
    previous: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Every finding this digest shows (without ``new``/``first_seen``). ``history``: the sections
    of the person's earlier digests of this node, newest first (the last 7 days); ``previous``: the
    sections of the digest right before this one, if any. Without any history the log templates are
    the baseline: no template is "new" in a person's first digest of a node."""
    out: list[dict[str, Any]] = []

    def add(
        kind: str,
        source: str,
        subject: str,
        evidence: dict[str, Any],
        text: str,
        params: dict[str, Any] | None = None,
    ) -> None:
        out.append(
            {
                "kind": kind,
                "node": node,
                "source": source,
                "fingerprint": f"{kind}|{node}|{source}|{subject}",
                "evidence": {"digest": digest_id, **evidence},
                "text": text[:200],
                # the parts of ``text`` without its English words: the inbox writes them in the
                # person's language (``text`` stays for the model and older clients)
                "params": params or {},
            }
        )

    seen_keys: set[tuple[str, str]] = set()
    runs: dict[tuple[str, str], list[int]] = {}
    for old in history[:BURST_RUNS]:
        for k, n in template_counts(old).items():
            runs.setdefault(k, []).append(n)
    known: set[str] = set()  # the log sources an earlier digest has read
    for old in history:
        seen_keys |= set(template_counts(old))
        known |= {str(s.get("name")) for s in _sources(old)}

    for src in _sources(sections):
        name = str(src.get("name"))
        for t in _list(src.get("templates")):
            if name not in known:
                # the first digest that reads a source is its baseline, not news: a person's
                # first digest of a node, a new source, a new logs grant, a week of failed reads
                break
            if not isinstance(t, dict) or t.get("level") != "error" or not t.get("key"):
                continue
            key = str(t["key"])
            raw = t.get("count")
            count: int = raw if isinstance(raw, int) else 0
            label = f"{t.get('component') or name}: {t.get('template') or ''}".strip()
            tpl_ev: dict[str, Any] = {"section": "logs", "template": key}
            if (name, key) not in seen_keys:
                add(
                    "new_error_template",
                    name,
                    key,
                    tpl_ev,
                    f"new error {label} (x{count})",
                    {"label": label[:160], "count": count},
                )
                continue
            usual = runs.get((name, key), [])
            if len(usual) >= BURST_MIN_RUNS and count > BURST_FACTOR * max(median(usual), 1):
                add(
                    "error_burst",
                    name,
                    key,
                    tpl_ev,
                    f"{label}: x{count}, usually x{median(usual):g}",
                    {"label": label[:160], "count": count, "usual": f"{median(usual):g}"},
                )
        for e in _list(src.get("events")):
            if not isinstance(e, dict) or e.get("kind") not in RESTART_EVENTS:
                continue
            comp = str(e.get("component") or name)
            ev: dict[str, Any] = {"section": "logs", "event": e.get("kind"), "at": e.get("at")}
            add(
                "restart",
                name,
                f"{comp}|{e.get('kind')}",
                ev,
                f"{comp} {e.get('kind')}",
                {"component": comp[:160], "event": str(e.get("kind"))},
            )

    health = _ok(sections, "health") or {}
    for line in _list(health.get("problems")):
        if not isinstance(line, str):
            continue
        found = health_finding(line)
        if found is None:
            continue
        kind, subject = found
        source = "journal" if kind == "restart" else "health"
        # a failed unit is a restart finding: the inbox writes those from component and event
        params: dict[str, Any] = {"problem": line[:200]}
        if kind == "restart":
            unit, _, event = subject.rpartition("|")
            params = {"component": unit[:160], "event": event}
        add(kind, source, subject, {"section": "health", "problem": line[:200]}, line, params)

    monitors = _ok(sections, "monitors") or {}
    for m in _list(monitors.get("monitors")):
        if isinstance(m, dict) and m.get("status") == "down":
            name = str(m.get("name") or "?")
            add(
                "monitor_down",
                "monitors",
                name,
                {"section": "monitors", "monitor": name},
                name,
                {"monitor": name[:160]},
            )

    if _all_offline(sections) and previous is not None and _all_offline(previous):
        add("node_offline", "node", node, {"section": "node"}, f"{node} offline for two runs")

    # one finding per fingerprint (a failed unit in the journal and in health.check is one)
    unique: dict[str, dict[str, Any]] = {}
    for f in out:
        unique.setdefault(f["fingerprint"], f)
    return list(unique.values())


def open_before(earlier: list[tuple[dict[str, Any], list[Any]]]) -> list[dict[str, Any]]:
    """The findings still open before a new digest. ``earlier``: (sections, findings) of the
    person's earlier digests of the node, newest first. A finding comes from the newest digest that
    read its section: a run that could not (the node offline, a read that failed) does not close it,
    or every open finding would be told again after each offline run."""
    out: list[dict[str, Any]] = []
    for section in SECTIONS:
        for secs, findings in earlier:
            if _ok(secs, section) is None:
                continue
            out += [
                f
                for f in findings
                if isinstance(f, dict) and (f.get("evidence") or {}).get("section") == section
            ]
            break
    if earlier:
        out += [f for f in earlier[0][1] if isinstance(f, dict) and f.get("kind") == "node_offline"]
    return out


def carry(
    found: list[dict[str, Any]], open_before: list[dict[str, Any]], now: datetime
) -> list[dict[str, Any]]:
    """Mark what is new against the findings open in the previous digest; an open one keeps its
    ``first_seen`` and whether it was already told."""
    before = {f.get("fingerprint"): f for f in open_before if isinstance(f, dict)}
    out = []
    for f in found:
        old = before.get(f["fingerprint"])
        if old is None:
            out.append({**f, "new": True, "first_seen": now.isoformat(), "notified": False})
        else:
            out.append(
                {
                    **f,
                    "new": False,
                    "first_seen": old.get("first_seen") or now.isoformat(),
                    "notified": bool(old.get("notified")),
                }
            )
    return out
