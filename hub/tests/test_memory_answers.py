"""The typed answers of the memory API (#584): the starts that other tests only see refused."""

from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.fakenode import eventually
from tests.test_memory import setup_node


def test_a_care_run_and_a_cross_check_started_by_hand_answer_started(
    client: TestClient, connect
) -> None:
    setup_node(client, connect)

    r = client.post("/api/memory/care", headers=AUTH)
    assert r.status_code == 202, r.text
    assert r.json() == {"started": True}

    def care_done() -> None:
        runs = client.get("/api/memory", headers=AUTH).json()["care"]["runs"]
        assert runs and runs[0]["status"] != "running"

    eventually(care_done)

    r = client.post("/api/memory/crosscheck", headers=AUTH)
    assert r.status_code == 202, r.text
    assert r.json() == {"started": True}
