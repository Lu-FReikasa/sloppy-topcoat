"""The handbook pages of the GUI (handbook.py, api/handbook.py): their texts fit the GUI map, a
sentence for another label is not used, and a person sees only the windows they can open."""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH, TEST_DB_URL
from tests.users import make_user
from topcoat_hub import gui_map, handbook, topcoat_self
from topcoat_hub.handbook import Source

ROOT = topcoat_self.PROTO_ROOT
GUI = gui_map.load(ROOT)
PAGES = handbook.load(ROOT)


@pytest.mark.parametrize("name", [f.stem for f in (ROOT / "ui" / "handbook").glob("*.json")])
def test_the_texts_of_a_window_name_only_controls_it_has(name: str) -> None:
    """Red when a control is gone: take its sentence out of the file. A control that is new or has
    a new name turns nothing red; its page lists it as not described yet."""
    page = PAGES[name]  # the file is called like the view
    text = (ROOT / "ui" / "handbook" / f"{name}.json").read_text(encoding="utf-8")
    as_written = json.dumps(json.loads(text), ensure_ascii=False, indent=2) + "\n"
    assert text == as_written, "json.dumps(indent=2): the agent's draft would show the whole file"
    view = GUI.views[page.view]
    assert GUI.place(page.view), "no program offers it: the list of pages could not name it"
    keys = [e.key for e in page.entries()]
    named = keys + list(page.left_out)
    assert len(named) == len(set(named)), "a control stands twice"
    controls = {c["key"]: c for c in view["controls"] if c["kind"] in handbook.CONTROLS}
    assert sorted(set(named) - set(controls)) == [], "gone from the GUI"
    for e in page.entries():
        assert bool(e.en) == bool(e.de), f"{e.key}: one language only"
        assert e.en or controls[e.key].get("help"), f"{e.key}: no sentence"
        # the guide cuts a longer one, and its end would be missing
        assert len(e.en) <= gui_map._HELP_CHARS, f"{e.key}: too long for the guide"


def view(**controls: str) -> dict[str, Any]:
    return {
        "id": "page.x",
        "controls": [
            {"key": k, "kind": "button", "en": en, "de": f"{en} (de)"} for k, en in controls.items()
        ],
    }


def source(**left_out: str) -> Source:
    said = {"en": "Saves it for {{assistantName}}.", "de": "Speichert es."}
    return Source.model_validate(
        {
            "view": "page.x",
            "about": {"en": "About", "de": "Darüber"},
            "groups": [
                {
                    "title": {"en": "All", "de": "Alles"},
                    "controls": [
                        {"key": "save", "label": {"en": "Save", "de": "Save (de)"}, **said}
                    ],
                }
            ],
            "left_out": left_out,
        }
    )


def test_a_renamed_or_new_control_is_not_described_instead_of_described_wrongly() -> None:
    groups, rest = handbook.compose(
        source(close="obvious"), view(save="Save", close="Close"), "en", "Ada"
    )
    assert groups[0]["controls"] == [{"key": "save", "name": "Save", "text": "Saves it for Ada."}]
    assert rest == []

    renamed = view(save="Send", more="More ({{n}})")
    assert handbook.compose(source(), renamed, "en", "Ada") == ([], ["Send", "More"])
    # the assistant's guide does not get the old sentence either
    assert handbook.told({"page.x": source()}, {"page.x": renamed}) == {}


def test_the_guide_says_what_a_described_button_does() -> None:
    out = topcoat_self.guide_label("Delete setlist", GUI)
    assert "cannot be undone" in out["places"][0]["does"]


def test_the_hub_starts_without_handbook_files(tmp_path: Path) -> None:
    (tmp_path / "ui").mkdir()
    assert handbook.load(tmp_path) == {}


def test_a_page_comes_in_the_persons_language_with_their_name_for_the_assistant(
    client: TestClient,
) -> None:
    assert client.put("/api/ui/prefs", headers=AUTH, json={"assistant_name": "Ada"}).is_success
    listed = client.get("/api/handbook?language=de", headers=AUTH).json()["pages"]
    assert {"view": "page.sheets", "title": "Sheets", "area": "Sheets", "open": 0} in listed
    page = client.get("/api/handbook/page.sheets?language=de", headers=AUTH).json()
    assert page["link"] == "#/v/sheets"
    assert page["admin"] is False
    assert "mit Ada" in page["about"]
    names = {c["key"]: c["name"] for g in page["groups"] for c in g["controls"]}
    assert names["sheets.tab.history"] == "Verlauf"  # without its count
    assert "{{" not in json.dumps(page)
    assert client.get("/api/handbook/page.nothing", headers=AUTH).status_code == 404


def test_a_window_a_person_cannot_open_has_no_page_for_them(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, guest = make_user(TEST_DB_URL, "guest")
    sheets = PAGES["page.sheets"]
    admins = sheets.model_copy(update={"view": "page.node", "groups": [], "left_out": {}})
    monkeypatch.setattr(handbook, "load", lambda root: {"page.sheets": sheets, "page.node": admins})

    def views(headers: dict[str, str]) -> list[str]:
        return [p["view"] for p in client.get("/api/handbook", headers=headers).json()["pages"]]

    assert views(AUTH) == ["page.sheets", "page.node"]
    assert "page.node" not in views(guest)
    assert client.get("/api/handbook/page.node", headers=guest).status_code == 404
    assert client.get("/api/handbook/page.node", headers=AUTH).json()["admin"] is True


def test_the_controls_of_an_admins_section_are_left_out_for_others(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, guest = make_user(TEST_DB_URL, "guest")
    empty = PAGES["page.sheets"].model_copy(
        update={"view": "page.settings", "groups": [], "left_out": {}}
    )
    monkeypatch.setattr(handbook, "load", lambda root: {"page.settings": empty})

    def names(headers: dict[str, str]) -> set[str]:
        return set(client.get("/api/handbook/page.settings", headers=headers).json()["undescribed"])

    settings = GUI.views["page.settings"]
    open_to_all = {
        c["en"]
        for c in handbook.for_everybody(settings)["controls"]
        if c["kind"] in handbook.CONTROLS
    }
    only_admins = {
        c["en"]
        for c in settings["controls"]
        if c["kind"] in handbook.CONTROLS and "{{" not in c["en"]
    } - open_to_all
    assert only_admins and only_admins <= names(AUTH)
    assert names(guest) and not only_admins & names(guest)
