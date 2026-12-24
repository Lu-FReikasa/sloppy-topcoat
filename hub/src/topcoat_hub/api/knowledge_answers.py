"""The typed answers of the knowledge routes in ``api/knowledge.py``: sources, uploads, the search
and the status page.

A search hit comes from the directory or from the similarity search, which write different keys,
and the directory note it read is described by the lookup; both stay loose maps here, like the
file record of an upload."""

from typing import Any

from topcoat_hub.api.answers import Answer


class SourceOut(Answer):
    """A source (``api.knowledge.source_view``); the owner alone sees root, error and embedded."""

    id: str
    name: str
    visibility: str
    kind: str
    automatic: bool  # the hub writes its files (reports): changes by hand do not last
    own: bool
    node: str
    root: str | None
    status: str
    error: str | None
    files: int
    chunks: int
    embedded: int | None
    excluded: int
    blocked: int
    indexed_at: str | None
    created_at: str | None


class BlockedFile(Answer):
    path: str
    rules: list[str]
    chunks: int


class SourceDetail(SourceOut):
    blocked_files: list[BlockedFile] | None = None
    upload_files: list[str] | None = None


class Uploaded(SourceOut):
    file: dict[str, Any]


class SearchAnswer(Answer):
    query: str
    hits: list[dict[str, Any]]
    directory: dict[str, Any] | None = None


class BlockedInSource(BlockedFile):
    source: str


class BlockedOverview(Answer):
    chunks: int
    files: list[BlockedInSource]


class KnowledgeStatus(Answer):
    embedder: str
    transitional: bool
    exclude: list[str]
    hit_chars: int
    blocked: BlockedOverview
