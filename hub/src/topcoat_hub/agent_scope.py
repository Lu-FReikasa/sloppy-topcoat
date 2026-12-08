"""Claims that something is absent, against the range their evidence searched (U12, gap 4).

"No crash events were found" is only as good as the search behind it. Live U12 2026-12-07: the
question named a crash on the day before, the event reads used their default of the last 24 hours,
both came back empty, and the answer said "no crash events" tagged live. The hub checks the claim
against what it can know of the search: when the question names a date or moment
(``question_time``) and every time-filtered read the claim rests on looked at another range, the
draft goes back once with that range named. It cannot judge filters it does not know, so it says
nothing about those."""

import re
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Any

from topcoat_hub.question_time import Window

Read = tuple[str, dict[str, Any]]

_ABSENCE = re.compile(
    r"\b(?:no|keine?[nmrs]?|nothing|nichts|none)\b(?!\s*[,:;])[^.!?\n]{0,80}?\b(?:found|gefunden|recorded|"
    r"verzeichnet|protokolliert|logged|shown|gezeigt|vorhanden|present|event\w*|entr\w*|"
    r"eintr\w*|ereignis\w*|error\w*|fehler\w*|crash\w*|absturz\w*|abstürz\w*|hinweis\w*)\b"
    r"|\bnot\s+found\b|\bnicht\s+gefunden\b",
    re.I,
)
_REF = re.compile(r"\bE\d+\b")
_SENTENCE = re.compile(r"[^.!?\n]+(?:[.!?](?=\s|$)|$)")
# reads that look at a time range, and what each covers without a since (its default on the
# node). ``None``: without a since it reads the last N lines or rows at any age, so the hub
# cannot tell which time it looked at
TIMED: dict[str, timedelta | None] = {
    "windows.events": timedelta(hours=24),
    "logs.search": timedelta(hours=1),
    "logs.digest": timedelta(hours=24),
    "files.search": None,
    "journal.logs": None,
    "docker.logs": None,
    "compose.logs": None,
    "media.history": None,
}
# reads that take a since/until without a zone, today and yesterday in the node's own local zone
# (windows.events since #777: the PC's clock, like its event times); the others read them as UTC.
# The hub does not know a node's zone; for a Windows PC the person's own zone is the best guess.
# files.search also reads them locally, but often on a server whose zone is UTC: left as UTC.
LOCAL_TIMES = frozenset({"windows.events"})
_DURATION = re.compile(r"^(\d+)\s*([mhdw])$", re.I)
_UNITS = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}


def _utc(at: datetime) -> datetime:
    """A time in UTC without a zone (a time without a zone is taken as UTC already); the
    question's window carries the person's offset (question_time)."""
    return at.astimezone(UTC).replace(tzinfo=None) if at.tzinfo is not None else at


def _when(text: Any, now: datetime, zone: tzinfo | None = None) -> datetime | None:
    """A since/until as the tools read it; ``None`` when the hub cannot tell. ``now`` is UTC
    without a zone; with ``zone``, a time without a zone, today and yesterday are read in it."""
    if not isinstance(text, str) or not text.strip():
        return None
    t = text.strip().lower()
    if m := _DURATION.match(t):
        return now - timedelta(**{_UNITS[m.group(2).lower()]: int(m.group(1))})
    if zone is not None and t in ("today", "yesterday"):
        local = now.replace(tzinfo=UTC).astimezone(zone)
        day = local.date() - timedelta(days=1 if t == "yesterday" else 0)
        return _utc(datetime(day.year, day.month, day.day, tzinfo=zone))
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if t == "today":
        return midnight
    if t == "yesterday":
        return midnight - timedelta(days=1)
    try:
        at = datetime.fromisoformat(t.upper().replace("Z", "+00:00"))
    except ValueError:
        return None
    if at.tzinfo is None and zone is not None:
        at = at.replace(tzinfo=zone)
    return _utc(at)


def searched(
    given: Mapping[str, Any], now: datetime, capability: str, zone: tzinfo | None = None
) -> tuple[datetime, datetime] | None:
    """The range a time-filtered read looked at, in UTC; ``None`` when the hub cannot tell (a
    since it cannot read, or no since on a tool that then reads lines of any age). ``zone`` is
    the node's guessed local zone, used only by the reads in ``LOCAL_TIMES``."""
    local = zone if capability in LOCAL_TIMES else None
    since, until = given.get("since"), given.get("until")
    if since:
        start = _when(since, now, local)
    else:
        default = TIMED.get(capability)
        start = now - default if default is not None else None
    end = _when(until, now, local) if until else now
    if start is None or end is None:
        return None
    return start, end


def missed_range(
    summary: str,
    findings: Iterable[Mapping[str, Any]],
    reads: Mapping[str, Read],
    window: Window | None,
    now: datetime,
) -> str:
    """The note that sends a draft back, or ``""``: a claim of absence whose time-filtered
    evidence never looked at the range the question names."""
    if window is None:
        return ""
    claims: list[tuple[str, list[str]]] = [
        (m.group(0).strip(), _REF.findall(m.group(0))) for m in _SENTENCE.finditer(summary)
    ]
    for f in findings:
        refs = [str(r) for r in f.get("evidence") or [] if isinstance(r, str)]
        claims.append((str(f.get("claim") or ""), refs + _REF.findall(str(f.get("claim") or ""))))
    for text, refs in claims:
        if not _ABSENCE.search(text):
            continue
        timed = {
            r: reads[r]
            for r in (refs or list(reads))
            if r in reads and (reads[r][0] in TIMED or "since" in reads[r][1])
        }
        if not timed:
            continue
        # the person's zone (when the window carries it) stands in for a Windows PC's own zone
        zone = window.since.tzinfo
        read = {r: searched(given, now, cap, zone) for r, (cap, given) in timed.items()}
        ranges = {r: rg for r, rg in read.items() if rg is not None}
        if len(ranges) < len(read):
            continue  # a range the hub cannot read: it does not judge it
        since, until = _utc(window.since), _utc(window.until)
        if any(s < until and e > since for s, e in ranges.values()):
            continue  # one of them looked at the named time
        looked = "; ".join(
            f"[{r}] {timed[r][0]} {rg[0]:%Y-%m-%d %H:%M} to {rg[1]:%Y-%m-%d %H:%M} UTC"
            for r, rg in ranges.items()
        )
        return (
            f'Your answer says something was not there ("{text[:160]}"), but the reads it '
            f"rests on looked at another time: {looked}. The question names {window.named}. "
            f'Search that time (since="{window.since_text()}"'
            f', until="{window.until_text()}" where the tool takes it), or say which range was '
            "searched and that the named time was not."
        )
    return ""
