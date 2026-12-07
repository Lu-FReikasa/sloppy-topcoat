"""The time a question names ("am 6. Dezember 2026 gegen 14:47", "Dec 6 at 2:47 pm", "2026-12-06
14:47"), as the window a time-filtered read should look at.

Live U12 2026-12-07: the question named the crash time, the read tools default to the last 24 hours,
and a run a day later found nothing and said so. Which window to search must not depend on the
model choosing one: the hub fills it where a call leaves it out (``tool_inputs.time_window``) and
the known-shape checks use it. The times stay without a zone: the person and the node read them in
their local time, as the node reads time stamps without a zone."""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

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
_MONTH = "|".join(sorted(_MONTHS, key=len, reverse=True))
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
# 14:47, 14.47 Uhr, 2:47 pm, 14 Uhr
_CLOCK = re.compile(
    r"(?<![\d:.])(\d{1,2})(?:[:.](\d{2}))?\s*(uhr|am|pm|a\.m\.|p\.m\.)?(?![\d.:])", re.I
)

BEFORE = timedelta(hours=1)  # a named moment: from an hour before it
AFTER = timedelta(hours=1)  # to an hour after it (the logs of a crash come right after it)


@dataclass(frozen=True)
class Window:
    since: datetime
    until: datetime
    named: str  # what the question named, for the note ("2026-12-06 14:47", "2026-12-06")

    def since_text(self) -> str:
        return self.since.isoformat(timespec="seconds")

    def until_text(self) -> str:
        return self.until.isoformat(timespec="seconds")


def named_window(question: str, today: date | None = None) -> Window | None:
    """The window around the date (and time) the question names; ``None`` without a date. A date
    without a year is the last one up to today; a date alone is that whole day."""
    today = today or date.today()
    for pattern, order in _DATES:
        for m in pattern.finditer(question):
            day = _date(m, order, today)
            if day is None:
                continue
            clock = _clock(question[m.end() : m.end() + 40]) or _clock(
                question[max(0, m.start() - 25) : m.start()]
            )
            if clock is None:
                start = datetime(day.year, day.month, day.day)
                return Window(start, start + timedelta(days=1), day.isoformat())
            at = datetime(day.year, day.month, day.day, *clock)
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
        hour, minute, mark = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
        if not m.group(2) and not mark:
            continue  # a bare number is no time ("6", "2026")
        if mark.startswith("p") and hour < 12:
            hour += 12
        elif mark.startswith("a") and hour == 12:
            hour = 0
        if hour < 24 and minute < 60:
            return hour, minute
    return None
