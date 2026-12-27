"""Heavy work may fill the card (D135): an agent run of a heavy kind asks the node for a fill load,
everyday work gets the floor, an everyday load is reloaded big for heavy work only once the node
answers nobody else, and a node from before D135 is asked by the floor alone."""

import asyncio
from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.fakenode import FakeNode, eventually, online_node
from tests.test_agent import vm  # noqa: F401 - the tool node fixture
from topcoat_hub import context_fill
from topcoat_hub.gateway import Gateway, set_context_need, work

CHAT: dict[str, Any] = {"messages": [{"role": "user", "content": "Hallo"}]}


def _lists(client: TestClient, model: str) -> None:
    assert model in {m["id"] for m in client.get("/v1/models", headers=AUTH).json()["data"]}


def ask(
    client: TestClient,
    model: str,
    min_context: int = 0,
    need: tuple[int, bool] | None = None,
    label: str = "",
) -> str:
    """One request, from inside a run that set ``need`` (floor, fill) when given."""
    gateway: Gateway = client.app.state.gateway
    eventually(lambda: _lists(client, model))

    async def go() -> str:
        if need is not None:
            set_context_need(*need)  # this task only, as an agent run does
        with work(label) if label else _nothing():
            up = await gateway.forward(
                model, "POST", "/v1/chat/completions", CHAT, min_context=min_context
            )
        try:
            return up.node
        finally:
            up.close()

    return client.portal.call(go)


class _nothing:
    def __enter__(self) -> None:
        return None

    def __exit__(self, *exc: object) -> None:
        return None


def view_of(client: TestClient, node: FakeNode) -> Any:
    views = client.portal.call(client.app.state.gateway._nodes)
    return next(v for v in views if str(v.id) == node.node_id)


def test_heavy_work_asks_for_a_fill_load_with_its_own_floor(client: TestClient, connect) -> None:
    node = online_node(client, connect, "node-a")
    # a research run: its floor (24576) is larger than the agent's (16384) the call names
    assert ask(client, "small", min_context=16384, need=(24576, True)) == "node-a"
    assert node.load_args == [{"model": "small", "min_context_length": 24576, "fill": True}]
    eventually(lambda: _assert(view_of(client, node).fills == {"small"}))
    assert view_of(client, node).contexts["small"] == node.fill_context


def _assert(ok: bool) -> None:
    assert ok


def test_everyday_work_gets_its_floor(client: TestClient, connect) -> None:
    node = online_node(client, connect, "node-a")
    assert ask(client, "small", min_context=16384) == "node-a"  # a chat with tools: no run
    assert node.load_args == [{"model": "small", "min_context_length": 16384}]
    # a run that is not heavy (a chat check) keeps the floor too
    assert ask(client, "big", min_context=16384, need=(16384, False)) == "node-a"
    assert node.load_args[-1] == {"model": "big", "min_context_length": 16384}


def test_a_chore_inside_a_heavy_run_keeps_its_everyday_load(client: TestClient, connect) -> None:
    node = online_node(client, connect, "node-a")
    # a request that names no floor (an embedding, a title) and a chore with one
    assert ask(client, "small", need=(24576, True)) == "node-a"
    assert ask(client, "big", min_context=16384, need=(24576, True), label="precheck") == "node-a"
    assert node.load_args == [
        {"model": "small"},
        {"model": "big", "min_context_length": 24576},
    ]


def test_an_everyday_load_is_reloaded_big_for_heavy_work(client: TestClient, connect) -> None:
    node = online_node(client, connect, "node-a", loaded=["small"], context_length=16384)
    assert ask(client, "small", min_context=16384, need=(16384, True)) == "node-a"
    assert node.unloaded == ["small"]
    assert node.load_args[-1] == {"model": "small", "min_context_length": 16384, "fill": True}
    eventually(lambda: _assert("small" in view_of(client, node).fills))
    # filled now: the next heavy request and a chat use it as it is
    assert ask(client, "small", min_context=16384, need=(16384, True)) == "node-a"
    assert ask(client, "small", min_context=16384) == "node-a"
    assert node.unloaded == ["small"]


def test_the_fill_reload_waits_for_a_running_request(client: TestClient, connect) -> None:
    node = online_node(client, connect, "node-a", loaded=["small"], context_length=16384)
    gateway: Gateway = client.app.state.gateway
    gateway.settings.gateway_fill_wait_seconds = 10.0
    eventually(lambda: _lists(client, "small"))

    async def go() -> list[str]:
        order: list[str] = []
        key = gateway._track("node-a", "small")  # somebody is being answered

        async def finish_answer() -> None:
            await asyncio.sleep(0.6)
            order.append("answered")
            gateway._untrack(key)

        async def heavy() -> None:
            set_context_need(16384, True)
            up = await gateway.forward(
                "small", "POST", "/v1/chat/completions", CHAT, min_context=16384
            )
            up.close()
            order.append(f"unloaded {node.unloaded}")

        await asyncio.gather(finish_answer(), heavy())
        return order

    order = client.portal.call(go)
    # the reload came after the running answer, not under it
    assert order == ["answered", "unloaded ['small']"]
    assert node.load_args[-1].get("fill") is True


def test_the_fill_reload_gives_up_on_a_node_that_stays_busy(client: TestClient, connect) -> None:
    node = online_node(client, connect, "node-a", loaded=["small"], context_length=16384)
    gateway: Gateway = client.app.state.gateway
    gateway.settings.gateway_fill_wait_seconds = 0.6
    eventually(lambda: _lists(client, "small"))

    async def go() -> str:
        key = gateway._track("node-a", "small")
        try:
            set_context_need(16384, True)
            up = await gateway.forward(
                "small", "POST", "/v1/chat/completions", CHAT, min_context=16384
            )
            try:
                return up.node
            finally:
                up.close()
        finally:
            gateway._untrack(key)

    # the work runs on the everyday load as it is
    assert client.portal.call(go) == "node-a"
    assert node.unloaded == [] and node.load_args == []


def test_after_a_give_up_the_next_turns_do_not_wait_again(client: TestClient, connect) -> None:
    # the turns of a run on a busy node must not each wait the whole bound for the reload
    node = online_node(client, connect, "node-a", loaded=["small"], context_length=16384)
    gateway: Gateway = client.app.state.gateway
    gateway.settings.gateway_fill_wait_seconds = 0.6
    eventually(lambda: _lists(client, "small"))

    async def turn() -> None:
        set_context_need(16384, True)
        up = await gateway.forward("small", "POST", "/v1/chat/completions", CHAT, min_context=16384)
        up.close()

    async def go() -> None:
        key = gateway._track("node-a", "small")
        try:
            await turn()  # waits the bound and gives up
            # from here on a turn that waits for the busy node would not come back: how long a
            # turn takes says nothing on a slow runner, the timeout only ends a hanging test
            gateway.settings.gateway_fill_wait_seconds = 3600.0
            async with asyncio.timeout(60):
                await turn()
            assert node.unloaded == []  # the node is still busy: used as it is
        finally:
            gateway._untrack(key)
        async with asyncio.timeout(60):
            await turn()  # idle now: reloaded at once

    client.portal.call(go)
    assert node.unloaded == ["small"]
    assert node.load_args[-1] == {"model": "small", "min_context_length": 16384, "fill": True}


def test_a_node_from_before_d135_is_asked_by_the_floor_alone(client: TestClient, connect) -> None:
    node = online_node(client, connect, "node-a")
    node.no_fill = True
    assert ask(client, "small", min_context=16384, need=(16384, True)) == "node-a"
    assert node.load_args == [
        {"model": "small", "min_context_length": 16384, "fill": True},
        {"model": "small", "min_context_length": 16384},
    ]
    gateway: Gateway = client.app.state.gateway
    assert len(gateway._no_fill_nodes) == 1 and not gateway._legacy_nodes
    # remembered: no fill asked again, and its everyday loads are never reloaded for heavy work
    assert ask(client, "big", min_context=16384, need=(16384, True)) == "node-a"
    assert node.load_args[-1] == {"model": "big", "min_context_length": 16384}
    assert ask(client, "small", min_context=16384, need=(16384, True)) == "node-a"
    assert node.unloaded == []


def test_which_runs_are_heavy() -> None:
    w = context_fill.wants_fill
    assert w("tasks", None) and w("tasks", "project") and w("block", "chat")
    assert w("report", "research") and w("child", None) and w("batch", "project")
    # a chat answer stays small, also for research and Development (D135, decided 2026-12-04)
    assert not w("chat", "research") and not w("chat", "dev")
    assert not w("chat", None) and not w("chat", "chat") and not w("planner", "project")
    assert not w("review", "research") and not w("care", None)
    assert not w("tasks", "admin")  # quick admin answers stay small
    assert not w("tasks", None, enabled=False)


def test_a_task_run_asks_its_loads_to_fill_the_card(client: TestClient, vm) -> None:  # noqa: F811
    from tests.test_agent import finish, start, use, wait_for
    from topcoat_hub.gateway import context_need

    seen: list[Any] = []

    def reply(_messages: Any) -> Any:
        seen.append(context_need())  # what the run's model calls carry to the gateway
        return finish("Done.")

    use(client, reply)
    wait_for(client, start(client).json()["id"], "done")
    floor = client.app.state.agents.loop.limits.min_context
    assert seen and seen[0].fill and seen[0].min_context == floor


def test_a_research_run_asks_with_its_own_larger_floor(client: TestClient, vm) -> None:  # noqa: F811
    from tests.test_agent import finish, start, use, wait_for
    from topcoat_hub.gateway import context_need

    seen: list[Any] = []

    def reply(_messages: Any) -> Any:
        seen.append(context_need())
        return finish("Done.")

    use(client, reply)
    wait_for(client, start(client, application="research").json()["id"], "done")
    want = client.app.state.settings.research_min_context
    assert seen and seen[0].fill and seen[0].min_context == want
