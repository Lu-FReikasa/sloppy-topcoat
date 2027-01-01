"""A follow-up about what Administration found stays there and takes the finding along."""

from fastapi.testclient import TestClient

from tests.conftest import DEV_ADMIN_ID
from tests.test_secretary import QueueFake, _conversation, _service, _task
from topcoat_hub import follow_up, secretary

FOUND = "The oauth2-proxy container on node-a restarted 11 times."


async def _found(client: TestClient) -> tuple[QueueFake, object]:
    fake = QueueFake(client.app.state.sessionmaker)
    conv = await _conversation(client)
    service = _service(client, fake)
    decision = secretary.Route("hand_on", "admin", "Check the services", (), False)
    handed = await secretary.hand_on(service, DEV_ADMIN_ID, True, conv, decision)
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    await service.on_task_event(DEV_ADMIN_ID, request.task_id, "started")  # type: ignore[arg-type]
    request = await service.store.get_node(DEV_ADMIN_ID, handed.message.id)
    task = await _task(client, request.task_id)
    await service.deliver_result(
        DEV_ADMIN_ID, request, summary=FOUND, claims=[], task=task, evidence=[]
    )
    return fake, conv


def test_words_every_follow_up_has_say_nothing_about_its_subject() -> None:
    assert follow_up.about("explain the oauth2-proxy problem in detail", FOUND)
    assert not follow_up.about("please explain that problem in detail", "a problem, please")
    assert follow_up.asks_for_code("Where in the code is this set?")
    assert not follow_up.asks_for_code("Why does it restart?")


async def test_a_follow_up_about_a_finding_goes_back_to_who_reported_it(
    client: TestClient,
) -> None:
    _, conv = await _found(client)
    sm = client.app.state.sessionmaker
    to_dev = secretary.Route("hand_on", "dev", "Explain the oauth2-proxy problem", (), False)

    async def goes(text: str, route: secretary.Route = to_dev) -> str:
        return (await secretary.back_to_reporter(sm, DEV_ADMIN_ID, conv, text, route)).to

    assert await goes("Explain the oauth2-proxy problem to me") == "admin"
    assert await goes("Where in the code is the oauth2-proxy set up?") == "dev"
    other = secretary.Route("hand_on", "dev", "How nodes register", (), False)
    assert await goes("How does a node register?", other) == "dev"


async def test_the_follow_up_is_given_the_finding_but_research_is_not(
    client: TestClient,
) -> None:
    fake, conv = await _found(client)
    service = _service(client, fake)
    for to in ("dev", "research"):
        decision = secretary.Route("hand_on", to, "Explain the oauth2-proxy restarts", (), False)
        await secretary.hand_on(service, DEV_ADMIN_ID, True, conv, decision, from_person=True)
    dev, research = (call["prompt"] for call in fake.calls[-2:])
    assert FOUND in dev and "no tool for a running machine" in dev
    assert "restarted 11 times" not in research
