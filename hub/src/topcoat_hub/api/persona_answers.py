"""The typed answers of the persona routes in ``api/personas.py``.

A persona's components, example and defaults are stored JSON written through the questionnaire or
the editor; they stay loose maps here, like the questionnaire itself (a file in the repository)."""

from typing import Any

from pydantic import ConfigDict

from topcoat_hub.api.answers import Answer


class PersonaOut(Answer):
    """A persona as the page shows it (``personas.view``)."""

    id: str
    key: str | None
    name: str
    version: int
    scope: str
    status: str
    components: dict[str, Any]
    example: dict[str, Any]
    defaults: dict[str, Any]
    text: str
    tokens: int
    truncated: bool
    ref: str


class Wizard(Answer):
    state: str | None
    show: bool
    banner: bool


class PersonaBlocks(Answer):
    humor: list[int]
    length: list[str]
    ask: list[str]
    address: list[str]


class PersonaOverview(Answer):
    templates: list[PersonaOut]
    own: list[PersonaOut]
    default_id: str | None
    max_tokens: int
    wizard: Wizard
    blocks: PersonaBlocks


class PersonaStats(Answer):
    persona_id: str
    name: str | None
    key: str | None
    answers: int
    helped: int
    unfit: int


class DefaultPersona(Answer):
    default_id: str | None


class Questionnaire(Answer):
    """The questionnaire file without its ``_`` keys; a new key in the file passes through."""

    model_config = ConfigDict(extra="allow")

    version: int
    roles: list[Any]
    none_role: str
    scenes: list[Any]
    questions: list[Any]
    samples: dict[str, Any]


class PersonaPreview(Answer):
    role: str
    components: dict[str, Any]
    text: str
    tokens: int
    samples: list[str]
