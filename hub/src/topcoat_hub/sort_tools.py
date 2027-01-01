"""The hub's side of sorting downloads (D162): who may use which folder, what grounds a card and
what the card says. The node does the work and checks the paths."""

import json
from typing import Any

PREFIXES = ("sort.", "tracks.")
# reads whose output names files: they ground a card
READS = frozenset({"sort.scan", "sort.list", "tracks.list"})
_AREA_KEYS = ("area", "to_area", "copy_area")


def handles(capability: str) -> bool:
    return capability.startswith(PREFIXES)


def refusal(admin: bool, config: dict[str, Any], capability: str, tool_input: Any) -> str | None:
    """Why this person may not use a folder the input names: ``tools.sort_areas[].admins_only``."""
    if admin or not handles(capability) or not isinstance(tool_input, dict):
        return None
    closed = {
        a.get("name")
        for a in (config.get("tools") or {}).get("sort_areas") or []
        if a.get("admins_only")
    }
    for key in _AREA_KEYS:
        if tool_input.get(key) in closed:
            return f"the area {tool_input[key]} is the administrators'"
    return None


def ground(tool_input: dict[str, Any], excerpts: list[str]) -> str | None:
    """``None`` when every file the card acts on was shown by a read of this run. The new name, the
    folder it goes to and new track values are the model's: the card shows them to the person."""
    shown = "\n".join(excerpts)
    for key in ("path", "copy_path"):
        value = tool_input.get(key)
        if value is None:
            continue
        name = str(value).rsplit("/", 1)[-1]
        # an excerpt is JSON text or the parsed value printed: accept either spelling
        if not name or not any(
            s in shown
            for s in (name, json.dumps(name)[1:-1], json.dumps(name, ensure_ascii=False)[1:-1])
        ):
            return f"no cited listing shows {name!r}"
    return None


_LABELS = {
    "en": {
        "from": "From",
        "to": "To",
        "copy": "Library copy",
        "file": "File",
        "keep": "Tracks kept, in this order",
        "track": "Track",
    },
    "de": {
        "from": "Von",
        "to": "Nach",
        "copy": "Kopie in der Sammlung",
        "file": "Datei",
        "keep": "Spuren, die bleiben, in dieser Reihenfolge",
        "track": "Spur",
    },
}

# capability -> language -> (effect, who notices, way back)
_TEXTS: dict[str, dict[str, tuple[str, str, str]]] = {
    "sort.place": {
        "en": (
            "The file is copied into the library under the new name. Nothing is overwritten.",
            "Whoever looks at that library folder.",
            "Delete the new copy; the download is still where it was.",
        ),
        "de": (
            "Die Datei wird unter dem neuen Namen in die Sammlung kopiert. "
            "Nichts wird überschrieben.",
            "Wer in diesen Ordner der Sammlung schaut.",
            "Die neue Kopie löschen; der Download liegt noch an seinem Platz.",
        ),
    },
    "sort.quarantine": {
        "en": (
            "The download moves into the quarantine, only if a full checksum matches "
            "the library copy.",
            "A torrent client still seeding this file stops finding it.",
            "Move the file back out of .topcoat-quarantine.",
        ),
        "de": (
            "Der Download wandert in die Quarantäne, nur wenn eine volle Prüfsumme zur Kopie "
            "in der Sammlung passt.",
            "Ein Torrent-Programm, das die Datei noch verteilt, findet sie nicht mehr.",
            "Die Datei aus .topcoat-quarantine zurückschieben.",
        ),
    },
    "tracks.edit": {
        "en": (
            "Names, language or marks of tracks change inside the file.",
            "Whoever plays this file.",
            "Set the old values again; the result of this card lists them.",
        ),
        "de": (
            "Namen, Sprache oder Markierungen von Spuren ändern sich in der Datei.",
            "Wer diese Datei abspielt.",
            "Die alten Werte wieder setzen; das Ergebnis dieser Karte nennt sie.",
        ),
    },
    "tracks.remux": {
        "en": (
            "The file is written anew with only the tracks listed. This takes minutes.",
            "Whoever plays this file; the other tracks are not in it any more.",
            "Move the original back from .topcoat-quarantine.",
        ),
        "de": (
            "Die Datei wird neu geschrieben, nur mit den genannten Spuren. Das dauert Minuten.",
            "Wer diese Datei abspielt; die anderen Spuren sind nicht mehr drin.",
            "Das Original aus .topcoat-quarantine zurückschieben.",
        ),
    },
}


def texts(capability: str, language: str | None) -> dict[str, str]:
    effect, who, back = _TEXTS[capability]["de" if language == "de" else "en"]
    return {"effect": effect, "who_notices": who, "way_back": back}


def preview(capability: str, tool_input: dict[str, Any], language: str | None) -> str:
    """The exact paths, in the hub's words: what the person reads before the click."""
    t = _LABELS["de" if language == "de" else "en"]
    i = tool_input

    def join(*parts: Any) -> str:
        return "/".join(str(p) for p in parts if p)

    source = join(i.get("area"), i.get("path"))
    if capability == "sort.place":
        target = join(i.get("to_area"), i.get("to_folder"), i.get("name"))
        return f"{t['from']}: {source}\n{t['to']}:  {target}"
    if capability == "sort.quarantine":
        return f"{t['file']}: {source}\n{t['copy']}: {join(i.get('copy_area'), i.get('copy_path'))}"
    lines = [f"{t['file']}: {source}"]
    if capability == "tracks.remux":
        lines.append(f"{t['keep']}: {', '.join(str(k) for k in i.get('keep') or [])}")
    for e in i.get("edits") or []:
        changes = ", ".join(f"{k}={v}" for k, v in e.items() if k != "id")
        lines.append(f"{t['track']} {e.get('id')}: {changes}")
    return "\n".join(lines)


def card(
    capability: str,
    tool_input: dict[str, Any],
    live: list[str],
    evidence: dict[str, Any],
    fields: dict[str, str],
    language: str | None,
) -> tuple[str | None, str]:
    """Why no card comes of this, or its preview; ``fields`` gets the hub's texts. The files must
    come from a read of the run (D162)."""
    excerpts = [
        evidence[r].excerpt or ""
        for r in live
        if (evidence[r].source or {}).get("capability") in READS
    ]
    if why_not := ground(tool_input, excerpts):
        return why_not, ""
    fields.update(texts(capability, language))
    return None, preview(capability, tool_input, language)
