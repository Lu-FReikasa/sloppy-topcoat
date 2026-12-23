"""Custom themes of the desktop: checked, stored, offered to everybody, changed by an admin."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.users import make_user
from topcoat_hub.ui import themes

PROTO = Path(__file__).resolve().parents[2] / "proto" / "ui"

WALL = {
    "key": "wall",
    "name": "Wall",
    "base": "terminal",
    "layout": {"kind": "columns"},
    "bar": {"position": "left", "items": ["programs", "status"]},
    "chrome": {"buttons": ["close"], "titlebar": "top"},
    "motion": {"style": "slide", "ms": 200},
    "css": "--accent: hotpink;\n.dt-task { letter-spacing: 1px; }",
}


def test_the_style_sheet_rules_agree_with_the_shared_cases() -> None:
    """The web build runs the same list (theme.shared.test.ts): the two checks cannot drift."""
    cases = json.loads((PROTO / "theme-css-cases.json").read_text(encoding="utf-8"))["cases"]
    assert len(cases) >= 10
    for case in cases:
        assert (themes.css_problems(case["css"]) == []) is case["ok"], case["css"]


def test_a_theme_is_checked_against_the_schema() -> None:
    assert themes.theme_problems(WALL) == []
    assert themes.theme_problems([]) == ["the theme must be an object"]
    bad = {
        **WALL,
        "key": "Bad Key",
        "layout": {"kind": "spiral"},
        "bar": {"position": "middle", "items": ["clock", "clock", "nothing"]},
        "chrome": {"buttons": ["close", "close"], "titlebar": "side"},
        "motion": {"style": "spin", "ms": 5000},
        "base": "elsewhere",
        "extra": 1,
    }
    text = "\n".join(themes.theme_problems(bad))
    for part in (
        "key",
        "layout.kind",
        "bar.position",
        "bar.items",
        "chrome",
        "motion",
        "base",
        "extra",
    ):
        assert part in text, part
    assert any("built-in" in p for p in themes.theme_problems({**WALL, "key": "terminal"}))
    # Terminal Nest (#16) is a built-in theme: its key is not free for a custom one
    assert any("built-in" in p for p in themes.theme_problems({**WALL, "key": "terminal-nest"}))
    assert any("@import" in p for p in themes.theme_problems({**WALL, "css": "@import 'x';"}))


def test_an_admin_makes_changes_and_deletes_a_theme_and_everybody_sees_it(
    client: TestClient,
) -> None:
    assert client.get("/api/ui/themes", headers=AUTH).json() == []
    r = client.put("/api/ui/themes/wall", headers=AUTH, json=WALL)
    assert r.status_code == 201 and r.json()["key"] == "wall" and r.json()["css"] == WALL["css"]
    r = client.put("/api/ui/themes/wall", headers=AUTH, json={**WALL, "name": "Wall 2"})
    assert r.status_code == 200 and r.json()["name"] == "Wall 2"
    listed = client.get("/api/ui/themes", headers=AUTH).json()
    assert [t["key"] for t in listed] == ["wall"] and listed[0]["name"] == "Wall 2"
    # the bootstrap carries them, so the page draws with them at once
    boot = client.get("/api/ui/bootstrap", headers=AUTH).json()
    assert [t["key"] for t in boot["themes"]] == ["wall"]
    # a person can choose it
    assert client.put("/api/ui/prefs", headers=AUTH, json={"look": "wall"}).json()["look"] == "wall"
    assert client.delete("/api/ui/themes/wall", headers=AUTH).status_code == 204
    assert client.delete("/api/ui/themes/wall", headers=AUTH).status_code == 404
    assert client.get("/api/ui/themes", headers=AUTH).json() == []


def test_a_nest_theme_can_be_created_and_saved(client: TestClient) -> None:
    """The zooming layout of nested splits (#12) is a layout kind like the others: checked, stored
    and offered; its classes are known to the style sheet check."""
    nest = {
        **WALL,
        "key": "burrow",
        "layout": {"kind": "nest"},
        "motion": {"style": "zoom", "ms": 140},
        "css": ".dt-program.dt-scaled { opacity: 0.9; }\n.dt-unframed { filter: blur(1px); }",
    }
    assert themes.theme_problems(nest) == []
    assert themes.theme_lint(nest) == []
    check = client.post("/api/ui/themes/check", headers=AUTH, json=nest)
    assert check.status_code == 200 and check.json()["problems"] == []
    r = client.put("/api/ui/themes/burrow", headers=AUTH, json=nest)
    assert r.status_code == 201 and r.json()["layout"] == {"kind": "nest"}
    boot = client.get("/api/ui/bootstrap", headers=AUTH).json()
    assert [t["layout"]["kind"] for t in boot["themes"]] == ["nest"]
    # a kind the desktop does not know is still refused
    wrong = themes.theme_problems({**nest, "layout": {"kind": "nests"}})
    assert any("layout.kind" in p for p in wrong)


def test_a_bad_theme_is_refused_with_its_problems(client: TestClient) -> None:
    r = client.put("/api/ui/themes/wall", headers=AUTH, json={**WALL, "css": "@import 'x';"})
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "invalid_theme"
    assert any("@import" in p for p in r.json()["detail"]["problems"])
    # the key in the address and in the document are the same thing
    other = client.put("/api/ui/themes/other", headers=AUTH, json=WALL)
    assert other.status_code == 400
    assert client.get("/api/ui/themes", headers=AUTH).json() == []
    # the editor can ask without storing
    check = client.post("/api/ui/themes/check", headers=AUTH, json={**WALL, "key": "terminal"})
    assert check.status_code == 200 and check.json()["problems"]


def test_only_an_admin_changes_themes(client: TestClient) -> None:
    _, user = make_user(client.app.state.settings.database_url, "mia")
    assert client.put("/api/ui/themes/wall", headers=user, json=WALL).status_code == 403
    assert client.delete("/api/ui/themes/wall", headers=user).status_code == 403
    assert client.post("/api/ui/themes/check", headers=user, json=WALL).status_code == 403
    client.put("/api/ui/themes/wall", headers=AUTH, json=WALL)
    assert client.get("/api/ui/themes", headers=user).status_code == 200  # everybody may choose


def test_there_is_a_limit_on_custom_themes(client: TestClient) -> None:
    for i in range(themes.MAX_THEMES):
        r = client.put(f"/api/ui/themes/t{i}", headers=AUTH, json={**WALL, "key": f"t{i}"})
        assert r.status_code == 201
    r = client.put("/api/ui/themes/extra", headers=AUTH, json={**WALL, "key": "extra"})
    assert r.status_code == 409


# --- Theme v2 (D113, #39) ------------------------------------------------------------------------

BOARD = {
    **WALL,
    "key": "board",
    "version": 2,
    "engine": "dashboard",
    "regions": {
        "areas": ["inbox main", "inbox side"],
        "columns": "minmax(16rem, 1fr) 2fr",
        "rows": "repeat(2, 1fr)",
    },
    "views": {"*": {"inbox": ["chat:page.home"], "main": ["project:page.research"]}},
    "assets": ["asset:bg-1"],
}


def test_a_version_1_theme_stays_valid_and_v2_fields_need_version_2() -> None:
    assert themes.theme_problems(WALL) == []
    assert themes.theme_problems(BOARD) == []
    # an engine or placed views without "version": 2 are not version 1 either
    loose = {k: v for k, v in BOARD.items() if k != "version"}
    assert any("version" in p for p in themes.theme_problems(loose))
    # version 2 names its engine
    no_engine = {k: v for k, v in BOARD.items() if k != "engine"}
    assert any("engine" in p for p in themes.theme_problems(no_engine))
    assert any("engine" in p for p in themes.theme_problems({**BOARD, "engine": "carousel"}))


def test_the_grid_of_a_v2_theme_is_checked() -> None:
    def problems(**regions: object) -> str:
        return "\n".join(themes.theme_problems({**BOARD, "views": {}, "regions": regions}))

    assert "same number of cells" in problems(areas=["a b", "a"])
    assert "'a' is not a rectangle" in problems(areas=["a b", "b a"])
    assert problems(areas=["a a", "b ."]) == ""
    # a track list calls only the grid's own functions; nothing that loads or reads outside
    assert "url() is not allowed" in problems(areas=["a"], columns="url(x)")
    assert "var() is not allowed" in problems(areas=["a"], rows="var(--x)")
    assert problems(areas=["a"], columns="fit-content(20rem) calc(100% - 2rem)") == ""
    assert problems(areas=["a"], rows="minmax(calc(2 * 4rem + 1px), 1fr)") == ""
    # no "/" either, so no comment can start in a track list
    assert "regions.rows" in problems(areas=["a"], rows="calc(1fr /* x */)")
    # the schema keeps out quotes, braces and semicolons
    assert "regions.columns" in problems(areas=["a"], columns="1fr; color: red")
    assert "regions.areas" in problems(areas=["A b"])


def test_a_view_stands_in_a_region_of_the_grid() -> None:
    doc = {**BOARD, "views": {"*": {"nowhere": ["chat:page.home"]}}}
    assert any("no region 'nowhere'" in p for p in themes.theme_problems(doc))
    bare = {k: v for k, v in doc.items() if k != "regions"}
    assert any("no region 'nowhere'" in p for p in themes.theme_problems(bare))
    # a view is "<plug-in>:<view id>", an asset a reference to a hub file, never a URL
    shape = {**BOARD, "views": {"*": {"main": ["page.home"]}}}
    assert any("views" in p for p in themes.theme_problems(shape))
    remote = {**BOARD, "assets": ["https://example.invalid/bg.png"]}
    assert any("assets" in p for p in themes.theme_problems(remote))


def test_a_v2_theme_is_saved_only_with_registered_views(client: TestClient) -> None:
    r = client.put("/api/ui/themes/board", headers=AUTH, json=BOARD)
    assert r.status_code == 201, r.text
    stored = r.json()
    for field in ("version", "engine", "regions", "views", "assets"):
        assert stored[field] == BOARD[field], field
    boot = client.get("/api/ui/bootstrap", headers=AUTH).json()
    assert [t["engine"] for t in boot["themes"]] == ["dashboard"]
    # a stored theme that places the old inbox page can still be saved (it means the Overview, #946)
    old = {**BOARD, "views": {"*": {"main": ["chat:page.inbox"]}}}
    assert client.put("/api/ui/themes/board", headers=AUTH, json=old).status_code == 200
    # a view no plug-in has, a view of another program, a program that does not exist
    for views, wrong in (
        ({"*": {"main": ["chat:page.nothing"]}}, "'chat:page.nothing' is not a registered view"),
        ({"*": {"main": ["sheets:page.nope"]}}, "'sheets:page.nope' is not a registered"),
        ({"ghost": {"main": ["chat:page.home"]}}, "no registered program 'ghost'"),
    ):
        r = client.put("/api/ui/themes/board", headers=AUTH, json={**BOARD, "views": views})
        assert r.status_code == 400
        assert any(wrong in p for p in r.json()["detail"]["problems"]), r.json()
        check = client.post("/api/ui/themes/check", headers=AUTH, json={**BOARD, "views": views})
        assert any(wrong in p for p in check.json()["problems"])
    # views per program: the program's own views
    per = {**BOARD, "views": {"wiki": {"main": ["wiki:page.knowledge"]}}}
    assert client.put("/api/ui/themes/board", headers=AUTH, json=per).status_code == 200


def test_a_theme_written_for_the_old_programs_places_the_views_where_they_are_now(
    client: TestClient,
) -> None:
    views = {
        "*": {
            "inbox": ["chat:page.inbox", "chat:page.home", "files:page.files"],
            "main": ["research:page.knowledge", "dev:page.library", "admin:page.programs"],
        },
        "research": {"main": ["research:page.research"]},  # has no window any more
    }
    r = client.put("/api/ui/themes/board", headers=AUTH, json={**BOARD, "views": views})
    assert r.status_code == 201, r.text
    assert r.json()["views"] == {
        "*": {
            "inbox": ["chat:page.home", "dev:page.files"],
            "main": ["wiki:page.knowledge", "project:page.library", "settings:page.programs"],
        }
    }
    check = client.post("/api/ui/themes/check", headers=AUTH, json={**BOARD, "views": views})
    assert check.json()["problems"] == [] and len(check.json()["normalised"]) == 1


def test_the_v2_example_of_the_guide_is_saved(client: TestClient) -> None:
    guide = (PROTO / "theme-guide.md").read_text(encoding="utf-8")
    section = guide.split("### Version 2", 1)[1]
    example = json.loads(section.split("```json", 1)[1].split("```", 1)[0])
    r = client.put(f"/api/ui/themes/{example['key']}", headers=AUTH, json=example)
    assert r.status_code == 201, r.text
