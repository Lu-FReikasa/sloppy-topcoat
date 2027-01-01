"""D160: who may use which folder, what grounds a sorting card and what it shows."""

import uuid

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.fakenode import tools_inventory
from tests.test_tools import eventually, pair, set_config
from tests.users import make_user
from topcoat_hub import sort_tools
from topcoat_hub.proposals import STRUCTURAL
from topcoat_hub.tools import Caller, ToolError

CONFIG = {
    "tools": {
        "sort_areas": [
            {"name": "films", "path": "/m/films", "kind": "library"},
            {"name": "other", "path": "/m/other", "kind": "library", "admins_only": True},
        ]
    }
}


def test_an_admins_only_area_is_refused_for_others():
    place = {"area": "complete", "to_area": "other"}
    assert sort_tools.refusal(False, CONFIG, "sort.place", place)
    assert sort_tools.refusal(False, CONFIG, "tracks.list", {"area": "other", "path": "a.mkv"})
    assert sort_tools.refusal(True, CONFIG, "sort.place", place) is None
    assert (
        sort_tools.refusal(False, CONFIG, "sort.place", {"area": "complete", "to_area": "films"})
        is None
    )


def test_a_card_rests_on_a_listing_but_the_new_name_is_free():
    assert STRUCTURAL >= sort_tools.READS
    shown = ['{"path": "Some Film/film.mkv"}']
    assert sort_tools.ground({"path": "Some Film/film.mkv", "name": "NEW.mkv"}, shown) is None
    assert sort_tools.ground({"path": "Some Film/other.mkv"}, shown)
    assert sort_tools.ground({"path": "x/Ärger.mkv"}, ['{"name": "\\u00c4rger.mkv"}']) is None


def test_the_preview_names_both_paths():
    text = sort_tools.preview(
        "sort.place",
        {
            "area": "complete",
            "path": "a/b.mkv",
            "to_area": "films",
            "to_folder": "00 NEU",
            "name": "B.mkv",
        },
        "de",
    )
    assert text == "Von: complete/a/b.mkv\nNach:  films/00 NEU/B.mkv"
    assert sort_tools.texts("tracks.remux", "en")["way_back"]


def _node(client, connect):
    node_id, key = pair(client, "media", role="tools")
    node = connect(node_id, key)
    node.inventory = tools_inventory()
    string = {"type": "string"}
    for name, read_only, keys in (
        ("sort.scan", True, ("area",)),
        ("sort.place", False, ("area", "path", "to_area", "to_folder", "name")),
    ):
        node.inventory["capabilities"].append(
            {
                "name": name,
                "description": name,
                "read_only": read_only,
                "input_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": list(keys),
                    "properties": {k: string for k in keys},
                },
            }
        )
        node.capability_answers[name] = {"ok": True}
    node.handshake()
    node.serve()
    eventually(
        lambda: client.get(f"/api/nodes/{node_id}/capabilities", headers=AUTH).json()["offered"]
    )
    set_config(
        client,
        node_id,
        lambda c: (
            c["allowed_actions"].append("capability.execute"),
            c["capabilities"].extend(["sort.scan", "sort.place"]),
            c.setdefault("tools", {}).update(sort_areas=CONFIG["tools"]["sort_areas"]),
        ),
    )
    client.app.state.settings.proposals_enabled = True
    return node_id, node


def test_a_second_person_places_only_where_they_may(client: TestClient, connect, settings) -> None:
    node_id, node = _node(client, connect)
    other, _ = make_user(settings.database_url, "second")
    r = client.put(
        f"/api/nodes/{node_id}/grants/{other}",
        headers=AUTH,
        json={"capabilities": ["sort.scan", "sort.place"]},
    )
    assert r.status_code == 200, r.text
    caller = Caller(other, False, "gui")
    # their chat may propose it (D160): the one click is theirs, no administrator needed
    offered = client.portal.call(client.app.state.agents.loop.chat_actions, caller)
    assert "sort.place" in [a["capability"] for a in offered]
    place = {
        "area": "complete",
        "path": "a/b.mkv",
        "to_area": "films",
        "to_folder": "",
        "name": "B.mkv",
    }

    def run_confirmed(tool_input):
        return client.portal.call(
            client.app.state.tools.execute_confirmed,
            caller,
            uuid.UUID(node_id),
            "sort.place",
            tool_input,
            uuid.uuid4(),
            "0" * 64,
        )

    with pytest.raises(ToolError) as closed:
        run_confirmed(place | {"to_area": "other"})
    assert closed.value.status == 403
    assert node.execute_calls == []
    assert run_confirmed(place)["ok"]
    assert len(node.execute_calls) == 1
