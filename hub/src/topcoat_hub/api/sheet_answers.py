"""The typed answers of the song sheet routes in ``api/sheets.py``: sheets, setlists, the sheet
research jobs and a comparison of two sheets.

A sheet's ``view`` is the rendered sheet (``sheets.render.render``: sections, lines, chords per
instrument) and stays a loose map, like the ``against`` of a comparison (a sheet or a source)."""

from typing import Any, Literal

from topcoat_hub.api.answers import Answer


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


class SheetVersionOut(SheetVersion):
    """A version with its text and the lines that differ from the version ``against`` (a unified
    diff; the first version is compared with nothing)."""

    chordpro: str
    against: int | None
    diff: list[str]


class SheetSource(Answer):
    url: Any
    title: Any
    version: Any
    note: Any


class SheetOut(SheetSummary):
    """The sheet as its view shows it (``api.sheets.full``)."""

    view: dict[str, Any]
    source_list: list[SheetSource]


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
