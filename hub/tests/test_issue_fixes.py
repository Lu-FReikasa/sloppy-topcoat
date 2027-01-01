"""The fix of an issue (issue_fixes.py, D103, D104): a draft is checked, the person's one click
applies it in the workshop and the tests run, a red test starts the next draft, a passed fix goes
to the host's spool, and the host's outcome is read back."""

import asyncio
import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH
from topcoat_hub import issue_fixes as fx
from topcoat_hub.models import DEV_ADMIN_ID as USER
from topcoat_hub.project_store import ProjectStore
from topcoat_hub.prompt_filter import HIDDEN
from topcoat_hub.tools import Caller

GOOD = {
    "summary": "Fenster folgen beim Ziehen",
    "edits": [{"path": "hub/src/topcoat_hub/x.py", "old": "a = 1\n", "new": "a = 2\n"}],
    "files": [{"path": "hub/tests/test_x.py", "content": "def test_x():\n    assert True\n"}],
}


def red_log(n: int) -> str:
    """The same failing test with other numbers each time: red again, but the repair moves."""
    return RED_LOG.replace("3 == 2", f"{n + 3} == 2")


def edit_no(n: int) -> list[dict[str, str]]:
    """The edits of the ``n``th draft of an issue: a repair writes something new each round."""
    return [{**GOOD["edits"][0], "new": f"a = {n + 2}\n"}]


DIFF = (
    "diff --git a/hub/src/topcoat_hub/x.py b/hub/src/topcoat_hub/x.py\n"
    "--- a/hub/src/topcoat_hub/x.py\n+++ b/hub/src/topcoat_hub/x.py\n@@ -1 +1 @@\n-a = 1\n+a = 2\n"
    "diff --git a/hub/tests/test_x.py b/hub/tests/test_x.py\nnew file mode 100644\n"
    "--- /dev/null\n+++ b/hub/tests/test_x.py\n@@ -0,0 +1 @@\n+x\n"
)


# --- pure -----------------------------------------------------------------------------------------


def test_a_good_draft_is_read_and_shown_as_a_diff() -> None:
    summary, edits, files, problems = fx.parse_fix("```json\n" + json.dumps(GOOD) + "\n```")
    assert problems == [] and summary == GOOD["summary"] and edits == GOOD["edits"]
    text = fx.render(summary, edits, files)
    assert "-a = 1" in text and "+a = 2" in text and "neu: `hub/tests/test_x.py`" in text


def test_a_draft_outside_the_allowed_parts_or_without_change_is_no_fix() -> None:
    bad = {
        "edits": [
            {"path": "web/package.json", "old": "x", "new": "y"},
            {"path": "hub/../etc/passwd", "old": "x", "new": "y"},
            {"path": "hub/a.py", "old": "same", "new": "same"},
        ]
    }
    _, edits, _, problems = fx.parse_fix(json.dumps(bad))
    assert edits == [] and len(problems) == 4  # three edits and "changes nothing"
    assert fx.parse_fix("no json")[3] == ["the answer holds no JSON object"]


def test_the_diff_is_mapped_onto_the_overlay_tests_left_out_web_to_its_source() -> None:
    patch, left_out, refused = fx.overlay_patch(DIFF)
    assert "a/topcoat_hub/x.py" in patch and "b/topcoat_hub/x.py" in patch
    assert "hub/src" not in patch and left_out == ["hub/tests/test_x.py"] and refused == []
    web = (
        DIFF + "diff --git a/web/src/a.ts b/web/src/a.ts\n--- a/web/src/a.ts\n+++ b/web/src/a.ts\n"
    )
    # since 2026-11-20 the GUI's source goes along; the host builds it (hub-fix-overlay.sh)
    patch, _left, refused = fx.overlay_patch(web)
    assert refused == [] and "a/web-src/src/a.ts" in patch and "b/web-src/src/a.ts" in patch
    package = DIFF + "diff --git a/web/package.json b/web/package.json\n"
    assert fx.overlay_patch(package)[2] == ["web/package.json"]
    _s, _e, _f, problems = fx.parse_fix(
        '{"summary": "x", "edits": [{"path": "web/package.json", "old": "a", "new": "b"}]}'
    )
    assert problems and "web/src/" in problems[0]


def test_the_overlay_moves_header_paths_only_not_changed_lines_that_quote_them() -> None:
    diff = (
        "diff --git a/hub/src/topcoat_hub/x.py b/hub/src/topcoat_hub/x.py\n"
        "--- a/hub/src/topcoat_hub/x.py\n+++ b/hub/src/topcoat_hub/x.py\n@@ -1 +1 @@\n"
        '-p = "a/hub/src/topcoat_hub/y.py"\n+p = "b/hub/src/topcoat_hub/y.py"\n'
    )
    patch = fx.overlay_patch(diff)[0]
    assert "+++ b/topcoat_hub/x.py" in patch
    assert (
        '+p = "b/hub/src/topcoat_hub/y.py"' in patch
        and '-p = "a/hub/src/topcoat_hub/y.py"' in patch
    )
    renamed = (
        "diff --git a/hub/src/topcoat_hub/a.py b/hub/src/topcoat_hub/b.py\n"
        "similarity index 100%\nrename from hub/src/topcoat_hub/a.py\n"
        "rename to hub/src/topcoat_hub/b.py\n"
    )
    patch = fx.overlay_patch(renamed)[0]
    assert "rename from topcoat_hub/a.py\n" in patch and "rename to topcoat_hub/b.py\n" in patch


def test_the_security_core_is_found_on_every_header_line() -> None:
    assert fx.core_paths(DIFF) == []
    auth = "diff --git a/hub/src/topcoat_hub/auth.py b/hub/src/topcoat_hub/auth.py\n"
    assert fx.core_paths(DIFF + auth) == ["hub/src/topcoat_hub/auth.py"]
    migration = "diff --git a/hub/migrations/versions/x.py b/hub/migrations/versions/x.py\n"
    assert fx.core_paths(migration) == ["hub/migrations/versions/x.py"]
    # moved out of the core: the old side counts
    moved = (
        "diff --git a/hub/src/topcoat_hub/web_access.py b/hub/src/topcoat_hub/w.py\n"
        "rename from hub/src/topcoat_hub/web_access.py\nrename to hub/src/topcoat_hub/w.py\n"
    )
    assert fx.core_paths(moved) == ["hub/src/topcoat_hub/web_access.py"]
    # a --- / +++ pair without a git header is read too
    plain = "--- a/web/src/auth.ts\n+++ b/web/src/auth.ts\n@@ -1 +1 @@\n-a\n+b\n"
    assert fx.core_paths(plain) == ["web/src/auth.ts"]
    # the fix machinery guards itself; a file that only starts like a core file does not count
    assert fx.core_paths(
        "diff --git a/hub/src/topcoat_hub/issue_fixes.py b/hub/src/topcoat_hub/issue_fixes.py\n"
    )
    # so does the click machinery: the approval-card nonce (D130)
    assert fx.core_paths(
        "diff --git a/hub/src/topcoat_hub/card_nonce.py b/hub/src/topcoat_hub/card_nonce.py\n"
    )
    assert (
        fx.core_paths("diff --git a/hub/src/topcoat_hub/auth.pyx b/hub/src/topcoat_hub/auth.pyx\n")
        == []
    )


@pytest.mark.parametrize(
    "path",
    [
        "hub/src/topcoat_hub/auth/__init__.py",
        "hub/src/topcoat_hub/api/keys/x.py",
        "web/src/auth",
        "web/src/auth.js",
        "web/src/desktop/theme.tsx",
        "web/src/api/client/index.ts",
        "web/src/package.json",
        "web/src/desktop/package.json",
    ],
)
def test_a_file_with_the_import_name_of_a_core_module_is_core(path: str) -> None:
    assert fx.core_paths(f"diff --git a/{path} b/{path}\n") == [path]


@pytest.mark.parametrize(
    "path",
    [
        "hub/src/topcoat_hub/auth_x.py",
        "hub/src/topcoat_hub/ui/auth.py",
        "web/src/auth.test.ts",
        "web/src/authority.ts",
        "web/src/desktop/themes.ts",
    ],
)
def test_a_file_with_a_similar_name_is_not_core(path: str) -> None:
    assert fx.core_paths(f"diff --git a/{path} b/{path}\n") == []


def test_no_other_file_of_the_repository_has_the_import_name_of_a_core_module() -> None:
    root = Path(__file__).resolve().parents[2]
    places = (root / "hub" / "src", root / "web" / "src")
    files = [
        str(p.relative_to(root)).replace("\\", "/")
        for place in places
        for p in place.rglob("*")
        if p.is_file()
    ]
    assert [f for f in files if fx._is_core(f) and f not in fx.SECURITY_CORE] == []


def test_every_security_core_path_exists() -> None:
    # a renamed or misspelt entry would silently stop guarding its file
    root = Path(__file__).resolve().parents[2]
    missing = [c for c in fx.SECURITY_CORE if not (root / c).exists()]
    assert missing == []
    for c in fx.SECURITY_CORE:
        inside = [f"{c}~"] if c.endswith("/") else []  # a directory guards what is in it
        assert fx.core_paths(f"diff --git a/{c}~ b/{c}~\n") == inside
        if not c.endswith("/"):
            assert fx.core_paths(f"diff --git a/{c} b/{c}\n") == [c]


# where a click or a sign-in is checked: a module that does it is in the security core, so a
# model-written fix that removes the check never rolls out on one click (D104)
_CHECKS = re.compile(
    r"card_nonce\.require\(|Depends\(person_user\)|user_of_session\(|user_of_token\("
    r"|origin_ok\(|sign_in_check\("
)


def test_every_module_that_checks_a_click_or_a_sign_in_is_core() -> None:
    root = Path(__file__).resolve().parents[2]
    package = root / "hub" / "src" / "topcoat_hub"
    checking = sorted(
        str(p.relative_to(root)).replace("\\", "/")
        for p in package.rglob("*.py")
        if _CHECKS.search(p.read_text(encoding="utf-8"))
    )
    assert "hub/src/topcoat_hub/api/signin.py" in checking  # the pattern still finds them
    assert [p for p in checking if not fx.core_paths(f"diff --git a/{p} b/{p}\n")] == []


# where a release of the person is still valid, a mandate is looked up, or a deny list is read
_LIMITS = re.compile(r"\.revoked_at\b|\.find_mandate\(|deny\.json|\bdeny\(")


def test_every_module_that_reads_a_release_or_a_deny_list_is_core() -> None:
    root = Path(__file__).resolve().parents[2]
    package = root / "hub" / "src" / "topcoat_hub"
    reading = sorted(
        str(p.relative_to(root)).replace("\\", "/")
        for p in package.rglob("*.py")
        if _LIMITS.search(p.read_text(encoding="utf-8"))
    )
    for name in ("project_mandates", "folder_releases", "desktop_guide", "issue_probes"):
        assert f"hub/src/topcoat_hub/{name}.py" in reading  # the pattern still finds them
    assert [p for p in reading if not fx.core_paths(f"diff --git a/{p} b/{p}\n")] == []


def test_every_file_that_draws_an_approval_card_is_core() -> None:
    # the form stands in a small file of its own, so the page around it stays open to a roll-out
    root = Path(__file__).resolve().parents[2]
    drawing = sorted(
        p.relative_to(root).as_posix()
        for p in (root / "web" / "src").rglob("*.tsx")
        if not p.name.endswith(".test.tsx") and "<TrustedSurface" in p.read_text(encoding="utf-8")
    )
    assert "web/src/project/MessageCards.tsx" in drawing  # the pattern still finds them
    assert [p for p in drawing if not fx.core_paths(f"diff --git a/{p} b/{p}\n")] == []


# what a card imports from a file of our own (`import type` is gone in the build)
_WEB_IMPORT = re.compile(r'\b(?:import|export)\s+(?!type\b)[^;"]*?from\s+"(\.[^"]+)"')
# parts of the cards in shell/ that stay open
_OPEN_PARTS = {"web/src/shell/GuideSteps.tsx", "web/src/shell/SheetSaved.tsx"}


def test_every_part_an_approval_card_draws_is_core() -> None:
    root = Path(__file__).resolve().parents[2]
    waiting = [p for p in fx.SECURITY_CORE if p.startswith("web/src/") and p.endswith("Card.tsx")]
    waiting += [
        p for p in fx.SECURITY_CORE if p.startswith("web/src/project/") and p.endswith(".tsx")
    ]
    parts = set()
    for card in waiting:
        for name in _WEB_IMPORT.findall((root / card).read_text(encoding="utf-8")):
            part = ((root / card).parent / f"{name}.tsx").resolve()
            if part.is_file():
                parts.add(part.relative_to(root).as_posix())
    assert "web/src/chat/BatchCard.tsx" in parts  # the pattern still finds them
    left = sorted(parts - _OPEN_PARTS)
    assert [p for p in left if not fx.core_paths(f"diff --git a/{p} b/{p}\n")] == []


@pytest.mark.parametrize(
    "path",
    [
        "hub/src/topcoat_hub/screen_reads.py",
        "hub/src/topcoat_hub/memory_filter.py",
        "hub/src/topcoat_hub/internal_names.py",
        "hub/src/topcoat_hub/api/folder_releases.py",
        "proto/desktop/deny.json",
        "proto/desktop/settings-pages.json",
        "proto/files/release-deny.json",
        "hub/src/topcoat_hub/sheet_scope.py",
        "hub/src/topcoat_hub/sheet_follow_up.py",
        "hub/src/topcoat_hub/chat_tools.py",
        "hub/src/topcoat_hub/work_repo.py",
        "hub/src/topcoat_hub/kb_proposals.py",
        "hub/src/topcoat_hub/sheet_proposals.py",
        "hub/src/topcoat_hub/place_proposals.py",
        "hub/src/topcoat_hub/project_tools.py",
        "hub/src/topcoat_hub/project_changesets.py",
        "hub/src/topcoat_hub/screen_look.py",
        "web/src/project/AgentScopeForms.tsx",
        "web/src/project/AktenScopeCard.tsx",
        "web/src/project/AppBadge.tsx",
        "web/src/project/ChangeSetCard.tsx",
        "web/src/project/IssueScopeCards.tsx",
        "web/src/project/MessageCards.tsx",
        "web/src/project/PurgeForm.tsx",
        "web/src/project/SingleChanges.tsx",
        "web/src/project/singleChange.ts",
        "web/src/project/WorkshopScopeCard.tsx",
        "web/src/chat/BatchCard.tsx",
        "hub/src/topcoat_hub/blocks/bindings.py",
        "hub/src/topcoat_hub/ui/assets.py",
        "hub/src/topcoat_hub/api/assets.py",
        "hub/src/topcoat_hub/handbook_pictures.py",
        "hub/src/topcoat_hub/api/handbook.py",
        "web/src/api/client.ts",
        "hub/src/topcoat_hub/report_class.py",
        "hub/src/topcoat_hub/serve.py",
        "hub/src/topcoat_hub/protocol.py",
        "hub/src/topcoat_hub/stack_parts.py",
        "hub/src/topcoat_hub/node_actions.py",
        "hub/src/topcoat_hub/fix_selftest.py",
        "hub/src/topcoat_hub/devrepos.py",
        "hub/src/topcoat_hub/releases.py",
        "hub/src/topcoat_hub/updates.py",
        "hub/src/topcoat_hub/api/updates.py",
        "proto/v1/action.schema.json",
        "proto/capabilities.json",
        "proto/ui/applications.json",
        "proto/ui/theme.schema.json",
        "web/src/shell/TrustedSurface.tsx",
        "web/src/shell/trustedStyle.ts",
        "web/src/shell/trustedLook.ts",
        "web/src/shell/ProposalCard.tsx",
        "web/src/shell/SheetScopeCard.tsx",
        "web/src/shell/SheetChangeCard.tsx",
        "web/src/shell/changeWords.ts",
        "web/src/shell/directionMarks.ts",
        "web/src/home/fixDiff.ts",
        "web/src/project/fixHistory.ts",
        "web/src/releases/ReleasesPage.tsx",
        "web/src/releases/sign.ts",
    ],
)
def test_rules_without_a_check_call_are_core_too(path: str) -> None:
    # these hold a rule rather than a check the pattern above finds: a removal from the list must
    # be a decision, not an accident
    assert fx.core_paths(f"diff --git a/{path} b/{path}\n") == [path]


@pytest.mark.parametrize(
    "path",
    [
        "hub/src/topcoat_hub/agent_loop.py",
        "hub/src/topcoat_hub/project_results.py",
        "hub/src/topcoat_hub/api/chat.py",
        "proto/ui/gui-map.json",
        "proto/ui/theme-guide.md",
        "proto/agents/research.json",
        "web/src/i18n/en.json",
        "web/src/releases/releases.css",
        "web/src/shell/GuideSteps.tsx",
        "web/src/project/ChangeSets.tsx",
        "web/src/project/IssuePanel.tsx",
        "web/src/project/MessageBlock.tsx",
        "web/src/project/ProjectForms.tsx",
        "web/src/project/SubtaskView.tsx",
        "web/src/project/TrashPage.tsx",
    ],
)
def test_ordinary_modules_stay_open_to_a_roll_out(path: str) -> None:
    root = Path(__file__).resolve().parents[2]
    assert (root / path).exists()
    assert fx.core_paths(f"diff --git a/{path} b/{path}\n") == []


# --- the service with a workshop that only answers ------------------------------------------------


class FakeTools:
    def __init__(
        self,
        test_state: str = "passed",
        edit_fails: bool = False,
        log: str = "1 passed",
        running_calls: int = 0,
    ) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.edit_runs: list[uuid.UUID | None] = []  # the run each confirmed edit names
        self.running_calls = running_calls  # repo.test_status answers "running" this many times
        self.test_state = test_state
        self.log = log
        self.edit_fails = edit_fails
        self.node = uuid.uuid4()
        self.head = "643dde6abcde"  # the commit the workshop copy stands on
        self.sessions = MagicMock()
        self.sessions.is_connected.return_value = True

    async def proposable_tools(self, caller: Caller) -> list[dict[str, Any]]:
        return [{"capability": "repo.edit", "node_id": str(self.node), "node": "dev-node"}]

    async def invoke(self, caller: Caller, node: uuid.UUID, cap: str, data: dict[str, Any]) -> Any:
        self.calls.append(("invoke", cap, data))
        out: dict[str, Any] = {}
        if cap == "repo.status":
            out = {"clean": True, "head": self.head, "branch": "topcoat/live"}
        elif cap == "repo.diff":
            out = {"diff": DIFF, "truncated": False, "masked": 0}
        elif cap == "repo.test_start":
            out = {"job_id": "a" * 24, "state": "running"}
        elif cap == "repo.test_status":
            if self.running_calls > 0:
                self.running_calls -= 1
                out = {"running": True, "state": "running", "log": ""}
            else:
                out = {"running": False, "state": self.test_state, "log": self.log}
        return {"ok": True, "output": out}

    async def execute_confirmed(
        self,
        caller: Caller,
        node: uuid.UUID,
        cap: str,
        data: dict[str, Any],
        pid: uuid.UUID,
        digest: str,
        task_id: uuid.UUID | None = None,
    ) -> Any:
        self.calls.append(("confirmed", cap, data))
        self.edit_runs.append(task_id)
        if self.edit_fails and cap == "repo.edit":
            return {"ok": False, "error": {"message": "the old text does not occur"}}
        return {"ok": True, "output": {}}


class FakeRuns:
    def __init__(self) -> None:
        self.started: list[dict[str, Any]] = []

    async def start_node(self, user_id: uuid.UUID, node_id: uuid.UUID, **kw: Any) -> Any:
        self.started.append({"node": node_id, **kw})
        return SimpleNamespace(id=uuid.uuid4())


async def _issue(client: TestClient) -> Any:
    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(USER, title=f"Fix {uuid.uuid4().hex[:6]}")
    topic = await store.create_node(USER, project.id, kind="topic", title="Issues")
    return await store.create_node(
        USER, project.id, kind="task", title="Fenster springt", parent_id=topic.id,
        body="Art: issue\n",
        fields={"run": {"application": "dev", "program": "issue_check", "result": ["Diagnose"]}},
    )  # fmt: skip


def _service(client: TestClient, tools: FakeTools, spool: Path | None = None) -> fx.FixService:
    settings = SimpleNamespace(fix_spool_dir=str(spool) if spool else "")
    service = fx.FixService(client.app.state.sessionmaker, tools, settings)
    service.runs = FakeRuns()
    return service


async def settled(service: fx.FixService) -> None:
    """Wait until the service has no background task left. One ``gather`` is not enough: the end of
    a run looks for the next waiting draft in a task of its own, which a test that ends meanwhile
    leaves in the middle of its query (#586)."""
    async with asyncio.timeout(60):
        while waiting := list(service._tasks):
            # no pause after it: a next task that fails at once is still in the set here, and the
            # next gather raises its error; one pass of the loop later nobody would see it
            await asyncio.gather(*waiting)
            # a gather of ended tasks does not give the loop a turn, so their own callback would
            # never take them out, and this would turn forever
            service._tasks.difference_update(waiting)


ADMIN = Caller(USER, True, "gui")


@pytest.mark.asyncio
async def test_apply_runs_the_workshop_steps_and_goes_back_to_live(client: TestClient) -> None:
    issue = await _issue(client)
    tools = FakeTools()
    service = _service(client, tools)
    run = uuid.uuid4()
    fix = await service.create(USER, issue.id, run, GOOD["summary"], GOOD["edits"], GOOD["files"])
    with pytest.raises(fx.FixError):  # an API key, or no admin: refused
        await service.apply(Caller(USER, True, "api"), fix.id)
    await service.apply(ADMIN, fix.id)
    await settled(service)
    done = await service.get(USER, fix.id)
    assert done.state == "passed" and done.base_commit == "643dde6abcde"
    want = f"topcoat/issue-{issue.number.replace('.', '-')}-{fix.id.hex[:6]}"
    assert done.branch == want and "a = 2" in done.diff
    order = [c[1] for c in tools.calls]
    assert order == [
        "repo.status", "repo.start", "repo.edit", "repo.write", "repo.diff", "repo.commit",
        "repo.status", "repo.test_start", "repo.test_status",  # the draft's own test first
        "repo.test_start", "repo.start", "repo.test_status",  # then the whole suite
    ]  # fmt: skip
    assert [c[0] for c in tools.calls if c[1] in ("repo.edit", "repo.write")] == ["confirmed"] * 2
    assert tools.edit_runs == [run, run]  # its screen-read mark goes to the branch (D131)
    assert tools.calls[7][2]["path"] == "tests/test_x.py" and "path" not in tools.calls[9][2]
    assert tools.calls[10][2]["topic"] == "live"  # back to the live code before the tests end


@pytest.mark.asyncio
async def test_a_red_test_starts_the_next_draft_with_the_output(client: TestClient) -> None:
    issue = await _issue(client)
    service = _service(client, FakeTools(test_state="failed"))
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], [])
    await service.apply(ADMIN, fix.id)
    await settled(service)
    assert (await service.get(USER, fix.id)).state == "failed"
    [started] = service.runs.started
    # a whole draft is repaired from its code and its error, not written anew (2026-12-11); the
    # round reads the output from the draft's test run
    assert started["program"] == "issue_repair" and started["iterate"] is True
    node = await ProjectStore(client.app.state.sessionmaker).get_node(USER, issue.id)
    assert node.next_iteration["feedback"].startswith("Reparatur des roten Entwurfs")
    assert "1 passed" in (await service.get(USER, fix.id)).tests["output"]


@pytest.mark.asyncio
async def test_a_red_fix_in_steps_is_repaired_on_the_same_model(client: TestClient) -> None:
    """A whole fix from issue_steps is repaired round by round (issue_repair), not planned anew."""
    from topcoat_hub.models import AgentTask

    issue = await _issue(client)
    run = uuid.uuid4()
    async with client.app.state.sessionmaker() as db:
        db.add(AgentTask(id=run, user_id=USER, prompt="p", title="t", status="done",
                         model="m-pinned@node-nvidia",
                         diagnosis={"program": "issue_steps"}))  # fmt: skip
        await db.commit()
    service = _service(client, FakeTools(test_state="failed"))
    fix = await service.create(USER, issue.id, run, "x", GOOD["edits"], [])
    await service.apply(ADMIN, fix.id)
    await settled(service)
    [started] = service.runs.started
    assert started["program"] == "issue_repair"
    # a pinned run's repair runs on the same model and node (#262: a measuring run measured
    # only its first draft)
    assert started["model"] == "m-pinned@node-nvidia"


@pytest.mark.asyncio
async def test_a_draft_that_failed_before_it_was_whole_is_planned_anew(client: TestClient) -> None:
    issue = await _issue(client)
    service = _service(client, FakeTools())
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], [])
    why = (
        "Schritt 2 (hub/src/topcoat_hub/x.py) passte zweimal nicht: the old text is not in the file"
    )
    await service.refuse_draft(fix.id, why)
    await service.next_draft(await service.get(USER, fix.id), why)
    [started] = service.runs.started
    assert started["program"] == "issue_steps"
    assert not fx.repairable(SimpleNamespace(edits=[], files=[], error="red"))


@pytest.mark.asyncio
async def test_a_red_quick_check_spares_the_whole_suite(client: TestClient) -> None:
    issue = await _issue(client)
    tools = FakeTools(test_state="failed", log=RED_LOG)
    service = _service(client, tools)
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    await service.apply(ADMIN, fix.id)
    await settled(service)
    starts = [c[2] for c in tools.calls if c[1] == "repo.test_start"]
    assert starts == [{"repo": fx.LIVE_REPO, "path": "tests/test_x.py"}]
    assert tools.calls[-1][1] == "repo.start" and tools.calls[-1][2]["topic"] == "live"
    done = await service.get(USER, fix.id)
    assert done.state == "failed" and done.tests["phase"] == "quick"
    assert [s["program"] for s in service.runs.started] == ["issue_repair"]


@pytest.mark.asyncio
async def test_the_repair_goes_on_through_more_failures_than_a_new_plan(client: TestClient) -> None:
    """Each round is small: a third red draft in a row still gets a repair (a new plan stopped at
    the third, AUTO_RETRIES); the same failure three times stops it anyway."""
    issue = await _issue(client)
    tools = FakeTools(test_state="failed")
    service = _service(client, tools)
    for n in range(3):
        tools.log = f"E   KeyError: 'k{n}x'\nFAILED hub/tests/test_x.py::test_{'abc'[n]}\n"
        fix = await service.create(USER, issue.id, None, f"r{n}", edit_no(n), [])
        await service.apply(ADMIN, fix.id)
        await settled(service)
    assert [s["program"] for s in service.runs.started] == ["issue_repair"] * 3


@pytest.mark.asyncio
async def test_plans_that_never_became_a_draft_leave_the_repair_its_rounds(
    client: TestClient,
) -> None:
    """Live 2026-12-12, 2.54: seven refused plans, then the first whole draft, and no repair."""
    issue = await _issue(client)
    tools = FakeTools(test_state="failed")
    service = _service(client, tools)
    for n in range(fx.REPAIR_ROUNDS):
        old = await service.create(USER, issue.id, None, f"plan{n}", [], [])
        await service.refuse_draft(old.id, f"der Plan passt nicht zum Code: {'abcdefg'[n]}")
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], [])
    await service.apply(ADMIN, fix.id)
    await settled(service)
    assert [s["program"] for s in service.runs.started] == ["issue_repair"]


@pytest.mark.asyncio
async def test_a_repair_round_that_did_not_fit_is_a_round_not_a_plan(client: TestClient) -> None:
    """Live 2026-12-16 (2.58): two red whole drafts, then a repair round whose answer had the wrong
    form; the row was counted as plans (AUTO_RETRIES) and stopped. It is a repair round: the next
    round repairs the last whole draft again."""
    from topcoat_hub.models import AgentTask

    issue = await _issue(client)
    tools = FakeTools(test_state="failed")
    service = _service(client, tools)
    for n in range(2):
        tools.log = f"E   KeyError: 'k{n}x'\nFAILED hub/tests/test_x.py::test_{'ab'[n]}\n"
        fix = await service.create(USER, issue.id, None, f"r{n}", edit_no(n), [])
        await service.apply(ADMIN, fix.id)
        await settled(service)
    first, run = uuid.uuid4(), uuid.uuid4()
    async with client.app.state.sessionmaker() as db:
        # the round follows the run before it (#264): it is no new start
        db.add(AgentTask(id=first, user_id=USER, prompt="p", title="t", status="done"))
        await db.flush()
        db.add(AgentTask(id=run, user_id=USER, prompt="p", title="t", status="done",
                         parent_run_id=first,
                         diagnosis={"program": fx.REPAIR_PROGRAM}))  # fmt: skip
        await db.commit()
    misfit = await service.create(USER, issue.id, run, "x", [], [])
    why = "der Entwurf hat nicht die verlangte Form: file 1 (web/x.tsx): the content is cut"
    await service.refuse_draft(misfit.id, why)
    await service.next_draft(await service.get(USER, misfit.id), why)
    assert [s["program"] for s in service.runs.started] == ["issue_repair"] * 3
    # without a whole draft before it, a draft in the wrong form is planned anew as before
    repair, _ = await service._repair_row(await service.get(USER, misfit.id), [misfit])
    assert repair is False


@pytest.mark.asyncio
async def test_an_edit_that_does_not_fit_leaves_the_workshop_on_live(client: TestClient) -> None:
    issue = await _issue(client)
    tools = FakeTools(edit_fails=True)
    service = _service(client, tools)
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], [])
    await service.apply(ADMIN, fix.id)
    await settled(service)
    assert (await service.get(USER, fix.id)).state == "failed"
    last = tools.calls[-1]
    assert last[1] == "repo.start" and last[2]["topic"] == "live" and last[2]["discard"] is True


def test_the_hub_refuses_a_roll_out_onto_another_base_or_a_second_time() -> None:
    """B2 (local-first workflow): the hub knows the overlay build it runs; a fix made on another
    commit, or one the overlay already holds, is refused before the spool with a clear reason."""
    assert fx.base_refusal("643dde6-overlay", "643dde6abcde", "fix-2.1") is None
    assert fx.base_refusal("643dde6-overlay+fix-1.3", "643dde6abcde", "fix-2.1") is None
    code, why = fx.base_refusal("643dde6-overlay+fix-2.1", "643dde6abcde", "fix-2.1") or ("", "")
    assert code == "already_live" and "already carries fix-2.1" in why
    code, why = fx.base_refusal("9f00aa1-overlay", "643dde6abcde", "fix-2.1") or ("", "")
    assert code == "base_changed" and "runs 9f00aa1" in why and "made on 643dde6abcde" in why
    assert fx.base_refusal("9f00aa1-overlay", "", "fix-2.1") is not None
    # an image build or a local hub: the host's script decides
    assert fx.base_refusal("unknown", "643dde6abcde", "fix-2.1") is None
    assert fx.base_refusal("0.4.2", "643dde6abcde", "fix-2.1") is None


@pytest.mark.asyncio
async def test_a_roll_out_onto_a_changed_base_is_refused_before_the_spool(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    issue = await _issue(client)
    (tmp_path / "request").mkdir()
    service = _service(client, FakeTools(), spool=tmp_path)
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    await service.apply(ADMIN, fix.id)
    await settled(service)
    digest = fx.fix_view(await service.get(USER, fix.id))["diff_sha256"]
    monkeypatch.setattr(fx.build_info, "BUILD", "9f00aa1-overlay")
    with pytest.raises(fx.FixError, match="base changed") as refused:
        await service.rollout(ADMIN, fix.id, digest)
    assert refused.value.code == "base_changed"
    assert not any((tmp_path / "request").iterdir())  # nothing queued
    assert (await service.get(USER, fix.id)).state == "passed"  # it can be made again


async def _no_sleep(_: float) -> None:
    return None


async def _passed(client: TestClient, service: fx.FixService) -> Any:
    issue = await _issue(client)
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    await service.apply(ADMIN, fix.id)
    await settled(service)
    assert (await service.get(USER, fix.id)).state == "passed"
    return issue, fix


@pytest.mark.asyncio
async def test_a_deploy_makes_a_passed_fix_on_the_old_build_again(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = FakeTools()
    service = _service(client, tools)
    service.sleep = _no_sleep
    issue, fix = await _passed(client, service)
    monkeypatch.setattr(fx.build_info, "BUILD", "9f00aa1-overlay")
    tools.head = "9f00aa1bcdef"  # the deploy moved the workshop's live code too
    assert await service.rebuild_stale(delay=0) == 1
    await settled(service)
    old = await service.get(USER, fix.id)
    assert old.state == "discarded" and "made again on 9f00aa1-overlay" in (old.error or "")
    [copy] = [f for f in await service.of_issue(USER, issue.id) if f.id != fix.id]
    # the same content, tested again in the workshop; the roll-out is still the person's click
    assert copy.content_hash == fix.content_hash and copy.state == "passed"
    assert copy.decided_by == USER
    # made once: the copy is the newest fix of its issue
    assert await service.rebuild_stale(delay=0) == 0
    # the hook on a node's connect looks once per hub process
    assert await service.rebuild_once() == 0 and service._rebuilt


@pytest.mark.asyncio
async def test_a_current_or_settled_passed_fix_is_not_made_again(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(client, FakeTools())
    service.sleep = _no_sleep
    issue, fix = await _passed(client, service)
    monkeypatch.setattr(fx.build_info, "BUILD", "643dde6-overlay")  # the build it was made on
    assert await service.rebuild_stale(delay=0) == 0
    monkeypatch.setattr(fx.build_info, "BUILD", "9f00aa1-overlay")
    store = ProjectStore(client.app.state.sessionmaker)
    node = await store.get_node(USER, issue.id)
    await store.update_node(USER, issue.id, revision=node.revision, status="done")
    assert await service.rebuild_stale(delay=0) == 0
    assert (await service.get(USER, fix.id)).state == "passed"


@pytest.mark.asyncio
async def test_a_passed_fix_left_for_days_or_of_a_blocked_issue_is_not_made_again(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(client, FakeTools())
    service.sleep = _no_sleep
    issue, fix = await _passed(client, service)
    monkeypatch.setattr(fx.build_info, "BUILD", "9f00aa1-overlay")
    later = fx._now() + fx.REBUILD_MAX_AGE + timedelta(hours=1)
    monkeypatch.setattr(fx, "_now", lambda: later)
    assert await service.rebuild_stale(delay=0) == 0
    monkeypatch.undo()
    monkeypatch.setattr(fx.build_info, "BUILD", "9f00aa1-overlay")
    store = ProjectStore(client.app.state.sessionmaker)
    node = await store.get_node(USER, issue.id)
    await store.update_node(USER, issue.id, revision=node.revision, status="blocked")
    assert await service.rebuild_stale(delay=0) == 0
    assert (await service.get(USER, fix.id)).state == "passed"


@pytest.mark.asyncio
async def test_a_passed_fix_goes_to_the_spool_and_the_outcome_comes_back(
    client: TestClient, tmp_path: Path
) -> None:
    issue = await _issue(client)
    (tmp_path / "request").mkdir()
    service = _service(client, FakeTools(), spool=tmp_path)
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    with pytest.raises(fx.FixError, match="only a fix whose tests passed"):
        await service.rollout(ADMIN, fix.id)
    await service.apply(ADMIN, fix.id)
    await settled(service)
    with pytest.raises(fx.FixError):
        await service.rollout(Caller(USER, False, "gui"), fix.id)
    passed = await service.get(USER, fix.id)
    digest = fx.fix_view(passed)["diff_sha256"]
    # the click names the diff it was shown: none, or another one, is refused
    for wrong in (None, "", fx.diff_hash(passed.diff + "x")):
        with pytest.raises(fx.FixError, match="does not name the diff"):
            await service.rollout(ADMIN, fix.id, wrong)
    queued = await service.rollout(ADMIN, fix.id, digest)
    assert queued.state == "queued"
    req = tmp_path / "request" / str(fix.id)
    manifest = json.loads((req / "manifest.json").read_text())
    assert manifest["label"] == f"fix-{issue.number}" and manifest["base_commit"] == "643dde6abcde"
    assert (req / "READY").exists() and "b/topcoat_hub/x.py" in (req / "fix.patch").read_text()
    # the request appears whole by one rename: no staging directory is left beside it
    assert [p.name for p in (tmp_path / "request").iterdir()] == [str(fix.id)]
    assert manifest["left_out"] == ["hub/tests/test_x.py"]
    (tmp_path / "done").mkdir()
    (tmp_path / "done" / f"{fix.id}.json").write_text(
        json.dumps({"state": "live", "build": "643dde6-overlay+fix-1", "message": "ok"})
    )
    assert await service.sync_rollouts() == 1
    live = await service.get(USER, fix.id)
    assert live.state == "live" and live.rollout["build"] == "643dde6-overlay+fix-1"


def test_a_draft_is_held_against_the_live_code_before_any_click() -> None:
    """Live 2026-11-18: drafts quoted an invented body of ``_children`` and a placeholder ("# ...
    other code ..."); that showed only on the click. The real lines come back with the refusal."""
    code = "def a():\n    return 1\n\n\ndef b():\n    return 2\n    return 2\n"
    files: dict[str, str | None] = {"hub/x.py": code, "hub/gone.py": None}
    ok = {"path": "hub/x.py", "old": "def a():\n    return 1", "new": "x"}
    assert fx.edit_problems([ok], files) == []
    [missing] = fx.edit_problems(
        [{"path": "hub/x.py", "old": "def b():\n    return 3", "new": "x"}], files
    )
    assert "edit 1 (hub/x.py): the old text is not in the file" in missing
    assert "def b():\n    return 2" in missing and "lines 1-" in missing  # the real lines
    [twice] = fx.edit_problems([{"path": "hub/x.py", "old": "    return 2", "new": "x"}], files)
    assert "occurs 2 times" in twice
    [gone] = fx.edit_problems([{"path": "hub/gone.py", "old": "a", "new": "b"}], files)
    assert "does not exist" in gone
    # a file that was not read (the workshop was away) is left to the click
    assert fx.edit_problems([{"path": "hub/other.py", "old": "a", "new": "b"}], files) == []


def test_an_edit_may_change_what_an_earlier_edit_wrote() -> None:
    """Fixes in steps (2026-11-19): the second step quotes the function the first step added; held
    against the live file it was refused. The edits are checked in order, each on what the ones
    before left, and the state after them comes back."""
    code = "def a():\n    return 1\n"
    files: dict[str, str | None] = {"hub/x.py": code}
    first = {"path": "hub/x.py", "old": "def a():\n    return 1\n", "new": "def b():\n    pass\n"}
    second = {"path": "hub/x.py", "old": "def b():\n    pass", "new": "def b():\n    return 2"}
    edits, problems, state = fx.check_edits([first, second], files)
    assert problems == [] and edits == [first, second]
    assert state["hub/x.py"] == "def b():\n    return 2\n" and files["hub/x.py"] == code
    # the text the first edit replaced is gone for the second one
    again = {"path": "hub/x.py", "old": "    return 1", "new": "x"}
    [gone] = fx.check_edits([first, again], files)[1]
    assert gone.startswith("edit 2 (hub/x.py): the old text is not in the file")
    # a refused edit leaves the state as it was; numbers can start later (a step of a plan)
    _, [late], state = fx.check_edits([again], {"hub/x.py": "y\n"}, first=4)
    assert late.startswith("edit 4 ") and state["hub/x.py"] == "y\n"


async def test_verify_reads_the_whole_file_in_parts(client: TestClient) -> None:
    lines = [f"line {i}" for i in range(1, 801)]

    class Reading(FakeTools):
        async def invoke(self, caller: Caller, node: uuid.UUID, cap: str, data: Any) -> Any:
            if cap != "repo.read":
                return await super().invoke(caller, node, cap, data)
            start = data.get("start_line", 1)
            end = min(start + 399, len(lines))
            out = {"text": "\n".join(lines[start - 1 : end]), "end_line": end}
            return {"ok": True, "output": {**out, "more_after": end < len(lines)}}

    service = _service(client, Reading())
    good = [{"path": "hub/x.py", "old": "line 799\nline 800", "new": "x"}]
    assert (await service.verify(USER, good))[1] == []
    _, [bad] = await service.verify(USER, [{"path": "hub/x.py", "old": "line 9000", "new": "x"}])
    assert "not in the file" in bad


async def test_a_new_file_of_a_draft_must_not_exist_yet(client: TestClient) -> None:
    """Live 2026-11-18: a draft "created" hub/tests/test_project_runs.py, an existing file: the
    write would have dropped every test in it and the suite would still have passed."""

    class Reading(FakeTools):
        async def invoke(self, caller: Caller, node: uuid.UUID, cap: str, data: Any) -> Any:
            if cap != "repo.read":
                return await super().invoke(caller, node, cap, data)
            if data["path"] in ("hub/tests/test_old.py", "hub/src/topcoat_hub/x.py"):
                return {"ok": True, "output": {"text": "def test_x(): pass", "end_line": 1}}
            return {"ok": False, "error": {"message": "not a file of this repository"}}

    service = _service(client, Reading())
    # a test file that exists gets the next free name (1.15): no refusal, the draft is renamed
    old = [{"path": "hub/tests/test_old.py", "content": "X = 1\n"}]
    assert (await service.verify(USER, [], old))[1] == []
    assert old[0]["path"] == "hub/tests/test_old_2.py"
    # any other file that exists is still refused: the write would replace it
    _, [problem] = await service.verify(
        USER, [], [{"path": "hub/src/topcoat_hub/x.py", "content": "x"}]
    )
    assert "exists already" in problem
    new = [{"path": "hub/tests/test_new.py", "content": "X = 1\n"}]
    assert (await service.verify(USER, [], new))[1] == []


def test_an_old_text_that_misses_only_blank_lines_is_taken_from_the_code() -> None:
    """Live 2026-11-18: the models wrote one blank line where the code has two (and dropped
    spaces at line ends); every draft was refused for that alone."""
    code = "A = 1\n\n\nB = 2  \nC = 3\n\n\ndef f():\n    return A\n"
    quoted = "A = 1\n\nB = 2\nC = 3\n"
    assert fx.verbatim(code, quoted) == "A = 1\n\n\nB = 2  \nC = 3\n"
    [fitted] = fx.fit_edits([{"path": "p", "old": quoted, "new": "x"}], {"p": code})
    assert code.count(fitted["old"]) == 1
    # another word, or a quote that fits twice, stays as it was (and is refused)
    assert fx.verbatim(code, "A = 1\nB = 3") is None
    assert fx.verbatim("x = 1\n\nx = 1\n", "x = 1") is None
    # a part of a line is no whole line
    assert fx.verbatim(code, "return A") is None


async def test_a_draft_out_of_form_gets_its_next_draft_after_the_run(client: TestClient) -> None:
    """Live 2026-11-18: "edit 2: the new text is missing" ended the issue's drafts; now the draft
    is kept as failed and the next one starts like after a red test."""
    from topcoat_hub.project_events import PERSON
    from topcoat_hub.project_runs import RunService

    issue = await _issue(client)
    sm = client.app.state.sessionmaker
    runs = RunService(sm, SimpleNamespace(), PERSON)
    service = _service(client, FakeTools())
    runs.fixes = service
    task_id = uuid.uuid4()
    from topcoat_hub.models import AgentTask

    async with sm() as db:
        db.add(AgentTask(id=task_id, user_id=USER, prompt="fix", title="fix", status="done"))
        await db.commit()
    await runs._store.set_run(USER, issue.id, status="in_progress", task_id=task_id, reason="x")
    bad = json.dumps({"summary": "x", "edits": [{"path": "hub/a.py", "old": "a"}], "files": []})
    text, problems = await runs._fix_draft(USER, task_id, bad)
    assert problems and "unbrauchbar" in text
    [fix] = await service.of_issue(USER, issue.id)
    assert fix.state == "failed" and "Form" in (fix.error or "")
    assert task_id in runs._refused_fixes  # its next draft waits for the end of the run


def test_a_red_web_part_of_the_workshop_image_does_not_fail_a_hub_fix() -> None:
    """Live 2026-11-18: 3545 hub tests passed, the run was red on the image's old web packages."""
    web = "=== web: lint, typecheck, tests\nsrc/chat/Markdown.tsx(97,35): error TS2307: mermaid\n"
    green = "....\n3545 passed, 6 skipped, 3 warnings in 508.72s (0:08:28)\n"
    assert "TS2307" in (fx.web_only_failure(green + web) or "")
    red = "....\n1 failed, 3544 passed in 500.1s\n"
    assert fx.web_only_failure(red + web) is None
    assert fx.web_only_failure(green) is None  # no web part: nothing to excuse
    assert fx.web_only_failure("cut output\n" + web) is None  # the hub's summary is not there


WEB_RED = (
    "....\n3545 passed, 6 skipped in 508.72s\n"
    "=== web: lint, typecheck, tests\nsrc/project/ListView.tsx(3,1): error TS2307\n"
)


@pytest.mark.asyncio
async def test_a_red_web_part_fails_a_fix_of_the_gui_but_not_one_of_the_hub(
    client: TestClient,
) -> None:
    """The web part is excused only for a fix that does not touch web/ (the image's packages may be
    older); a fix of the GUI is judged by it."""
    issue = await _issue(client)
    service = _service(client, FakeTools(test_state="failed", log=WEB_RED))
    hub_fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], [])
    await service.apply(ADMIN, hub_fix.id)
    await settled(service)
    assert (await service.get(USER, hub_fix.id)).state == "passed"
    gui = [{"path": "web/src/project/ListView.tsx", "old": "a", "new": "b"}]
    web_fix = await service.create(USER, issue.id, None, "y", gui, [])
    await service.apply(ADMIN, web_fix.id)
    await settled(service)
    assert (await service.get(USER, web_fix.id)).state == "failed"


GATE_RED = "=== web gate: lint, typecheck\nsrc/i18n.ts(3,1): error TS2769: x\n" + fx.WEB_GATE_FAILED


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["web/src/project/ListView.tsx", "proto/v1/inventory.schema.json"])
async def test_a_red_web_gate_stops_the_run_of_a_draft_that_touches_the_web(
    client: TestClient, path: str
) -> None:
    """The workshop's script goes on after a red web gate (#981); a draft it judges does not wait
    for the hub's suite."""

    class Running(FakeTools):
        async def invoke(self, caller: Any, node: Any, cap: str, data: dict[str, Any]) -> Any:
            res = await super().invoke(caller, node, cap, data)
            if cap == "repo.test_status":
                res["output"] = {"running": True, "state": "running", "log": GATE_RED}
            return res

    issue = await _issue(client)
    tools = Running()
    service = _service(client, tools)
    fix = await service.create(
        USER, issue.id, None, "x", [{"path": path, "old": "a", "new": "b"}], []
    )
    await service.apply(ADMIN, fix.id)
    await asyncio.gather(*service._tasks)
    done = await service.get(USER, fix.id)
    assert done.state == "failed" and "TS2769" in done.tests["output"]
    assert [c[1] for c in tools.calls].count("repo.test_cancel") == 1


@pytest.mark.asyncio
async def test_a_red_draft_of_the_hub_is_repaired_without_the_webs_faults(
    client: TestClient,
) -> None:
    issue = await _issue(client)
    log = f"{GATE_RED}\n=== hub gate: ruff, mypy\nsrc/topcoat_hub/x.py:1:1: F821 undefined name\n"
    tools = FakeTools(test_state="failed", log=log)
    service = _service(client, tools)
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], [])
    await service.apply(ADMIN, fix.id)
    await asyncio.gather(*service._tasks)
    done = await service.get(USER, fix.id)
    assert done.state == "failed" and "F821" in done.tests["output"]
    assert "TS2769" not in done.tests["output"]
    assert "repo.test_cancel" not in [c[1] for c in tools.calls]


def test_a_run_that_ended_at_its_web_gate_keeps_its_reason() -> None:
    """An image from before #981 stops there: a failed draft must not lose the only output."""
    log = "=== web gate: lint, typecheck\nsrc/i18n.ts(3,1): error TS2769: x\n"
    assert fx.without_web(log) == log


def test_a_plan_may_change_the_gui_with_a_vitest_file() -> None:
    from topcoat_hub.fix_steps import parse_plan

    doc = {
        "summary": "x",
        "steps": [{"path": "web/src/project/ListView.tsx", "symbol": "a", "do": "b"}],
        "test": {"path": "web/src/project/collapse.test.tsx", "do": "collapsed from 3"},
    }
    plan, problems = parse_plan(json.dumps(doc))
    assert problems == [] and plan is not None
    doc["test"]["path"] = "web/src/project/collapse.tsx"
    assert parse_plan(json.dumps(doc))[1]


CODE_2_10 = (
    "  }, [api, fail, isProject, selected, filter, sort, tick]);\n"
    "\n"
    "  const select = (id: string) => {\n"
    "    setSelected(id);\n"
    '    setTab("tree");\n'
    "  };\n"
)


def test_lines_added_at_one_line_with_guessed_context_are_added_there() -> None:
    """Live 2026-11-21 (issue 2.10): "insert two functions before `const select`" came with a
    guessed `setTab("tree");` above the anchor, twice; the lines to add were right."""
    old = 'setTab("tree");\nconst select = (id: string) => {'
    new = (
        'setTab("tree");\nconst openNode = (id: string) => {\n  setOpened(id);\n};\n'
        "const select = (id: string) => {"
    )
    path = "web/src/project/ProjectPage.tsx"
    _edits, problems, after = fx.check_edits(
        [{"path": path, "old": old, "new": new}], {path: CODE_2_10}
    )
    assert problems == []
    text = after[path] or ""
    assert "  const openNode = (id: string) => {\n    setOpened(id);\n  };\n  const select" in text
    assert text.count('setTab("tree");') == 1  # the guessed context is not written twice
    # lines added after the line work the same way
    old = "const select = (id: string) => {\nsetWrong();"
    new = "const select = (id: string) => {\n  forget();\nsetWrong();"
    _e, problems, after = fx.check_edits(
        [{"path": path, "old": old, "new": new}], {path: CODE_2_10}
    )
    assert problems == [] and "  const select = (id: string) => {\n    forget();\n" in after[path]


def test_an_edit_that_changes_more_than_it_adds_is_still_refused() -> None:
    path = "web/src/project/ProjectPage.tsx"
    old = 'setTab("tree");\nconst select = (id: string) => {'
    new = 'setTab("list");\nconst select = (id: string) => {'
    _e, problems, _a = fx.check_edits([{"path": path, "old": old, "new": new}], {path: CODE_2_10})
    assert problems and "the old text is not in the file" in problems[0]


def test_a_block_quoted_with_the_wrong_indentation_takes_the_files() -> None:
    """Live 2026-11-21 (issue 2.10): the toggle button quoted with 16 spaces where the file has 14,
    in both tries."""
    code = (
        "            {hasChildren ? (\n"
        "              <button\n"
        '                type="button"\n'
        "              >\n"
        '                {collapsed.has(n.id) ? "▸" : "▾"}\n'
        "              </button>\n"
    )
    old = (
        "                <button\n"
        '                  type="button"\n'
        "                >\n"
        '                  {collapsed.has(n.id) ? "▸" : "▾"}\n'
        "                </button>"
    )
    new = old.replace('"▸"', "`▸ ${childCount}`")
    path = "web/src/project/ListView.tsx"
    _e, problems, after = fx.check_edits([{"path": path, "old": old, "new": new}], {path: code})
    assert problems == []
    assert '\n                {collapsed.has(n.id) ? `▸ ${childCount}` : "▾"}\n' in after[path]
    assert "              </button>" in after[path]
    # mixed indentation errors are not guessed
    mixed = old.replace("                </button>", "              </button>")
    _e, problems, _a = fx.check_edits([{"path": path, "old": mixed, "new": new}], {path: code})
    assert problems and "the old text is not in the file" in problems[0]


def test_a_kept_line_that_lost_its_first_characters_is_restored() -> None:
    """Live 2026-11-21 (issue 2.10): deleting `toggle` kept the comment below it as `** The nodes`
    instead of `/** The nodes`, and the GUI did not parse."""
    old = "function toggle() {\n  return 1;\n}\n\n/** The nodes in their order. */"
    new = "** The nodes in their order. */"
    assert fx.mended(old, new) == "/** The nodes in their order. */"
    # a line changed on purpose stays as written
    assert fx.mended("const a = 1;", "const a = 2;") == "const a = 2;"
    assert fx.mended("  value = compute(x)", "  value = compute(x, y)") == "  value = compute(x, y)"
    # a line whose original is still there is not touched
    assert fx.mended("// a\n// ab", "// a\n/ ab") == "// a\n// ab"
    code = "function toggle() {\n  return 1;\n}\n\n/** The nodes in their order. */\nexport f();\n"
    path = "web/src/project/ProjectPage.tsx"
    _e, problems, after = fx.check_edits([{"path": path, "old": old, "new": new}], {path: code})
    assert problems == [] and after[path] == "/** The nodes in their order. */\nexport f();\n"


# --- the same failure again: stop (plan step 1.13, failure_print.py) ------------------------------

RED_LOG = (
    "E       AssertionError: assert 3 == 2\n"
    "FAILED hub/tests/test_x.py::test_x - AssertionError: assert 3 == 2\n1 failed, 9 passed\n"
)


@pytest.mark.asyncio
async def test_the_same_values_twice_end_the_repair_at_once(client: TestClient) -> None:
    issue = await _issue(client)
    service = _service(client, FakeTools(test_state="failed", log=RED_LOG))
    first = await service.create(USER, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    await service.apply(ADMIN, first.id)
    await settled(service)
    second = await service.create(USER, issue.id, None, "y", edit_no(2), [])
    await service.apply(ADMIN, second.id)
    await settled(service)
    assert len(service.runs.started) == 1  # other code, the very same numbers: no second round
    assert "same values" in (await _blocked_items(client))[-1].summary


async def _blocked_items(client: TestClient) -> list[Any]:
    from sqlalchemy import select

    from topcoat_hub.models import InboxItem

    async with client.app.state.sessionmaker() as db:
        mine = (InboxItem.user_id == USER, InboxItem.kind == fx.KIND_BLOCKED)
        return list(await db.scalars(select(InboxItem).where(*mine)))


@pytest.mark.asyncio
async def test_a_repeated_failure_stops_the_drafts_and_tells_the_inbox(
    client: TestClient,
) -> None:
    issue = await _issue(client)
    tools = FakeTools(test_state="failed", log=RED_LOG)
    service = _service(client, tools)
    before = len(await _blocked_items(client))
    first = await service.create(USER, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    await service.apply(ADMIN, first.id)
    await settled(service)
    assert len(service.runs.started) == 1  # a first failure gets its repair
    assert service.runs.started[0]["program"] == "issue_repair"
    tools.log = RED_LOG.replace("3 == 2", "4 == 2")
    second = await service.create(USER, issue.id, None, "y", GOOD["edits"], [])
    await service.apply(ADMIN, second.id)
    await settled(service)
    assert len(service.runs.started) == 2  # the same print with other values: one more round
    tools.log = RED_LOG  # the values of the first again: no way forward
    third = await service.create(USER, issue.id, None, "z", edit_no(2), [])
    await service.apply(ADMIN, third.id)
    await settled(service)
    assert len(service.runs.started) == 2  # the same failure a third time: no further draft
    items = await _blocked_items(client)
    assert len(items) == before + 1
    item = items[-1]
    assert issue.number in item.title and "same failure 3 times" in item.summary
    assert item.ref["node_id"] == str(issue.id)
    view = fx.fix_view(await service.get(USER, second.id))
    assert view["failure_print"] == fx.fix_view(await service.get(USER, first.id))["failure_print"]


@pytest.mark.asyncio
async def test_a_failed_draft_the_person_discards_starts_the_count_again(
    client: TestClient,
) -> None:
    """Live 2026-12-11: after "11 drafts failed in a row" a fresh run on another model got no
    repair at all, though the person had discarded the red drafts."""
    issue = await _issue(client)
    service = _service(client, FakeTools(test_state="failed", log=RED_LOG))
    first = await service.create(USER, issue.id, None, "x", GOOD["edits"], [])
    await service.apply(ADMIN, first.id)
    await settled(service)
    assert len(service.runs.started) == 1
    await service.discard(USER, first.id)
    second = await service.create(USER, issue.id, None, "y", GOOD["edits"], [])
    await service.apply(ADMIN, second.id)
    await settled(service)
    assert len(service.runs.started) == 2  # the same failure, but a new start: one repair again


@pytest.mark.asyncio
async def test_a_run_started_anew_starts_the_count_again(client: TestClient) -> None:
    """Live 2026-12-16 (2.56, 2.58): a run started anew got no repair, "7 drafts failed in a
    row" counted the drafts of the evening before. The hub's own next drafts (with a parent run)
    still count on."""
    from topcoat_hub.models import AgentTask

    issue = await _issue(client)
    tools = FakeTools(test_state="failed", log=RED_LOG)
    service = _service(client, tools)
    ids = [uuid.uuid4() for _ in range(4)]
    async with client.app.state.sessionmaker() as db:
        for i, run_id in enumerate(ids):
            db.add(AgentTask(
                id=run_id, user_id=USER, prompt="p", title="t", status="done",
                parent_run_id=ids[i - 1] if i in (1, 2) else None,
            ))  # fmt: skip
        await db.commit()
    for n, run_id in enumerate(ids[:3]):
        tools.log = red_log(n % 2)  # 3, 4, 3: the values come back
        fix = await service.create(USER, issue.id, run_id, f"r{n}", edit_no(n), [])
        await service.apply(ADMIN, fix.id)
        await settled(service)
    assert len(service.runs.started) == 2  # the same failure 3 times in one row: stopped
    anew = await service.create(USER, issue.id, ids[3], "z", GOOD["edits"], [])
    await service.apply(ADMIN, anew.id)
    await settled(service)
    assert len(service.runs.started) == 3  # a new start: one repair again


@pytest.mark.asyncio
async def test_a_blocked_sub_task_of_a_large_task_still_tells_the_inbox(
    client: TestClient,
) -> None:
    """D109 lets the coordinator replan first, but nothing ticks it in the background yet: until
    then the person hears of the stop as for any issue (review of #103)."""
    store = ProjectStore(client.app.state.sessionmaker)
    project = await store.create_project(USER, title=f"Fix {uuid.uuid4().hex[:6]}")
    issue = await store.create_node(
        USER, project.id, kind="task", title="Teilaufgabe",
        body="Art: issue\nVorhaben: 1\n",
        fields={"run": {
            "application": "dev", "program": "issue_investigate", "result": ["Diagnose"],
        }},
    )  # fmt: skip
    tools = FakeTools(test_state="failed", log=RED_LOG)
    service = _service(client, tools)
    before = len(await _blocked_items(client))
    for n in range(3):
        tools.log = red_log(n % 2)  # 3, 4, 3: the values come back
        fix = await service.create(USER, issue.id, None, f"r{n}", edit_no(n), [])
        await service.apply(ADMIN, fix.id)
        await settled(service)
    assert len(service.runs.started) == 2  # the drafts stopped as for any issue
    assert len(await _blocked_items(client)) == before + 1


@pytest.mark.asyncio
async def test_another_failure_gets_its_next_draft(client: TestClient) -> None:
    issue = await _issue(client)
    tools = FakeTools(test_state="failed", log=RED_LOG)
    service = _service(client, tools)
    first = await service.create(USER, issue.id, None, "x", GOOD["edits"], [])
    await service.apply(ADMIN, first.id)
    await settled(service)
    tools.log = "E   KeyError: 'family'\nFAILED hub/tests/test_x.py::test_x - KeyError: 'family'\n"
    second = await service.create(USER, issue.id, None, "y", edit_no(1), [])
    await service.apply(ADMIN, second.id)
    await settled(service)
    assert len(service.runs.started) == 2


@pytest.mark.asyncio
async def test_a_draft_that_stays_the_same_where_it_failed_is_refused(client: TestClient) -> None:
    issue = await _issue(client)
    service = _service(client, FakeTools(test_state="failed", log=RED_LOG))
    assert await service.unchanged_at_failure(USER, issue.id, GOOD["edits"], GOOD["files"]) is None
    first = await service.create(USER, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    await service.apply(ADMIN, first.id)
    await settled(service)
    why = await service.unchanged_at_failure(USER, issue.id, GOOD["edits"], GOOD["files"])
    assert why and "same as the failed one" in why
    # the failure names test_x.py, the repair fixes the code it calls: not refused
    other_edit = [{"path": "hub/src/topcoat_hub/x.py", "old": "a = 1\n", "new": "a = 3\n"}]
    assert await service.unchanged_at_failure(USER, issue.id, other_edit, GOOD["files"]) is None
    changed = [{"path": "hub/tests/test_x.py", "content": "def test_x():\n    assert 2 == 2\n"}]
    assert await service.unchanged_at_failure(USER, issue.id, GOOD["edits"], changed) is None


@pytest.mark.asyncio
async def test_a_passed_fix_into_the_security_core_is_not_rolled_out(
    client: TestClient, tmp_path: Path
) -> None:
    issue = await _issue(client)
    (tmp_path / "request").mkdir()
    service = _service(client, FakeTools(), spool=tmp_path)
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    await service.apply(ADMIN, fix.id)
    await settled(service)
    core = (
        "diff --git a/hub/src/topcoat_hub/auth.py b/hub/src/topcoat_hub/auth.py\n"
        "--- a/hub/src/topcoat_hub/auth.py\n+++ b/hub/src/topcoat_hub/auth.py\n"
        "@@ -1 +1 @@\n-a\n+b\n"
    )
    passed = await service._set(fix.id, diff=DIFF + core)
    view = fx.fix_view(passed)
    assert view["core_paths"] == ["hub/src/topcoat_hub/auth.py"]
    with pytest.raises(fx.FixError, match="security core") as refused:
        await service.rollout(ADMIN, fix.id, view["diff_sha256"])
    assert refused.value.code == "security_core"
    assert not (tmp_path / "request" / str(fix.id)).exists()
    assert (await service.get(USER, fix.id)).state == "passed"


@pytest.mark.asyncio
async def test_the_rollout_endpoint_needs_the_print_of_the_diff(
    client: TestClient, tmp_path: Path
) -> None:
    """The route passes the click's print on: no body or another print is refused, the right one
    queues the fix (the GUI sends the admin token, so the caller is the GUI admin)."""
    issue = await _issue(client)
    (tmp_path / "request").mkdir()
    service = _service(client, FakeTools(), spool=tmp_path)
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    await service.apply(ADMIN, fix.id)
    await settled(service)
    digest = fx.fix_view(await service.get(USER, fix.id))["diff_sha256"]
    before = client.app.state.fixes
    client.app.state.fixes = service
    try:
        url = f"/api/project/fixes/{fix.id}/rollout"
        for body in (None, {}, {"diff_sha256": "0" * 64}):
            refused = client.post(url, headers=AUTH, json=body)
            assert refused.status_code == 409
            assert refused.json()["detail"]["code"] == "diff_changed"
        extra = client.post(url, headers=AUTH, json={"diff_sha256": digest, "force": True})
        assert extra.status_code == 422
        done = client.post(url, headers=AUTH, json={"diff_sha256": digest})
        assert done.status_code == 200 and done.json()["state"] == "queued"
    finally:
        client.app.state.fixes = before


@pytest.mark.asyncio
async def test_the_follow_of_a_test_run_counts_wall_clock_time_not_calls(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#606: a node that answers repo.test_status at once is followed for TEST_POLL_LIMIT seconds,
    not for TEST_POLL_LIMIT / 15 calls (300 quick answers used to end the follow at 240)."""
    monkeypatch.setattr(fx, "TEST_POLL_PAUSE", 0.0)
    issue = await _issue(client)
    tools = FakeTools(running_calls=300)
    service = _service(client, tools)
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], [])
    await service.apply(ADMIN, fix.id)
    await settled(service)
    assert (await service.get(USER, fix.id)).state == "passed"
    # 300 running answers, the end of the quick check (test_x.py, of the edited module) and
    # the end of the whole run
    assert sum(1 for c in tools.calls if c[1] == "repo.test_status") == 302

    # the limit is wall-clock time: a run that never ends is left after it
    monkeypatch.setattr(fx, "TEST_POLL_LIMIT", 0.2)
    monkeypatch.setattr(fx, "TEST_POLL_PAUSE", 0.05)
    tools = FakeTools(running_calls=10**6)
    service = _service(client, tools)
    fix = await service.create(USER, issue.id, None, "y", GOOD["edits"], [])
    await service.apply(ADMIN, fix.id)
    await asyncio.wait_for(settled(service), 10)
    polls = sum(1 for c in tools.calls if c[1] == "repo.test_status")
    assert 2 <= polls <= 10  # paused between quick answers, stopped after the limit
    left = await service.get(USER, fix.id)
    assert left.state == "draft" and left.error == "infra: the tests ended running"


@pytest.mark.asyncio
async def test_the_fix_routes_add_the_issue_only_to_the_list_of_running_fixes(
    client: TestClient,
) -> None:
    """A fix of an issue, a running fix with its issue, and a discarded draft, as the routes
    answer them: only the list of running fixes names the issue."""
    issue = await _issue(client)
    service = _service(client, FakeTools())
    live = await service.create(USER, issue.id, None, "y", GOOD["edits"], GOOD["files"])
    await service._set(live.id, state="live")
    draft = await service.create(USER, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    before = client.app.state.fixes
    client.app.state.fixes = service
    try:
        of_issue = client.get(f"/api/project/nodes/{issue.id}/fixes", headers=AUTH).json()
        assert {f["id"] for f in of_issue["fixes"]} == {str(draft.id), str(live.id)}
        assert all("issue" not in f for f in of_issue["fixes"])
        assert of_issue["plan"] is None and of_issue["probe_mandate"] is None
        running = client.get("/api/project/fixes", headers=AUTH).json()["fixes"]
        assert [f["id"] for f in running] == [str(live.id)]
        assert running[0]["issue"] == {"number": issue.number, "title": "Fenster springt"}
        gone = client.post(f"/api/project/fixes/{draft.id}/discard", headers=AUTH)
        assert gone.status_code == 200 and gone.json()["state"] == "discarded"
        assert "issue" not in gone.json()
    finally:
        client.app.state.fixes = before


# --- a draft from a diff made by hand (issue 2.36) ------------------------------------------------

HAND = (
    "diff --git a/hub/src/topcoat_hub/x.py b/hub/src/topcoat_hub/x.py\n"
    "--- a/hub/src/topcoat_hub/x.py\n+++ b/hub/src/topcoat_hub/x.py\n"
    "@@ -1,3 +1,3 @@\n head\n-a = 1\n+a = 2\n tail\n"
    "diff --git a/hub/tests/test_x.py b/hub/tests/test_x.py\nnew file mode 100644\n"
    "--- /dev/null\n+++ b/hub/tests/test_x.py\n@@ -0,0 +1,2 @@\n+def test_x():\n+    assert True\n"
)


def test_a_hand_made_diff_becomes_edits_and_new_files() -> None:
    edits, files, problems = fx.fix_from_diff(HAND)
    assert problems == []
    assert edits == [
        {"path": "hub/src/topcoat_hub/x.py", "old": "head\na = 1\ntail", "new": "head\na = 2\ntail"}
    ]
    assert files == [{"path": "hub/tests/test_x.py", "content": "def test_x():\n    assert True\n"}]


def test_a_removed_line_that_looks_like_a_header_stays_in_its_hunk() -> None:
    diff = (
        "diff --git a/docs/a.md b/docs/a.md\n--- a/docs/a.md\n+++ b/docs/a.md\n"
        "@@ -1,3 +1,3 @@\n top\n--- rule\n+++ rule 2\n end\n"
    )
    edits, _, problems = fx.fix_from_diff(diff)
    assert problems == []
    assert edits[0]["old"] == "top\n-- rule\nend"
    assert edits[0]["new"] == "top\n++ rule 2\nend"


@pytest.mark.parametrize(
    ("diff", "word"),
    [
        ("diff --git a/hub/x.py b/hub/x.py\ndeleted file mode 100644\n", "deleted or renamed"),
        ("diff --git a/hub/x.py b/hub/y.py\nrename from hub/x.py\n", "renamed"),
        (
            "diff --git a/hub/x.py b/hub/x.py\nBinary files a/hub/x.py and b/hub/x.py differ\n",
            "binary",
        ),
        (
            "diff --git a/etc/x.py b/etc/x.py\n--- a/etc/x.py\n+++ b/etc/x.py\n"
            "@@ -1,2 +1,2 @@\n a\n-b\n+c\n",
            "not a file under",
        ),
        (
            "diff --git a/hub/x.py b/hub/x.py\n--- a/hub/x.py\n+++ b/hub/x.py\n@@ -0,0 +1 @@\n+x\n",
            "without context",
        ),
        ("nothing here", "changes nothing"),
    ],
)
def test_a_diff_that_is_no_draft_is_refused(diff: str, word: str) -> None:
    _, _, problems = fx.fix_from_diff(diff)
    assert any(word in p for p in problems), problems


@pytest.mark.asyncio
async def test_a_hand_made_diff_is_a_draft_held_against_the_live_code(client: TestClient) -> None:
    class Reading(FakeTools):
        async def invoke(self, caller: Caller, node: uuid.UUID, cap: str, data: Any) -> Any:
            if cap != "repo.read":
                return await super().invoke(caller, node, cap, data)
            if data["path"] == "hub/src/topcoat_hub/x.py":
                return {"ok": True, "output": {"text": "head\na = 1\ntail", "end_line": 3}}
            return {"ok": False, "error": {"message": "not a file of this repository"}}

    issue = await _issue(client)
    service = _service(client, Reading())
    fix = await service.create_from_diff(ADMIN, issue.id, "By hand", HAND)
    assert fix.state == "draft" and fix.run_id is None
    assert fix.edits[0]["new"] == "head\na = 2\ntail"
    assert fix.files[0]["path"] == "hub/tests/test_x.py"
    # a diff that does not fit the live code is refused with the reason, nothing is stored
    stale = HAND.replace("-a = 1", "-a = 9")
    with pytest.raises(fx.FixError) as bad:
        await service.create_from_diff(ADMIN, issue.id, "", stale)
    assert bad.value.code == "bad_diff" and "not in the file" in bad.value.message
    # only an admin files one
    with pytest.raises(fx.FixError) as nope:
        await service.create_from_diff(Caller(USER, False, "api"), issue.id, "", HAND)
    assert nope.value.status == 403


@pytest.mark.asyncio
async def test_a_followed_test_run_is_taken_up_when_the_dev_node_is_back(
    client: TestClient,
) -> None:
    """Live 2026-12-10: the hub restarted during a test run; resume() ran before the dev node had
    reconnected, found no workshop and the fix stayed "testing" for good."""

    class Late(FakeTools):
        back = False

        async def proposable_tools(self, caller: Caller) -> list[dict[str, Any]]:
            return await super().proposable_tools(caller) if self.back else []

    issue = await _issue(client)
    tools = Late()
    service = _service(client, tools)
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    await service._set(
        fix.id, state="testing", decided_by=USER, tests={"job_id": "a" * 24, "state": "running"}
    )
    await service.resume()  # the hub's start: no dev node yet
    assert (await service.get(USER, fix.id)).state == "testing"
    assert not service._following
    tools.back = True
    await asyncio.gather(service.resume(), service.resume())  # two nodes connect at once
    await settled(service)
    assert (await service.get(USER, fix.id)).state == "passed"
    assert sum(1 for c in tools.calls if c[1] == "repo.test_status") == 1


@pytest.mark.asyncio
async def test_verify_reads_the_draft_without_running_it(client: TestClient) -> None:
    """A fault of the draft that the live code did not have is a problem before any workshop run
    (draft_checks); one the live file already had is not the draft's."""

    class Reading(FakeTools):
        async def invoke(self, caller: Caller, node: uuid.UUID, cap: str, data: Any) -> Any:
            if cap != "repo.read":
                return await super().invoke(caller, node, cap, data)
            if data["path"] == "hub/src/topcoat_hub/x.py":
                return {"ok": True, "output": {"text": "import os\n\nA = 1", "end_line": 3}}
            return {"ok": False, "error": {"message": "not a file of this repository"}}

    service = _service(client, Reading())
    edit = [{"path": "hub/src/topcoat_hub/x.py", "old": "A = 1", "new": "import re\nA = 1"}]
    _, problems = await service.verify(USER, edit)
    assert problems == ["hub/src/topcoat_hub/x.py:3: re is imported but never used"]


def _node_like_reader(lines: list[str], limit: int) -> type[FakeTools]:
    """repo.read as the workshop node answers it (workshop/caps.go): 400 lines a part, cut at
    ``limit`` bytes by headBytes, which adds a line "[… cut after N bytes]" that end_line counts."""

    class Reading(FakeTools):
        async def invoke(self, caller: Caller, node: uuid.UUID, cap: str, data: Any) -> Any:
            if cap != "repo.read":
                return await super().invoke(caller, node, cap, data)
            start = data.get("start_line", 1)
            end = min(start + 399, len(lines))
            chunk = "\n".join(lines[start - 1 : end])
            cut = len(chunk) > limit
            if cut:
                chunk = chunk[:limit] + f"\n[… cut after {limit} bytes]"
                end = start + chunk.count("\n")
            out = {"text": chunk, "end_line": end, "truncated": cut}
            return {"ok": True, "output": {**out, "more_after": end < len(lines)}}

    return Reading


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["mid-line", "after a newline"])
async def test_a_part_the_node_cut_is_read_on_from_the_first_line_not_read_whole(
    client: TestClient, where: str
) -> None:
    """Live 2026-12-11: repo.read cuts a part at 24 KB and adds a marker line that its end_line
    counts. Cut mid-line, half of de.json's line 1190 was kept (invalid JSON); cut right after a
    newline, line 1191 was lost. The whole file is read as it is now in both cases."""
    lines = [f'  "k{i}": "' + "x" * 50 + '",' for i in range(1, 41)]
    first = len("\n".join(lines[:7]))  # the bytes of 7 whole lines, without the 7th newline
    limit = first + 20 if where == "mid-line" else first + 1
    service = _service(client, _node_like_reader(lines, limit)())
    read = await service.read_live(USER, ["web/src/i18n/de.json"])
    assert read["web/src/i18n/de.json"] == "\n".join(lines) + "\n"


@pytest.mark.asyncio
@pytest.mark.parametrize("fails", [1, 2])
async def test_a_later_part_that_fails_is_read_again_and_never_cut_short(
    client: TestClient, fails: int
) -> None:
    """Live 2026-12-11, 2.34: a draft with ``self._gateway`` passed verify twice and only mypy in
    the workshop found it. A part that failed after the first one returned the file cut short;
    a cut file parses as broken before and after the draft, so the check passed over it. A failed
    part is asked once more; failing again, the file is left unread (and that is logged)."""
    lines = [f"line_{i} = {i}" for i in range(1, 901)]
    calls: list[int] = []

    class Flaky(_node_like_reader(lines, 100_000)):  # type: ignore[misc]
        async def invoke(self, caller: Caller, node: uuid.UUID, cap: str, data: Any) -> Any:
            if cap == "repo.read" and data.get("start_line") == 401:
                calls.append(1)
                if len(calls) <= fails:
                    return {"ok": False, "error": {"message": "the node is busy"}}
            return await super().invoke(caller, node, cap, data)

    service = _service(client, Flaky())
    read = await service.read_live(USER, ["hub/src/topcoat_hub/big.py"])
    if fails == 1:
        assert read["hub/src/topcoat_hub/big.py"] == "\n".join(lines) + "\n"
    else:
        assert read == {}  # unread: never the first 400 lines as if they were the file
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_a_line_longer_than_a_part_leaves_the_file_unread(client: TestClient) -> None:
    lines = ["short", "y" * 900, "short"]
    service = _service(client, _node_like_reader(lines, 500)())
    assert await service.read_live(USER, ["web/dist/app.js"]) == {}


@pytest.mark.asyncio
async def test_a_live_search_names_each_matching_file_once(client: TestClient) -> None:
    """The test step's examples (2.56) find the tests that import a module with repo.search."""
    asked: list[Any] = []

    class Searching(FakeTools):
        async def invoke(self, caller: Caller, node: uuid.UUID, cap: str, data: Any) -> Any:
            if cap != "repo.search":
                return await super().invoke(caller, node, cap, data)
            asked.append(data)
            text = (
                "hub/tests/test_a.py:3:from x import y\nhub/tests/test_a.py:9:y\nhub/tests/b.py:1:z"
            )
            return {"ok": True, "output": {"text": text, "matches": 3}}

    service = _service(client, Searching())
    found = await service.search_live(USER, "x(\\.y| import .*y)", "hub/tests")
    assert found == ["hub/tests/test_a.py", "hub/tests/b.py"]
    assert asked[0]["regex"] is True and asked[0]["path"] == "hub/tests"

    class Failing(FakeTools):
        async def invoke(self, caller: Caller, node: uuid.UUID, cap: str, data: Any) -> Any:
            if cap == "repo.search":
                return {"ok": False, "error": {"message": "busy"}}
            return await super().invoke(caller, node, cap, data)

    assert await _service(client, Failing()).search_live(USER, "x", "hub/tests") == []


def test_an_edit_on_a_masked_line_is_named_before_the_workshop() -> None:
    # live 2026-12-11: the node masks secret-like lines; the masked text matched the hub's copy,
    # failed in the workshop, and written back it would put the marker into the code
    path = "hub/src/topcoat_hub/x.py"
    text = "def f():\n    secret = «masked:password»\n    return secret\n"
    anchored = [{"path": path, "old": "    secret = «masked:password»\n", "new": "    pass\n"}]
    problems = fx.edit_problems(anchored, {path: text})
    assert len(problems) == 1 and "masked" in problems[0] and "old text" in problems[0]
    written = [{"path": path, "old": "def f():\n", "new": "def f():\n    k = «masked:password»\n"}]
    problems = fx.edit_problems(written, {path: text})
    assert len(problems) == 1 and "new text" in problems[0]
    fine = [{"path": path, "old": "    return secret\n", "new": "    return None\n"}]
    assert fx.edit_problems(fine, {path: text}) == []
    hidden = [{"path": path, "old": "def f():\n", "new": f"def f():\n    k = {HIDDEN}\n"}]
    assert "new text" in fx.edit_problems(hidden, {path: text})[0]
    hidden[0]["new"] = f"def f():\n    k = <{HIDDEN.strip('«»').title()}>\n"
    assert "new text" in fx.edit_problems(hidden, {path: text})[0]


async def test_a_new_file_with_the_placeholder_of_a_hidden_value_is_a_problem(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(client, FakeTools())

    async def nothing(user_id: Any, paths: list[str]) -> dict[str, str | None]:
        return dict.fromkeys(paths)

    monkeypatch.setattr(service, "read_live", nothing)
    new = [{"path": "docs/x.md", "content": f"key: {HIDDEN}\n"}]
    _, problems = await service.verify(USER, [], new)
    assert any("hidden from" in p for p in problems)


def test_spaces_at_line_ends_go_and_a_later_edit_still_fits_exactly() -> None:
    """Live 2026-12-11 (2.48): the spaces were taken out of an edit's new text after the check, and
    a later edit that quoted that line no longer occurred in the file the workshop edits."""
    path = "hub/src/topcoat_hub/x.py"
    live = {path: "def a():\n    return 1\n"}
    edits = [
        {"path": path, "old": "    return 1\n", "new": "    x = 1\n    \n    return x\n"},
        {"path": path, "old": "    x = 1\n    \n", "new": "    x = 2\n    \n"},
    ]
    fitted, problems, after = fx.check_edits(edits, live)
    assert problems == []
    tidied, state = fx.tidy_edits(fitted, live, after)
    assert all(" \n" not in e["new"] for e in tidied)
    text = live[path] or ""
    for e in tidied:  # as the workshop applies them: each old text exactly once, no fitting
        assert text.count(e["old"]) == 1
        text = text.replace(e["old"], e["new"], 1)
    assert text == state[path] == "def a():\n    x = 2\n\n    return x\n"


def test_an_en_dash_in_an_edit_goes_and_a_later_edit_still_fits() -> None:
    """RUF002 (live 2026-12-15): the dash is replaced in the lines the edit writes, and a later edit
    that quotes such a line quotes it as it now stands."""
    path = "hub/src/topcoat_hub/x.py"
    live = {path: "def a():\n    return 1\n"}
    edits = [
        {"path": path, "old": "    return 1\n", "new": "    # rows 1\u20133\n    return 1\n"},
        {"path": path, "old": "    # rows 1\u20133\n", "new": "    # rows 1\u20134\n"},
    ]
    fitted, problems, after = fx.check_edits(edits, live)
    assert problems == []
    tidied, state = fx.tidy_edits(fitted, live, after)
    text = live[path] or ""
    for e in tidied:
        assert text.count(e["old"]) == 1
        text = text.replace(e["old"], e["new"], 1)
    assert text == state[path] == "def a():\n    # rows 1-4\n    return 1\n"


def test_the_quick_check_runs_the_tests_of_what_a_draft_edits() -> None:
    own, maybe = fx.quick_tests(
        [
            {"path": "hub/src/topcoat_hub/issue_fixes.py"},
            {"path": "hub/src/topcoat_hub/sheets/store.py"},
            {"path": "hub/tests/test_other.py"},
            {"path": "web/src/a.ts"},
        ],
        [{"path": "hub/tests/test_new.py"}, {"path": "hub/src/topcoat_hub/new.py"}],
    )
    assert own == ["hub/tests/test_new.py", "hub/tests/test_other.py"]
    assert maybe == [
        "hub/tests/test_issue_fixes.py",
        "hub/tests/test_store.py",
        "hub/tests/test_sheets_store.py",
    ]


async def test_a_new_draft_of_a_run_is_tested_without_a_click(client: TestClient) -> None:
    """D160: no scope, no click. A draft from before the hub started and a draft filed by hand
    keep the click."""
    from topcoat_hub.models import Node

    issue = await _issue(client)
    tools = FakeTools()
    service = _service(client, tools)
    async with client.app.state.sessionmaker() as db:
        db.add(Node(id=tools.node, name=f"dev-{tools.node.hex[:6]}", os="linux", arch="amd64",
                    config={}, config_hash="x",
                    public_key=tools.node.hex, state="available"))  # fmt: skip
        await db.commit()
    old = await service.create(USER, issue.id, uuid.uuid4(), "x", GOOD["edits"], [])
    started = service._auto_since
    service._auto_since = datetime.now(UTC) + timedelta(hours=1)  # the hub started after it
    assert await service.self_test() is None
    service._auto_since = started
    await service.discard(USER, old.id)
    by_hand = await service.create(USER, issue.id, None, "x", GOOD["edits"], [])
    assert await service.self_test() is None
    await service.discard(USER, by_hand.id)
    by_run = await service.create(USER, issue.id, uuid.uuid4(), "y", GOOD["edits"], [])
    applied = await service.self_test()
    assert applied is not None and applied.id == by_run.id
    await settled(service)
    assert (await service.get(USER, by_run.id)).state == "passed"


async def test_the_self_test_scope_covers_older_drafts_until_it_is_revoked(
    client: TestClient,
) -> None:
    """D144: a draft from before the hub started waits; with the scope the hub applies it; a draft
    filed by hand waits either way, and so does an older draft after the revocation."""
    from topcoat_hub import fix_selftest
    from topcoat_hub.models import Node

    issue = await _issue(client)
    tools = FakeTools()
    service = _service(client, tools)
    service._auto_since = datetime.now(UTC) + timedelta(hours=1)  # every draft here is "older"
    store = ProjectStore(client.app.state.sessionmaker)
    async with client.app.state.sessionmaker() as db:
        db.add(Node(id=tools.node, name=f"dev-{tools.node.hex[:6]}", os="linux", arch="amd64",
                    config={}, config_hash="x",
                    public_key=tools.node.hex, state="available"))  # fmt: skip
        await db.commit()
    by_run = await service.create(USER, issue.id, uuid.uuid4(), "x", GOOD["edits"], [])
    assert await service.self_test() is None  # no scope yet
    mandate = await store.create_mandate(
        USER, issue.project_id, repo=fx.LIVE_REPO, push=False, days=fix_selftest.DAYS,
        branch=fix_selftest.selftest_branch(issue.number), actions=[fix_selftest.ACTION],
    )  # fmt: skip
    # another draft takes the workshop while the self-test looks for its node: the draft does not
    # stand in line, where a revoked scope would no longer be asked
    find = service._workshop

    async def taken(caller: Caller) -> uuid.UUID:
        await service._lock.acquire()
        return await find(caller)

    service._workshop = taken  # type: ignore[method-assign]
    assert await service.self_test() is None
    assert (await service.get(USER, by_run.id)).state == "draft" and not service._line
    service._workshop = find  # type: ignore[method-assign]
    service._lock.release()
    applied = await service.self_test()
    assert applied is not None and applied.id == by_run.id
    await settled(service)
    assert (await service.get(USER, by_run.id)).state == "passed"
    # a click the person took back is not made for them by the scope
    back = await service.create(USER, issue.id, uuid.uuid4(), "z", GOOD["edits"], [])
    await service._set(back.id, state="waiting", decided_by=USER, tests={"queued_at": "x"})
    await service.withdraw(USER, back.id)
    assert await service.self_test() is None
    by_hand = await service.create(USER, issue.id, None, "x", GOOD["edits"], [])
    assert await service.self_test() is None
    await service.discard(USER, by_hand.id)
    await store.revoke_mandate(USER, mandate.id)
    after = await service.create(USER, issue.id, uuid.uuid4(), "y", GOOD["edits"], [])
    assert await service.self_test() is None
    assert (await service.get(USER, after.id)).state == "draft"


def _waiting_fixes(client: TestClient) -> list[dict]:
    waiting = client.get("/api/overview", headers=AUTH).json()["waiting"]
    return [w["fix"] for w in waiting if w["kind"] == "fix"]


@pytest.mark.asyncio
async def test_the_overview_lists_the_waiting_fix_and_its_issue_closes_once_live(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Overview's "Waits for you": a fix that passed is listed with its issue when the click can
    roll it out on the code that runs. Once the host reports it live, its issue is
    done and the list is empty (2.65/2.66 stayed in_review while live, 2026-12-18)."""
    issue = await _issue(client)
    (tmp_path / "request").mkdir()
    service = _service(client, FakeTools(), spool=tmp_path)
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    await service.apply(ADMIN, fix.id)
    await settled(service)
    before = client.app.state.fixes
    client.app.state.fixes = service
    try:
        monkeypatch.setattr(fx.build_info, "BUILD", "9f00aa1-overlay")
        assert _waiting_fixes(client) == []

        monkeypatch.setattr(fx.build_info, "BUILD", "643dde6-overlay")
        [item] = _waiting_fixes(client)
        assert item["id"] == str(fix.id) and item["current"] is True
        assert item["issue"]["number"] == issue.number
        assert item["issue"]["project_id"] == str(issue.project_id)
        await service.rollout(ADMIN, fix.id, item["diff_sha256"])
        (tmp_path / "done").mkdir()
        (tmp_path / "done" / f"{fix.id}.json").write_text(
            json.dumps({"state": "live", "build": "643dde6-overlay+fix-1", "message": "ok"})
        )
        assert await service.sync_rollouts() == 1
        assert _waiting_fixes(client) == []
    finally:
        client.app.state.fixes = before
    closed = await ProjectStore(client.app.state.sessionmaker).get_node(USER, issue.id)
    assert closed.status == "done"


@pytest.mark.asyncio
async def test_reads_leave_a_roll_out_outcome_alone_and_the_loop_takes_it_in(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A live outcome closes the issue, so loading a page must not take it in; the hub's own loop
    does, also after a look that failed."""
    issue = await _issue(client)
    service = _service(client, FakeTools(), spool=tmp_path)
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    await service._set(fix.id, state="queued", rollout={"state": "queued"})
    (tmp_path / "done").mkdir()
    (tmp_path / "done" / f"{fix.id}.json").write_text(json.dumps({"state": "live"}))
    store = ProjectStore(client.app.state.sessionmaker)
    status = (await store.get_node(USER, issue.id)).status
    before = client.app.state.fixes
    client.app.state.fixes = service
    try:
        fixes = ("project/fixes", f"project/nodes/{issue.id}/fixes")
        for path in (*fixes, "overview", "overview/count"):
            assert client.get(f"/api/{path}", headers=AUTH).status_code == 200
    finally:
        client.app.state.fixes = before
    assert (await service.get(USER, fix.id)).state == "queued"
    assert (await store.get_node(USER, issue.id)).status == status != "done"

    looked = service.sync_rollouts
    calls = 0

    async def fails_once() -> int:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("the spool is away")
        return await looked()

    monkeypatch.setattr(fx, "ROLLOUT_POLL_PAUSE", 0.01)
    monkeypatch.setattr(service, "sync_rollouts", fails_once)
    loop = asyncio.create_task(service.follow_rollouts())
    try:
        for _ in range(1000):
            if (await service.get(USER, fix.id)).state == "live":
                break
            await asyncio.sleep(0.01)
    finally:
        loop.cancel()
        await asyncio.gather(loop, return_exceptions=True)
    assert calls >= 2
    assert (await store.get_node(USER, issue.id)).status == "done"


def test_the_hub_runs_the_loop_over_the_outcomes(client: TestClient) -> None:
    async def running() -> set[str]:
        return {getattr(t.get_coro(), "__qualname__", "") for t in asyncio.all_tasks()}

    assert "FixService.follow_rollouts" in client.portal.call(running)


@pytest.mark.asyncio
async def test_it_works_is_kept_on_the_fix_of_an_issue_the_rollout_closed(
    client: TestClient,
) -> None:
    """The roll-out closes the issue, so its status cannot say whether anybody looked: the answer
    stands on the newest live fix, beside what the roll-out wrote."""
    issue = await _issue(client)
    service = _service(client, FakeTools())
    for summary in ("older", "newer"):
        made = await service.create(USER, issue.id, None, summary, GOOD["edits"], GOOD["files"])
        await service._set(made.id, state="live", rollout={"build": summary})
    await service._issue_done(await service.get(USER, made.id))
    url = f"/api/project/nodes/{issue.id}"
    said = client.post(f"{url}/confirm", headers=AUTH, json={"works": True})
    assert said.status_code == 200 and said.json()["task"]["status"] == "done", said.text
    shown = client.get(f"{url}/fixes", headers=AUTH).json()["fixes"]
    assert [f["rollout"] for f in shown] == [
        {"build": "older"}, {"build": "newer", "answer": "works"}
    ]  # fmt: skip


@pytest.mark.asyncio
async def test_the_overview_leaves_out_a_passed_draft_whose_issue_has_a_live_fix(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An older draft that passed is no decision once another fix of the same issue runs."""
    issue = await _issue(client)
    service = _service(client, FakeTools(), spool=tmp_path)
    older = await service.create(USER, issue.id, None, "x", GOOD["edits"], GOOD["files"])
    await service.apply(ADMIN, older.id)
    await settled(service)
    live = await service.create(USER, issue.id, None, "y", GOOD["edits"], GOOD["files"])
    await service._set(live.id, state="live")
    monkeypatch.setattr(fx.build_info, "BUILD", "643dde6-overlay")
    before = client.app.state.fixes
    client.app.state.fixes = service
    try:
        listed = _waiting_fixes(client)
    finally:
        client.app.state.fixes = before
    assert all(f["issue_id"] != str(issue.id) for f in listed)


async def _two_drafts(client: TestClient) -> tuple[fx.FixService, Any, Any]:
    service = _service(client, FakeTools())
    drafts = []
    for _ in range(2):
        issue = await _issue(client)
        drafts.append(await service.create(USER, issue.id, None, "x", GOOD["edits"], GOOD["files"]))
    return service, drafts[0], drafts[1]


@pytest.mark.asyncio
async def test_a_click_while_the_workshop_is_busy_waits_its_turn(client: TestClient) -> None:
    service, first, second = await _two_drafts(client)
    await service.apply(ADMIN, first.id)
    queued = await service.apply(ADMIN, second.id)  # no refusal any more
    assert queued.state == "waiting" and service.place(second.id) == 1
    await settled(service)
    assert (await service.get(USER, second.id)).state == "passed"
    assert service.place(second.id) is None


@pytest.mark.asyncio
async def test_a_waiting_click_can_be_withdrawn(client: TestClient) -> None:
    service, first, second = await _two_drafts(client)
    await service.apply(ADMIN, first.id)
    await service.apply(ADMIN, second.id)
    assert (await service.withdraw(USER, second.id)).state == "draft"
    await settled(service)
    assert (await service.get(USER, second.id)).state == "draft"
    with pytest.raises(fx.FixError):
        await service.withdraw(USER, first.id)  # not waiting


@pytest.mark.asyncio
async def test_a_waiting_click_outlives_a_restart_but_not_a_day(client: TestClient) -> None:
    service, first, second = await _two_drafts(client)
    stale = datetime.now(UTC) - timedelta(hours=25)
    for fix, at in ((first, datetime.now(UTC)), (second, stale)):
        await service._set(
            fix.id, state="waiting", decided_by=USER, tests={"queued_at": at.isoformat()}
        )
    restarted = _service(client, FakeTools())
    await restarted.resume()
    await settled(restarted)
    assert (await restarted.get(USER, first.id)).state == "passed"
    old = await restarted.get(USER, second.id)
    assert old.state == "draft" and "24" in old.error


@pytest.mark.asyncio
async def test_a_click_taken_back_as_its_turn_comes_is_never_applied_as_well(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The withdrawal has read "waiting", then the turn comes: it is refused, and the draft that
    was applied is not a "draft" again afterwards."""
    service, first, second = await _two_drafts(client)
    await service.apply(ADMIN, first.id)
    await service.apply(ADMIN, second.id)
    read, me, held = service.get, asyncio.current_task(), False

    async def then_the_turn_comes(user_id: uuid.UUID, fix_id: uuid.UUID) -> Any:
        nonlocal held
        row = await read(user_id, fix_id)
        if asyncio.current_task() is me and not held:
            held = True
            await settled(service)
        return row

    monkeypatch.setattr(service, "get", then_the_turn_comes)
    with pytest.raises(fx.FixError, match="this fix is passed"):
        await service.withdraw(USER, second.id)
    assert (await service.get(USER, second.id)).state == "passed"


@pytest.mark.asyncio
async def test_two_clicks_at_once_apply_a_draft_once(client: TestClient) -> None:
    service, first, second = await _two_drafts(client)
    for fix in (first, second):  # the workshop is free, then busy
        clicks = [service.apply(ADMIN, fix.id) for _ in range(2)]
        said = await asyncio.gather(*clicks, return_exceptions=True)
        [refused] = [s for s in said if isinstance(s, BaseException)]
        assert isinstance(refused, fx.FixError) and refused.code == "not_draft"
    await settled(service)
    assert [cap for _, cap, _ in service.tools.calls].count("repo.commit") == 2


@pytest.mark.asyncio
async def test_a_click_after_a_withdrawal_stands_in_line_anew(client: TestClient) -> None:
    service, first, second = await _two_drafts(client)
    third = await service.create(
        USER, (await _issue(client)).id, None, "x", GOOD["edits"], GOOD["files"]
    )
    async with service._lock:  # an investigation's try has the workshop
        for fix in (first, second, third):
            assert (await service.apply(ADMIN, fix.id)).state == "waiting"
        taken = await service.withdraw(USER, second.id)
        assert not fx.tested(taken)  # it never was in the workshop
        assert [service.place(f.id) for f in (first, second, third)] == [1, None, 2]
        await service.apply(ADMIN, second.id)
        # the turn of the click taken back is none, and it leaves the new click in line
        old = SimpleNamespace(id=second.id, tests=taken.tests)
        assert not await service._take_turn(ADMIN, old)
        assert service.place(second.id) == 3
    await settled(service)
    states = [(await service.get(USER, f.id)).state for f in (first, second, third)]
    assert states == ["passed"] * 3 and service._line == {}


@pytest.mark.asyncio
async def test_two_nodes_connecting_at_once_queue_a_click_once(client: TestClient) -> None:
    service, first, second = await _two_drafts(client)
    for fix in (first, second):
        at = datetime.now(UTC).isoformat()
        await service._set(fix.id, state="waiting", decided_by=USER, tests={"queued_at": at})
    restarted = _service(client, FakeTools())
    started: list[uuid.UUID] = []
    start = restarted._start

    def noted(caller: Caller, fix: Any, repo: str) -> None:
        started.append(fix.id)
        start(caller, fix, repo)

    restarted._start = noted  # type: ignore[method-assign]
    await asyncio.gather(restarted.resume(), restarted.resume())
    await settled(restarted)
    assert started == [first.id, second.id]


@pytest.mark.asyncio
async def test_a_turn_the_database_missed_comes_again_with_the_next_connect(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, first, second = await _two_drafts(client)
    await service.apply(ADMIN, first.id)
    await service.apply(ADMIN, second.id)

    async def away(*_: Any) -> bool:
        raise OSError("the database is away")

    with monkeypatch.context() as patched:
        patched.setattr(service, "_take_turn", away)
        await settled(service)
    assert (await service.get(USER, second.id)).state == "waiting"
    assert service.place(second.id) is None  # nothing stands in line for it
    await service.resume()
    await settled(service)
    assert (await service.get(USER, second.id)).state == "passed"


@pytest.mark.asyncio
async def test_the_page_shows_the_place_in_line_and_takes_the_click_back(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, first, second = await _two_drafts(client)
    monkeypatch.setattr(client.app.state, "fixes", service)
    async with service._lock:
        for fix in (first, second):
            await service.apply(ADMIN, fix.id)
        [shown] = client.get(f"/api/project/nodes/{second.issue_id}/fixes", headers=AUTH).json()[
            "fixes"
        ]
        assert (shown["state"], shown["place"]) == ("waiting", 2)
        url = f"/api/project/fixes/{second.id}/withdraw"
        taken = client.post(url, headers=AUTH)
        assert taken.status_code == 200 and taken.json()["state"] == "draft", taken.text
        again = client.post(url, headers=AUTH)
        assert again.status_code == 409 and again.json()["detail"]["code"] == "not_waiting"
        with pytest.raises(fx.FixError, match="no such fix"):  # another person's
            await service.withdraw(uuid.uuid4(), first.id)
    await settled(service)
    assert (await service.get(USER, second.id)).state == "draft"


@pytest.mark.asyncio
@pytest.mark.parametrize("waited", [False, True])
async def test_no_new_round_after_an_hour_of_work_without_a_green_draft(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, waited: bool
) -> None:
    """An hour spent testing ends the row; an hour waiting for the click does not use it up."""
    late = [timedelta(minutes=61) if waited else timedelta()]
    monkeypatch.setattr(fx, "_now", lambda: datetime.now(UTC) + late[0])

    class Slow(FakeTools):
        async def invoke(self, caller: Any, node: Any, cap: str, data: dict[str, Any]) -> Any:
            if cap == "repo.test_status":
                late[0] = timedelta(minutes=61)
            return await super().invoke(caller, node, cap, data)

    issue = await _issue(client)
    service = _service(client, Slow(test_state="failed"))
    fix = await service.create(USER, issue.id, None, "x", GOOD["edits"], [])
    await service.apply(ADMIN, fix.id)
    await settled(service)
    assert (await service.get(USER, fix.id)).state == "failed"
    assert bool(service.runs.started) is waited


@pytest.mark.asyncio
@pytest.mark.parametrize("marked", [True, False])
async def test_a_draft_of_the_gui_alone_starts_the_short_run(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, marked: bool
) -> None:
    """An image that does not know the short run gives no result: the next run is the whole one."""
    monkeypatch.setattr(fx, "TEST_POLL_PAUSE", 0.01)

    class Gui(FakeTools):
        def __init__(self) -> None:
            super().__init__()
            self.started: list[dict[str, Any]] = []

        async def invoke(self, caller: Any, node: Any, cap: str, data: dict[str, Any]) -> Any:
            if cap == "repo.test_start":
                self.started.append(data)
            if cap == "repo.test_status":
                log = (fx.GUI_MARK + "\n" if marked else "") + "3 passed"
                return {"ok": True, "output": {"running": False, "state": "passed", "log": log}}
            return await super().invoke(caller, node, cap, data)

    tools = Gui()
    service = _service(client, tools)
    fix = SimpleNamespace(edits=[{"path": "web/src/a.ts"}], files=[])
    repo = {"repo": "topcoat"}

    async def there(*_: Any) -> str:
        return "READERS"

    monkeypatch.setattr(service, "_live_text", there)
    caller = Caller(USER, True, "gui")
    args = await service._suite_args(caller, uuid.uuid4(), fix, repo)
    assert args == {**repo, "path": fx.GUI_TESTS}
    hub = SimpleNamespace(edits=[{"path": "hub/src/a.py"}], files=fix.edits)
    assert await service._suite_args(caller, uuid.uuid4(), hub, repo) == repo

    row = SimpleNamespace(id=uuid.uuid4(), tests={"gui_only": True})
    told: list[str] = []

    async def infra(_: Any, message: str, __: Any) -> None:
        told.append(message)

    monkeypatch.setattr(service, "_infra", infra)
    ran = {"state": "passed", "log": fx.GUI_MARK if marked else "3 passed"}
    assert await service._ran_too_little(row, ran) is not marked
    assert bool(told) is not marked
    again = await service._suite_args(caller, uuid.uuid4(), fix, repo)
    assert again == (args if marked else repo)


@pytest.mark.asyncio
async def test_a_reconnecting_node_is_asked_again_for_a_read(client: TestClient) -> None:
    from topcoat_hub.tools import ToolError

    class Reconnecting(FakeTools):
        missed = 2

        async def invoke(self, *args: Any, **kw: Any) -> dict[str, Any]:
            if self.missed:
                self.missed -= 1
                raise ToolError(409, "node_offline", "the node is reconnecting: ask again")
            return {"ok": True, "output": {"text": "x"}}

    service = _service(client, Reconnecting())

    async def no_wait(_: float) -> None:
        return None

    service.sleep = no_wait
    assert await service._read(ADMIN, uuid.uuid4(), "repo.read", {}) == {"text": "x"}


@pytest.mark.asyncio
@pytest.mark.parametrize("given", [True, False])
async def test_the_persons_own_plan_is_not_replaced_by_a_new_one(
    client: TestClient, given: bool
) -> None:
    from topcoat_hub.models import AgentTask

    issue = await _issue(client)
    service = _service(client, FakeTools())
    run = uuid.uuid4()
    async with client.app.state.sessionmaker() as db:
        for task_id, diagnosis in (
            (uuid.uuid4(), {"program": "issue_investigate", "node": str(issue.id), "given": given}),
            (run, {"program": "issue_plan", "node": str(issue.id)}),
        ):
            db.add(AgentTask(
                id=task_id, user_id=USER, prompt="p", title="t", status="done",
                diagnosis=diagnosis,
            ))  # fmt: skip
        await db.commit()
    fix = await service.create(USER, issue.id, run, "x", GOOD["edits"], [])
    await service._failed(ADMIN, fix.id, "Schritt 2 ging nicht", retry=True)
    assert len(service.runs.started) == (0 if given else 1)
