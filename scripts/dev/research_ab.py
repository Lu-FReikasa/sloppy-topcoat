#!/usr/bin/env python3
"""A/B measurement of two research programs on the same questions (#354 step 4), on the hub host.

    research_ab.py run QUESTIONS.json [--baseline research_report] [--candidate research_team]
                   [--out DIR] [--minutes 90] [--only 1,3] [--judge] [--avoid NODE[,NODE]]
    research_ab.py table DIR [--prefs prefs.json]
    research_ab.py stages DIR [--avoid NODE[,NODE]]

``run`` asks every question of the list (a JSON list of texts, see ``research_ab.example.json``; keep the
real list outside the repository) with both programs, ONE AFTER THE OTHER (never side by side, so they do
not compete for the nodes), the order alternating per question. For every run it keeps the run view, the
report's numbers and its text in DIR (default ``~/topcoat/livetest/research_ab``), writes the blind pairs
``pairs/qNN/A.md`` and ``B.md`` in a shuffled order and the key in ``key.json`` (outside ``pairs/``: read
the pairs before you look at it), and prints the table. ``--judge`` adds the ``compare`` block's judge
(pick twice, the order swapped) on each pair, reported apart from the rule score.

``table`` prints the table again from DIR. With ``--prefs`` (a JSON object, question number -> "A", "B"
or "=", what the reader preferred in ``pairs/``) it decodes the preferences with the key and applies the
rule to adopt the candidate (plan of #354, section 5, accepted by the maintainer): over all questions the
backed share is not lower, sources and hosts are higher, the reader prefers the candidate in at least
6 of 8 pairs (that share of the pairs), and the wall time is at most 1.25x the baseline's.

``stages`` shows where each run's time went: per top-level block of the program its wall time, the model
time of its calls and agents (side-by-side work counts once per lane, so model time above wall time means
parallel work) and its tool waits, then the node time per node and the GPU seconds of the run (the sum of
the nodes' busy time, the cost in GPU load) with the model changes per node (likely unloads and loads). ``--avoid`` (also on ``run`` and ``table``) names nodes the
measurement must not use, such as a person's working PC: a run that used one is flagged in every table.

Scores are rules only (the report's metadata and the run's steps); no model judges them. The thresholds
of ``live_judge.judge_research`` stay the floor and are listed per run.

The hub's admin token is read from its env file (``TOPCOAT_DEV_ADMIN_TOKEN``) and goes into one request
header. Environment: ``TOPCOAT_ENV_FILE`` (default ``~/topcoat/deploy/hub.env``), ``TOPCOAT_HUB_URL``
(default ``https://127.0.0.1:8443``, the hub's own CA is not verified for loopback).
Node use is read from the run's steps and the report's model records: UNVERIFIED on real hardware.
"""

import json
import os
import random
import ssl
import sys
import time
import urllib.request
from collections.abc import Set
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import live_judge

ENV = Path(os.environ.get("TOPCOAT_ENV_FILE", "~/topcoat/deploy/hub.env")).expanduser()
URL = os.environ.get("TOPCOAT_HUB_URL", "https://127.0.0.1:8443")
OUT = Path("~/topcoat/livetest/research_ab").expanduser()
CTX = ssl.create_default_context()
CTX.check_hostname, CTX.verify_mode = False, ssl.CERT_NONE

PREFER_SHARE = 6 / 8  # the reader prefers the candidate in at least this share of the pairs
MAX_TIME_RATIO = 1.25  # the candidate's wall time, at most this times the baseline's
POLL_SECONDS = 10
# the numbers of a report's metadata that the table shows (sums over the questions)
NUMBERS = (
    "sources",
    "hosts",
    "searches",
    "pages",
    "claims_total",
    "claims_backed",
    "chapters",
    "chars",
)
JUDGE = {
    "name": "research_ab_judge",
    "inputs": {"a": "text", "b": "text", "question": "text"},
    "stack": [{"b": "compare", "in": ["a", "b"], "mode": "pick", "think": False, "out": "c"}],
}


# --- the hub ------------------------------------------------------------------------------------


def _token() -> str:
    for line in ENV.read_text().splitlines():
        if line.startswith("TOPCOAT_DEV_ADMIN_TOKEN="):
            return line.split("=", 1)[1].strip().strip("'\"")
    sys.exit("TOPCOAT_DEV_ADMIN_TOKEN not found in the env file")


def api(method: str, path: str, body: object | None = None) -> Any:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(URL + path, data=data, method=method)
    req.add_header("Authorization", f"Bearer {_token()}")
    if data:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, context=CTX, timeout=120) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


def run_program(start: dict[str, Any], minutes: int) -> dict[str, Any]:
    """Start a block run, wait for its end (stopped after ``minutes``), return its full view."""
    run_id = api("POST", "/api/blocks/runs", start)["id"]
    print(f"  run {run_id}", flush=True)
    deadline = time.time() + minutes * 60
    while True:
        view = api("GET", f"/api/blocks/runs/{run_id}")
        if view["status"] != "running":
            return view
        if time.time() > deadline:
            api("POST", f"/api/blocks/runs/{run_id}/stop")
            print("  TIMEOUT: stopped", flush=True)
            time.sleep(5)
            return api("GET", f"/api/blocks/runs/{run_id}")
        time.sleep(POLL_SECONDS)


def report_of(view: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """The numbers and the text of the report the run filed last. A revision filed by a program keeps
    only "by" in its metadata: the numbers are then those of the first version (the agent's)."""
    if not view.get("filed"):
        return {}, ""
    rid = view["filed"][-1]
    shown = api("GET", f"/api/reports/{rid}").get("shown") or {}
    meta, body = dict(shown.get("meta") or {}), shown.get("body") or ""
    if "claims_total" not in meta and shown.get("version", 1) > 1:
        first = api("GET", f"/api/reports/{rid}?version=1").get("shown") or {}
        meta = {**(first.get("meta") or {}), **meta}
    return meta, body


# --- the numbers (plain functions, tested in hub/tests/test_research_ab.py) ----------------------


def _work(steps: list[dict[str, Any]]) -> list[tuple[float, float, str, str]]:
    """(start, end, path, node) of each piece of model work the steps show: each ``call`` of a block
    until its step ends, each agent block from its start to its end (node "": the steps of an agent
    do not name one)."""
    out: list[tuple[float, float, str, str]] = []
    open_calls: dict[str, list[tuple[float, str]]] = {}
    open_agents: dict[str, float] = {}
    for s in steps:
        at, path = float(s.get("at") or 0), str(s.get("path") or "")
        if s.get("event") == "call" and s.get("b") != "tool":
            open_calls.setdefault(path, []).append((at, str(s.get("node") or "")))
        elif s.get("event") == "step" and s.get("b") == "agent" and s.get("state") == "start":
            open_agents[path] = at
        elif s.get("event") == "step" and s.get("state") in ("done", "end"):
            for start, node in open_calls.pop(path, []):
                out.append((start, at, path, node))
            if s.get("b") == "agent" and path in open_agents:
                out.append((open_agents.pop(path), at, path, ""))
    return out


def _intervals(steps: list[dict[str, Any]]) -> list[tuple[float, float, str]]:
    """(start, end, node) of the model work a run's steps show (``_work`` without the path)."""
    return [(a, b, node) for a, b, _path, node in _work(steps)]


def parallel_share(intervals: list[tuple[float, float, str]], start: float, end: float) -> float:
    """The share of [start, end] in which more than one piece of model work ran at once."""
    if end <= start:
        return 0.0
    edges = sorted([(a, 1) for a, _, _ in intervals] + [(b, -1) for _, b, _ in intervals])
    running, last, both = 0, start, 0.0
    for at, delta in edges:
        at = min(max(at, start), end)
        if running > 1:
            both += at - last
        running += delta
        last = at
    return round(both / (end - start), 3)


def _top(path: str) -> str:
    """The top-level block a step belongs to: ``stack[2]`` of ``stack[2].stack[1][0]``."""
    head = path.split(".", 1)[0]
    return head if head.startswith("stack[") else ""


def stages(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Where a run's time went, per top-level block in the order the program ran them: its wall time
    (first to last event), the model time of its calls and agents (summed over the lanes) and its
    tool waits."""
    order: list[str] = []
    first: dict[str, float] = {}
    last: dict[str, float] = {}
    kind: dict[str, str] = {}
    waits: dict[str, int] = {}
    for s in steps:
        top = _top(str(s.get("path") or ""))
        if not top or not s.get("at"):
            continue
        at = float(s["at"])
        if top not in first:
            order.append(top)
            first[top] = at
        last[top] = max(last.get(top, at), at)
        if s.get("path") == top and s.get("b"):
            kind[top] = str(s["b"]) + (f" -> {s['out']}" if s.get("out") else "")
        if s.get("event") == "activity" and s.get("what") == "tools_wait":
            waits[top] = waits.get(top, 0) + 1
    model: dict[str, float] = {}
    for start, end, path, _node in _work(steps):
        top = _top(path)
        model[top] = model.get(top, 0.0) + (end - start)
    return [
        {
            "stage": f"{top} {kind.get(top, '')}".strip(),
            "wall_s": round(last[top] - first[top]),
            "model_s": round(model.get(top, 0.0)),
            "waits": waits.get(top, 0),
        }
        for top in order
    ]


def swaps(steps: list[dict[str, Any]]) -> dict[str, int]:
    """Per node, how often a pick put a different model there than the pick before it: each is a
    likely unload and load (exclusive picks, a small card holds one model), time no step shows."""
    now: dict[str, str] = {}
    out: dict[str, int] = {}
    for s in steps:
        if s.get("event") != "pick" or not s.get("node"):
            continue
        node, model = str(s["node"]), str(s.get("model") or "")
        if node in now and now[node] != model:
            out[node] = out.get(node, 0) + 1
        now[node] = model
    return dict(sorted(out.items()))


def measure(view: dict[str, Any], meta: dict[str, Any], body: str) -> dict[str, Any]:
    """The rule numbers of one run and its report."""
    steps = list(view.get("steps") or [])
    ats = [float(s["at"]) for s in steps if s.get("at")]
    start, end = (min(ats), max(ats)) if ats else (0.0, 0.0)
    first_draft = next(
        (float(s["at"]) for s in steps if s.get("state") == "done" and s.get("out") == "draft"),
        None,
    )
    checks = [s for s in steps if s.get("state") == "done" and s.get("out") == "verdict"]
    first_issues = None
    if checks:
        try:
            first_issues = len(json.loads(checks[0].get("preview") or "").get("issues") or [])
        except (ValueError, AttributeError):  # a preview is cut at its length
            first_issues = None
    loop_end = next((s.get("reason") for s in steps if s.get("event") == "loop_end"), None)
    busy: dict[str, float] = {}
    for m in meta.get("models") or []:  # the agents' model requests, per node
        busy[str(m.get("node") or "?")] = (
            busy.get(str(m.get("node") or "?"), 0) + (m.get("ms") or 0) / 1000
        )
    spans = _intervals(steps)
    for a, b, node in spans:
        if node:
            busy[node] = busy.get(node, 0) + (b - a)
    total, backed = int(meta.get("claims_total") or 0), int(meta.get("claims_backed") or 0)
    pool = meta.get("pool") or {}
    task = {
        "status": "done" if view.get("status") == "ok" else view.get("status"),
        "stop_reason": None,
    }
    return {
        "status": view.get("status"),
        "filed": bool(view.get("filed")),
        "wall_s": round(end - start),
        "first_draft_s": round(first_draft - start) if first_draft is not None else None,
        "sources": int(meta.get("sources") or 0),
        "hosts": len(meta.get("hosts") or []),
        "searches": int(meta.get("searches") or 0),
        "pages": int(meta.get("pages") or 0),
        "claims_total": total,
        "claims_backed": backed,
        "backed_share": round(backed / total, 3) if total else 0.0,
        "chapters": len(meta.get("chapters") or []),
        "chars": len(body),
        "complete": meta.get("complete"),
        "end_reason": meta.get("end_reason"),
        "first_check_issues": first_issues,
        "revisions": sum(1 for s in steps if s.get("b") == "revise" and s.get("state") == "done"),
        "loop_end": loop_end,
        "parts": pool.get("parts"),
        "parts_failed": len(pool.get("parts_failed") or []),
        "duplicate_reads": pool.get("duplicate_reads"),
        "nodes": sorted(busy),
        "busy_s": {k: round(v) for k, v in sorted(busy.items())},
        "gpu_s": round(sum(busy.values())),  # the run's cost in node (GPU) time
        "stages": stages(steps),
        "swaps": swaps(steps),
        "parallel_share": parallel_share(spans, start, end),
        "waits": sum(
            1 for s in steps if s.get("event") == "activity" and s.get("what") == "tools_wait"
        ),
        "floor": live_judge.judge_research(task, meta, body) if meta else ["no report was filed"],
    }


def blind(n: int, baseline: str, candidate: str, rng: random.Random) -> dict[str, str]:
    """Which program is A and which B for question ``n`` (shuffled, kept in the key)."""
    pair = [baseline, candidate]
    rng.shuffle(pair)
    return {"A": pair[0], "B": pair[1]}


def decide(
    results: dict[str, dict[str, dict[str, Any]]],
    key: dict[str, dict[str, str]],
    prefs: dict[str, str] | None,
    baseline: str,
    candidate: str,
) -> list[str]:
    """The rule to adopt the candidate, line by line, ending with ADOPT or KEEP (or OPEN when the
    reader's preferences are not given yet)."""
    both = [q for q, r in results.items() if baseline in r and candidate in r]
    if not both:
        return ["no question has both runs", "KEEP"]

    def total(name: str, field: str) -> float:
        return sum(float(results[q][name].get(field) or 0) for q in both)

    def share(name: str) -> float:
        claims = total(name, "claims_total")
        return total(name, "claims_backed") / claims if claims else 0.0

    lines, ok = [], True
    b_share, c_share = share(baseline), share(candidate)
    good = c_share >= b_share
    ok &= good
    lines.append(f"backed share {c_share:.2f} vs {b_share:.2f}: {'ok' if good else 'LOWER'}")
    for field in ("sources", "hosts"):
        b, c = total(baseline, field), total(candidate, field)
        ok &= c > b
        lines.append(f"{field} {c:.0f} vs {b:.0f}: {'ok' if c > b else 'NOT HIGHER'}")
    b, c = total(baseline, "wall_s"), total(candidate, "wall_s")
    ratio = c / b if b else float("inf")
    ok &= ratio <= MAX_TIME_RATIO
    lines.append(
        f"wall time {ratio:.2f}x (at most {MAX_TIME_RATIO}x): {'ok' if ratio <= MAX_TIME_RATIO else 'TOO SLOW'}"
    )
    if prefs is None:
        lines += ["reader's preferences: not given (--prefs)", "OPEN" if ok else "KEEP"]
        return lines
    won = sum(1 for q in both if key.get(q, {}).get(str(prefs.get(q, "")).upper()) == candidate)
    needed = PREFER_SHARE * len(both)
    ok &= won >= needed
    lines.append(
        f"reader prefers the candidate in {won} of {len(both)} (at least {needed:g}): {'ok' if won >= needed else 'NO'}"
    )
    lines.append("ADOPT" if ok else "KEEP")
    return lines


def avoided(r: dict[str, Any], avoid: Set[str]) -> list[str]:
    """The nodes of ``avoid`` that a run used."""
    return sorted(set(r.get("nodes") or ()) & avoid)


def table(
    results: dict[str, dict[str, dict[str, Any]]],
    baseline: str,
    candidate: str,
    avoid: Set[str] = frozenset(),
) -> str:
    cols = (
        "wall_s",
        "gpu_s",
        "first_draft_s",
        *NUMBERS,
        "backed_share",
        "revisions",
        "parts_failed",
        "parallel_share",
    )
    head = "q   program            " + " ".join(f"{c[:9]:>9}" for c in cols)
    out = [head, "-" * len(head)]
    for q in sorted(results):
        for name in (baseline, candidate):
            r = results[q].get(name)
            if r is None:
                continue
            cells = " ".join(f"{'-' if r.get(c) is None else r.get(c):>9}" for c in cols)
            out.append(f"{q:<3} {name[:18]:<18} {cells}")
            for p in r.get("floor") or []:
                out.append(f"      below the floor: {p}")
            if used := avoided(r, avoid):
                out.append(f"      used a node it must not: {', '.join(used)}")
    return "\n".join(out)


def stage_table(
    results: dict[str, dict[str, dict[str, Any]]], avoid: Set[str] = frozenset()
) -> str:
    """Where each run's time went (``stages``), its node time per node and its GPU seconds."""
    out: list[str] = []
    for q in sorted(results):
        for name, r in sorted(results[q].items()):
            if not isinstance(r, dict) or "wall_s" not in r:
                continue  # the judge's entry
            out.append(f"q{q} {name}: wall {r['wall_s']} s, GPU {r.get('gpu_s', '-')} s")
            out.append(f"  {'stage':<34} {'wall_s':>7} {'model_s':>8} {'waits':>6}")
            for st in r.get("stages") or []:
                out.append(
                    f"  {st['stage'][:34]:<34} {st['wall_s']:>7} {st['model_s']:>8} {st['waits']:>6}"
                )
            wall = r["wall_s"] or 1
            swapped = r.get("swaps") or {}
            for node, busy in (r.get("busy_s") or {}).items():
                out.append(
                    f"  node {node}: busy {busy} s ({busy / wall:.0%} of the wall time), "
                    f"model changes {swapped.get(node, 0)}"
                )
            if used := avoided(r, avoid):
                out.append(f"  used a node it must not: {', '.join(used)}")
    return "\n".join(out)


# --- the commands -------------------------------------------------------------------------------


def _args(argv: list[str], flags: dict[str, str]) -> tuple[list[str], dict[str, str]]:
    rest, opts, i = [], dict(flags), 0
    while i < len(argv):
        if argv[i].startswith("--"):
            name = argv[i][2:]
            if name == "judge":
                opts[name] = "1"
            else:
                opts[name] = argv[i + 1]
                i += 1
        else:
            rest.append(argv[i])
        i += 1
    return rest, opts


def _load(out: Path) -> tuple[dict[str, dict[str, dict[str, Any]]], dict[str, dict[str, str]]]:
    path = out / "results.json"
    results = json.loads(path.read_text()) if path.exists() else {}
    key_path = out / "key.json"
    _fill(out, results)
    return results, (json.loads(key_path.read_text()) if key_path.exists() else {})


def _fill(out: Path, results: dict[str, dict[str, dict[str, Any]]]) -> None:
    """Give runs measured before ``stages``, ``swaps`` and ``gpu_s`` existed those numbers: the GPU
    seconds from their node time, the rest from the steps their ``qNN-NAME.json`` file kept."""
    for q, runs in results.items():
        for name, r in runs.items():
            if not isinstance(r, dict) or "wall_s" not in r:
                continue  # the judge's entry
            if "gpu_s" not in r and r.get("busy_s"):
                r["gpu_s"] = round(sum(r["busy_s"].values()))
            raw = out / f"q{q}-{name}.json"
            if "stages" in r or not raw.exists():
                continue
            steps = list((json.loads(raw.read_text()).get("view") or {}).get("steps") or [])
            r["stages"], r["swaps"] = stages(steps), swaps(steps)


def _avoid(opts: dict[str, str]) -> frozenset[str]:
    return frozenset(x.strip() for x in opts.get("avoid", "").split(",") if x.strip())


def cmd_run(questions_file: str, opts: dict[str, str]) -> int:
    questions = json.loads(Path(questions_file).read_text())
    if not isinstance(questions, list) or not all(
        isinstance(q, str) and q.strip() for q in questions
    ):
        sys.exit("the question list is a JSON list of texts")
    baseline, candidate = opts["baseline"], opts["candidate"]
    out = Path(opts["out"]).expanduser()
    (out / "pairs").mkdir(parents=True, exist_ok=True)
    only = {int(x) for x in opts["only"].split(",")} if opts.get("only") else None
    results, key = _load(out)
    rng = random.Random()  # noqa: S311 - the order of a blind pair, not security
    for n, question in enumerate(questions, 1):
        if only and n not in only:
            continue
        q = f"{n:02d}"
        order = [baseline, candidate] if n % 2 else [candidate, baseline]
        texts: dict[str, str] = {}
        for name in order:
            print(f"q{q} {name}: {question[:70]}", flush=True)
            view = run_program(
                {"name": name, "inputs": {"question": question}}, int(opts["minutes"])
            )
            meta, body = report_of(view)
            (out / f"q{q}-{name}.json").write_text(
                json.dumps({"view": view, "meta": meta}, indent=1)
            )
            results.setdefault(q, {})[name] = measure(view, meta, body)
            if used := avoided(results[q][name], _avoid(opts)):
                print(f"  WARNING: the run used {', '.join(used)}", flush=True)
            texts[name] = body
            (out / "results.json").write_text(json.dumps(results, indent=1))
        key[q] = blind(n, baseline, candidate, rng)
        pair = out / "pairs" / f"q{q}"
        pair.mkdir(exist_ok=True)
        (pair / "question.txt").write_text(question + "\n")
        for letter, name in key[q].items():
            (pair / f"{letter}.md").write_text(texts.get(name, ""))
        (out / "key.json").write_text(json.dumps(key, indent=1))
        if opts.get("judge") and all(texts.get(x) for x in key[q].values()):
            inputs = {"a": texts[key[q]["A"]], "b": texts[key[q]["B"]], "question": question}
            view = run_program({"program": JUDGE, "inputs": inputs}, 30)
            c = (view.get("variables") or {}).get("c") or {}
            won = "A" if c.get("text") == inputs["a"] else "B"
            tie = any("no answer won both rounds" in d for d in c.get("differences") or [])
            results[q]["judge"] = {"winner": "=" if tie else key[q][won]}
            (out / "results.json").write_text(json.dumps(results, indent=1))
    print(table(results, baseline, candidate, _avoid(opts)))
    print("\n".join(decide(results, key, None, baseline, candidate)))
    print(f"\nblind pairs in {out / 'pairs'}; the key is {out / 'key.json'}")
    return 0


def cmd_table(out_dir: str, opts: dict[str, str]) -> int:
    out = Path(out_dir).expanduser()
    results, key = _load(out)
    prefs = json.loads(Path(opts["prefs"]).read_text()) if opts.get("prefs") else None
    baseline, candidate = opts["baseline"], opts["candidate"]
    print(table(results, baseline, candidate, _avoid(opts)))
    judged = [r["judge"]["winner"] for r in results.values() if "judge" in r]
    if judged:
        print(
            f"judge (apart from the rule score): candidate {judged.count(candidate)}, "
            f"baseline {judged.count(baseline)}, ties {judged.count('=')}"
        )
    print("\n".join(decide(results, key, prefs, baseline, candidate)))
    return 0


def main(argv: list[str]) -> int:
    defaults = {
        "baseline": "research_report",
        "candidate": "research_team",
        "out": str(OUT),
        "minutes": "90",
    }
    rest, opts = _args(argv[1:], defaults)
    if len(rest) == 2 and rest[0] == "run":
        return cmd_run(rest[1], opts)
    if len(rest) == 2 and rest[0] == "table":
        return cmd_table(rest[1], opts)
    if len(rest) == 2 and rest[0] == "stages":
        results, _key = _load(Path(rest[1]).expanduser())
        if not results:
            sys.exit(f"no results.json in {rest[1]}")
        print(stage_table(results, _avoid(opts)))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
