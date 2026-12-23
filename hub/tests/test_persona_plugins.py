"""Personas as data plug-ins (#38): the shipped templates are plug-ins, an admin installs a new
persona with its text, voice and figure (pixel layers or a sprite sheet stored as the persona's
image, D114), and the templates follow the registry."""

import base64
import copy
import io
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, text

from tests.conftest import AUTH, TEST_DB_URL
from topcoat_hub import plugin_registry

MOODS = ("idle", "thinking", "working", "done", "error", "waiting")


def library(client: TestClient) -> dict[str, Any]:
    r = client.get("/api/personas", headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()


def template(client: TestClient, key: str) -> dict[str, Any] | None:
    return next((t for t in library(client)["templates"] if t["key"] == key), None)


def defaults_of(key: str) -> dict[str, Any]:
    with create_engine(TEST_DB_URL).connect() as conn:
        return dict(
            conn.execute(
                text("SELECT defaults FROM personas WHERE key = :k AND scope = 'household'"),
                {"k": key},
            ).scalar_one()
        )


def owl(**persona: Any) -> dict[str, Any]:
    """A persona plug-in an admin writes: text and voice, no figure unless given."""
    return {
        "id": "owl",
        "version": "1.0.0",
        "title_key": "plugins.owl.title",
        "persona": {
            "key": "owl",
            "name": "Eule",
            "position": 50,
            "components": {
                "role": {"de": "Du bist eine weise Eule.", "en": "You are a wise owl."},
                "humor": 1,
            },
            "example": {"de": "Hu-hu. Erledigt.", "en": "Hoo. Done."},
            "voice": {"name": "owl-soft", "gender": "female"},
            **persona,
        },
    }


def test_the_shipped_personas_are_plugins_in_their_order(client: TestClient) -> None:
    rows = {p["key"]: p for p in client.get("/api/plugins", headers=AUTH).json()["plugins"]}
    for key in ("butler", "friend", "copilot", "neutral", "clipper", "dino"):
        assert rows[key]["enabled"] and not rows[key]["builtin"], key
    keys = [t["key"] for t in library(client)["templates"]]
    assert keys == ["butler", "friend", "copilot", "neutral", "clipper", "dino"]
    # an agent's default persona (proto/agents) still names a template that exists
    assert {"butler", "neutral"} <= set(keys)


def test_an_admin_installs_a_persona_with_its_voice_and_updates_it_live(
    client: TestClient,
) -> None:
    r = client.post("/api/plugins", headers=AUTH, json=owl())
    assert r.status_code == 201, r.text
    t = template(client, "owl")
    assert t is not None and t["name"] == "Eule" and "wise owl" in t["text"]
    assert defaults_of("owl")["voice"] == "owl-soft" and defaults_of("owl")["gender"] == "female"
    # no figure: it brings none to the client
    offered = client.get("/api/ui/plugins", headers=AUTH).json()["plugins"]
    assert "figure" not in next(m for m in offered if m["id"] == "owl")["persona"]

    v2 = owl()
    v2["version"] = "1.1.0"
    v2["persona"]["components"]["role"]["en"] = "You are a very wise owl."
    del v2["persona"]["voice"]
    assert client.post("/api/plugins/owl/versions", headers=AUTH, json=v2).status_code == 201
    t = template(client, "owl")
    assert t is not None and "very wise" in t["text"] and t["version"] == 2
    # a version that names no voice keeps the one there was
    assert defaults_of("owl")["voice"] == "owl-soft"


def test_a_voice_is_a_name_not_a_path(client: TestClient) -> None:
    r = client.post("/api/plugins", headers=AUTH, json=owl(voice={"name": "../../etc/x"}))
    assert r.status_code == 422


def _png(width: int, height: int) -> str:
    out = io.BytesIO()
    Image.new("RGBA", (width, height), (200, 120, 40, 255)).save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode("ascii")


def sprite_figure(asset: str) -> dict[str, Any]:
    return {
        "width": 16,
        "height": 16,
        "sprite": {
            "asset": asset,
            "fps": 6,
            "moods": {m: {"row": i, "count": 2} for i, m in enumerate(MOODS)},
        },
    }


def lines() -> dict[str, Any]:
    return {m: {"en": ["Hoo."], "de": ["Hu."]} for m in MOODS}


def test_a_sprite_sheet_must_be_an_image_of_the_persona(client: TestClient) -> None:
    assert client.post("/api/plugins", headers=AUTH, json=owl()).status_code == 201
    owl_id = template(client, "owl")["id"]  # type: ignore[index]
    butler_id = template(client, "butler")["id"]  # type: ignore[index]

    def add(persona_id: str) -> str:
        r = client.post(
            "/api/ui/assets",
            headers=AUTH,
            json={"owner": {"persona": persona_id}, "name": "sheet", "data": _png(32, 96)},
        )
        assert r.status_code == 201, r.text
        return str(r.json()["id"]).replace("-", "")

    foreign, own = add(butler_id), add(owl_id)
    v2 = owl(figure=sprite_figure(foreign), lines=lines())
    v2["version"] = "1.1.0"
    r = client.post("/api/plugins/owl/versions", headers=AUTH, json=v2)
    assert r.status_code == 422
    assert any("sprite.asset" in p for p in r.json()["detail"]["problems"])
    v2["persona"]["figure"] = sprite_figure("0" * 32)
    assert client.post("/api/plugins/owl/versions", headers=AUTH, json=v2).status_code == 422

    v2["persona"]["figure"] = sprite_figure(own)
    r = client.post("/api/plugins/owl/versions", headers=AUTH, json=v2)
    assert r.status_code == 201, r.text
    offered = client.get("/api/ui/plugins", headers=AUTH).json()["plugins"]
    assert (
        next(m for m in offered if m["id"] == "owl")["persona"]["figure"]["sprite"]["asset"] == own
    )


def test_a_figure_is_layers_or_a_sprite_never_both(client: TestClient) -> None:
    clipper = copy.deepcopy(next(m for m in plugin_registry.shipped() if m["id"] == "clipper"))
    clipper["version"] = "1.1.0"
    clipper["persona"]["figure"]["sprite"] = sprite_figure("a" * 32)["sprite"]
    r = client.post("/api/plugins/clipper/versions", headers=AUTH, json=clipper)
    assert r.status_code == 422


def test_a_shipped_persona_key_stays_with_its_own_plugin() -> None:
    # the key of a shipped persona is refused for any other plug-in, also once the shipped one
    # was removed (no row would tell); the shipped plug-in itself passes
    from topcoat_hub.plugin_registry import persona_problems

    def manifest(plugin_id: str) -> dict[str, Any]:
        return {"id": plugin_id, "persona": {"key": "friend", "name": "Freund"}}

    assert any(p.startswith("persona.key:") for p in persona_problems(manifest("friend-twin")))
    assert persona_problems(manifest("friend")) == []
