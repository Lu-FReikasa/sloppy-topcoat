"""The pinned lane: a person's pin does not override the row of the table of applications (the row
protects a person's own machine), but (a) a refusal names the pin as its reason, and (b) every run
a pinned conversation starts (the second look, its revisions, a hand-over to the queue or to a
worker, a look the person asks for) keeps the pin or is refused with that reason."""

import json
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.fakenode import online_node
from tests.test_chat import new_conv, use_model
from tests.test_chat_tools import ask_with
from topcoat_hub import secretary
from topcoat_hub.chat_engine import answer
from topcoat_hub.gateway import GatewayError
from topcoat_hub.job_log import set_job_context
from topcoat_hub.node_policy import AppRow, NodePolicy

# --- (a) the refusal names the pin -------------------------------------------------------------


def _route_as(client: TestClient, requested: str, application: str = "chat") -> GatewayError:
    async def go() -> None:
        set_job_context(application=application)
        await client.app.state.gateway.route(requested)

    with pytest.raises(GatewayError) as exc:
        client.portal.call(go)
    return exc.value


def test_a_pin_the_row_keeps_free_is_refused_and_the_refusal_names_the_pin(
    client: TestClient, connect
) -> None:
    online_node(client, connect, "node-a", loaded=["small"])
    online_node(client, connect, "node-laptop", loaded=["small"])
    gw = client.app.state.gateway
    gw.set_policy(NodePolicy(applications={"chat": AppRow(nodes=("node-a",))}))
    refused = _route_as(client, "small@node-laptop")
    # the row still wins over the pin: the same code as before, the pin named as the reason
    assert refused.code == "node_kept_free" and refused.status == 503
    assert "pinned to 'node-laptop'" in refused.message
    assert "row 'chat'" in refused.message and "wins over a pin" in refused.message
    # without a pin nothing changes in the wording
    gw.set_policy(NodePolicy(applications={"chat": AppRow(nodes=("node-x",))}))
    plain = _route_as(client, "small")
    assert plain.code == "node_kept_free" and "pinned" not in plain.message


def test_a_pin_whose_node_lacks_the_model_or_is_unknown_says_so(
    client: TestClient, connect
) -> None:
    # "eye-vl" is only on node-a (every fake node has the same models of the inventory)
    online_node(client, connect, "node-a", projectors={"eye-vl": "mmproj.gguf"})
    online_node(client, connect, "node-laptop")
    missing = _route_as(client, "eye-vl@node-laptop")
    assert missing.code == "model_not_found"
    assert missing.message == (
        "pinned to 'node-laptop': model 'eye-vl' is not on the node 'node-laptop'"
    )
    unknown = _route_as(client, "small@node-gone")
    assert unknown.code == "node_not_found" and "pinned to 'node-gone'" in unknown.message


def test_the_refusal_before_a_hand_over_uses_the_rule_of_the_gateway(client: TestClient) -> None:
    gw = client.app.state.gateway
    gw.set_policy(
        NodePolicy(
            applications={
                "research": AppRow(nodes=("node-a",)),
                "dev": AppRow(nodes=("node-a", "all")),
            }
        )
    )
    reason = gw.pin_refusal("node-laptop", "research")
    assert reason is not None and "pinned to 'node-laptop'" in reason and "'research'" in reason
    assert gw.pin_refusal("node-a", "research") is None  # the row has the pinned node
    assert gw.pin_refusal("node-laptop,node-a", "research") is None  # one of them is enough
    assert gw.pin_refusal("node-laptop", "dev") is None  # "all": every node is in the row
    assert gw.pin_refusal("node-laptop", "wiki") is None  # no row: nothing is kept free
    assert gw.pin_refusal(None, "research") is None  # no pin


# --- (b) every run of a pinned conversation keeps the pin --------------------------------------


@pytest.fixture
def two_nodes(client: TestClient, connect):
    """The pinned node holds only the answering model; another node holds another one, which a
    second look would otherwise prefer (another model is a better checker, D87)."""
    pinned = online_node(client, connect, "node-a", loaded=["small"])
    other = online_node(client, connect, "node-b", loaded=["other"])
    use_model(client, "small")
    return pinned, other


def _reviews_on(node: Any) -> int:
    import base64

    count = 0
    for m in node.proxy_requests:
        body = json.loads(base64.b64decode(m["body"]["body"]) or b"{}")
        first = (body.get("messages") or [{}])[0].get("content") or ""
        count += first.startswith(("You review an answer", "You check an answer"))
    return count


def test_the_second_look_of_a_pinned_conversation_stays_on_the_pin(
    client: TestClient, two_nodes
) -> None:
    pinned, other = two_nodes

    def ok(req: dict) -> str | None:
        if req["messages"][0]["content"].startswith(
            ("You review an answer", "You check an answer")
        ):
            return json.dumps({"supported": True, "issues": []})
        return None

    pinned.answer_fn = ok
    other.answer_fn = ok
    conv = new_conv(client, model="small", node="node-a")
    client.patch(f"/api/conversations/{conv}", headers=AUTH, json={"quality": "thorough"})
    _, events, _ = ask_with(client, conv, "Erzähl mir etwas über Pinguine.", "off")
    assert "verifying" in [e for e, _ in events]
    assert events[0][1]["verify_model"] == "small"  # the person sees the model, not the pin
    stored = client.get(f"/api/conversations/{conv}", headers=AUTH).json()["messages"][-1]
    # the model on the pin checked itself (and says so) instead of "other" on node-b
    assert stored["verification"]["model"] == "small"
    assert stored["verification"]["same_model"] is True
    assert _reviews_on(pinned) >= 1 and _reviews_on(other) == 0


class _Gateway:
    def __init__(
        self, models: list[dict[str, Any]] | None = None, workers: tuple[str, ...] = ()
    ) -> None:
        self.models = models or []
        self.calls: list[str] = []
        self.policy = SimpleNamespace(workers=workers)

    async def list_models(self) -> list[dict[str, Any]]:
        return self.models

    async def call(self, model: str, path: str, payload: dict, **_: Any) -> dict:
        self.calls.append(model)
        return {"choices": [{"message": {"content": "revised"}}]}


def _fleet() -> list[dict[str, Any]]:
    def on(node: str) -> dict[str, Any]:
        return {"node": node, "loaded": True, "state": "available"}

    return [
        {"id": "small", "topcoat": {"nodes": [on("node-a")]}},
        {"id": "other", "topcoat": {"nodes": [on("node-b")]}},
        {"id": "third", "topcoat": {"nodes": [on("node-a")]}},
    ]


def _turn(**over: Any) -> SimpleNamespace:
    base = {
        "requested": "small@node-a",
        "model": "small",
        "pin": "node-a",
        "pinned": "small@node-a",
    }
    return SimpleNamespace(**(base | over))


async def test_the_checker_of_a_pinned_answer_is_chosen_on_the_pin() -> None:
    state = SimpleNamespace(gateway=_Gateway(_fleet()))
    # another model on the pinned node checks; "other" on node-b is never chosen
    assert await answer._pick_checker(state, _turn(), "node-a") == "third@node-a"
    alone = SimpleNamespace(gateway=_Gateway(_fleet()[:2]))
    # with no other model on the pin, the answering model checks itself there
    assert await answer._pick_checker(alone, _turn(), "node-a") == "small@node-a"
    # an unpinned answer keeps the old rule: another model first, wherever it is
    loose = _turn(pin=None, requested="small")
    assert await answer._pick_checker(alone, loose, "node-a") == "other@node-b"


async def test_a_worker_node_never_checks_while_another_node_can() -> None:
    """#603: the second look of a Gründlich answer skips the worker nodes (NodePolicy.workers),
    like the review the person asks for (ChatReviewer.review_now)."""
    loose = _turn(pin=None, requested="small")
    # node-b keeps a small model for background work: "third" on the author's node checks
    worker_b = SimpleNamespace(gateway=_Gateway(_fleet(), workers=("node-b",)))
    assert await answer._pick_checker(worker_b, loose, "node-a") == "third@node-a"
    # with only the worker beside the author's own model, the answering model checks itself
    only_worker = SimpleNamespace(gateway=_Gateway(_fleet()[:2], workers=("node-b",)))
    assert await answer._pick_checker(only_worker, loose, "node-a") == "small@node-a"


async def test_the_checker_keeps_the_pin_after_a_stand_in_answered() -> None:
    """The pinned node was away, so the row's stand-in ("other" on node-b) answered (D85,
    pipeline.reserve). With nothing loaded on the pin the check still goes to the pin (where it
    is refused, as every run of a pinned conversation), never to the stand-in's node."""
    stand_in = _turn(requested="other@node-b", model="other")
    away = SimpleNamespace(gateway=_Gateway(_fleet()[1:2]))
    assert await answer._pick_checker(away, stand_in, "node-b") == "small@node-a"


async def test_the_revision_of_a_pinned_answer_stays_on_the_pin() -> None:
    gw = _Gateway()
    state = SimpleNamespace(gateway=gw, settings=SimpleNamespace(agent_min_context=0))
    held = answer.Held([])
    assert await answer._revise(state, _turn(), held, "draft", ["x"]) == "revised"
    assert await answer._revise(state, _turn(pin=None, pinned=None), held, "draft", ["x"]) == (
        "revised"
    )
    # the answer itself went to a stand-in of the row (D85): the revision still keeps the pin
    stand_in = _turn(requested="big@node-b", model="big")
    assert await answer._revise(state, stand_in, held, "draft", ["x"]) == "revised"
    assert gw.calls == ["small@node-a", "small", "small@node-a"]


class _Agents:
    def __init__(self) -> None:
        self.models: list[str | None] = []

    async def start(self, user: Any, prompt: str, model: str | None, **_: Any) -> Any:
        self.models.append(model)
        return SimpleNamespace(id=uuid.uuid4())


async def test_a_hand_over_to_the_queue_keeps_the_pin() -> None:
    agents = _Agents()
    settings = SimpleNamespace(handoff_enabled=True, agent_enabled=True)
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(agents=agents, settings=settings))
    )
    route = SimpleNamespace(candidates=["node-a"])
    common = {
        "continues": None,
        "quality": "balanced",
        "last_user_text": "write me a detailed report on my backups",
        "chosen_language": "en",
        "task_history": [],
        "history": [],
        "scope": None,
        "conversation_id": uuid.uuid4(),
        "person_text": "",
    }
    pinned = SimpleNamespace(
        **common, requested="small@node-a", pin="node-a", pinned="small@node-a"
    )
    loose = SimpleNamespace(**common, requested="small", pin=None, pinned=None)
    # the answer went to a stand-in of the row (D85): the task still asks for the pin
    stand_in = SimpleNamespace(
        **common, requested="big@node-b", pin="node-a", pinned="small@node-a"
    )
    for turn in (pinned, loose, stand_in):
        assert await answer._start_handoff(request, None, turn, "auto", route) is not None
    # the pinned task asks for the pinned node; without a pin the row of the work picks
    assert agents.models == ["small@node-a", None, "small@node-a"]


async def test_a_secretary_hand_on_passes_the_pin_to_the_workers_run(
    client: TestClient,
) -> None:
    from tests.test_project_queue import QueueFake
    from tests.test_secretary import _conversation, _service
    from topcoat_hub.models import DEV_ADMIN_ID

    fake = QueueFake(client.app.state.sessionmaker)
    seen: list[Any] = []
    real_start = fake.start

    async def start(user: Any, prompt: str, model: Any, **kw: Any) -> Any:
        seen.append(model)
        return await real_start(user, prompt, model, **kw)

    fake.start = start  # type: ignore[method-assign]
    conv = await _conversation(client)
    decision = secretary.Route("hand_on", "research", "Compare two backup tools", (), False)
    service = _service(client, fake)
    await secretary.hand_on(service, DEV_ADMIN_ID, True, conv, decision, model="small@node-a")
    await secretary.hand_on(service, DEV_ADMIN_ID, True, conv, decision)
    assert seen == ["small@node-a", None]


def test_the_step_looks_of_a_pinned_thorough_check_stay_on_the_pin() -> None:
    on = SimpleNamespace(step_check_enabled=True, step_check_model="tiny")
    thorough = {"quality": "thorough"}
    assert answer._step_model(on, SimpleNamespace(**thorough, pin="node-a")) == "tiny@node-a"
    assert answer._step_model(on, SimpleNamespace(**thorough, pin="node-a,node-b")) == (
        "tiny@node-a,node-b"
    )
    assert answer._step_model(on, SimpleNamespace(**thorough, pin=None)) == "tiny"
    assert answer._step_model(on, SimpleNamespace(quality="balanced", pin="node-a")) == ""
    off = SimpleNamespace(step_check_enabled=False, step_check_model="tiny")
    assert answer._step_model(off, SimpleNamespace(**thorough, pin="node-a")) == ""
