"""Answer shapes of ``/api/kb`` (the infrastructure knowledge base, D145)."""

from topcoat_hub.api.answers import Answer


class KbPageSummary(Answer):
    """One page in the list: its header fields, no text."""

    name: str
    kind: str
    title: str
    aliases: list[str]
    depends_on: list[str]
    verified_on: str | None
    verified_how: str
    scope: str
    version: int
    stale: bool
    updated_at: str | None


class KbPageList(Answer):
    """``GET /api/kb/pages``."""

    pages: list[KbPageSummary]


class KbPageView(KbPageSummary):
    """``GET /api/kb/pages/{name}``: the whole text, and the pages that depend on this one."""

    text: str
    dependents: list[str]


class KbChangedPage(Answer):
    """A page one change wrote, as a unified diff against the version before."""

    name: str
    version: int
    deleted: bool
    created: bool
    diff: list[str]


class KbChangeEntry(Answer):
    """One change, like a commit: who, why, which kind, the pages with their diffs."""

    id: int
    at: str | None
    author: str
    kind: str
    reason: str
    pages: list[KbChangedPage]


class KbHistory(Answer):
    """``GET /api/kb/history``, newest first."""

    changes: list[KbChangeEntry]


class KbChangeResult(Answer):
    """``POST /api/kb/changes`` and a restore: the change (null when nothing changed) and hints."""

    change: KbChangeEntry | None
    warnings: list[str]


class KbExport(Answer):
    """``GET /api/kb/export``: every live page as ``<kind>/<name>.md``."""

    files: dict[str, str]


class KbCore(Answer):
    """``GET /api/kb/core``: the standing context Administration works from."""

    text: str
    pages: int
