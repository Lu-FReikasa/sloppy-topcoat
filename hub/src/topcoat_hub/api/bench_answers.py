"""The typed answers of the model bench routes in ``api/bench.py``: suites, variants, ratings,
the suggestion and bench runs.

A run's progress and per-case results, a variant's extra request fields and a rating's failed
cases stay loose maps (the outcome a suite's checks wrote, the request fields a variant adds)."""

from typing import Any

from topcoat_hub.api.answers import Answer


class SuiteOut(Answer):
    key: str
    title: str
    function: str
    version: int
    cases: int


class VariantOut(Answer):
    name: str
    key: str
    extra: dict[str, Any]


class Rating(Answer):
    """The newest rating of a model, node and suite (``bench.service.latest_ratings``)."""

    model: str
    node: str
    suite: str
    variant: str
    function: str
    version: int
    current: bool
    score: float
    passed: int
    total: int
    tps: float | None
    failed: list[dict[str, Any]]
    at: str | None
    run_id: str


class Suggested(Answer):
    model: str
    node: str
    score: float
    default_model: str
    default_score: float | None
    suites: list[str]


class Suggestion(Answer):
    suggestion: Suggested | None


class BenchRun(Answer):
    """A bench run (``bench.service.LiveBench.view``)."""

    run_id: str
    model: str
    node: str
    suites: list[str]
    variant: str
    status: str
    started_at: str
    finished_at: str | None
    progress: dict[str, Any]
    results: list[dict[str, Any]]
    error: str | None


class BenchStopped(Answer):
    stopped: bool
