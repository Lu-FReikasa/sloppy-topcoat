"""Migration ``ui10_seven_areas`` (#182, #183): a desktop, a workspace, a profile and a theme made
for the old programs keep what they showed. The session's database is brought back to head."""

import importlib.util
import json
import uuid
from types import ModuleType
from typing import Any

import pytest
from alembic import command
from sqlalchemy import create_engine, text

from tests.conftest import TEST_DB_URL, alembic_config
from topcoat_hub.config import REPO_ROOT
from topcoat_hub.ui import moved
from topcoat_hub.ui.seeds import BUILTIN_TEMPLATES


def _migration() -> ModuleType:
    path = REPO_ROOT / "hub" / "migrations" / "versions" / "ui10_seven_areas.py"
    spec = importlib.util.spec_from_file_location("ui10_seven_areas", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


m = _migration()


def desk(opened: list[str], views: dict[str, Any] | None = None, **rest: Any) -> dict[str, Any]:
    return {
        "open": opened,
        "minimised": [],
        "focus": opened[-1] if opened else None,
        "maximised": None,
        "views": {
            k: v if isinstance(v, dict) else {"module": v, "props": {}}
            for k, v in (views or {}).items()
        },
        **rest,
    }


def view(module: str, **props: Any) -> dict[str, Any]:
    return {"module": module, "props": props}


def test_its_maps_agree_with_the_navigation_it_was_written_for() -> None:
    listed = {v: t["key"] for t in BUILTIN_TEMPLATES for v in t["modules"]}
    unlisted = {v: k for k, views in moved.unlisted_views().items() for v in views}
    for page, area in m.HOME.items():
        assert {**listed, **unlisted}.get(page) == area, page
    # a section that left Settings since counts as the one its old name leads to
    sections = {moved.current(v) for v in m.SECTION}
    assert sections == {v for v, k in unlisted.items() if k == "settings"}


@pytest.mark.parametrize(
    ("before", "after"),
    [
        # a window of a program that is gone stands at the same place as the area with its view
        (
            desk(["chat", "research", "sheets"], {"research": "page.knowledge"}, focus="research"),
            desk(["chat", "wiki", "sheets"], {"wiki": "page.knowledge"}, focus="wiki"),
        ),
        # one that never showed anything else opens on what the program opened on
        (
            desk(["files"], maximised="files"),
            desk(["dev"], {"dev": "page.files"}, maximised="dev"),
        ),
        (
            desk(["files"], {"files": "page.file-access"}),
            desk(["settings"], {"settings": view("page.settings", section="approvals")}),
        ),
        # the area's own window keeps its view; the two are one
        (
            desk(["project", "research"], {"project": view("page.project", project="p1")}),
            desk(["project"], {"project": view("page.project", project="p1")}),
        ),
        # of two that become one, the one in front says what it shows
        (
            desk(["voice", "incognito"], focus="incognito"),
            desk(["chat"], {"chat": "page.incognito"}, focus="chat"),
        ),
        # it is minimised only when all of it was
        (
            desk(["project", "research"], minimised=["research"], focus="project"),
            desk(["project"], focus="project"),
        ),
        (
            desk(["chat", "research"], minimised=["research"], focus="chat"),
            desk(
                ["chat", "project"], {"project": "page.research"},
                minimised=["project"], focus="chat",
            ),
        ),
        # an area that stays: a view it still has is kept, one that left it is not, one that is
        # opened from a list is
        (
            desk(
                ["admin", "dev", "chat"],
                {"admin": "page.programs", "dev": "page.library", "chat": "page.archive"},
            ),
            desk(["admin", "dev", "chat"], {"chat": "page.archive"}),
        ),
        (
            desk(["admin"], {"admin": view("page.node", id="n1", tab="logs")}),
            desk(["admin"], {"admin": view("page.node", id="n1", tab="logs")}),
        ),
        (
            desk(["admin"], {"admin": view("page.overview", tab="inventory")}),
            desk(["admin"], {"admin": "page.overview"}),
        ),
        # an admin's own program, a document's window
        (
            desk(["mine", "r-12"], {"mine": view("page.models", tab="params")}),
            desk(["mine", "r-12"], {"mine": "page.params"}),
        ),
    ],
)  # fmt: skip
def test_a_desktop_keeps_what_it_showed(before: dict[str, Any], after: dict[str, Any]) -> None:
    got = m.move_desktop(before, {"mine"})
    assert got == after
    assert m.move_desktop(got, {"mine"}) == after  # nothing left to move


def test_a_broken_desktop_is_no_reason_to_stop() -> None:
    raw = {"open": ["research", 3], "views": {"research": "x", "chat": {"module": 1}}, "focus": 5}
    assert m.move_desktop(raw, set())["open"] == ["project"]
    assert m.move_desktop({}, set())["open"] == []


def test_a_long_workspace_keeps_its_own_views_first() -> None:
    own = [f"page.x{i}" for i in range(m.MAX_MODULES - 1)] + ["page.models"]
    assert m.move_modules(own) == own
    assert m.move_modules(["page.models", "page.chat"]) == [
        "page.models", "page.scheduling", "page.params", "page.chat",
    ]  # fmt: skip


def test_the_view_a_workspace_starts_with_moves_too() -> None:
    assert m.move_open(["page.inbox", "page.home", "page.chat"]) == ["page.home", "page.chat"]


def test_what_people_and_admins_stored_moves_along(migrated_db: str) -> None:
    cfg = alembic_config()
    engine = create_engine(TEST_DB_URL)
    person, readers, closed = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    tag = person.hex[:8]
    prefs = {"hue": 20, "desktop": desk(["research"], {"research": "page.library"})}
    try:
        command.downgrade(cfg, "sh06_sheet_scope_cases")
        with engine.begin() as db:
            db.execute(
                text(
                    "INSERT INTO users (id, name, role, ui_prefs)"
                    " VALUES (:i, :n, 'user', CAST(:p AS jsonb))"
                ),
                {"i": person, "n": f"areas-{tag}", "p": json.dumps(prefs)},
            )
            db.execute(
                text(
                    "INSERT INTO ui_templates (key, owner_id, rev, title, icon, position, modules,"
                    " open, agent, builtin) SELECT :k, id, 1, 'Mine', '', 90,"
                    " CAST(:m AS jsonb), '[\"page.inbox\"]', '{}', false"
                    " FROM users WHERE id = :u"
                ),
                {"k": f"mine-{tag}", "u": person, "m": '["page.inbox", "page.overview"]'},
            )
            db.execute(
                text(
                    "INSERT INTO ui_themes (key, name, manifest)"
                    " VALUES (:k, 'T', CAST(:m AS jsonb))"
                ),
                {
                    "k": f"t-{tag}",
                    "m": json.dumps(
                        {"views": {"*": {"a": [f"mine-{tag}:page.chat", "dev:page.library"]}}}
                    ),
                },
            )
            for profile, name in ((readers, "readers"), (closed, "closed")):
                db.execute(
                    text("INSERT INTO ui_profiles (id, name, description) VALUES (:i, :n, '')"),
                    {"i": profile, "n": f"{name}-{tag}"},
                )
            for profile, key, effect in (
                (readers, "research", "allow"),
                (readers, "voice", "allow"),
                (closed, "research", "allow"),
                (closed, "project", "deny"),
            ):
                db.execute(
                    text("INSERT INTO ui_grants VALUES (:p, 'workspace', :k, :e)"),
                    {"p": profile, "k": key, "e": effect},
                )
        command.upgrade(cfg, "ui10_seven_areas")
        with engine.connect() as db:
            stored = db.scalar(text("SELECT ui_prefs FROM users WHERE id = :i"), {"i": person})
            assert stored == {"hue": 20, "desktop": desk(["project"], {"project": "page.library"})}
            mine = db.execute(
                text("SELECT modules, open FROM ui_templates WHERE key = :k"), {"k": f"mine-{tag}"}
            ).one()
            assert mine.modules == [
                "page.home", "page.overview", "page.inventory", "page.releases", "page.kb",
            ]  # fmt: skip
            assert mine.open == ["page.home"]
            manifest = db.scalar(
                text("SELECT manifest FROM ui_themes WHERE key = :k"), {"k": f"t-{tag}"}
            )
            assert manifest == {
                "views": {"*": {"a": [f"mine-{tag}:page.chat", "project:page.library"]}}
            }

            def grants(profile: uuid.UUID) -> dict[str, str]:
                rows = db.execute(
                    text("SELECT key, effect FROM ui_grants WHERE profile_id = :p"), {"p": profile}
                )
                return {r.key: r.effect for r in rows}

            assert grants(readers) == dict.fromkeys(("research", "project", "wiki"), "allow")
            assert grants(closed) == {"research": "allow", "project": "deny", "wiki": "allow"}
        # an older hub writes its own programs again
        command.downgrade(cfg, "sh06_sheet_scope_cases")
        with engine.begin() as db:
            assert not db.scalar(
                text("SELECT count(*) FROM ui_templates WHERE builtin AND rev > 0")
            )
            db.execute(text("DELETE FROM ui_templates WHERE key = :k"), {"k": f"mine-{tag}"})
            db.execute(text("DELETE FROM ui_themes WHERE key = :k"), {"k": f"t-{tag}"})
            db.execute(
                text("DELETE FROM ui_profiles WHERE id IN (:a, :b)"), {"a": readers, "b": closed}
            )
            db.execute(text("DELETE FROM users WHERE id = :i"), {"i": person})
    finally:
        command.upgrade(cfg, "head")
        engine.dispose()
