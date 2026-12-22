"""Dates a chat's agent may set without a card (issue 2.73, D146).

Under an Akten scope nobody sees a card, so a date the model made up lands unseen (live
2026-12-19: "add the task 'Karten schreiben' because Christmas is near" got a due date 24 hours
ahead, and the answer named yet another day). A write under a scope keeps a date only when the
person's own messages name a date or a time span; otherwise the hub leaves it out or the change
waits for the click. The check is deliberately generous: a false "names a date" only keeps the
model's value (as before), a false "names none" only costs a card or a missing deadline.
"""

import re
from typing import Any

# the date fields of a task write, the fixed time of a reminder, a shift in whole days
DATE_KEYS = ("start_at", "due_at", "end_at")
REMINDER_KEYS = ("at",)
SHIFT_KEYS = ("shift_days",)

_MONTHS = (
    "januar|jänner|februar|märz|maerz|april|mai|juni|juli|august|september|oktober|november|"
    "dezember|january|february|march|june|july|october|december|"
    r"jan|feb|mär|apr|jun|jul|aug|sep|sept|okt|oct|nov|dez|dec"
)
_DAYS = (
    "montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonnabend|sonntag|wochenende|"
    "monday|tuesday|wednesday|thursday|friday|saturday|sunday|weekend"
)
_UNITS = r"tag|tage|tagen|woche|wochen|monat|monaten|monate|jahr|jahren|stunde|stunden|" + (
    r"day|days|week|weeks|month|months|year|years|hour|hours"
)
_DATE = re.compile(
    r"\b\d{1,2}\.\s?\d{1,2}\.(?:\d{2,4})?"  # 24.12. / 24.12.2026
    r"|\b\d{4}-\d{2}-\d{2}\b"  # 2026-12-24
    r"|\b\d{1,2}/\d{1,2}\b"  # 12/24
    r"|\b\d{1,2}:\d{2}\b"  # 14:30
    r"|\b\d{1,2}\s?uhr\b|\bo'clock\b"
    rf"|\b\d{{1,2}}\.?\s?(?:{_MONTHS})\b"  # 24. Dezember
    r"|\bmay\s+\d{1,2}\b"  # English "may" alone is a verb
    rf"|\b(?:{_MONTHS})\b"
    rf"|\b(?:{_DAYS})s?\b"
    r"|\b(?:heute|morgen|übermorgen|uebermorgen|today|tonight|tomorrow)\b"
    r"|\b(?:nächste[nrsm]?|naechste[nrsm]?|kommende[nrsm]?|diese[nrsm]?|next|this)\s+"
    r"(?:woche|monat|jahr|week|month|year)\b"
    rf"|\bin\s+(?:\d+|ein|einer|einem|zwei|drei|vier|fünf|a|an|one|two|three)\s+(?:{_UNITS})\b"
    r"|\b(?:bis|spätestens|spaetestens|until|deadline|frist|fällig|faellig|due|termin)\b",
    re.IGNORECASE,
)


def names_a_date(text: str | None) -> bool:
    """True when the person's text names a day, a time, a span or a deadline word ("bis",
    "Frist", "morgen", "24.12.", "nächste Woche"). A holiday alone ("weil Weihnachten naht") is
    a reason, not a date."""
    return bool(text) and _DATE.search(text or "") is not None


def set_dates(capability: str, args: dict[str, Any]) -> list[str]:
    """The keys of ``args`` that set a date (a null clears one and is no invention)."""
    keys: tuple[str, ...] = DATE_KEYS
    if capability == "project.reminder.add":
        keys = REMINDER_KEYS
    elif capability == "project.node.reschedule":
        keys = DATE_KEYS + SHIFT_KEYS
    return [k for k in keys if args.get(k) is not None]


def op_sets_dates(op: dict[str, Any]) -> bool:
    """An operation of a change set that sets a date of a task (create_node, update_node and
    schedule carry the dates as top-level keys, project_changesets.py) or a reminder's time."""
    keys = DATE_KEYS + REMINDER_KEYS if op.get("op") == "reminder" else DATE_KEYS
    return any(op.get(k) is not None for k in keys)
