"""One change to a sheet's ChordPro text, as the assistant proposes it (issue 2.56): a replaced
passage, a transposition or a capo. Pure: text in, text out; who may save it is not decided here.

The stored text is in sounding pitch (``chordpro``): a transposition moves the sounding chords, a
capo only changes how they are played (``{x_capo}``), the chords stay."""

from typing import Any

from topcoat_hub.sheets.chordpro import parse, write

KINDS = ("replace", "transpose", "capo")
MAX_CAPO = 12


def apply_edit(content: str, edit: dict[str, Any]) -> str:
    """``content`` with ``edit`` made. Raises ValueError (German text, it reaches the person) when
    the edit is unknown or does not fit: a replaced passage must occur exactly once."""
    kind = edit.get("kind")
    if kind == "replace":
        return _replace(content, str(edit.get("old") or ""), str(edit.get("new") or ""))
    if kind == "transpose":
        return write(parse(content).transpose(_int(edit.get("semitones"), "semitones")))
    if kind == "capo":
        capo = _int(edit.get("capo"), "capo")
        if not 0 <= capo <= MAX_CAPO:
            raise ValueError(f"Kapodaster {capo}: erlaubt sind 0 bis {MAX_CAPO}")
        sheet = parse(content)
        sheet.capo = capo
        return write(sheet)
    raise ValueError(f"unbekannte Änderung {kind!r}; möglich: {', '.join(KINDS)}")


def _replace(content: str, old: str, new: str) -> str:
    if not old:
        raise ValueError("die Stelle, die ersetzt werden soll, ist leer")
    found = content.count(old)
    if found == 0:
        raise ValueError(f"{old!r} kommt im Sheet nicht vor")
    if found > 1:
        raise ValueError(f"{old!r} kommt mehrmals vor ({found} Mal); nimm mehr vom Text dazu")
    return content.replace(old, new, 1)


def _int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} muss eine ganze Zahl sein")
    return value
