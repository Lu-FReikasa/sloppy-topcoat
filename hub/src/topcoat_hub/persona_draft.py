"""A persona drafted from a prompt (D128, #57): the program ``persona_design`` writes the persona
part of a plug-in manifest in the form ``persona`` (proto/agents/outputs/persona.schema.json), the
hub checks it, turns it into a draft persona plug-in (the format of #38) and shows it as the
task's result with a sample answer.

The figure is an input slot, never the model's work: a figure the task carries (a fenced
``figure`` block with the manifest's figure object: pixel layers, or a sprite sheet stored as an
asset of the persona's household template) goes into the draft as it is; without one the draft has
none. Generating a figure is #340 (the image step). Installing the draft is the person's click in
the registry (Administration > Applications > Plug-ins); nothing here stores or installs it.
"""

from __future__ import annotations

import json
import re
from typing import Any

from topcoat_hub import plugins
from topcoat_hub.plugin_registry import persona_problems

VERSION = "0.1.0"  # a draft's version; the registry takes it as the first one
MOODS = ("idle", "thinking", "working", "done", "error", "waiting")
_PROP_KEY = re.compile(r"^[a-z][a-z0-9-]{0,39}$")
_FIGURE = re.compile(r"```figure\s*\n(.*?)\n```", re.S)
MAX_LINT = 12
INSTALL = (
    "_Ein Entwurf: installiert ist er erst nach deinem Klick unter Administration > Anwendungen > "
    "Plug-ins (Manifest einfügen, prüfen, installieren)._"
)


def _object(text: str) -> tuple[dict[str, Any] | None, str]:
    """The JSON object in a model's answer, or None and why."""
    start, end = (text or "").find("{"), (text or "").rfind("}")
    if start < 0 or end <= start:
        return None, "the answer holds no JSON object; answer with the persona as ONE JSON object"
    try:
        doc = json.loads(text[start : end + 1])
    except ValueError as exc:
        return None, f"the persona is not valid JSON: {exc}"
    if not isinstance(doc, dict):
        return None, "the persona must be a JSON object"
    return doc, ""


def figure_slot(body: str) -> dict[str, Any] | None:
    """The figure a task gives its persona: the first fenced ``figure`` block of its text, when it
    holds a JSON object (the manifest checks it with the rest)."""
    m = _FIGURE.search(body or "")
    if not m:
        return None
    try:
        figure = json.loads(m.group(1))
    except ValueError:
        return None
    return figure if isinstance(figure, dict) else None


def manifest_of(persona: dict[str, Any], figure: dict[str, Any] | None = None) -> dict[str, Any]:
    """The draft plug-in of a persona the model wrote (the format of #38): an id of its own, the
    first version, and the figure from the slot. The model's ``props`` keep only the keys the
    manifest allows."""
    part = {k: v for k, v in persona.items() if k != "figure"}
    props = part.get("props")
    if isinstance(props, dict):
        part["props"] = {k: v for k, v in props.items() if _PROP_KEY.match(str(k))}
        if not part["props"]:
            del part["props"]
    if figure is not None:
        part["figure"] = figure
    key = str(part.get("key") or "persona")
    return {
        "id": f"persona-{key}"[:40],
        "version": VERSION,
        "title_key": f"plugins.persona-{key}.title"[:80],
        "persona": part,
    }


def manifest_problems(manifest: dict[str, Any]) -> list[str]:
    """What the registry would refuse in a draft before it is stored, as far as it can be told
    without the database: the manifest's schema and the persona's building blocks (D38, a key the
    hub ships itself). Whether a sprite is stored and whether another plug-in holds the key is the
    registry's check when the person installs it."""
    found = plugins.problems(manifest)
    return found or persona_problems(manifest)


def lint_persona_answer(text: str) -> list[str]:
    """The hub's own findings on a persona a model answered (the check block's lint "persona")."""
    doc, why = _object(text)
    if doc is None:
        return [why]
    found = manifest_problems(manifest_of(doc))
    lines = _object_of(doc.get("lines"))
    for mood in MOODS:
        got = _object_of(lines.get(mood))
        if len(got.get("de") or []) != len(got.get("en") or []):
            found.append(f"lines.{mood}: as many German as English lines (de and en say the same)")
    return found[:MAX_LINT]


def _object_of(value: Any) -> dict[str, Any]:
    """``value`` when a model wrote an object there, else an empty one."""
    return value if isinstance(value, dict) else {}


def _texts(value: Any) -> tuple[str, str]:
    value = _object_of(value)
    return str(value.get("de") or "-"), str(value.get("en") or "-")


def _cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def finish(
    text: str, sample: str = "", figure: dict[str, Any] | None = None
) -> tuple[str, list[str]]:
    """The result of a run: the persona shown for the person (role, settings, the lines per mood,
    the sample answer, the figure slot), the draft plug-in as a JSON block, and what the hub's
    check finds wrong with it (empty when the registry would take it)."""
    doc, why = _object(text)
    if doc is None:
        return text, [why]
    manifest = manifest_of(doc, figure)
    problems = manifest_problems(manifest)
    persona = manifest["persona"]
    comp = persona.get("components") if isinstance(persona.get("components"), dict) else {}
    role_de, role_en = _texts(comp.get("role"))
    ex_de, ex_en = _texts(persona.get("example"))
    settings = ", ".join(
        f"{k}: {comp[k]}"
        for k in ("address", "humor", "length", "ask", "transparency", "emojis", "evidence")
        if k in comp
    )
    parts = [
        f"# Persona-Entwurf: {persona.get('name') or persona.get('key')}",
        f"**Rolle (de):** {role_de}\n\n**Role (en):** {role_en}",
        f"**Einstellungen:** {settings or '-'}",
        f"**Beispielsatz:** {ex_de}\n\n**Example:** {ex_en}",
    ]
    rows = ["| Stimmung | de | en |", "| --- | --- | --- |"]
    lines = persona.get("lines") if isinstance(persona.get("lines"), dict) else {}
    for mood in (*MOODS, "queue"):
        got = persona.get("queue_lines") if mood == "queue" else lines.get(mood)
        got = got if isinstance(got, dict) else {}
        de = " / ".join(_cell(x) for x in got.get("de") or []) or "-"
        en = " / ".join(_cell(x) for x in got.get("en") or []) or "-"
        rows.append(f"| {mood} | {de} | {en} |")
    parts.append("## Sätze je Stimmung\n\n" + "\n".join(rows))
    if sample.strip():
        parts.append("## Probeantwort\n\n" + sample.strip())
    parts.append(
        "## Figur\n\n"
        + (
            "Aus der Aufgabe übernommen (`figure`)."
            if figure is not None
            else "Keine: die Figur ist ein Platz für ein Bild, das du gibst (ein `figure`-Block in "
            "der Aufgabe) oder das später der Bildschritt (#340) macht."
        )
    )
    parts.append(
        "## Plug-in-Entwurf\n\n"
        f"```json\n{json.dumps(manifest, ensure_ascii=False, indent=2)}\n```\n\n{INSTALL}"
    )
    if problems:
        parts.append("## Was die Prüfung findet\n\n" + "\n".join(f"- {p}" for p in problems))
    return "\n\n".join(parts), problems
