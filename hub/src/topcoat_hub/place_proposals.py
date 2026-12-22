"""The "open this place" card of Administration (ARCHITECTURE D139 item 4, answer 4a).

Administration finds a fix in a file it may only read. It puts forward the place: node, path, the
lines as they are and the lines instead, as plain text. The card is a way to the place, not an edit:
the click opens Files at those lines with the suggestion beside them, the person makes the change in
their own editor, and nothing changes on any machine. So it is not a D83 scope card and has no
deadline.

Before a card is made the hub itself reads the file with the person's own rights, below the saved
folders only (``files.read`` without a task, so never under a D137 release: Files does not open
those either), and finds the old lines in it. The line numbers on the card are the hub's; a place
the person could not open, or lines that are not there exactly once, make no card.

A fix in the node's own configuration, which no file read shows, names no file: its card opens the
node's settings page, where an admin changes the configuration with their own click.
"""

import json
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from topcoat_hub import desktop_guide, folder_releases

OPEN_PLACE = "open_place"  # the proposal kind
CAPABILITY = "files.show"  # the name the card and the model use
READ = "files.read"
APPLICATIONS = ("admin",)
SETTINGS = "node_settings"
MAX_TEXT = 4000
PAGE_BYTES = 49_152  # the most one files.read returns
MASK = "«masked:"  # what files.read shows in place of a secret
MAX_PAGES = 12  # a configuration file is small; a place further in is not looked for

DESCRIPTION = (
    "Take the person to a fix they make themselves, in a file of this node that you may only read "
    "(D139). Give the file's full path, `old`: the lines to change, whole lines copied exactly "
    "from files.read (enough of them that they stand in the file only once), and `new`: the lines "
    "instead (empty to remove them; to add lines, repeat the old ones with yours; never a line "
    "whose secret is masked). The person's click opens the file at those lines with your "
    "suggestion beside them; nothing is changed. For a setting of the Topcoat node itself give "
    f'{{"place": "{SETTINGS}", "new": "<which setting, which value>"}} instead: the click opens '
    "the node's settings page. Say in the proposal's reason what the change repairs."
)
SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["new"],
    "properties": {
        "path": {"type": "string", "minLength": 2, "maxLength": 1024},
        "old": {"type": "string", "minLength": 1, "maxLength": MAX_TEXT},
        "new": {"type": "string", "maxLength": MAX_TEXT},
        "place": {"enum": ["file", SETTINGS]},
    },
}

_TEXTS: dict[str, dict[str, dict[str, str]]] = {
    "file": {
        "en": {
            "effect": "Files opens {path} on {node} at {lines}, with the suggestion beside it. "
            "The click changes nothing: you make the change yourself, in your own editor.",
            "who_notices": "Nobody: the file is only read.",
            "way_back": "Nothing to undo. Keep a copy of the file before you change it.",
        },
        "de": {
            "effect": "Dateien öffnet {path} auf {node} bei {lines}, mit dem Vorschlag daneben. "
            "Der Klick ändert nichts: Die Änderung machst du selbst, in deinem eigenen Editor.",
            "who_notices": "Niemand: Die Datei wird nur gelesen.",
            "way_back": "Es gibt nichts zurückzunehmen. Heb dir eine Kopie der Datei auf, bevor du "
            "sie änderst.",
        },
    },
    SETTINGS: {
        "en": {
            "effect": "The settings page of {node} opens. The click changes nothing: you change "
            "the setting there yourself.",
            "who_notices": "Nobody, until you save a change on that page.",
            "way_back": "Nothing to undo. Note the old value before you change it.",
        },
        "de": {
            "effect": "Die Einstellungsseite von {node} öffnet sich. Der Klick ändert nichts: Die "
            "Einstellung änderst du dort selbst.",
            "who_notices": "Niemand, bis du auf der Seite eine Änderung speicherst.",
            "way_back": "Es gibt nichts zurückzunehmen. Merk dir den alten Wert, bevor du ihn "
            "änderst.",
        },
    },
}
_LINES = {"en": ("line {a}", "lines {a} to {b}"), "de": ("Zeile {a}", "Zeile {a} bis {b}")}

Invoke = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


def offered(
    application: str | None, admin: bool, nodes: list[tuple[str, str]]
) -> list[dict[str, Any]]:
    """One entry for each of ``nodes`` (id, name; those that read files), for Administration and
    an admin only: the two pages a click opens (Machines in Files, a node's settings) are theirs."""
    if application not in APPLICATIONS or not admin:
        return []
    return [
        {
            "node_id": node_id,
            "node": name,
            "capability": CAPABILITY,
            "kind": OPEN_PLACE,
            "description": DESCRIPTION,
            "input_schema": SCHEMA,
        }
        for node_id, name in nodes
    ]


@dataclass
class Prepared:
    """A place as the hub checked it: what the card stores and shows, or why there is none."""

    input: dict[str, Any] | None = None
    preview: str = ""
    why: str = ""


def _lines(text: str) -> list[str]:
    """The lines of a text without what no reader sees: the line ends and trailing blanks."""
    return [x.rstrip() for x in re.split(r"\r\n|\n|\r", text)]


def _block(text: str) -> list[str]:
    """The lines of a suggestion; empty lines around it do not count."""
    lines = _lines(text)
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return lines


def find(text: str, old: str) -> list[int]:
    """The numbers (from 1) of the lines at which ``old`` starts in ``text``, as whole lines."""
    have, want = _lines(text), _block(old)
    if not want:
        return []
    return [i + 1 for i in range(len(have) - len(want) + 1) if have[i : i + len(want)] == want]


def _path(value: Any) -> str:
    path = str(value or "").strip()
    # a drive-letter path escaped twice (C:\\X) means C:\X; any other path stays as it is
    return folder_releases.normal_path(path) if re.match(r"[A-Za-z]:", path) else path


def _unfit(new: str, old: str = "", path: str = "") -> str:
    """Why the suggestion must not be put on a card, or "". The person copies it into a real file:
    it holds nothing the card cannot show, and no mask in the place of a secret."""
    if MASK in new:
        return (
            "`new` holds a masked secret («masked:…»), which would overwrite the real one; "
            "leave that line out of `old` and `new`"
        )
    # a tab is a part of a file's lines; a character `old` has too was in the file before
    if desktop_guide.hidden(path) or desktop_guide.hidden(new) - set(old) - {"\t", "\n"}:
        return "`path` or `new` holds characters nobody can see (control or zero-width ones)"
    return ""


async def _read(invoke: Invoke, path: str) -> tuple[str, str]:
    """``(text, "")`` of the file from its start, or ``("", why)``."""
    text, offset = "", 0
    for _ in range(MAX_PAGES):
        out = await invoke({"path": path, "offset": offset, "limit": PAGE_BYTES})
        if not out.get("ok"):
            error = out.get("error") or {}
            return "", " ".join(str(error.get("message") or error.get("code") or "?").split())
        page = out.get("output") or {}
        text += str(page.get("content") or "")
        following = page.get("next_offset")
        if not isinstance(following, int) or following <= offset:
            break
        offset = following
    return text, ""


async def prepare(invoke: Invoke, args: dict[str, Any]) -> Prepared:
    """The place the model named, checked. ``invoke`` runs ``files.read`` on the node as the
    person, without a task."""
    new = "\n".join(_block(str(args.get("new") or "")))
    if args.get("place") == SETTINGS:
        if not new:
            return Prepared(why=f"{CAPABILITY}: `new` must say which setting and which value")
        if args.get("path") or args.get("old"):
            return Prepared(why=f"{CAPABILITY}: {SETTINGS} takes neither `path` nor `old`")
        if unfit := _unfit(new):
            return Prepared(why=f"{CAPABILITY}: {unfit}")
        return Prepared(input={"place": SETTINGS, "new": new}, preview=new)
    path, old = _path(args.get("path")), "\n".join(_block(str(args.get("old") or "")))
    if not path or not old:
        return Prepared(why=f"{CAPABILITY}: a file needs `path` and `old` (the lines as they are)")
    if old == new:
        return Prepared(why=f"{CAPABILITY}: `old` and `new` are the same")
    if unfit := _unfit(new, old, path):
        return Prepared(why=f"{CAPABILITY}: {unfit}")
    text, error = await _read(invoke, path)
    if error:
        # the node's words are data: quoted, never the hub's own sentence
        said = json.dumps(error[:400], ensure_ascii=False)
        return Prepared(
            why=f"{CAPABILITY}: the person cannot open {path} in Files, so a card would not help "
            f"(it must lie in a folder saved for reading): {said}"
        )
    at = find(text, old)
    if not at:
        return Prepared(
            why=f"{CAPABILITY}: `old` is not in {path}; copy whole lines exactly from files.read"
        )
    if len(at) > 1:
        return Prepared(
            why=f"{CAPABILITY}: `old` stands in {path} {len(at)} times; add the lines around it"
        )
    first, last = at[0], at[0] + len(old.split("\n")) - 1
    marks = [f"-{x}" for x in old.split("\n")] + [f"+{x}" for x in new.split("\n") if new]
    return Prepared(
        input={"place": "file", "path": path, "from": first, "to": last, "old": old, "new": new},
        preview="\n".join(marks),
    )


def texts(node: str, place: dict[str, Any], language: str | None) -> dict[str, str]:
    """The card's fixed sentences in the person's language; only the reason is the model's."""
    lang = "de" if language == "de" else "en"
    a, b = place.get("from"), place.get("to")
    lines = _LINES[lang][0 if a == b else 1].format(a=a, b=b)
    return {
        k: v.format(node=node, path=place.get("path", ""), lines=lines)
        for k, v in _TEXTS[place["place"]][lang].items()
    }


def opened(node_id: uuid.UUID, node: str, place: dict[str, Any]) -> dict[str, Any]:
    """What the click answers: where the page goes. No machine is asked."""
    return {"ok": True, "output": {"node_id": str(node_id), "node": node, **place}}
