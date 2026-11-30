"""What a column of a result table is for, whatever the person called it (X2 step 2).

A task's result form is the person's own words ("Aussage | Befund | Beleg", "Claim | Verdict |
Evidence"), so the hub cannot read a column by one fixed name. It reads it by its role: the
evidence column holds the references (E1, F2 ...) the checks follow, the verdict column of a check
holds one of four values, the new-state column what holds now. A role is known from the column's
name in the languages the hub speaks.

The four verdict values are English and fixed (``VERDICTS``); what the person sees is the hub's
label for it in their language. Tables written before that hold the German words; ``verdict_of``
reads both, so old results still show the right label (a read-side map, no data migration).
"""

from __future__ import annotations

import re
from typing import Any

EVIDENCE = "evidence"
VERDICT = "verdict"
NEW_STATE = "new_state"
# the columns of a documentation page's rows (doc_section): its section key and its paragraph
SECTION = "section"
TEXT = "text"

# the names a column of each role starts with (casefolded), German and English
_NAMES: dict[str, tuple[str, ...]] = {
    EVIDENCE: ("beleg", "evidence", "nachweis"),
    VERDICT: ("befund", "verdict"),
    NEW_STATE: ("neuer stand", "new state"),
    SECTION: ("abschnitt", "section"),
    TEXT: ("text",),
}

VERDICTS = ("current", "outdated", "wrong", "unclear")
# the words of tables written before the values were English (wiki_check until 2026-11-30)
_OLD = {"aktuell": "current", "veraltet": "outdated", "unzutreffend": "wrong", "unklar": "unclear"}
LABELS: dict[str, dict[str, str]] = {
    "en": {"current": "current", "outdated": "outdated", "wrong": "wrong", "unclear": "unclear"},
    "de": {
        "current": "aktuell",
        "outdated": "veraltet",
        "wrong": "unzutreffend",
        "unclear": "unklar",
    },
}
# a value's dressing a model adds: quotes, a full stop, emphasis
_DRESS = re.compile(r"^[\s*_\"'`„“”.]+|[\s*_\"'`„“”.!]+$")


def role_of(column: Any) -> str | None:
    """The role of a column, or None for a column of the person's own (a statement, a file)."""
    name = " ".join(str(column).split()).casefold()
    for role, starts in _NAMES.items():
        if name.startswith(starts):
            return role
    return None


def is_evidence(column: Any) -> bool:
    return role_of(column) == EVIDENCE


def cells(row: dict[str, Any], role: str) -> str:
    """The values of the row's columns of ``role``, joined (a form may name two of them)."""
    return " ".join(str(v) for k, v in row.items() if role_of(k) == role and v is not None)


def column(row: dict[str, Any], role: str, default: str) -> str:
    """The name of the row's first column of ``role``; ``default`` when it has none (a row the hub
    writes itself, or a form that lacks the column)."""
    return next((k for k in row if role_of(k) == role), default)


def verdict_of(value: Any) -> str | None:
    """One of ``VERDICTS`` for a cell that holds exactly one (English, or the old German word),
    else None: a cell of prose is never read as a verdict."""
    word = _DRESS.sub("", str(value if value is not None else "")).casefold()
    return word if word in VERDICTS else _OLD.get(word)


def verdict_label(value: Any, language: str) -> str | None:
    """The hub's label of a verdict cell in ``language`` (``de`` or ``en``), None when the cell
    holds no verdict."""
    verdict = verdict_of(value)
    if verdict is None:
        return None
    return LABELS.get(language, LABELS["en"])[verdict]
