"""The time a question names ("am 6. Dezember 2026 gegen 14:47", "Dec 6 at 2:47 pm", "2026-12-06
14:47"), as the window a time-filtered read should look at.

Live U12 2026-12-07: the question named the crash time, the read tools default to the last 24 hours,
and a run a day later found nothing and said so. Which window to search must not depend on the
model choosing one: the hub fills it where a call leaves it out (``tool_inputs.time_window``) and
the known-shape checks use it. The person names their own wall clock: the agent loop passes their
zone (their own, else the hub's), and the window then carries its offset, because most node reads
take a time without a zone as UTC (only files.search reads it in the node's zone)."""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo

_MONTHS = {
    "jan": 1, "januar": 1, "january": 1, "jänner": 1,
    "feb": 2, "februar": 2, "february": 2,
    "mär": 3, "mar": 3, "märz": 3, "maerz": 3, "march": 3,
    "apr": 4, "april": 4,
    "mai": 5, "may": 5,
    "jun": 6, "juni": 6, "june": 6,
    "jul": 7, "juli": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "okt": 10, "oct": 10, "oktober": 10, "october": 10,
    "nov": 11, "november": 11,
    "dez": 12, "dec": 12, "dezember": 12, "december": 12,
}  # fmt: skip
# a month word ends there: "3 junk files", "10 Mails" and "2 decoders" name no month
_MONTH = "(?:" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")(?![^\W\d_])"
_YEAR = r"(?:,?\s*(\d{4}))?"
_DATES = (
    # 2026-12-06
    (re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)"), ("y", "m", "d")),
    # 6.12.2026, 06.12. (the dot after the month is needed: "1.2.3" or "6.12" is a version)
    (re.compile(r"(?<![\d.])(\d{1,2})\.(\d{1,2})\.(?:(\d{4}))?(?![\d.])"), ("d", "m", "y")),
    # 6. Dezember 2026, 6 December, 6th of December
    (
        re.compile(rf"\b(\d{{1,2}})(?:\.|st|nd|rd|th)?\s+(?:of\s+)?({_MONTH})\.?{_YEAR}", re.I),
        ("d", "M", "y"),
    ),
    # December 6, 2026; Dec 6th
    (re.compile(rf"\b({_MONTH})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b{_YEAR}", re.I), ("M", "d", "y")),
)
# 14:47, 14.47 Uhr, 2:47 pm, 14 Uhr (with a dot only before "Uhr": "Kernel 6.12" is no time)
_CLOCK = re.compile(
    r"(?<![\d:.])(\d{1,2})(?:([:.])(\d{2}))?\s*(uhr|am|pm|a\.m\.|p\.m\.)?(?![\d.:])", re.I
)
# a number after these words is a version, not a date ("Kernel 6.12.", "Treiber 5.10.")
_VERSION_BEFORE = re.compile(
    r"\b(?:v|version|kernel|release|driver|treiber|firmware|bios|update|build)\s*$", re.I
)

BEFORE = timedelta(hours=1)  # a named moment: from an hour before it
AFTER = timedelta(hours=1)  # to an hour after it (the logs of a crash come right after it)


@dataclass(frozen=True)
class Window:
    since: datetime
    until: datetime
    named: str  # what the question named, for the note ("2026-12-06 14:47", "2026-12-06")
    # since and until carry the person's zone when the caller knows it, so the node reads them
    # right: most node reads take a time without a zone as UTC (tools/input.go parseWhen)

    def since_text(self) -> str:
        return self.since.isoformat(timespec="seconds")

    def until_text(self) -> str:
        return self.until.isoformat(timespec="seconds")


def named_window(
    question: str, today: date | None = None, zone: tzinfo | None = None
) -> Window | None:
    """The window around the date (and time) the question names; ``None`` without a date. A date
    without a year is the last one up to today; a date alone is that whole day. The person means
    their own wall clock: with ``zone`` the window carries it (an offset in the texts)."""
    today = today or (datetime.now(zone).date() if zone else date.today())
    for pattern, order in _DATES:
        for m in pattern.finditer(question):
            day = _date(m, order, today)
            if day is None or _VERSION_BEFORE.search(question[: m.start()]):
                continue
            if order[0] == "M" and m.group(1) == "may":
                continue  # "it may 3 times fail": the verb, a month is written "May 3"
            clock = _clock(question[m.end() : m.end() + 40]) or _clock(
                question[max(0, m.start() - 25) : m.start()]
            )
            if clock is None:
                start = datetime(day.year, day.month, day.day, tzinfo=zone)
                return Window(start, start + timedelta(days=1), day.isoformat())
            at = datetime(day.year, day.month, day.day, *clock, tzinfo=zone)
            return Window(at - BEFORE, at + AFTER, at.strftime("%Y-%m-%d %H:%M"))
    return None


def _date(m: re.Match[str], order: tuple[str, ...], today: date) -> date | None:
    parts = dict(zip(order, m.groups(), strict=True))
    try:
        month = _MONTHS[parts["M"].lower()] if "M" in parts else int(parts["m"])
        day, year = int(parts["d"]), int(parts["y"]) if parts.get("y") else None
        if year is None:
            found = date(today.year, month, day)
            return found if found <= today else date(today.year - 1, month, day)
        return date(year, month, day)
    except (KeyError, ValueError):
        return None


def _clock(text: str) -> tuple[int, int] | None:
    for m in _CLOCK.finditer(text):
        hour, minute, mark = int(m.group(1)), int(m.group(3) or 0), (m.group(4) or "").lower()
        if not m.group(3) and not mark:
            continue  # a bare number is no time ("6", "2026")
        if m.group(2) == "." and mark != "uhr":
            continue  # "6.12" without "Uhr" is a version or a date, not a time
        if mark.startswith("p") and hour < 12:
            hour += 12
        elif mark.startswith("a") and hour == 12:
            hour = 0
        if hour < 24 and minute < 60:
            return hour, minute
    return None
