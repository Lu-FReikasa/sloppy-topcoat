"""D156: a node has an owner and may be shared; models answer only from nodes the person may use."""

import uuid
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.fakenode import eventually, online_node, public_key_b64
from tests.users import make_user
from topcoat_hub.models import DEV_ADMIN_ID, SYSTEM_ID
from topcoat_hub.node_policy import AppRow, NodePolicy
from topcoat_hub.tools import Caller
from topcoat_hub.voice import VoiceService

CHAT = {"model": "small", "messages": [{"role": "user", "content": "Hallo Welt"}]}


def _chat(client: TestClient, headers: dict[str, str], model: str = "small"):
    return client.post("/v1/chat/completions", headers=headers, json={**CHAT, "model": model})


def _guest(clean_db: str) -> tuple[str, dict[str, str]]:
    user_id, headers = make_user(clean_db, "guest", nodes=False)
    return str(user_id), headers


def _node_id(client: TestClient, name: str) -> str:
    return next(n["id"] for n in client.get("/api/nodes", headers=AUTH).json() if n["name"] == name)


def _access(client: TestClient, name: str, **body: Any):
    url = f"/api/nodes/{_node_id(client, name)}/access"
    return client.put(url, headers=AUTH, json={"shared": [], **body})


def _two(client: TestClient, connect, clean_db: str):
    """The admin's own machine and one of the admin's to share; a guest."""
    online_node(client, connect, "node-a", loaded=["small"])
    online_node(client, connect, "node-b", loaded=["small"])
    return _guest(clean_db)


def test_a_guest_reaches_only_shared_nodes(client: TestClient, connect, clean_db: str) -> None:
    guest_id, guest = _two(client, connect, clean_db)
    assert _chat(client, guest).status_code == 404
    assert client.get("/v1/models", headers=guest).json()["data"] == []

    assert _access(client, "node-b", shared=[guest_id]).status_code == 200
    r = _chat(client, guest)
    assert r.status_code == 200, r.text
    assert r.headers["x-topcoat-node"] == "node-b"
    listed = client.get("/v1/models", headers=guest).json()["data"]
    assert {n["node"] for m in listed for n in m["topcoat"]["nodes"]} == {"node-b"}
    # a pin does not get around it
    assert _chat(client, guest, "small@node-a").status_code == 404
    # the admin keeps both
    assert _chat(client, AUTH).headers["x-topcoat-node"] == "node-a"


def test_a_handed_over_node_is_its_owners_alone(client: TestClient, connect, clean_db: str) -> None:
    guest_id, guest = _two(client, connect, clean_db)
    r = _access(client, "node-a", owner_id=guest_id)
    assert r.status_code == 200, r.text
    assert r.json()["can_change"] is False
    assert _chat(client, guest).headers["x-topcoat-node"] == "node-a"
    assert _chat(client, AUTH).headers["x-topcoat-node"] == "node-b"
    assert _chat(client, AUTH, "small@node-a").status_code == 404
    # the admin cannot take it back or open it to anyone
    assert _access(client, "node-a", shared=[guest_id]).status_code == 403


def test_the_admins_rows_do_not_lock_a_guest_out(
    client: TestClient, connect, clean_db: str
) -> None:
    guest_id, guest = _two(client, connect, clean_db)
    online_node(client, connect, "node-c", loaded=["small"])
    _access(client, "node-c", owner_id=guest_id)
    client.app.state.gateway.set_policy(NodePolicy(applications={"api": AppRow(nodes=("node-a",))}))
    r = _chat(client, guest)
    assert r.status_code == 200, r.text
    assert r.headers["x-topcoat-node"] == "node-c"
    assert _chat(client, AUTH).headers["x-topcoat-node"] == "node-a"


def test_a_pairing_code_for_someone_makes_it_their_node(
    client: TestClient, connect, clean_db: str
) -> None:
    guest_id, _ = _guest(clean_db)
    online_node(client, connect, "node-a", loaded=["small"])
    r = client.post("/api/pairing-codes", headers=AUTH, params={"owner": guest_id})
    assert r.status_code == 201, r.text
    body = {"code": r.json()["code"], "name": "node-g", "os": "linux", "arch": "amd64"}
    key = public_key_b64(Ed25519PrivateKey.generate())
    assert client.post("/api/node/pair", json={**body, "public_key": key}).status_code == 200

    def owned() -> None:
        access = client.get(f"/api/nodes/{_node_id(client, 'node-g')}/access", headers=AUTH)
        assert access.json()["owner_id"] == guest_id

    eventually(owned)


def test_only_an_admin_session_sees_access(client: TestClient, connect, clean_db: str) -> None:
    _, guest = _two(client, connect, clean_db)
    url = f"/api/nodes/{_node_id(client, 'node-a')}/access"
    assert client.get(url, headers=guest).status_code == 403
    assert client.put(url, headers=guest, json={"shared": []}).status_code == 403


def test_the_house_serves_every_admin(client: TestClient, connect, clean_db: str) -> None:
    """A maintainer who signs in as another admin row than the seeded one keeps the nodes."""
    online_node(client, connect, "node-a", loaded=["small"])
    _, second = make_user(clean_db, "second-admin", role="admin", nodes=False)
    r = _chat(client, second)
    assert r.status_code == 200, r.text


def test_the_hubs_pseudo_users_are_no_people(client: TestClient, connect, clean_db: str) -> None:
    online_node(client, connect, "node-a", loaded=["small"])
    url = f"/api/nodes/{_node_id(client, 'node-a')}/access"
    assert client.get(url, headers=AUTH).json()["users"] == []
    assert [u["id"] for u in client.get("/api/users", headers=AUTH).json()] == [str(DEV_ADMIN_ID)]
    assert _access(client, "node-a", shared=[str(SYSTEM_ID)]).status_code == 422
    r = client.post("/api/pairing-codes", headers=AUTH, params={"owner": str(SYSTEM_ID)})
    assert r.status_code == 422


def test_voice_keeps_to_the_persons_nodes(client: TestClient, connect, clean_db: str) -> None:
    guest_id, _ = _two(client, connect, clean_db)
    ids = [_node_id(client, "node-a"), _node_id(client, "node-b")]
    _access(client, "node-a", owner_id=guest_id)

    class Tools:
        async def usable_tools(self, caller: Caller) -> list[dict[str, str]]:
            return [{"node_id": i, "capability": "voice.speak"} for i in ids]

    voice = VoiceService(client.app.state.sessionmaker, Tools())  # type: ignore[arg-type]
    admin = Caller(DEV_ADMIN_ID, True, "gui")
    assert client.portal.call(voice.node_for, admin, "voice.speak") == uuid.UUID(ids[1])
