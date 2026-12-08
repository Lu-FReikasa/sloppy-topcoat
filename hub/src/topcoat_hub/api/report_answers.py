"""The typed answers of the Ablage's report routes (``api/reports.py``)."""

from typing import Any

from pydantic import Field

from topcoat_hub.api.answers import Answer


class ReportOut(Answer):
    """A report (``report_view``)."""

    id: str
    application: str
    auto: bool
    title: str
    question: str
    language: str
    depth: str
    status: str
    current_version: int
    released_version: int | None
    task_id: str | None
    conversation_id: str | None
    unread: bool
    created_at: str | None
    updated_at: str | None
    released_at: str | None


class ReportList(Answer):
    reports: list[ReportOut]


class VersionOut(Answer):
    """A version of a report; ``body`` only where the text is shown (use
    ``response_model_exclude_unset`` on a route that lists versions)."""

    version: int
    parent_version: int | None
    kind: str
    note: str
    content_hash: str
    meta: dict[str, Any]
    created_at: str | None
    body: str | None = None


class CommentOut(Answer):
    id: str
    version: int
    anchor: str
    text: str
    author: str
    resolved: bool
    created_at: str | None


class ReportDetail(ReportOut):
    shown: VersionOut
    comments: list[CommentOut]


class VersionList(Answer):
    versions: list[VersionOut]


class CommentList(Answer):
    comments: list[CommentOut]


class ReportDiff(Answer):
    """The lines that changed from one version to another: a unified diff and the counts."""

    from_: int = Field(alias="from")
    to: int
    added: int
    removed: int
    diff: str


class RevisionStarted(Answer):
    task_id: str
    from_version: int
    open_comments: int
