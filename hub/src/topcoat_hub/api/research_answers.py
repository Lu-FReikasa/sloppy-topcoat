"""The typed answers of the Research page's runs (``api/research.py``)."""

from topcoat_hub.api.answers import Answer


class ResearchRun(Answer):
    id: str
    question: str
    status: str
    progress: str | None
    error: str | None
    error_code: str | None  # a failure the GUI words itself, with its values
    error_args: dict[str, str] | None
    report_id: str | None


class ResearchRuns(Answer):
    runs: list[ResearchRun]


class ResearchStopped(Answer):
    stopped: bool


class ResearchRemoved(Answer):
    removed: bool
