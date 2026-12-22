"""#831: what each node is doing now, beside the hub's own requests — a benchmark, a download, a
transfer from the node's events, the calls of a tools node — and the cancel of a benchmark."""

import asyncio
import threading
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.fakenode import eventually
from tests.test_tools import PS_OUTPUT, run, tools_node
from topcoat_hub.node_work import NodeWorkTracker
from topcoat_hub.service import NodeService

T0 = datetime(2026, 12, 8, 20, 0, tzinfo=UTC)
NODE = uuid.uuid4()
GB = 1024**3


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def started(tracker: NodeWorkTracker, bid: str = "b1", when: float = 0) -> None:
    tracker.observe(
        NODE, "benchmark_started", {"benchmark_id": bid, "models": ["m1", "m2"]}, at(when)
    )


# --- the tracker ----------------------------------------------------------------------------


def test_a_benchmark_shows_its_model_pass_and_progress_until_it_ends() -> None:
    t = NodeWorkTracker()
    started(t)
    t.observe(
        NODE,
        "benchmark_progress",
        {"benchmark_id": "b1", "model": "m2", "backend": "cpu", "threads": 6, "run": 3, "runs": 5},
        at(60),
    )
    t.observe(NODE, "benchmark_result", {"benchmark_id": "b1"}, at(70))
    t.observe(NODE, "benchmark_error", {"benchmark_id": "b1"}, at(80))
    [b] = t.work(NODE, at(90))
    assert b["kind"] == "benchmark" and b["seconds"] == 90 and b["models"] == ["m1", "m2"]
    assert (b["model"], b["backend"], b["threads"], b["run"], b["runs"]) == ("m2", "cpu", 6, 3, 5)
    assert (b["results"], b["failures"]) == (1, 1)
    t.observe(NODE, "benchmark_finished", {"benchmark_id": "b1", "ok": True}, at(100))
    assert t.work(NODE, at(101)) == []


def test_a_benchmark_without_an_end_for_hours_was_lost() -> None:
    t = NodeWorkTracker()
    started(t)
    assert t.work(NODE, at(2 * 3600))
    assert t.work(NODE, at(3 * 3600)) == []  # the node restarted during it: no finish comes


def test_an_older_event_never_brings_back_what_ended() -> None:
    # the seed after a restart can come after a live event: the finish wins over its start
    t = NodeWorkTracker()
    t.observe(NODE, "benchmark_finished", {"benchmark_id": "b1", "ok": False}, at(100))
    t.seed(NODE, [("benchmark_started", {"benchmark_id": "b1", "models": ["m1"]}, at(0))])
    assert t.work(NODE, at(101)) == []
    # a download's newer "done" is not undone by an older "running"
    t.observe(NODE, "download_progress", {"model": "m", "status": "done"}, at(50))
    t.observe(NODE, "download_progress", {"model": "m", "status": "running"}, at(40))
    assert t.work(NODE, at(51)) == []


def test_a_new_benchmark_replaces_one_whose_end_was_lost() -> None:
    t = NodeWorkTracker()
    started(t, "old")
    started(t, "new", when=600)
    started(t, "old", when=0)  # a replay of the older start changes nothing
    [b] = t.work(NODE, at(700))
    assert b["benchmark_id"] == "new" and b["seconds"] == 100


async def test_two_overview_reads_at_once_seed_a_node_only_once() -> None:
    # review of PR #837: the overview is read by a poll, a live reload and other tabs at the same
    # time; both reads used to pass `seeded()` before either seeded, so every stored result of the
    # running benchmark was counted twice. A failed read leaves the node for a later one.
    stored = [
        ("benchmark_started", {"benchmark_id": "b1", "models": ["m1"]}, at(0)),
        ("benchmark_result", {"benchmark_id": "b1"}, at(10)),
    ]
    gate = asyncio.Event()
    reads = 0

    class Db:
        async def execute(self, _query: Any) -> Any:
            nonlocal reads
            reads += 1
            await gate.wait()
            return SimpleNamespace(all=lambda: stored)

    svc = SimpleNamespace(work=NodeWorkTracker())
    both = asyncio.gather(
        NodeService.seed_work(svc, Db(), [NODE]),  # type: ignore[arg-type]
        NodeService.seed_work(svc, Db(), [NODE]),  # type: ignore[arg-type]
    )
    await asyncio.sleep(0)
    gate.set()
    await both
    assert reads == 1
    [b] = svc.work.work(NODE, at(20))
    assert b["results"] == 1

    class Broken:
        async def execute(self, _query: Any) -> Any:
            raise RuntimeError("database gone")

    other = uuid.uuid4()
    svc2 = SimpleNamespace(work=NodeWorkTracker())
    with pytest.raises(RuntimeError):
        await NodeService.seed_work(svc2, Broken(), [other])  # type: ignore[arg-type]
    assert not svc2.work.seeded(other)


def test_downloads_and_transfers_show_their_share_while_they_report() -> None:
    t = NodeWorkTracker()
    t.observe(
        NODE,
        "download_progress",
        {
            "model": "qwen",
            "status": "running",
            "downloaded_bytes": 2 * GB,
            "total_bytes": 8 * GB,
            "bytes_per_second": 1000,
        },
        at(0),
    )
    t.observe(
        NODE,
        "download_progress",
        {"model": "voice", "kind": "tts", "status": "running", "downloaded_bytes": 1},
        at(5),
    )
    t.observe(
        NODE,
        "transfer_progress",
        {
            "transfer_id": "t1",
            "role": "send",
            "status": "running",
            "transferred_bytes": GB,
            "total_bytes": 4 * GB,
        },
        at(10),
    )
    work = t.work(NODE, at(20), {"t1": "gemma"})
    by = {(w["kind"], w.get("model")): w for w in work}
    qwen = by[("download", "qwen")]
    assert qwen["percent"] == 25 and qwen["download_kind"] == "model"
    assert qwen["bytes_per_second"] == 1000 and qwen["seconds"] == 20
    assert by[("download", "voice")]["percent"] is None  # no total: no share
    assert by[("download", "voice")]["download_kind"] == "tts"
    tr = by[("transfer", "gemma")]
    assert tr["percent"] == 25 and tr["role"] == "send"
    # silence for minutes: the node lost them (no event says so)
    assert t.work(NODE, at(20 + 600)) == []
    t.observe(NODE, "download_progress", {"model": "qwen", "status": "cancelled"}, at(30))
    assert ("download", "qwen") not in {(w["kind"], w.get("model")) for w in t.work(NODE, at(31))}


def test_malformed_events_are_ignored() -> None:
    t = NodeWorkTracker()
    for kind, data in [
        ("benchmark_started", {}),
        ("benchmark_progress", {"benchmark_id": "x", "run": "three"}),
        ("download_progress", {"status": "running"}),
        ("transfer_progress", {"status": "running"}),
    ]:
        t.observe(NODE, kind, data, at(0))
    assert t.work(NODE, at(1)) == []


# --- the overview --------------------------------------------------------------------------


def _node(client: TestClient, name: str) -> dict[str, Any]:
    body = client.get("/api/activity", headers=AUTH).json()
    return next(n for n in body["nodes"] if n["name"] == name)


def _event(client: TestClient, node_id: str, kind: str, data: dict[str, Any]) -> None:
    client.portal.call(client.app.state.nodes.record_event, uuid.UUID(node_id), kind, data)


def test_the_overview_shows_a_benchmark_and_a_download_and_survives_a_restart(
    client: TestClient, connect
) -> None:
    node_id, _ = tools_node(client, connect, "node-amd")
    _event(client, node_id, "benchmark_started", {"benchmark_id": "b1", "models": ["m1"]})
    _event(
        client,
        node_id,
        "benchmark_progress",
        {"benchmark_id": "b1", "model": "m1", "backend": "vulkan", "run": 1, "runs": 2},
    )
    _event(
        client,
        node_id,
        "download_progress",
        {"model": "qwen", "status": "running", "downloaded_bytes": GB, "total_bytes": 2 * GB},
    )
    kinds = {w["kind"]: w for w in _node(client, "node-amd")["node_work"]}
    assert kinds["benchmark"]["model"] == "m1" and kinds["benchmark"]["runs"] == 2
    assert kinds["download"]["percent"] == 50
    # a hub restart forgets the live state: the overview reads it back from the stored events
    client.app.state.nodes.work = NodeWorkTracker()
    assert {w["kind"] for w in _node(client, "node-amd")["node_work"]} == {"benchmark", "download"}
    _event(client, node_id, "benchmark_finished", {"benchmark_id": "b1", "ok": True})
    assert [w["kind"] for w in _node(client, "node-amd")["node_work"]] == ["download"]


def test_a_tools_node_shows_its_last_calls_and_is_not_a_compute_node(
    client: TestClient, connect
) -> None:
    node_id, _ = tools_node(client, connect, "vm-docker")
    assert run(client, node_id, "docker.ps").status_code == 200
    node = _node(client, "vm-docker")
    assert node["compute"] is False and node["tool_calls_running"] == []
    [call] = node["tool_calls"]
    assert call["capability"] == "docker.ps" and call["ok"] is True and call["via"] == "gui"
    assert "input" not in call and "output_excerpt" not in call


def test_a_call_waiting_for_its_node_shows_as_running(client: TestClient, connect) -> None:
    node_id, node = tools_node(client, connect, "vm-docker")

    # the node answers only once the overview was seen: a fixed second was over before the first
    # overview came back on a busy CI runner (ledger #586)
    answer = threading.Event()

    def held(_input: dict[str, Any]) -> Any:
        answer.wait(20)
        return PS_OUTPUT

    node.capability_answers["docker.ps"] = held

    done = threading.Event()

    def call() -> None:
        run(client, node_id, "docker.ps")
        done.set()

    threading.Thread(target=call, daemon=True).start()

    def seen() -> None:
        running = _node(client, "vm-docker")["tool_calls_running"]
        assert [r["capability"] for r in running] == ["docker.ps"]

    try:
        eventually(seen)
    finally:
        answer.set()
    assert done.wait(10)
    assert _node(client, "vm-docker")["tool_calls_running"] == []


def test_benchmark_cancel_is_a_default_action_of_a_node_that_benchmarks() -> None:
    from topcoat_hub.protocol import DEFAULT_ACTIONS

    assert "node.benchmark_cancel" in DEFAULT_ACTIONS and "node.benchmark" in DEFAULT_ACTIONS
