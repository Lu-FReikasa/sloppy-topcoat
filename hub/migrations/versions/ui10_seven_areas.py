"""The navigation has seven areas (#182, #183): what people and admins stored moves along

Revision ID: ui10_seven_areas
Revises: sh06_sheet_scope_cases
Create Date: 2026-12-22

Research, Files, Voice and Incognito are no programs of the desktop any more, and most views of
Administration are sections of Settings. The built-in programs are rewritten at the next start
(ui/seeds.py); this moves what belongs to people and admins, and deletes none of it:

- ``users.ui_prefs.desktop``: an open window of a program that is gone becomes the window of the
  area that shows the same view now, at the same place; a window that stays keeps its view while
  its area still holds it, else it opens on the first one.
- ``ui_templates`` of an admin keep every view; one whose tabs became views of their own gets
  these beside it.
- ``ui_grants``: who was allowed Research also gets Projects and Knowledge, where its views are,
  unless the profile already says something about them. Lines about the programs that are gone go.
- ``ui_themes``: a placed view is named under the program that holds it now.

The maps are written out here and not read from ``proto/ui/moved.json``: a migration must do the
same on every hub, also after that file changed. The downgrade lets the older hub write its own
programs again; windows, rights and themes stay as they are, which it can read.
"""

import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "ui10_seven_areas"
down_revision: str | None = "sh06_sheet_scope_cases"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# every built-in program before this, with the view it opened on
OLD_FIRST = {
    "inbox": "page.home",
    "chat": "page.home",
    "voice": "page.voice",
    "research": "page.research",
    "project": "page.project",
    "wiki": "page.wiki",
    "sheets": "page.sheets",
    "dev": "page.workshop",
    "files": "page.files",
    "incognito": "page.incognito",
    "admin": "page.overview",
    "settings": "page.settings",
}
GONE = ("inbox", "voice", "research", "files", "incognito")
# the area each view stands in now
HOME = {
    "page.home": "chat",
    "page.chat": "chat",
    "page.archive": "chat",
    "page.incognito": "chat",
    "page.voice": "chat",
    "page.handovers": "chat",
    "page.project": "project",
    "page.library": "project",
    "page.research": "project",
    "page.sheets": "sheets",
    "page.wiki": "wiki",
    "page.kb": "wiki",
    "page.knowledge": "wiki",
    "page.overview": "admin",
    "page.models": "admin",
    "page.machine-files": "admin",
    "page.workshop": "dev",
    "page.repos": "dev",
    "page.files": "dev",
    "page.releases": "dev",
    "page.settings": "settings",
}
# the views that are a section of Settings now
SECTION = {
    "page.program": "apps",
    "page.memory": "memory",
    "page.instructions": "assistant",
    "page.file-access": "approvals",
    "page.scheduling": "distribution",
    "page.params": "parameters",
    "page.programs": "flows",
    "page.applications": "applications",
    "page.task_kinds": "task_kinds",
    "page.plugins": "plugins",
    "layout.workspaces": "access",
    "page.access": "access",
    "page.identity": "identities",
    "page.sources": "sources",
    "page.care": "maintenance",
    "page.themes": "themes",
}
# the tabs that are a view of their own now
TAB = {
    ("page.overview", "inventory"): "page.inventory",
    ("page.overview", "releases"): "page.releases",
    ("page.overview", "kb"): "page.kb",
    ("page.models", "scheduling"): "page.scheduling",
    ("page.models", "params"): "page.params",
    ("page.applications", "task_kinds"): "page.task_kinds",
    ("page.applications", "plugins"): "page.plugins",
    ("layout.workspaces", "keys"): "page.access",
    ("layout.workspaces", "identity"): "page.identity",
}
HAD_TABS = {module for module, _ in TAB}
MAX_MODULES = 24


def _view(raw: Any) -> dict[str, Any] | None:
    """A stored view with the tab it was on as the view that tab is now."""
    if not isinstance(raw, dict) or not isinstance(raw.get("module"), str):
        return None
    module = "page.home" if raw["module"] == "page.inbox" else raw["module"]
    props = dict(raw["props"]) if isinstance(raw.get("props"), dict) else {}
    if module in HAD_TABS:
        module = TAB.get((module, str(props.pop("tab", ""))), module)
    return {"module": module, "props": props}


def _placed(view: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """The area that shows a view, and the view as it is opened there."""
    module = view["module"]
    if module == "page.inventory":  # on the page of each node now
        return "admin", {"module": "page.overview", "props": {}}
    if module in SECTION:
        return "settings", {"module": "page.settings", "props": {"section": SECTION[module]}}
    return (HOME[module], view) if module in HOME else None


def move_desktop(desk: dict[str, Any], own: set[str]) -> dict[str, Any]:
    """A desktop with every window in its area; ``own`` are the programs an admin made."""

    def keys(name: str) -> list[str]:
        value = desk.get(name)
        return [k for k in value if isinstance(k, str)] if isinstance(value, list) else []

    raw = desk.get("views")
    stored: dict[str, Any] = raw if isinstance(raw, dict) else {}
    opened, minimised = keys("open"), keys("minimised")
    to: dict[str, str] = {}
    views: dict[str, Any] = {}
    guests: dict[str, list[tuple[bool, dict[str, Any]]]] = {}
    for key in dict.fromkeys([*opened, *stored]):
        view = _view(stored.get(key))
        if key in own or key not in OLD_FIRST:  # an admin's program, a window of a document
            to[key] = key
            if view:
                views[key] = view
        elif key in GONE:
            first = {"module": OLD_FIRST[key], "props": {}}
            area, shown = _placed(view or first) or _placed(first) or ("chat", first)
            to[key] = area
            guests.setdefault(area, []).append((key == desk.get("focus"), shown))
        else:
            to[key] = key
            place = _placed(view) if view else None
            # a view opened from a list (a node, a model, a task) has no place of its own: it stays
            if view and (place is None or place[0] == key):
                views[key] = place[1] if place else view
    for area, shown_there in guests.items():
        if area not in opened and area not in views:
            # of two windows that became one, the one in front says what it shows
            views[area] = next((v for front, v in shown_there if front), shown_there[0][1])
    now_open = list(dict.fromkeys(to[k] for k in opened))

    def one(name: str) -> str | None:
        key = desk.get(name)
        return to.get(key) if isinstance(key, str) and key in opened else None

    return {
        "open": now_open,
        "minimised": [k for k in now_open if all(o in minimised for o in opened if to[o] == k)],
        "focus": one("focus"),
        "maximised": one("maximised"),
        "views": views,
    }


def move_modules(modules: list[Any]) -> list[Any]:
    """The views of an admin's program, with the former tabs of a view beside it."""
    out: list[Any] = []
    for module in modules:
        out.append("page.home" if module == "page.inbox" else module)
        out += [new for (old, _), new in TAB.items() if old == module]
    kept = list(dict.fromkeys(out))
    if len(kept) > MAX_MODULES:  # the list was long already: its own views come first
        wanted = {"page.home" if m == "page.inbox" else m for m in modules}
        room = MAX_MODULES - len(wanted)
        extra = [m for m in kept if m not in wanted][: max(0, room)]
        kept = [m for m in kept if m in wanted or m in extra]
    return kept


def move_open(opened: list[Any]) -> list[Any]:
    """The views an admin's program starts with. The start of the hub renames these only together
    with ``modules``, which are renamed already when it looks."""
    return list(dict.fromkeys("page.home" if m == "page.inbox" else m for m in opened))


def move_theme_views(views: dict[str, Any], own: set[str]) -> dict[str, Any]:
    """The placed views of a theme (``program:view``) under the program that holds them now."""

    def ref(raw: Any) -> Any:
        if not isinstance(raw, str) or ":" not in raw:
            return raw
        program, module = raw.split(":", 1)
        module = "page.home" if module == "page.inbox" else module
        if program in OLD_FIRST and program not in own:
            program = "settings" if module in SECTION else HOME.get(module, program)
        return f"{program}:{module}"

    return {
        program: {
            region: list(dict.fromkeys(ref(r) for r in refs)) if isinstance(refs, list) else refs
            for region, refs in placed.items()
        }
        if isinstance(placed, dict)
        else placed
        for program, placed in views.items()
        if program not in GONE or program in own
    }


def upgrade() -> None:
    db = op.get_bind()
    templates = db.execute(
        sa.text("SELECT key, modules, open FROM ui_templates WHERE NOT builtin")
    ).all()
    own = {str(row.key) for row in templates}
    for row in templates:
        modules = move_modules(row.modules) if isinstance(row.modules, list) else row.modules
        opened = move_open(row.open) if isinstance(row.open, list) else row.open
        if modules != row.modules or opened != row.open:
            db.execute(
                sa.text(
                    "UPDATE ui_templates SET modules = CAST(:m AS jsonb), open = CAST(:o AS jsonb)"
                    " WHERE key = :k"
                ),
                {
                    "m": json.dumps(modules),
                    "o": None if opened is None else json.dumps(opened),
                    "k": row.key,
                },
            )
    for user in db.execute(
        sa.text("SELECT id, ui_prefs FROM users WHERE jsonb_typeof(ui_prefs->'desktop') = 'object'")
    ).all():
        desk = move_desktop(user.ui_prefs["desktop"], own)
        if desk != user.ui_prefs["desktop"]:
            db.execute(
                sa.text("UPDATE users SET ui_prefs = CAST(:p AS jsonb) WHERE id = :i"),
                {"p": json.dumps({**user.ui_prefs, "desktop": desk}), "i": user.id},
            )
    for theme in db.execute(
        sa.text(
            "SELECT key, manifest FROM ui_themes WHERE jsonb_typeof(manifest->'views') = 'object'"
        )
    ).all():
        views = move_theme_views(theme.manifest["views"], own)
        if views != theme.manifest["views"]:
            db.execute(
                sa.text("UPDATE ui_themes SET manifest = CAST(:m AS jsonb) WHERE key = :k"),
                {"m": json.dumps({**theme.manifest, "views": views}), "k": theme.key},
            )
    db.execute(
        sa.text(
            "INSERT INTO ui_grants (profile_id, kind, key, effect)"
            " SELECT profile_id, 'workspace', area, 'allow' FROM ui_grants,"
            " unnest(ARRAY['project', 'wiki']) AS area"
            " WHERE kind = 'workspace' AND key = 'research' AND effect = 'allow'"
            " ON CONFLICT DO NOTHING"
        )
    )
    db.execute(
        sa.text("DELETE FROM ui_grants WHERE kind = 'workspace' AND key = ANY(:gone)"),
        {"gone": [k for k in GONE if k != "research" and k not in own]},
    )


def downgrade() -> None:
    op.execute("UPDATE ui_templates SET rev = 0 WHERE builtin")
