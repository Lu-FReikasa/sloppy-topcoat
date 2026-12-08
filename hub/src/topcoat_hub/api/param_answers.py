"""The typed answers of the live parameters (``api/params.py``). A value is whatever its parameter
holds (a number, a switch, a choice), so values stay ``Any``; a bound keeps an int an int."""

from typing import Any

from topcoat_hub.api.answers import Answer


class ParamOut(Answer):
    key: str
    group: str
    kind: str
    text: str
    unit: str
    low: int | float | None
    high: int | float | None
    choices: list[str]
    default: Any
    value: Any
    overridden: bool


class ParamList(Answer):
    groups: list[str]
    params: list[ParamOut]


class ParamPresetOut(Answer):
    """The overrides alone, a preset to keep and put back."""

    version: int
    values: dict[str, Any]


class PresetApplied(Answer):
    applied: list[str]


class ParamSet(Answer):
    key: str
    value: Any
    overridden: bool


class ParamChange(Answer):
    id: int
    old: Any
    new: Any
    reset: bool
    by: str | None
    at: str | None
