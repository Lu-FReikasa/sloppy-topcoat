"""The typed answers of the plug-in registry routes in ``api/plugins.py``.

A manifest is stored JSON checked by the registry's schema on the way in; it stays a loose map,
and so does the ``title_key`` read out of it."""

from typing import Any

from topcoat_hub.api.answers import Answer


class PluginOut(Answer):
    key: str
    version: str
    enabled: bool
    builtin: bool
    title_key: Any
    updated_at: str | None


class PluginList(Answer):
    plugins: list[PluginOut]


class ManifestProblems(Answer):
    problems: list[str]


class PluginVersionOut(Answer):
    version: str
    sha256: str
    installed_by: str | None
    installed_at: str | None
    manifest: dict[str, Any]


class PluginChangeOut(Answer):
    action: str
    from_version: str | None
    to_version: str | None
    by: str | None
    at: str | None


class PluginDetail(PluginOut):
    versions: list[PluginVersionOut]
    changes: list[PluginChangeOut]


class PluginDiff(Answer):
    a: str
    b: str
    lines: list[str]


class PluginRemoved(Answer):
    removed: str
