"""The admin's tool census (2026-12-19): what each tool definition costs in the context, per group,
and what a run starts with under lazy loading (D147)."""

from topcoat_hub import tool_loading


def _tool(cap: str, node: str = "tools-a", desc: str = "x") -> dict:
    schema = {"type": "object"}
    return {"capability": cap, "node": node, "description": desc, "input_schema": schema}


def test_the_census_counts_every_tool_by_group_and_the_start_of_a_lazy_run() -> None:
    tools = [_tool(f"docker.c{i}", desc="d" * 200) for i in range(10)]
    tools += [_tool(f"journal.j{i}") for i in range(8)]
    tools.append(_tool("web.search", node="tools-w"))
    out = tool_loading.census(tools, prompt="Welche Container laufen?")
    assert out["tools"] == 19
    assert out["groups"]["docker"]["tools"] == 10
    assert next(iter(out["groups"])) == "docker"  # the largest group first
    assert out["chars"] == sum(r["chars"] for r in out["rows"])
    # more than 16 tools: the run starts with the named group and web, journal waits in tools.load
    assert "docker" in out["start"]["groups"] and "journal" not in out["start"]["groups"]
    assert out["start"]["chars"] < out["chars"]


def test_few_tools_start_complete() -> None:
    out = tool_loading.census([_tool("docker.ps"), _tool("web.search")])
    assert out["start"]["groups"] is None and out["start"]["tools"] == 2


def _host_and_windows() -> list[dict]:
    tools = [_tool(c) for c in ("health.check", "system.info", "disk.usage", "files.list")]
    tools += [_tool(f"windows.w{i}", node="win-a") for i in range(13)]
    tools += [_tool("kuma.monitors"), _tool("kb.search", node="kb")]
    return tools


def test_windows_checks_wait_until_a_question_is_about_windows() -> None:
    tools = _host_and_windows()
    linux = tool_loading.initial("Wie geht es dem Nordstern?", tools, "admin")
    assert linux is not None and "host" in linux and "windows" not in linux
    offered = {t["capability"] for t in tool_loading.offer(tools, linux)}
    assert "health.check" in offered and "windows.w0" not in offered
    load = next(t for t in tool_loading.offer(tools, linux) if t["capability"] == "tools.load")
    assert "windows" in load["input_schema"]["properties"]["group"]["enum"]
    windows = tool_loading.initial("Warum startet mein Windows-PC so langsam?", tools, "admin")
    assert windows is not None and "windows" in windows


def test_the_verwaltung_starts_with_its_hosts_and_monitors() -> None:
    loaded = tool_loading.initial("Gibt es etwas zu tun?", _host_and_windows(), "admin")
    assert loaded is not None and {"host", "monitors", "infra"} <= loaded


def test_the_infra_tools_of_2_75_sit_in_their_groups_and_a_slow_internet_names_reach() -> None:
    from topcoat_hub import tool_groups

    assert tool_groups.group_of("unraid.array") == "host"
    assert tool_groups.group_of("disk.throughput") == "host"
    assert tool_groups.group_of("net.speed") == "reach"
    assert "reach" in tool_groups.topic_groups("Das Internet ist heute langsam")
    assert "reach" in tool_groups.topic_groups("Mach bitte einen Speedtest")


def test_a_long_parameter_text_is_cut_to_its_first_sentence_and_limits_stay() -> None:
    from topcoat_hub.agent_prompts import PARAMETER_DESCRIPTION_CHARS, native_tools

    rest = "The marker may be [ERR], ERROR or level=error. " * 8
    long = "Only lines of this level or worse. " + rest
    tool = _tool("logs.search")
    tool["input_schema"] = {
        "type": "object",
        "properties": {
            "level": {"type": "string", "enum": ["error", "warning"], "description": long}
        },
    }
    [d] = [x for x in native_tools([tool])[0] if x["function"]["name"] == "logs_search"]
    level = d["function"]["parameters"]["properties"]["level"]
    assert level["description"] == "Only lines of this level or worse."
    assert level["enum"] == ["error", "warning"]
    assert len(level["description"]) <= PARAMETER_DESCRIPTION_CHARS
