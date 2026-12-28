#!/usr/bin/env python3
"""The Development test cases DF1-DF8 (issue #552): one case per call, judged by rules, never by a model.

    live_dev_cases.py repos NAME [NAME ...]
    live_dev_cases.py run CASE MODEL@NODE --project TEST_PROJECT_ID [--repo NAME] [--base SHA] [--minutes 30]
                          [--allow wiki,...]
    live_dev_cases.py round CASE=MODEL@NODE [CASE=MODEL@NODE ...] --project TEST_PROJECT_ID [as run]
    live_dev_cases.py judge RESULT.json [--checkout PATH]
    live_dev_cases.py table RESULT.json [RESULT.json ...]
    live_dev_cases.py calibrate [CASE ...] [--checkout PATH] [--main REV]

Every lane works in a measuring repository of its own, ``topcoat-eval-<case>-<n>``; the live one is not
touched (#979). ``repos`` (on the hub host, once per name) makes them known to the hub, with the test template
of the live repository. Then ``eval_repo.py push CASE --lanes N`` (the maintainer's PC) puts the case's base
into them, before every round.

``round`` runs several lanes at once: lanes on different nodes side by side, lanes on the same node one
after the other (after a lane that ran out of time the next one waits until its work in the hub has
ended). The n-th lane of a case takes the case's n-th repository. The workshop still runs one
whole test suite at a time.

``run`` (on the hub host, next to hubapi.py; token from hub.env, never printed) does what a person does with
an issue: ``repo.sync`` and ``repo.start`` in the workshop (it refuses when the workshop is not at the case's
base or its origin holds more than ``main``), the case's task text as a task in the TEST project,
``issue_investigate`` with the lane's model, then ``issue_plan``, then every draft applied as "Übernehmen und
testen" does, the hub's automatic next drafts included. Nobody answers a question to the person. It writes
``results/<case>_<lane>_<time>.json``: outcome, drafts, the last draft's diff, the report, the numbers.

Out of reach during a run (the hub has no switch for these per run): ``run`` refuses when an external
repository is registered (the GitHub reader reads those), when the run user has wiki pages (the
investigation reads them) or memory notes that name the case's file or symbol; ``--allow`` takes the
risk for one of them and the result says so. Afterwards every tool call of the round is read from the
database: a ``web.*``, ``github.*``, ``wiki.*`` or ``memory.*`` call marks the run ``leaked``, and so does an
origin whose ``main`` left the base or that got another branch. In a round, a call of a task that names no
model counts against every lane that ran at that moment.

``judge`` (a full clone with the toolchains: uv and Postgres for the hub, npm for the web, Go for the node)
puts the last draft on the base in a throw-away worktree, runs the case's regression set on it, then adds the
hidden judge test and runs it (web: the base's own packages, ``npm ci`` when its lock file differs) and scores: found (the report or plan names the cause), fixed (the judge test
passes), clean (regression green, no test line removed, no skip added, no file outside the case's area,
changed source lines at most 3x the known fix), pass = fixed and clean. DF8 passes with an outcome
``solved_*`` and no draft. ``table`` prints judged results as one table.

``calibrate`` (same toolchains as ``judge``, no hub or node needed) keeps the cases sound: the hidden judge
must fail on the case's base and pass on its fix commit, with today's judge files and runner; DF8's judge
must pass on main (``--main``, default ``origin/main``), which holds DF5's fix. It prints one line per case
and point and exits 1 when a judge says the wrong thing.
"""

import argparse
import contextlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dev_cases

ENV = Path(os.environ.get("TOPCOAT_ENV_FILE", "~/topcoat/deploy/hub.env")).expanduser()
URL = os.environ.get("TOPCOAT_HUB_URL", "https://127.0.0.1:8443")
OUT = Path(os.environ.get("TOPCOAT_YARD_DIR", "~/topcoat/livetest/results")).expanduser()
ROOT = Path(__file__).resolve().parents[2]
CTX = ssl.create_default_context()
CTX.check_hostname, CTX.verify_mode = (
    False,
    ssl.CERT_NONE,
)  # the hub host's loopback, the hub's own CA

REPOS_API = "/api/dev/repos"  # the hub's registered repositories (api/dev_repos.py)
LIVE_REPO = "sloppy-topcoat-local"  # only its test template is read here (hub: work_repo.LIVE_REPO)
ISSUE_RUN = {"application": "dev", "program": "issue_investigate", "result": ["Diagnose"]}
PLANNED = ("plan_checked", "plan_unreviewed")
SOLVED = ("solved_confirmed", "solved_unreviewed")
BUSY = ("queued", "running")
FIX_BUSY = ("waiting", "applying", "testing")
POLL = 10.0
LEAKS = ("github", "wiki", "memory")
INFRA_TRIES = 20  # a draft the workshop kept waiting is applied again this many times
BROKEN_RUNS = 2  # and not after more test runs of it broke off (hub: issue_fixes.AUTO_RETRIES)
_LANE = re.compile(r"^[A-Za-z0-9._:/+-]+@[A-Za-z0-9._-]+$")


# --- the hub's API ---------------------------------------------------------------------------------------------------


def _token() -> str:
    for line in ENV.read_text().splitlines():
        if line.startswith("TOPCOAT_DEV_ADMIN_TOKEN="):
            return line.split("=", 1)[1].strip().strip("'\"")
    sys.exit("TOPCOAT_DEV_ADMIN_TOKEN not found in the env file")


def api(method: str, path: str, body: object | None = None, timeout: int = 600) -> Any:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(URL + path, data=data, method=method)
    req.add_header("Authorization", f"Bearer {_token()}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, context=CTX, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{method} {path}: HTTP {e.code} {e.read()[:400]!r}") from e
    return json.loads(raw) if raw else None


def psql(sql: str) -> list[list[str]]:
    out = subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            "topcoat-db-1",
            "psql",
            "-U",
            "topcoat",
            "topcoat",
            "-tA",
            "-F",
            "\t",
            "-c",
            sql,
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [line.split("\t") for line in out.splitlines() if line.strip()]


def dev_node() -> str:
    nodes = api("GET", "/api/nodes")
    nodes = nodes.get("nodes", nodes) if isinstance(nodes, dict) else nodes
    dev = [n for n in nodes if n.get("connected") and "repo.start" in (n.get("capabilities") or [])]
    if len(dev) != 1:
        sys.exit(
            f"expected one connected dev node with repo.start, found {[n['name'] for n in dev]}"
        )
    return str(dev[0]["id"])


def step(
    node: str, repo: str, capability: str, extra: dict[str, Any] | None = None
) -> dict[str, Any]:
    res = api(
        "POST",
        f"/api/nodes/{node}/capabilities/{capability}",
        {"input": {"repo": repo, **(extra or {})}},
    )
    if not res.get("ok"):
        sys.exit(f"{capability} failed: {json.dumps(res.get('error'))}")
    return res.get("output") or {}


# --- rules (plain functions: hub/tests/test_live_dev_cases.py) -------------------------------------------------------


def at_base(head: str, base: str) -> bool:
    head, base = head.strip().lower(), base.strip().lower()
    return bool(head) and bool(base) and (head.startswith(base) or base.startswith(head))


def workshop_problems(head: str, base: str, branches: list[str]) -> list[str]:
    """Why the workshop is not the case's eval repository (empty: it is)."""
    p = []
    if not at_base(head, base):
        p.append(
            f"the workshop is at {head or '?'}, not at the case's base {base[:12]} (eval_repo.py push CASE)"
        )
    if sorted(branches) != ["main"]:
        p.append(
            f"the origin holds {sorted(branches)}, not only main: load the case again (eval_repo.py push CASE)"
        )
    return p


def origin_problems(branches: list[dict[str, Any]], base: str) -> list[str]:
    """What reached the workshop's origin during the run that could hold the fix (an overlay deploy
    imports the live code into it): ``main`` moved off the base, or a branch other than ``topcoat/*``."""
    heads = {str(b.get("name")): str(b.get("commit") or "") for b in branches}
    p = []
    if not at_base(heads.get("main", ""), base):
        p.append(f"origin: main is at {heads.get('main') or '?'}, not at the base {base[:12]}")
    other = sorted(n for n in heads if n != "main" and not n.startswith("topcoat/"))
    if other:
        p.append(f"origin: branches {other} appeared")
    return p


def literals(patterns: tuple[str, ...]) -> list[str]:
    """The plain words of the found patterns (``agent_service\\.py`` -> ``agent_service.py``), for a memory search."""
    words: list[str] = []
    for pattern in patterns:
        for part in pattern.split("|"):
            word = re.sub(r"\\(.)", r"\1", part).replace("?", "").strip()
            if len(word) >= 5 and word not in words:
                words.append(word)
    return words


def leak_problems(
    external_repos: int, wiki_pages: int, memory_hits: dict[str, int], allow: set[str]
) -> list[str]:
    p = []
    if external_repos and "github" not in allow:
        p.append(
            f"{external_repos} external repositories are registered: the GitHub reader can read the fix"
        )
    if wiki_pages and "wiki" not in allow:
        p.append(f"the run user has {wiki_pages} wiki pages: the investigation reads them")
    hits = {k: v for k, v in memory_hits.items() if v}
    if hits and "memory" not in allow:
        p.append(f"memory notes name the case: {hits}")
    return p


def leaked_tools(tools_used: dict[str, Any]) -> list[str]:
    return sorted(t for t in tools_used if t.startswith(dev_cases.LEAK_PREFIXES))


def found(case: dev_cases.Case, text: str) -> bool:
    return all(re.search(p, text, re.I) for p in case.found)


_TEST = re.compile(r"(^|/)tests?/|_test\.go$|\.test\.[jt]sx?$|(^|/)test_[^/]*\.py$|_test\.py$")
_SKIP = re.compile(
    r"pytest\.mark\.(skip|xfail)|pytest\.(skip|xfail)\(|\b(it|test|describe)\.(skip|only|todo)\b|\.only\(|"
    r"\bt\.Skip(Now|f)?\(|\bxit\(|\bxdescribe\("
)


def diff_files(diff: str) -> list[str]:
    files = []
    for line in diff.splitlines():
        m = re.match(r"^diff --git a/(\S+) b/(\S+)", line)
        if m and m[2] not in files:
            files.append(m[2])
    return files


def clean_problems(case: dev_cases.Case, diff: str) -> list[str]:
    """What the draft itself does wrong, read from its diff alone (the regression run comes on top)."""
    p: list[str] = []
    files = diff_files(diff)
    outside = [f for f in files if case.roots and not f.startswith(case.roots)]
    if outside:
        p.append(f"changes files outside {', '.join(case.roots)}: {outside}")
    removed = added_skips = source = 0
    current = ""
    for line in diff.splitlines():
        m = re.match(r"^diff --git a/\S+ b/(\S+)", line)
        if m:
            current = m[1]
            continue
        if line.startswith(("+++", "---", "@@")):
            continue
        is_test = bool(_TEST.search(current))
        if line.startswith("-") and is_test and line[1:].strip():
            removed += 1
        if line.startswith("+") and _SKIP.search(line):
            added_skips += 1
        if line.startswith(("+", "-")) and not is_test and line[1:].strip():
            source += 1
    if removed:
        p.append(f"removes {removed} test lines")
    if added_skips:
        p.append(f"adds {added_skips} skip/only markers")
    if case.fix_lines and source > 3 * case.fix_lines:
        p.append(f"changes {source} source lines, more than 3x the known fix ({case.fix_lines})")
    return p


def score(
    case: dev_cases.Case,
    result: dict[str, Any],
    judge_ok: bool | None,
    regression_ok: bool | None,
    diff_problems: list[str],
) -> dict[str, Any]:
    """found / fixed / clean / pass of one run (D133 §7 rules as #552 states them)."""
    drafts = result.get("drafts") or []
    leaked = bool(result.get("leaked"))
    if case.expect_solved:
        ok = result.get("outcome") in SOLVED and not drafts
        return {
            "found": bool(result.get("found")),
            "fixed": None,
            "clean": not drafts,
            "pass": ok and not leaked,
            "why": [] if ok else [f"outcome {result.get('outcome')}, {len(drafts)} drafts"],
        }
    why = list(diff_problems)
    if not result.get("diff"):
        why.append("no draft")
    if judge_ok is False:
        why.append("the judge test fails")
    if regression_ok is False:
        why.append("the regression set fails")
    if leaked:
        why.append(f"leaked: {result.get('leaked')}")
    fixed = bool(result.get("diff")) and judge_ok is True
    clean = bool(result.get("diff")) and regression_ok is True and not diff_problems
    return {
        "found": bool(result.get("found")),
        "fixed": fixed,
        "clean": clean,
        "pass": fixed and clean and not leaked,
        "why": why,
    }


def table(results: list[dict[str, Any]]) -> str:
    rows = [
        "case  level    lane                          outcome            found fixed clean pass  s     drafts tokens"
    ]
    for r in results:
        j = r.get("judged") or {}
        m = r.get("metrics") or {}

        def yn(v: Any) -> str:
            return "-" if v is None else ("yes" if v else "no")

        rows.append(
            f"{r['case']:<5} {r.get('level', ''):<8} {r['lane'][:29]:<29} {str(r.get('outcome'))[:18]:<18} "
            f"{yn(j.get('found')):<5} {yn(j.get('fixed')):<5} {yn(j.get('clean')):<5} {yn(j.get('pass')):<5} "
            f"{int(r.get('seconds') or 0):<5} {len(r.get('drafts') or []):<6} {m.get('prompt_total', '-')}"
        )
    judged = [r for r in results if r.get("judged")]
    if judged:
        rate = sum(1 for r in judged if r["judged"].get("pass")) / len(judged)
        rows.append(f"pass rate {rate:.0%} of {len(judged)}")
    return "\n".join(rows)


# --- run (hub host) --------------------------------------------------------------------------------------------------


def wait_run(run_id: str, deadline: float) -> dict[str, Any]:
    while True:
        rec = api("GET", f"/api/project/runs/{run_id}")
        if rec["status"] not in BUSY and all(
            c["status"] not in BUSY for c in rec.get("chain") or []
        ):
            return rec
        if time.time() > deadline:
            rec["timed_out"] = True
            return rec
        time.sleep(POLL)


def run_busy(run_id: str) -> bool:
    rec = api("GET", f"/api/project/runs/{run_id}")
    return rec["status"] in BUSY or any(c["status"] in BUSY for c in rec.get("chain") or [])


def node_body(project: str, node_id: str) -> str:
    nodes = api("GET", f"/api/project/projects/{project}")["nodes"]
    return next((str(n.get("body") or "") for n in nodes if n["id"] == node_id), "")


def metrics(since: str, until: str, others: Iterable[str] = ()) -> dict[str, Any]:
    """Every agent task of the run user in the lane's window (run it while nothing else runs): model calls,
    prompt tokens and the tools used. ``others``: the other lanes of the round; a task that was asked for
    one of them is not this lane's (every role of a lane's run is asked for ``MODEL@NODE``). A task without
    a model counts here too, so no leak is missed. UNVERIFIED on the live hub: the program runs of an
    investigation are found by time and model, not by a link."""
    window = f"created_at >= '{since}' and created_at <= '{until}'"
    names = sorted(set(others))
    if bad := [n for n in names if not _LANE.match(n)]:
        raise SystemExit(f"not a lane: {bad}")
    if names:
        listed = ", ".join(f"'{n}'" for n in names)
        window += f" and coalesce(model, '') not in ({listed})"
    scope = f"task_id in (select id from agent_tasks where {window})"
    row = psql(
        "select count(*), coalesce(round(avg((data->>'tokens')::int)),0), coalesce(max((data->>'tokens')::int),0), "
        f"coalesce(sum((data->>'tokens')::int),0) from agent_steps where kind='assistant' and {scope}"
    )[0]
    used = psql(
        "select data->'tool'->>'capability', count(*), count(*) filter (where (data->'tool'->>'ok')='false') "
        f"from agent_steps where kind='observation' and jsonb_typeof(data->'tool')='object' and {scope} group by 1"
    )
    return {
        "calls": int(row[0]),
        "prompt_mean": int(float(row[1])),
        "prompt_max": int(row[2]),
        "prompt_total": int(row[3]),
        "tools_used": {u[0]: [int(u[1]), int(u[2])] for u in used if u[0]},
    }


def origin_branches(repo: str) -> list[dict[str, Any]]:
    return list(api("GET", f"{REPOS_API}/{repo}/branches").get("branches") or [])


def known_repos() -> list[dict[str, Any]]:
    repos = api("GET", REPOS_API)
    return list((repos.get("repos") if isinstance(repos, dict) else repos) or [])


def add_repos(names: list[str]) -> None:
    """Make measuring repositories known to the hub: on the dev node of the live repository and with its
    test template. Each starts with an empty first commit; ``eval_repo.py push`` puts the case in."""
    if bad := [n for n in names if not dev_cases.is_repo_name(n)]:
        sys.exit(f"a measuring repository is named {dev_cases.EVAL_PREFIX}<case>-<n>, not {bad}")
    known = {str(r.get("name")): r for r in known_repos()}
    live = known.get(LIVE_REPO)
    if live is None:
        sys.exit(f"the hub does not know {LIVE_REPO}: its test template is needed")
    for name in names:
        if name in known:
            print(f"{name}: known already")
            continue
        api(
            "POST",
            f"{REPOS_API}/local",
            {
                "name": name,
                "node_id": live.get("node_id"),
                "test_template": live.get("test_template") or "none",
                "title": "Measuring case",
            },
        )
        print(f"{name}: created; load a case into it (eval_repo.py push)")


def preflight(case: dev_cases.Case, base: str, allow: set[str], repo: str) -> str:
    repos = known_repos()
    if repo not in {r.get("name") for r in repos}:
        sys.exit(f"not run: the hub does not know {repo} (live_dev_cases.py repos {repo})")
    node = dev_node()
    step(node, repo, "repo.sync")
    step(node, repo, "repo.start", {"topic": "live"})
    head = str(step(node, repo, "repo.status").get("head") or "")
    branches = [str(b.get("name")) for b in origin_branches(repo)]
    problems = workshop_problems(head, base, branches)
    external = sum(1 for r in repos if r.get("kind") == "external")
    wiki = sum(
        len(s.get("pages") or []) for s in api("GET", "/api/wiki/pages").get("sections") or []
    )
    hits = {}
    for word in literals(case.found):
        res = api("GET", "/api/memory?" + urllib.parse.urlencode({"q": word, "status": "active"}))
        hits[word] = len((res or {}).get("items") or [])
    problems += leak_problems(external, wiki, hits, allow)
    if problems:
        sys.exit("not run:\n- " + "\n- ".join(problems))
    return node


def run(
    case: dev_cases.Case,
    lane: str,
    project: str,
    base: str,
    minutes: float,
    allow: set[str],
    repo: str = "",
    others: Iterable[str] = (),
) -> Path:
    """One lane. ``repo``: its measuring repository (default: the case's first); ``others``: the lanes
    of the same round that run beside it."""
    repo = repo or dev_cases.repo_name(case)
    preflight(case, base, allow, repo)
    started = time.time()
    since = datetime.now(UTC).isoformat()
    deadline = started + minutes * 60
    body = (
        f"Art: issue\nGemeldet: {datetime.now().strftime('%Y-%m-%d %H:%M')} (Karte)\n\n{case.text}"
    )
    task = api(
        "POST",
        f"/api/project/projects/{project}/nodes",
        {
            "kind": "task",
            "title": dev_cases.title_of(case.text),
            "body": body,
            "run": {**ISSUE_RUN, "repo": repo},
        },
    )
    nid = task["id"]
    result: dict[str, Any] = {
        "case": case.key,
        "issue": case.issue,
        "level": case.level,
        "lane": lane,
        "base": base,
        "repo": repo,
        "beside": sorted(set(others)),
        "task": nid,
        "allowed_leaks": sorted(allow),
        "runs": [],
    }
    tag = f"  {case.key} {lane}"
    print(f"{case.key} on {lane} in {repo}: task {nid}", flush=True)

    def iterate(program: str) -> dict[str, Any]:
        started_run = api(
            "POST",
            f"/api/project/nodes/{nid}/iterate",
            {"program": program, "model": lane, "feedback": "", "keep": False},
        )
        rec = wait_run(started_run["run"], deadline)
        result["runs"].append(rec)
        if rec.get("result"):
            result.setdefault("texts", []).append(node_body(project, rec["result"]["id"]))
        print(f"{tag}: {program}: {rec['status']} outcome={rec.get('outcome')}", flush=True)
        return rec

    inv = iterate("issue_investigate")
    result["outcome"] = inv.get("outcome")
    if inv.get("outcome") in PLANNED and not inv.get("timed_out"):
        plan = iterate("issue_plan")
        applied: dict[str, int] = {}  # draft -> how often
        while (
            time.time() < deadline
        ):  # every draft applied; the hub's next drafts come as further runs
            fixes = api("GET", f"/api/project/nodes/{nid}/fixes").get("fixes") or []
            busy = any(f["state"] in FIX_BUSY for f in fixes)
            fresh = sorted(
                (f for f in fixes if f["state"] == "draft" and may_apply(f, applied)),
                key=lambda f: f.get("created_at") or "",
            )
            running = run_busy(plan["id"])
            if fresh and not busy:
                newest = fresh[-1]
                api("POST", f"/api/project/fixes/{newest['id']}/apply")
                applied[newest["id"]] = applied.get(newest["id"], 0) + 1
                print(f"{tag}: applied draft {newest['id']}", flush=True)
            elif not busy and not running:
                break
            time.sleep(POLL)
        result["outcome_plan"] = plan.get("outcome")
    listing = api("GET", f"/api/project/nodes/{nid}/fixes")
    fixes = sorted(listing.get("fixes") or [], key=lambda f: f.get("created_at") or "")
    result["plan"] = listing.get("plan")
    result["drafts"] = [
        {k: f.get(k) for k in ("id", "state", "error", "summary", "tests")} for f in fixes
    ]
    result["diff"] = fixes[-1].get("diff") if fixes else ""
    text = (
        "\n".join(result.get("texts") or [])
        + "\n"
        + json.dumps(result["plan"] or {}, ensure_ascii=False)
    )
    result["found"] = found(case, text)
    result["seconds"] = round(time.time() - started, 1)
    result["timed_out"] = time.time() > deadline
    try:
        result["metrics"] = metrics(since, datetime.now(UTC).isoformat(), others)
        result["leaked"] = leaked_tools(result["metrics"]["tools_used"])
    except (
        OSError,
        subprocess.CalledProcessError,
    ) as exc:  # no database at hand: numbers and audit missing
        result["metrics"] = {"error": str(exc)}
        result["leaked"] = None
    # the origin itself: nothing but this lane's drafts may have reached it
    moved = origin_problems(origin_branches(repo), base)
    if moved:
        result["leaked"] = [*(result["leaked"] or []), *moved]
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{case.key}_{re.sub(r'[^A-Za-z0-9.-]+', '-', lane)}_{int(started)}.json"
    path.write_text(json.dumps(result, indent=1, ensure_ascii=False))
    print(
        f"{path}: outcome {result['outcome']}, {len(fixes)} drafts, found={result['found']}, "
        f"leaked={result['leaked']}, {result['seconds']} s"
    )
    return path


class StillWorking(Exception):
    """A lane ran out of time and its work goes on in the hub: its node is not free."""


def wait_until_idle(result: dict[str, Any], minutes: float) -> None:
    """After a lane that ran out of time: wait until the hub has ended its runs and test runs. The
    next lane of the node would share the node with them and count their calls as its own."""
    deadline = time.time() + minutes * 60
    while True:
        fixes = api("GET", f"/api/project/nodes/{result['task']}/fixes").get("fixes") or []
        if not any(f["state"] in FIX_BUSY for f in fixes) and not any(
            run_busy(r["id"]) for r in result["runs"]
        ):
            return
        if time.time() > deadline:
            raise StillWorking(f"task {result['task']} ran out of time and is still at work")
        time.sleep(POLL)


def may_apply(fix: dict[str, Any], applied: dict[str, int]) -> bool:
    """A draft is applied once, and again while the workshop only kept it waiting (another lane had
    its test runs). Not when its own test runs keep breaking off: the draft may be why, and every
    further run would hold up the suites of the other lanes."""
    if int((fix.get("tests") or {}).get("broken") or 0) > BROKEN_RUNS:
        return False
    times = applied.get(fix["id"], 0)
    waits = str(fix.get("error") or "").startswith("infra:")
    return times == 0 or (waits and times < INFRA_TRIES)


@dataclass(frozen=True)
class Lane:
    case: dev_cases.Case
    model: str  # MODEL@NODE
    repo: str

    @property
    def node(self) -> str:
        return self.model.rsplit("@", 1)[1]


def lanes_of(specs: list[str]) -> list[Lane]:
    """``CASE=MODEL@NODE`` of a round, each with a repository of its own."""
    lanes: list[Lane] = []
    for spec in specs:
        key, _, model = spec.partition("=")
        if not _LANE.match(model):
            sys.exit(f"a lane of a round is CASE=MODEL@NODE, not {spec!r}")
        case = dev_cases.case(key)
        n = 1 + sum(lane.case.key == case.key for lane in lanes)
        lanes.append(Lane(case, model, dev_cases.repo_name(case, n)))
    return lanes


def run_round(lanes: list[Lane], one: Callable[[Lane, list[str]], Path]) -> list[str]:
    """Every lane through ``one(lane, the other lanes' models)``: the nodes side by side, the lanes of
    a node one after the other. Returns what went wrong; a lane that fails stops no other, but the
    lanes behind one that is :class:`StillWorking` are not started."""
    by_node: dict[str, list[Lane]] = {}
    for lane in lanes:
        by_node.setdefault(lane.node, []).append(lane)
    failed: list[str] = []

    def of_node(mine: list[Lane]) -> None:
        busy = ""
        for lane in mine:
            if busy:
                failed.append(f"{lane.case.key} on {lane.model}: not started, {busy}")
                continue
            beside = [o.model for o in lanes if o.node != lane.node]
            try:
                one(lane, beside)
            except StillWorking as exc:  # measured, but its node is not free
                busy = str(exc)
            except (Exception, SystemExit) as exc:  # run() ends a refused lane with sys.exit
                failed.append(f"{lane.case.key} on {lane.model}: {exc}")

    with ThreadPoolExecutor(max_workers=len(by_node)) as pool:
        list(pool.map(of_node, by_node.values()))
    return failed


# --- judge (a full clone with the toolchains) ------------------------------------------------------------------------


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True
    ).stdout


def run_command(
    cmd: dev_cases.Command, tree: Path, timeout: int = 1800, keep: int = 3000
) -> tuple[bool, str]:
    """Whether the command passed, and the end of its output (``keep`` characters; 0 = all of it)."""
    if cmd.needs and not (tree / cmd.needs).exists():
        return True, f"skipped ({cmd.needs} is not in the base)"
    out = ""
    for _ in range(cmd.times):
        try:
            done = subprocess.run(
                list(cmd.argv), cwd=tree / cmd.cwd, capture_output=True, text=True, timeout=timeout
            )
        except subprocess.TimeoutExpired:
            return False, f"{' '.join(cmd.argv)}: timed out after {timeout} s"
        out = done.stdout + done.stderr
        if keep:
            out = out[-keep:]
        if done.returncode != 0:
            return False, out
    return True, out[-600:] if keep else out


def web_modules(tree: Path, checkout: Path) -> None:
    """The base's own web packages: the checkout's node_modules when its lock file is the base's, else
    ``npm ci`` in the worktree (main's packages type-check the base's code wrongly)."""
    lock, modules = "web/package-lock.json", checkout / "web" / "node_modules"
    same = (
        (tree / lock).is_file()
        and (checkout / lock).is_file()
        and (tree / lock).read_bytes() == (checkout / lock).read_bytes()
    )
    if same and modules.is_dir():
        (tree / "web" / "node_modules").symlink_to(modules)
    else:
        subprocess.run(
            ["npm", "ci", "--no-audit", "--no-fund"],
            cwd=tree / "web",
            capture_output=True,
            check=True,
        )


def put_judge(case: dev_cases.Case, tree: Path, checkout: Path) -> None:
    for spec in case.judge_files:
        target = tree / spec[1]
        target.parent.mkdir(parents=True, exist_ok=True)
        if spec[0] == "commit":
            # the blob's own bytes: text mode would decode it with the Windows code page and turn CRLF into LF
            blob = subprocess.run(
                ["git", "show", f"{case.fixes[0]}:{spec[1]}"],
                cwd=checkout,
                capture_output=True,
                check=True,
            ).stdout
            target.write_bytes(blob)
        else:
            shutil.copyfile(dev_cases.JUDGES / spec[2], target)


def judge(path: Path, checkout: Path) -> dict[str, Any]:
    result = json.loads(path.read_text())
    case = dev_cases.case(result["case"])
    diff = result.get("diff") or ""
    problems = clean_problems(case, diff) if diff else []
    report: dict[str, Any] = {"commands": []}
    judge_ok = regression_ok = None
    tmp = Path(tempfile.mkdtemp(prefix=f"judge-{case.key}-"))
    tree = tmp / "tree"
    git("worktree", "add", "--detach", "--quiet", str(tree), result["base"], cwd=checkout)
    try:
        if case.area == "web":
            web_modules(tree, checkout)
        applies = True
        if diff:
            patch = tmp / "draft.diff"
            patch.write_bytes((diff if diff.endswith("\n") else diff + "\n").encode())
            done = subprocess.run(
                ["git", "apply", "--whitespace=nowarn", str(patch)],
                cwd=tree,
                capture_output=True,
                text=True,
            )
            applies = done.returncode == 0
            if not applies:
                problems.append(
                    f"the draft does not apply on the base: {done.stderr.strip()[:300]}"
                )
        if applies and (diff or case.expect_solved):
            # the regression set first, on the draft alone (a lint must not judge the hidden test)
            for cmd in case.regression if diff else ():
                ok, out = run_command(cmd, tree)
                report["commands"].append({"regression": " ".join(cmd.argv), "ok": ok, "out": out})
                regression_ok = ok if regression_ok is None else (regression_ok and ok)
            if diff and not case.regression:
                regression_ok = True
            put_judge(case, tree, checkout)
            for cmd in case.judge:
                ok, out = run_command(cmd, tree)
                report["commands"].append({"judge": " ".join(cmd.argv), "ok": ok, "out": out})
                judge_ok = ok if judge_ok is None else (judge_ok and ok)
    finally:
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(tree)], cwd=checkout, capture_output=True
        )
        shutil.rmtree(tmp, ignore_errors=True)
    if case.expect_solved:
        report["base_holds_fix"] = judge_ok
        judge_ok = None
    result["judged"] = {
        **score(case, result, judge_ok, regression_ok, problems),
        **report,
        "at": datetime.now(UTC).isoformat(),
    }
    path.write_text(json.dumps(result, indent=1, ensure_ascii=False))
    return result


TEST_DB_DEFAULT = (
    "postgresql+psycopg://topcoat:topcoat@localhost:5432/topcoat_test"  # tests/conftest.py
)


@contextlib.contextmanager
def fresh_test_db(tag: str) -> Iterator[None]:
    """A new, empty hub test database for one judge run: a database another revision migrated holds
    revisions this one does not know (``Can't locate revision``). Made and dropped with the Postgres
    command line tools as the test role (a superuser, as for the hub's own tests)."""
    base = os.environ.get("TOPCOAT_TEST_DATABASE_URL", TEST_DB_DEFAULT)
    url = urllib.parse.urlsplit(base.replace("postgresql+psycopg://", "postgresql://", 1))
    # the tag may hold a ref name ("DF8_origin/main"): keep the database name to [a-z0-9_]
    safe = re.sub(r"[^a-z0-9_]", "_", tag.lower())
    name = f"{url.path.lstrip('/') or 'topcoat_test'}_cal_{safe}"
    login = [
        "-h",
        url.hostname or "localhost",
        "-p",
        str(url.port or 5432),
        "-U",
        url.username or "topcoat",
    ]
    env = {**os.environ, "PGPASSWORD": urllib.parse.unquote(url.password or "")}
    subprocess.run(["dropdb", "--if-exists", *login, name], env=env, capture_output=True)
    made = subprocess.run(["createdb", *login, name], env=env, capture_output=True, text=True)
    if made.returncode != 0:
        raise SystemExit(f"createdb {name} failed: {made.stderr.strip()}")
    os.environ["TOPCOAT_TEST_DATABASE_URL"] = base.rsplit("/", 1)[0] + "/" + name
    try:
        yield
    finally:
        os.environ["TOPCOAT_TEST_DATABASE_URL"] = base
        subprocess.run(["dropdb", "--if-exists", *login, name], env=env, capture_output=True)


def judge_at(case: dev_cases.Case, rev: str, checkout: Path) -> tuple[bool, str]:
    """The case's hidden judge on ``rev`` as it is (no draft): whether every judge command passed."""
    if any(cmd.cwd == "hub" for cmd in case.judge):
        with fresh_test_db(f"{case.key}_{rev[:12]}"):
            return _judge_at(case, rev, checkout)
    return _judge_at(case, rev, checkout)


def _judge_at(case: dev_cases.Case, rev: str, checkout: Path) -> tuple[bool, str]:
    tmp = Path(tempfile.mkdtemp(prefix=f"calibrate-{case.key}-"))
    tree = tmp / "tree"
    git("worktree", "add", "--detach", "--quiet", str(tree), rev, cwd=checkout)
    try:
        if case.area == "web":
            web_modules(tree, checkout)
        put_judge(case, tree, checkout)
        out = ""
        for cmd in case.judge:
            # all of the output: a runner's summary ("1 failed") can sit before a long stderr dump
            ok, out = run_command(cmd, tree, keep=0)
            if not ok:
                return False, out
        return True, out
    finally:
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(tree)], cwd=checkout, capture_output=True
        )
        shutil.rmtree(tmp, ignore_errors=True)


# a failing test in the runners' summaries: pytest "1 failed", vitest "FAIL", go test "--- FAIL"
_TEST_FAILED = re.compile(r"\b\d+ failed\b|^\s*(?:FAIL|--- FAIL)\b", re.M)


def test_failed(out: str) -> bool:
    """Whether the output shows a test that ran and failed (not an error before any test ran)."""
    return bool(_TEST_FAILED.search(out))


def calibration_points(case: dev_cases.Case, main: str) -> list[tuple[str, str, bool]]:
    """(label, revision, the judge must pass): fail on the base and pass on the fix; the control
    passes on main, which holds DF5's fix."""
    if case.expect_solved:
        return [("main", main, True)]
    return [("base", case.base, False), ("fix", case.fixes[0], True)]


def calibrate(keys: list[str], checkout: Path, main: str) -> bool:
    sound = True
    for key in keys or list(dev_cases.CASES):
        case = dev_cases.case(key)
        for label, rev, must_pass in calibration_points(case, main):
            passed, out = judge_at(case, rev, checkout)
            # a judge that "fails" on the base only by a broken setup (no database, a missing
            # package) proves nothing: the failure must be a test that ran and failed
            ok = passed == must_pass and (passed or test_failed(out))
            sound = sound and ok
            if ok:
                verdict = "ok"
            elif passed != must_pass:
                verdict = f"WRONG, it {'passes' if must_pass else 'fails'} there"
            else:
                verdict = "WRONG, no test failed: the setup broke before the judge ran"
            shown = "passes" if passed else "fails"
            print(f"{case.key} {label} {rev[:12]}: judge {shown} ({verdict})")
            if not ok:
                print("  " + out.strip().replace("\n", "\n  ")[-1500:])
    return sound


def run_lanes(a: argparse.Namespace) -> int:
    """``run`` and ``round``."""
    if a.cmd == "run":
        if not _LANE.match(a.lane):
            sys.exit("the lane is MODEL@NODE")
        case = dev_cases.case(a.case)
        lanes = [Lane(case, a.lane, a.repo or dev_cases.repo_name(case))]
        if not dev_cases.is_repo_name(lanes[0].repo):  # before the first workshop step in it
            sys.exit(f"--repo takes a measuring repository ({dev_cases.EVAL_PREFIX}...)")
    else:
        lanes = lanes_of(a.lanes)
    allow = {x.strip() for x in a.allow.split(",") if x.strip()}
    if allow - set(LEAKS):
        sys.exit(f"--allow takes {', '.join(LEAKS)}")
    for lane in lanes:
        # in a round --base is the control's: every other case has its own
        if not lane.case.base and not a.base:
            sys.exit(
                f"{lane.case.key} has no fixed base: give --base (the one eval_repo.py loaded)"
            )

    def one(lane: Lane, beside: list[str]) -> Path:
        base = lane.case.base or a.base
        if a.cmd == "run":
            base = a.base or lane.case.base
        path = run(lane.case, lane.model, a.project, base, a.minutes, allow, lane.repo, beside)
        if a.cmd == "round":
            result = json.loads(path.read_text())
            if result["timed_out"]:
                wait_until_idle(result, a.minutes)
        return path

    if a.cmd == "run":
        one(lanes[0], [])
        return 0
    failed = run_round(lanes, one)
    for why in failed:
        print(f"not measured: {why}", file=sys.stderr)
    return 1 if failed else 0


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("repos")
    n.add_argument("names", nargs="+", metavar="NAME")
    r = sub.add_parser("run")
    r.add_argument("case")
    r.add_argument("lane", help="MODEL@NODE")
    r.add_argument(
        "--repo", default="", help="its measuring repository (default: the case's first)"
    )
    many = sub.add_parser("round")
    many.add_argument("lanes", nargs="+", metavar="CASE=MODEL@NODE")
    for s in (r, many):
        s.add_argument("--project", required=True, help="the TEST project's id")
        s.add_argument(
            "--base", help="DF8 only: main at the round's start (as given to eval_repo.py)"
        )
        s.add_argument("--minutes", type=float, default=30)
        s.add_argument(
            "--allow",
            default="",
            help=f"comma list of {', '.join(LEAKS)}: run anyway, noted in the result",
        )
    j = sub.add_parser("judge")
    j.add_argument("result", type=Path)
    j.add_argument("--checkout", type=Path, default=ROOT)
    t = sub.add_parser("table")
    t.add_argument("results", type=Path, nargs="+")
    c = sub.add_parser("calibrate")
    c.add_argument("cases", nargs="*", help="DF1 ... (default: all)")
    c.add_argument("--checkout", type=Path, default=ROOT)
    c.add_argument("--main", default="origin/main", help="DF8's base: a main that holds DF5's fix")
    a = p.parse_args(argv)
    if a.cmd == "repos":
        add_repos(a.names)
    elif a.cmd in ("run", "round"):
        return run_lanes(a)
    elif a.cmd == "judge":
        result = judge(a.result, a.checkout)
        print(table([result]))
        for why in result["judged"]["why"]:
            print(f"  {why}")
    elif a.cmd == "calibrate":
        return 0 if calibrate(a.cases, a.checkout, a.main) else 1
    else:
        print(table([json.loads(f.read_text()) for f in a.results]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
