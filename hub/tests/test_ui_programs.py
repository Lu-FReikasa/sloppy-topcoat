"""The programs of the desktop (D70, docs/DESKTOP.md): the built-in ones name known views and tool
groups, every view stands in one area, and a person's choices keep one clamped shape."""

import uuid

import pytest

from topcoat_hub import tool_groups
from topcoat_hub.config import REPO_ROOT
from topcoat_hub.ui import moved, prefs
from topcoat_hub.ui.access import EVERYONE, PLANNED_GROUPS, Access
from topcoat_hub.ui.manifest import ModuleInfo
from topcoat_hub.ui.runtime import build_runtime
from topcoat_hub.ui.seeds import BUILTIN_PROFILES, builtin_templates
from topcoat_hub.ui.store import MAX_MODULES

RUNTIME = build_runtime(REPO_ROOT / "proto")


def test_the_manifest_is_consistent() -> None:
    ids = RUNTIME.manifest.ids()
    assert len(ids) == len(set(ids))
    known = {*tool_groups.KEYS, *PLANNED_GROUPS}
    for info in RUNTIME.manifest.modules.values():
        assert info.kind in ("page", "widget")
        assert info.needs is None or info.needs in known, info.id
        if info.needs is not None:
            assert info.needs != "web", "the web is the internet switch, not a group a module needs"
    assert "layout.doc" not in ids  # the developer window is gone


def test_every_builtin_program_names_known_views_and_groups() -> None:
    keys = [t["key"] for t in builtin_templates()]
    assert len(keys) == len(set(keys))
    assert set(EVERYONE) <= set(keys)
    for t in builtin_templates():
        assert len(t["modules"]) <= MAX_MODULES
        # Research is an employee without an area (#182)
        assert bool(t["modules"]) == (t["key"] != "research")
        assert t["open"] == t["modules"][:1]  # a program starts with its first view
        for m in t["modules"]:
            assert m in RUNTIME.manifest, (t["key"], m)
        for g in t["agent"]["tool_scope"]["groups"] or []:
            assert g in tool_groups.SELECTABLE or g in PLANNED_GROUPS, (t["key"], g)
    # one place per view, sections of Settings included
    placed = [m for t in builtin_templates() for m in t["modules"]]
    elsewhere = [m for views in moved.unlisted_views().values() for m in views]
    assert len(placed) == len(set(placed)) and not set(placed) & set(elsewhere)
    assert all(m in RUNTIME.manifest for m in elsewhere)
    assert sum(1 for p in BUILTIN_PROFILES if p["is_default"]) == 1


def test_an_admin_view_in_an_area_everybody_has_is_not_offered_to_a_person() -> None:
    kb = RUNTIME.manifest.get("page.kb")
    assert kb is not None and kb.admin
    assert not Access(user_id=uuid.uuid4(), admin=False).module_allowed(kb)
    assert Access(user_id=uuid.uuid4(), admin=True).module_allowed(kb)


def test_new_research_is_offered_only_with_the_right_to_research() -> None:
    """It stands in Cases (#182); the hub refuses its calls to a person without Research."""
    view = ModuleInfo(id="page.research", kind="page", admin=False)

    def allowed(*workspaces: str, denied: tuple[str, ...] = ()) -> bool:
        return Access(
            user_id=uuid.uuid4(),
            admin=False,
            workspaces=frozenset(workspaces),
            denied_workspaces=frozenset(denied),
        ).module_allowed(view)

    assert allowed("project", "research")
    assert not allowed("project")
    assert not allowed("project", "research", denied=("research",))
    assert Access(user_id=uuid.uuid4(), admin=True).module_allowed(view)


def test_what_moved_leads_to_a_view_its_area_shows() -> None:
    by_key = {t["key"]: t for t in builtin_templates()}
    for key, to in moved.programs().items():
        assert not by_key.get(key, {}).get("modules"), f"{key} is in the navigation"
        shown = {*by_key[to["program"]]["modules"], *moved.unlisted_views().get(to["program"], ())}
        assert to["module"] in shown, key


def test_a_stored_view_that_is_gone_is_read_as_the_one_that_took_its_place() -> None:
    assert moved.view_ref("settings:page.task_kinds") == "settings:page.programs"
    assert "page.task_kinds" not in RUNTIME.manifest and "page.programs" in RUNTIME.manifest


def test_the_programs_everybody_has_need_no_admin_and_have_no_tools() -> None:
    by_key = {t["key"]: t for t in builtin_templates()}
    for key in EVERYONE:
        t = by_key[key]
        assert t["requires_role"] is None
        assert (
            t["agent"]["tool_scope"]["groups"] == []
            and t["agent"]["tool_scope"]["internet"] is False
        )


def test_prefs_have_one_shape_whatever_was_stored() -> None:
    assert prefs.effective(None) == prefs.DEFAULT_PREFS
    old = {"shell": "desk", "theme": {"hue": 300, "ornament": "double"}}
    assert prefs.effective(old) == {
        "hue": 300,
        "look": "terminal",
        "colours": {},
        "desktop": prefs.DEFAULT_DESKTOP,
        "planning": False,
        "assistant_name": "",
        "voice": "",
    }
    messy = {
        "hue": 999,
        "desktop": {
            "open": ["chat", "chat", "Bad Key", "inbox", 3],
            "minimised": ["inbox", "admin"],
            "focus": "admin",
            "maximised": "chat",
            "views": {
                "chat": {"module": "page.chat", "props": {"id": "c1", "x": [1], "BAD": "y"}},
                "inbox": {"module": "<script>"},
                "../x": {"module": "page.chat"},
            },
        },
    }
    clean = prefs.effective(messy)
    assert clean["hue"] == 359
    d = clean["desktop"]
    assert d["open"] == ["chat", "inbox"]
    assert d["minimised"] == ["inbox"] and d["focus"] is None and d["maximised"] == "chat"
    assert d["views"] == {"chat": {"module": "page.chat", "props": {"id": "c1"}}}


def test_a_change_must_be_valid() -> None:
    assert prefs.apply_patch(None, {"hue": 20})["hue"] == 20
    with pytest.raises(prefs.PrefsError):
        prefs.apply_patch(None, {"hue": 400})
    with pytest.raises(prefs.PrefsError):
        prefs.apply_patch(None, {"desktop": []})
    after = prefs.apply_patch({"hue": 10}, {"desktop": {"open": ["settings"], "focus": "settings"}})
    assert after == {
        "hue": 10,
        "look": "terminal",
        "colours": {},
        "planning": False,
        "desktop": {
            "open": ["settings"],
            "minimised": [],
            "focus": "settings",
            "maximised": None,
            "views": {},
        },
        "assistant_name": "",
        "voice": "",
    }


def test_the_look_is_the_key_of_a_theme() -> None:
    assert prefs.apply_patch(None, {"look": "leitstand"})["look"] == "leitstand"
    assert prefs.apply_patch(None, {"look": "schreibtisch"})["look"] == "schreibtisch"
    # a custom theme: only the shape is checked; if it is gone the web draws the terminal
    assert prefs.apply_patch(None, {"look": "wall-2"})["look"] == "wall-2"
    assert prefs.effective({"look": "glas"})["look"] == "glas"
    assert prefs.effective({"look": "Not A Key"})["look"] == "terminal"
    assert prefs.effective({"look": 5})["look"] == "terminal"
    for bad in ("Cyber Punk", "", "x" * 41, "-dash", 7):
        with pytest.raises(prefs.PrefsError):
            prefs.apply_patch(None, {"look": bad})


def test_tuned_colours_are_kept_per_theme_and_only_as_colours() -> None:
    # #840: per theme the hue and the colour tokens as #rrggbb; nothing else gets through
    stored = {
        "colours": {
            "terminal": {"hue": 20, "--text": "#AABBCC", "--bg": "url(x)", "--evil": "#000000"},
            "Bad Key": {"hue": 1},
            "leitstand": {"--accent": "red"},
        }
    }
    assert prefs.effective(stored)["colours"] == {"terminal": {"hue": 20, "--text": "#aabbcc"}}
    after = prefs.apply_patch(
        stored, {"colours": {"leitstand": {"--accent": "#00ff88", "hue": 200}}}
    )
    assert after["colours"] == {
        "terminal": {"hue": 20, "--text": "#aabbcc"},
        "leitstand": {"--accent": "#00ff88", "hue": 200},
    }
    # null resets one theme to its own colours; the other stays
    assert prefs.apply_patch(after, {"colours": {"terminal": None}})["colours"] == {
        "leitstand": {"--accent": "#00ff88", "hue": 200}
    }
    for bad in (
        {"terminal": {"--text": "rgb(0,0,0)"}},
        {"terminal": {"--text": "#000000;}body{x:url(y)"}},
        {"terminal": {"--text": "#000000\n"}},
        {"terminal\n": {"hue": 1}},
        {"terminal": {"--paper": "#ffffff"}},
        {"terminal": {"hue": 400}},
        {"Bad Key": {"hue": 1}},
        {"terminal": "#000000"},
        [],
    ):
        with pytest.raises(prefs.PrefsError):
            prefs.apply_patch(None, {"colours": bad})


def test_the_planning_functions_are_off_until_the_person_switches_them_on() -> None:
    assert prefs.effective({"planning": "yes"})["planning"] is False
    on = prefs.apply_patch({"hue": 30}, {"planning": True})
    assert on["planning"] is True and on["hue"] == 30
    # another choice leaves it as it is
    assert prefs.apply_patch(on, {"hue": 40})["planning"] is True
    assert prefs.apply_patch(on, {"planning": False})["planning"] is False
    with pytest.raises(prefs.PrefsError):
        prefs.apply_patch(on, {"planning": "yes"})
