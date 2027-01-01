"""Tool groups loaded on request (2026-12-19): a run with many tools starts with only the groups it
clearly needs, and a profile of the others in one hub tool, ``tools.load``. The model loads a group
when it needs it; its tools are offered from the next step on.

Why: the tool definitions are sent with every request and are most of a run's first prompt
(Administration: 56 tools, about 16,700 tokens; the house models hold 32k, some 16k). A profile line
per group costs a few dozen tokens. A call of a tool whose group is not loaded yet still runs (the
model may know the name) and loads the group with it, so nothing is refused for this.

Pure functions; the agent loop keeps the loaded groups of a run (``_Run.loaded_groups``).
"""

import json
from collections.abc import Iterable
from typing import Any

from topcoat_hub import gui_question, tool_groups
from topcoat_hub.agent_prompts import service_question

LOAD_CAPABILITY = "tools.load"
HUB_NODE = "hub"
# a run with at most this many tools gets them all: the profile would save little
LAZY_MIN_TOOLS = 16
# groups every run keeps loaded: small and needed for almost any question
KEEP_GROUPS = ("web",)
# the hub's own tools of an application are the reason a run works for it: always loaded
APPLICATION_GROUPS = {
    "project": ("project",),
    "sheets": ("sheets",),
    "wiki": ("wiki",),
    "dev": ("workshop",),
    # nearly every question of the Verwaltung looks at a host or the monitors first (census
    # 2026-12-19: it started with the knowledge base alone and had to load them in a step)
    "admin": ("infra", "host", "monitors"),
}
UNGROUPED = "other"
# a question whether or where a service runs starts with what knows every machine's services
SERVICE_GROUPS = ("host", "monitors", "notes")
# the Windows read checks sit in the host group for the person's switches, but are loaded apart:
# 13 tools, about 2,900 tokens, that a question about a Linux server never needs (census 2026-12-19)
WINDOWS = "windows"
WINDOWS_LABEL = "Windows read checks of a Windows machine (events, services, programs, storage ...)"


def group_key(capability: str) -> str:
    if capability.startswith(tool_groups.WINDOWS_PREFIX):
        return WINDOWS
    return tool_groups.group_of(capability) or UNGROUPED


def _capabilities(tools: Iterable[dict[str, Any]]) -> set[str]:
    return {str(t.get("capability") or "") for t in tools} - {LOAD_CAPABILITY}


def initial(
    prompt: str, tools: list[dict[str, Any]], application: str | None = None
) -> set[str] | None:
    """The groups a run starts with, or ``None`` when it gets every tool (few tools). Loaded at
    once: the groups the question names (as tool_groups narrows a chat check), the groups of the
    run's application, ``KEEP_GROUPS`` and the tools in no group."""
    if len(_capabilities(tools)) <= LAZY_MIN_TOOLS:
        return None
    named = set(tool_groups.topic_groups(prompt))
    if tool_groups.windows_asked(prompt, tools):
        named.update(("host", WINDOWS))
    if gui_question.asks_gui(prompt) or gui_question.asks_state(prompt):
        named.add("topcoat")  # the guide knows the interface; no model loaded it by itself
    if service_question(prompt):
        # "läuft Plex?": the service hint names the inventory, Uptime Kuma and the notes first
        # (agent_prompts.service_hint); they must be offered from the first step, not loaded later
        named.update(SERVICE_GROUPS)
    return {*named, *KEEP_GROUPS, *APPLICATION_GROUPS.get(application or "", ()), UNGROUPED}


def _profile(tools: list[dict[str, Any]], loaded: set[str]) -> list[tuple[str, str, int]]:
    """(key, label, number of tools) of each group the run has but has not loaded."""
    counts: dict[str, set[str]] = {}
    for cap in _capabilities(tools):
        key = group_key(cap)
        if key not in loaded:
            counts.setdefault(key, set()).add(cap)
    labels = {key: label for key, label, _ in tool_groups.GROUPS}
    labels[WINDOWS] = WINDOWS_LABEL
    return [
        (key, labels.get(key, key), len(counts[key]))
        for key in [*tool_groups.KEYS, WINDOWS, UNGROUPED]
        if key in counts
    ]


def load_tool(tools: list[dict[str, Any]], loaded: set[str]) -> dict[str, Any] | None:
    """The hub tool that loads a group, its description the profile of the groups not loaded yet;
    ``None`` when every group is loaded."""
    profile = _profile(tools, loaded)
    if not profile:
        return None
    lines = "\n".join(f"- {key}: {label} ({n} tools)" for key, label, n in profile)
    return {
        "node": HUB_NODE,
        "capability": LOAD_CAPABILITY,
        "description": (
            "Load a group of tools you need and do not have yet; its tools are offered from your "
            "next step on. Groups you can load:\n" + lines
        ),
        "input_schema": {
            "type": "object",
            "properties": {"group": {"type": "string", "enum": [key for key, _, _ in profile]}},
            "required": ["group"],
        },
    }


def offer(tools: list[dict[str, Any]], loaded: set[str] | None) -> list[dict[str, Any]]:
    """What the model is offered in this step: the tools of the loaded groups and the load tool
    (all tools when ``loaded`` is ``None``)."""
    if loaded is None:
        return tools
    out = [t for t in tools if group_key(str(t.get("capability") or "")) in loaded]
    load = load_tool(tools, loaded)
    return [*out, load] if load is not None else out


def load(group: Any, tools: list[dict[str, Any]], loaded: set[str]) -> tuple[bool, str]:
    """The answer to a ``tools.load`` call: whether the group was added, and the text the model
    reads (the tools it now has, or why nothing changed)."""
    key = str(group or "").strip().lower()
    caps = sorted(c for c in _capabilities(tools) if group_key(c) == key)
    if not caps:
        known = ", ".join(k for k, _, _ in _profile(tools, loaded)) or "none"
        return False, (
            f"there is no tool group {key!r} in this run; groups you can load: {known}. If the "
            "task needs those tools, do not search for a replacement: answer now and say which "
            "tools are missing."
        )
    if key in loaded:
        return False, f"the group {key} is loaded already: {', '.join(caps)}"
    loaded.add(key)
    return True, f"loaded the group {key}; from your next step on you have: {', '.join(caps)}"


def note_call(capability: str, loaded: set[str] | None) -> None:
    """A call of a tool whose group is not loaded (the model knew its name): it runs, and its
    group is loaded with it."""
    if loaded is not None and capability != LOAD_CAPABILITY:
        loaded.add(group_key(capability))


def census(
    tools: list[dict[str, Any]], prompt: str = "", application: str | None = None
) -> dict[str, Any]:
    """What a run's tool definitions cost in the context (the admin's tool census, 2026-12-19):
    every tool with its group and the characters of its definition as the model gets it, the
    totals per group, and what a run with ``prompt`` starts with under lazy loading."""
    from topcoat_hub.agent_prompts import native_tools  # a late import: agent_prompts is large
    from topcoat_hub.chat import CHARS_PER_TOKEN

    defs, index = native_tools(tools)
    rows: list[dict[str, Any]] = []
    fixed = 0  # the definitions every run gets besides the capabilities (the answer's own tool)
    for d in defs:
        cap = index.get(d["function"]["name"])
        if cap is None:
            fixed += len(json.dumps(d))
            continue
        rows.append({"capability": cap, "group": group_key(cap), "chars": len(json.dumps(d))})
    rows.sort(key=lambda r: -r["chars"])
    groups: dict[str, dict[str, int]] = {}
    for r in rows:
        g = groups.setdefault(r["group"], {"tools": 0, "chars": 0})
        g["tools"] += 1
        g["chars"] += r["chars"]
    loaded = initial(prompt, tools, application)
    start = offer(tools, loaded)
    start_defs, start_index = native_tools(start)
    start_chars = len(json.dumps(start_defs))
    total = sum(r["chars"] for r in rows)
    return {
        "tools": len(rows),
        "chars": total,
        "tokens": total // CHARS_PER_TOKEN,
        "fixed_chars": fixed,
        "groups": dict(sorted(groups.items(), key=lambda kv: -kv[1]["chars"])),
        "start": {
            "groups": sorted(loaded) if loaded is not None else None,
            "tools": sum(1 for d in start_defs if d["function"]["name"] in start_index),
            "chars": start_chars,
            "tokens": start_chars // CHARS_PER_TOKEN,
        },
        "rows": rows,
    }
