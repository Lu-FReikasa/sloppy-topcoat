"""Personas carried by data plug-ins (#20, D105 step 3, D38): a plug-in's ``persona`` block is the
source of its household persona template, as ``persona_data/personas.json`` is for the others.

A template follows the version of its plug-in in force (at start and after every change in the
registry) as long as nobody edited it. A disabled or removed plug-in leaves its template alone:
a person whose persona it is keeps it; only the figure goes (the client draws the figures of the
enabled plug-ins only).
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub import personas
from topcoat_hub.models import HOUSEHOLD_ID, Persona
from topcoat_hub.plugin_registry import Registry

log = logging.getLogger(__name__)

# what a template's defaults hold that is not part of its text and not the plug-in's
KEPT = ("voice", "gender")


def template_of(manifest: dict[str, Any]) -> dict[str, Any] | None:
    """The persona template a manifest describes (key, name, components, example), or None when it
    carries no persona text."""
    persona = manifest.get("persona")
    if not isinstance(persona, dict) or not isinstance(persona.get("components"), dict):
        return None
    return {
        "key": persona["key"],
        "name": persona["name"],
        "components": personas.clean_components(persona["components"]),
        "example": personas.clean_example(persona.get("example")),
        "marker": f"{manifest['id']}@{manifest['version']}",
    }


async def sync(db: AsyncSession) -> int:
    """Bring the household templates of the enabled plug-ins with a persona to the version in
    force; the caller commits. Returns how many templates were written."""
    active, _registered = await Registry(db).state()
    if not active:
        return 0
    lib = personas.library()
    existing = {p.key: p for p in await personas.PersonaStore(db, HOUSEHOLD_ID).templates(True)}
    written = 0
    for manifest in active.values():
        try:
            t = template_of(manifest)
        except personas.PersonaError as exc:  # stored before the check existed
            log.warning(
                "personas: the plug-in %r carries an invalid persona: %s", manifest["id"], exc
            )
            continue
        if t is None:
            continue
        row = existing.get(t["key"])
        # what is not part of the text (a voice an admin picked, D127) stays
        kept = {k: v for k, v in ((row.defaults or {}) if row else {}).items() if k in KEPT}
        defaults = {**lib["defaults"], **kept, "_plugin": t["marker"], "_edited": False}
        if row is None:
            db.add(
                Persona(
                    user_id=HOUSEHOLD_ID,
                    scope="household",
                    key=t["key"],
                    name=t["name"],
                    version=1,
                    components=t["components"],
                    example=t["example"],
                    defaults=defaults,
                )
            )
            written += 1
            continue
        old = row.defaults or {}
        if old.get("_edited") or old.get("_plugin") == t["marker"]:
            continue
        same = (row.name, row.components, row.example) == (t["name"], t["components"], t["example"])
        row.defaults = defaults
        if not same:
            row.name, row.components, row.example = t["name"], t["components"], t["example"]
            row.version += 1
        written += 1
    await db.flush()
    return written


async def ensure(sessionmaker: async_sessionmaker[AsyncSession]) -> int:
    """At start: the templates of the plug-ins' personas, in one transaction."""
    async with sessionmaker() as db:
        written = await sync(db)
        await db.commit()
    return written
