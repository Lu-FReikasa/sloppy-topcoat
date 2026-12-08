"""The typed answers of the second look at chat answers (``api/reviews.py``)."""

from typing import Any

from topcoat_hub.api.answers import Answer


class ReviewOut(Answer):
    """A review of an answer (``reviews.review_view``); its findings are stored JSON."""

    id: str
    conversation_id: str
    message_id: int
    verdict: str
    findings: list[dict[str, Any]]
    reviewer_model: str | None
    reviewer_node: str | None
    same_model: bool
    author_model: str | None
    author_node: str | None
    seen: bool
    created_at: str | None


class UnseenReviews(Answer):
    errors: list[ReviewOut]
    hints: list[ReviewOut]


class ReviewLights(Answer):
    lights: dict[str, str]  # message id -> ok, hint or error
    waiting: list[int]


class ReviewStarted(Answer):
    started: bool
