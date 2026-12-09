"""The typed answers of the Research page's runs (``api/research.py``)."""

from typing import Literal

from topcoat_hub.api.answers import Answer

# The block engine's run status as is (``blocks/engine.py``): "ok" is a run that finished well.
ResearchStatus = Literal["running", "ok", "failed", "stopped"]


class ResearchRun(Answer):
    id: str
    question: str
    status: ResearchStatus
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
