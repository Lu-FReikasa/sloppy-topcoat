"""Judge for case DF5 (/continue right after a cut-off run ends answers 409)."""

import asyncio
import threading
from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import AUTH
from tests.fakenode import eventually
from tests.test_agent import BLOCK, _assert, finish, start, task, tool, use, vm, wait_for  # noqa: F401


def hold_after_each_run(client: TestClient, monkeypatch) -> tuple[threading.Event, threading.Event]:  # type: ignore[no-untyped-def]
    """Hold every run between writing the task's end and leaving the service."""
    held, release = threading.Event(), threading.Event()
    loop = client.app.state.agents.loop
    run = loop.run

    async def run_then_hold(*args: Any) -> None:
        await run(*args)
        held.set()
        while not release.is_set():  # noqa: ASYNC110
            await asyncio.sleep(0.01)

    monkeypatch.setattr(loop, "run", run_then_hold)
    return held, release


def test_continue_right_after_a_cut_off_run_ends(client: TestClient, vm, monkeypatch) -> None:  # noqa: F811
    held, release = hold_after_each_run(client, monkeypatch)
    use(client, tool("vm-docker", "docker.ps"), finish("Cut short."), max_tool_calls=1)
    tid = start(client).json()["id"]
    assert held.wait(10)
    t = task(client, tid)
    assert t["status"] == "done" and t["stop_reason"] == "max_tool_calls"

    use(client, finish("Continued."))
    threading.Timer(0.3, release.set).start()  # the run leaves while /continue is in flight
    r = client.post(f"/api/agent/tasks/{tid}/continue", headers=AUTH)
    assert r.status_code == 200, r.text
    eventually(lambda: _assert(task(client, tid)["summary"] == "Continued."))
    assert task(client, tid)["runs"] == 2


def test_a_task_that_is_still_running_cannot_continue(client: TestClient, vm) -> None:  # noqa: F811
    model = use(client, BLOCK)
    tid = start(client).json()["id"]
    eventually(lambda: _assert(len(model.calls) == 1))
    r = client.post(f"/api/agent/tasks/{tid}/continue", headers=AUTH)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_resumable"
    model.released.set()
    wait_for(client, tid, "done")
