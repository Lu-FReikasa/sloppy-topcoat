"""Hub extensions (D156): code outside the core that runs in the hub process.

An extension is trusted like the core: it is Python in the same process and cannot be fenced in.
What this module does is keep the core's own rules in the core, so that an extension does not have
to (and by its interface cannot by accident) re-implement them:

- a tool or card always carries the extension's own name, never a machine's;
- tool input is checked against its schema before the extension sees it;
- a change is only ever a card: the core builds it, binds it to the person and its hash, and calls
  the extension after the person's click;
- a read tool comes with a screen-read check (D131), or the extension is refused.

Which extensions are installed is decided when the hub is built (D156); nothing here loads code at
run time. Not covered yet: web pages, database tables, agent contracts, handbook pages, texts.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import jsonschema
from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub import tool_groups

Sessions = async_sessionmaker[AsyncSession]

# a card kind is stored in agent_proposals.kind (20 characters); the prefix tells the core, also
# once the extension is gone, that the card belonged to one
CARD_PREFIX = "x_"
_NAME = re.compile(r"^[a-z][a-z0-9]{1,15}$")


@dataclass(frozen=True)
class Tool:
    """A read-only tool of the agent, ``<extension>.<verb>``."""

    capability: str
    description: str
    input_schema: dict[str, Any]
    # (sessionmaker, user id, input) -> the output
    run: Callable[[Sessions, uuid.UUID, dict[str, Any]], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class Prepared:
    """What a card would do, as the extension found it. ``why`` set: no card, and this is why."""

    why: str = ""
    input: dict[str, Any] = field(default_factory=dict)
    preview: str = ""
    effect: str = ""
    who_notices: str = ""
    way_back: str = ""


@dataclass(frozen=True)
class Card:
    """A change the agent may propose and only the person's click carries out."""

    kind: str  # starts with CARD_PREFIX, at most 20 characters
    capability: str  # <extension>.<verb>
    description: str
    input_schema: dict[str, Any]
    # (sessionmaker, user id, the model's input, language) -> the card as the hub shows it
    prepare: Callable[[Sessions, uuid.UUID, dict[str, Any], str], Awaitable[Prepared]]
    # (sessionmaker, user id, Prepared.input, screen_read) -> {"ok": True, "output": ...}.
    # screen_read: the run that proposed it read the screen (D131); stored text keeps that mark.
    apply: Callable[[Sessions, uuid.UUID, dict[str, Any], bool], Awaitable[dict[str, Any]]]
    # (input, preview, language) -> the card's title
    title: Callable[[dict[str, Any], str, str], str]
    # the key of the input that names what is changed: a newer card replaces the waiting one
    target: str | None = None


@dataclass(frozen=True)
class Extension:
    name: str  # also the tool group, the capability prefix and the "node" of its tools
    label: str  # the group's English label, as the assistant reads it
    # the programs that have these tools whatever groups they list (None: a check of a chat)
    applications: tuple[str | None, ...]
    tools: tuple[Tool, ...] = ()
    cards: tuple[Card, ...] = ()
    routers: tuple[APIRouter, ...] = ()
    # (db, user id, capability, input, output) -> does this result carry screen text (D131)?
    screen_marked: Callable[[AsyncSession, uuid.UUID, str, Any, Any], Awaitable[bool]] | None = None

    @property
    def node_id(self) -> uuid.UUID:
        return uuid.uuid5(uuid.NAMESPACE_URL, f"topcoat:extension:{self.name}")


class ExtensionError(ValueError):
    pass


_INSTALLED: dict[str, Extension] = {}


def _problem(ext: Extension) -> str | None:
    if not _NAME.match(ext.name):
        return "the name is not 2 to 16 lower-case letters and digits"
    if ext.name in _INSTALLED:
        return "installed already"
    if ext.name in tool_groups.KEYS or ext.name in tool_groups.HUB_VIEWS:
        return "the name is taken by the core"
    prefix = f"{ext.name}."
    if tool_groups.group_of(prefix) is not None:
        return "the core has tools of this name"
    items: tuple[Tool | Card, ...] = (*ext.tools, *ext.cards)
    for item in items:
        if not item.capability.startswith(prefix):
            return f"{item.capability} does not start with {prefix}"
    taken = {c.kind for e in _INSTALLED.values() for c in e.cards}
    for card in ext.cards:
        if not card.kind.startswith(CARD_PREFIX) or len(card.kind) > 20 or card.kind in taken:
            return f"card kind {card.kind!r}: needs {CARD_PREFIX!r}, at most 20 characters, unused"
        taken.add(card.kind)
    if ext.tools and ext.screen_marked is None:
        return "read tools need a screen_marked check (D131)"
    return None


def install(ext: Extension) -> None:
    if (why := _problem(ext)) is not None:
        raise ExtensionError(f"extension {ext.name!r}: {why}")
    _INSTALLED[ext.name] = ext
    tool_groups.add_group(ext.name, ext.label)


def uninstall(name: str) -> None:
    if _INSTALLED.pop(name, None) is not None:
        tool_groups.remove_group(name)


def installed() -> tuple[Extension, ...]:
    return tuple(_INSTALLED.values())


def groups_for(application: str | None) -> tuple[str, ...]:
    """The extension groups a program has of its own (the person's profile still decides)."""
    return tuple(e.name for e in _INSTALLED.values() if application in e.applications)


def of_capability(capability: str) -> Extension | None:
    return _INSTALLED.get(capability.split(".", 1)[0])


def is_card(kind: str | None) -> bool:
    """A card of an extension, installed or not (None: a row that takes the column's default)."""
    return (kind or "").startswith(CARD_PREFIX)


def card(kind: str) -> tuple[Extension, Card] | None:
    for ext in _INSTALLED.values():
        for c in ext.cards:
            if c.kind == kind:
                return ext, c
    return None


def _entry(ext: Extension, node_id: str, item: Tool | Card) -> dict[str, Any]:
    return {
        "node_id": node_id,
        "node": ext.name,
        "capability": item.capability,
        "description": item.description,
        "input_schema": item.input_schema,
    }


def offered_tools(application: str | None) -> list[dict[str, Any]]:
    return [
        _entry(e, str(e.node_id), t)
        for e in _INSTALLED.values()
        if application in e.applications
        for t in e.tools
    ]


def offered_cards(application: str | None) -> list[dict[str, Any]]:
    return [
        {**_entry(e, "", c), "kind": c.kind}
        for e in _INSTALLED.values()
        if application in e.applications
        for c in e.cards
    ]


def find_tool(node_id: uuid.UUID, capability: str) -> tuple[Extension, Tool] | None:
    for ext in _INSTALLED.values():
        if ext.node_id == node_id:
            for tool in ext.tools:
                if tool.capability == capability:
                    return ext, tool
    return None


def input_problem(schema: dict[str, Any], given: Any) -> str | None:
    try:
        jsonschema.Draft202012Validator(schema).validate(given)
    except jsonschema.ValidationError as exc:
        return exc.message[:200]
    return None
