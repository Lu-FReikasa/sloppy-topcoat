"""The typed answers of the project messages and chains (``api/messages.py``). A message is a
project node (``project_answers.NodeOut``, its envelope under ``message``)."""

from pydantic import Field

from topcoat_hub.api.answers import Answer
from topcoat_hub.api.project_answers import NodeOut


class MessageTypeOut(Answer):
    """A message type of the registry (``proto/messages/registry.json``)."""

    type: str
    from_: list[str] = Field(alias="from")
    to: list[str]
    trust: str
    needs_review: bool
    effect: str
    label: dict[str, str]


class MessageRegistry(Answer):
    types: list[MessageTypeOut]
    responsibilities: dict[str, dict[str, str]]
    states: list[str]


class MessageList(Answer):
    messages: list[NodeOut]


class ChainOut(Answer):
    """A chain of messages (``project_messages.chain_view``)."""

    id: str
    project_id: str
    title: str
    status: str
    rounds: int
    flagged_at: str | None
    flag_reason: str | None
    stopped_at: str | None
    created_at: str | None
    updated_at: str | None


class ChainList(Answer):
    chains: list[ChainOut]


class ChainDetail(Answer):
    chain: ChainOut
    messages: list[NodeOut]


class ChainStopped(Answer):
    chain: ChainOut
    stopped: list[str]
