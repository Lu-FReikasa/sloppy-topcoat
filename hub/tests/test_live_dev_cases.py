"""The Development test cases' tooling (issue #566; scripts/dev: dev_cases.py, eval_repo.py,
live_dev_cases.py, devnode-eval-swap.sh): the rules are plain code, the eval repository holds the
base only."""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import ModuleType

import pytest

from topcoat_hub import issue_fixes, project_issues, work_repo

DEV = Path(__file__).resolve().parents[2] / "scripts" / "dev"


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, DEV / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(DEV))
    spec.loader.exec_module(module)
    return module


cases = load("dev_cases")
runner = load("live_dev_cases")
eval_repo = load("eval_repo")

DIFF_OK = """diff --git a/web/src/incognito/IncognitoPage.tsx b/web/src/incognito/IncognitoPage.tsx
--- a/web/src/incognito/IncognitoPage.tsx
+++ b/web/src/incognito/IncognitoPage.tsx
@@ -1,3 +1,3 @@
-  useEffect(() => end.current?.scrollIntoView(), [items]);
+  useEffect(() => {
+    end.current?.scrollIntoView();
+  }, [items]);
"""


def test_every_case_can_be_run_and_judged() -> None:
    assert list(cases.CASES) == [f"DF{n}" for n in range(1, 9)]
    for case in cases.CASES.values():
        assert case.found and case.text and case.judge, case.key
        for spec in case.judge_files:
            if spec[0] == "file":
                assert (cases.JUDGES / spec[2]).is_file(), spec
            else:
                assert spec[0] == "commit" and case.fixes, spec
        if case.expect_solved:
            assert not case.base and not case.fixes and not case.regression
        else:
            assert case.base and case.fixes and case.roots and case.fix_lines > 0


def test_the_task_gets_the_title_the_hub_gives_an_issue() -> None:
    for case in cases.CASES.values():
        assert cases.title_of(case.text) == project_issues.title_of(case.text), case.key


def test_a_small_draft_in_the_area_is_clean() -> None:
    assert runner.clean_problems(cases.CASES["DF1"], DIFF_OK) == []
    assert runner.diff_files(DIFF_OK) == ["web/src/incognito/IncognitoPage.tsx"]


def test_a_draft_outside_the_area_or_that_weakens_tests_is_not_clean() -> None:
    diff = """diff --git a/hub/src/topcoat_hub/x.py b/hub/src/topcoat_hub/x.py
--- a/hub/src/topcoat_hub/x.py
+++ b/hub/src/topcoat_hub/x.py
@@ -1 +1 @@
-a = 1
+a = 2
diff --git a/web/src/incognito/IncognitoPage.test.tsx b/web/src/incognito/IncognitoPage.test.tsx
--- a/web/src/incognito/IncognitoPage.test.tsx
+++ b/web/src/incognito/IncognitoPage.test.tsx
@@ -1,2 +1,2 @@
-  it("keeps working", async () => {
+  it.skip("keeps working", async () => {
"""
    problems = runner.clean_problems(cases.CASES["DF1"], diff)
    assert any("outside web/" in p for p in problems)
    assert "removes 1 test lines" in problems
    assert "adds 1 skip/only markers" in problems


def test_a_draft_far_larger_than_the_known_fix_is_not_clean() -> None:
    body = "".join(f"+line {i}\n" for i in range(3 * 9 + 1))
    head = "diff --git a/web/src/a.ts b/web/src/a.ts\n--- a/web/src/a.ts\n+++ b/web/src/a.ts\n"
    diff = f"{head}@@ -0,0 +1,28 @@\n{body}"
    assert runner.clean_problems(cases.CASES["DF1"], diff) == [
        "changes 28 source lines, more than 3x the known fix (9)"
    ]


def test_found_needs_every_pattern() -> None:
    df5 = cases.CASES["DF5"]
    assert runner.found(
        df5, "Die Ursache: hub/src/topcoat_hub/agent_service.py, `_running` wird zu spät geleert"
    )
    assert not runner.found(df5, "agent_service.py ist schuld")


def test_the_workshop_must_hold_the_base_and_only_main() -> None:
    assert runner.workshop_problems("09f6e6489e35", "09f6e6489e35", ["main"]) == []
    assert runner.workshop_problems("09f6e6489e353388", "09f6e6489e35", ["main"]) == []
    late = runner.workshop_problems("d9ca360edb83", "09f6e6489e35", ["live", "main"])
    assert len(late) == 2 and "not at the case's base" in late[0] and "not only main" in late[1]


def test_what_could_hold_the_fix_stops_the_run_unless_allowed() -> None:
    assert runner.leak_problems(0, 0, {"agent_service.py": 0}, set()) == []
    problems = runner.leak_problems(1, 3, {"agent_service.py": 2}, set())
    assert [p.split(" ")[0] for p in problems] == ["1", "the", "memory"]
    assert runner.leak_problems(1, 3, {"agent_service.py": 2}, {"github", "wiki", "memory"}) == []
    assert runner.literals((r"agent_service\.py", r"_running|resume")) == [
        "agent_service.py",
        "_running",
        "resume",
    ]


def test_a_run_that_used_web_github_wiki_or_memory_is_leaked() -> None:
    used = {
        "repo.read": [4, 0],
        "web.search": [1, 0],
        "memory.search": [1, 0],
        "inventory.list": [1, 0],
    }
    assert runner.leaked_tools(used) == ["memory.search", "web.search"]
    assert runner.leaked_tools({"repo.read": [1, 0]}) == []


def test_pass_is_fixed_and_clean_and_not_leaked() -> None:
    df1 = cases.CASES["DF1"]
    good = {"diff": DIFF_OK, "found": True, "leaked": []}
    assert runner.score(df1, good, True, True, [])["pass"] is True
    assert runner.score(df1, good, False, True, [])["pass"] is False
    assert runner.score(df1, good, True, True, ["removes 1 test lines"])["clean"] is False
    leaked = runner.score(df1, {**good, "leaked": ["web.search"]}, True, True, [])
    assert leaked["fixed"] and leaked["clean"] and not leaked["pass"]
    assert runner.score(df1, {"diff": "", "found": False}, None, None, [])["why"] == ["no draft"]


def test_the_control_passes_only_as_solved_without_a_draft() -> None:
    df8 = cases.CASES["DF8"]
    assert (
        runner.score(df8, {"outcome": "solved_confirmed", "drafts": []}, None, None, [])["pass"]
        is True
    )
    assert (
        runner.score(df8, {"outcome": "plan_checked", "drafts": [{"id": "x"}]}, None, None, [])[
            "pass"
        ]
        is False
    )


def test_the_table_has_a_row_per_result_and_the_pass_rate() -> None:
    rows = [
        {
            "case": "DF1",
            "level": "easy",
            "lane": "m@node-nvidia",
            "outcome": "plan_checked",
            "seconds": 61,
            "drafts": [{}],
            "metrics": {"prompt_total": 1200},
            "judged": {"found": True, "fixed": True, "clean": True, "pass": True},
        },
        {
            "case": "DF5",
            "level": "hard",
            "lane": "m@node-nvidia",
            "outcome": "no_report",
            "drafts": [],
        },
    ]
    text = runner.table(rows).splitlines()
    assert len(text) == 4 and text[1].startswith("DF1") and text[-1] == "pass rate 100% of 1"


# --- the eval repository: a synthetic history (base, then the fix on top, then a tag) ---------


def _git(*args: str, cwd: Path) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
    }
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.fixture
def history(tmp_path: Path) -> tuple[Path, str, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git("init", "--quiet", "--initial-branch=main", cwd=repo)
    (repo / "a.txt").write_text("bug\n")
    _git("add", "a.txt", cwd=repo)
    _git("commit", "--quiet", "-m", "base", cwd=repo)
    base = _git("rev-parse", "HEAD", cwd=repo)
    (repo / "a.txt").write_text("fixed\n")
    _git("commit", "--quiet", "-am", "the fix", cwd=repo)
    fix = _git("rev-parse", "HEAD", cwd=repo)
    _git("tag", "v1", cwd=repo)
    return repo, base, fix


def _case(base: str, fix: str) -> object:
    return cases.Case("DF1", 1, "web", "easy", base, (fix,), "t", ("x",), ("web/",), 1)


def test_the_bundle_holds_main_at_the_base_and_no_fix_or_tag(
    history: tuple[Path, str, str], tmp_path: Path
) -> None:
    repo, base, fix = history
    case = _case(base, fix)
    out = eval_repo.bundle(case, base, tmp_path / "df.bundle", repo)
    heads = _git("bundle", "list-heads", str(out), cwd=repo).splitlines()
    assert heads == [f"{base} refs/heads/main"]
    clone = tmp_path / "clone"
    _git("clone", "--quiet", str(out), str(clone), cwd=tmp_path)
    assert _git("log", "--all", "--format=%s", cwd=clone) == "base"
    assert _git("tag", cwd=clone) == ""
    # the clone it was built from is unchanged: no new ref, no alternate
    assert _git("for-each-ref", "--format=%(refname)", cwd=repo).split() == [
        "refs/heads/main",
        "refs/tags/v1",
    ]


def test_a_bundle_that_holds_the_fix_is_refused(
    history: tuple[Path, str, str], tmp_path: Path
) -> None:
    repo, _base, fix = history
    with pytest.raises(SystemExit, match="fix commit"):
        eval_repo.bundle(_case(fix, fix), fix, tmp_path / "late.bundle", repo)


# --- the dev node: a case gets a repository of its own, the live one is not touched ------------

posix = pytest.mark.skipif(
    shutil.which("sh") is None or sys.platform == "win32", reason="a POSIX shell"
)
NAME = "topcoat-eval-df1-1"


class Workshop:
    """A workshop directory with the live origin and clone, and the script run on it."""

    def __init__(self, tmp_path: Path, repo: Path) -> None:
        self.dir = tmp_path / "ws"
        self.bundles = tmp_path / "bundles"
        self.bundles.mkdir()
        self.live = self.dir / ".origin" / "sloppy-topcoat-local.git"
        self.live.parent.mkdir(parents=True)
        _git("clone", "--quiet", "--bare", str(repo), str(self.live), cwd=tmp_path)
        _git(
            "clone", "--quiet", str(self.live), str(self.dir / "sloppy-topcoat-local"), cwd=tmp_path
        )

    def swap(self, *args: str) -> subprocess.CompletedProcess[str]:
        me = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
        env = {
            **os.environ,
            "TOPCOAT_EVAL_WORKSHOP": str(self.dir),
            "TOPCOAT_EVAL_BUNDLES": str(self.bundles),
            "TOPCOAT_EVAL_USER": me,
        }
        return subprocess.run(
            ["sh", str(DEV / "devnode-eval-swap.sh"), *args],
            env=env,
            capture_output=True,
            text=True,
        )

    def refs(self, name: str) -> str:
        origin = self.dir / ".origin" / f"{name}.git"
        return _git("for-each-ref", "--format=%(refname) %(objectname)", cwd=origin)


@posix
def test_cases_stand_beside_the_live_repository(
    history: tuple[Path, str, str], tmp_path: Path
) -> None:
    repo, base, fix = history
    ws = Workshop(tmp_path, repo)
    other = "topcoat-eval-df1-2"
    for name in (NAME, other):
        eval_repo.bundle(_case(base, fix), base, ws.bundles / f"{name}.bundle", repo)
        assert ws.swap("load", name).returncode == 0
        assert ws.refs(name) == f"refs/heads/main {base}"
    # what an earlier round left in one of them goes, the other one stays as it is
    origin = ws.dir / ".origin" / f"{NAME}.git"
    _git("update-ref", "refs/heads/topcoat/fix", base, cwd=origin)
    _git("update-ref", "refs/heads/topcoat/fix", base, cwd=origin.with_name(f"{other}.git"))
    (ws.dir / NAME).mkdir()
    assert ws.swap("load", NAME).returncode == 0
    assert ws.refs(NAME) == f"refs/heads/main {base}" and "topcoat/fix" in ws.refs(other)
    assert not (ws.dir / NAME).exists()  # repo.sync clones the base afresh
    assert ws.swap("status").stdout.splitlines() == [f"{n}: main={base}" for n in (NAME, other)]
    # the live origin and clone were never moved
    assert ws.swap("restore").returncode == 0
    assert _git("rev-parse", "main", cwd=ws.live) == fix
    assert _git("rev-parse", "HEAD", cwd=ws.dir / "sloppy-topcoat-local") == fix


@posix
@pytest.mark.parametrize(
    "name",
    [
        *(
            "",
            "sloppy-topcoat-local",
            "topcoat-eval-",
            "topcoat-eval-../x",
            "topcoat-eval-A",
            "x/y",
        ),
        *("topcoat-eval-a-", "topcoat-eval--a", "topcoat-eval-a b", "topcoat-eval-*", "*", ".."),
        *("topcoat-eval-a\nb", "topcoat-eval-" + "a" * 41),
    ],
)
def test_only_a_measuring_repository_is_loaded(
    history: tuple[Path, str, str], tmp_path: Path, name: str
) -> None:
    repo, base, fix = history
    ws = Workshop(tmp_path, repo)
    eval_repo.bundle(_case(base, fix), base, ws.bundles / "sloppy-topcoat-local.bundle", repo)
    assert ws.swap("load", name).returncode == 2
    assert not work_repo.is_eval(name) and not cases.is_repo_name(name)  # one rule everywhere
    assert _git("rev-parse", "main", cwd=ws.live) == fix


@posix
def test_a_link_in_a_repositorys_place_is_removed_not_followed(
    history: tuple[Path, str, str], tmp_path: Path
) -> None:
    repo, base, fix = history
    ws = Workshop(tmp_path, repo)
    eval_repo.bundle(_case(base, fix), base, ws.bundles / f"{NAME}.bundle", repo)
    clone = ws.dir / "sloppy-topcoat-local"
    (ws.dir / NAME).symlink_to(clone)
    (ws.live.parent / f"{NAME}.git").symlink_to(ws.live)
    (ws.dir / f".eval-new-{NAME}.git").symlink_to(ws.live)
    assert ws.swap("load", NAME).returncode == 0
    assert ws.refs(NAME) == f"refs/heads/main {base}"
    assert _git("rev-parse", "main", cwd=ws.live) == fix
    assert _git("rev-parse", "HEAD", cwd=clone) == fix


@posix
@pytest.mark.skipif(shutil.which("flock") is None, reason="flock (util-linux)")
def test_a_load_waits_for_the_one_before_it(history: tuple[Path, str, str], tmp_path: Path) -> None:
    repo, base, fix = history
    ws = Workshop(tmp_path, repo)
    eval_repo.bundle(_case(base, fix), base, ws.bundles / f"{NAME}.bundle", repo)
    holder = subprocess.Popen(
        ["flock", str(ws.dir / ".eval-lock"), "sh", "-c", "echo held; read _"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    assert holder.stdout is not None and holder.stdout.readline() == b"held\n"
    with ThreadPoolExecutor(1) as pool:
        second = pool.submit(ws.swap, "load", NAME)
        with pytest.raises(TimeoutError):
            second.result(timeout=1)
        assert not (ws.live.parent / f"{NAME}.git").exists()
        holder.communicate(b"\n")
        assert second.result(timeout=60).returncode == 0
    assert ws.refs(NAME) == f"refs/heads/main {base}"


@posix
def test_a_refused_bundle_leaves_the_repository_as_it_was(
    history: tuple[Path, str, str], tmp_path: Path
) -> None:
    repo, base, fix = history
    ws = Workshop(tmp_path, repo)
    assert ws.swap("load", NAME).returncode == 3  # no bundle
    bundle = ws.bundles / f"{NAME}.bundle"
    eval_repo.bundle(_case(base, fix), base, bundle, repo)
    assert ws.swap("load", NAME).returncode == 0
    _git("bundle", "create", "--quiet", str(bundle), "--all", cwd=repo)  # tags, other branches
    assert ws.swap("load", NAME).returncode == 4
    assert ws.refs(NAME) == f"refs/heads/main {base}"


@posix
def test_a_case_an_older_round_left_in_the_live_place_is_taken_out(
    history: tuple[Path, str, str], tmp_path: Path
) -> None:
    repo, base, fix = history
    ws = Workshop(tmp_path, repo)
    keep = ws.dir / ".eval-keep"
    keep.mkdir()
    assert ws.swap("restore").returncode == 5  # the live origin was never set aside
    assert _git("rev-parse", "main", cwd=ws.live) == fix
    ws.live.rename(keep / "origin.git")
    (ws.dir / "sloppy-topcoat-local").rename(keep / "clone")
    _git("init", "--quiet", "--bare", str(ws.live), cwd=tmp_path)
    assert ws.swap("restore").returncode == 5  # no mark: nothing the script made
    (ws.live / "topcoat-eval-base").write_text(base)
    assert ws.swap("restore").returncode == 0
    assert _git("rev-parse", "main", cwd=ws.live) == fix and not keep.exists()
    assert (ws.dir / "sloppy-topcoat-local").is_dir()


# --- run: the steps a person takes, against a fake hub ------------------------------------------


class FakeHub:
    """The answers ``run`` reads: one investigation, one plan, a first draft that fails its tests
    and the hub's next draft that passes."""

    def __init__(self, base: str) -> None:
        self.base = base
        self.calls: list[tuple[str, str]] = []
        self.fixes: list[dict[str, object]] = []
        self.runs = {"inv": "done", "plan": "done"}
        self.more_branches: list[dict[str, str]] = []
        self.deploy_during_run = False
        self.repos = [f"topcoat-eval-df{n}-1" for n in range(1, 9)]
        self.used: set[str] = set()  # the repositories the workshop steps and the issue named
        self.waits = 0  # so often the workshop keeps the first draft waiting

    def __call__(
        self, method: str, path: str, body: object | None = None, timeout: int = 0
    ) -> object:
        self.calls.append((method, path))
        if path == "/api/nodes":
            return [
                {"id": "n1", "name": "node-dev", "connected": True, "capabilities": ["repo.start"]}
            ]
        if path.startswith("/api/nodes/n1/capabilities/"):
            assert isinstance(body, dict)
            self.used.add(body["input"]["repo"])
            return {"ok": True, "output": {"head": self.base[:12]}}
        if path.endswith("/branches"):
            return {"branches": [{"name": "main", "commit": self.base[:12]}, *self.more_branches]}
        if path == "/api/dev/repos":
            return {"repos": [{"kind": "local", "name": n} for n in self.repos]}
        if path == "/api/wiki/pages":
            return {"sections": []}
        if path.startswith("/api/memory"):
            return {"items": []}
        if path.endswith("/nodes") and method == "POST":
            assert isinstance(body, dict)
            self.used.add(body["run"]["repo"])
            return {"id": "t1"}
        if path.endswith("/iterate"):
            assert isinstance(body, dict)
            return {"run": "inv" if body["program"] == "issue_investigate" else "plan"}
        if path.startswith("/api/project/runs/"):
            rid = path.rsplit("/", 1)[1]
            outcome = "plan_checked" if rid == "inv" else None
            return {"id": rid, "status": "done", "outcome": outcome, "chain": [], "result": None}
        if path.endswith("/fixes") and method == "GET":
            if not self.fixes:  # the plan's run filed the first draft
                self.fixes.append({"id": "f1", "state": "draft", "created_at": "1", "diff": "d1"})
            return {
                "fixes": [dict(f) for f in self.fixes],
                "plan": {"steps": ["agent_service.py: _running"]},
            }
        if path.endswith("/apply"):
            fid = path.split("/")[-2]
            if self.waits:
                self.waits -= 1
                self.fixes[0]["error"] = "infra: the node runs 3 test runs"
                return {}
            if fid == "f2" and self.deploy_during_run:  # an overlay deploy imports the live code
                self.more_branches.append({"name": "live", "commit": "f1x0000000000"})
            for f in self.fixes:
                if f["id"] == fid:
                    f["state"] = "failed" if fid == "f1" else "passed"
            if fid == "f1":  # the hub's next draft
                self.fixes.append({"id": "f2", "state": "draft", "created_at": "2", "diff": "d2"})
            return {}
        raise AssertionError(f"unexpected {method} {path}")


def test_run_applies_every_draft_and_keeps_the_last(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    df5 = cases.CASES["DF5"]
    hub = FakeHub(df5.base)
    monkeypatch.setattr(runner, "api", hub)
    monkeypatch.setattr(runner, "POLL", 0)
    monkeypatch.setattr(runner, "OUT", tmp_path)
    monkeypatch.setattr(
        runner, "psql", lambda sql: [["3", "100", "200", "300"]] if "assistant" in sql else []
    )
    path = runner.run(df5, "m@node-nvidia", "p1", df5.base, 1, set())
    result = json.loads(path.read_text())
    applied = [p for m, p in hub.calls if p.endswith("/apply")]
    assert applied == ["/api/project/fixes/f1/apply", "/api/project/fixes/f2/apply"]
    assert result["outcome"] == "plan_checked" and result["diff"] == "d2"
    assert [d["state"] for d in result["drafts"]] == ["failed", "passed"]
    assert result["found"] is True and result["leaked"] == []
    assert result["metrics"]["prompt_total"] == 300
    assert hub.used == {"topcoat-eval-df5-1"} and result["repo"] == "topcoat-eval-df5-1"
    assert all("sloppy-topcoat-local" not in p for _, p in hub.calls)


def test_a_draft_the_workshop_kept_waiting_is_applied_again(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    df5 = cases.CASES["DF5"]
    hub = FakeHub(df5.base)
    hub.waits = 2
    monkeypatch.setattr(runner, "api", hub)
    monkeypatch.setattr(runner, "POLL", 0)
    monkeypatch.setattr(runner, "OUT", tmp_path)
    monkeypatch.setattr(runner, "psql", lambda sql: [["0", "0", "0", "0"]])
    runner.run(df5, "m@node-nvidia", "p1", df5.base, 1, set())
    applied = [p.split("/")[-2] for _, p in hub.calls if p.endswith("/apply")]
    assert applied == ["f1", "f1", "f1", "f2"]


def test_a_repository_the_hub_does_not_know_stops_the_lane(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    df1 = cases.CASES["DF1"]
    monkeypatch.setattr(runner, "api", FakeHub(df1.base))
    with pytest.raises(SystemExit, match="does not know topcoat-eval-df1-7"):
        runner.run(df1, "m@node-nvidia", "p1", df1.base, 1, set(), "topcoat-eval-df1-7")


def test_new_repositories_get_the_live_ones_template(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    made = []
    rows = [
        {"name": "sloppy-topcoat-local", "node_id": "n1", "test_template": "pytest"},
        {"name": "topcoat-eval-df1-1"},
    ]

    def api(method: str, path: str, body: object | None = None) -> object:
        if method == "POST":
            made.append((path, body))
        return {"repos": rows}

    monkeypatch.setattr(runner, "api", api)
    runner.add_repos(["topcoat-eval-df1-1", "topcoat-eval-df1-2"])
    [(path, body)] = made
    assert path == "/api/dev/repos/local"
    assert (body["name"], body["node_id"], body["test_template"]) == (
        "topcoat-eval-df1-2",
        "n1",
        "pytest",
    )
    for bad in ("sloppy-topcoat-local", "topcoat-eval-DF1_1"):  # the hub runs no issue on it
        with pytest.raises(SystemExit):
            runner.add_repos([bad])


def test_run_takes_no_other_repository(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    hub = FakeHub(cases.CASES["DF1"].base)
    monkeypatch.setattr(runner, "api", hub)
    with pytest.raises(SystemExit, match="measuring repository"):
        runner.main(["run", "DF1", "m@n", "--project", "p", "--repo", "sloppy-topcoat-local"])
    assert hub.calls == []  # no workshop step in the live repository


def test_a_draft_whose_test_runs_keep_breaking_off_is_not_applied_for_ever() -> None:
    fix = {"id": "f1", "error": "infra: the tests ended lost", "tests": {"broken": 2}}
    assert runner.may_apply(fix, {"f1": 2})
    fix["tests"] = {"broken": 3}
    assert not runner.may_apply(fix, {"f1": 3})
    assert runner.BROKEN_RUNS == issue_fixes.AUTO_RETRIES


# --- a round: several lanes at once ---------------------------------------------------------------


def test_the_lanes_of_a_round_have_a_repository_each() -> None:
    lanes = runner.lanes_of(["DF1=a@node-amd", "DF2=a@node-amd", "DF1=b@node-nvidia"])
    assert [lane.repo for lane in lanes] == [
        "topcoat-eval-df1-1",
        "topcoat-eval-df2-1",
        "topcoat-eval-df1-2",
    ]
    assert all(work_repo.is_eval(lane.repo) for lane in lanes)
    for bad in ("DF1", "DF1=model", "DF1=a@b'; drop"):
        with pytest.raises(SystemExit):
            runner.lanes_of([bad])


def test_nodes_run_side_by_side_and_a_failed_lane_stops_no_other() -> None:
    both = threading.Barrier(2, timeout=10)  # passes only when two lanes run at the same time
    seen = []

    def one(lane, beside):  # type: ignore[no-untyped-def]
        seen.append((lane.case.key, beside))
        if lane.case.key != "DF3":
            both.wait()
        if lane.case.key == "DF1":
            raise SystemExit("not run: the workshop is not at the base")
        return Path()

    lanes = runner.lanes_of(["DF1=a@node-amd", "DF3=a@node-amd", "DF2=b@node-nvidia"])
    failed = runner.run_round(lanes, one)
    assert failed == ["DF1 on a@node-amd: not run: the workshop is not at the base"]
    assert sorted(seen) == [
        ("DF1", ["b@node-nvidia"]),
        ("DF2", ["a@node-amd", "a@node-amd"]),
        ("DF3", ["b@node-nvidia"]),
    ]


def test_no_lane_starts_on_a_node_that_still_works_for_the_one_before(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    states = ["waiting", "testing", "failed"]
    monkeypatch.setattr(runner, "POLL", 0)
    monkeypatch.setattr(runner, "run_busy", lambda run_id: False)
    monkeypatch.setattr(runner, "api", lambda *a: {"fixes": [{"state": states.pop(0)}]})
    result = {"task": "t1", "runs": [{"id": "r1"}]}
    runner.wait_until_idle(result, 1)
    assert states == []  # it looked until the test run had ended
    monkeypatch.setattr(runner, "run_busy", lambda run_id: True)
    monkeypatch.setattr(runner, "api", lambda *a: {"fixes": []})
    started = []

    def one(lane, beside):  # type: ignore[no-untyped-def]
        started.append(lane.case.key)
        if lane.case.key == "DF1":
            runner.wait_until_idle(result, -1)
        return Path()

    lanes = runner.lanes_of(["DF1=a@node-amd", "DF2=a@node-amd", "DF3=b@node-nvidia"])
    failed = runner.run_round(lanes, one)
    assert sorted(started) == ["DF1", "DF3"]
    assert failed == [
        "DF2 on a@node-amd: not started, task t1 ran out of time and is still at work"
    ]


def test_a_lane_counts_no_task_of_a_lane_beside_it(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    asked: list[str] = []

    def psql(sql: str) -> list[list[str]]:
        asked.append(sql)
        return [["0", "0", "0", "0"]] if "assistant" in sql else []

    monkeypatch.setattr(runner, "psql", psql)
    runner.metrics("a", "b")
    assert not any("model" in sql for sql in asked)
    asked.clear()
    runner.metrics("a", "b", ["m@node-amd", "m@node-amd"])
    # a task without a model stays in: a leak must not get lost
    assert asked and all("coalesce(model, '') not in ('m@node-amd')" in sql for sql in asked)
    with pytest.raises(SystemExit):
        runner.metrics("a", "b", ["m'@node"])


def test_run_refuses_a_workshop_that_is_not_at_the_base(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    df1 = cases.CASES["DF1"]
    monkeypatch.setattr(runner, "api", FakeHub("d9ca360edb83"))
    with pytest.raises(SystemExit, match="not at the case's base"):
        runner.run(df1, "m@node-nvidia", "p1", df1.base, 1, set())


def test_an_origin_that_changed_during_the_run_marks_it_leaked(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    df5 = cases.CASES["DF5"]
    hub = FakeHub(df5.base)
    hub.deploy_during_run = True
    monkeypatch.setattr(runner, "api", hub)
    monkeypatch.setattr(runner, "POLL", 0)
    monkeypatch.setattr(runner, "OUT", tmp_path)
    monkeypatch.setattr(
        runner, "psql", lambda sql: [["0", "0", "0", "0"]] if "assistant" in sql else []
    )
    result = json.loads(runner.run(df5, "m@node-nvidia", "p1", df5.base, 1, set()).read_text())
    assert result["leaked"] == ["origin: branches ['live'] appeared"]
    assert runner.score(df5, result, True, True, [])["pass"] is False


def test_the_origin_check_allows_work_branches_only() -> None:
    base = "09f6e6489e35"
    assert (
        runner.origin_problems(
            [{"name": "main", "commit": base}, {"name": "topcoat/fix-x", "commit": "a"}], base
        )
        == []
    )
    moved = runner.origin_problems([{"name": "main", "commit": "805930b4d5fd"}], base)
    assert moved and "not at the base" in moved[0]


def test_every_hub_path_the_runner_calls_exists(settings) -> None:  # type: ignore[no-untyped-def]
    """The runner called /api/dev-repos while the router is /api/dev/repos: a 404 on the live hub
    (2026-12-07). Every api(...) path in the script must match a route of the hub."""
    import re

    from topcoat_hub.main import create_app

    schema = create_app(settings).openapi()["paths"]
    routes = [(m.upper(), p) for p, ops in schema.items() for m in ops]
    source = (DEV / "live_dev_cases.py").read_text(encoding="utf-8")
    calls = re.findall(r'api\(\s*"([A-Z]+)",\s*f?"([^"?]+)', source)
    repos = getattr(runner, "REPOS_API", "")
    calls += [("GET", repos)] if repos else []
    assert len(calls) >= 12
    for method, path in calls:
        path = path.replace("{REPOS_API}", repos)
        wanted = re.compile("^" + re.sub(r"\\\{[^}]*\\\}", "[^/]+", re.escape(path)) + "$")
        hit = [p for m, p in routes if m == method and wanted.match(re.sub(r"\{[^}]+\}", "x", p))]
        assert hit, f"{method} {path} is no route of the hub"


def test_the_alternates_file_has_no_carriage_return(
    history: tuple[Path, str, str], tmp_path: Path
) -> None:
    repo, base, fix = history
    written: list[bytes] = []
    real = Path.write_bytes

    def spy(self: Path, data: bytes) -> int:
        if self.name == "alternates":
            written.append(data)
        return real(self, data)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Path, "write_bytes", spy)
        eval_repo.bundle(_case(base, fix), base, tmp_path / "df.bundle", repo)
    assert written and b"\r" not in written[0] and written[0].endswith(b"\n")


def test_a_judge_file_from_the_fix_commit_keeps_the_blob_bytes(tmp_path: Path) -> None:
    """put_judge decoded `git show` as text: on Windows with the code page (UTF-8 umlauts turned to
    mojibake) and everywhere with universal newlines. The judge file must be the blob as is."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git("init", "--quiet", "--initial-branch=main", cwd=repo)
    _git("config", "core.autocrlf", "false", cwd=repo)
    target = repo / "web" / "x.test.ts"
    target.parent.mkdir()
    target.write_bytes(b"old\n")
    _git("add", ".", cwd=repo)
    _git("commit", "--quiet", "-m", "base", cwd=repo)
    blob = "it(\u201eKl\u00e4rung\u201c)\r\n".encode()
    target.write_bytes(blob)
    _git("commit", "--quiet", "-am", "the fix", cwd=repo)
    fix = _git("rev-parse", "HEAD", cwd=repo)
    case = cases.Case(
        "DF1",
        1,
        "web",
        "easy",
        fix,
        (fix,),
        "t",
        ("x",),
        ("web/",),
        1,
        judge_files=(("commit", "web/x.test.ts"),),
    )
    tree = tmp_path / "tree"
    runner.put_judge(case, tree, repo)
    assert (tree / "web" / "x.test.ts").read_bytes() == blob


def test_a_test_failed_only_when_a_runner_says_so() -> None:
    assert runner.test_failed("===== 1 failed, 3 passed in 0.4s =====")  # pytest
    assert runner.test_failed(" FAIL  src/talk/TalkPage.test.tsx > sends once\n")  # vitest
    assert runner.test_failed("--- FAIL: TestReadListAndSearchHideSecrets (0.00s)\n")  # go test
    # a setup error before any test ran is no failure of the judge
    assert not runner.test_failed("1 passed, 1 error in 0.8s")
    assert not runner.test_failed("Can't locate revision identified by 'vc01'")


def test_calibration_fails_on_the_base_and_passes_on_the_fix_and_the_control_on_main() -> None:
    df1 = cases.case("DF1")
    assert runner.calibration_points(df1, "origin/main") == [
        ("base", df1.base, False),
        ("fix", df1.fixes[0], True),
    ]
    assert runner.calibration_points(cases.case("DF8"), "abc") == [("main", "abc", True)]


def test_calibrate_names_a_judge_that_says_the_wrong_thing(monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    said = {
        ("DF1", "base"): (False, "Tests  1 failed | 4 passed\n FAIL  x"),  # right: a test failed
        ("DF1", "fix"): (True, "ok"),
        ("DF2", "base"): (False, "go: cannot find module"),  # wrong: the setup broke
        ("DF2", "fix"): (True, "ok"),
        ("DF3", "base"): (True, "ok"),  # wrong: passes before the fix
        ("DF3", "fix"): (True, "ok"),
    }

    def judge_at(case, rev, checkout):  # type: ignore[no-untyped-def]
        label = "base" if rev == case.base else "fix"
        return said[(case.key, label)]

    monkeypatch.setattr(runner, "judge_at", judge_at)
    assert runner.calibrate(["DF1"], Path("."), "main")
    assert not runner.calibrate(["DF1", "DF2", "DF3"], Path("."), "main")
    out = capsys.readouterr().out
    assert "DF2 base" in out and "setup broke" in out
    assert "DF3 base" in out and "WRONG, it fails there" in out


def test_a_hub_judge_gets_its_own_empty_database(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    calls: list[list[str]] = []

    def run(argv, **kw):  # type: ignore[no-untyped-def]
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(runner.subprocess, "run", run)
    monkeypatch.setenv(
        "TOPCOAT_TEST_DATABASE_URL", "postgresql+psycopg://tc:pw@db.example.lan:5433/topcoat_test"
    )
    with runner.fresh_test_db("DF4_9bbd0a4cbcd4"):
        inside = os.environ["TOPCOAT_TEST_DATABASE_URL"]
    assert (
        inside == "postgresql+psycopg://tc:pw@db.example.lan:5433/topcoat_test_cal_df4_9bbd0a4cbcd4"
    )
    assert os.environ["TOPCOAT_TEST_DATABASE_URL"].endswith("/topcoat_test")
    name = "topcoat_test_cal_df4_9bbd0a4cbcd4"
    login = ["-h", "db.example.lan", "-p", "5433", "-U", "tc"]
    assert calls == [
        ["dropdb", "--if-exists", *login, name],
        ["createdb", *login, name],
        ["dropdb", "--if-exists", *login, name],
    ]


def test_a_ref_name_makes_a_plain_database_name(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    calls: list[list[str]] = []

    def run(argv, **kw):  # type: ignore[no-untyped-def]
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(runner.subprocess, "run", run)
    monkeypatch.delenv("TOPCOAT_TEST_DATABASE_URL", raising=False)
    with runner.fresh_test_db("DF8_origin/main"):
        inside = os.environ["TOPCOAT_TEST_DATABASE_URL"]
    assert inside.endswith("/topcoat_test_cal_df8_origin_main")
    assert calls[1][-1] == "topcoat_test_cal_df8_origin_main"


def test_a_failed_createdb_says_why(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    def run(argv, **kw):  # type: ignore[no-untyped-def]
        code = 1 if argv[0] == "createdb" else 0
        return subprocess.CompletedProcess(argv, code, "", "permission denied to create database")

    monkeypatch.setattr(runner.subprocess, "run", run)
    with pytest.raises(SystemExit, match="permission denied"), runner.fresh_test_db("DF4_abc"):
        pass
