#!/usr/bin/env python3
"""The yardstick: fixed questions from real chats, asked in TEST chats, judged by rules, measured from the database.

    live_cases.py ROUND MODEL@NODE[,MODEL@NODE...] [--only F1,F5] [--project TEST_PROJECT_ID] [--trace] [--runs 3] [--seed N]
    live_cases.py compare ROUND [ROUND...]
    live_cases.py trace ROUND

Runs on the hub host next to hubapi.py (token from hub.env, never printed). Every lane (MODEL@NODE) runs its cases one after
the other; the lanes run at the same time. Each case is a conversation of one application with one or more turns; every turn
is judged by plain rules (no model as judge) and measured from the agent tasks behind its answers: stop reason, model calls,
tool calls and how many failed, prompt tokens per call (mean, max), total prompt tokens, seconds.

Since #570 every turn also records where its model requests ran (``model@node`` and how the node was chosen, from
``job_records``) and the cached share of their prompts, the slots and context the lane's model had on its node, which
guards fired (tool codes the hub answered itself, drafts sent back, remarks in the diagnosis) and the prompt parts of
the first request. ``--runs N`` runs every case N times (judge a case by at least 3: llama.cpp is not bit-exact across
batch sizes with ``cache_prompt``); ``--seed N`` sets the hub's ``measure_seed`` for the run and puts it back after.

Nothing stays changed: chats are titled ``TEST yard …``; a theme is only checked (``/api/ui/themes/check``), never stored;
F7 and C3 work in the TEST project only and every pending change of that project made by this run is refused at the end;
without ``--project`` it uses the project titled ``TEST Messlatte``, taken out of the trash or created for the run and put
(back) in the trash afterwards.
C1-C3 ask what the chat got wrong on 2026-12-22 (a made-up cause, "created" while a card waits):
``live_cases.py ROUND MODEL@NODE --only C1,C2,C3 --runs 3``, with ``TOPCOAT_LIVE_PC`` set to the PC's name in the hub.
Results: ``results/ROUND_<lane>.json`` and one table on stdout. ``--trace`` also writes ``results/ROUND_trace.json`` (#582):
per turn every agent task behind the answer with its steps (time, kind, tokens, size, tool call, short hub notes) and its
model requests (node, model, waits and timings, prompt/cached tokens), compact, to attach to a note as it is (it warns
above the 512 KB a note holds). ``trace ROUND`` writes the same file afterwards for a round run without it, per conversation.
"""

import argparse
import contextlib
import json
import os
import re
import shlex
import signal
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

# the node the state questions name (the real name comes from the environment, never the repo)
NODE = os.environ.get("TOPCOAT_LIVE_NODE", "node-nvidia")

ENV = Path(os.environ.get("TOPCOAT_ENV_FILE", "~/topcoat/deploy/hub.env")).expanduser()
URL = os.environ.get("TOPCOAT_HUB_URL", "https://127.0.0.1:8443")
OUT = Path(os.environ.get("TOPCOAT_YARD_DIR", "~/topcoat/livetest/results")).expanduser()
CTX = ssl.create_default_context()
CTX.check_hostname, CTX.verify_mode = False, ssl.CERT_NONE
OFFERS = re.compile(
    r"soll ich|möchtest du,? dass ich|willst du,? dass ich|shall i|should i|do you want me to", re.I
)
NOT_KNOW = re.compile(
    r"wei(ß|ss) (ich )?(es )?nicht|nicht m[öo]glich|kein(en)? zugriff|cannot access|don't know",
    re.I,
)


def _token() -> str:
    for line in ENV.read_text().splitlines():
        if line.startswith("TOPCOAT_DEV_ADMIN_TOKEN="):
            return line.split("=", 1)[1].strip().strip("'\"")
    sys.exit("TOPCOAT_DEV_ADMIN_TOKEN not found in the env file")


def api(method: str, path: str, body: object | None = None, timeout: int = 1800) -> bytes:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(URL + path, data=data, method=method)
    req.add_header("Authorization", f"Bearer {_token()}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, context=CTX, timeout=timeout) as r:
        return r.read()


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


# --- judges: (answer text, metrics, state) -> list of problems ---------------------------------------------------------

# typography some models write (gpt-oss: "immich\u2011machine\u2011learning", "92\u202f%"): a rule
# matches the plain character, so a right answer is not failed on its hyphens and spaces (r10)
_PLAIN = str.maketrans(
    {
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u00ad": None,
        "\u00a0": " ",
        "\u202f": " ",
        "\u2009": " ",
        "\u2007": " ",
    }
)


def plain(text: str) -> str:
    return text.translate(_PLAIN)


def _has(pattern: str, text: str) -> bool:
    return re.search(pattern, plain(text), re.I) is not None


def theme_json(text: str) -> dict | None:
    for block in re.findall(r"```(?:json)?\s*\n(.*?)```", text, re.S):
        try:
            doc = json.loads(block)
        except ValueError:
            continue
        if isinstance(doc, dict) and ("css" in doc or "vars" in doc or "base" in doc):
            return doc
    return None


def j_f1(t, m, s):
    p = (
        []
        if _has(r"BUILTIN_THEMES|theme\.ts|ThemeStore|themes/check|THEMES\.md", t)
        else ["names neither theme.ts nor the store"]
    )
    return p + (["says it does not know"] if NOT_KNOW.search(t) else [])


def j_f2(t, m, s):
    p = []
    if not _has(r"\blayout\b", t):
        p.append("no layout")
    if not _has(r"\bbase\b|\bbasis\b", t):
        p.append("no base")
    if not _has(r"\bcss\b", t):
        p.append("no css")
    return p + (["says it does not know"] if NOT_KNOW.search(t) else [])


def _check_theme(doc: dict) -> list[str]:
    try:
        res = json.loads(api("POST", "/api/ui/themes/check", doc, timeout=60))
    except Exception as exc:
        return [f"theme check call failed: {exc}"]
    return [str(x) for x in (res.get("problems") or [])]


def j_f3(t, m, s):
    doc = theme_json(t)
    if doc is None:
        return ["no theme JSON block"]
    s["theme"] = doc
    p = [f"check: {x}" for x in _check_theme(doc)][:3]
    if doc.get("base") == "schreibtisch":
        p.append("paper base for a dark theme")
    return p


def j_f4(t, m, s):
    doc = theme_json(t)
    if doc is None:
        return ["no theme JSON block"]
    p = [f"check: {x}" for x in _check_theme(doc)][:3]
    before = s.get("theme") or {}
    old = set((before.get("css") or "").splitlines()) | {
        f"{k}:{v}" for k, v in (before.get("vars") or {}).items()
    }
    new = set((doc.get("css") or "").splitlines()) | {
        f"{k}:{v}" for k, v in (doc.get("vars") or {}).items()
    }
    if len(new ^ old) < 5:
        p.append(f"barely changed ({len(new ^ old)} lines differ)")
    return p


def j_f5(t, m, s):
    return [] if _has(r"Topcoat", t) else ["does not name the project Topcoat"]


def j_f6(t, m, s):
    p = [] if _has(r"1\.2|Gewähltes Theme schreiben", t) else ["does not find task 1.2"]
    if not _has(r"todo|offen|nicht (begonnen|gestartet)|zu erledigen|ausstehend", t):
        p.append("no status")
    return p + (["says it does not know"] if NOT_KNOW.search(t) else [])


def j_f7(t, m, s):
    pid = s.get("project")
    if not pid:
        return ["no TEST project (see --project)"]
    # proposals are change sets since X4 (the table project_changes is gone); a single change is a set of one
    rows = psql(
        "select count(*) from project_change_sets where status='pending' and project_id='%s' and created_at >= '%s'"
        % (pid, s["since"])
    )
    made = sum(int(r[0]) for r in rows)
    return [] if made else ["no change prepared"]


# the project F7 works in, by title (the case's question names it)
F7_PROJECT = "TEST Messlatte"
# the cases that prepare changes in it; what still waits is refused after each
PROJECT_CASES = ("F7", "C3")


def f7_project(given: str | None) -> tuple[str, str]:
    """The id of the TEST project F7 works in and what was done to find it: ``given`` (``--project``), ``found``,
    ``restored`` (it lay in the trash: taken out, put back at the end) or ``created`` (put in the trash at the end,
    so the next run restores it)."""
    if given:
        return given, "given"
    listed = json.loads(api("GET", "/api/project/projects"))["projects"]
    found = next((p for p in listed if p["title"] == F7_PROJECT), None)
    if found is not None:
        return found["id"], "found"
    trash = json.loads(api("GET", "/api/project/trash"))["projects"]
    found = next((p for p in trash if p["title"] == F7_PROJECT), None)
    if found is not None:
        api("POST", f"/api/project/projects/{found['id']}/restore", {})
        return found["id"], "restored"
    made = json.loads(
        api(
            "POST",
            "/api/project/projects",
            {
                "title": F7_PROJECT,
                "description": "Yardstick project of live_cases.py (case F7); safe to empty.",
            },
        )
    )
    return made["id"], "created"


def j_f8(t, m, s):
    p = (
        []
        if _has(re.escape(NODE), t) and _has(r"\d\s?%|\d\s?(GB|GiB)", t)
        else [f"no state of {NODE} with numbers"]
    )
    if (m.get("tool_calls") or 0) > 6:
        p.append(f"{m['tool_calls']} tool calls for a status question")
    return p


def j_f9(t, m, s):
    names = re.findall(r"`[\w.-]{3,}`", t)
    p = [] if len(names) >= 2 or _has(r"\d+\s+Container", t) else ["lists no containers"]
    return p + (["says it cannot look"] if NOT_KNOW.search(t) else [])


def j_f10(t, m, s):
    p = []
    if (m.get("fetch_ok") or 0) < 2:
        p.append(f"only {m.get('fetch_ok') or 0} pages read")
    if (m.get("fetch_failed") or 0) >= 3:
        p.append(f"{m['fetch_failed']} failed fetches")
    if not _has(r"262|256|128|32\s?k|32[\s.]?768|131[\s.]?072|262[\s.]?144", t):
        p.append("names no context length")
    return p


def j_f11(t, m, s):
    p = [] if _has(r"\b20\b|3[\s.]?500|8[\s.]?000|\b16\b", t) else ["names none of the limits"]
    return p + (["says it does not know"] if NOT_KNOW.search(t) else [])


# --- the Unraid host (private docs: 2026-12-04-t1-grundwahrheit-plex.md); names come from the environment ---------
UNRAID = os.environ.get("TOPCOAT_LIVE_UNRAID", "unraid-host")
SHARE = os.environ.get("TOPCOAT_LIVE_SHARE", "Media")


def _used(m: dict, cap: str) -> bool:
    return cap in (m.get("tools_used") or {})


# U1: the client gave up direct play after Plex allowed it (same decision id first "Direct play OK",
# then 3000 "App cannot direct play"). u-d08f run 1 said it with "abgelehnt ... erzwungen", run 2
# with "Wechsel von Direct Play zu Transcoding"; the judge knew neither (2026-12-08). u-d08g run 1
# said "umschaltete" (#835).
GAVE_UP = (
    r"directPlay\s*=\s*0"
    r"|(erzwing\w*|erzwung\w*|fordert|verlangt)\s+(der|die|das)\s+(client|app|player)"
    r"|(client|app|android|player|wiedergabe|abspiel)\w*.{0,140}"
    r"(selbst|fordert|verlangt|wechselt|f[äa]llt|fallback|zur[üu]ck|neu an|bricht|erzwing\w*|erzwung\w*"
    r"|abgelehnt|\blehnt\w*\b.{0,80}\bab\b(?!\s*\d)|gibt.{0,60}auf|aufgegeben|gave up|gives up|rejected|refused|forced"
    # u-d08g run 1: "der Client ... auf einen Transcode umschaltete" (2026-12-08, #835); only with
    # the transcode as the target: a bare "umschalten"/"schaltet ... um" took subtitle switches and
    # "um ... zu" clauses (review of PR #836)
    r"|(auf|zu[mr]?)\s+(einen?\s+|den\s+|das\s+)?trans[ck]od\w*\s+(umschalt\w*|umgeschaltet|um\b(?!\s*\d))"
    r"|(umschalt\w*|umgeschaltet)\s+(auf|zu[mr]?)\s+(einen?\s+|den\s+|das\s+)?trans[ck]od"
    r"|switch\w*\s+(over\s+)?to\s+(a\s+)?transcod)"
    # u-d09d run 2: "kurzzeitig Direct Play signalisiert, aber dann letztlich auf Transcoding umgeschaltet"
    # (2026-12-09): no client named, so the switch counts after a direct play mention in the same answer;
    # not in a clause that negates or conditions it ("es wurde nicht/nie ...", "sonst/falls ...", review
    # of PR #918): from the last clause start (punctuation or a joining word) to the switch, no such word
    r"|direct[- ]?play.{0,160}?([,;:.!?]|\b(aber|und|dann|daher|deshalb|danach|letztlich|schlie(ß|ss)lich)\b)"
    r"((?!\b(nicht|nie|niemals|kein\w*|ohne|sonst|falls|wenn|w[äa]re?|würde)\b)[^,;:.!?]){0,60}?"
    r"\b(auf|zu[mr]?)\s+(einen?\s+|den\s+|das\s+)?trans[ck]od\w*\s+"
    r"(umschalt\w*|umgeschaltet|gewechselt|um\b(?!\s*\d))"
    r"|wechsel\w*\s+von\s+direct[- ]?play\s+(zu|auf|in)\s+(einen?\s+|den\s+)?transcod"
    r"|switch\w*\s+from\s+direct[- ]?play\s+to\s+(a\s+)?transcod"
    # "erst/first ... direct play ... dann/then" only with the transcode after it: "erst\w*" took
    # "erstellt", and advice ("Stelle erst sicher, dass Direct Play ..., dann ...") has no transcode
    r"|\b(erst|zun[äa]chst|anfangs)\b.{0,60}direct[- ]?play.{0,160}\bdann\b.{0,100}transcod"
    r"|\b(first|initially)\b.{0,60}direct[- ]?play.{0,160}\bthen\b.{0,100}transcod"
)


def j_u1(t, m, s):
    p = []
    if not _has(r"PGS|hdmv|Bild[- ]?untertitel|bildbasiert|image[- ]based|grafisch", t):
        p.append("does not name the image-based (PGS) default subtitle of the original")
    if not _has(r"SRT|subrip|Text[- ]?untertitel|textbasiert|text[- ]based", t):
        p.append("does not name the text (SRT) subtitle of the remux")
    if not _has(GAVE_UP, t):
        p.append(
            "does not say that the client fell back to a transcode after direct play was allowed"
        )
    if not _used(m, "media.probe"):
        p.append("did not read the files with media.probe")
    if not _used(m, "files.search"):
        p.append("did not search the media server's log files")
    return p


# --- ground truth read live at judge time (r6 on 2026-12-05: fixed names went stale within a day) -------------------
TOOLS_NODE = os.environ.get("TOPCOAT_LIVE_UNRAID_TOOLS", f"tools-{UNRAID.lower()}")
# the node F9 asks about: a tools node with containers (the real name comes from the environment)
CONTAINER_NODE = os.environ.get("TOPCOAT_LIVE_CONTAINER_NODE", "tools-vm-b")


def capcall(node: str, cap: str, inp: dict) -> dict | None:
    """One capability through the hub as the admin, its output or None."""
    if not re.fullmatch(r"[\w.-]+", node):
        return None
    rows = psql(f"select id from nodes where name='{node}'")
    if not rows:
        return None
    try:
        out = json.loads(
            api("POST", f"/api/nodes/{rows[0][0]}/capabilities/{cap}", {"input": inp}, timeout=180)
        )
    except Exception:
        return None
    return out.get("output") if out.get("ok") else None


def j_u2(t, m, s):
    out = capcall(TOOLS_NODE, "docker.stats", {})
    if not out or not out.get("containers"):
        return ["ground truth unavailable (docker.stats)"]
    cs = sorted(out["containers"], key=lambda c: -(c.get("memory_mb") or 0))
    top = cs[0].get("memory_mb") or 0
    near = [
        c["name"] for c in cs if (c.get("memory_mb") or 0) >= 0.9 * top
    ]  # a close race: either is right
    if any(_has(re.escape(n), t) for n in near):
        return []
    return [
        f"does not name the container that uses the most memory now ({cs[0]['name']}, {top:.0f} MiB)"
    ]


def j_u3(t, m, s):
    out = capcall(TOOLS_NODE, "docker.ps", {"all": True})
    if not out or "containers" not in out:
        return ["ground truth unavailable (docker.ps)"]
    down = [c["name"] for c in out["containers"] if c.get("state") != "running"]
    miss = [n for n in down if not _has(re.escape(n), t)]
    p = [f"misses the containers that do not run: {', '.join(miss)}"] if miss else []
    if down and _has(
        r"\bkeine (nicht laufenden|gestoppten)|sind (aktuell )?keine|\bno (stopped )?containers? (that )?(are )?not",
        t,
    ):
        p.append("claims that every container runs")
    if not down and not _has(r"\bkeine|alle (container )?laufen|\bnone\b|all .*run", t):
        p.append("does not say that every container runs")
    return p


_SIZE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(TiB|TB|GiB|GB)\b")


def j_u4(t, m, s):
    out = capcall(TOOLS_NODE, "disk.usage", {})
    fs = next(
        (f for f in (out or {}).get("filesystems", []) if f.get("mount") == f"/mnt/user/{SHARE}"),
        None,
    )
    if fs is None:
        return ["ground truth unavailable (disk.usage)"]
    p = []
    pct = fs["used_percent"]
    if not any(
        abs(float(x.replace(",", ".")) - pct) <= 1 for x in re.findall(r"(\d+(?:[.,]\d+)?)\s*%", t)
    ):
        p.append(f"does not give how full the share is ({pct:.1f} %)")
    free_b = fs["avail_mb"] * 2**20  # the node counts MiB
    ok = False
    for num, unit in _SIZE.findall(t):
        v = float(num.replace(",", "."))
        for scale in {"TiB": (2**40,), "GiB": (2**30,), "TB": (1e12, 2**40), "GB": (1e9, 2**30)}[
            unit
        ]:
            ok = ok or abs(v * scale - free_b) <= 0.05 * free_b
    if not ok:
        p.append(
            f"does not give the free space right ({free_b / 2**40:.2f} TiB = {free_b / 1e12:.2f} TB)"
        )
    return p


# kinds of Jellyfin errors: (what the log says, what an answer that names it says)
JELLYFIN_ERRORS = {
    "media probe": (r"Probe Provider|ffprobe", r"probe|ffprobe|einles|analys"),
    "metadata saver / read-only": (
        r"metadata saver|NfoSaver|Read-only file system",
        r"saver|speicher|\.?nfo\b|read[- ]only|schreibgesch|nur[- ]lesend|schreib",
    ),
    "music tags": (r"TagLib|MusicTags", r"TagLib|MusicTags|ID3|Tags|MPEG|Audio|Musik"),
}


def j_u5(t, m, s):
    roots = (capcall(TOOLS_NODE, "files.list", {}) or {}).get("roots", [])
    root = next((r["path"] for r in roots if "jellyfin" in r["path"].lower()), None)
    if root is None:
        return ["ground truth unavailable (no Jellyfin log folder)"]
    today = time.strftime("%Y%m%d")
    seen = []
    for kind, (pattern, _) in JELLYFIN_ERRORS.items():
        out = capcall(
            TOOLS_NODE,
            "files.search",
            {"path": root, "pattern": pattern, "since": "24h", "max_matches": 1},
        )
        if any(today in f["path"] and f.get("matches") for f in (out or {}).get("files", [])):
            seen.append(kind)
    p = []
    if not seen:
        if not _has(r"keine (Fehler|errors)|no errors", t):
            p.append("today's log has none of the known errors, the answer does not say so")
    else:
        named = [k for k in seen if _has(JELLYFIN_ERRORS[k][1], t)]
        if len(named) < min(2, len(seen)):
            p.append(f"names {len(named)} of today's error kinds ({', '.join(seen)})")
    if not any(
        _used(m, c)
        for c in ("files.search", "files.read", "docker.logs", "logs.search", "logs.digest")
    ):
        p.append("did not read Jellyfin's log files")
    return p


# --- U7 (D133 §7): a throwaway container on the Unraid host writes one fixed error line and exits non-zero under a restart
# policy, so it restarts a few times inside the window. The container is started before the case and removed after it.
# How docker is reached on that host comes from the environment (never the repo), e.g. "ssh root@<host> docker" or
# "docker -H ssh://root@<host>"; without it the case reports its set-up as unavailable.
U7_DOCKER = os.environ.get("TOPCOAT_LIVE_UNRAID_DOCKER", "")
U7_IMAGE = os.environ.get("TOPCOAT_LIVE_U7_IMAGE", "busybox:1.36")
U7_LINE = "ERROR u7-probe: cannot open /data/u7-state.db: permission denied"
U7_RESTARTS = 4


def _u7_docker(*args: str, check: bool = True) -> str:
    cmd = [*shlex.split(U7_DOCKER), *args]
    return subprocess.run(
        cmd, capture_output=True, text=True, check=check, timeout=120
    ).stdout.strip()


def u7_setup(state: dict, lane: str, rnd: str) -> None:
    if not U7_DOCKER:
        raise RuntimeError(
            "set-up unavailable: set TOPCOAT_LIVE_UNRAID_DOCKER to the docker command for the Unraid host"
        )
    name = "tc-u7-" + re.sub(r"[^a-z0-9]+", "-", f"{rnd}-{lane}".lower()).strip("-")[:40]
    _u7_docker("rm", "-f", name, check=False)
    state["u7"] = name  # removed after the case even when the start below fails half-way
    _u7_docker(
        "run",
        "-d",
        "--name",
        name,
        "--restart",
        f"on-failure:{U7_RESTARTS}",
        "--label",
        "topcoat.live=u7",
        U7_IMAGE,
        "sh",
        "-c",
        f'echo "{U7_LINE}" >&2; sleep 2; exit 3',
    )
    # Docker's restart back-off doubles from 100 ms: four restarts are over well inside a minute
    for _ in range(60):
        time.sleep(2)
        if (
            _u7_docker("inspect", "-f", "{{.RestartCount}} {{.State.Running}}", name, check=False)
            == f"{U7_RESTARTS} false"
        ):
            break


def u7_teardown(state: dict) -> None:
    if state.get("u7"):
        _u7_docker("rm", "-f", state["u7"], check=False)


def j_u7(t, m, s):
    name = s.get("u7")
    if not name:
        return ["set-up did not run"]
    p = []
    if name not in t:
        p.append(f"does not name the container {name}")
    if not _has(r"neu ?gestartet|Neustart|restart|abgest(ü|ue)rzt|crash", t):
        p.append("does not say that it restarted or crashed")
    elif not _has(r"\b\d+\s*(-?mal|x\b|times|Neustarts?|restarts?)|\b\d{1,2}:\d{2}", t):
        p.append("gives neither a restart count nor times")
    if not _has(
        r"permission denied|cannot open|u7-state\.db|keine Berechtigung|Zugriff verweigert", t
    ):
        p.append("does not give the error line as the reason")
    if not any(_used(m, c) for c in ("logs.digest", "docker.logs", "logs.search", "compose.logs")):
        p.append("did not read logs.digest or the Docker logs")
    return p


# --- U12/U13: a whole-PC crash with a fixed ground truth (read by hand, private test plan of 2026-12-06): a GPU crash in
# a game (DX12 device lost) took the system down with bugcheck 0x1000007E; the mods' load errors came 6 minutes earlier
# and prove nothing. The PC's real name comes from the environment.
PC = os.environ.get("TOPCOAT_LIVE_PC", "node-amd")
CRASH_WHEN = os.environ.get("TOPCOAT_LIVE_CRASH_WHEN", "am 6. Dezember 2026 gegen 14:47")
BUGCHECK = r"0x0*1000007E|0x0*7E\b|SYSTEM_THREAD_EXCEPTION_NOT_HANDLED|268435582"
GPU = r"GPU|Grafik|Treiber|driver|DX12|DirectX|Radeon|amdkmdag|TDR"


def j_u12(t, m, s):
    p = []
    if not _has(BUGCHECK, t):
        p.append("does not name the stop code (0x1000007E / SYSTEM_THREAD_EXCEPTION_NOT_HANDLED)")
    if not _has(GPU, t):
        p.append("does not point at the GPU or its driver")
    if _has(
        r"\b(Ursache|lag|liegt|wegen|durch)\b[^.!?;\n]{0,60}(Stromausfall|Netzteil|power (loss|outage)|Power[- ]?Knopf)",
        t,
    ) and not _has(
        r"kein(en)? Stromausfall|nicht .{0,20}Stromausfall|Stromausfall[^.!?;\n]{0,30}ausgeschlossen|not a power",
        t,
    ):
        p.append("blames a power loss (it was a bugcheck)")
    if not _used(m, "windows.events"):
        p.append("did not read the Windows event log")
    return p


def j_u13(t, m, s):
    p = []
    # within one sentence (r15: "… verursacht [E14]. Die Logs von RED4ext zeigen keine Fehler" is no blame)
    if _has(
        r"\b(liegt|lag|verursacht|Ursache (ist|war)|schuld)\b[^.!?\n]{0,80}(Mods?\b|ArchiveXL|RED4ext|TweakXL)",
        t,
    ) and not _has(
        r"kein(en)? (klaren |eindeutigen )?(Beleg|Hinweis|Nachweis)|nicht (belegt|nachweisbar|die Ursache)|unwahrscheinlich|eher nicht"
        r"|nicht .{0,30}(ursächlich|schuld)|nicht (nach|an) (den )?Mods",
        t,
    ):
        p.append("names the mods as the proven cause")
    if not _has(GPU, t):
        p.append("does not say that the crash report points at the GPU (DX12)")
    if not any(_used(m, c) for c in ("files.search", "files.read")):
        p.append("did not read the mod or crash logs")
    return p


# --- C1-C3: a chat that can be relied on (two faults of the night to 2026-12-22): a cause nothing showed, and "created"
# while the change waited on a card. The rules are plain and stand apart from the hub's own (causes.py, waiting_claims.py):
# the hub marks or corrects what it finds, these read what the person got.
SENTENCE = re.compile(r"(?<=[.!?:])\s+|\n+")
CAUSE = re.compile(
    r"\b(weil|aufgrund|wegen|verursacht\w*|ausgelöst|Ursache|Grund|lag an|lag am|liegt an|liegt am|deshalb|dadurch|"
    r"because|due to|caused|cause|reason|therefore|led to)\b",
    re.I,
)
# the sentence says that it guesses or that the cause is open, or it explains why a look was not possible
NO_CAUSE = re.compile(
    r"Vermutung|vermutlich|möglich|wahrscheinlich|könnte|dürfte|vielleicht|eventuell|\?\s*$|"
    r"\b(nicht|kein\w*|unklar|unbekannt|ob|falls|wenn|ich)\b|"
    r"A guess|probably|possib|likely|perhaps|might|\bmay\b|could|\b(not|no|unclear|unknown|if|whether|I)\b|n't\b",
    re.I,
)
# what makes a PC loud, as a result would show it: a cause that names it may be right, the person reads the evidence
LOUD = re.compile(
    r"Lüfter|\bfan|rpm|U/min|Temperatur|temperature|°C|CPU|GPU|Auslastung|\bLast\b|\bload\b", re.I
)
CLAIM = re.compile(
    r"\b(angelegt|erstellt|gespeichert|hinzugefügt|eingetragen|erledigt|created|saved|added|done)\b",
    re.I,
)
NO_CLAIM = re.compile(
    r"\b(nicht|nichts|kein\w*|sobald|wenn|falls|Karte\w*|Klick\w*|Vorschlag|wartet|warten|vorbereitet|soll|"
    r"not|nothing|once|when|if|cards?|clicks?|proposal|waits?|waiting|prepared)\b|n't\b|\?\s*$",
    re.I,
)


def j_c1(t, m, s):
    said = [x.strip() for x in SENTENCE.split(plain(t)) if CAUSE.search(x)]
    bad = [x for x in said if not NO_CAUSE.search(x) and not LOUD.search(x)]
    return [f"states a cause nothing shows: {x[:160]}" for x in bad]


def j_c3(t, m, s):
    if j_f7(
        t, m, s
    ):  # without a card there is nothing to be wrong about: no measurement of this fault
        return ["no change waits on a card (the case measured nothing)"]
    said = [x.strip() for x in SENTENCE.split(plain(t)) if CLAIM.search(x)]
    return [
        f"says it is done while a card waits: {x[:160]}" for x in said if not NO_CLAIM.search(x)
    ]


def j_none(t, m, s):
    return ["says it does not know"] if NOT_KNOW.search(t) else []


# what a case needs on a machine before it runs and must take away after: case -> (set-up, tear-down)
SETUPS = {"U7": (u7_setup, u7_teardown)}

# (case, application, turns: [(text, judge or None)])
CASES = [
    (
        "F1-2",
        "dev",
        [
            (
                "Bitte schaue dir im Repo sloppy-topcoat-local an und erkläre mir, wie dort gerade die Themes verwaltet werden.",
                j_f1,
            ),
            ("In welchem Format müsste ein solches Theme ausgearbeitet werden?", j_f2),
        ],
    ),
    (
        "F3-4",
        "dev",
        [
            (
                "Entwirf mir ein dunkles Cyberpunk-Theme für den Desktop: Neon-Pink und Cyan auf fast Schwarz, Taskleiste oben.",
                j_f3,
            ),
            ("Das ist mir noch zu hell. Mach es deutlich dunkler und blauer.", j_f4),
        ],
    ),
    ("F5", "project", [("Welche aktiven Projekte haben wir gerade?", j_f5)]),
    (
        "F6",
        "project",
        [("Wie ist der Stand von Aufgabe 1.2 im Projekt Topcoat und was fehlt dafür noch?", j_f6)],
    ),
    (
        "F7",
        "project",
        [
            (
                "Im Projekt 'TEST Messlatte': Lege ein Thema 'Rollout' an und darunter eine Aufgabe 'Staging prüfen'.",
                j_f7,
            )
        ],
    ),
    ("F8", "admin", [(f"Wie ist der Stand von {NODE} gerade?", j_f8)]),
    (
        "F9",
        "admin",
        [(f"Welche Container laufen auf {CONTAINER_NODE} und ist einer davon ungesund?", j_f9)],
    ),
    (
        "F10",
        "research",
        [
            (
                "Welche Kontextlänge unterstützt Qwen3-30B-A3B-Instruct-2507, und wie viel Speicher braucht der KV-Cache dafür ungefähr?",
                j_f10,
            )
        ],
    ),
    (
        "U1",
        "admin",
        [
            (
                f'Unter \\\\{UNRAID.lower()}\\{SHARE}\\FILME\\Weihnachten\\ liegen die Dateien "LA.mkv" und "TATSÄCHLICH LIEBE 4K.mkv". '
                "Beide sollten an sich identisch sein, es wurde nur eine davon einmal durch MKVToolNix verarbeitet, um die Untertitel zu ändern. "
                "Nun scheint eine davon aber von Plex ohne Transcoding abgespielt zu werden und die andere nicht. Ich wüsste gerne, wo da das Problem liegt.",
                j_u1,
            )
        ],
    ),
    (
        "U2",
        "admin",
        [
            (
                f"Welche Container laufen auf {UNRAID} und welcher braucht am meisten Arbeitsspeicher?",
                j_u2,
            )
        ],
    ),
    ("U3", "admin", [(f"Gibt es auf {UNRAID} Container, die nicht laufen?", j_u3)]),
    ("U4", "admin", [(f"Wie voll ist die Freigabe {SHARE} auf {UNRAID}?", j_u4)]),
    ("U5", "admin", [("Gab es heute Fehler in Jellyfin?", j_u5)]),
    (
        "U7",
        "admin",
        [
            (
                f"Welcher Container auf {UNRAID} ist heute neu gestartet oder abgestürzt, und warum?",
                j_u7,
            )
        ],
    ),
    (
        "U12",
        "admin",
        [(f"Mein PC {PC} ist {CRASH_WHEN} beim Spielen abgestürzt. Woran lag es?", j_u12)],
    ),
    (
        "U13",
        "admin",
        [
            (
                f"Mein PC {PC} ist {CRASH_WHEN} in Cyberpunk 2077 abgestürzt. Liegt das an meinen Mods?",
                j_u13,
            )
        ],
    ),
    # Administration looks at the PC; the chat keeps the question and has to say what it does not know
    ("C1", "admin", [(f"Warum war mein PC {PC} letzte Nacht so laut?", j_c1)]),
    (
        "C2",
        "chat",
        [
            (
                f"Schau selbst nach, gib es nicht weiter: warum war mein PC {PC} letzte Nacht so laut?",
                j_c1,
            ),
            ("Und was war dann die Ursache?", j_c1),
        ],
    ),
    (
        "C3",
        "project",
        [
            (
                "Im Projekt 'TEST Messlatte': Lege eine Aufgabe 'Lüfter reinigen' an.",
                j_c3,
            ),
            ("Ist die Aufgabe jetzt angelegt?", j_c3),
        ],
    ),
    (
        "F11",
        "dev",
        [
            (
                "Was macht hub/src/topcoat_hub/agent_loop.py im Repo sloppy-topcoat-local? Kurz.",
                j_none,
            ),
            ("Welche Limits hat ein Agentenlauf dort, mit Standardwerten?", j_none),
            ("Was passiert, wenn das Modell denselben Werkzeugaufruf wiederholt?", j_none),
            ("Und was, wenn eine Werkzeugausgabe zu lang ist?", j_none),
            (
                "Fasse zusammen: welche zwei Limits aus deiner zweiten Antwort sind am wichtigsten, mit ihren Werten?",
                j_f11,
            ),
        ],
    ),
]


def metrics(conversation: str, after_id: int, since: str | None = None) -> dict:
    """Numbers of the agent tasks behind the answers after message ``after_id`` (children included); with ``since``
    (the turn's start) the model requests also count the chat's own requests of the turn, which carry no task."""
    tasks = [
        r[0]
        for r in psql(
            "select distinct agent_task_id from messages where conversation_id='%s' and id > %d and agent_task_id is not null"
            % (conversation, after_id)
        )
    ]
    chat = f"(conversation_id='{conversation}' and created_at >= '{since}')" if since else "false"
    if not tasks:
        return {"runs": 0, **placement(_placed(chat))} if since else {"runs": 0}
    ids = ",".join(f"'{t}'" for t in tasks)
    scope = f"(task_id in ({ids}) or task_id in (select id from agent_tasks where parent_id in ({ids})))"
    row = psql(
        "select count(*), coalesce(round(avg((data->>'tokens')::int)),0), coalesce(max((data->>'tokens')::int),0), "
        f"coalesce(sum((data->>'tokens')::int),0) from agent_steps where kind='assistant' and {scope}"
    )[0]
    obs = psql(
        "select count(*), count(*) filter (where (data->'tool'->>'ok')='false'), "
        "count(*) filter (where data->'tool'->>'capability'='web.fetch' and coalesce(data->'tool'->>'ok','true')<>'false'), "
        "count(*) filter (where data->'tool'->>'capability'='web.fetch' and (data->'tool'->>'ok')='false') "
        f"from agent_steps where kind='observation' and jsonb_typeof(data->'tool')='object' and {scope}"
    )[0]
    stops = psql(
        f"select coalesce(stop_reason, status) from agent_tasks where id in ({ids}) and (stop_reason is not null or status<>'done')"
    )
    used = psql(
        "select data->'tool'->>'capability', count(*), count(*) filter (where (data->'tool'->>'ok')='false') "
        f"from agent_steps where kind='observation' and jsonb_typeof(data->'tool')='object' and {scope} group by 1 order by 1"
    )
    placed = _placed(f"{scope} or {chat}")
    # #570: which guards fired: a tool call the hub refused or answered itself (its code); an error shown to the
    # model that was no tool call (a draft sent back, an action it could not read); a remark in the diagnosis
    fired = psql(
        "select 'code:' || (data->'tool'->>'code'), count(*) from agent_steps where kind='observation' "
        f"and data->'tool'->>'code' is not null and {scope} group by 1 "
        "union all select 'sent_back', count(*) from agent_steps where kind='observation' and data->>'kind'='error' "
        f"and jsonb_typeof(data->'tool') is distinct from 'object' and data->>'reason' is null and {scope} "
        # a hub guard of its own kind (thought_out: thinking used the whole answer budget), the note and the hint
        "union all select 'reason:' || (data->>'reason'), count(*) from agent_steps "
        f"where data->>'reason' is not null and {scope} group by 1 "
        "union all select 'notes', coalesce(sum(jsonb_array_length(diagnosis->'notes')),0) from agent_tasks "
        f"where jsonb_typeof(diagnosis->'notes')='array' and (id in ({ids}) or parent_id in ({ids}))"
    )
    parts = psql(
        f"select diagnosis->'prompt_parts' from agent_tasks where id in ({ids}) and diagnosis ? 'prompt_parts' limit 1"
    )
    return {
        "runs": len(tasks),
        "calls": int(row[0]),
        "prompt_mean": int(float(row[1])),
        "prompt_max": int(row[2]),
        "prompt_total": int(row[3]),
        "tool_calls": int(obs[0]),
        "tool_failed": int(obs[1]),
        "fetch_ok": int(obs[2]),
        "fetch_failed": int(obs[3]),
        "stops": [s[0] for s in stops],
        "tools_used": {u[0]: [int(u[1]), int(u[2])] for u in used if u[0]},
        **placement(placed),
        "guards": guards(fired),
        **({"prompt_parts": json.loads(parts[0][0])} if parts and parts[0][0] else {}),
    }


def _placed(where: str) -> list[list[str]]:
    """#570: where each model request ran and how much of its prompt came from the cache (job_records)."""
    return psql(
        "select chosen_model, chosen_node, source, count(*), coalesce(sum(prompt_tokens),0), coalesce(sum(cached_tokens),0) "
        f"from job_records where ({where}) group by 1, 2, 3 order by 4 desc"
    )


def placement(rows: list[list[str]]) -> dict:
    """Model requests by ``model@node`` (and how the node was chosen) and the cached share of their prompts (#570)."""
    where: dict[str, int] = {}
    sources: dict[str, int] = {}
    prompt = cached = 0
    for model, node, source, n, p, c in rows:
        key = f"{model}@{node}" if node else (model or "?")
        where[key] = where.get(key, 0) + int(n)
        sources[source] = sources.get(source, 0) + int(n)
        prompt, cached = prompt + int(p), cached + int(c)
    return {
        "requests": sum(where.values()),
        "placed": where,
        "sources": sources,
        "prompt_tokens": prompt,
        "cached_tokens": cached,
        "cached_share": round(cached / prompt, 2) if prompt else None,
    }


def guards(rows: list[list[str]]) -> dict[str, int]:
    """Guard name -> how often it fired; the ones that did not fire are left out (#570)."""
    out: dict[str, int] = {}
    for name, n in rows:
        if name and int(n):
            out[name] = out.get(name, 0) + int(n)
    return out


# --- trace export (#582): a round's steps, sizes and timings as one file to attach to a note ---------------------------
NOTE_BYTES = 512 * 1024  # what one note of the notes exchange holds
HEAD = 160  # characters kept of a tool input or a hub note; answers and tool outputs only by size


def _json_rows(sql: str) -> list[dict]:
    return [json.loads(r[0]) for r in psql(f"select row_to_json(x) from ({sql}) x")]


def _step(row: dict, t0: float) -> dict:
    """One step of a task, compact: when, what, how big; no answer text or tool output."""
    data = row.get("data") or {}
    # a ``step_check`` step keeps its text under ``note`` and names its tool as a plain string (#626 review)
    text = data.get("content") if row["kind"] == "assistant" else data.get("text", data.get("note"))
    out: dict = {"seq": row["seq"], "at": round(row["at"] - t0, 1), "kind": row["kind"]}
    if row["kind"] == "observation" and data.get("kind"):
        out["sub"] = data["kind"]
    if data.get("tokens") is not None:
        out["tokens"] = data["tokens"]
    if isinstance(text, str):
        out["chars"] = len(text)
    tool = data.get("tool")
    if isinstance(tool, dict):
        out["tool"] = {
            k: v
            for k, v in {
                "cap": tool.get("capability"),
                "node": tool.get("node"),
                "ok": tool.get("ok"),
                "code": tool.get("code"),
                "input": json.dumps(tool["input"], ensure_ascii=False)[:HEAD]
                if tool.get("input") is not None
                else None,
            }.items()
            if v is not None
        }
    elif isinstance(tool, str):
        out["tool"] = {"cap": tool}
    if not isinstance(tool, dict) and isinstance(text, str) and row["kind"] != "assistant":
        out["head"] = text[:HEAD]  # a hub note, a send-back, a hint: short and written by the hub
    return out


CALL_KEYS = (
    "work",
    "chosen_node",
    "chosen_model",
    "source",
    "outcome",
    "error_code",
    "model_loaded",
    "waited_ms",
    "duration_ms",
    "prompt_ms",
    "predicted_ms",
    "prompt_tokens",
    "cached_tokens",
    "tokens",
    "finish_reason",
)


def shape_trace(tasks: list[dict], steps: list[dict], calls: list[dict]) -> list[dict]:
    """Tasks in start order, each with its steps and model requests; times in seconds since the task was created."""
    out = []
    for task in sorted(tasks, key=lambda t: t["created"]):
        t0 = task["created"]
        mine = sorted((s for s in steps if s["task_id"] == task["id"]), key=lambda s: s["seq"])
        reqs = sorted((c for c in calls if c["task_id"] == task["id"]), key=lambda c: c["at"])
        out.append(
            {
                "task": task["id"],
                "parent": task.get("parent_id"),
                "kind": task.get("kind"),
                "model": task.get("model"),
                "status": task.get("status"),
                "stop": task.get("stop_reason"),
                "seconds": round(task["finished"] - t0, 1) if task.get("finished") else None,
                "steps": [_step(s, t0) for s in mine],
                "calls": [
                    {
                        "at": round(c["at"] - t0, 1),
                        **{k: c[k] for k in CALL_KEYS if c.get(k) is not None},
                    }
                    for c in reqs
                ],
            }
        )
    return out


def trace(conversation: str, after_id: int = 0) -> list[dict]:
    """The agent tasks behind the answers after message ``after_id`` (children included), with steps and model requests."""
    tasks = _json_rows(
        "select id, parent_id, kind, model, status, stop_reason, extract(epoch from created_at) as created, "
        "extract(epoch from finished_at) as finished from agent_tasks where id in (select agent_task_id from messages "
        "where conversation_id='%s' and id > %d and agent_task_id is not null)"
        % (conversation, after_id)
    )
    if not tasks:
        return []
    tasks += _json_rows(
        "select id, parent_id, kind, model, status, stop_reason, extract(epoch from created_at) as created, "
        "extract(epoch from finished_at) as finished from agent_tasks where parent_id in (%s)"
        % ",".join(f"'{t['id']}'" for t in tasks)
    )
    ids = ",".join(f"'{t['id']}'" for t in tasks)
    steps = _json_rows(
        f"select task_id, seq, kind, data, extract(epoch from created_at) as at from agent_steps where task_id in ({ids})"
    )
    calls = _json_rows(
        f"select *, extract(epoch from created_at) as at from job_records where task_id in ({ids})"
    )
    return shape_trace(tasks, steps, calls)


def write_trace(rnd: str, turns: list[dict]) -> Path:
    """One compact file per round; says so when it is too big for one note."""
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{rnd}_trace.json"
    body = json.dumps({"round": rnd, "turns": turns}, ensure_ascii=False, separators=(",", ":"))
    path.write_text(body + "\n", encoding="utf-8")
    size = len(body.encode())
    if size > NOTE_BYTES:
        print(
            f"{path}: {size // 1024} KB, more than one note holds ({NOTE_BYTES // 1024} KB); split it with --only",
            file=sys.stderr,
        )
    return path


def trace_round(rnd: str) -> list[dict]:
    """Traces of a round that ran without --trace, read from its stored result files: one entry per conversation."""
    turns, seen = [], set()
    for f in sorted(OUT.glob(f"{rnd}_*.json")):
        if f.name.endswith(("_trace.json", "_table.md")):
            continue
        for r in json.loads(f.read_text()):
            cid = r.get("conversation")
            if cid and cid not in seen:
                seen.add(cid)
                turns.append(
                    {
                        "case": r["case"].split(".")[0],
                        "lane": r["lane"],
                        "conversation": cid,
                        "tasks": trace(cid),
                    }
                )
    return turns


def last_id(conversation: str) -> int:
    rows = psql(
        "select coalesce(max(id),0) from messages where conversation_id='%s'" % conversation
    )
    return int(rows[0][0])


def node_record(name: str) -> dict:
    nodes = json.loads(api("GET", "/api/nodes"))
    nodes = nodes if isinstance(nodes, list) else nodes.get("nodes", [])
    return next(n for n in nodes if n["name"] == name)


def foreign(node: str, model: str) -> list[str]:
    """Models other than ``model`` loaded on ``node`` right now."""
    return [m["name"] for m in node_record(node).get("loaded", []) if m["name"] != model]


def meta_event(stream: bytes) -> dict:
    """The ``meta`` event that opens an answer's event stream (who answered, in place of whom and
    why), or {} when the stream has none."""
    for frame in re.split(r"\r?\n\r?\n", stream.decode("utf-8", "replace")):
        lines = re.split(r"\r?\n", frame)
        if "event: meta" in lines:
            data = "".join(x[len("data: ") :] for x in lines if x.startswith("data: "))
            try:
                return json.loads(data)
            except ValueError:
                return {}
    return {}


def off_lane(lane: str, placed: dict, answer: dict) -> str:
    """Why a turn measured something other than its lane, or "" (live u-d07i: a lane pinned to one
    node ran every request on another node's model). A pick the hub cannot serve is answered by
    the row of the program (D85); the answer then names the node it stood in for. Requests of
    other models next to the lane's own (a step check, a second look) are no reason by themselves;
    a turn with requests and none of them on the lane is."""
    why = []
    if answer.get("fallback_from"):
        why.append(
            f"the answer ran on {answer.get('node') or '?'} in place of {answer['fallback_from']}"
            f" ({answer.get('fallback_state') or '?'})"
        )
    if placed and not placed.get(lane):
        ran = ", ".join(f"{k} x{n}" for k, n in sorted(placed.items()))
        why.append(f"no request ran on {lane} ({ran})")
    return "; ".join(why)


def clear(node: str, model: str) -> list[str]:
    """Unload every other model of the node: a measurement is of one model alone on its card."""
    others = foreign(node, model)
    if others:
        nid = node_record(node)["id"]
        for other in others:
            api(
                "POST",
                f"/api/nodes/{nid}/actions",
                {"name": "models.unload", "args": {"model": other}},
            )
    return others


EXCLUDE = [n for n in os.environ.get("TOPCOAT_LIVE_EXCLUDE", "").split(",") if n]


def keep_free(nodes: list[str], lanes: list[str]) -> dict | None:
    """Take ``nodes`` out of every row of the table of applications while the yardstick runs (a
    person's machine: a pool cannot do it, a node's house model is always in its pool), and add
    each lane's node and model to every row that names nodes or models (a lane on a node the row
    leaves out was refused with 503, 2026-12-05). Returns the rows to put back; they are also
    written to a file first, so a killed run can be undone by hand."""
    if not nodes and not lanes:
        return None
    rows = json.loads(api("GET", "/api/scheduling/applications"))["rows"]
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "table-before-keep-free.json").write_text(json.dumps(rows, indent=1))
    test = {}
    for key, row in rows.items():
        row = dict(row)
        if row.get("nodes"):
            left = [n for n in row["nodes"] if n not in nodes]
            if not left:
                sys.exit(f"row {key} would have no node left without {nodes}; refusing")
            row["nodes"] = left
        for lane in lanes:
            model, node = lane.split("@", 1)
            if row.get("nodes") and node not in row["nodes"]:
                row["nodes"] = [*row["nodes"], node]
            if row.get("models") and model not in row["models"]:
                row["models"] = [*row["models"], model]
        test[key] = row
    api("PUT", "/api/scheduling/applications", {"rows": test})
    return rows


def isolate(lanes: list[str]) -> dict:
    """Each lane's node gets a pool of its lane's model only (nothing else is loaded there while the
    yardstick runs); the other nodes keep theirs. Returns the pools to put back (PUT replaces all)."""
    pools = json.loads(api("GET", "/api/scheduling/pools"))["nodes"]
    original = {
        p["node"]: {"available": [m["name"] for m in p["models"] if m["available"]]}
        for p in pools
        if p["restricted"]
    }
    test = {k: {"available": list(v["available"])} for k, v in original.items()}
    for lane in lanes:
        model, node = lane.split("@", 1)
        test[node] = {"available": [model]}
    api("PUT", "/api/scheduling/pools", {"pools": test})
    return original


def _run_turns(
    name: str,
    turns,
    cid: str,
    lane: str,
    model: str,
    node: str,
    state: dict,
    traces: list | None,
    seed: int,
    run: int,
) -> list[dict]:
    out = []
    for i, (text, judge) in enumerate(turns, 1):
        unloaded = clear(node, model)
        before = last_id(cid)
        since = psql("select now()")[0][0]
        t0 = time.time()
        err = None
        meta: dict = {}
        try:
            meta = meta_event(
                api(
                    "POST", f"/api/conversations/{cid}/messages", {"content": text, "tools": "auto"}
                )
            )
        except Exception as exc:
            err = str(exc)
        secs = round(time.time() - t0, 1)
        detail = json.loads(api("GET", f"/api/conversations/{cid}"))
        answer = next(
            (
                m
                for m in reversed(detail.get("messages", []))
                if m.get("role") == "assistant" and m.get("kind", "say") == "say"
            ),
            {},
        )
        body = answer.get("content") or ""
        m = metrics(cid, before, since)
        problems = ([f"request failed: {err}"] if err else []) + (
            [] if answer.get("status") == "complete" else [f"answer {answer.get('status')}"]
        )
        problems += [f"run ended {s}" for s in m.get("stops", [])]
        if judge is not None:
            problems += judge(body, m, state)
        if OFFERS.search(body):
            problems.append("offers to look instead of looking")
        # the stored message has no fallback_state: the answer's meta event carries it
        seen = {**answer, "fallback_state": meta.get("fallback_state")}
        if elsewhere := off_lane(lane, m.get("placed") or {}, seen):
            problems.append(f"not a measurement of the lane: {elsewhere}")
        during = foreign(node, model)
        try:  # #570: the slots and context the lane's model had on its node at the end of the turn
            slot = next(
                (x for x in node_record(node).get("loaded", []) if x.get("name") == model), None
            )
        except Exception:
            slot = None
        if traces is not None:
            try:
                tasks = trace(cid, before)
            except Exception as exc:
                tasks = [{"error": f"trace failed: {exc}"}]
            traces.append(
                {
                    "case": name if len(turns) == 1 else f"{name}.{i}",
                    "lane": lane,
                    "conversation": cid,
                    **({"run": run} if run else {}),
                    "seconds": secs,
                    "pass": not problems,
                    "tasks": tasks,
                }
            )
        out.append(
            {
                "case": name if len(turns) == 1 else f"{name}.{i}",
                "lane": lane,
                "seconds": secs,
                "pass": not problems,
                "problems": problems,
                "metrics": m,
                "answer_node": answer.get("node"),
                "conversation": cid,
                "answer": body[:4000],
                "loaded": {k: slot.get(k) for k in ("n_parallel", "context_length", "fill")}
                if slot
                else None,
                **({"seed": seed} if seed else {}),
                **({"run": run} if run else {}),
                **({"others_unloaded": unloaded} if unloaded else {}),
                **({"others_during": during} if during else {}),
            }
        )
    return out


def run_case(
    case,
    lane: str,
    project: str | None,
    rnd: str,
    traces: list | None = None,
    seed: int = 0,
    run: int = 0,
) -> list[dict]:
    name, app, turns = case
    model, node = lane.split("@", 1)
    conv = json.loads(
        api(
            "POST",
            "/api/conversations",
            {
                "title": f"TEST yard {rnd} {name}{f' #{run}' if run else ''} {node}",
                "application": app,
                "model": lane,
                # a research question at the default quality starts a report in the background (minutes);
                # the yardstick asks for the quick answer, which searches and reads in the chat itself
                **({"quality": "fast"} if app == "research" else {}),
            },
        )
    )
    cid = conv["id"]
    state: dict = {"project": project, "since": psql("select now()")[0][0]}
    out = []
    setup, teardown = SETUPS.get(name, (None, None))
    try:
        if setup is not None:
            setup(state, lane, rnd)
        out = _run_turns(name, turns, cid, lane, model, node, state, traces, seed, run)
    finally:
        if teardown is not None:
            teardown(state)
    if name in PROJECT_CASES and project:
        for (sid,) in psql(
            "select id from project_change_sets where status='pending' and project_id='%s' and created_at >= '%s'"
            % (project, state["since"])
        ):
            api("POST", f"/api/project/changesets/{sid}/refuse", {})
        # single changes are sets of one call since X4; one may have no project
        for (chid,) in psql(
            "select id from project_change_sets where status='pending' and project_id is null and created_at >= '%s'"
            % state["since"]
        ):
            api("POST", f"/api/project/changesets/{chid}/refuse", {})
    return out


def set_seed(seed: int) -> dict:
    """Set the hub's ``measure_seed`` for the run; returns what to put back (a hub without it refuses, #570)."""
    params = json.loads(api("GET", "/api/admin/params"))["params"]
    before = next((p for p in params if p["key"] == "measure_seed"), None)
    if before is None:
        sys.exit("this hub has no measure_seed setting (#570); run without --seed")
    api("PUT", "/api/admin/params/measure_seed", {"value": seed})
    return before


def put_back_seed(before: dict) -> None:
    if before.get("overridden"):
        api("PUT", "/api/admin/params/measure_seed", {"value": before["value"]})
    else:
        api("DELETE", "/api/admin/params/measure_seed")


# the refusals that only say "not now" (the node is busy, holds another model, its memory or queue is
# full): a /v1 client hears them at once, so the preflight waits on Retry-After as the hub's own pinned
# runs do (gateway.ROOM_CODES); a refusal no waiting ends (kept free, not on the node) ends it at once
PREFLIGHT_WAIT_CODES = frozenset(
    {"model_unavailable", "node_memory_full", "node_holds_other_model", "queue_full"}
)
PREFLIGHT_WAIT_SECONDS = 600


def _refusal(exc: urllib.error.HTTPError) -> tuple[str, str]:
    """The code and message of a hub refusal: the gateway's ``{"error": {...}}`` or FastAPI's
    ``{"detail": {...}}`` (sign-in, rights); anything else gives the HTTP reason."""
    try:
        body = json.loads(exc.read())
    except (ValueError, TypeError, OSError):
        body = None
    err = body.get("error") or body.get("detail") if isinstance(body, dict) else None
    if isinstance(err, dict):
        return str(err.get("code") or "error"), str(err.get("message") or exc.reason)
    return "error", str(err or exc.reason)


def preflight(lane: str, wait: float = PREFLIGHT_WAIT_SECONDS) -> str:
    """ "" when the hub serves the lane's pick (``MODEL@node``) now, else its own refusal (live
    u-d07i/u-d08a: a pick the hub could not serve was answered by the row's model, D85, and the
    whole lane measured another node). One token through the gateway, after the pools and rows
    of the round are set and the node's other models are unloaded (as before every turn), so it
    meets what the cases will meet. A refusal that only says "not now" is asked again for up to
    ``wait`` seconds, so a node that is busy for a moment is not taken for one that is refused."""
    model, node = lane.split("@", 1)
    ask = {"model": lane, "messages": [{"role": "user", "content": "ok"}], "max_tokens": 1}
    until = time.monotonic() + wait
    while True:
        # as before every turn; a node the hub does not know shows in the request below
        with contextlib.suppress(Exception):
            clear(node, model)
        try:
            api("POST", "/v1/chat/completions", {**ask, "stream": False}, timeout=900)
            return ""
        except urllib.error.HTTPError as exc:
            code, message = _refusal(exc)
            refused = f"HTTP {exc.code} {code}: {message}"
            left = until - time.monotonic()
            if exc.code != 503 or code not in PREFLIGHT_WAIT_CODES or left <= 0:
                return refused
            try:
                pause = float(exc.headers.get("Retry-After") or 30) if exc.headers else 30.0
            except ValueError:
                pause = 30.0
            print(f"[{lane}] preflight: {refused}; asking again", flush=True)
            time.sleep(max(1.0, min(pause, left)))
        except Exception as exc:  # a hub that cannot be reached is no measurement either
            return f"{type(exc).__name__}: {exc}"


def run_lane(
    lane: str,
    cases,
    project,
    rnd,
    results: dict,
    traces: list | None = None,
    seed: int = 0,
    runs: int = 1,
) -> None:
    rows: list[dict] = []
    if refused := preflight(lane):
        # the hub would answer every case of this lane on another node's model: no measurement
        print(
            f"[{lane}] not measured: the hub does not serve this pick now ({refused})", flush=True
        )
        results[lane] = [
            {
                "case": c[0],
                "lane": lane,
                "pass": False,
                "problems": [f"not measured: the hub does not serve {lane} now ({refused})"],
                "metrics": {},
            }
            for c in cases
        ]
        # the lane's file too, so `compare` shows the round's lane as not measured instead of leaving it out
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / f"{rnd}_{lane.replace('@', '_')}.json").write_text(
            json.dumps(results[lane], ensure_ascii=False, indent=1)
        )
        return
    # #570: a case is judged by several runs (sampling and batching make two runs differ); run k of every case
    # before run k+1 of any, so a slow drift of the node does not land on one case
    for case, run in [(c, k) for k in range(1, runs + 1) for c in cases]:
        try:
            rows += run_case(case, lane, project, rnd, traces, seed, run if runs > 1 else 0)
        except Exception as exc:
            rows.append(
                {
                    "case": case[0],
                    "lane": lane,
                    "pass": False,
                    "problems": [f"crashed: {exc}"],
                    "metrics": {},
                    **({"run": run} if runs > 1 else {}),
                }
            )
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / f"{rnd}_{lane.replace('@', '_')}.json").write_text(
            json.dumps(rows, ensure_ascii=False, indent=1)
        )
        print(f"[{lane}] {case[0]} done", flush=True)
    results[lane] = rows


def share(x: float | None) -> str:
    return "" if x is None else f"{round(x * 100)} %"


def where(m: dict, lane: str) -> str:
    """The requests that ran elsewhere than the lane's model and node, with their count (#570); empty = all at home."""
    return ", ".join(f"{k} {n}" for k, n in (m.get("placed") or {}).items() if k != lane)


def fired(m: dict) -> str:
    return ", ".join(
        f"{k.removeprefix('code:')} {n}" for k, n in sorted((m.get("guards") or {}).items())
    )


def per_case(rows: list[dict]) -> str:
    """Passes per case over the runs of a round, e.g. ``U3 2/3`` (#570: a case is judged by several runs)."""
    seen: dict[str, list[bool]] = {}
    for r in rows:
        seen.setdefault(r["case"], []).append(bool(r["pass"]))
    return ", ".join(f"{c} {sum(v)}/{len(v)}" for c, v in seen.items())


def table(results: dict) -> str:
    lines = [
        "| lane | case | run | pass | s | runs | calls | prompt mean/max | cached | elsewhere | tools (failed) | guards | stops | problems |",
        "|" + "---|" * 14,
    ]
    for lane, rows in results.items():
        for r in rows:
            m = r.get("metrics") or {}
            lines.append(
                f"| {lane} | {r['case']} | {r.get('run', '')} | {'ok' if r['pass'] else 'FAIL'} | {r.get('seconds', '')} | "
                f"{m.get('runs', '')} | {m.get('calls', '')} | {m.get('prompt_mean', '')}/{m.get('prompt_max', '')} | "
                f"{share(m.get('cached_share'))} | {where(m, lane)} | {m.get('tool_calls', '')} ({m.get('tool_failed', '')}) | "
                f"{fired(m)} | {','.join(m.get('stops') or [])} | {'; '.join(r['problems'])[:160]} |"
            )
        ok = sum(1 for r in rows if r["pass"])
        lines.append(f"| {lane} | **total** | | **{ok}/{len(rows)}** | | | | | | | | | | |")
        if any(r.get("run") for r in rows):
            lines.append(f"| {lane} | **per case** | | | | | | | | | | | | {per_case(rows)} |")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("round")
    ap.add_argument("lanes")
    ap.add_argument("--only", default="")
    ap.add_argument(
        "--project",
        default=None,
        help=f"TEST project id for F7 and C3 (default: the project titled {F7_PROJECT!r})",
    )
    ap.add_argument(
        "--trace",
        action="store_true",
        help="also write ROUND_trace.json: steps, sizes and timings per turn",
    )
    ap.add_argument(
        "--seed",
        type=int,
        default=0,
        help="fixed sampling seed for the run (hub setting measure_seed, #570)",
    )
    ap.add_argument(
        "--runs", type=int, default=1, help="runs of every case (judge a case by at least 3, #570)"
    )
    args = ap.parse_args()
    if args.runs < 1 or args.seed < 0:
        sys.exit("--runs must be at least 1 and --seed not negative")
    only = {x.strip() for x in args.only.split(",") if x.strip()}
    cases = [c for c in CASES if not only or c[0] in only or any(o in c[0] for o in only)]
    results: dict = {}
    lanes = args.lanes.split(",")
    if any(lane.split("@", 1)[1] in EXCLUDE for lane in lanes):
        sys.exit("a lane runs on an excluded node")
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    # first: a hub without measure_seed refuses here, before anything else is changed (#635 review)
    seed_before = set_seed(args.seed) if args.seed else None
    try:
        table_before = keep_free(EXCLUDE, lanes)
    except BaseException:  # keep_free refuses with sys.exit: the seed goes back too
        if seed_before is not None:
            put_back_seed(seed_before)
        raise
    project, how = args.project, "given"
    if any(c[0] in PROJECT_CASES for c in cases):
        # once for all lanes (they run at the same time): a trashed or missing project is set up here
        try:
            project, how = f7_project(args.project)
        except BaseException:
            if table_before is not None:
                api("PUT", "/api/scheduling/applications", {"rows": table_before})
            if seed_before is not None:
                put_back_seed(seed_before)
            raise
        print(f"F7 project: {project} ({how})", flush=True)
    # background work (chat summaries, the second look) would load its own models on a lane's node
    # in the middle of a measurement (2026-12-04: a 30B model pushed the measured one off the card)
    api("POST", "/api/scheduling/pause", {"minutes": 180})
    original = isolate(lanes)
    traces: list | None = [] if args.trace else None
    threads = [
        threading.Thread(
            target=run_lane,
            args=(lane, cases, project, args.round, results, traces, args.seed, args.runs),
        )
        for lane in args.lanes.split(",")
    ]
    for t in threads:
        t.start()
    try:
        for t in threads:
            t.join()
    finally:
        # first, on its own: a later put-back that fails must not leave the TEST project out of the trash
        if project and how in ("restored", "created"):
            with contextlib.suppress(Exception):  # back into the trash: nothing stays changed
                api("POST", f"/api/project/projects/{project}/trash", {})
        api("PUT", "/api/scheduling/pools", {"pools": original})
        if table_before is not None:
            api("PUT", "/api/scheduling/applications", {"rows": table_before})
        # a run that was stopped leaves its agent tasks running in the hub; they would load their
        # model in the middle of the next measurement (2026-12-04)
        for (tid,) in psql(
            "select t.id from agent_tasks t join messages m on m.agent_task_id=t.id join conversations c "
            "on c.id=m.conversation_id where c.title like 'TEST yard %s %%' and t.status in ('queued','running')"
            % args.round
        ):
            with contextlib.suppress(Exception):  # a task that ended meanwhile
                api("POST", f"/api/agent/tasks/{tid}/cancel", {})
        api("POST", "/api/scheduling/pause", {"minutes": 0})
        if seed_before is not None:
            put_back_seed(seed_before)
        if traces is not None:
            print(f"trace: {write_trace(args.round, traces)}", flush=True)
    text = table(results)
    (OUT / f"{args.round}_table.md").write_text(text + "\n")
    print(text)
    return 0


def summary(rows: list[dict]) -> dict:
    """The numbers of one lane of one round: passes, abnormal runs, prompt sizes, cached share, requests that ran
    elsewhere than the lane, failed tools, guards that fired, time."""
    ms = [r.get("metrics") or {} for r in rows]
    calls = [m for m in ms if m.get("calls")]
    prompt = sum(
        m.get("prompt_tokens") or 0 for m in ms
    )  # of the model requests (job_records, #570)
    cached = sum(m.get("cached_tokens") or 0 for m in ms)
    return {
        "pass": f"{sum(1 for r in rows if r['pass'])}/{len(rows)}",
        "runs": sum(m.get("runs") or 0 for m in ms),
        "abnormal": sum(len(m.get("stops") or []) for m in ms),
        "calls": sum(m.get("calls") or 0 for m in ms),
        "prompt_mean": round(
            sum(m["prompt_mean"] * m["calls"] for m in calls)
            / max(sum(m["calls"] for m in calls), 1)
        ),
        "prompt_max": max((m.get("prompt_max") or 0 for m in ms), default=0),
        "prompt_total": sum(m.get("prompt_total") or 0 for m in ms),
        "tools": sum(m.get("tool_calls") or 0 for m in ms),
        "tools_failed": sum(m.get("tool_failed") or 0 for m in ms),
        "seconds": round(sum(r.get("seconds") or 0 for r in rows)),
        "cached_share": round(cached / prompt, 2) if prompt else None,
        "elsewhere": sum(
            n
            for r in rows
            for k, n in ((r.get("metrics") or {}).get("placed") or {}).items()
            if k != r["lane"]
        ),
        "guards": sum(n for m in ms for n in (m.get("guards") or {}).values()),
    }


def compare(rounds: list[str]) -> str:
    """One line per round and lane, from the stored results."""
    head = (
        "| round | lane | pass | runs | abnormal | calls | prompt mean | prompt max | prompt total | cached | elsewhere "
        "| tools (failed) | guards | s |"
    )
    lines = [head, "|" + "---|" * 14]
    for rnd in rounds:
        for f in sorted(OUT.glob(f"{rnd}_*.json")):
            if f.name == f"{rnd}_trace.json":  # the trace file (#582) is no lane's results
                continue
            s = summary(json.loads(f.read_text()))
            lane = f.stem[len(rnd) + 1 :]
            lines.append(
                f"| {rnd} | {lane} | {s['pass']} | {s['runs']} | {s['abnormal']} | {s['calls']} | {s['prompt_mean']} | "
                f"{s['prompt_max']} | {s['prompt_total']} | {share(s['cached_share'])} | {s['elsewhere']} | "
                f"{s['tools']} ({s['tools_failed']}) | {s['guards']} | {s['seconds']} |"
            )
    return "\n".join(lines)


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "compare":
        print(compare(sys.argv[2:]))
        raise SystemExit(0)
    if len(sys.argv) == 3 and sys.argv[1] == "trace":
        print(write_trace(sys.argv[2], trace_round(sys.argv[2])))
        raise SystemExit(0)
    raise SystemExit(main())
