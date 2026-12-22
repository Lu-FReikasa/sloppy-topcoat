"""A running agent run leases its model on its node (A2-06, R2 step 1): between two of its turns
the model is not unloaded for another load, the run's next request prefers that node (A2-04), and
the lease ends with the run or lapses. Fakes only; UNVERIFIED on real hardware."""

import time
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from topcoat_hub.gateway import Gateway, GatewayError
from topcoat_hub.job_log import set_job_context

NODE = uuid.uuid4()


def gateway(lease_seconds: float = 1800) -> tuple[Gateway, list[str]]:
    gw = Gateway.__new__(Gateway)
    unloaded: list[str] = []

    async def nodes(all_models: bool = False) -> list[Any]:
        return [
            SimpleNamespace(
                id=NODE,
                models={"coder": True},
                loading=set(),
                seen_at=None,
                memory_free_mb=None,
                sizes_mb={},
                ram_free_mb=None,
            )
        ]

    async def dispatch(node_id: uuid.UUID, action: str, args: dict[str, Any], _limit: float):
        unloaded.append(args["model"])
        return {"ok": True}

    gw._nodes = nodes  # type: ignore[method-assign]
    gw._policy = SimpleNamespace(max_loaded={"node-amd": 1})
    gw.settings = SimpleNamespace(
        gateway_keep_loaded_seconds=0, gateway_retry_after_seconds=30,
        gateway_load_timeout_seconds=5, gateway_lease_seconds=lease_seconds,
    )  # fmt: skip
    gw.sessions = SimpleNamespace(dispatch=dispatch)
    gw._busy, gw._busy_seq, gw._last_used, gw._leases, gw._load_done = {}, 0, {}, {}, {}
    gw._loads, gw._room_left, gw._placed = {}, {}, {}
    return gw, unloaded


CAND = SimpleNamespace(node_id=NODE, name="node-amd")


def one_turn(gw: Gateway, task: uuid.UUID) -> None:
    """A request of the run on node-amd ends (what Gateway._start's bookkeeping does)."""
    set_job_context(task_id=task)
    gw._untrack(gw._track("node-amd", "coder", "agent"))


@pytest.mark.asyncio
async def test_a_running_runs_model_is_not_unloaded_between_its_turns() -> None:
    gw, unloaded = gateway()
    run = uuid.uuid4()
    one_turn(gw, run)
    set_job_context(task_id=None)
    with pytest.raises(GatewayError) as refused:  # another load waits: the run holds the place
        await gw._make_room(CAND, "other")  # type: ignore[arg-type]
    assert refused.value.code == "node_holds_other_model" and unloaded == []
    gw.release_lease(run)  # the run ended
    await gw._make_room(CAND, "other")  # type: ignore[arg-type]
    assert unloaded == ["coder"]


@pytest.mark.asyncio
async def test_a_lease_lapses_when_the_run_is_lost() -> None:
    gw, unloaded = gateway(lease_seconds=60)
    run = uuid.uuid4()
    one_turn(gw, run)
    gw._leases[run] = ("node-amd", "coder", time.monotonic() - 61)
    set_job_context(task_id=None)
    await gw._make_room(CAND, "other")  # type: ignore[arg-type]
    assert unloaded == ["coder"] and gw._leases == {}


def test_the_run_prefers_the_node_it_works_on() -> None:
    gw, _ = gateway()
    run = uuid.uuid4()
    one_turn(gw, run)
    set_job_context(task_id=run)
    assert gw.lease_node("coder") == "node-amd"
    assert gw.lease_node("other") is None
    set_job_context(task_id=uuid.uuid4())  # another run has no lease
    assert gw.lease_node("coder") is None


def test_a_side_request_inside_the_run_keeps_the_lease_on_its_model() -> None:
    """A tool of the run searching the wiki embeds through the gateway with the run's task id:
    that request must not replace the lease of the run's model."""
    gw, _ = gateway()
    run = uuid.uuid4()
    one_turn(gw, run)
    gw._untrack(gw._track("node-nvidia", "embedder", "embedding"))
    gw._untrack(gw._track("node-nvidia", "helper", "memory"))
    gw._untrack(gw._track("node-nvidia", "summary", "block"))
    assert gw.lease_node("coder") == "node-amd"
    set_job_context(task_id=None)  # as another request sees it
    assert gw.leased("node-amd", "coder") and not gw.leased("node-nvidia", "embedder")


def test_a_released_lease_does_not_come_back_from_work_spawned_in_the_run() -> None:
    """A place freed inside a run kicks the batches (main.py free_listeners); the block program
    started there inherits the run's job context. Its steps must not lease under that run."""
    gw, _ = gateway()
    run = uuid.uuid4()
    one_turn(gw, run)
    gw.release_lease(run)
    gw._untrack(gw._track("node-amd", "coder", "block"))  # still task_id=run in the context
    assert gw._leases == {}


@pytest.mark.asyncio
async def test_a_run_may_let_its_own_model_go_for_another_it_needs() -> None:
    gw, unloaded = gateway()
    run = uuid.uuid4()
    one_turn(gw, run)  # the context stays the run's
    await gw._make_room(CAND, "other")  # type: ignore[arg-type]
    assert unloaded == ["coder"]


@pytest.mark.asyncio
async def test_the_agent_service_releases_the_lease_when_its_run_ends() -> None:
    """The run's end reaches the gateway: AgentService knew no ``gateway`` before (an
    AttributeError in ``_run``'s ``finally``), so a lease only ever lapsed."""
    from topcoat_hub.agent_service import AgentService, GatewayModel
    from topcoat_hub.config import Settings

    gw, unloaded = gateway()
    run = uuid.uuid4()
    one_turn(gw, run)
    set_job_context(task_id=None)
    model = GatewayModel.__new__(GatewayModel)
    model.gateway = gw
    svc = AgentService(None, model, None, lambda *_a: None, Settings())  # type: ignore[arg-type]

    async def no(*_a: Any) -> bool:
        return False

    async def loop_run(*_a: Any) -> None:
        return None

    svc._is_coordinator = no  # type: ignore[method-assign]
    svc._is_origin = no  # type: ignore[method-assign]
    svc.loop = SimpleNamespace(run=loop_run)  # type: ignore[assignment]
    await svc._run(run, uuid.uuid4())
    assert run not in gw._leases
    await gw._make_room(CAND, "other")  # type: ignore[arg-type]
    assert unloaded == ["coder"]


@pytest.mark.asyncio
async def test_a_block_runs_work_model_is_not_unloaded_between_its_steps() -> None:
    # live 2026-12-16: a 9B reader evicted the plan model of the same run on node-nvidia, and the
    # plan step waited half an hour for room
    gw, unloaded = gateway()
    run = uuid.uuid4()
    set_job_context(task_id=None)
    gw.hold(run, "node-amd", "coder")
    with pytest.raises(GatewayError) as refused:
        await gw._make_room(CAND, "other")  # type: ignore[arg-type]
    assert refused.value.code == "node_holds_other_model" and unloaded == []
    gw.release_hold(run)  # the run ended
    await gw._make_room(CAND, "other")  # type: ignore[arg-type]
    assert unloaded == ["coder"]


@pytest.mark.asyncio
async def test_a_hold_lapses_when_the_run_is_lost() -> None:
    gw, unloaded = gateway(lease_seconds=60)
    run = uuid.uuid4()
    gw.hold(run, "node-amd", "coder")
    gw._holds[run][("node-amd", "coder")] = time.monotonic() - 61
    set_job_context(task_id=None)
    await gw._make_room(CAND, "other")  # type: ignore[arg-type]
    assert unloaded == ["coder"] and gw._holds == {}
