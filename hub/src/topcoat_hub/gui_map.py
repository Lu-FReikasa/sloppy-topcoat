"""The GUI map: every view of the web GUI with its buttons, fields and tabs (``topcoat.guide``).

``proto/ui/gui-map.json`` is generated from the web source (``web/scripts/lib/gui-map.mjs``), with
the names in both languages; the web tests fail when it is out of date. This module joins it with
the programs of the hub (``ui/seeds.py``: which view is in which area) and finds a place in it:

- :meth:`GuiMap.label` — a control or view by its name. A name the GUI does not have is not found.
- :meth:`GuiMap.search` — the places that fit the words of a question.
- :meth:`GuiMap.place` — one place by its reference, for the hand-written topics
  (``page.chat#proposal.run``: a view and the catalogue key of a control in it).

What a control does is its help text in the GUI or the sentence the handbook has for it
(``handbook.py``).

The names come from the web build, never from the model, so a place is always one that exists."""

import json
import math
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from topcoat_hub import handbook
from topcoat_hub.ui.prefs import DEFAULT_ASSISTANT_NAMES
from topcoat_hub.ui.seeds import BUILTIN_TEMPLATES

MAX_PLACES = 5
MAX_CONTROLS = 40  # of a view that was asked for by name
_HELP_CHARS = 200
# the frame around every view: the browser's navigation or the windows of the desktop client
_SHELL = "shell."

_PLACEHOLDER = re.compile(r"{{.*?}}")
_WORD = re.compile(r"\w+", re.UNICODE)
# words that say nothing about the place
_STOP_WORDS = """
    a an and are be button can change click do does find for from get go how i in into is it me menu
    my of off on or page see set show tab that the there this to topcoat turn use want what when
    where which with you
    aber ändere ändern auf aus bei bin das dem den der die ein eine einen einer es finde für geht
    gibt ich im in ist kann klicke knopf man mein meine meinen mich mir mit muss oder schalter sehe
    sehen seite sich sie und stelle stellen von was wie wo zeig zu zum zur um über"""
_STOP = frozenset(_STOP_WORDS.split())

# what a person calls the thing beside its name: "the Run button", "Knopf Ausführen"
_KIND = """
    the a der die das den button field tab view page menu link switch option setting section
    knopf schaltfläche feld reiter ansicht seite menü schalter einstellung abschnitt"""
_KIND_WORDS = frozenset(_KIND.split())
_STEP = re.compile(r"\s*[>\u203a\u2192]\s*")

_ENDINGS = frozenset(
    ("s", "es", "e", "n", "en", "er", "ern", "ed", "ing", "d", "t", "te", "st", "ung", "ungen")
)


def is_shell(view: str) -> bool:
    return view.startswith(_SHELL)


def words(text: str) -> list[str]:
    found = _WORD.findall(_PLACEHOLDER.sub(" ", text).casefold().replace("ß", "ss"))
    return [w for w in found if w not in _STOP]


def _plain(text: str) -> str:
    """A name for comparing: without case, quotes, arrows and dots at its ends."""
    return " ".join(re.sub(r"[^\w\s{}&+/%-]", " ", text.casefold().replace("ß", "ss")).split())


def _same(asked: str, name: str) -> bool:
    """``asked`` is the name; a placeholder in it (``Apply all ({{count}})``) fits anything."""
    if _PLACEHOLDER.search(name):
        parts = [_plain(p) for p in _PLACEHOLDER.split(name)]
        if sum(len(p) for p in parts) < 3:
            return False  # "{{a}}: {{b}}" would be any text
        pattern = r"\s*".join([re.escape(parts[0]), *(r".*?\s*" + re.escape(p) for p in parts[1:])])
        return re.fullmatch(pattern, asked) is not None
    return asked == _plain(name)


def _bare(asked: str) -> str:
    """A plain name without the words for its kind at its ends."""
    found = asked.split()
    while found and found[0] in _KIND_WORDS:
        found.pop(0)
    while found and found[-1] in _KIND_WORDS:
        found.pop()
    return " ".join(found)


def alike(a: str, b: str) -> bool:
    """Two forms of a word: the same, or one with an ending (sheet/sheets, bestätige/bestätigen)."""
    if a == b:
        return True
    short, long = sorted((a, b), key=len)
    if len(short) < 4 or not long.startswith(short):
        return False
    return long[len(short) :] in _ENDINGS


def _said(text: str, language: str) -> str:
    """A name as the model reads it: the assistant by its default name, and "…" for what the page
    puts in ("… bearbeiten"), never a placeholder. (The places keep it, so a label with the
    person's own name for the assistant is found too.)"""
    return _PLACEHOLDER.sub(
        "…", text.replace("{{assistantName}}", DEFAULT_ASSISTANT_NAMES[language])
    )


def _way(*steps: str) -> str:
    """The steps to a place, a repeated name once (the view Sheets of the program Sheets)."""
    return " > ".join(s for i, s in enumerate(steps) if i == 0 or s != steps[i - 1])


@dataclass(frozen=True)
class Place:
    """A view, a tab of a view, or a control in one."""

    view: str
    key: str  # the catalogue key of the control; "" for the view itself
    kind: str
    en: str
    de: str
    link: str | None
    path_en: str
    path_de: str
    admin: bool
    help: str = ""
    words: str = ""  # further words it is found by
    texts: tuple[str, ...] = field(default=(), compare=False)

    def shown(self) -> dict[str, Any]:
        en, de = _said(self.en, "en"), _said(self.de, "de")
        way_en, way_de = _said(self.path_en, "en"), _said(self.path_de, "de")
        out: dict[str, Any] = {
            "label": en if en == de else {"en": en, "de": de},
            "kind": self.kind,
            "where": way_en,
        }
        if way_de != way_en:
            out["where_de"] = way_de
        if self.link:
            out["link"] = self.link
        if self.help:
            cut = len(self.help) > _HELP_CHARS
            does = self.help[:_HELP_CHARS].rstrip() + " …" if cut else self.help
            out["does"] = _said(does, "en")
        if self.admin:
            out["admins_only"] = True
        return out


class GuiMap:
    def __init__(
        self,
        raw: dict[str, Any],
        programs: Iterable[dict[str, Any]],
        pages: dict[str, handbook.Source] | None = None,
    ) -> None:
        self.views: dict[str, dict[str, Any]] = {v["id"]: v for v in raw["views"]}
        self._told = handbook.told(pages or {}, self.views)
        self.areas: list[tuple[dict[str, str], list[str]]] = []
        self._area_of: dict[str, tuple[dict[str, str], bool]] = {}
        areas: list[Place] = []
        for p in sorted(programs, key=lambda p: p["position"]):
            name = raw["areas"].get(p["title_key"]) or {"en": p["title"], "de": p["title"]}
            views = [m for m in p["modules"] if m in self.views]
            self.areas.append((name, views))
            for m in views:
                self._area_of.setdefault(m, (name, p["requires_role"] == "admin"))
            shown = [self.views[m] for m in views]
            # an area named like its view is that view; of the others the name is a place too
            if shown and all(name["en"] != v["en"] for v in shown):
                only_admin = p["requires_role"] == "admin"
                areas.append(
                    Place(
                        shown[0]["id"],
                        f"area:{p['key']}",
                        "area",
                        name["en"],
                        name["de"],
                        f"#/w/{p['key']}",
                        name["en"],
                        name["de"],
                        only_admin,
                    )
                )
        self.places: list[Place] = []
        for view in self.views.values():
            self.places += self._places(view)
        self.places += areas
        self._by_ref = {(p.view, p.key): p for p in reversed(self.places)}
        # the words of each place, once: its name, what it does, the way to it
        self._words = [
            (
                frozenset(self.own_words(p)),
                frozenset(words(" ".join((p.help, *p.texts)))),
                frozenset(words(f"{p.path_en} {p.path_de}")),
                len(words(f"{p.en} {p.de}")),
            )
            for p in self.places
        ]
        self._seen_in = Counter(w for own, *_ in self._words for w in own)
        self._vocabulary = frozenset(w for a, b, c, _ in self._words for w in a | b | c)

    def _home(self, view: dict[str, Any]) -> tuple[tuple[str, ...], tuple[str, ...], bool] | None:
        """The steps to a view in both languages (Start, Chat) and whether only admins have it;
        None for a view no program offers."""
        if is_shell(view["id"]):
            return (view["en"],), (view["de"],), False
        area = self._area_of.get(view["id"])
        if area:
            name, admin = area
            return (name["en"], view["en"]), (name["de"], view["de"]), admin or view["admin"]
        opener = self.views.get(view.get("from") or "")
        home = self._home(opener) if opener else None
        if home is None:
            return None
        en, de, admin = home
        return (*en, view["en"]), (*de, view["de"]), admin or view["admin"]

    def _places(self, view: dict[str, Any]) -> list[Place]:
        home = self._home(view)
        if home is None:
            return []
        en, de, admin = home
        # a view that needs to know what to show (a node) is reached from its list
        opener = self.views.get(view.get("from") or "")
        link = view["link"] or (opener or {}).get("link")
        out = [
            Place(view["id"], "", "view", view["en"], view["de"], link, _way(*en), _way(*de), admin)
        ]
        tabs = {t["key"]: t for t in view.get("tabs", ())}
        for t in tabs.values():
            out.append(
                Place(
                    view["id"],
                    f"tab:{t['key']}",
                    "tab",
                    t["en"],
                    t["de"],
                    t["link"],
                    _way(*en, t["en"]),
                    _way(*de, t["de"]),
                    admin or t.get("admin", False),
                    words=t.get("words", ""),
                )
            )
        names = {c["key"]: c for c in view.get("controls", ())}
        for c in view.get("controls", ()):
            tab = tabs.get(c.get("tab", ""))
            around = [x for x in (tab, names.get(c.get("section", ""))) if x]
            says = self._told.get((view["id"], c["key"])) or c.get("help") or {}
            out.append(
                Place(
                    view["id"],
                    c["key"],
                    c["kind"],
                    c["en"],
                    c["de"],
                    c.get("link") or (tab["link"] if tab else link),
                    _way(*en, *(x["en"] for x in around)),
                    _way(*de, *(x["de"] for x in around)),
                    admin or bool(tab and tab.get("admin")),
                    help=says.get("en", ""),
                    words=c.get("words", ""),
                    texts=(says.get("de", ""),),
                )
            )
        return out

    # --- finding a place -----------------------------------------------------------------------

    def place(self, ref: str) -> Place:
        """The place of a reference (``page.chat``, ``page.models#tab:params``,
        ``page.chat#proposal.run``); a KeyError when the GUI has it no more."""
        view, _, key = ref.partition("#")
        return self._by_ref[(view, key)]

    def _named(self, asked: str) -> list[Place]:
        if not asked:
            return []
        exact = [p for p in self.places if asked in (_plain(p.en), _plain(p.de))]
        return exact or [p for p in self.places if _same(asked, p.en) or _same(asked, p.de)]

    def _on_the_way(self, name: str) -> list[Place]:
        """``Settings > Memory``: what the last step names, where the steps before lead to it."""
        *before, last = (_bare(_plain(step)) for step in _STEP.split(name))
        if not before:
            return []
        out = []
        for p in self._named(last):
            steps = {_plain(s) for way in (p.path_en, p.path_de) for s in way.split(" > ")}
            if steps.issuperset(before):
                out.append(p)
        return out

    def label(self, name: str) -> list[Place]:
        """The places that carry this name in one of the two languages; the name may come with
        the word for its kind (the Run button) or with the way to it (Settings > Memory)."""
        asked = _plain(name)
        found = self._named(asked) or self._on_the_way(name) or self._named(_bare(asked))
        # a view before its controls; the same name in the same place once
        seen: set[tuple[str, str]] = set()
        out = []
        for p in sorted(found, key=lambda p: (p.kind not in ("view", "area"), p.kind == "section")):
            if (p.path_en, p.en) not in seen:
                seen.add((p.path_en, p.en))
                out.append(p)
        return out

    def own_words(self, p: Place) -> list[str]:
        return words(f"{p.en} {p.de} {p.words}")

    def search(self, question: str, limit: int = MAX_PLACES) -> list[Place]:
        """The places that fit the words of a question, the best first. A word in the name counts
        most, rare words more than common ones; every place must fit in its own name or help."""
        asked = list(dict.fromkeys(words(question)))
        if not asked:
            return []
        total = len(self.places)
        forms = [
            (
                math.log(1 + total / (1 + self._seen_in.get(word, 0))),
                {w for w in self._vocabulary if alike(word, w)},
            )
            for word in asked
        ]
        scored: list[tuple[float, int, Place]] = []
        for i, (p, (own, says, around, length)) in enumerate(
            zip(self.places, self._words, strict=True)
        ):
            score = 0.0
            hit = 0.0
            for rare, meant in forms:
                if not meant.isdisjoint(own):
                    hit += rare * 3
                elif not meant.isdisjoint(says):
                    hit += rare
                if not meant.isdisjoint(around):
                    score += rare
            if hit:
                # a long name that holds the word by the way is a weaker hit than a short one
                scored.append((hit * (1 + 1 / (1 + length)) + score, -i, p))
        scored.sort(key=lambda s: (s[0], s[1]), reverse=True)
        best = [p for s, _, p in scored if s >= scored[0][0] / 2]
        out: list[Place] = []
        for p in best:
            if all((p.en, p.path_en) != (o.en, o.path_en) for o in out):
                out.append(p)
        return out[:limit]

    def way(self, ref: str) -> str:
        """The place of a reference in one line: the way to it, its German name, its address."""
        p = self.place(ref)
        whole = p.path_en if p.kind in ("view", "tab", "area") else f"{p.path_en} > {p.en}"
        german = p.path_de if p.kind in ("view", "tab", "area") else f"{p.path_de} > {p.de}"
        whole, german = _said(whole, "en"), _said(german, "de")
        out = whole if whole == german else f"{whole} (German: {german})"
        return f"{out} [{p.link}]" if p.link else out

    def controls_of(self, view: str) -> list[str]:
        """The names of what is on a view, both languages, without its headings (the first ones
        of a full view)."""
        names = [
            _said(p.en, "en") if p.en == p.de else f"{_said(p.en, 'en')} / {_said(p.de, 'de')}"
            for p in self.places
            if p.view == view and p.kind not in ("view", "area", "section", "parameter")
        ]
        return list(dict.fromkeys(names))[:MAX_CONTROLS]

    def overview(self) -> dict[str, list[str]]:
        """The areas with the names of their views."""

        def name(x: dict[str, Any]) -> str:
            return x["en"] if x["en"] == x["de"] else f"{x['en']} / {x['de']}"

        return {name(area): [name(self.views[v]) for v in views] for area, views in self.areas}


@lru_cache(maxsize=4)
def load(proto_root: Path) -> GuiMap:
    raw = json.loads((proto_root / "ui" / "gui-map.json").read_text(encoding="utf-8"))
    return GuiMap(raw, BUILTIN_TEMPLATES, handbook.load(proto_root))
