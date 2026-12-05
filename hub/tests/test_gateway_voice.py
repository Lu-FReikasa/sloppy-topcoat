"""The live voice and the model loads (D127, speed and residency): a node whose warm dialogue holds
its graphics card gets no work that needs a load there, and no model is reloaded for a fill while
someone talks."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.fakenode import INVENTORY, eventually, online_node
from tests.test_gateway_fill import _lists, ask, view_of
from topcoat_hub.gateway import Gateway, GatewayError
from topcoat_hub.views import voice_holds_gpu


def dialogue(state: str, backend: str = "vulkan", device: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "installed": True,
        "backend": backend,
        "models": ["haru"],
        "voices": [],
        "warm_ttl_seconds": 300,
        "state": state,
    }
    if device is not None:
        out["device"] = device
    return {"dialogue": out}


@pytest.mark.parametrize(
    ("voice", "holds"),
    [
        (dialogue("warm"), True),
        (dialogue("talking", device="Vulkan0"), True),
        (dialogue("loading"), True),
        (dialogue("off"), False),
        (dialogue("warm", device="cpu"), False),
        (dialogue("warm", backend="cpu"), False),
        (None, False),
        ({"dialogue": "warm"}, False),
    ],
)
def test_the_voice_holds_the_card_only_when_warm_on_a_gpu(voice: Any, holds: bool) -> None:
    assert voice_holds_gpu(voice) is holds


def test_a_node_whose_voice_holds_the_card_loads_nothing(client: TestClient, connect) -> None:
    voice = online_node(client, connect, "node-a", extra_inventory={"voice": dialogue("warm")})
    other = online_node(client, connect, "node-b")
    eventually(lambda: _holds(client, voice))
    # node-a comes first in the order, but it would have to load: node-b takes the work
    assert ask(client, "small") == "node-b"
    assert voice.load_args == [] and other.load_args == [{"model": "small"}]


def test_a_model_loaded_beside_the_voice_still_answers(client: TestClient, connect) -> None:
    voice = online_node(
        client, connect, "node-a", loaded=["small"], extra_inventory={"voice": dialogue("warm")}
    )
    eventually(lambda: _holds(client, voice))
    assert ask(client, "small") == "node-a"
    assert voice.load_args == []


def test_with_only_the_voice_node_the_refusal_says_why(client: TestClient, connect) -> None:
    voice = online_node(client, connect, "node-a", extra_inventory={"voice": dialogue("talking")})
    eventually(lambda: _holds(client, voice))
    gateway: Gateway = client.app.state.gateway
    eventually(lambda: _lists(client, "small"))
    with pytest.raises(GatewayError) as err:
        client.portal.call(gateway._candidates, "small", None)
    assert "live voice holds its graphics card" in err.value.message
    assert voice.load_args == []


def test_no_fill_reload_while_someone_talks(client: TestClient, connect) -> None:
    node = online_node(client, connect, "node-a", loaded=["small"], context_length=16384)
    gateway: Gateway = client.app.state.gateway
    gateway.voice_talking = lambda: True
    assert ask(client, "small", min_context=16384, need=(16384, True)) == "node-a"
    assert node.unloaded == [] and node.load_args == []
    # a load short of its floor is still reloaded: the work could not run on it at all
    assert ask(client, "small", min_context=32768) == "node-a"
    assert node.unloaded == ["small"]


def test_the_node_view_shows_the_voice_and_a_gpu_problem(client: TestClient, connect) -> None:
    problem = {"code": "detection_failed", "message": "GPU detection incomplete"}
    hardware = {**INVENTORY["hardware"], "gpu_problem": problem}
    node = online_node(
        client,
        connect,
        "node-a",
        extra_inventory={"voice": dialogue("warm"), "hardware": hardware},
    )
    r = client.get(f"/api/nodes/{node.node_id}", headers=AUTH).json()
    assert r["voice"]["dialogue"]["state"] == "warm"
    assert r["gpu_problem"] == problem


def _holds(client: TestClient, node: Any) -> None:
    assert view_of(client, node).voice_holds_gpu
