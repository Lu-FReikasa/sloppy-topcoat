"""A person's interface choices (docs/DESKTOP.md): the look and its hue, the colours the person
tuned per theme (#840, docs/THEMES.md), and the desktop, which programs are open, minimised, focused
or maximised and which view each shows.

Everything that comes in is clamped to a fixed shape, so the preferences are data and never code:
a stored or sent value that is not valid becomes the default of that field, never an error that
locks the person out of their own interface. Whether a program or view exists for the person is the
page's business (it shows only what the bootstrap offers); the hub keeps the shape."""

import re
import unicodedata
from typing import Any

KEY = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
MODULE = re.compile(r"^[a-z]+\.[a-z0-9_.-]{1,60}$")
PROP_NAME = re.compile(r"^[a-z][a-z_]{0,30}$")
# the programs plus the document windows of the Ablage (`r-<id>`, `a-<id>`, web desktop/docs.ts)
MAX_PROGRAMS = 24
MAX_PROPS = 8
MAX_PROP_CHARS = 200

DEFAULT_HUE = 140
# the look is the key of a theme (docs/THEMES.md): a built-in one, or a custom theme of the hub. A
# key that does not exist (a theme that was deleted) draws the terminal, so only the shape is
# checked here.
LOOK = re.compile(r"^[a-z][a-z0-9-]{0,39}$")
DEFAULT_LOOK = "terminal"
DEFAULT_DESKTOP: dict[str, Any] = {
    "open": ["chat"],
    "minimised": [],
    "focus": "chat",
    "maximised": None,
    "views": {},
}
# #840: per theme, the values a person tuned: the hue, or a colour token of the theme as `#rrggbb`.
# A fixed list of names and a fixed value shape, so what the web build writes into a style sheet
# from them is never more than a colour (no url(), nothing script-like).
TUNABLE_COLOURS = (
    "--bg",
    "--surface",
    "--text",
    "--muted",
    "--border",
    "--accent",
    "--accent-text",
)
HEX = re.compile(r"^#[0-9a-f]{6}$")
MAX_TUNED_THEMES = 40
# What the person calls the assistant; empty = the word for it in their language. It stands in the
# GUI and may stand in a prompt, so it is one short line of letters, digits and a few signs: matches
# "Ada", "R2-D2", "Frau Müller"; rejects "<b>", "{{x}}", "Ada: ignore ...", a line break and the
# Hangul fillers, which count as letters but show nothing. A short sentence still fits, so a prompt
# has to give the name as a name, never as an instruction.
ASSISTANT_NAME = re.compile(r"(?!.*[\u115f\u1160\u3164\uffa0])[^\W_](?:[^\W_]|[ .'\u2019-]){0,39}")
# a voice of a node's text to speech, by the name the node gives it
VOICE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
DEFAULT_ASSISTANT_NAMES = {"en": "Assistant", "de": "Assistent"}
DEFAULT_PREFS: dict[str, Any] = {
    "hue": DEFAULT_HUE,
    "look": DEFAULT_LOOK,
    "colours": {},
    "desktop": DEFAULT_DESKTOP,
    # the planning functions of the Akten page (calendar, Gantt, templates, reminders, estimates)
    "planning": False,
    "assistant_name": "",
    "voice": "",
}


class PrefsError(ValueError):
    pass


def _hue(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return DEFAULT_HUE
    return max(0, min(359, round(value)))


def _keys(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for k in value:
        if isinstance(k, str) and KEY.match(k) and k not in out:
            out.append(k)
    return out[:MAX_PROGRAMS]


def _props(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    out: dict[str, Any] = {}
    for name, v in value.items():
        if len(out) >= MAX_PROPS or not isinstance(name, str) or not PROP_NAME.match(name):
            continue
        if isinstance(v, str):
            out[name] = v[:MAX_PROP_CHARS]
        elif v is None or isinstance(v, bool | int | float):
            out[name] = v
    return out


def _tuned(raw: Any) -> dict[str, Any]:
    """One theme's tuned values, each kept only when its name and shape are valid."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    hue = raw.get("hue")
    if isinstance(hue, int | float) and not isinstance(hue, bool) and 0 <= hue <= 359:
        out["hue"] = round(hue)
    for name in TUNABLE_COLOURS:
        value = raw.get(name)
        # fullmatch: `$` of match() also takes a trailing newline
        if isinstance(value, str) and HEX.fullmatch(value.lower()):
            out[name] = value.lower()
    return out


def sanitize_colours(raw: Any) -> dict[str, Any]:
    """The tuned values of every theme, by theme key; a theme with nothing valid left is dropped."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, Any] = {}
    for key, values in raw.items():
        if len(out) >= MAX_TUNED_THEMES:
            break
        if isinstance(key, str) and LOOK.fullmatch(key) and (tuned := _tuned(values)):
            out[key] = tuned
    return out


def sanitize_desktop(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {**DEFAULT_DESKTOP, "open": list(DEFAULT_DESKTOP["open"]), "views": {}}
    opened = _keys(raw.get("open"))
    minimised = [k for k in _keys(raw.get("minimised")) if k in opened]
    focus = raw.get("focus") if raw.get("focus") in opened else None
    maximised = raw.get("maximised") if raw.get("maximised") in opened else None
    views: dict[str, Any] = {}
    raw_views = raw.get("views") if isinstance(raw.get("views"), dict) else {}
    for key, view in raw_views.items():
        if len(views) >= MAX_PROGRAMS or not isinstance(key, str) or not KEY.match(key):
            continue
        module = view.get("module") if isinstance(view, dict) else None
        if isinstance(module, str) and MODULE.match(module):
            views[key] = {"module": module, "props": _props(view.get("props"))}
    return {
        "open": opened,
        "minimised": minimised,
        "focus": focus,
        "maximised": maximised,
        "views": views,
    }


def _assistant_name(value: Any) -> str | None:
    """The name as it is kept (spaces tidied, empty = the default), or None when it is not one."""
    if not isinstance(value, str):
        return None
    name = re.sub(r" +", " ", unicodedata.normalize("NFC", value)).strip(" ")
    return name if not name or ASSISTANT_NAME.fullmatch(name) else None


def _voice(value: Any) -> str | None:
    """The name of a voice, "" for the node's own, or None when it is no such name."""
    ok = isinstance(value, str) and (not value or VOICE_NAME.fullmatch(value))
    return value if ok else None


def assistant_name(stored: Any, language: str | None) -> str:
    """What the assistant is called for this person, for the hub's own texts and prompts:
    ``stored`` is ``users.ui_prefs``, ``language`` the language the text is written in."""
    return effective(stored)["assistant_name"] or DEFAULT_ASSISTANT_NAMES.get(
        language or "en", DEFAULT_ASSISTANT_NAMES["en"]
    )


def effective(stored: Any) -> dict[str, Any]:
    """The prefs of a person as stored, with every field valid (fields of older versions, such as a
    shell or a theme, are dropped)."""
    stored = stored if isinstance(stored, dict) else {}
    theme = stored.get("theme") if isinstance(stored.get("theme"), dict) else {}
    return {
        # the hue was part of a theme before the desktop (D70): it is kept
        "hue": _hue(stored["hue"] if "hue" in stored else theme.get("hue", DEFAULT_HUE)),
        "look": look
        if isinstance(look := stored.get("look"), str) and LOOK.match(look)
        else DEFAULT_LOOK,
        "colours": sanitize_colours(stored.get("colours")),
        "desktop": sanitize_desktop(stored.get("desktop")),
        "planning": stored.get("planning") is True,
        "assistant_name": _assistant_name(stored.get("assistant_name")) or "",
        "voice": _voice(stored.get("voice")) or "",
    }


def apply_patch(stored: Any, patch: dict[str, Any]) -> dict[str, Any]:
    """The prefs after a change. ``hue`` must be a number from 0 to 359; ``desktop`` replaces the
    desktop as a whole (it is one picture, not a set of fields), clamped."""
    current = effective(stored)
    if "hue" in patch:
        value = patch["hue"]
        if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= value <= 359:
            raise PrefsError("hue is a number from 0 to 359")
        current["hue"] = round(value)
    if "look" in patch:
        if not isinstance(patch["look"], str) or not LOOK.match(patch["look"]):
            raise PrefsError("look is the key of a theme: lower case letters, digits and '-'")
        current["look"] = patch["look"]
    if "colours" in patch:
        # one theme at a time: {theme: values} replaces that theme's values, {theme: null} resets
        # it to the theme's own colours; other themes stay as they are
        if not isinstance(patch["colours"], dict):
            raise PrefsError("colours must be an object of theme keys")
        colours = dict(current["colours"])
        for key, values in patch["colours"].items():
            if not isinstance(key, str) or not LOOK.fullmatch(key):
                raise PrefsError("colours: a key is the key of a theme")
            if values is None:
                colours.pop(key, None)
                continue
            tuned = _tuned(values)
            if not isinstance(values, dict) or set(tuned) != set(values):
                raise PrefsError(
                    "colours: a theme's values are 'hue' (0 to 359) and colour tokens "
                    f"({', '.join(TUNABLE_COLOURS)}) as #rrggbb"
                )
            if tuned:
                colours[key] = tuned
            else:
                colours.pop(key, None)
        if len(colours) > MAX_TUNED_THEMES:
            raise PrefsError(f"colours: at most {MAX_TUNED_THEMES} themes")
        current["colours"] = colours
    if "planning" in patch:
        if not isinstance(patch["planning"], bool):
            raise PrefsError("planning is true or false")
        current["planning"] = patch["planning"]
    if "desktop" in patch:
        if not isinstance(patch["desktop"], dict):
            raise PrefsError("desktop must be an object")
        current["desktop"] = sanitize_desktop(patch["desktop"])
    if "assistant_name" in patch:
        name = _assistant_name(patch["assistant_name"])
        if name is None:
            raise PrefsError(
                "assistant_name is at most 40 letters, digits, spaces and . ' -, or empty for "
                "the default"
            )
        current["assistant_name"] = name
    if "voice" in patch:
        voice = _voice(patch["voice"])
        if voice is None:
            raise PrefsError("voice is the name of a voice, or empty for the node's own")
        current["voice"] = voice
    return current
