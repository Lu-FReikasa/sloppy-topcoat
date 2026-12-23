"""The typed answers of the interface API (``api/ui.py``).

A theme is a document of its own (docs/THEMES.md, checked by ``ui/themes.py``): its answer names
the fields every theme has and keeps the rest as it is. Plug-in manifests, their commands, a
program's tool scope and frame and the desktop picture are shaped and checked by their own modules
and stay loose maps here."""

from typing import Any

from pydantic import ConfigDict

from topcoat_hub.api.answers import Answer


class Prefs(Answer):
    """A person's choices (``ui/prefs.effective``)."""

    hue: int
    look: str
    # #840: per theme key, the values the person tuned ("hue", colour tokens as #rrggbb)
    colours: dict[str, dict[str, int | str]]
    desktop: dict[str, Any]
    planning: bool
    # what the person calls the assistant; "" = the default of their language
    assistant_name: str
    voice: str


class PrefsDefaults(Answer):
    prefs: Prefs


class AccessView(Answer):
    admin: bool
    profile: str | None
    denied_tools: list[str]


class ModuleView(Answer):
    id: str
    kind: str
    admin: bool
    needs: str | None
    allowed: bool


class Workspace(Answer):
    """A program (``template_view``)."""

    key: str
    title: str
    title_key: str | None
    icon: str
    position: int
    modules: list[str]
    open: list[str] | None
    agent: dict[str, Any]
    requires_role: str | None
    builtin: bool
    rev: int


class Theme(Answer):
    """A custom theme as the web draws it: ``key`` and ``name`` and whatever else the document
    holds (``ui/themes.view``)."""

    model_config = ConfigDict(extra="allow")

    key: str
    name: str


class Bootstrap(Answer):
    v: int
    access: AccessView
    prefs: Prefs
    themes: list[Theme]
    modules: list[ModuleView]
    workspaces: list[Workspace]


class Plugins(Answer):
    plugins: list[dict[str, Any]]


class Commands(Answer):
    commands: list[dict[str, Any]]


class ThemeCheck(Answer):
    problems: list[str]
    normalised: list[str]


class WorkspaceAgent(Answer):
    """What a conversation started in a program begins with (``ui/access.effective_agent``) and
    the contract of the program's employee in the person's language (``agent_contract.view``)."""

    workspace: str
    tool_scope: dict[str, Any] | None
    persona: str | None
    model_role: str | None
    frame: dict[str, Any] | None
    denied: list[str]
    planned: list[str]
    contract: dict[str, Any] | None


class Workspaces(Answer):
    templates: list[Workspace]


class Deleted(Answer):
    deleted: str


class Grant(Answer):
    kind: str
    key: str
    effect: str


class Profile(Answer):
    name: str
    description: str
    default: bool
    builtin: bool
    grants: list[Grant]


class Profiles(Answer):
    profiles: list[Profile]


class UserRow(Answer):
    id: str
    name: str
    role: str
    profile: str | None
    sessions: int


class Users(Answer):
    users: list[UserRow]


class UserProfile(Answer):
    user: str
    profile: str | None
