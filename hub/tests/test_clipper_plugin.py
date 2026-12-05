"""Clipper as the first data plug-in that is not built in (#20, D105 step 3): shipped and
installed by default, disabled, updated, rolled back and removed through the registry while the
hub runs; his persona text follows the version in force."""

import copy
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from tests.conftest import AUTH, TEST_DB_URL
from tests.users import make_user
from topcoat_hub import persona_plugins, plugin_registry, plugins

MOODS = ("idle", "thinking", "working", "done", "error", "waiting")


def shipped_clipper() -> dict[str, Any]:
    [m] = [m for m in plugin_registry.shipped() if m["id"] == "clipper"]
    return m


def offered(client: TestClient, headers: dict[str, str] = AUTH) -> dict[str, dict[str, Any]]:
    r = client.get("/api/ui/plugins", headers=headers)
    assert r.status_code == 200, r.text
    return {m["id"]: m for m in r.json()["plugins"]}


def template(key: str = "clipper") -> dict[str, Any] | None:
    with create_engine(TEST_DB_URL).connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT name, version, components, defaults FROM personas "
                    "WHERE key = :k AND scope = 'household'"
                ),
                {"k": key},
            )
            .mappings()
            .one_or_none()
        )
    return dict(row) if row else None


def test_the_shipped_manifest_is_data_only_and_speaks_both_languages() -> None:
    m = shipped_clipper()
    assert plugins.problems(m) == []
    assert not m.get("builtin") and "agent" not in m and "commands" not in m
    persona = m["persona"]
    assert {layer["id"] for layer in persona["figure"]["layers"]} >= {"outline", "lid", "ember"}
    for mood in MOODS:
        for lang in ("en", "de"):
            assert len(persona["lines"][mood][lang]) == 4, (mood, lang)
    assert all("{{n}}" in persona["queue_lines"][lang][0] for lang in ("en", "de"))


def test_clipper_is_installed_by_default_and_offered_to_everyone(client: TestClient) -> None:
    rows = {p["key"]: p for p in client.get("/api/plugins", headers=AUTH).json()["plugins"]}
    assert rows["clipper"]["enabled"] and not rows["clipper"]["builtin"]
    assert rows["clipper"]["version"] == shipped_clipper()["version"]
    _, user = make_user(TEST_DB_URL, "plain", role="user")
    assert offered(client, user)["clipper"]["persona"]["figure"]["width"] == 120
    # his persona text comes from the plug-in now, not from personas.json
    t = template()
    assert t is not None and t["name"] == "Clipper"
    assert t["defaults"]["_plugin"] == f"clipper@{shipped_clipper()['version']}"
    # a second start writes nothing
    sm = client.app.state.sessionmaker
    assert client.portal.call(plugin_registry.ensure_shipped, sm) == 0
    assert client.portal.call(persona_plugins.ensure, sm) == 0


def test_disabled_he_leaves_open_pages_and_comes_back_live(client: TestClient) -> None:
    queue = client.app.state.bus.subscribe()
    r = client.put("/api/plugins/clipper/enabled", headers=AUTH, json={"enabled": False})
    assert r.status_code == 200, r.text
    assert "clipper" not in offered(client)
    assert ("ui_plugins", {"key": "clipper"}) in [queue.get_nowait() for _ in range(queue.qsize())]
    # a person whose persona he is keeps the text; only the figure goes
    assert template() is not None
    client.put("/api/plugins/clipper/enabled", headers=AUTH, json={"enabled": True})
    assert "clipper" in offered(client)


def test_an_update_and_a_rollback_change_figure_and_persona_live(client: TestClient) -> None:
    # a voice an admin picked for him is not part of his text: an update keeps it (D127)
    with create_engine(TEST_DB_URL).begin() as conn:
        conn.execute(
            text(
                'UPDATE personas SET defaults = defaults || \'{"voice": "gravel"}\'::jsonb '
                "WHERE key = 'clipper'"
            )
        )
    v2 = copy.deepcopy(shipped_clipper())
    v2["version"] = "1.1.0"
    v2["persona"]["lines"]["idle"]["en"] = ["Updated."]
    v2["persona"]["components"]["humor"] = 0
    r = client.post("/api/plugins/clipper/versions", headers=AUTH, json=v2)
    assert r.status_code == 201, r.text
    assert offered(client)["clipper"]["persona"]["lines"]["idle"]["en"] == ["Updated."]
    t = template()
    assert t is not None and t["components"]["humor"] == 0 and t["version"] == 2
    assert t["defaults"]["voice"] == "gravel"

    r = client.post(
        "/api/plugins/clipper/rollback",
        headers=AUTH,
        json={"version": shipped_clipper()["version"]},
    )
    assert r.status_code == 200, r.text
    assert offered(client)["clipper"]["persona"]["lines"]["idle"]["en"][0] != "Updated."
    t = template()
    assert t is not None and t["components"]["humor"] == 2 and t["version"] == 3


def test_an_edited_template_is_not_overwritten(client: TestClient) -> None:
    with create_engine(TEST_DB_URL).begin() as conn:
        conn.execute(
            text(
                "UPDATE personas SET defaults = defaults || '{\"_edited\": true}'::jsonb "
                "WHERE key = 'clipper'"
            )
        )
    v2 = copy.deepcopy(shipped_clipper())
    v2["version"] = "1.1.0"
    v2["persona"]["components"]["humor"] = 0
    assert client.post("/api/plugins/clipper/versions", headers=AUTH, json=v2).status_code == 201
    t = template()
    assert t is not None and t["components"]["humor"] == 2


def test_a_persona_with_unknown_blocks_is_refused(client: TestClient) -> None:
    v2 = copy.deepcopy(shipped_clipper())
    v2["version"] = "1.1.0"
    v2["persona"]["components"]["humor"] = 7
    r = client.post("/api/plugins/clipper/versions", headers=AUTH, json=v2)
    assert r.status_code == 422
    assert any(p.startswith("persona:") for p in r.json()["detail"]["problems"])
    # a figure path is only path data
    v2 = copy.deepcopy(shipped_clipper())
    v2["version"] = "1.1.0"
    v2["persona"]["figure"]["layers"][0]["d"] = "M0 0h4<script>"
    r = client.post("/api/plugins/clipper/versions", headers=AUTH, json=v2)
    assert r.status_code == 422


def test_a_persona_belongs_to_one_plugin(client: TestClient) -> None:
    # a second plug-in with Clipper's persona, or one with a persona the hub ships itself, would
    # overwrite that template in turn with its owner: refused at install
    for key in ("clipper", "butler"):
        other = copy.deepcopy(shipped_clipper())
        other["id"] = "clipper-twin"
        other["persona"]["key"] = key
        r = client.post("/api/plugins", headers=AUTH, json=other)
        assert r.status_code == 422, r.text
        assert any(p.startswith("persona.key:") for p in r.json()["detail"]["problems"])
    before = template()
    assert before is not None and before["name"] == "Clipper"
    butler = template("butler")
    # Butler is a shipped plug-in itself since #38: its template still follows Butler only
    assert butler is not None and butler["defaults"]["_plugin"] == "butler@1.0.0"


def test_a_removed_clipper_stays_removed_and_a_new_shipped_version_follows_only_a_shipped_one(
    client: TestClient,
) -> None:
    sm = client.app.state.sessionmaker
    newer = copy.deepcopy(shipped_clipper())
    newer["version"] = "1.2.0"
    # the shipped version is in force: a newer one shipped with the hub comes into force
    assert client.portal.call(plugin_registry.ensure_shipped, sm, [newer]) == 1
    assert offered(client)["clipper"]["version"] == "1.2.0"
    # an admin's rollback to a shipped version still follows; an admin's own version does not
    own = copy.deepcopy(newer)
    own["version"] = "1.3.0"
    assert client.post("/api/plugins/clipper/versions", headers=AUTH, json=own).status_code == 201
    newest = copy.deepcopy(newer)
    newest["version"] = "1.4.0"
    assert client.portal.call(plugin_registry.ensure_shipped, sm, [newest]) == 1
    assert offered(client)["clipper"]["version"] == "1.3.0"

    assert client.delete("/api/plugins/clipper", headers=AUTH).status_code == 200
    assert client.portal.call(plugin_registry.ensure_shipped, sm) == 0
    assert "clipper" not in offered(client)
