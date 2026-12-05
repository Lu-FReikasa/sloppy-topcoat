"""Deterministic checks for the questions about the machines that have a known shape (the checks
plan of 2026-12-05, live rounds r6-r8).

Most questions to Verwaltung have a fixed shape: "which containers on X do not run", "how full is
share Y", "errors of app Z today". A small model that is handed such a question wanders: in r8 it
took 12-13 calls for "Gibt es auf X Container, die nicht laufen?" (Uptime Kuma, the notes, the
inventory twice, docker.ps on every node, then the same call again until the run stopped).

Here a question is matched against the shapes by words alone (no model call): the shape names
the calls that answer it. The agent loop makes those calls itself, through the same path as a
model's call (grants, scope, audit, evidence E1..En), then hands the results and one line of what
to say to the model for ONE short turn: the model reads and words the facts, no fixed template
(Lu, 2026-12-05). A model that still wants to look further may: the run simply goes on as the
full loop. A question that fits no shape, or names no machine the hub can resolve where one is
needed, gets no check at all and the loop runs as before.

Everything here is pure (no I/O): the loop runs the calls and reads the outputs."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

# the role words a node name starts with: "tools-unraid-host" is the machine "unraid-host"
_ROLE_WORDS = ("tools", "node", "nodes", "tool")
# at most this many machines are looked at when the question names none
MAX_UNNAMED_NODES = 4


@dataclass(frozen=True)
class Call:
    node: str
    capability: str
    input: dict[str, Any]
    reason: str


@dataclass(frozen=True)
class Plan:
    shape: str
    calls: tuple[Call, ...]
    # what the model is to say from the results, one line (no template: the model words it)
    instruction: str
    # the capabilities the short turn is offered (besides finish)
    capabilities: tuple[str, ...]
    why: str = ""
    nodes: tuple[str, ...] = field(default_factory=tuple)


def question_of(prompt: str) -> str:
    """The person's question: a check's task is the question, then the hub's notes in brackets
    (chat_tools.task_prompt) and the conversation before it."""
    return prompt.split("\n\n(", 1)[0].strip()


def follows_up(prompt: str) -> bool:
    """The task carries the conversation before it: the question may lean on it ("und auf dem
    anderen?"), so a machine it does not name is not "every machine"."""
    return "\n\n(The conversation so far" in prompt


def machine_forms(node: str) -> tuple[str, ...]:
    """How a person names the machine of a node: its whole name, and without the role word
    ("unraid-host" for tools-unraid-host)."""
    forms = [node]
    head, sep, rest = node.partition("-")
    if sep and head.lower() in _ROLE_WORDS and len(rest) >= 3:
        forms.append(rest)
    return tuple(forms)


def named_nodes(question: str, nodes: list[str]) -> list[str]:
    """The nodes the question names, by node or machine name (case ignored, whole names only)."""
    out = []
    for node in nodes:
        for form in machine_forms(node):
            if re.search(rf"(?<![\w-]){re.escape(form)}(?![\w-])", question, re.I):
                out.append(node)
                break
    return out


# --- the shapes ---------------------------------------------------------------------------------

# a question about how something works, or why, is not a look at the state
_HOWTO = re.compile(
    r"\b(wie (?:kann|richte|installiere|konfiguriere|funktioniert|baue|erstelle|starte)\w*|"
    r"how (?:do|can|to|does)\b|what (?:is|are|does)\b|was (?:ist|sind|bedeutet|macht)\b|"
    r"erkl[äa]r\w*|explain|warum|wieso|weshalb|why\b|anleitung|tutorial)",
    re.I,
)
_CONTAINERS = re.compile(r"\b(container\w*|docker)\b", re.I)
# what the containers question asks: which do not run, which are unhealthy, which run at all
_CONTAINER_STATE = re.compile(
    r"\b(nicht\s+(?:laufen|läuft|lauf\w*|gestartet|aktiv)|laufen\s+nicht|läuft\s+nicht|"
    r"gestoppt\w*|beendet\w*|abgest[üu]rzt\w*|ausgefallen\w*|down|exited|stopped|"
    r"not\s+running|aren'?t\s+running|isn'?t\s+running|(?:un)?gesund\w*|(?:un)?healthy|"
    r"neu\s*start\w*|restart\w*|crash\w*|laufen|läuft|running|status|zustand)\b",
    re.I,
)
# other shapes that name containers: memory and CPU (docker.stats), logs and errors
_NOT_CONTAINER_STATE = re.compile(
    r"\b(speicher\w*|ram|cpu|memory|arbeitsspeicher|auslastung|logs?|fehler\w*|errors?|"
    r"image\w*|ports?|netzwerk\w*|network\w*|volume\w*|compose|update\w*)\b",
    re.I,
)

# a request to change containers is no look at their state: the loop runs and may propose it
_CHANGE = re.compile(
    r"\b(restart|start|stop|kill|remove|delete|recreate|starte|stoppe|neu\s*starten|neustarten|"
    r"entferne|lösche|beende)\b",
    re.I,
)

# the shape covers "which do not run" and "which run": the model answers the question asked
CONTAINERS_INSTRUCTION = (
    "Answer the question from these results, per machine, quoting the names exactly as the "
    "results show them: for a container that does not run give its state and exit code, name "
    "every one that is unhealthy or restarting, and say plainly when there is none."
)


def _docker_nodes(tools: list[dict[str, Any]]) -> list[str]:
    return sorted({str(t["node"]) for t in tools if t.get("capability") == "docker.ps"})


def route(prompt: str, tools: list[dict[str, Any]]) -> Plan | None:
    """The check for this task, or ``None`` when no shape fits (the loop runs as before)."""
    question = question_of(prompt)
    if not question or len(question) > 400 or _HOWTO.search(question):
        return None
    return _containers(question, tools, follows_up(prompt))


def _containers(question: str, tools: list[dict[str, Any]], follow_up: bool) -> Plan | None:
    if not (_CONTAINERS.search(question) and _CONTAINER_STATE.search(question)):
        return None
    if _NOT_CONTAINER_STATE.search(question) or _CHANGE.search(question):
        return None
    nodes = _docker_nodes(tools)
    if not nodes:
        return None
    named = named_nodes(question, nodes)
    if named:
        chosen, why = named, "the question names " + ", ".join(named)
    elif follow_up:
        return None  # "und dort?": the machine is in the conversation, the loop reads it
    elif len(nodes) <= MAX_UNNAMED_NODES:
        chosen, why = nodes, "no machine named: every machine with Docker"
    else:
        return None  # too many machines to look at all of them; the loop decides
    calls = tuple(
        Call(n, "docker.ps", {"all": True}, "containers, also those that do not run")
        for n in chosen
    )
    return Plan(
        "containers",
        calls,
        CONTAINERS_INSTRUCTION,
        ("docker.ps", "docker.inspect", "docker.logs"),
        why,
        tuple(chosen),
    )


# --- what the hub tells the model on top of the raw results ------------------------------------


def _parse(text: str) -> Any:
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def summary(plan: Plan, results: list[tuple[str, str, str | None]]) -> str:
    """One short block for the model: what the hub looked at and what stands out, each line with
    the reference of the result that shows it. ``results`` are ``(node, ref, output text)``; a
    call that failed has ``ref`` "" and no text."""
    if plan.shape == "containers":
        return _containers_summary(results)
    return ""


def _containers_summary(results: list[tuple[str, str, str | None]]) -> str:
    lines = []
    for node, ref, text in results:
        out = _parse(text) if text else None
        rows = out.get("containers") if isinstance(out, dict) else None
        if not ref or not isinstance(rows, list):
            lines.append(f"- {node}: the containers could not be read (see the failed call)")
            continue
        down = [r for r in rows if isinstance(r, dict) and r.get("state") != "running"]
        sick = [
            r
            for r in rows
            if isinstance(r, dict)
            and r.get("state") == "running"
            and str(r.get("health") or "") in ("unhealthy", "starting")
        ]
        restarting = [r for r in rows if isinstance(r, dict) and r.get("state") == "restarting"]
        total = out.get("total", len(rows)) if isinstance(out, dict) else len(rows)
        part = f"- {node} ({ref}): {total} containers"
        if down:
            part += "; not running: " + ", ".join(_brief(r) for r in down)
        else:
            part += "; every container runs"
        if sick:
            part += "; unhealthy: " + ", ".join(str(r.get("name")) for r in sick)
        if restarting and not down:
            part += "; restarting: " + ", ".join(str(r.get("name")) for r in restarting)
        if isinstance(out, dict) and out.get("truncated"):
            part += " (the list was cut: more exist)"
        lines.append(part)
    return "\n".join(lines)


def _brief(row: dict[str, Any]) -> str:
    bits = [str(row.get("state") or "?")]
    if row.get("exit_code") is not None:
        bits.append(f"exit {row['exit_code']}")
    if row.get("oom_killed"):
        bits.append("killed for memory")
    return f"{row.get('name')} ({', '.join(bits)})"


def hub_note(plan: Plan, results: list[tuple[str, str, str | None]]) -> str:
    """The message the model reads after the hub's own calls: what was looked at, what stands
    out, what to say, and that it should finish now."""
    refs = ", ".join(ref for _n, ref, _t in results if ref) or "none"
    found = summary(plan, results)
    return (
        "(hub) This question has a known shape, so the hub looked first, without a model "
        f"({plan.why}; results {refs}):\n{found}\n{plan.instruction} These results are the "
        "evidence: cite them. Finish now; make another call only if they cannot answer the "
        "question."
    )
