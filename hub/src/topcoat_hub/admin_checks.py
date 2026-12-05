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
    # the person's question and the time range it asks about (shapes with a second round)
    question: str = ""
    since: str = ""
    # the machines whose container logs can be searched too (logs.search)
    logs_nodes: tuple[str, ...] = field(default_factory=tuple)


# what one of the hub's calls gave: the call, the reference of its result ("" when it failed) and
# the result as the model reads it
Result = tuple[Call, str, str | None]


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
    follow_up = follows_up(prompt)
    return _containers(question, tools, follow_up) or _app_errors(question, tools, follow_up)


def more_calls(plan: Plan, results: list[Result]) -> tuple[Call, ...]:
    """The second round of a shape whose calls depend on what the first round found (the
    application's log folder is one of the folders the first call names); ``()`` for none."""
    if plan.shape == "app_errors":
        return _app_error_calls(plan, results)
    return ()


def _choose(question: str, nodes: list[str], follow_up: bool) -> tuple[list[str], str] | None:
    """The machines to look at: the ones the question names, else every one (a few at most)."""
    named = named_nodes(question, nodes)
    if named:
        return named, "the question names " + ", ".join(named)
    if follow_up:
        return None  # "und dort?": the machine is in the conversation, the loop reads it
    if len(nodes) <= MAX_UNNAMED_NODES:
        return nodes, "no machine named: every machine that offers it"
    return None  # too many machines to look at all of them; the loop decides


def _containers(question: str, tools: list[dict[str, Any]], follow_up: bool) -> Plan | None:
    if not (_CONTAINERS.search(question) and _CONTAINER_STATE.search(question)):
        return None
    if _NOT_CONTAINER_STATE.search(question) or _CHANGE.search(question):
        return None
    nodes = _docker_nodes(tools)
    if not nodes:
        return None
    picked = _choose(question, nodes, follow_up)
    if picked is None:
        return None
    chosen, why = picked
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


# "errors of Jellyfin today" (U5): the application writes its own log files into a folder that a
# person released on the tool node (files.list without a path names those folders). The first
# round lists them, the second searches the folder named after the application for error lines of
# the asked time, and the container logs of a container of that name (logs.search).
_ERRORS = re.compile(
    r"\b(fehler\w*|errors?|exceptions?|warnungen|warnings?|probleme?|problems?|abst[üu]rz\w*|"
    r"crash\w*)\b",
    re.I,
)
# the lines a log calls errors: Jellyfin "[ERR]"/"[FTL]", Plex "ERROR -", .NET and Java exceptions
ERROR_PATTERN = r"\[(ERR|FTL|CRT)\]|\b(error|fatal|critical|exception|panic)\b"
# the words of a question that cannot name an application (shape, time and filler words), and
# the folder names that every log folder has
_NOT_AN_APP_WORDS = """
    fehler fehlern fehlermeldung fehlermeldungen error errors exception exceptions warnung warnungen
    warning warnings problem probleme problems absturz abstürze crash crashes crashed log logs
    heute today gestern yesterday letzte letzten letzter last stunde stunden hour hours tag tage
    day days woche week seit since from von vom bis until nacht night morgen morning abend evening
    gibt gab gibts geben hat hatte hatten haben have has had there were was war waren sind ist are
    any some welche welcher welches which what wie how viele many alle all keine kein none noch
    auch also bitte please zeig zeige show list liste schau look find finde such suche search
    mit with beim bei und and oder the der die das den dem des ein eine einen einem einer for für
    auf on in im an am aus out of zu to about über ueber nach after vor before neu neue new
    container containers containern docker server servern dienst dienste diensten service services
    app apps anwendung anwendungen
    did does do done happened happen occurred passiert aufgetreten gegeben gesehen seen
    something anything everything nothing anywhere somewhere irgendwo irgendwas irgendwelche
    irgendwelchen irgendein irgendeine etwas lately recently kürzlich neulich overnight nachts
    aktuell gerade jetzt now currently right mein meine meinem meinen meiner my our unsere unser
    los gone wrong falsch system systeme systems netzwerk network überall everywhere
    programm machine maschine rechner host node tools tool data appdata user mnt var share media
    library application support config
"""
_NOT_AN_APP = frozenset(_NOT_AN_APP_WORDS.split())
_WORD = re.compile(r"[\wäöüß][\w.äöüß+-]*[\wäöüß]|[\wäöüß]", re.I)
APP_ERROR_INSTRUCTION = (
    "Answer from these results: say whether the application logged errors in that time, how "
    "many, and what the newest and the most frequent ones are (quote a line or two exactly, with "
    "the time); say plainly when there are none. A count of lines is not a count of problems: "
    "the same error repeats."
)


def _since(question: str) -> str:
    q = question.lower()
    if re.search(r"\b(gestern|yesterday)\b", q):
        return "yesterday"
    if re.search(r"\b(letzte[nr]?\s+stunde|last\s+hour|past\s+hour)\b", q):
        return "1h"
    if re.search(r"\b(heute|today|seit\s+heute\s+früh|this\s+morning|heute\s+morgen)\b", q):
        return "today"
    return "24h"


def app_words(question: str, nodes: list[str]) -> list[str]:
    """The words of the question that may name an application: not a shape, time or filler
    word, not a machine."""
    machines = {f.lower() for n in nodes for f in machine_forms(n)}
    out: list[str] = []
    for w in _WORD.findall(question):
        low = w.lower()
        if len(low) < 3 or low in _NOT_AN_APP or low in machines or low.isdigit():
            continue
        if low not in out:
            out.append(low)
    return out


def _app_errors(question: str, tools: list[dict[str, Any]], follow_up: bool) -> Plan | None:
    if not _ERRORS.search(question):
        return None
    nodes = sorted({str(t["node"]) for t in tools if t.get("capability") == "files.search"})
    listing = {str(t["node"]) for t in tools if t.get("capability") == "files.list"}
    nodes = [n for n in nodes if n in listing]
    if not nodes or not app_words(question, nodes):
        return None  # no application named: "is anything wrong" is health.check, the loop's
    picked = _choose(question, nodes, follow_up)
    if picked is None:
        return None
    chosen, why = picked
    calls = tuple(
        Call(n, "files.list", {}, "the released folders: which one holds the application's logs")
        for n in chosen
    )
    offered = {(str(t["node"]), str(t["capability"])) for t in tools}
    return Plan(
        "app_errors",
        calls,
        APP_ERROR_INSTRUCTION,
        ("files.search", "files.list", "files.read", "logs.search", "docker.logs"),
        why,
        tuple(chosen),
        question=question,
        since=_since(question),
        logs_nodes=tuple(n for n in chosen if (n, "logs.search") in offered),
    )


def _word_in(word: str, path: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", path.lower()) is not None


MAX_LOG_FOLDERS = 3


def _app_error_calls(plan: Plan, results: list[Result]) -> tuple[Call, ...]:
    words = app_words(plan.question, list(plan.nodes))
    calls: list[Call] = []
    for call, ref, text in results:
        if call.capability != "files.list" or not ref or not text:
            continue
        out = _parse(text)
        roots = out.get("roots") if isinstance(out, dict) else None
        if not isinstance(roots, list):
            continue
        found: list[tuple[str, str]] = []
        for r in roots:
            if not isinstance(r, dict) or r.get("available") is False:
                continue
            path = str(r.get("path") or "")
            word = next((w for w in words if _word_in(w, path)), "")
            if path and word:
                found.append((path, word))
        for path, word in found[:MAX_LOG_FOLDERS]:
            calls.append(
                Call(
                    call.node,
                    "files.search",
                    {
                        "path": path,
                        "name": "*.log*",
                        "pattern": ERROR_PATTERN,
                        "regex": True,
                        "since": plan.since,
                        "max_matches": 30,
                    },
                    f"error lines of {word} in its log folder",
                )
            )
        if found and call.node in plan.logs_nodes:
            calls.append(
                Call(
                    call.node,
                    "logs.search",
                    {
                        "pattern": ERROR_PATTERN,
                        "regex": True,
                        "since": plan.since,
                        "where": "containers",
                        "container": found[0][1],
                        "max_matches": 30,
                    },
                    f"error lines of a {found[0][1]} container",
                )
            )
    return tuple(calls)


# --- what the hub tells the model on top of the raw results ------------------------------------


def _parse(text: str) -> Any:
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def summary(plan: Plan, results: list[Result]) -> str:
    """One short block for the model: what the hub looked at and what stands out, each line with
    the reference of the result that shows it. A call that failed has ``ref`` "" and no text."""
    if plan.shape == "containers":
        return _containers_summary(results)
    if plan.shape == "app_errors":
        return _app_errors_summary(plan, results)
    return ""


def _containers_summary(results: list[Result]) -> str:
    lines = []
    for call, ref, text in results:
        node = call.node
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


def _app_errors_summary(plan: Plan, results: list[Result]) -> str:
    lines = [f"- time range: since={plan.since}"]
    searched = False
    for call, ref, text in results:
        node, cap = call.node, call.capability
        out = _parse(text) if text else None
        if not ref:
            lines.append(f"- {node} {cap}: could not be read (see the failed call)")
            continue
        if not isinstance(out, dict):
            lines.append(f"- {node} {cap} ({ref}): read the result itself")
            searched = searched or cap != "files.list"
            continue
        if cap == "files.list":
            continue  # the folders themselves: the searches below say what was found
        searched = True
        if cap == "files.search":
            n, files = out.get("matches", 0), out.get("files") or []
            where = call.input.get("path", "")
            part = f"- {node} files.search {where} ({ref}): "
            if n:
                hit = [f for f in files if isinstance(f, dict) and f.get("matches")]
                part += f"{n} error lines in {len(hit)} file(s)"
            elif not out.get("files_searched") and not out.get("files_before_since"):
                # the search is not recursive: an application folder keeps its logs a level down
                part += (
                    f"no {call.input.get('name', '')} file directly in this folder, so nothing "
                    f"was searched (not 'no errors'); files.list path={where} shows where the "
                    "log files are"
                )
            else:
                part += "no error lines in that time"
            if out.get("cut"):
                part += f" (cut: {out.get('searched') or 'the time budget ended'})"
            lines.append(part)
        elif cap == "logs.search":
            n = out.get("total_matches", 0)
            who = call.input.get("container", "")
            part = f"- {node} logs.search containers named like {who} ({ref}): "
            part += f"{n} error lines" if n else "no error lines in that time"
            if out.get("unavailable"):
                part += " (the container logs could not all be read)"
            lines.append(part)
    if not searched:
        words = ", ".join(app_words(plan.question, list(plan.nodes))) or "-"
        lines.append(
            f"- no released folder is named after {words}: if the question names an application, "
            "its own log files are not reachable; look at its container logs (logs.search with "
            "container=…) or say which folder would have to be released. If it asks about errors "
            "in general, these words named no application: look on as for any question"
        )
    return "\n".join(lines)


def _brief(row: dict[str, Any]) -> str:
    bits = [str(row.get("state") or "?")]
    if row.get("exit_code") is not None:
        bits.append(f"exit {row['exit_code']}")
    if row.get("oom_killed"):
        bits.append("killed for memory")
    return f"{row.get('name')} ({', '.join(bits)})"


def hub_note(plan: Plan, results: list[Result]) -> str:
    """The message the model reads after the hub's own calls: what was looked at, what stands
    out, what to say, and that it should finish now."""
    refs = ", ".join(ref for _c, ref, _t in results if ref) or "none"
    found = summary(plan, results)
    return (
        "(hub) This question has a known shape, so the hub looked first, without a model "
        f"({plan.why}; results {refs}):\n{found}\n{plan.instruction} These results are the "
        "evidence: cite them. Finish now; make another call only if they cannot answer the "
        "question."
    )
