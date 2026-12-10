"""#945: a device fact is stored with the machine it is about; a hardware fact about a node the
hub knows is not copied from its inventory."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.test_memory import chat_once, memory_items, model, note, setup_node
from topcoat_hub.memory_store import MemoryStore
from topcoat_hub.models import DEV_ADMIN_ID

pytestmark = pytest.mark.usefixtures("notes_from_every_answer")


def by_text(client: TestClient) -> dict[str, dict[str, Any]]:
    return {i["text"]: i for i in memory_items(client)}


def test_a_device_fact_carries_its_device_and_a_node_hardware_fact_is_not_copied(
    client: TestClient, connect
) -> None:
    node = setup_node(client, connect)  # the hub knows node-a
    node.answer_fn = model(
        {
            "Laptop": [
                note("Der Arbeitslaptop hat eine Intel Iris Xe mit 0 GB Grafikspeicher"),
                note("node-a hat 24 GB VRAM"),
                note("Docker läuft auf node-a"),
                note("Wohnt in Hamburg"),
            ]
        }
    )
    chat_once(client, "Mein Laptop hat eine Iris Xe, node-a hat 24 GB VRAM, ich wohne in Hamburg.")
    items = by_text(client)
    assert set(items) == {
        "Der Arbeitslaptop hat eine Intel Iris Xe mit 0 GB Grafikspeicher",
        "Docker läuft auf node-a",
        "Wohnt in Hamburg",
    }
    laptop = items["Der Arbeitslaptop hat eine Intel Iris Xe mit 0 GB Grafikspeicher"]
    assert laptop["subject"] == "arbeitslaptop" and laptop["subject_node_id"] is None
    assert items["Docker läuft auf node-a"]["subject"] is None
    assert items["Wohnt in Hamburg"]["subject"] is None


def test_a_note_written_outright_about_a_node_is_bound_to_it_and_an_edit_rebinds_it(
    client: TestClient, connect
) -> None:
    setup_node(client, connect)
    node_id = next(
        n["id"] for n in client.get("/api/nodes", headers=AUTH).json() if n["name"] == "node-a"
    )
    sessionmaker = client.app.state.sessionmaker

    async def add_and_edit() -> tuple[Any, Any]:
        async with sessionmaker() as db:
            store = MemoryStore(db, DEV_ADMIN_ID)
            item = await store.add(
                "node-a hat eine Radeon mit 24 GB VRAM",
                embedding=None,
                embedder=None,
                evidence="doc",
                confidence=0.9,
                source_type="chat",
                source_ref={},
                reason="test",
                actor="user",
                kind="operational",
            )
            first = (item.subject, str(item.subject_node_id))
            edited = await store.change(
                item.id, reason="test", actor="user", text_="Mag Radeon-Werbung nicht"
            )
            assert edited is not None
            await db.commit()
            return first, (edited.subject, edited.subject_node_id)

    first, after = client.portal.call(add_and_edit)
    assert first == ("node-a", node_id)
    assert after == (None, None)
