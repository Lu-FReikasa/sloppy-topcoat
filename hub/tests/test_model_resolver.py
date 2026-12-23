"""One place decides which node and model do a piece of work (consolidation step 3).

The first tests are the table of ``test_model_selection_baseline.py`` asked of the resolver (the
same table held before the roles existed, with the older routes and default models). The rest is
what roles add."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.fakenode import FakeNode, eventually
from tests.policy_helpers import table_of
from tests.test_gateway import _bench
from tests.test_model_selection_baseline import POLICY, _is_in_state
from tests.test_model_selection_baseline import world as world  # the fixture, shared
from topcoat_hub import applications, memory_tags
from topcoat_hub.chat_engine.answer import PROGRAM_NAMES
from topcoat_hub.model_resolver import Choice, ModelFacts, best_model, is_embedding_name

# --- auto: the model that is large enough and still fast enough ------------------------------

# the figures of the production hub's GPU node: a 26B mixture-of-experts model is fast, a 30B one
# that does not fit the card crawls
GPU_NODE = [
    ModelFacts("gemma-4-26B-A4B-it-QAT-Q4_0", 15000, 217.0, False),
    ModelFacts("gemma-4-12B-it-QAT-Q4_0", 7000, 335.0, True),
    ModelFacts("Qwen3-Coder-30B-A3B-Instruct-IQ4_NL", 17000, 12.1, True),
    ModelFacts("Llama-3.2-3B-Instruct-Q4_K_M", 2000, 400.0, False),
    ModelFacts("bge-m3-q8_0", 600, None, True),
]


def test_auto_takes_the_largest_model_that_is_fast_enough() -> None:
    assert best_model(GPU_NODE, "answer").name == "gemma-4-26B-A4B-it-QAT-Q4_0"
    # a check with tools needs 15 tokens a second: the slow coder model still does not qualify
    assert best_model(GPU_NODE, "agent").name == "gemma-4-26B-A4B-it-QAT-Q4_0"
    # nobody waits for background work: the biggest model that is not hopeless
    assert best_model(GPU_NODE, "background").name == "Qwen3-Coder-30B-A3B-Instruct-IQ4_NL"


def test_auto_without_a_fast_model_keeps_what_the_node_runs() -> None:
    slow = [
        ModelFacts("big-a", 20000, 4.0, False),
        ModelFacts("big-b", 18000, 6.0, True),
        ModelFacts("tiny", 500, None, False),
    ]
    assert best_model(slow, "answer").name == "big-b"  # loaded wins over unloaded
    unloaded = [ModelFacts("big-a", 20000, 4.0, False), ModelFacts("big-b", 18000, 6.0, False)]
    assert best_model(unloaded, "answer").name == "big-b"  # the fastest of the measured ones


def test_auto_without_any_measurement_takes_the_smallest_and_never_an_embedder() -> None:
    unknown = [ModelFacts("large", 9000), ModelFacts("small", 1000), ModelFacts("bge-m3", 100)]
    assert best_model(unknown, "answer").name == "small"
    assert best_model([ModelFacts("bge-m3-q8_0", 600)], "answer") is None
    assert is_embedding_name("bge-m3-FP16") and not is_embedding_name("gemma-4-12B")


# --- the older routes and defaults read as roles ----------------------------------------------


def resolve(client: TestClient, role: str, **kw) -> Choice:
    return client.portal.call(lambda: client.app.state.gateway.resolver.resolve(role, **kw))


def test_the_resolver_gives_the_baseline_table(client: TestClient, world) -> None:
    for role, node, model in (
        ("answer", "node-amd", "big"),
        ("agent", "node-amd", "big"),
        ("background", "node-laptop", "small"),
        ("check", "node-laptop", "small"),
    ):
        got = resolve(client, role)
        assert (got.node, got.model, got.fallback_from) == (node, model, None), role
        assert got.requested.startswith(f"{model}@{node}")  # (the row may name the rest, too)


def test_the_gpu_node_busy_with_a_game_moves_the_answer_and_says_why(
    client: TestClient, world: dict[str, FakeNode]
) -> None:
    amd = world["node-amd"]
    amd.state = "busy_gaming"
    amd.heartbeat()
    eventually(lambda: _is_in_state(client, "node-amd", "busy_gaming"))
    got = resolve(client, "answer")
    assert (got.node, got.model) == ("node-laptop", "big")
    assert (got.fallback_from, got.fallback_state) == ("node-amd", "busy_gaming")
    assert "can take it now" in got.reason and "the row chat of the table" in got.reason


def test_a_node_the_run_left_is_avoided_while_the_row_has_another(
    client: TestClient, world
) -> None:
    """A run that moved off a node (its answer broke off there) asks the row again without it:
    the node is free again seconds later and would else get the run back."""
    assert resolve(client, "answer").node == "node-amd"
    got = resolve(client, "answer", avoid={"node-amd"})
    assert (got.node, got.model) == ("node-laptop", "big")
    assert "node-amd" not in got.requested
    # a row with no other node gives the first one again (the run's move limit decides then)
    assert resolve(client, "answer", avoid={"node-amd", "node-laptop"}).node == "node-amd"


def test_a_person_s_pick_wins_over_every_list(client: TestClient, world) -> None:
    got = resolve(client, "answer", picked="small@node-laptop")
    assert (got.node, got.model, got.reason) == ("node-laptop", "small", "chosen by the person")
    assert resolve(client, "answer", picked="big").node is None  # a model only: any node


def put_rows(client: TestClient, **rows) -> None:
    """The baseline table (``POLICY`` turned into rows), with the given rows on top of it."""
    r = client.put(
        "/api/scheduling/applications",
        headers=AUTH,
        json={"rows": {**table_of(POLICY), **rows}},
    )
    assert r.status_code == 200, r.text


def test_nothing_ordered_is_the_hub_default_and_the_agent_asks_for_context(
    client: TestClient, world
) -> None:
    cleared = client.put("/api/scheduling/applications", headers=AUTH, json={"rows": {}})
    assert cleared.status_code == 200
    got = resolve(client, "answer")
    # no global default is set: the best model the pools offer (the largest of those loaded here)
    assert (got.model, got.node) == ("big", None) and "default" in got.reason
    assert resolve(client, "answer", fallback="big").model == "big"
    assert resolve(client, "agent").min_context == client.app.state.settings.agent_min_context
    assert resolve(client, "answer").min_context == 0


def test_when_no_node_of_the_row_can_take_it_the_caller_chooses_what_comes_back(
    client: TestClient, world
) -> None:
    put_rows(client, chat={"models": ["big"], "nodes": ["node-amd"]})
    amd = world["node-amd"]
    amd.state = "busy_gaming"
    amd.heartbeat()
    eventually(lambda: _is_in_state(client, "node-amd", "busy_gaming"))
    first = resolve(client, "answer")
    assert (first.node, first.model) == ("node-amd", "big")  # the first entry of the row
    assert "can take it now" in first.reason
    default = resolve(client, "answer", fallback="small", if_none="default")
    assert (default.node, default.model) == (None, "small")


# --- rows, and rows of an application ---------------------------------------------------------


def test_a_row_that_is_stored_again_replaces_the_one_before(client: TestClient, world) -> None:
    put_rows(client, chat={"models": ["small", "big"], "nodes": ["node-laptop", "node-amd"]})
    got = resolve(client, "answer")
    assert (got.node, got.model) == ("node-laptop", "small")
    assert "the row chat of the table" in got.reason
    assert resolve(client, "agent").node == "node-laptop"  # an agent run uses the row too
    view = client.get("/api/scheduling/applications", headers=AUTH).json()
    assert view["rows"]["chat"]["models"] == ["small", "big"]
    assert (view["preview"]["chat"]["node"], view["preview"]["chat"]["model"]) == (
        "node-laptop",
        "small",
    )
    assert view["keys"] == [
        "chat",
        "research",
        "dev",
        "admin",
        "project",
        "voice",
        "check",
        "background",
        "api",
        "embed",
    ]


def test_an_application_has_a_row_of_its_own(client: TestClient, world) -> None:
    put_rows(
        client,
        chat={"models": ["small"], "nodes": ["node-laptop"]},
        dev={"models": ["big"], "nodes": ["node-amd"]},
    )
    assert resolve(client, "answer", application="dev").node == "node-amd"
    # an application whose row was not touched keeps the baseline row
    assert resolve(client, "answer", application="research").node == "node-amd"
    assert resolve(client, "answer").node == "node-laptop"  # work of no application is the chat's


def test_auto_is_decided_by_the_speeds_measured_on_the_node(client: TestClient, world) -> None:
    _bench(client, "node-amd", "small", 80.0)
    _bench(client, "node-amd", "big", 9.0)
    put_rows(
        client,
        chat={"nodes": ["node-amd"]},  # no model named: the best one by speed
        background={"nodes": ["node-amd"]},
    )
    # an answer must be fast: only "small" is; background work may take the bigger model
    assert resolve(client, "answer").model == "small"
    assert resolve(client, "background").model == "big"


def test_a_row_can_be_changed_and_taken_away_again(client: TestClient, world) -> None:
    put_rows(client, check={"models": ["big"], "nodes": ["node-amd"]})
    assert resolve(client, "check").node == "node-amd"
    put_rows(client)  # the baseline rows again
    assert resolve(client, "check").node == "node-laptop"
    client.put("/api/scheduling/applications", headers=AUTH, json={"rows": {}})
    assert resolve(client, "check").node is None  # no row: any node that has the model


# --- the applications come from one file ------------------------------------------------------


def test_the_applications_are_one_list() -> None:
    keys = applications.keys()
    assert keys == ("chat", "research", "dev", "admin", "project")
    assert keys == memory_tags.PROGRAMS
    assert set(PROGRAM_NAMES["de"]) == set(keys) == set(PROGRAM_NAMES["en"])
    assert PROGRAM_NAMES["de"]["dev"] == "Entwicklung"
    assert PROGRAM_NAMES["en"]["dev"] == "Development"
    assert applications.get("nowhere") is None and applications.get("dev").hue == 25


def test_a_row_that_names_several_nodes_leaves_the_node_to_the_queue(
    client: TestClient, world
) -> None:
    put_rows(client, chat={"models": ["big"], "nodes": ["node-amd", "node-laptop"]})
    got = resolve(client, "answer")
    assert (got.node, got.model) == ("node-amd", "big")  # where it would start
    assert got.nodes == ("node-amd", "node-laptop")
    assert got.requested == "big@node-amd,node-laptop"  # either may take it
    put_rows(client, chat={"models": ["big"], "nodes": ["node-amd"]})
    assert resolve(client, "answer").requested == "big@node-amd"  # one machine: pinned as before


def test_the_switch_neu_prefers_the_best_rated_loaded_answer_model(
    client: TestClient, world
) -> None:
    """P2b at the resolver: with the same world, "alt" keeps the old first choice (node-amd with its
    big model); "neu" prefers the model with the better answer rating that is loaded (small on
    node-laptop), and the other pairs stay behind it."""
    from tests.test_model_selection_baseline import chat_choice

    gateway = client.app.state.gateway
    assert chat_choice(client) == ("node-amd", "big", None)
    gateway.answer_quality = {"big": 0.7, "small": 0.9}
    try:
        gateway.choice_mode = "neu"
        assert chat_choice(client) == ("node-laptop", "small", None)
        gateway.answer_quality = {}  # nothing rated: the old order again
        assert chat_choice(client) == ("node-amd", "big", None)
    finally:
        gateway.choice_mode = "alt"
        gateway.answer_quality = {}


# --- D149: handed-on work wakes the first node of its row ------------------------------------


def test_an_employee_without_a_row_of_its_own_works_on_the_project_row(
    client: TestClient, world
) -> None:
    """Live 2026-12-20: the Sheets order ran on whatever was loaded, because Sheets has no row."""
    put_rows(client, project={"models": ["big"], "nodes": ["node-amd"]})
    choice = resolve(client, "agent", application="sheets")
    assert choice.node == "node-amd" and "project" in choice.reason


def _asleep(client: TestClient, monkeypatch, name: str) -> None:
    """The gateway sees ``name`` as a sleeping node whose house model the work wants."""
    from types import SimpleNamespace

    async def sleeping(model: str, pin: str | None) -> list[Any]:
        return [SimpleNamespace(name=name)] if pin in (None, name) else []

    monkeypatch.setattr(client.app.state.gateway, "_sleeping_house_nodes", sleeping)


def test_handed_on_work_wakes_the_first_node_of_its_row(
    client: TestClient, world, monkeypatch
) -> None:
    put_rows(client, project={"models": ["big", "small"], "nodes": ["node-amd", "node-laptop"]})
    _asleep(client, monkeypatch, "node-amd")
    choice = resolve(client, "agent", application="project")
    assert choice.node == "node-amd" and choice.why == "wake_first"
    # the chat's own answer and a check of the chat never wake: they take what is awake
    assert resolve(client, "agent", application="chat").why != "wake_first"
    assert resolve(client, "answer", application="project").why != "wake_first"


def test_background_work_never_wakes_the_first_node(client: TestClient, world, monkeypatch) -> None:
    from topcoat_hub.gateway import background_work

    put_rows(client, project={"models": ["big", "small"], "nodes": ["node-amd", "node-laptop"]})
    _asleep(client, monkeypatch, "node-amd")

    @background_work
    async def timer() -> Choice:
        return await client.app.state.gateway.resolver.resolve("agent", application="project")

    assert client.portal.call(timer).why != "wake_first"


@pytest.mark.parametrize(
    ("kind", "application", "node"),
    [
        ("place", "project", "node-amd"),  # over in a moment: the run waits for its first node
        ("agent", "project", "node-laptop"),  # another run stays for minutes
        ("place", "chat", "node-laptop"),  # a person waits for the chat: no pause
    ],
)
def test_a_run_waits_for_its_first_node_only_while_it_answers_a_short_question(
    client: TestClient, world, monkeypatch, kind: str, application: str, node: str
) -> None:
    from topcoat_hub import model_resolver

    gateway = client.app.state.gateway
    row = {"models": ["big", "small"], "nodes": ["node-amd", "node-laptop"]}
    put_rows(client, project=row, chat=row)
    monkeypatch.setattr(model_resolver, "SIDE_WORK_PAUSE", 0.01)
    key = gateway._track("node-amd", "big", kind)
    looks = 0

    def has_room(candidate: Any) -> bool:
        nonlocal looks
        if candidate.name != "node-amd":
            return True
        looks += 1
        if looks == 4:  # the question is answered
            gateway._untrack(key)
        return looks >= 4

    monkeypatch.setattr(gateway, "_has_room", has_room)
    assert resolve(client, "agent", application=application).node == node


def test_a_run_waits_once_for_its_first_node_not_before_every_turn(
    client: TestClient, world, monkeypatch
) -> None:
    """The node answers one short question after the other: the run waits its span, then works on
    the next node, and its later turns do not wait again."""
    import time
    import uuid

    from topcoat_hub import model_resolver
    from topcoat_hub.job_log import set_job_context

    gateway = client.app.state.gateway
    put_rows(client, project={"models": ["big", "small"], "nodes": ["node-amd", "node-laptop"]})
    monkeypatch.setattr(model_resolver, "SIDE_WORK_PAUSE", 0.01)
    monkeypatch.setattr(model_resolver, "SIDE_WORK_SECONDS", 0.3)
    gateway._track("node-amd", "big", "place")
    monkeypatch.setattr(gateway, "_has_room", lambda c: c.name != "node-amd")

    async def turn() -> float:
        started = time.monotonic()
        got = await gateway.resolver.resolve("agent", application="project")
        assert got.node == "node-laptop"
        return time.monotonic() - started

    async def run() -> tuple[float, float]:
        set_job_context(task_id=uuid.uuid4())  # ends with this task
        return await turn(), await turn()

    first, second = client.portal.call(run)
    assert first >= 0.3 and second < 0.2


def test_where_a_run_works_decides_whether_it_waits(client: TestClient, world, monkeypatch) -> None:
    """Between two turns on its first node a run waits for a short question there; one that works
    on another node does not wait, nor does anyone for a node that is full for another reason."""
    import time
    import uuid

    from topcoat_hub import model_resolver
    from topcoat_hub.job_log import set_job_context

    gateway = client.app.state.gateway
    put_rows(client, project={"models": ["big", "small"], "nodes": ["node-amd", "node-laptop"]})
    monkeypatch.setattr(model_resolver, "SIDE_WORK_PAUSE", 0.01)
    monkeypatch.setattr(model_resolver, "SIDE_WORK_SECONDS", 0.3)
    gateway._track("node-amd", "big", "place")
    monkeypatch.setattr(gateway, "_has_room", lambda c: c.name != "node-amd")

    async def waited(node: str | None, own: bool = True) -> bool:
        task = uuid.uuid4()
        set_job_context(task_id=task)
        holder = task if own else uuid.uuid4()
        if node:
            gateway._leases[holder] = (node, "big", time.monotonic())
        started = time.monotonic()
        await gateway.resolver.resolve("agent", application="project")
        gateway._leases.pop(holder, None)
        return time.monotonic() - started >= 0.3

    assert client.portal.call(waited, None)
    assert client.portal.call(waited, "node-amd")
    assert not client.portal.call(waited, "node-laptop")
    assert not client.portal.call(waited, "node-amd", False)


def test_a_question_that_ends_during_the_look_does_not_send_the_run_away(
    client: TestClient, world, monkeypatch
) -> None:
    """The node was full when the row was looked at and free a moment later."""
    from topcoat_hub import model_resolver, node_chain

    gateway = client.app.state.gateway
    put_rows(client, project={"models": ["big", "small"], "nodes": ["node-amd", "node-laptop"]})
    monkeypatch.setattr(model_resolver, "SIDE_WORK_PAUSE", 0.01)
    key = gateway._track("node-amd", "big", "place")
    monkeypatch.setattr(
        gateway, "_has_room", lambda c: c.name != "node-amd" or key not in gateway._busy
    )
    pick = node_chain.pick

    async def ends_meanwhile(*args: Any, **kwargs: Any) -> Any:
        got = await pick(*args, **kwargs)
        if key in gateway._busy:
            gateway._untrack(key)
        return got

    monkeypatch.setattr(node_chain, "pick", ends_meanwhile)
    assert resolve(client, "agent", application="project").node == "node-amd"


def test_a_stopped_wait_ends_at_once_and_a_continued_run_waits_again(
    client: TestClient, world, monkeypatch
) -> None:
    """Two orders wait at once, each with its own span; one is stopped, the other goes on."""
    import asyncio
    import uuid

    from topcoat_hub import model_resolver
    from topcoat_hub.job_log import set_job_context

    gateway = client.app.state.gateway
    put_rows(client, project={"models": ["big", "small"], "nodes": ["node-amd", "node-laptop"]})
    monkeypatch.setattr(model_resolver, "SIDE_WORK_PAUSE", 0.01)
    key = gateway._track("node-amd", "big", "place")
    monkeypatch.setattr(
        gateway, "_has_room", lambda c: c.name != "node-amd" or key not in gateway._busy
    )
    one, two = uuid.uuid4(), uuid.uuid4()

    async def order(task: uuid.UUID) -> Choice:
        set_job_context(task_id=task)
        return await gateway.resolver.resolve("agent", application="project")

    async def both() -> str | None:
        first, second = asyncio.create_task(order(one)), asyncio.create_task(order(two))
        await asyncio.sleep(0.1)
        assert set(gateway.resolver._waits_until) >= {one, two}
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        gateway.resolver.run_ended(one)  # as the end of every run does
        assert one not in gateway.resolver._waits_until and not second.done()
        gateway._untrack(key)
        return (await asyncio.wait_for(second, 5)).node

    assert client.portal.call(both) == "node-amd"


@pytest.mark.parametrize(
    ("kind", "short"),
    [("place", True), ("digest_summary", True), ("waking", False), ("block", False),
     ("incognito", False), ("agent", False), ("load", False)],
)  # fmt: skip
def test_only_the_hubs_short_questions_are_side_work(
    client: TestClient, world, kind: str, short: bool
) -> None:
    gateway = client.app.state.gateway
    assert not gateway.only_side_work("node-amd")  # it does nothing
    gateway._track("node-amd", "big", kind)
    assert gateway.only_side_work("node-amd") is short
    gateway._track("node-amd", "big", "chat")
    assert not gateway.only_side_work("node-amd")
