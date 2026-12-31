"""The typed answers of the song sheet routes in ``api/sheets.py``: sheets, setlists, the sheet
research jobs and a comparison of two sheets.

A sheet's ``view`` is the rendered sheet (``sheets.render.render``: sections, lines, chords per
instrument) and stays a loose map, like the ``against`` of a comparison (a sheet or a source)."""

from typing import Any, Literal

from topcoat_hub.api.answers import Answer
from topcoat_hub.api.proposal_answers import Proposal


class SheetSummary(Answer):
    id: str
    title: str
    artist: str
    instrument: str
    key: str | None
    capo: int
    capo_view: bool
    view_transpose: int
    version_note: str
    version: int
    sources: int
    report_id: str | None
    updated_at: str | None
    created_at: str | None


class SheetList(Answer):
    sheets: list[SheetSummary]


class TrashedSheet(SheetSummary):
    deleted_at: str


class SheetTrash(Answer):
    sheets: list[TrashedSheet]


class SheetVersion(Answer):
    """One version of a sheet: what it said (the text only in :class:`SheetVersionOut`), who wrote
    it, when and why."""

    number: int
    title: str
    artist: str
    key: str | None
    capo: int
    version_note: str
    author: Literal["person", "agent", "research", "restore", "hub"]
    reason: str
    restored_from: int | None
    conversation_id: str | None
    message_id: int | None
    proposal_id: str | None
    at: str


class SheetHistory(Answer):
    versions: list[SheetVersion]


class ChangedLine(Answer):
    """A line before (``old``) and after (``new``), by its index in the part; none: not there."""

    state: Literal["same", "changed", "added", "removed"]
    old: int | None
    new: int | None


class ChangedPart(ChangedLine):
    """A part of the song before and after, by its index in the sheet. The lines of one that
    stayed the same are left out."""

    lines: list[ChangedLine]


class ChangeNote(Answer):
    """One thing that changed (``sheets.changes``); which fields it has depends on ``what``. The
    web build words it."""

    op: Literal["changed", "added", "removed"]
    what: Literal[
        "field", "shift", "part", "repeat", "label", "line", "comment", "chords", "place", "text",
        "spacing", "both",
    ]  # fmt: skip
    field: str | None = None
    old: str | None = None
    new: str | None = None
    old_kind: str | None = None
    old_chords: str | None = None
    new_chords: str | None = None
    moved: str | None = None  # the chords of the new line that stand in another place
    part: str | None = None
    kind: str | None = None
    line: int | None = None
    nth: int | None = None
    count: int | None = None
    chords: bool | None = None
    side: Literal["after", "before"] | None = None
    near: str | None = None
    near_kind: str | None = None
    lines: list[dict[str, Any]] | None = None  # a new or deleted part: every line of it, as shown


class SheetChange(Answer):
    """What changed between two texts of a sheet (``sheets.changes.compare``). ``before`` and
    ``after`` are the sheet as the person sees it; ``sounding``: with the chords as they sound,
    as another capo gives other shapes. ``complete`` is false when ``notes`` cannot say it all."""

    before: dict[str, Any]
    after: dict[str, Any]
    sounding: bool
    shift: int
    parts: list[ChangedPart]
    notes: list[ChangeNote]
    same_fields: list[str]
    same_parts: int
    complete: bool


class SheetVersionOut(SheetVersion):
    """A version with its text and what differs from the version ``against``: as a unified diff,
    and as ``change`` (the first version is compared with nothing)."""

    chordpro: str
    against: int | None
    diff: list[str]
    change: SheetChange | None


class ProposedSheet(Answer):
    """A proposed change of a sheet as a person reads it. ``state``: ``open`` (a click saves it),
    ``changed`` (the sheet is no longer the text it was made from) and ``gone`` (deleted), where a
    click would be refused; ``saved`` as the entry ``version`` of the history; ``closed``
    (refused, replaced, failed). ``change`` is none when the text it was made from is lost."""

    sheet_id: str
    title: str
    state: Literal["open", "changed", "gone", "saved", "closed"]
    version: int | None
    change: SheetChange | None
    proposal: Proposal


class SheetSource(Answer):
    url: Any
    title: Any
    version: Any
    note: Any
    reference: Any
    text: str
    complete: bool


class SheetFinding(Answer):
    """One doubt about the sheet (``sheets.checks``)."""

    code: str
    detail: list[str]


class CorrectionSource(Answer):
    title: str
    url: str | None


class SheetCorrection(Answer):
    """One thing the research corrected (``sheets.correct``). No sources: the person's own search
    named it (the artist)."""

    kind: Literal["umlaut", "word", "artist"]
    old: str
    new: str
    sources: list[CorrectionSource]


class VerseOption(Answer):
    index: int
    label: str
    line: str
    sung: int | None
    keep: bool


class VerseChoiceView(Answer):
    recordings: int
    verses: list[VerseOption]


class SheetOut(SheetSummary):
    """The sheet as its view shows it (``api.sheets.full``)."""

    view: dict[str, Any]
    source_list: list[SheetSource]
    checks: list[SheetFinding]
    corrections: list[SheetCorrection]
    verse_choice: VerseChoiceView | None


class ResearchJob(Answer):
    """A sheet research job (``sheets.research.Job.view``)."""

    id: str
    profile: str
    song: str
    artist: str
    instrument: str
    wish: str
    status: str
    steps: list[str]
    sheet_id: str | None
    report_id: str | None
    error: str
    started: str
    finished: str | None


class ResearchJobs(Answer):
    jobs: list[ResearchJob]


class SetlistItemOut(Answer):
    sheet_id: str
    newest: bool


class SetlistOut(Answer):
    id: str
    name: str
    items: list[SetlistItemOut]
    updated_at: str | None
    created_at: str | None


class Setlists(Answer):
    setlists: list[SetlistOut]


class Difference(Answer):
    kind: str
    where: str
    a: str
    b: str
    note: str


class SheetComparison(Answer):
    """Two sheets compared (``sheets.compare.Comparison`` and what it was compared against)."""

    against: dict[str, Any]
    key_a: str | None
    key_b: str | None
    shift: int
    capo_a: int
    capo_b: int
    lyrics_similarity: float
    chords_similarity: float
    differences: list[Difference]
    counts: dict[str, int]
