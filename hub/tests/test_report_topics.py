"""The research dossiers by topic (D164): sorted by a model that is loaded and idle, moved and
hidden by the person, never a wiki page and never another person's."""

import json
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from topcoat_hub import report_topics
from topcoat_hub.models import DEV_ADMIN_ID, User
from topcoat_hub.report_store import ReportStore
from topcoat_hub.report_topics import TopicSorter


class FakeGateway:
    def __init__(self, answers: dict[str, Any], loaded: bool = True) -> None:
        self.answers, self.loaded = answers, loaded
        self.asked: list[str] = []

    def background_allowed(self) -> set[str] | None:
        return None

    def activity(self) -> list[dict[str, Any]]:
        return []

    async def list_models(self) -> list[dict[str, Any]]:
        return [{"id": "m", "topcoat": {"nodes": [{"node": "node-amd", "loaded": self.loaded}]}}]

    async def call(self, model: str, path: str, body: dict[str, Any], **_: Any) -> dict[str, Any]:
        said = body["messages"][-1]["content"]
        self.asked.append(said)
        for title, answer in self.answers.items():
            if title in said:
                return {"choices": [{"message": {"content": json.dumps(answer)}}]}
        return {"choices": [{"message": {"content": "no idea"}}]}


def _run(client: TestClient, fn: Any) -> Any:
    sm = client.app.state.sessionmaker  # type: ignore[attr-defined]
    assert client.portal is not None
    return client.portal.call(fn, sm)


def _dossier(client: TestClient, title: str, user_id: uuid.UUID = DEV_ADMIN_ID, **kw: Any) -> str:
    async def make(sm: Any) -> str:
        async with sm() as db:
            if user_id != DEV_ADMIN_ID and await db.get(User, user_id) is None:
                db.add(User(id=user_id, name=f"u{user_id.hex[:8]}", role="user"))
                await db.flush()
            report = await ReportStore(db, user_id).create(
                title=title,
                question=title,
                language="en",
                depth="thorough",
                body=f"# {title}",
                meta={},
                **{"asked": True, **kw},
            )
            await db.commit()
            return str(report.id)

    return str(_run(client, make))


def _sort(client: TestClient, gateway: FakeGateway) -> int:
    async def go(sm: Any) -> int:
        return await TopicSorter(sm, gateway).sync_all()

    return int(_run(client, go))


def _library(client: TestClient) -> dict[str, dict[str, Any]]:
    found = client.get("/api/wiki/library", headers=AUTH)
    assert found.status_code == 200, found.text
    return {d["title"]: d for d in found.json()["dossiers"]}


def test_sorting_relates_and_keeps_what_the_person_did(client: TestClient) -> None:
    fan = _dossier(client, "Fan curves")
    _dossier(client, "Fan noise")
    assert _library(client)["Fan curves"]["topic"] == ""
    assert _sort(client, FakeGateway({}, loaded=False)) == 0  # nothing is loaded for it

    gateway = FakeGateway(
        {
            "Fan curves": {"topic": "Hardware/Cooling/Extra", "keywords": ["fan", "Fan", "pwm"]},
            "Fan noise": {"topic": "Hardware/Noise", "keywords": ["fan"]},
        }
    )
    assert _sort(client, gateway) == 2
    assert "Hardware/Cooling" in gateway.asked[1]  # the second one hears the existing topics
    found = _library(client)
    assert found["Fan curves"]["topic"] == "Hardware/Cooling"  # two levels
    assert found["Fan curves"]["keywords"] == ["fan", "pwm"]
    assert found["Fan curves"]["related"] == [found["Fan noise"]["report_id"]]

    moved = client.patch(
        f"/api/wiki/library/{fan}", json={"topic": "My PC", "hidden": True}, headers=AUTH
    )
    assert moved.status_code == 200, moved.text
    assert _sort(client, gateway) == 0  # what the person moved stays
    found = _library(client)
    assert (found["Fan curves"]["topic"], found["Fan curves"]["hidden"]) == ("My PC", True)
    assert found["Fan noise"]["related"] == []  # a hidden one is nobody's relative

    # no wiki page came of it, so no assistant reads more than before
    assert client.get("/api/wiki/pages", headers=AUTH).json()["sections"] == []


def test_another_persons_dossier_and_a_programs_own_are_not_there(client: TestClient) -> None:
    other = _dossier(client, "Theirs", user_id=uuid.uuid4())
    _dossier(client, "Made by a program", asked=False)
    assert _library(client) == {}
    refused = client.patch(f"/api/wiki/library/{other}", json={"hidden": True}, headers=AUTH)
    assert refused.status_code == 404


@pytest.mark.parametrize("content", ["", "[]", '{"topic": "///"}', '{"keywords": ["a"]}'])
def test_an_answer_without_a_topic_sorts_nothing(content: str) -> None:
    assert report_topics.parse({"choices": [{"message": {"content": content}}]}) is None
