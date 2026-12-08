"""The typed answers of the song sheet routes in ``api/sheets.py``: sheets, setlists, the sheet
research jobs and a comparison of two sheets.

A sheet's ``view`` is the rendered sheet (``sheets.render.render``: sections, lines, chords per
instrument) and stays a loose map, like the ``against`` of a comparison (a sheet or a source)."""

from typing import Any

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
    sources: int
    report_id: str | None
    updated_at: str | None
    created_at: str | None


class SheetList(Answer):
    sheets: list[SheetSummary]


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
