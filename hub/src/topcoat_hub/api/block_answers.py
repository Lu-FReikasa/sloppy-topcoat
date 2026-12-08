"""The typed answers of the block program routes in ``api/blocks.py``: the editor's catalogue,
programs, bindings, validation and runs.

A program is a free-form document the editor writes and ``blocks.program.validate`` checks; it
stays a loose map here, like a run's variables (text, maps or lists) and its steps."""

from typing import Any

from topcoat_hub.api.answers import Answer


class BlockFields(Answer):
    required: list[str]
    optional: list[str]


class Catalogue(Answer):
    """The blocks for the editor (``blocks.program.catalogue``)."""

    types: list[str]
    blocks: dict[str, BlockFields]
    compare_modes: list[str]
    ranks: list[str]
    suites: list[str]
    hooks: list[str]
    hook_booleans: list[str]
    hook_numbers: dict[str, list[int]]
    applications: list[str]
    depths: list[str]


class ProgramEntry(Answer):
    """A program that ships (``bindable``, ``bound``) or one saved here (``serves``)."""

    name: str
    title: str
    inputs: Any
    program: dict[str, Any]
    builtin: bool
    bindable: bool | None = None
    bound: str | None = None
    serves: list[str] | None = None


class ProgramSaved(Answer):
    saved: str
    program: dict[str, Any]


class ProgramDeleted(Answer):
    deleted: str


class Bindings(Answer):
    bindable: list[str]
    bindings: dict[str, str]


class Validated(Answer):
    ok: bool
    program: dict[str, Any] | None = None
    error: str | None = None


class BlockRun(Answer):
    """A run of a program (``api.blocks._view``): ``steps`` in full, else ``step_count``."""

    id: str
    program: str
    status: str
    error: str
    reason: str
    notes: list[str]
    filed: list[str]
    variables: dict[str, Any]
    authors: dict[str, str]
    steps: list[dict[str, Any]] | None = None
    step_count: int | None = None


class RunStopped(Answer):
    stopped: bool
