"""Tool groups loaded on request (tool_loading.py): a run with many tools starts with the groups it
clearly needs and a profile of the others in the hub tool ``tools.load``."""

from tests.test_agent import vm  # noqa: F401  (a fixture)
from topcoat_hub import tool_loading as tl


def tool(capability: str, node: str = "n1") -> dict:
    return {"node": node, "capability": capability, "description": "d", "input_schema": {}}


MANY = [
    *[tool(f"docker.c{i}") for i in range(6)],
    *[tool(f"journal.j{i}") for i in range(4)],
    *[tool(f"system.s{i}") for i in range(4)],
    *[tool(f"kb.k{i}") for i in range(3)],
    tool("web.search", "web"),
    tool("odd.thing"),
]


def test_a_run_with_few_tools_gets_them_all() -> None:
    few = MANY[:10]
    assert tl.initial("Warum hängt der Container?", few) is None
    assert tl.offer(few, None) == few


def test_a_run_starts_with_the_named_and_kept_groups_and_a_profile_of_the_rest() -> None:
    loaded = tl.initial("Warum startet der Container nicht?", MANY, "admin")
    assert loaded is not None
    assert {"docker", "web", "infra", tl.UNGROUPED} <= loaded and "journal" not in loaded
    offered = tl.offer(MANY, loaded)
    caps = {t["capability"] for t in offered}
    assert "docker.c0" in caps and "kb.k0" in caps and "odd.thing" in caps
    assert "journal.j0" not in caps and "system.s0" not in caps
    [load] = [t for t in offered if t["capability"] == tl.LOAD_CAPABILITY]
    assert load["input_schema"]["properties"]["group"]["enum"] == ["journal", "host"]
    assert "journal: systemd services and the journal (4 tools)" in load["description"]


def test_loading_a_group_offers_its_tools_and_the_last_load_removes_the_load_tool() -> None:
    loaded = tl.initial("Warum startet der Container nicht?", MANY, "admin")
    added, text = tl.load("journal", MANY, loaded)
    assert added and "journal.j0" in text
    assert tl.load("journal", MANY, loaded) == (False, tl.load("journal", MANY, loaded)[1])
    assert "already" in tl.load("journal", MANY, loaded)[1]
    assert not tl.load("nope", MANY, loaded)[0]
    tl.load("host", MANY, loaded)
    caps = {t["capability"] for t in tl.offer(MANY, loaded)}
    assert tl.LOAD_CAPABILITY not in caps and "system.s0" in caps


def test_a_call_of_a_tool_that_is_not_loaded_loads_its_group() -> None:
    loaded = tl.initial("Wie geht es dem Server?", MANY)
    assert "journal" not in loaded
    tl.note_call("journal.j1", loaded)
    assert "journal" in loaded
    tl.note_call(tl.LOAD_CAPABILITY, loaded)
    assert "other" in loaded and tl.LOAD_CAPABILITY not in loaded


def test_the_loop_offers_a_loaded_group_from_the_next_step_on(client, vm, monkeypatch) -> None:  # noqa: F811
    """Through the agent loop: the first ask shows the load tool and not the group, the model loads
    it, the next ask offers its tools; the hub answers the load itself (no machine, no call)."""
    from tests.test_agent import start, wait_for
    from tests.test_agent_native import NativeModel, call, use_native

    monkeypatch.setattr(tl, "LAZY_MIN_TOOLS", 0)
    picked: dict[str, str] = {}

    class Loader(NativeModel):
        async def complete(self, messages, model, max_tokens, tools=None):  # type: ignore[no-untyped-def]
            self.calls.append({"messages": [dict(m) for m in messages], "tools": tools})
            if len(self.calls) == 1:
                [load] = [d for d in tools if d["function"]["name"] == "tools_load"]
                picked["group"] = load["function"]["parameters"]["properties"]["group"]["enum"][0]
                return call("tools_load", node="hub", group=picked["group"], reason="need it")
            return call("finish", summary="done")

    use_native(client)
    client.app.state.agents.loop.model = model = Loader()
    t = wait_for(client, start(client).json()["id"], "done")
    assert t["tool_calls"] == 0  # the load is the hub's, not a call of the budget
    first = {d["function"]["name"] for d in model.calls[0]["tools"]}
    second = {d["function"]["name"] for d in model.calls[1]["tools"]}
    gained = second - first
    assert gained and all(tl.group_key(n.replace("_", ".", 1)) == picked["group"] for n in gained)
    obs = [s for s in t["steps"] if s["kind"] == "observation" and s["data"]["kind"] == "tool"]
    assert obs and "loaded the group" in obs[0]["data"]["text"]
