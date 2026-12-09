"""The typed answers of the check of an answer (D140, ``api/checks.py``)."""

from typing import Any

from topcoat_hub.api.answers import Answer


class CheckReview(Answer):
    """The second look's result as a part shows it; findings are stored JSON."""

    verdict: str
    findings: list[dict[str, Any]]


class CheckPart(Answer):
    kind: str  # second_look | research | dev | admin
    question: str
    state: str  # running | done | failed
    reason: str | None
    summary: str | None  # an order's result through the private-data filter (D65)
    withheld: list[str]
    review: CheckReview | None


class CheckOut(Answer):
    id: str
    conversation_id: str
    message_id: int
    status: str  # planning | running | done | failed
    planned: bool
    parts: list[CheckPart]
    verdict: str | None  # worded by the conversation's model over the parts' results
    verdict_state: str | None  # None (not yet) | wording | worded | none (no line)
    created_at: str | None
