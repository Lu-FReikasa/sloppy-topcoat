"""The typed answers of the hand-overs between applications (``api/handovers.py``). The dossier
and the file are stored JSON and stay loose maps."""

from typing import Any

from pydantic import Field

from topcoat_hub.api.answers import Answer


class HandoverOut(Answer):
    """A hand-over (``handover.view``)."""

    id: str
    from_application: str
    to_application: str
    conversation_id: str | None
    target_conversation_id: str | None
    task_id: str | None
    dossier: dict[str, Any]
    class_: str = Field(alias="class")  # the dossier's class: critical only with a secret in it
    hash: str
    status: str
    result_summary: str | None
    error: str | None
    created_at: str | None
    sent_at: str | None
    finished_at: str | None
    has_file: bool
    knowledge_path: str | None


class HandoverList(Answer):
    handovers: list[HandoverOut]


class HandoverFile(Answer):
    id: str
    markdown: str | None
    file: dict[str, Any] | None
    knowledge_path: str | None
