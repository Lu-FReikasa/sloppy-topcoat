"""The handbook pages of the GUI (D107, amended): one page per window, what it is for and what
its controls do.

A page is put together when it is read. Names, places and links come from the GUI map
(``gui_map.py``), so a page never names a button that is gone; the sentences come from
``proto/ui/handbook/<view>.json``, in both languages, by the same keys as the map.

Each sentence stores the ``label`` it was written for. When the map has another one now, the
sentence may be wrong and is not used: the control counts as not described, like one that never
had a sentence. ``topcoat.guide`` reads the same sentences (``told``)."""

import re
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# what a person can use; a heading or a parameter is no control of its own
CONTROLS = frozenset({"button", "field", "choice", "switch", "tab", "link"})
# the id of a handbook page where the wiki has a page's id: "app:page.sheets"
PREFIX = "app:"

_NAME = "{{assistantName}}"
_COUNT = re.compile(r"\s*\({{\w+}}\)")
_PLACEHOLDER = re.compile(r"{{\w+}}")


class _Part(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Said(_Part):
    en: str = Field(min_length=1)
    de: str = Field(min_length=1)


class Entry(_Part):
    key: str
    # the names the control had when the sentence was written
    label: Said
    # both or none: without them the help text of the GUI itself is shown
    en: str = ""
    de: str = ""


class Picture(_Part):
    """A picture of the window; the file is in the hub's database (``handbook_pictures.py``)."""

    # how to get there stands under this name in web/scripts/lib/handbook-shots.mjs
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{0,39}$")
    shows: Said


class Group(_Part):
    title: Said
    picture: Picture | None = None
    controls: list[Entry] = Field(min_length=1)


class Source(_Part):
    """One file: the texts of one window."""

    view: str
    about: Said
    picture: Picture | None = None
    groups: list[Group]
    # controls the page does not list: they explain themselves, or the map finds them in a shared
    # component and this window never shows them
    left_out: dict[str, Literal["obvious", "elsewhere"]] = Field(default_factory=dict)

    def entries(self) -> Iterator[Entry]:
        for group in self.groups:
            yield from group.controls

    def pictures(self) -> dict[str, Picture]:
        found = [self.picture, *(g.picture for g in self.groups)]
        return {p.name: p for p in found if p}


@lru_cache(maxsize=4)
def load(proto_root: Path) -> dict[str, Source]:
    """The windows that have a page, by their view."""
    files = sorted((proto_root / "ui" / "handbook").glob("*.json"))
    pages = [Source.model_validate_json(f.read_text(encoding="utf-8")) for f in files]
    return {p.view: p for p in pages}


def for_everybody(view: dict[str, Any]) -> dict[str, Any]:
    """A view of the map without the controls of the tabs only admins have (Settings, System)."""
    admins = {t["key"] for t in view.get("tabs", ()) if t.get("admin")}
    return {**view, "controls": [c for c in view["controls"] if c.get("tab") not in admins]}


def _controls(view: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The controls of a view of the map by key; the same key twice (a button and a switch) once."""
    out: dict[str, dict[str, Any]] = {}
    for c in view.get("controls", ()):
        if c["kind"] in CONTROLS:
            out.setdefault(c["key"], c)
    return out


def _says(entry: Entry, control: dict[str, Any] | None) -> dict[str, str] | None:
    """The sentence of a control in both languages, or None when there is none that holds."""
    if control is None or (control["en"], control["de"]) != (entry.label.en, entry.label.de):
        return None
    if entry.en and entry.de:
        return {"en": entry.en, "de": entry.de}
    return control.get("help")


def undescribed(source: Source, view: dict[str, Any]) -> list[dict[str, Any]]:
    """The controls of a view of the map that its page has no sentence for: new ones, and those
    with another name than the sentence was written for."""
    entries = {e.key: e for e in source.entries()}
    return [
        c
        for key, c in _controls(view).items()
        if key not in source.left_out and not (key in entries and _says(entries[key], c))
    ]


def told(pages: dict[str, Source], views: dict[str, Any]) -> dict[tuple[str, str], dict[str, str]]:
    """``(view, key) -> sentence`` for the map: every sentence that still fits its control."""
    out = {}
    for page in pages.values():
        controls = _controls(views.get(page.view, {}))
        for entry in page.entries():
            says = _says(entry, controls.get(entry.key))
            if says:
                out[(page.view, entry.key)] = says
    return out


def plain(text: str, assistant: str) -> str:
    """A name or sentence of the catalogue as a page shows it: the assistant by its name, a count
    in brackets gone, any other value that only the window knows as dots."""
    return _PLACEHOLDER.sub("…", _COUNT.sub("", text.replace(_NAME, assistant)))


def _shown(
    picture: Picture | None, kept: dict[str, dict[str, Any]], language: str, assistant: str
) -> dict[str, Any] | None:
    """A picture with what it shows; None while the hub has none in this language."""
    if picture is None or picture.name not in kept:
        return None
    return {**kept[picture.name], "shows": plain(getattr(picture.shows, language), assistant)}


def about(
    source: Source, language: str, assistant: str, kept: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    return {
        "about": plain(getattr(source.about, language), assistant),
        "picture": _shown(source.picture, kept, language, assistant),
    }


def compose(
    source: Source,
    view: dict[str, Any],
    language: str,
    assistant: str,
    kept: dict[str, dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """The groups of a page in one language, and the names of the controls without a sentence."""
    controls = _controls(view)
    groups = []
    for group in source.groups:
        rows = []
        for entry in group.controls:
            control = controls.get(entry.key)
            says = _says(entry, control)
            if control is None or not says:
                continue
            rows.append(
                {
                    "key": entry.key,
                    "name": plain(control[language], assistant),
                    "text": plain(says[language], assistant),
                }
            )
        if rows:
            title = plain(getattr(group.title, language), assistant)
            picture = _shown(group.picture, kept or {}, language, assistant)
            groups.append({"title": title, "picture": picture, "controls": rows})
    rest = [plain(c[language], assistant) for c in undescribed(source, view)]
    return groups, list(dict.fromkeys(rest))
