"""#945: a device fact is stored with the machine it is about; a hardware fact about a node the
hub knows is not copied from its inventory."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from tests import test_memory_care as care
from tests.conftest import AUTH, TEST_DB_URL
from tests.test_chat import ask, new_conv
from tests.test_memory import chat_once, memory_items, model, note, setup_node
from tests.test_memory_care import Clock, notes_in, seed
from topcoat_hub.memory_store import MemoryStore
from topcoat_hub.models import DEV_ADMIN_ID

EXTRACTING = pytest.mark.usefixtures("notes_from_every_answer")  # drives the extraction
clock, world = care.clock, care.world  # the care tests' fake clock and nodes


def by_text(client: TestClient) -> dict[str, dict[str, Any]]:
    return {i["text"]: i for i in memory_items(client)}


@EXTRACTING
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


# --- recall (#945 part 2): the RAM/VRAM question gets no hardware note ---------------------------


def test_the_ram_vram_question_gets_no_hardware_note_but_a_question_about_the_laptop_does(
    client: TestClient, world, clock: Clock
) -> None:
    _, mnode = world
    # as seen live: a note about one machine, carrying no machine (written before #945)
    seed(clock, "Hat eine Intel Iris Xe mit 0 GB Grafikspeicher (Arbeitslaptop)")
    seed(clock, "Erklärungen zu Grafikspeicher bitte kurz halten", kind="preference")
    # the hardware note shares the question's words: only the rule keeps it out
    ask(client, new_conv(client), "Was ist der Unterschied zwischen RAM und Grafikspeicher?")
    prompt = notes_in(mnode)
    assert "Erklärungen zu Grafikspeicher bitte kurz halten" in prompt
    assert "Iris Xe" not in prompt
    ask(client, new_conv(client), "Wie viel Grafikspeicher hat mein Laptop?")
    assert "Iris Xe" in notes_in(mnode)


# --- the one-off care pass (#945 part 4) ----------------------------------------------------------


def test_the_care_binds_old_device_facts_to_their_node_or_archives_them_once(
    client: TestClient, world, clock: Clock
) -> None:
    bound = care.seed(clock, "node-a hat eine Radeon mit 24 GB VRAM")
    loose = care.seed(clock, "Hat eine Intel Iris Xe mit 0 GB Grafikspeicher")
    liked = care.seed(clock, "Mag NVIDIA-Karten mit viel VRAM", kind="preference")
    plain = care.seed(clock, "Wohnt in Hamburg", kind="person")
    mirrored = care.seed(clock, "alpha hat 64 GB RAM", source_type="kb")
    care.run_care(client)
    node_id = next(
        n["id"] for n in client.get("/api/nodes", headers=AUTH).json() if n["name"] == "node-a"
    )
    after = care.row(bound)
    assert (after["subject"], str(after["subject_node_id"]), after["status"]) == (
        "node-a",
        node_id,
        "active",
    )
    assert care.row(loose)["status"] == "archived"
    for untouched in (liked, plain, mirrored):
        assert care.row(untouched)["status"] == "active"
        assert care.row(untouched)["subject"] is None
    run = care.last_run(client)
    assert run["stats"]["device_pass"] == {"bound": 1, "archived": 1}
    entry = care.change(run, "archived")
    assert entry["item_id"] == loose and entry["undo"] == "restore" and "#945" in entry["reason"]
    assert care.change(run, "bound")["item_id"] == bound
    # restored by the person, it stays: the pass runs once
    assert client.post(f"/api/memory/{loose}/restore", headers=AUTH).status_code == 200
    care.run_care(client)
    assert care.row(loose)["status"] == "active"
    assert "device_pass" not in care.last_run(client)["stats"]


def test_a_device_pass_that_broke_off_runs_again(client: TestClient, world, clock: Clock) -> None:
    # a marker left "running" (the hub stopped half way): the notes it did not reach still count
    engine = create_engine(TEST_DB_URL)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO memory_runs (id, user_id, trigger, kind, status, stats)"
                " VALUES (gen_random_uuid(), :u, 'once', 'device_pass', 'running', '{}')"
            ),
            {"u": DEV_ADMIN_ID},
        )
    engine.dispose()
    loose = care.seed(clock, "Hat eine Intel Iris Xe mit 0 GB Grafikspeicher")
    care.run_care(client)
    assert care.row(loose)["status"] == "archived"
    assert care.last_run(client)["stats"]["device_pass"] == {"bound": 0, "archived": 1}
