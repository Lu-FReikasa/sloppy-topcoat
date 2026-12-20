"""The agent's loop limits: reads of one file are counted whatever the range, and the agent's own
model calls carry the thinking switch of the model family (same table as the chat)."""

import asyncio
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.test_agent import finish, start, tool, use, vm, wait_for  # noqa: F401
from topcoat_hub import agent_loop
from topcoat_hub.agent_loop import ModelFailure, file_read_key
from topcoat_hub.agent_service import GatewayModel
from topcoat_hub.gateway import GatewayError
from topcoat_hub.live_settings import BY_KEY

# --- which calls read "the same file" -------------------------------------------------------


def test_a_workshop_read_is_keyed_by_file_not_by_range() -> None:
    a = file_read_key("dev", "repo.read", {"repo": "app", "path": "a.py", "start_line": 1})
    b = file_read_key("dev", "repo.read", {"repo": "app", "path": "a.py", "start_line": 400})
    other = file_read_key("dev", "repo.read", {"repo": "app", "path": "b.py"})
    assert a is not None and a == b and a != other


def test_a_github_file_read_is_keyed_by_file_and_ref_not_by_range_or_find() -> None:
    base = {"what": "file", "repo": "app", "path": "docs/x.md"}
    a = file_read_key("github", "github.read", {**base, "start_line": 1, "end_line": 50})
    b = file_read_key("github", "github.read", {**base, "find": "needle"})
    on_branch = file_read_key("github", "github.read", {**base, "ref": "dev"})
    assert a is not None and a == b and a != on_branch


def test_calls_that_read_no_single_file_have_no_key() -> None:
    assert file_read_key("github", "github.read", {"what": "prs"}) is None
    assert file_read_key("github", "github.read", {"what": "file", "path": ""}) is None
    assert file_read_key("dev", "repo.list", {"repo": "app", "path": "a.py"}) is None
    assert file_read_key("dev", "repo.read", {"repo": "app"}) is None


# --- the budget in a real run ---------------------------------------------------------------


def test_a_file_read_again_and_again_with_other_ranges_is_refused_after_the_budget(
    client: TestClient,
    vm,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The fake tool node has no workshop; docker.logs of one container stands in for "one file"."""
    _, node = vm
    real = agent_loop.file_read_key

    def key(node_name: str, capability: str, call_input: dict[str, Any]) -> str | None:
        if capability == "docker.logs":
            return f"{node_name}/{call_input.get('container')}"
        return real(node_name, capability, call_input)

    monkeypatch.setattr(agent_loop, "file_read_key", key)
    model = use(
        client,
        tool("vm-docker", "docker.logs", container="web", lines=1),
        tool("vm-docker", "docker.logs", container="web", lines=2),
        tool("vm-docker", "docker.logs", container="web", lines=3),
        finish("Enough."),
        max_file_reads=2,
    )
    wait_for(client, start(client).json()["id"], "done")
    assert len(node.capability_calls) == 2
    refused = model.calls[3][-1]["content"]
    assert "You already read this file 2 times" in refused and "[E1]" in refused


# --- the thinking switch of the agent's own model calls -------------------------------------


class _Capture:
    def __init__(self) -> None:
        self.payloads: list[dict[str, Any]] = []

    async def route(self, model: str) -> Any:
        raise GatewayError(503, "model_unavailable", "the stub knows no routes")

    async def call(self, model: str, path: str, payload: dict[str, Any], **_: Any) -> Any:
        self.payloads.append(payload)
        return {"choices": [{"message": {"content": '{"action":"finish"}'}}], "usage": {}}


def _complete(model_name: str, **settings: Any) -> dict[str, Any]:
    base = {
        "agent_tool_mode": "auto",
        "default_chat_model": "m",
        "agent_min_context": 0,
        "agent_stream": False,
    }
    s = type("S", (), {**base, **settings})()
    gw = _Capture()
    model = GatewayModel(gw, None, s)  # type: ignore[arg-type]
    asyncio.run(model.complete([{"role": "user", "content": "x"}], model_name, 50))
    return gw.payloads[0]


THINKING_OFF = {"gemma": {"fast": {"chat_template_kwargs": {"enable_thinking": False}}}}


def test_the_agent_turns_thinking_off_where_the_effort_table_says_so() -> None:
    payload = _complete("gemma-4-12B@node-amd", chat_effort=THINKING_OFF, agent_effort="fast")
    assert payload["chat_template_kwargs"] == {"enable_thinking": False}


def test_a_level_without_an_entry_and_a_model_without_a_family_send_nothing() -> None:
    off = _complete("gemma-4-12B@node-amd", chat_effort=THINKING_OFF, agent_effort="thorough")
    other = _complete("gpt-oss-20b@node-amd", chat_effort=THINKING_OFF, agent_effort="fast")
    assert "chat_template_kwargs" not in off and "chat_template_kwargs" not in other


def test_the_agent_level_is_a_live_setting_with_the_three_levels() -> None:
    param = BY_KEY["agent_effort"]
    assert param.kind == "enum" and param.choices == ("fast", "balanced", "thorough")


# --- #570: a fixed seed for a measurement run ----------------------------------------------


def test_a_measurement_seed_goes_with_the_agents_model_calls_and_none_by_default() -> None:
    assert _complete("qwen3-8b@node-amd", measure_seed=4242)["seed"] == 4242
    assert "seed" not in _complete("qwen3-8b@node-amd", measure_seed=0)
    assert "seed" not in _complete("qwen3-8b@node-amd")  # settings without the field


def test_the_measurement_seed_is_a_live_setting_off_by_default() -> None:
    from topcoat_hub.config import Settings

    param = BY_KEY["measure_seed"]
    assert param.kind == "int" and param.low == 0
    assert Settings.model_fields["measure_seed"].default == 0


# --- reads that move on into the unread part of a long file ---------------------------------


def test_first_unread_skips_every_shown_range() -> None:
    shown = [(1, 100), (101, 180), (300, 400)]
    assert agent_loop.first_unread(shown, 1) == 181
    assert agent_loop.first_unread(shown, 350) == 401
    assert agent_loop.first_unread(shown, 200) == 200
    assert agent_loop.unread_parts(shown, 500) == [(181, 299), (401, 500)]
    assert agent_loop.unread_parts([(1, 500)], 500) == []


def test_a_read_is_new_only_where_it_asks_for_lines_not_shown_yet() -> None:
    new = agent_loop.reads_unread_lines
    shown = [(1, 250)]
    assert new({"start_line": 1000}, shown, 2796)
    assert new({"start_line": 200}, shown, 2796)  # starts in a shown part, goes on past it
    assert not new({"start_line": 200, "end_line": 240}, shown, 2796)
    assert not new({}, [(1, 2796)], 2796)
    assert not new({"start_line": 1000}, shown, None)  # no line numbers: the count alone decides
    assert not new({"start_line": "x"}, shown, 2796)
    assert not new({"start_line": True}, shown, 2796)
    # the window starts at start_line: creeping the start a line at a time shows nothing new
    windows = [(1, 250), (251, 500), (501, 750), (751, 1000)]
    assert not new({"start_line": 2}, windows, 2796)
    assert not new({"start_line": 600, "end_line": 2796}, windows, 2796)
    assert new({"start_line": 900}, windows, 2796)  # its window reaches past line 1000
    assert new({"start_line": 1001}, windows, 2796)


def _file(call_input: dict[str, Any], total: int = 1000) -> dict[str, Any]:
    start = call_input.get("start_line", 1)
    end = min(call_input.get("end_line", start + 399), total)
    lines = [f"line {i:04d} " + "x" * 80 for i in range(start, end + 1)]
    return {
        "repo": "app",
        "path": "a.py",
        "start_line": start,
        "end_line": end,
        "total_lines": total,
        "text": "\n".join(lines),
    }


def test_a_long_file_can_be_read_on_past_the_budget_but_not_read_again(
    client: TestClient, connect, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Live 2026-12-07: four windows of a 2796-line file, then every read from line 1000 was
    refused with "will not show more" and the run ended repeated_calls. The fake tool node has no
    workshop: a tool whose output is a file read (lines, total_lines) stands in for repo.read."""
    from tests.conftest import AUTH
    from tests.fakenode import eventually, pair, tools_inventory

    real = agent_loop.file_read_key

    def key(node_name: str, capability: str, call_input: dict[str, Any]) -> str | None:
        if capability == "docker.logs":
            return f"{node_name}/{call_input.get('container')}"
        return real(node_name, capability, call_input)

    monkeypatch.setattr(agent_loop, "file_read_key", key)
    monkeypatch.setattr(agent_loop, "FILE_WINDOW_CAPABILITIES", ("repo.read", "docker.logs"))
    node_id, secret = pair(client, "vm-docker", role="tools")
    node = connect(node_id, secret)
    inv = tools_inventory()
    for cap in inv["capabilities"]:
        if cap["name"] == "docker.logs":
            lines = {"type": "integer", "minimum": 1}
            cap["input_schema"]["properties"].update(start_line=lines, end_line=lines)
    node.inventory = inv
    node.capability_answers["docker.logs"] = _file
    node.handshake()
    node.serve()

    def stored() -> None:
        assert client.get(f"/api/nodes/{node_id}/capabilities", headers=AUTH).json()["offered"]

    eventually(stored)
    model = use(
        client,
        tool("vm-docker", "docker.logs", container="web"),
        tool("vm-docker", "docker.logs", container="web", end_line=50),
        tool("vm-docker", "docker.logs", container="web", end_line=40),  # shown: refused
        tool("vm-docker", "docker.logs", container="web", start_line=600),  # not shown: read
        finish("Enough."),
        max_file_reads=2,
        max_same_results=0,
    )
    wait_for(client, start(client).json()["id"], "done")
    starts = [c["input"].get("start_line", 1) for c in node.capability_calls]
    assert starts == [1, 1, 600], [m[-1]["content"][:600] for m in model.calls]
    refused = model.calls[3][-1]["content"]
    assert "You already read this file 2 times" in refused
    first = int(refused.split("Lines ")[1].split("-")[0])
    assert 50 < first < 200 and f'"start_line": {first}' in refused, refused
    assert "will not show more" not in refused


# --- D149: a first node that does not wake gives the run to the next one of its row ---------


class _WakeTimesOut(_Capture):
    """The row's first node (node-amd) does not wake; the resolver then names node-laptop."""

    def __init__(self) -> None:
        super().__init__()
        self.asked: list[str] = []

        class Resolver:
            async def resolve(self, role: str, **kw: Any) -> Any:
                avoid = kw.get("avoid") or frozenset()
                name = "small@node-laptop" if "node-amd" in avoid else "big@node-amd"
                return type("C", (), {"requested": name})()

        self.resolver = Resolver()

    async def call(self, model: str, path: str, payload: dict[str, Any], **_: Any) -> Any:
        self.asked.append(model)
        if model.endswith("@node-amd"):
            raise GatewayError(503, "wake_timeout", "node-amd did not wake within 90 s")
        return await super().call(model, path, payload)


def test_a_first_node_that_does_not_wake_gives_the_turn_to_the_next_one() -> None:
    base = {
        "agent_tool_mode": "auto",
        "default_chat_model": "m",
        "agent_min_context": 0,
        "agent_stream": False,
    }
    gw = _WakeTimesOut()
    model = GatewayModel(gw, None, type("S", (), base)())  # type: ignore[arg-type]
    done = asyncio.run(model.complete([{"role": "user", "content": "x"}], None, 50))
    assert gw.asked == ["big@node-amd", "small@node-laptop"]
    assert done.text == '{"action":"finish"}'
    # a model the run chose itself is not swapped: the failure stands
    gw = _WakeTimesOut()
    model = GatewayModel(gw, None, type("S", (), base)())  # type: ignore[arg-type]
    with pytest.raises(ModelFailure):
        asyncio.run(model.complete([{"role": "user", "content": "x"}], "big@node-amd", 50))
