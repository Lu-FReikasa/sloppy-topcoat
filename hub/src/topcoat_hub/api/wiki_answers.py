"""The typed answers of the wiki routes (``api/wiki.py``). A page is a report of the wiki: its
versions and their diff are the report answers (``report_answers``); a version's ``body`` comes
only with the version shown (the routes answer with ``response_model_exclude_unset``)."""

from topcoat_hub.api.answers import Answer
from topcoat_hub.api.report_answers import VersionOut


class PageOut(Answer):
    """A wiki page (``page_view``); ``folder`` is the same as ``section``."""

    id: str
    section: str
    folder: str
    categories: list[str]
    title: str
    path: str
    current_version: int
    source_node_id: str | None
    created_at: str | None
    updated_at: str | None


class Section(Answer):
    name: str
    pages: list[PageOut]


class WikiTree(Answer):
    sections: list[Section]
    categories: list[str]


class FolderRenamed(Answer):
    moved: int


class PageDetail(PageOut):
    shown: VersionOut
    versions: list[VersionOut]


class PageTaken(PageOut):
    """The page a take-over made or continued, with the version it wrote."""

    version: int


class TakeOverPlan(Answer):
    """What taking a project document into the wiki would do (``Plan.view``)."""

    node_id: str
    section: str
    title: str
    path: str
    page_id: str | None
    new_page: bool
    version: int
    unchanged: bool
    chars: int


class AblagePlan(Answer):
    """What taking a document of the Ablage into the wiki would do (``AblagePlan.view``)."""

    kind: str
    id: str
    section: str
    title: str
    path: str
    page_id: str | None
    new_page: bool
    version: int
    unchanged: bool
    chars: int


class Dossier(Answer):
    """A research dossier in the library (``report_topics.listing``): no wiki page."""

    report_id: str
    title: str
    question: str
    status: str
    updated_at: str
    topic: str
    keywords: list[str]
    hidden: bool
    related: list[str]


class Library(Answer):
    dossiers: list[Dossier]
