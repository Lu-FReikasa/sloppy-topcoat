"""Where a program or view of an earlier navigation is now (``proto/ui/moved.json``, #182, #183).

The web build lands old addresses and windows with the same file; the hub reads it for what an
admin stored: the workspaces and the views a theme places."""

import json
import os
from functools import cache
from pathlib import Path
from typing import Any

from topcoat_hub.config import REPO_ROOT


@cache
def _data() -> dict[str, Any]:
    root = os.environ.get("TOPCOAT_PROTO_ROOT")
    path = (Path(root) if root else REPO_ROOT / "proto") / "ui" / "moved.json"
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def programs() -> dict[str, dict[str, str]]:
    """The programs without a place in the navigation: ``{key: {program, module}}``."""
    return dict(_data()["programs"])


def current(module: str) -> str:
    """The module that shows today what ``module`` showed when it was written down."""
    return str(_data()["views"].get(module, module))


def _homes() -> dict[str, str]:
    """The built-in program each view stands in, the ones no navigation lists included."""
    from topcoat_hub.ui.seeds import BUILTIN_TEMPLATES

    homes = {m: str(t["key"]) for t in BUILTIN_TEMPLATES for m in t["modules"]}
    homes |= dict.fromkeys(_data()["sections"], "settings")
    homes |= {view: homes[host] for view, host in _data()["unlisted"].items()}
    return homes


def unlisted_views() -> dict[str, set[str]]:
    """The views a theme may place that no navigation lists, by program."""
    out: dict[str, set[str]] = {}
    for view in [*_data()["sections"], *_data()["unlisted"]]:
        out.setdefault(_homes()[view], set()).add(view)
    return out


def view_ref(ref: str) -> str:
    """A view as a theme names it (``research:page.knowledge``) under the program that holds it
    now (``wiki:page.knowledge``). A view of an admin's own workspace keeps its program."""
    from topcoat_hub.ui.seeds import BUILTIN_TEMPLATES

    program, sep, module = ref.partition(":")
    if not sep:
        return ref
    module = current(module)
    ours = {t["key"] for t in BUILTIN_TEMPLATES} | set(programs())
    if program in ours:
        program = _homes().get(module, program)
    return f"{program}:{module}"


def theme_views(views: Any) -> Any:
    """The ``views`` of a theme document with every view under its program of today, and without
    the arrangements of programs that have no window any more."""
    if not isinstance(views, dict):
        return views
    gone = programs()
    return {
        program: {
            region: list(dict.fromkeys(view_ref(r) if isinstance(r, str) else r for r in refs))
            if isinstance(refs, list) and all(isinstance(r, str) for r in refs)
            else refs
            for region, refs in placed.items()
        }
        if isinstance(placed, dict)
        else placed
        for program, placed in views.items()
        if program not in gone
    }
