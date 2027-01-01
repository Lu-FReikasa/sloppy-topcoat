"""The fix of an issue, from the run's edits to the hub that runs it (2026-11-17, D103, D104).

1. **Draft.** A run of a fix program (fix_steps.py) writes the fix as JSON: a summary, exact edits
   (``{path, old, new}``) and new files (a test). :func:`parse_fix` checks the form and the paths
   (only :data:`ALLOWED`); the draft is a row of ``issue_fixes``, shown as a diff.
2. **Apply and test** (the person's one click on the whole set, D103). In the workshop of the dev
   node: a work branch ``topcoat/issue-<number>``, every edit, the diff, a commit, the tests started
   in the background on a copy of the worktree, and the workshop goes straight back to
   ``topcoat/live`` so other runs read the live code again. The hub follows the tests; a red test
   or an edit that did not fit starts the next ``issue_steps`` iteration with what went wrong as its
   feedback and the last version at the place that failed (at most :data:`AUTO_RETRIES` times in
   a row, and never after the same failure twice, failure_print.py; then an inbox item asks the
   person). A next draft that writes the same as the failed one where it failed is refused.
3. **Roll out** (a second click, admin, only a passed fix). The diff, mapped onto the hub's overlay
   (``hub/src/topcoat_hub`` → ``topcoat_hub``, ``hub/migrations`` → ``migrations``, ``proto``), goes
   into the spool directory of the hub host. A fixed script there (deploy/hub-fix-overlay.sh, run
   by systemd, not by the hub) checks the base, applies the patch to a copy of the overlay, dumps
   the database when migrations change, restarts the hub and goes back by itself when it does not
   answer (D104). The hub reads the outcome from the spool when it is up again.
4. **Confirm.** The person says whether it works: done, or a further iteration.

Nothing here runs without the person's click: the apply and the roll-out are refused for an API
key and for anyone but an admin, like every confirmed action (D15)."""

import asyncio
import contextlib
import difflib
import hashlib
import json
import logging
import re
import shutil
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import distinct_on

from topcoat_hub import (
    build_info,
    code_symbols,
    draft_checks,
    failure_print,
    fix_selftest,
    prompt_filter,
    ruff_fix,
    work_repo,
)
from topcoat_hub.agent_tests import ENDED_WITHOUT_RESULT
from topcoat_hub.agent_workshop import CHANGES as WORKSHOP_EDITS
from topcoat_hub.fix_film import SCENES_FILE, FilmService, changed_scenes
from topcoat_hub.gateway import may_wake
from topcoat_hub.inbox import KIND_BLOCKED
from topcoat_hub.models import AgentTask, IssueFix, Node, ProjectNode, User
from topcoat_hub.tools import Caller, ToolError

log = logging.getLogger(__name__)

LIVE_REPO = work_repo.LIVE_REPO
LIVE_TOPIC = "live"
PROBE_PREFIX = "topcoat/probe-"  # the branch of an investigation's tries (issue_probes.py)
RECONNECT_ASKS = 6  # a reconnecting node is asked again this often ...
RECONNECT_PAUSE = 5  # ... this many seconds apart
WAKE_WAITS = 40  # times 3 s: how long a woken dev node may take to offer the workshop
REBUILD_DELAY = 30.0  # s after the first connect, so the other nodes are back too (A8)
REBUILD_MAX_AGE = timedelta(days=3)  # an older passed fix is not made again by itself
# web/src since 2026-11-20 (the maintainer: Topcoat fixes its own GUI too); the roll-out builds it
# on the hub host (deploy/fix-overlay/hub-fix-overlay.sh), package files stay out of reach
# node/ since 2026-12-26 (the maintainer, D155): drafted and tested like the rest, but the overlay
# cannot carry it, so it leaves the workshop only through a pull request
ALLOWED = ("hub/", "proto/", "docs/", "web/src/", "node/")
# the node packages that decide nothing about what a node may do, whom it talks to or what it runs.
# Everything else under node/ is named on the card like the hub's security core (D155): a new
# package or file counts until somebody lists it here.
NODE_PLAIN = (
    "node/internal/backoff/",
    "node/internal/diskfree/",
    "node/internal/gguf/",
    "node/internal/logfile/",
    "node/internal/memfit/",
    "node/internal/pressure/",
)
# what of a diff reaches the hub's overlay, and where it lands there
OVERLAY_MAP = (
    ("hub/src/topcoat_hub/", "topcoat_hub/"),
    ("hub/migrations/", "migrations/"),
    ("proto/", "proto/"),
    # the GUI's source in the overlay; the host builds web-dist from it
    ("web/src/", "web-src/src/"),
)
# changed, but nothing the running hub reads: tests, docs, the rest of hub/ (pyproject, Dockerfile)
NOT_RUNTIME = ("hub/tests/", "docs/")
# the hub's security core: a fix that touches it never goes onto the overlay on a click, it goes
# through the maintainer's checkout and a pull request (A1-01). The model writes the diff and its
# tests, and the issue it starts from may be public text. The fix machinery itself is in the list,
# so a fix cannot loosen this check.
SECURITY_CORE = (
    "hub/src/topcoat_hub/auth.py",
    "hub/src/topcoat_hub/oidc.py",
    "hub/src/topcoat_hub/api/signin.py",
    "hub/src/topcoat_hub/tools.py",
    "hub/src/topcoat_hub/web_access.py",
    "hub/src/topcoat_hub/security_headers.py",
    "hub/src/topcoat_hub/redaction.py",
    # the secret patterns redaction and the audit rely on
    "hub/src/topcoat_hub/memory_filter.py",
    "hub/src/topcoat_hub/secret_layouts.py",
    # the machine names that stay out of a web query or address
    "hub/src/topcoat_hub/internal_names.py",
    # the class of a report: what passes on only with an approval
    "hub/src/topcoat_hub/report_class.py",
    "hub/src/topcoat_hub/nodeauth.py",
    "hub/src/topcoat_hub/tls.py",
    # the start of the hub: TLS, the limits before a sign-in
    "hub/src/topcoat_hub/serve.py",
    # what a message must look like, and what a new node may do
    "hub/src/topcoat_hub/protocol.py",
    "hub/src/topcoat_hub/stack_parts.py",
    # the actions of a node a card may name (D134)
    "hub/src/topcoat_hub/node_actions.py",
    "hub/src/topcoat_hub/proposals.py",
    "hub/src/topcoat_hub/card_nonce.py",
    "hub/src/topcoat_hub/issue_fixes.py",
    "hub/src/topcoat_hub/api/keys.py",
    "hub/src/topcoat_hub/api/node.py",
    "hub/src/topcoat_hub/ui/themes.py",
    "hub/src/topcoat_hub/main.py",
    "hub/src/topcoat_hub/config.py",
    "hub/src/topcoat_hub/secretbox.py",
    "hub/src/topcoat_hub/github_access.py",
    "hub/src/topcoat_hub/ratelimit.py",
    "hub/src/topcoat_hub/ui/access.py",
    "hub/src/topcoat_hub/app_scope.py",
    "hub/src/topcoat_hub/project_scope.py",
    # what is saved without a click per change, and who asked for it (D150)
    "hub/src/topcoat_hub/sheet_scope.py",
    "hub/src/topcoat_hub/sheet_follow_up.py",
    # what nothing of a run may do after it read the screen (D131)
    "hub/src/topcoat_hub/screen_reads.py",
    "hub/src/topcoat_hub/screen_look.py",
    # what the workshop takes as a repository's code and refuses
    "hub/src/topcoat_hub/work_repo.py",
    # what a card of the knowledge base, a sheet or a place writes or opens, checked at the click
    "hub/src/topcoat_hub/kb_proposals.py",
    "hub/src/topcoat_hub/sheet_proposals.py",
    "hub/src/topcoat_hub/place_proposals.py",
    # what an agent reads and changes in the person's projects, and the change sets of a click
    "hub/src/topcoat_hub/project_tools.py",
    "hub/src/topcoat_hub/project_changesets.py",
    # the provenance rule: which text is the person's (person_text)
    "hub/src/topcoat_hub/chat_tools.py",
    # the applications a saved program may reach
    "hub/src/topcoat_hub/blocks/bindings.py",
    # what the person released for a time: an order's mandate, a folder (D83, D137)
    "hub/src/topcoat_hub/project_mandates.py",
    "hub/src/topcoat_hub/folder_releases.py",
    "hub/src/topcoat_hub/api/folder_releases.py",
    # what runs inside a mandate without a click each time (the guard test finds new ones)
    "hub/src/topcoat_hub/fix_selftest.py",
    "hub/src/topcoat_hub/issue_probes.py",
    "hub/src/topcoat_hub/message_service.py",
    "hub/src/topcoat_hub/vorhaben.py",
    # which repositories the workshop may change, and with which test commands (D52)
    "hub/src/topcoat_hub/devrepos.py",
    # releases and their signatures (D50, D80)
    "hub/src/topcoat_hub/releases.py",
    "hub/src/topcoat_hub/updates.py",
    "hub/src/topcoat_hub/api/updates.py",
    # what a guide may open and point at (D131)
    "hub/src/topcoat_hub/desktop_guide.py",
    # uploads are decoded and re-encoded, and served in a sandbox
    "hub/src/topcoat_hub/ui/assets.py",
    "hub/src/topcoat_hub/api/assets.py",
    "hub/src/topcoat_hub/handbook_pictures.py",
    "hub/src/topcoat_hub/api/handbook.py",
    # where a click (card nonce, the person's own request) or a sign-in is checked; the guard test
    # test_issue_fixes.test_every_module_that_checks_a_click_or_a_sign_in_is_core finds new ones
    "hub/src/topcoat_hub/api/agent.py",
    "hub/src/topcoat_hub/api/core.py",
    "hub/src/topcoat_hub/api/dev_repos.py",
    "hub/src/topcoat_hub/api/gui.py",
    "hub/src/topcoat_hub/api/handovers.py",
    "hub/src/topcoat_hub/api/mandates.py",
    "hub/src/topcoat_hub/api/messages.py",
    "hub/src/topcoat_hub/api/project.py",
    "hub/src/topcoat_hub/api/releases.py",
    "hub/src/topcoat_hub/api/sheet_scope.py",
    "hub/src/topcoat_hub/api/voice.py",
    "hub/src/topcoat_hub/api/vorhaben.py",
    "hub/migrations/",
    # the deny lists and the pages a guide may open
    "proto/desktop/",
    "proto/files/",
    # what the modules above check against: messages, capabilities per role, applications for
    # admins only, themes
    "proto/v1/",
    "proto/capabilities.json",
    "proto/ui/applications.json",
    "proto/ui/theme.schema.json",
    "web/src/auth.ts",
    # sends the card nonce with every confirming request
    "web/src/api/client.ts",
    "web/src/desktop/theme.ts",
    "web/src/desktop/themeAssets.ts",
    # the approval cards' own surface, out of a theme's reach (D113)
    "web/src/shell/TrustedSurface.tsx",
    "web/src/shell/trustedStyle.ts",
    "web/src/shell/trustedLook.ts",
    # what a person reads on a card before the click
    "web/src/shell/ProposalCard.tsx",
    "web/src/shell/SheetScopeCard.tsx",
    "web/src/shell/SheetChangeCard.tsx",
    "web/src/shell/changeWords.ts",
    "web/src/shell/directionMarks.ts",
    "web/src/project/AgentScopeForms.tsx",
    "web/src/project/AktenScopeCard.tsx",
    "web/src/project/AppBadge.tsx",
    "web/src/project/ChangeSetCard.tsx",
    "web/src/project/FixFilm.tsx",
    "web/src/project/FixHistoryRow.tsx",
    "web/src/project/fixHistory.ts",
    "web/src/project/IssueScopeCards.tsx",
    "web/src/project/MessageCards.tsx",
    "web/src/project/PurgeForm.tsx",
    "web/src/project/SingleChanges.tsx",
    "web/src/project/singleChange.ts",
    "web/src/project/WorkshopScopeCard.tsx",
    "web/src/chat/BatchCard.tsx",
    "web/src/home/FixCard.tsx",
    "web/src/home/fixDiff.ts",
    # a release is signed in the browser (D80)
    "web/src/releases/ReleasesPage.tsx",
    "web/src/releases/sign.ts",
)
MAX_EDITS = 30
MAX_BYTES = 300_000
AUTO_RETRIES = 2
# the same failure (failure_print.py) this many times in a row: no further automatic draft
SAME_FAILURE_STOP = 2
# a repair sees the draft and its error and changes it, so the same print twice can be progress
# (live 2026-12-12, 2.53: "assert 3 == 2", then "assert 2 == 1", one round short of green). Values
# that are new in every round lift this limit (failure_print.moving), REPAIR_ROUNDS stays
REPAIR_SAME_FAILURE_STOP = 3
# red drafts in a row a repair goes on through (fix_repair.py): each round is one small fresh run on
# the draft and its error; it ends sooner when the same failure comes REPAIR_SAME_FAILURE_STOP times
# without new values, or the last two drafts show no headway (failure_print.no_headway)
REPAIR_ROUNDS = 5
# ... and no new round once the row of red drafts has worked longer than this (repair_age): the test
# machine is not to run for hours without a result (the maintainer, 2026-12-29)
REPAIR_MINUTES = 60
REPAIR_PROGRAM = "issue_repair"
HANDBOOK_PROGRAM = "issue_handbook"  # texts of the handbook (handbook_describe.py)
# a draft that failed before it was whole (no plan, a step or the test that did not fit, no fix
# form) is planned anew; a whole draft is repaired
_NOT_WHOLE = (
    "der Plan passt nicht",
    "Schritt ",
    "der Test passte zweimal nicht",
    "der Entwurf hat nicht die verlangte Form",
    "der Entwurf ist nicht verdrahtet",  # a step is missing: only a plan adds one
)


# a draft whose edits do not fit the live code (it quoted code that is not there, or the code moved
# on before the click). A repair changes the draft it is given and that one cannot be applied at
# all: every round ended before its model was asked, with the same words, until "the same failure 3
# times in a row". Such a draft is planned anew.
_OUTDATED = (
    "repo.edit: ",
    "die Edits passen nicht zum Code: edit ",
    "die Edits passen nicht zum Code: file ",  # a "new" file that exists
    "der Entwurf passt nicht mehr zum Code: ",
)


def outdated(fix: Any) -> bool:
    """Whether a draft failed because its edits do not fit the live code."""
    return str(getattr(fix, "error", "") or "").startswith(_OUTDATED)


def repairable(fix: Any) -> bool:
    """Whether a red draft is repaired from its code and its error (fix_repair.py) rather than
    planned anew: it writes something, and it was whole and fitted the code when it failed."""
    if not (getattr(fix, "edits", None) or getattr(fix, "files", None)):
        return False
    return not outdated(fix) and not str(getattr(fix, "error", "") or "").startswith(_NOT_WHOLE)


def half_made(fix: Any) -> bool:
    """Whether a draft was refused before it was whole and holds work the next plan builds on: the
    edits and new files of the steps that fitted before one did not."""
    return (
        getattr(fix, "state", "") == "failed"
        and bool(getattr(fix, "edits", None) or getattr(fix, "files", None))
        and not tested(fix)
        and str(getattr(fix, "error", "") or "").startswith(_NOT_WHOLE)
    )


def tested(fix: Any) -> bool:
    """Whether the workshop tested the draft (:func:`work_repo.tested`)."""
    return work_repo.tested(fix.tests)


# how the feedback the hub writes itself after a red draft begins
FEEDBACK_FAILED = "Der Fix scheiterte: "
FEEDBACK_REPAIR = "Reparatur des roten Entwurfs: "
TIDY_EVAL_AGE = timedelta(days=1)  # how long a measuring repository is looked at after a restart
TEST_POLL_LIMIT = 60 * 60  # seconds (wall clock) the hub follows a test run
# a node that answers repo.test_status at once (no long poll) is asked again after this pause at
# the earliest, not in a busy loop
TEST_POLL_PAUSE = 5.0
ROLLOUT_POLL_PAUSE = 5.0  # seconds between two looks for outcomes of the host
CUT_OFF = (
    "the hub restarted while this fix was being applied: the outcome is unknown, please check the "
    "workshop"
)
# the steps that write the draft into the workshop: what they refuse is the draft's fault. Every
# other step (read, branch, start the tests, follow them) fails for the workshop's reasons.
DRAFT_STEPS = ("repo.edit", "repo.write", "repo.commit")
# the codes of a :class:`FixError` that say nothing about the draft: it waits, it did not fail.
# Before, each one was a failed draft: a model repaired code that was right, and three times a
# sleeping node was "the same failure 3 times in a row"
WORKSHOP_CODES = ("no_workshop", "node_asleep", "workshop_step", "dirty", "unreadable")
# exit codes of deploy/workshop/pytest/run-tests.sh for a run whose tests never ran to their end
RUN_BROKEN = {
    70: "its database could not be set up",
    71: "its database did not start",
    72: "its database could not be made",
    73: "the code is not where it belongs",
    74: "the code could not be copied",
    75: "the tests left no exit code (is /tmp full?)",
}
STATES_OPEN = ("draft", "applying", "testing", "passed", "queued", "waiting")
WAIT_HOURS = 24  # a click waits for the workshop this long at most


def repair_age(drafts: list[IssueFix], now: datetime) -> timedelta:
    """How long the row ``drafts`` has worked: since its first draft was written, without the time
    a draft lay waiting for its test (live 2026-12-31: a draft applied by the person's click five
    hours later got no repair round at all)."""
    waited = timedelta()
    for f in drafts:
        started = (f.tests or {}).get("started_at")
        if started:
            waited += max(datetime.fromisoformat(started) - f.created_at, timedelta())
    return now - min(f.created_at for f in drafts) - waited


class FixError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


# --- pure ----------------------------------------------------------------------------------------


def _fault_of(cap: str, err: Any) -> str:
    """The code of a workshop step that failed: the draft's fault, or the workshop's. A step that
    writes the draft fails for the workshop's reasons too (a full disk, a git lock, no answer from
    git): the node says ``invalid_args`` only when what it was given does not fit."""
    code = err.get("code") if isinstance(err, dict) else None
    return "workshop" if cap in DRAFT_STEPS and code in (None, "invalid_args") else "workshop_step"


def next_branch(topic: str, last: str | None) -> str:
    """The topic of a draft's next try. Each try has a branch of its own: the workshop keeps the
    commit of the try before, and refuses a second one on the same branch (non-fast-forward)."""
    found = re.fullmatch(rf"topcoat/{re.escape(topic)}(?:-(\d+))?", last or "")
    return f"{topic}-{int(found[1] or 1) + 1}" if found else topic


PLACES = "hub/, proto/, docs/, web/src/ or node/"


def tidy_edits(
    edits: list[dict[str, str]],
    live: dict[str, str | None],
    after: dict[str, str | None],
) -> tuple[list[dict[str, str]], dict[str, str | None]]:
    """The edits without spaces at the ends of the lines they write (ruff W291/W293; live
    2026-12-11: a blank line with spaces in 2.48 cost a workshop run) and without the characters
    ruff calls ambiguous (draft_checks.mechanical_line). A later edit of the same
    file that quotes such a line in its old text quotes it as the earlier edit now writes it (live
    2026-12-11: the spaces were taken out after the check, and that edit no longer occurred in the
    workshop's file). ``(edits, files after them)``; unchanged when they would not fit exactly."""
    written: dict[str, set[str]] = {}  # path -> lines an edit wrote with spaces at the end
    tidied: list[dict[str, str]] = []
    for e in edits:
        path = e.get("path", "")
        if not (e.get("new") and path.endswith((".py", ".ts", ".tsx"))):
            tidied.append(e)
            continue
        dirty = written.setdefault(path, set())
        old = e.get("old")
        if old is not None and dirty:
            old = "".join(
                draft_checks.mechanical(path, ln) if ln.rstrip("\n") in dirty else ln
                for ln in old.splitlines(keepends=True)
            )
        live_lines = set((live.get(path) or "").splitlines())
        new = "".join(
            ln if ln.rstrip("\n") in live_lines else draft_checks.mechanical(path, ln)
            for ln in e["new"].splitlines(keepends=True)
        )
        dirty.update(
            ln
            for ln in e["new"].splitlines()
            if ln not in live_lines and ln != draft_checks.mechanical_line(path, ln)
        )
        tidied.append({**e, **({"old": old} if old is not None else {}), "new": new})
    if tidied == edits:
        return edits, after
    state = dict(live)
    for e in tidied:
        text, old = state.get(e.get("path", "")), e.get("old")
        if old is None or "symbol" in e:
            return edits, after
        if text is None or text.count(old) != 1 or old == e["new"]:
            return edits, after
        state[e["path"]] = text.replace(old, e["new"], 1)
    return tidied, state


MAX_QUICK = 4  # test files of one quick check, about a minute each


def _hub_test(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return path.startswith("hub/tests/") and name.startswith("test_") and name.endswith(".py")


def quick_tests(
    edits: list[dict[str, str]] | None, files: list[dict[str, str]] | None
) -> tuple[list[str], list[str]]:
    """``(own, maybe)``: the hub test files a quick check runs one by one before the whole suite.
    ``own``: the draft's new test files and the existing ones it edits. ``maybe``: the tests of
    the modules it edits, run when they exist (live 2026-12-12, 2.53: the draft broke
    test_issue_fixes.py, found each round only after the whole suite)."""
    own = [str(f.get("path") or "") for f in files or []]
    own += [str(e.get("path") or "") for e in edits or []]
    own = list(dict.fromkeys(p for p in own if _hub_test(p)))
    maybe: list[str] = []
    for e in edits or []:
        path = str(e.get("path") or "")
        if path.startswith("proto/ui/handbook/"):
            maybe.append("hub/tests/test_handbook.py")
        if not (path.startswith("hub/src/topcoat_hub/") and path.endswith(".py")):
            continue
        parts = path.removeprefix("hub/src/topcoat_hub/").removesuffix(".py").split("/")
        maybe += [f"hub/tests/test_{parts[-1]}.py", f"hub/tests/test_{'_'.join(parts)}.py"]
    return own, [p for p in dict.fromkeys(maybe) if p not in own]


def _touches(paths: list[str], root: str) -> bool:
    return any(p.startswith(root) for p in paths)


def node_problem(paths: list[str], log: str) -> str:
    """Why a run does not count as tested for this draft's node/ part, or "". The workshop image
    runs the node's checks after the hub's and the GUI's and ends with one of the two lines; an
    image without Go prints neither."""
    # only the last line says how it went: a test can print the same words
    last = next((ln.strip() for ln in reversed(log.splitlines()) if ln.strip()), "")
    if last == NODE_FAILED and touches_node(paths):
        return "the node's checks failed"
    if _touches(paths, "node/") and last != NODE_OK:
        return (
            "the node's checks did not run (is Go in the workshop's test image? "
            "deploy/workshop/pytest/Dockerfile)"
        )
    return ""


def touches_node(paths: list[str]) -> bool:
    """Whether the workshop's node checks judge a draft: they read ``node/`` and ``proto/``."""
    return any(p.startswith(("node/", "proto/")) for p in paths)


def touches_web(paths: list[str]) -> bool:
    """Whether the workshop's web checks judge a draft: they read ``web/`` and ``proto/``."""
    return any(p.startswith(("web/", "proto/")) for p in paths)


def _draft_paths(fix: IssueFix) -> list[str]:
    return [str(e.get("path") or "") for e in [*(fix.edits or []), *(fix.files or [])]]


def _new_node_files(fix: IssueFix) -> list[str]:
    """A new file in a plain package can still change it (``init``): the card names it too."""
    paths = [str(f.get("path") or "") for f in fix.files or []]
    return [p for p in paths if p.startswith("node/")]


def pullable(fix: IssueFix) -> bool:
    """A tested node fix for scripts/dev/pull-fixes.py (D155): not one of a measuring case. The
    script itself leaves out, and says so, one whose recorded diff was cut or masked."""
    return _touches(_draft_paths(fix), "node/") and not work_repo.is_eval(
        (fix.tests or {}).get("repo")
    )


def _texts(value: Any) -> list[str]:
    """Every text in a JSON value, as it was written (``str`` of a dict would escape a line break
    to "\\n", and the name after it would no longer stand as a word)."""
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return [t for v in value for t in _texts(v)]
    return [value] if isinstance(value, str) else []


_PLAIN_PATH = re.compile(r"[A-Za-z0-9._/-]+")


def _path_ok(path: str) -> bool:
    return (
        bool(path)
        and not path.startswith("/")
        and ".." not in path.split("/")
        # plain names only: git quotes others in a diff's header, where the checks read the path
        and _PLAIN_PATH.fullmatch(path) is not None
        and path.startswith(ALLOWED)
    )


def _json_object(text: str) -> dict[str, Any] | None:
    from topcoat_hub.ui.theme_patch import parse_patch  # the same tolerant reader

    return parse_patch(text)


def parse_fix(text: str) -> tuple[str, list[dict[str, str]], list[dict[str, str]], list[str]]:
    """``(summary, edits, files, problems)`` of a run's answer; problems make it no fix."""
    doc = _json_object(text or "")
    if doc is None:
        return "", [], [], ["the answer holds no JSON object"]
    problems: list[str] = []
    summary = " ".join(str(doc.get("summary") or "").split())[:500]
    edits: list[dict[str, str]] = []
    for i, e in enumerate(doc.get("edits") or [], start=1):
        if not isinstance(e, dict):
            problems.append(f"edit {i} is not an object")
            continue
        path, old, new = str(e.get("path") or "").strip(), e.get("old"), e.get("new")
        if not _path_ok(path):
            problems.append(f"edit {i}: {path!r} is not a file under {PLACES}")
        elif not isinstance(old, str) or not old.strip():
            problems.append(f"edit {i} ({path}): the old text is missing")
        elif not isinstance(new, str):
            problems.append(f"edit {i} ({path}): the new text is missing")
        elif old == new:
            problems.append(f"edit {i} ({path}): old and new are the same")
        else:
            edits.append({"path": path, "old": old, "new": new})
    files: list[dict[str, str]] = []
    for i, f in enumerate(doc.get("files") or [], start=1):
        if not isinstance(f, dict):
            problems.append(f"file {i} is not an object")
            continue
        path, content = str(f.get("path") or "").strip(), f.get("content")
        if not _path_ok(path):
            problems.append(f"file {i}: {path!r} is not a file under {PLACES}")
        elif not isinstance(content, str) or not content.strip():
            problems.append(f"file {i} ({path}): the content is missing")
        else:
            files.append({"path": path, "content": content})
    if not edits and not files:
        problems.append("the fix changes nothing")
    if len(edits) + len(files) > MAX_EDITS:
        problems.append(f"at most {MAX_EDITS} edits and files")
    size = sum(len(e["old"]) + len(e["new"]) for e in edits) + sum(len(f["content"]) for f in files)
    if size > MAX_BYTES:
        problems.append(f"the fix is larger than {MAX_BYTES} characters")
    return summary, edits, files, problems


_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def fix_from_diff(diff: str) -> tuple[list[dict[str, str]], list[dict[str, str]], list[str]]:
    """``(edits, files, problems)`` of a unified diff (``git diff`` against the live code): a hunk
    becomes one edit (its context and removed lines are the old text, its context and added lines
    the new one), a new file becomes a file of the draft. A deleted, renamed or binary file is a
    problem: a draft only edits or adds. The edits then go through :func:`check_edits` like those
    of a model's draft."""
    edits: list[dict[str, str]] = []
    files: list[dict[str, str]] = []
    problems: list[str] = []
    lines = (diff or "").replace("\r\n", "\n").split("\n")
    i, n = 0, len(lines)
    path = ""
    is_new = False
    new_lines: list[str] = []
    while i < n:
        line = lines[i]
        if line.startswith("diff --git "):
            if is_new and path:
                files.append({"path": path, "content": "\n".join(new_lines) + "\n"})
            path, is_new, new_lines = "", False, []
            m = re.match(r"diff --git a/(.+) b/(.+)$", line)
            path = m.group(2) if m else ""
            if not m or m.group(1) != m.group(2):
                problems.append(f"{line[:120]}: a renamed file is not a draft")
                path = ""
        elif line.startswith("new file mode"):
            is_new = True
        elif line.startswith(("deleted file mode", "rename from", "rename to")):
            problems.append(f"{path or line[:80]}: a deleted or renamed file is not a draft")
            path = ""
        elif line.startswith(("Binary files", "GIT binary patch")):
            problems.append(f"{path or line[:80]}: a binary file is not a draft")
            path = ""
        elif (m := _HUNK.match(line)) and path:
            old_n = int(m.group(2) if m.group(2) is not None else 1)
            new_n = int(m.group(4) if m.group(4) is not None else 1)
            old_part: list[str] = []
            new_part: list[str] = []
            i += 1
            while i < n and (old_n > 0 or new_n > 0):
                body = lines[i]
                tag, text = body[:1], body[1:]
                if tag == " " or body == "":
                    old_part.append(text)
                    new_part.append(text)
                    old_n, new_n = old_n - 1, new_n - 1
                elif tag == "-":
                    old_part.append(text)
                    old_n -= 1
                elif tag == "+":
                    new_part.append(text)
                    new_n -= 1
                i += 1
            while i < n and lines[i].startswith("\\"):  # "\ No newline at end of file"
                i += 1
            if is_new:
                new_lines.extend(new_part)
            elif not any(ln.strip() for ln in old_part):
                problems.append(f"{path}: a hunk without context lines cannot be placed (use -U3)")
            elif old_part != new_part:
                edits.append({"path": path, "old": "\n".join(old_part), "new": "\n".join(new_part)})
            continue
        i += 1
    if is_new and path:
        files.append({"path": path, "content": "\n".join(new_lines) + "\n"})
    for item in [*edits, *files]:
        if not _path_ok(item["path"]):
            problems.append(f"{item['path']!r} is not a file under {PLACES}")
    if not edits and not files and not problems:
        problems.append("the diff changes nothing")
    if len(edits) + len(files) > MAX_EDITS:
        problems.append(f"at most {MAX_EDITS} edits and files")
    return edits, files, problems


def content_hash(edits: list[dict[str, str]], files: list[dict[str, str]]) -> str:
    raw = json.dumps({"edits": edits, "files": files}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


# a draft is read, never run: two drafts with red tests and type errors read as done (2027-01-01)
NOT_RUN = (
    "_Noch nichts ausgeführt: Tests, Typprüfung und Lint laufen erst in der Werkstatt "
    "(„Übernehmen und testen“)._"
)


def render(summary: str, edits: list[dict[str, str]], files: list[dict[str, str]]) -> str:
    """The draft as the person reads it: what it does, then every change as a diff."""
    parts = [f"**Fix-Entwurf:** {summary or '(ohne Zusammenfassung)'}", NOT_RUN]
    for e in edits:
        diff = difflib.unified_diff(
            e["old"].splitlines(), e["new"].splitlines(), "vorher", "nachher", lineterm="", n=2
        )
        parts.append(f"### `{e['path']}`\n```diff\n" + "\n".join(diff) + "\n```")
    for f in files:
        lang = "python" if f["path"].endswith(".py") else "tsx"
        parts.append(f"### neu: `{f['path']}`\n```{lang}\n{f['content'].rstrip()}\n```")
    return "\n\n".join(parts)


def topic_of(number: str) -> str:
    return "issue-" + re.sub(r"[^0-9a-z]+", "-", number.lower()).strip("-")


def diff_hash(diff: str) -> str:
    """The print of the diff the person sees on the roll-out card; the click names it."""
    return hashlib.sha256((diff or "").encode()).hexdigest()


_HEADER_PATH = re.compile(
    r"(?m)^(?:diff --git a/(\S+) b/(\S+)|(?:---|\+\+\+) (?:[ab]/)?(\S+)"
    r"|(?:rename|copy) (?:from|to) (\S+))$"
)


def core_paths(diff: str) -> list[str]:
    """The paths of the security core a diff touches, from every header line (both sides of a
    ``diff --git``, ``---``/``+++``, renames and copies), so a rename out of the core counts too."""
    found: list[str] = []
    for m in _HEADER_PATH.finditer(diff or ""):
        for path in m.groups():
            if path and path != "/dev/null" and _is_core(path) and path not in found:
                found.append(path)
    return found


def _is_core(path: str) -> bool:
    if path.startswith("node/"):
        return not (path.startswith(NODE_PLAIN) or path.endswith("_test.go"))
    if path.startswith("web/src/") and path.endswith("/package.json"):
        return True  # Vite reads which file an import means from it ("browser")
    return any(
        path.startswith(c) if c.endswith("/") else path == c or _same_module(path, c)
        for c in SECURITY_CORE
    )


# what Vite tries for an import without an ending: the bare name first, then these in this order
_WEB_ENDINGS = ("", ".mjs", ".js", ".mts", ".ts", ".jsx", ".tsx", ".json")


def _same_module(path: str, core: str) -> bool:
    """Another file an import of the core module would find: a package of its name, or for the web
    the same name with another ending or none."""
    stem, dot, ending = core.rpartition(".")
    if ending == "py":
        return path.startswith(stem + "/")
    if dot + ending in (".ts", ".tsx"):
        return path.startswith(stem + "/") or path in {stem + e for e in _WEB_ENDINGS}
    return False


def overlay_patch(diff: str) -> tuple[str, list[str], list[str]]:
    """The repository diff as a patch of the hub's overlay: ``(patch, left_out, refused)``.
    Tests and docs are left out (nothing the hub reads); web/src goes to the overlay's web-src (the
    host builds the GUI from it); a change anywhere else (node/, web/package.json,
    hub/pyproject.toml …) is refused: the overlay cannot carry it. The security core
    (``core_paths``) is the rollout's own refusal."""
    sections = re.split(r"(?m)^(?=diff --git )", diff)
    kept: list[str] = []
    left_out: list[str] = []
    refused: list[str] = []
    for section in sections:
        m = re.match(r"diff --git a/(\S+) b/(\S+)$", section, re.MULTILINE)
        if not m:
            if section.startswith("diff --git "):  # a header the overlay cannot read
                refused.append(section.split("\n", 1)[0][:200])
            continue
        path = m.group(2)
        target = next(
            (path.replace(src, dst, 1) for src, dst in OVERLAY_MAP if path.startswith(src)), None
        )
        if target is None:
            (left_out if path.startswith(NOT_RUNTIME) else refused).append(path)
            continue
        src = next(s for s, _ in OVERLAY_MAP if path.startswith(s))
        dst = dict(OVERLAY_MAP)[src]
        kept.append(_moved(section, src, dst))
    return "".join(kept), left_out, refused


# the build an overlay deploy names (scripts/dev/deploy-overlay.sh): "<commit>-overlay", with
# "+fix-<n>" for every fix rolled out onto it since (deploy/fix-overlay/hub-fix-overlay.sh)
_OVERLAY_BUILD = re.compile(r"^([0-9a-f]{7,40})-overlay((?:\+[A-Za-z0-9.-]+)*)$")


def base_refusal(build: str, base: str, label: str) -> tuple[str, str] | None:
    """Why a roll-out must not be queued, before the host's script sees it (B2, D104): the fix is
    already on the overlay that runs, or it was made on another commit than the one that runs.
    ``None`` when the hub's build is no overlay build (the host's script still checks)."""
    m = _OVERLAY_BUILD.match(build.split(" ", 1)[0].strip())
    if m is None:
        return None
    commit, fixes = m.group(1), m.group(2).split("+")[1:]
    if label in fixes:
        # only a passed fix gets here, so the one that runs is another fix of the same issue
        # (the label is the issue's number), or the same change made again
        return (
            "already_live",
            f"the hub runs {build}, which already carries {label} (a fix of this issue): a further "
            "fix of the same issue goes through the maintainer's checkout",
        )
    if not base or commit[:7] != base[:7]:
        return (
            "base_changed",
            f"base changed: the hub runs {commit[:12]}, the fix was made on {base[:12] or '?'}; "
            "make it again on the code that runs",
        )
    return None


def _moved(section: str, src: str, dst: str) -> str:
    """The section with its header paths moved from ``src`` to ``dst``; changed lines stay as they
    are, even when they quote such a path (a doc string, a test path)."""
    lines = section.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if line.startswith(("@@", "Binary files")):
            break  # the hunks start: no header line follows in this section
        if line.startswith(("diff --git ", "--- ", "+++ ")):
            lines[i] = line.replace(f"a/{src}", f"a/{dst}", 1).replace(f"b/{src}", f"b/{dst}", 1)
        else:
            for head in ("rename from ", "rename to ", "copy from ", "copy to "):
                if line.startswith(head + src):
                    lines[i] = head + dst + line[len(head) + len(src) :]
    return "".join(lines)


def rollout_refusal(f: IssueFix) -> tuple[str, str] | None:
    """Why the click cannot roll this fix out, read from its own diff: it changes the security core,
    its diff is not whole, or it changes files the overlay cannot carry. ``None`` when it can (the
    code that runs is checked by :func:`base_refusal`)."""
    if work_repo.is_eval((f.tests or {}).get("repo")):
        return "measuring", "the fix belongs to a measuring case, not to the code the hub runs"
    if _touches(_draft_paths(f), "node/"):
        return "not_overlay", "the fix changes the node and goes through a pull request (D155)"
    core = core_paths(f.diff)
    if core:
        return (
            "security_core",
            "the fix changes the hub's security core and goes through the maintainer's "
            "checkout and a pull request: " + ", ".join(core[:6]),
        )
    notes = (f.tests or {}).get("notes") or []
    if notes:
        return "diff_incomplete", f"the recorded diff is not whole ({'; '.join(notes)})"
    refused = overlay_patch(f.diff)[2]
    if refused:
        return (
            "not_overlay",
            "the fix changes files the hub's overlay cannot carry: " + ", ".join(refused[:6]),
        )
    return None


def fix_view(f: IssueFix) -> dict[str, Any]:
    return {
        "id": str(f.id),
        "issue_id": str(f.issue_id),
        "summary": f.summary,
        "state": f.state,
        "edits": f.edits,
        "files": f.files,
        "branch": f.branch,
        "base_commit": f.base_commit,
        "commit": f.commit,
        "diff": f.diff,
        # the roll-out click names this print of the diff shown (like repo.push's diff_sha256)
        "diff_sha256": diff_hash(f.diff) if f.diff else None,
        # a diff into the security core is not rolled out from here (A1-01)
        # from the draft's paths too, so that the card names them before there is a diff
        "core_paths": list(
            dict.fromkeys(
                [
                    *core_paths(f.diff),
                    *(p for p in _draft_paths(f) if _is_core(p)),
                    *(p for p in _new_node_files(f) if not p.endswith("_test.go")),
                ]
            )
        ),
        # node/ never goes onto the hub's overlay: the card offers no roll-out (D155)
        "pr_only": _touches(_draft_paths(f), "node/"),
        "tests": f.tests,
        "rollout": f.rollout,
        "error": f.error,
        # the same print on drafts in a row is the same failure (the GUI says "3 times the same")
        "failure_print": failure_print.of_fix(f) if f.state == "failed" else None,
        "created_at": f.created_at.isoformat() if f.created_at else None,
        "updated_at": f.updated_at.isoformat() if f.updated_at else None,
    }


def _now() -> datetime:
    return datetime.now(UTC)


CONTEXT_LINES = 12  # lines shown on each side of the place a misquoted edit meant
# the line between the hub's tests and the web checks in the workshop image's output
# (deploy/workshop/pytest/run-tests.sh)
WEB_MARK = "=== web: lint, typecheck, tests"
KEPT_LOG = 6000  # characters of a test log that are kept, from its end
KEPT_HEADS = 2000  # ... and of the failures named above that cut
# the hub test file that makes the workshop image run only what a change of web/ alone needs, and
# the line such a run says (same script)
GUI_TESTS = "tests/test_gui_readers.py"
GUI_MARK = "=== gui-only change"
# the line after a red web gate, before the hub's checks (same script): the run goes on, because
# only the hub knows whether the draft can have caused it (#981)
WEB_GATE_FAILED = "=== web gate failed"
# the last line of the node's checks in the same output
NODE_OK = "=== node: ok"
NODE_FAILED = "=== node: failed"
_WEB_PART = re.compile(
    r"^=== web\b.*?(?=^=== (?:hub|the errors|node)\b|\Z)", re.MULTILINE | re.DOTALL
)
_NODE_PART = re.compile(r"^=== node\b.*?(?=^=== (?:hub|the errors)\b|\Z)", re.MULTILINE | re.DOTALL)
_PASSED_LINE = re.compile(r"\b\d+ passed\b")
_RED = re.compile(r"\b\d+ (?:failed|errors?)\b")


def web_only_failure(log: str) -> str | None:
    """When the hub's tests of a workshop run passed and only its web checks failed: the first
    line of the web part, else ``None``. Live 2026-11-18: 3545 hub tests passed and the run was
    red on "Cannot find module 'mermaid'": the image's web packages are older than the repo's.
    A draft that changes neither web/ nor proto/ cannot cause that failure: it is the image's. When
    the hub's summary is not in the kept output, nothing is assumed."""
    if WEB_MARK not in log:
        return None
    hub, web = log.split(WEB_MARK, 1)
    summary = [ln for ln in hub.splitlines() if _PASSED_LINE.search(ln)]
    if not summary or _RED.search(summary[-1]):
        return None
    return next((ln.strip() for ln in web.splitlines() if ln.strip()), "no output")[:300]


def kept_log(text: str) -> str:
    """The end of a test log. The web tests name a red one once, above its pictures: what the cut
    takes of those names, their assertions and the first lines a test saw stands in front
    (Tesseract run 3: of two red tests only the last kept its file and name)."""
    if len(text) <= KEPT_LOG:
        return text
    heads: list[str] = []
    seen = 0
    for line in text[:-KEPT_LOG].splitlines():
        s = line.strip()
        if s.startswith(("FAIL ", "AssertionError")):
            seen = 0
        elif s.startswith("seen| ") and seen < 4:
            seen += 1
        else:
            continue
        heads.append(s[:300])
    above = "\n".join(heads)[:KEPT_HEADS]
    if above:
        above = f"=== failures above the cut\n{above}\n=== the end of the output\n"
    return above + text[-KEPT_LOG:]


def without_web(log: str) -> str:
    """A workshop run's output without its web gate and web checks: what a draft of the hub alone
    is judged and repaired by (#981: the planner worked on type errors the draft did not cause).
    A workshop image from before #981 ends the run at its red web gate: that is then all there is
    to say, and it stays."""
    left = _WEB_PART.sub("", log)
    return left if left.strip() else log


def without_node(log: str) -> str:
    """A workshop run's output without the node's checks: they say nothing about a draft that
    changes neither ``node/`` nor ``proto/`` (:func:`node_problem`), and their lines would push the
    hub's and the web's out of what is kept."""
    left = _NODE_PART.sub("", log)
    return left if left.strip() else log


def verbatim(text: str, old: str) -> str | None:
    """The exact text of ``text`` that ``old`` quotes when it differs only in blank lines and in
    spaces at line ends, or ``None`` (no such place, or more than one). Live 2026-11-18: Qwen and
    gpt-oss wrote one blank line where the code has two, and every draft was refused for it.
    Whole lines only: the first and last quoted lines must be complete lines of the file."""
    want = [ln.rstrip() for ln in old.splitlines() if ln.strip()]
    if not want:
        return None
    lines = text.splitlines()
    found: list[tuple[int, int]] = []
    for start, line in enumerate(lines):
        if line.rstrip() != want[0]:
            continue
        k, i = 0, start
        while i < len(lines) and k < len(want):
            if not lines[i].strip():
                i += 1
                continue
            if lines[i].rstrip() != want[k]:
                break
            k, i = k + 1, i + 1
        if k == len(want):
            found.append((start, i))
    if len(found) != 1:
        return None
    start, end = found[0]
    exact = "\n".join(lines[start:end])
    return exact + "\n" if old.endswith("\n") else exact


# a string whose prefix does nothing: an f-string without a placeholder, u"…"
_IDLE_PREFIX = re.compile(r"""[fF][rR]?["'][^{]*$|[uU]["']""")


def mended(old: str, new: str) -> str:
    """``new`` with each line restored that is a line of ``old`` with one to three of its first
    non-space characters lost, when that line of ``old`` is not in ``new`` otherwise. Live
    2026-11-21 (issue 2.10): a step that deleted a function kept the comment line below it as
    ``** The nodes …`` instead of ``/** The nodes …``, and the GUI did not parse. A line changed on
    purpose does not lose its first characters only, but for a string prefix that did nothing (ruff
    F541, UP025: put back, each check of the draft took it out again with one more edit)."""
    old_lines = old.splitlines()
    new_lines = new.splitlines()
    kept = set(new_lines)
    out = []
    for line in new_lines:
        if line not in old_lines and line.strip():
            for orig in old_lines:
                body = orig.lstrip()
                indent = orig[: len(orig) - len(body)]
                lost = len(orig) - len(line)
                if (
                    orig not in kept
                    and 1 <= lost <= 3
                    and orig.endswith(line.lstrip())
                    and line.lstrip() == body[lost:]
                    and not body[:lost].isspace()
                    and not (lost == 1 and _IDLE_PREFIX.match(body))
                    and line[: len(line) - len(line.lstrip())] in (indent, "")
                ):
                    line = orig
                    break
        out.append(line)
    return "\n".join(out) + ("\n" if new.endswith("\n") else "")


def shifted(text: str, old: str, new: str) -> tuple[str, str] | None:
    """An old text that is the file's lines word for word, but every line indented by the same
    wrong amount: ``(the file's lines, new moved by the same amount)``, or ``None``. Live
    2026-11-21 (issue 2.10): the writer quoted the toggle button of ListView with 16 spaces where
    the file has 14, in both tries, and the step was refused."""
    want = [ln for ln in old.splitlines() if ln.strip()]
    if not want:
        return None
    lines = text.splitlines()
    stripped = [ln.strip() for ln in lines]
    found: list[tuple[int, int, int]] = []
    for start, line in enumerate(stripped):
        if line != want[0].strip():
            continue
        k, i, deltas = 0, start, set()
        while i < len(lines) and k < len(want):
            if not stripped[i]:
                i += 1
                continue
            if stripped[i] != want[k].strip():
                break
            deltas.add(
                (len(lines[i]) - len(lines[i].lstrip())) - (len(want[k]) - len(want[k].lstrip()))
            )
            k, i = k + 1, i + 1
        if k == len(want) and len(deltas) == 1:
            found.append((start, i, deltas.pop()))
    if len(found) != 1:
        return None
    start, end, delta = found[0]
    exact = "\n".join(lines[start:end]) + ("\n" if old.endswith("\n") else "")
    moved = "\n".join(_reindent(new.splitlines(), delta)) + ("\n" if new.endswith("\n") else "")
    return exact, moved


def _reindent(lines: list[str], shift: int) -> list[str]:
    """``lines`` moved right by ``shift`` spaces (left when negative; blank lines stay blank)."""
    out = []
    for ln in lines:
        if not ln.strip():
            out.append("")
        elif shift >= 0:
            out.append(" " * shift + ln)
        else:
            cut = min(-shift, len(ln) - len(ln.lstrip()))
            out.append(ln[cut:])
    return out


def insertion(text: str, old: str, new: str) -> tuple[str, str] | None:
    """An edit that only adds lines right before or after one line of the file, written with
    context the file does not have: ``(old, new)`` that add the same lines at that line, or
    ``None``. Live 2026-11-21 (issue 2.10, the plan the person gave): the writer of "insert two
    functions before ``const select = (id: string) => {``" put a guessed ``setTab("tree");`` above
    the anchor, twice, and the step was refused although the lines to add were right. Only the
    added lines change the file; the guessed context is left as the file has it. The added lines
    take the indentation of the line they stand at."""
    old_lines, new_lines = old.splitlines(), new.splitlines()
    stripped_text = [ln.strip() for ln in text.splitlines()]
    file_lines = text.splitlines()
    o = [ln.strip() for ln in old_lines]
    n = [ln.strip() for ln in new_lines]
    candidates = [
        line
        for line in dict.fromkeys(o)
        if line and stripped_text.count(line) == 1 and o.count(line) == 1 and n.count(line) == 1
    ]

    def fits(line: str) -> tuple[int, int]:
        # the old text's lines that stand in the file at the same distance from it, then length
        # (a guessed context line is short; the line the step is anchored at is the distinct one)
        at, oi = stripped_text.index(line), o.index(line)
        same = sum(
            1
            for k, ln in enumerate(o)
            if 0 <= at + k - oi < len(stripped_text) and stripped_text[at + k - oi] == ln
        )
        return same, len(line)

    for line in sorted(candidates, key=fits, reverse=True):
        oi, ni = o.index(line), n.index(line)
        o_pre, o_post, n_pre, n_post = o[:oi], o[oi + 1 :], n[:ni], n[ni + 1 :]
        at = file_lines[stripped_text.index(line)]
        # the writer's indentation relative to the anchor line, moved to where the file has it
        shift = (len(at) - len(at.lstrip())) - (len(new_lines[ni]) - len(new_lines[ni].lstrip()))
        if o_post == n_post and n_pre[: len(o_pre)] == o_pre and len(n_pre) > len(o_pre):
            added = _reindent(new_lines[len(o_pre) : ni], shift)
            return at, "\n".join([*added, at])
        if (
            o_pre == n_pre
            and len(n_post) > len(o_post)
            and n_post[len(n_post) - len(o_post) :] == o_post
        ):
            added = _reindent(new_lines[ni + 1 : len(new_lines) - len(o_post)], shift)
            return at, "\n".join([at, *added])
    return None


def _one_edit(path: str, before: str, now: str) -> dict[str, str]:
    """The change from ``before`` to ``now`` as one edit: the lines from the first that differs to
    the last, widened until its old text is not empty and stands once in the file."""
    a, b = before.splitlines(keepends=True), now.splitlines(keepends=True)
    head = 0
    while head < min(len(a), len(b)) and a[head] == b[head]:
        head += 1
    tail = 0
    while tail < min(len(a), len(b)) - head and a[-1 - tail] == b[-1 - tail]:
        tail += 1
    start, end_a, end_b = head, len(a) - tail, len(b) - tail
    old = "".join(a[start:end_a])
    while not old or before.count(old) != 1:  # bounded: the whole file stands once
        if start > 0:
            start -= 1
        elif end_a < len(a):
            end_a, end_b = end_a + 1, end_b + 1
        else:
            break
        old = "".join(a[start:end_a])
    return {"path": path, "old": old, "new": "".join(b[start:end_b])}


def stepwise_edits(path: str, versions: list[str]) -> list[dict[str, str]]:
    """One small edit from each version of a file to the next. A single edit from the first change
    to the last could span a file of many places, and the workshop takes 64 KB an edit."""
    return [_one_edit(path, a, b) for a, b in pairwise(versions) if a != b]


def compact_edits(
    edits: list[dict[str, str]], live: dict[str, str | None]
) -> list[dict[str, str]] | None:
    """The edits as one edit per file, from its first changed line to its last, against the live
    texts: the same files after them, in fewer edits. Live 2026-12-16 (2.58): each new run built on
    the red draft before it, its edits grew to over :data:`MAX_EDITS`, and two drafts were refused
    for their number alone. ``None`` when the edits do not fit the live code."""
    fitted, misfit, after = check_edits(edits, dict(live))
    if misfit:
        return None
    out: list[dict[str, str]] = []
    for path in dict.fromkeys(e["path"] for e in fitted):
        before, now = live.get(path), after.get(path)
        if before is None or now is None:
            return None
        if before != now:
            out.append(_one_edit(path, before, now))
    return out


async def _ruff_fixed(
    edits: list[dict[str, str]],
    new_files: list[dict[str, str]],
    done: dict[str, str],
    live: Mapping[str, str | None],
) -> list[dict[str, str]]:
    """The draft with ruff's safe fixes and its format (#983): a new file gets them in its text, an
    edited one as one more edit. ``done`` holds the files as the draft leaves them and is kept in
    step. A file whose live text ruff would change too is left alone: only the draft's own lines
    are the draft's to mend."""
    out = list(edits)
    new = {f["path"]: f for f in new_files}
    for path, text in list(done.items()):
        if path in new:
            better = await ruff_fix.fixed(path, draft_checks.tidy(path, text)[0])
            new[path]["content"] = done[path] = better
            continue
        before = live.get(path)
        better = await ruff_fix.fixed(path, text)
        if better == text or before is None or await ruff_fix.fixed(path, before) != before:
            continue
        edit = _one_edit(path, text, better)
        if (
            text.count(edit["old"]) == 1
            and not code_symbols.MASKED.search(edit["old"] + edit["new"])
            # an edit the next check would write otherwise (check_edits) is not one to keep
            and mended(edit["old"], edit["new"]) == edit["new"]
        ):
            out.append(edit)
            done[path] = better
    return out


def check_edits(
    edits: list[dict[str, str]], files: dict[str, str | None], *, first: int = 1
) -> tuple[list[dict[str, str]], list[str], dict[str, str | None]]:
    """The edits of a draft held against the files one after the other, as the workshop applies
    them: ``(edits, problems, files after the edits)``. ``files`` maps a path to its text, ``None``
    when it does not exist; a path missing from it was not read and is not checked.

    An old text must occur exactly once in the file *as the edits before it left it*, so a second
    edit may change what the first one wrote (2026-11-19: fixes in steps build on each other; held
    against the live file, every such edit was refused). An old text that misses the code only by
    blank lines or line-end spaces takes the code's own words (:func:`verbatim`). Live 2026-11-18:
    drafts quoted code the run had not read (an invented body of ``_children``) or a placeholder
    ("# ... other code ..."); that showed only on the click, after a whole cycle. Where the first
    line of a missing old text stands in the file, the real lines around it are given, so the next
    draft can copy them verbatim. ``first`` is the number of the first edit in the problems."""
    state = dict(files)
    out: list[dict[str, str]] = []
    problems: list[str] = []
    for i, edit in enumerate(edits, first):
        path, old = edit.get("path", ""), edit.get("old", "")
        if old and edit.get("new") and (fixed := mended(old, edit["new"])) != edit["new"]:
            edit = {**edit, "new": fixed}  # a kept line that lost its first characters
        text = state.get(path)
        masked = [
            part
            for part in ("old", "new")
            if code_symbols.MASKED.search(edit.get(part) or "")
            or prompt_filter.holds_hidden(edit.get(part))
        ]
        if masked:
            # the node masks secret-like lines of what it reads (repo.read); the workshop applies
            # to the real file, so a masked line never matches there, and written back it would
            # put the marker into the code (live 2026-12-11, project_runs.py:2727)
            out.append(edit)
            problems.append(
                f"edit {i} ({path}): its {' and '.join(masked)} text holds a line with a masked "
                "value («masked:…» or the like); that line is not the code: leave it out "
                "of the edit and anchor on the lines before or after it"
            )
            continue
        if text is not None and text.count(old) == 0 and (exact := verbatim(text, old)):
            edit = {**edit, "old": exact}
            old = exact
        elif (
            text is not None
            and old
            and text.count(old) == 0
            and (
                fitted := shifted(text, old, edit.get("new", ""))
                or insertion(text, old, edit.get("new", ""))
            )
            and text.count(fitted[0]) == 1
        ):
            edit = {**edit, "old": fitted[0], "new": fitted[1]}
            old = fitted[0]
        out.append(edit)
        if text is None:
            if path in state:
                problems.append(f"edit {i}: {path} does not exist in the live code")
            continue  # else not read (a new file, or the workshop was not reachable)
        n = text.count(old)
        if n == 1:
            state[path] = text.replace(old, edit.get("new", ""), 1)
            continue
        if n > 1:
            problems.append(
                f"edit {i} ({path}): the old text occurs {n} times; add lines of context so it "
                "occurs exactly once"
            )
            continue
        problem = f"edit {i} ({path}): the old text is not in the file (copy it verbatim)"
        head = next((ln.strip() for ln in old.splitlines() if ln.strip()), "")
        lines = text.splitlines()
        at = next((k for k, ln in enumerate(lines) if head and head in ln), None)
        if at is None and head:  # the first line misquoted too ("parse(txt)"): the closest one
            stripped = [ln.strip() for ln in lines]
            close = difflib.get_close_matches(head, stripped, n=1, cutoff=0.75)
            at = stripped.index(close[0]) if close else None
        if at is not None:
            lo, hi = max(at - CONTEXT_LINES, 0), min(at + CONTEXT_LINES + 1, len(lines))
            window = "\n".join(lines[lo:hi])
            problem += f"; the file has there (lines {lo + 1}-{hi}):\n```\n{window}\n```"
        problems.append(problem)
    return out, problems, state


def fit_edits(edits: list[dict[str, str]], files: dict[str, str | None]) -> list[dict[str, str]]:
    """The edits of :func:`check_edits`, an old text fitted to the code's own words."""
    return check_edits(edits, files)[0]


def edit_problems(edits: list[dict[str, str]], files: dict[str, str | None]) -> list[str]:
    """The problems of :func:`check_edits`."""
    return check_edits(edits, files)[1]


# --- the service ---------------------------------------------------------------------------------


class FixService:
    """Drafts, the workshop steps, the tests, the roll-out. One apply at a time per repository (the
    workshop has one scratch copy of each)."""

    def __init__(self, sessionmaker: Any, tools: Any, settings: Any) -> None:
        self.sessionmaker = sessionmaker
        self.tools = tools
        self.settings = settings
        self.runs: Any = None  # RunService, for the next iteration after a red test (main.py)
        self.bus: Any = None  # EventBus, to tell the inbox (main.py)
        self._locks: dict[str, asyncio.Lock] = {}
        self._line: dict[uuid.UUID, str] = {}  # clicks waiting for a workshop copy, in order
        self._old_image = False  # the workshop image does not know GUI_TESTS
        self._tasks: set[asyncio.Future[Any]] = set()
        self._following: set[uuid.UUID] = set()  # fixes whose test run is followed now
        self.waker: Any = None  # async (node_id, model) -> number of packets
        self.sleep: Any = asyncio.sleep  # replaceable in tests
        self._rebuilt = False  # Akten A8: stale passed fixes are made again once per process
        self._selftest_lock = asyncio.Lock()
        # drafts written from now on are tested without a click (D160); what waited before keeps it
        self._auto_since = datetime.now(UTC)
        self._requeueing = asyncio.Lock()
        self._suite = asyncio.Lock()  # one whole test suite at a time (see _apply)
        self._lending = asyncio.Lock()  # the browser copies the live code (see lent)
        self.films = FilmService(sessionmaker, tools)  # what a fix's animations look like (D158)

    @property
    def _lock(self) -> asyncio.Lock:
        """The scratch copy of the repository the work running now is about (work_repo.py)."""
        return self._locks.setdefault(work_repo.current(), asyncio.Lock())

    @contextlib.asynccontextmanager
    async def lent(self) -> AsyncIterator[bool]:
        """The live code in the workshop, for the hub's own reading (handbook_photos.py): ``False``
        when a draft is at work there. It is not ``_lock``: a person who clicks Apply meanwhile
        would stand in line behind it, and a self-test would be left out. Their work starts and
        waits until the copy is made (:meth:`_given_back`)."""
        if self.at_work():
            yield False
            return
        async with self._lending:
            yield True

    async def _given_back(self) -> None:
        """Wait until nobody reads the live code any more. For whoever holds ``_lock``: from then
        on :meth:`lent` says no."""
        async with self._lending:
            pass

    def at_work(self) -> bool:
        """Whether a draft is being applied or a whole test suite runs on the dev node."""
        return self._suite.locked() or any(lock.locked() for lock in self._locks.values())

    async def _repo_of(self, fix: IssueFix) -> str:
        """The repository of a fix: the one it was written for, else the one its issue names."""
        written_for = (fix.tests or {}).get("repo")
        if work_repo.is_eval(written_for):
            return str(written_for)
        async with self.sessionmaker() as db:
            return work_repo.repo_of(await db.get(ProjectNode, fix.issue_id))

    # -- the self-test scope (fix_selftest.py, D144) --

    def schedule_self_test(self, *, retry_infra: bool = False) -> None:
        """Look for a draft a scope covers, in the background: after a run wrote one, after a test
        run ended, after the person gave a scope, and when a node connects."""
        task = asyncio.ensure_future(self.self_test(retry_infra=retry_infra))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def self_test(self, *, retry_infra: bool = False) -> IssueFix | None:
        """Apply the oldest waiting draft of a run that is new (D160) or whose issue has an
        active scope (D144), one at a time like the click. A draft that does not qualify keeps
        waiting for the person's click."""
        with work_repo.working_on(LIVE_REPO):  # also after a measuring case's fix ended
            return await self._self_test(retry_infra)

    async def _self_test(self, retry_infra: bool) -> IssueFix | None:
        async with self._selftest_lock:
            if self._lock.locked():
                return None  # the end of the running apply looks again
            async with self.sessionmaker() as db:
                drafts = list(
                    await db.scalars(
                        select(IssueFix)
                        .where(IssueFix.state == "draft", IssueFix.run_id.is_not(None))
                        .order_by(IssueFix.created_at)
                    )
                )
            for fix in drafts:
                # a draft that infrastructure stopped waits for a node to connect or for a new
                # scope; taken at once again it would fail the same way, over and over
                if str(fix.error or "").startswith("infra:") and (
                    not retry_infra or int((fix.tests or {}).get("broken") or 0) > AUTO_RETRIES
                ):
                    continue
                if (fix.tests or {}).get("withdrawn"):
                    continue  # the person took the click back: only a new click starts it
                try:
                    started = await self._self_apply(fix)
                except Exception:  # one draft never stops the others
                    log.exception("fix %s: the self-test did not start", fix.id)
                    continue
                if started is not None:
                    return started
        return None

    async def _self_apply(self, fix: IssueFix) -> IssueFix | None:
        from topcoat_hub.project_store import ProjectStore

        store = ProjectStore(self.sessionmaker)
        async with self.sessionmaker() as db:
            issue = await db.get(ProjectNode, fix.issue_id)
            user = await db.get(User, fix.user_id)
        if issue is None or issue.user_id != fix.user_id or user is None or user.role != "admin":
            return None
        if await self._repo_of(fix) != LIVE_REPO:
            return None  # the scopes are about the live code
        mandate = await store.find_mandate(
            fix.user_id,
            issue.project_id,
            LIVE_REPO,
            fix_selftest.selftest_branch(issue.number),
            fix_selftest.ACTION,
        )
        if mandate is None and fix.created_at < self._auto_since:
            return None
        caller = Caller(fix.user_id, True, "gui")  # stands in for the click (D144, D160)
        # no workshop now (it cannot be woken): the draft waits, it did not fail
        try:
            node_id = await self._workshop(caller)
        except FixError:
            return None
        async with self.sessionmaker() as db:
            node = await db.get(Node, node_id)
        why = fix_selftest.refusal(list(fix.edits or []), list(fix.files or []))
        if node is None or fix_selftest.has_network(node.config):
            why = "the workshop's test runs have a network"
        if why is not None:
            log.info("fix %s: waits for the click: %s", fix.id, why)
            return None
        if self._busy(LIVE_REPO):  # since the look at the start: waking the node takes minutes
            return None
        if mandate is not None:
            await store.use_mandate(
                fix.user_id,
                mandate.id,
                what=f"applied and tested a draft of issue {issue.number}",
                payload={"fix": str(fix.id), "content_hash": fix.content_hash},
            )
        try:
            return await self.apply(caller, fix.id, wait=False)
        except FixError as exc:
            if exc.code == "busy":
                return None  # the end of that work looks again, and asks the scope again
            raise

    # -- rows --

    async def create(
        self,
        user_id: uuid.UUID,
        issue_id: uuid.UUID,
        run_id: uuid.UUID | None,
        summary: str,
        edits: list[dict[str, str]],
        files: list[dict[str, str]],
    ) -> IssueFix:
        # the lint faults a machine mends are mended here, not found by a workshop run (live
        # 2026-12-11: RUF059 in 2.46 cost three runs of seven minutes); the edits are mended in
        # verify(), which knows the live texts their old texts must match
        files = [{**f, "content": draft_checks.tidy(f["path"], f["content"])[0]} for f in files]
        row = IssueFix(
            id=uuid.uuid4(),
            user_id=user_id,
            issue_id=issue_id,
            run_id=run_id,
            summary=summary,
            edits=edits,
            files=files,
            content_hash=content_hash(edits, files),
            state="draft",
        )
        async with self.sessionmaker() as db:
            repo = work_repo.current()
            if repo == LIVE_REPO:
                repo = work_repo.repo_of(await db.get(ProjectNode, issue_id))
            if repo != LIVE_REPO:
                # from the start and for good, whatever the issue names later: a measuring case's
                # fix is applied in its own repository only and never rolled out (rollout_refusal)
                row.tests = {"repo": repo}
            # an older draft of the same issue is no longer the one to apply
            for old in await db.scalars(
                select(IssueFix).where(
                    IssueFix.user_id == user_id,
                    IssueFix.issue_id == issue_id,
                    IssueFix.state == "draft",
                )
            ):
                old.state = "discarded"
            db.add(row)
            await db.commit()
            await db.refresh(row)
        return row

    async def create_from_diff(
        self, caller: Caller, issue_id: uuid.UUID, summary: str, diff: str
    ) -> IssueFix:
        """A draft from a diff made by hand (``git diff`` against the live code). It is held
        against the live code like a model's draft and then goes the same way: the click applies
        it in the workshop, the tests run, only a passed fix is rolled out. An admin only; the
        hub still runs nothing the workshop has not tested."""
        if not caller.admin:
            raise FixError(403, "admin", "only an admin files a draft from a diff")
        async with self.sessionmaker() as db:
            issue = await db.get(ProjectNode, issue_id)
        if issue is None or issue.user_id != caller.user_id:
            raise FixError(404, "not_found", "no such issue")
        edits, files, problems = fix_from_diff(diff)
        if not problems:
            with work_repo.working_on(work_repo.repo_of(issue)):
                edits, problems = await self.verify(caller.user_id, edits, files)
        if problems:
            raise FixError(422, "bad_diff", "; ".join(problems)[:1500])
        size = sum(len(e["old"]) + len(e["new"]) for e in edits) + sum(
            len(f["content"]) for f in files
        )
        if size > MAX_BYTES:
            raise FixError(422, "bad_diff", f"the diff is larger than {MAX_BYTES} characters")
        summary = " ".join((summary or "").split())[:500] or f"Handmade fix for {issue.number}"
        return await self.create(caller.user_id, issue_id, None, summary, edits, files)

    async def of_issue(self, user_id: uuid.UUID, issue_id: uuid.UUID) -> list[IssueFix]:
        async with self.sessionmaker() as db:
            return list(
                await db.scalars(
                    select(IssueFix)
                    .where(IssueFix.user_id == user_id, IssueFix.issue_id == issue_id)
                    .order_by(IssueFix.created_at)
                )
            )

    async def _fresh_runs(self, user_id: uuid.UUID, run_ids: list[uuid.UUID]) -> set[uuid.UUID]:
        """The runs among ``run_ids`` that follow no other run: started by someone, not by the
        hub's next draft or repair (those carry ``parent_run_id``, #264)."""
        if not run_ids:
            return set()
        async with self.sessionmaker() as db:
            rows = await db.execute(
                select(AgentTask.id).where(
                    AgentTask.id.in_(run_ids),
                    AgentTask.user_id == user_id,
                    AgentTask.parent_run_id.is_(None),
                )
            )
        return {r[0] for r in rows}

    async def get(self, user_id: uuid.UUID, fix_id: uuid.UUID) -> IssueFix:
        async with self.sessionmaker() as db:
            row = await db.get(IssueFix, fix_id)
        if row is None or row.user_id != user_id:
            raise FixError(404, "not_found", "no such fix")
        return row

    async def waiting(self, user_id: uuid.UUID) -> list[IssueFix]:
        """The fixes that passed the workshop and wait for the person's roll-out click."""
        async with self.sessionmaker() as db:
            return list(
                await db.scalars(
                    select(IssueFix)
                    .where(IssueFix.user_id == user_id, IssueFix.state == "passed")
                    .order_by(IssueFix.updated_at.desc())
                )
            )

    async def live_fixes(self, user_id: uuid.UUID) -> list[IssueFix]:
        async with self.sessionmaker() as db:
            return list(
                await db.scalars(
                    select(IssueFix)
                    .where(IssueFix.user_id == user_id, IssueFix.state == "live")
                    .order_by(IssueFix.updated_at)
                )
            )

    async def _set(self, fix_id: uuid.UUID, **fields: Any) -> IssueFix:
        async with self.sessionmaker() as db:
            row = await db.get(IssueFix, fix_id)
            if row is None:
                raise FixError(404, "not_found", "no such fix")
            for k, v in fields.items():
                setattr(row, k, v)
            row.updated_at = _now()
            await db.commit()
            await db.refresh(row)
            return row

    async def _move(self, fix_id: uuid.UUID, before: str, **fields: Any) -> IssueFix | None:
        """:meth:`_set`, only while the fix is still ``before`` (``None`` otherwise): a click, its
        withdrawal and its turn may meet, and each has read the row before it writes."""
        async with self.sessionmaker() as db:
            row = await db.get(IssueFix, fix_id, with_for_update=True)
            if row is None or row.state != before:
                return None
            for k, v in fields.items():
                setattr(row, k, v)
            row.updated_at = _now()
            await db.commit()
            await db.refresh(row)
            return row

    async def answered(self, user_id: uuid.UUID, issue_id: uuid.UUID, works: bool) -> None:
        """The person said whether the fix that runs works: noted on the newest live one, so the
        issue's page asks once per roll-out. The roll-out itself already closed the issue
        (:meth:`_issue_done`), so its status cannot tell whether anybody looked."""
        live = [f for f in await self.of_issue(user_id, issue_id) if f.state == "live"]
        if live:
            answer = "works" if works else "fails"
            await self._set(live[-1].id, rollout={**(live[-1].rollout or {}), "answer": answer})

    async def discard(self, user_id: uuid.UUID, fix_id: uuid.UUID) -> IssueFix:
        row = await self.get(user_id, fix_id)
        if row.state not in ("draft", "failed", "passed", "refused", "rolled_back"):
            raise FixError(409, "busy", f"a fix that is {row.state} is not discarded")
        return await self._set(fix_id, state="discarded")

    # -- apply and test (D103) --

    async def _live_text(self, caller: Caller, node: uuid.UUID, path: str) -> str | None:
        """The whole file of the live code (repo.read gives 400 lines a call), ``None`` when the
        workshop has no such file."""
        parts: list[str] = []
        start = 1
        for _ in range(100):  # 40,000 lines at most
            args = {"repo": work_repo.current(), "path": path, "start_line": start}
            try:
                out = await self._read(caller, node, "repo.read", args)
            except FixError as first:
                if start == 1:
                    return None
                # a later part that fails leaves the file unread, never cut short: a cut text
                # parses as broken before and after the draft, so its faults counted as old and
                # the attribute check passed over it (live 2026-12-11, 2.34: self._gateway in
                # project_runs.py went through verify twice, mypy found it in the workshop)
                try:
                    out = await self._read(caller, node, "repo.read", args)
                except FixError:
                    raise FixError(
                        502, "unreadable", f"{path}:{start} could not be read ({first.message})"
                    ) from None
            text = str(out.get("text") or "")
            end = int(out.get("end_line") or start)
            if out.get("truncated"):
                # the node cuts a part at 24 KB (headBytes, workshop/caps.go), mid-line or right
                # after a newline, and adds a line of its own "[… cut after N bytes]" that its
                # end_line counts too. Only the lines before the cut are whole: the marker and the
                # cut line (empty when the cut fell on a newline) are dropped, and the next part
                # starts at the first line not read whole, counted here, not from end_line (live
                # 2026-12-11, de.json: half of line 1190 kept, then line 1191 lost)
                whole = text.split("\n")[:-2]
                if not whole:  # one line longer than a part: it can never be read whole
                    raise FixError(422, "unreadable", f"{path}:{start} is longer than a part")
                parts.append("\n".join(whole))
                start += len(whole)
                continue
            parts.append(text)
            if not out.get("more_after"):
                break
            start = end + 1
        return "\n".join(parts) + "\n"

    async def verify(
        self,
        user_id: uuid.UUID,
        edits: list[dict[str, str]],
        new_files: list[dict[str, str]] | None = None,
    ) -> tuple[list[dict[str, str]], list[str]]:
        """The problems of a draft against the live code (:func:`edit_problems`), and a "new" file
        that already exists (live 2026-11-18: a draft wrote hub/tests/test_project_runs.py anew,
        which would have dropped every test in it). Returns the edits, an old text that misses the
        code only by blank lines taken verbatim from it (:func:`fit_edits`), and the problems:
        none when it fits, or when the workshop cannot be read (the click finds out then).
        A new *test* file that exists is renamed to a free name in ``new_files`` itself (1.15)."""
        paths = {e.get("path", "") for e in edits}
        news = [f.get("path", "") for f in new_files or []]
        files = await self.read_live(user_id, sorted(paths | set(news)))
        unread = sorted(p for p in paths | set(news) if p not in files)
        live = {p: t for p, t in files.items() if p in paths}
        edits, problems, after = check_edits(edits, live)
        if not problems:
            edits, after = tidy_edits(edits, live, after)
        from topcoat_hub.fix_steps import _is_test_file, free_test_path

        async def read(more: list[str]) -> dict[str, str | None]:
            return await self.read_live(user_id, more)

        for f in new_files or []:
            path = f.get("path", "")
            if files.get(path) is not None and _is_test_file(path):
                # a test file that exists gets a free name, no refusal (1.15, live 2026-11-23:
                # three drafts were refused for it); the draft's file list is renamed in place
                free, note = await free_test_path(path, read, extend=False)
                if note:
                    f["path"] = free
                    files[path] = None
        for f in new_files or []:
            if prompt_filter.holds_hidden(f.get("content")):
                problems.append(f"file {f.get('path', '')}: {prompt_filter.NOT_THE_TEXT}")
        for path in news:
            if files.get(path) is not None:
                problems.append(
                    f"file {path} exists already: a file of the draft must be new; change an "
                    "existing file with edits, or give the test a new file name"
                )
        if not problems:  # the draft as it will stand, read without running it (draft_checks)
            from topcoat_hub import draft_checks

            edits, added, notes = draft_checks.add_missing_imports(edits, new_files or [], after)
            for f in new_files or []:
                f["content"] = added.get(f["path"], f["content"])
            if notes:
                log.info("fix check: %s", "; ".join(notes))
            done = {p: t for p, t in after.items() if p in paths and t is not None}
            done |= {p: t for p, t in added.items() if p in done}
            done |= {f["path"]: f["content"] for f in new_files or []}
            unused = draft_checks.unimported_web_files(done, {f["path"] for f in new_files or []})
            if unused and new_files is not None:
                # left out in the caller's list itself, as a renamed test file above
                new_files[:] = [f for f in new_files if f["path"] not in unused]
                done = {p: t for p, t in done.items() if p not in unused}
                log.info("fix check: new file(s) nothing imports left out: %s", ", ".join(unused))

            edits = await _ruff_fixed(edits, new_files or [], done, files)

            async def read_more(more: list[str]) -> dict[str, str | None]:
                return await self.read_live(user_id, more)

            async def search(pattern: str, path: str) -> list[str]:
                return await self.search_live(user_id, pattern, path)

            problems += await draft_checks.draft_problems(
                done,
                read_more,
                {f["path"] for f in new_files or []},
                files,
                whole=not unread,
                search=search,
            )
        log.info(
            "fix check: %d edit(s), %d of %d file(s) read%s, %d problem(s)",
            len(edits),
            len(paths | set(news)) - len(unread),
            len(paths | set(news)),
            f" (not read: {', '.join(unread)})" if unread else "",
            len(problems),
        )
        return edits, problems

    async def read_live(self, user_id: uuid.UUID, paths: list[str]) -> dict[str, str | None]:
        """The live texts of ``paths`` (``None``: no such file); a path that could not be read, or
        all of them when no workshop is there, is left out."""
        caller = Caller(user_id, True, "agent", application="dev")
        try:
            node = await self._live_node(caller)
        except Exception as exc:
            log.warning("fix check: no workshop to read from, nothing is checked (%s)", exc)
            return {}
        files: dict[str, str | None] = {}
        for path in paths:
            try:
                files[path] = await self._live_text(caller, node, path)
            except Exception as exc:
                # a file left out is not checked (check_edits): say so where it can be seen
                log.warning("fix check: %s could not be read, it is not checked (%s)", path, exc)
        return files

    async def search_live(self, user_id: uuid.UUID, pattern: str, path: str) -> list[str]:
        """The files under ``path`` of the live code with a line that matches the extended regular
        expression ``pattern`` (``repo.search``), in the order found; [] when no workshop is there
        or the search fails (a caller reads on without)."""
        caller = Caller(user_id, True, "agent", application="dev")
        args = {"repo": work_repo.current(), "query": pattern, "path": path, "regex": True}
        try:
            node = await self._live_node(caller)
            out = await self._read(caller, node, "repo.search", args)
        except Exception as exc:
            log.warning("live search %r under %s: nothing found (%s)", pattern, path, exc)
            return []
        lines = str(out.get("text") or "").splitlines() if isinstance(out, dict) else []
        return list(dict.fromkeys(ln.split(":", 1)[0] for ln in lines if ":" in ln))

    async def find_live(self, user_id: uuid.UUID, pattern: str, path: str) -> dict[str, Any] | None:
        """``repo.search`` on the live code with its lines, for the searches of an investigation;
        None when no workshop is there or the search fails (a pattern git does not take)."""
        caller = Caller(user_id, True, "agent", application="dev")
        args = {"repo": work_repo.current(), "query": pattern[:300], "regex": True}
        if path:
            args["path"] = path
        try:
            out = await self._read(caller, await self._live_node(caller), "repo.search", args)
        except Exception as exc:
            log.warning("live search %r: %s", pattern, exc)
            return None
        return out if isinstance(out, dict) else None

    async def outline_live(self, user_id: uuid.UUID, path: str) -> list[dict[str, Any]]:
        """The workshop's map of ``path`` in the live code (``repo.outline``, plan step 1.11): its
        files with their named places and lines; [] when no workshop or a node without the
        capability is there (it needs a node release, D123) or the node does not switch it on."""
        caller = Caller(user_id, True, "agent", application="dev")
        try:
            node = await self._live_node(caller)
            # #396: a dev node whose config does not switch repo.outline on (one paired before the
            # capability existed) is not asked: the call could only be refused, and every refusal
            # was an audit row (95 capability_disabled in three weeks)
            if not any(
                t.get("capability") == "repo.outline" and t.get("node_id") == str(node)
                for t in await self.tools.usable_tools(caller)
            ):
                return []
            out = await self._read(
                caller, node, "repo.outline", {"repo": work_repo.current(), "path": path}
            )
        except Exception:
            log.info("fix check: no outline of %s", path, exc_info=True)
            return []
        files = out.get("files") if isinstance(out, dict) else None
        return [f for f in files or [] if isinstance(f, dict)]

    async def program_of(self, fix: IssueFix) -> str:
        """The program whose run wrote the draft (``issue_fix`` when that is not known)."""
        if fix.run_id is None:
            return "issue_fix"
        async with self.sessionmaker() as db:
            task = await db.get(AgentTask, fix.run_id)
        name = str(((task.diagnosis or {}) if task else {}).get("program") or "")
        known = ("issue_fix", "issue_steps", "issue_plan", REPAIR_PROGRAM, HANDBOOK_PROGRAM)
        return name if name in known else "issue_fix"

    async def model_of(self, fix: IssueFix) -> str | None:
        """The model the run that wrote the draft was asked for (``model@node`` when pinned), or
        ``None``: a repair keeps it, so a measuring run measures its own model to the end."""
        if fix.run_id is None:
            return None
        async with self.sessionmaker() as db:
            task = await db.get(AgentTask, fix.run_id)
        if task is None or task.user_id != fix.user_id:
            return None
        return task.model or None

    async def last_program(self, user_id, issue_id) -> str:
        """The program of the latest fix for the issue, or 'issue_fix' if no fix exists."""
        fixes = await self.of_issue(user_id, issue_id)
        if not fixes:
            return "issue_fix"
        latest_fix = fixes[-1]
        return await self.program_of(latest_fix)

    async def refuse_draft(
        self, fix_id: uuid.UUID, why: str, tests: dict[str, Any] | None = None
    ) -> None:
        """A draft whose edits do not fit the code: failed at once, before any click. ``tests``:
        the test run of the draft it stands for (a repair round that did not fit keeps the draft
        unchanged; the next round needs the output that made it red)."""
        await self._set(
            fix_id, state="failed", error=why[:2000], **({"tests": tests} if tests else {})
        )

    async def _dev_node(self, caller: Caller) -> uuid.UUID:
        offers = [
            t
            for t in await self.tools.proposable_tools(caller)
            if t.get("capability") == "repo.edit"
        ]
        if not offers:
            raise FixError(409, "no_workshop", "no connected dev node offers the workshop")
        return uuid.UUID(str(offers[0]["node_id"]))

    async def _live_node(self, caller: Caller) -> uuid.UUID:
        """The workshop to read the live code from, woken when it sleeps and the work running now
        may wake a node (live 2026-12-17, 2.65: a fix run the person started while the dev node
        slept read nothing, so its fix check checked nothing). A timer's work does not wake it."""
        if may_wake():
            return await self._workshop(caller)
        return await self._dev_node(caller)

    async def _workshop(self, caller: Caller) -> uuid.UUID:
        """The dev node with the workshop, woken when it sleeps: a sleeping node offers no tools,
        so it is found by its config (``repo.edit``) and waited for until it offers the workshop."""
        try:
            return await self._dev_node(caller)
        except FixError as exc:
            if exc.code != "no_workshop" or self.waker is None:
                raise
        async with self.sessionmaker() as db:
            nodes = list(await db.scalars(select(Node).order_by(Node.name)))
        sent = 0
        for node in nodes:
            can_edit = "repo.edit" in (node.config or {}).get("capabilities", [])
            if can_edit and not self.tools.sessions.is_connected(node.id):
                sent += await self.waker(node.id, "workshop")
        if not sent:
            raise FixError(503, "node_asleep", "the workshop node is asleep and cannot be woken")
        for _ in range(WAKE_WAITS):
            await self.sleep(3)
            try:
                return await self._dev_node(caller)
            except FixError:
                continue
        raise FixError(503, "node_asleep", "the workshop node did not wake up")

    async def _read_call(
        self, caller: Caller, node: uuid.UUID, cap: str, data: dict[str, Any]
    ) -> Any:
        """A read of the workshop, asked again while its node reconnects: the error says "ask
        again in a moment", and a file left unread fails a whole plan (live 2026-12-31). Files and
        searches only: a test run's status has its own waiting."""
        asks = RECONNECT_ASKS if cap in ("repo.read", "repo.search") else 0
        for left in range(asks, -1, -1):
            try:
                return await self.tools.invoke(caller, node, cap, data)
            except ToolError as exc:
                if not left or exc.code != "node_offline" or "reconnecting" not in exc.message:
                    raise
            await self.sleep(RECONNECT_PAUSE)

    async def _read(self, caller: Caller, node: uuid.UUID, cap: str, data: dict[str, Any]) -> Any:
        res = await self._read_call(caller, node, cap, data)
        if not res.get("ok", True):
            err = res.get("error") or {}
            raise FixError(
                502,
                _fault_of(cap, err),
                f"{cap}: {err.get('message') if isinstance(err, dict) else err}",
            )
        return res.get("output", res)

    async def _run(
        self, caller: Caller, node: uuid.UUID, fix: IssueFix, cap: str, data: dict[str, Any]
    ) -> Any:
        if cap in WORKSHOP_EDITS:  # the edits are the confirmed set itself (D103), audited as such
            # with the run that wrote the draft: its screen-read mark goes to the branch (D131)
            res = await self.tools.execute_confirmed(
                caller, node, cap, data, fix.id, fix.content_hash, fix.run_id
            )
        else:  # a scratch step of the workshop: an admin on the GUI runs it without a click (D52)
            res = await self.tools.invoke(caller, node, cap, data)
        if not res.get("ok"):
            err = res.get("error") or {}
            message = err.get("message") if isinstance(err, dict) else str(err)
            raise FixError(502, _fault_of(cap, err), f"{cap}: {message or 'failed'}")
        return res.get("output")

    def _busy(self, repo: str) -> bool:
        """Whether a draft of ``repo`` would have to wait now. Call it inside
        ``work_repo.working_on(repo)``."""
        return self._lock.locked() or repo in self._line.values()

    async def apply(self, caller: Caller, fix_id: uuid.UUID, *, wait: bool = True) -> IssueFix:
        """The one click on the whole fix (D103). Refused for an API key and for anyone but an
        admin; the steps run in the background, the row shows where they are. ``wait``: a click
        stands in line while the workshop is busy. A self-test does not: its scope may be revoked
        or run out meanwhile, so it is asked again when the workshop is free."""
        if caller.via != "gui" or not caller.admin:
            raise FixError(403, "gui_admin", "only the signed-in admin applies a fix")
        fix = await self.get(caller.user_id, fix_id)
        if fix.state != "draft":
            raise FixError(409, "not_draft", f"this fix is {fix.state}")
        if content_hash(fix.edits, fix.files) != fix.content_hash:
            await self._set(fix.id, state="refused", error="the fix does not match its hash")
            raise FixError(409, "content_changed", "the fix does not match its hash: not applied")
        repo = await self._repo_of(fix)
        with work_repo.working_on(repo):
            state = "applying"
            tests = {k: v for k, v in (fix.tests or {}).items() if k != "withdrawn"}
            if self._busy(repo):
                if not wait:
                    raise FixError(409, "busy", "another fix has the workshop")
                state, tests = "waiting", {**tests, "queued_at": _now().isoformat()}
            moved = await self._move(
                fix.id,
                "draft",
                state=state,
                decided_by=caller.user_id,
                error=None,
                tests=tests or None,
            )
            if moved is None:
                raise FixError(409, "not_draft", "this fix is no longer a draft")
            fix = moved
            self._start(caller, fix, repo)
        return fix

    def _start(self, caller: Caller, fix: IssueFix, repo: str) -> None:
        """Apply ``fix`` in the background; a waiting one first stands in line for the workshop
        (an asyncio lock wakes its waiters first come, first served). Call inside
        ``work_repo.working_on(repo)``."""
        if fix.state == "waiting":
            self._line[fix.id] = repo
        task = asyncio.ensure_future(self._apply(caller, fix))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        # another draft may wait for the workshop this one had; one the workshop kept waiting is
        # tried again only when this one got through
        task.add_done_callback(
            lambda t: (
                None
                if t.cancelled()
                else self.schedule_self_test(retry_infra=t.exception() is None and t.result())
            )
        )

    def place(self, fix_id: uuid.UUID) -> int | None:
        """The place of a waiting click in the line of its workshop copy, from 1."""
        repo = self._line.get(fix_id)
        if repo is None:
            return None
        return [f for f, r in self._line.items() if r == repo].index(fix_id) + 1

    async def withdraw(self, user_id: uuid.UUID, fix_id: uuid.UUID) -> IssueFix:
        """Take a waiting click back: the draft waits for a new one, also under a self-test
        scope."""
        row = await self.get(user_id, fix_id)
        tests = {**(row.tests or {}), "withdrawn": True}
        taken = await self._move(fix_id, "waiting", state="draft", tests=tests)
        if taken is None:
            now = await self.get(user_id, fix_id)
            raise FixError(409, "not_waiting", f"this fix is {now.state}")
        self._line.pop(fix_id, None)
        return taken

    async def _take_turn(self, caller: Caller, waited: IssueFix) -> bool:
        """The waiting click's turn has come: what the click covered is checked again, and the fix
        is "applying" in the same transaction, so a withdrawal comes before it or is refused.
        ``False`` when the click no longer holds (withdrawn, clicked anew, too old,
        changed, no admin)."""
        clicked = (waited.tests or {}).get("queued_at")
        async with self.sessionmaker() as db:
            fix = await db.get(IssueFix, waited.id, with_for_update=True)
            if fix is None or fix.state != "waiting":
                self._line.pop(waited.id, None)
                return False
            if (fix.tests or {}).get("queued_at") != clicked:
                return False  # a newer click stands in line for it
            user = await db.get(User, caller.user_id)
            late = clicked and _now() - datetime.fromisoformat(clicked) > timedelta(
                hours=WAIT_HOURS
            )
            if content_hash(fix.edits, fix.files) != fix.content_hash:
                fix.state, fix.error = "refused", "the fix does not match its hash"
            elif user is None or user.role != "admin":
                fix.state, fix.error = "draft", "only the signed-in admin applies a fix"
            elif late:
                fix.state = "draft"
                fix.error = f"waited more than {WAIT_HOURS} hours for the workshop: click again"
            else:
                fix.state = "applying"
            fix.updated_at = _now()
            turn = fix.state == "applying"
            await db.commit()
        self._line.pop(waited.id, None)  # after the commit: _requeue goes by the row and the line
        return turn

    async def _requeue(self) -> None:
        """After a restart the clicks that waited stand in line again, in their order. One pass at
        a time: each node that connects asks for one."""
        async with self._requeueing:
            await self._requeue_waiting()

    async def _requeue_waiting(self) -> None:
        async with self.sessionmaker() as db:
            rows = list(await db.scalars(select(IssueFix).where(IssueFix.state == "waiting")))
        for row in sorted(rows, key=lambda f: str((f.tests or {}).get("queued_at") or "")):
            if row.id in self._line or row.decided_by is None:
                continue
            caller = Caller(row.decided_by, True, "gui")
            try:
                await self._dev_node(caller)  # no workshop yet: the next connect asks again
                repo = await self._repo_of(row)
                fix = await self.get(row.user_id, row.id)
            except FixError:
                continue
            # as it is now: the person may have taken it back meanwhile
            if fix.id in self._line or fix.state != "waiting":
                continue
            with work_repo.working_on(repo):
                self._start(caller, fix, repo)

    async def _apply(self, caller: Caller, fix: IssueFix) -> bool:
        """Whether the workshop judged the draft (it does not wait for the workshop)."""
        # The workshop copy is held only while the draft is applied, its quick check runs and its
        # whole suite starts (on a copy of its own). The suite is then followed without the
        # workshop: the next draft's quick check runs meanwhile (live 2026-12-12: drafts waited
        # up to 17 minutes behind another issue's seven-minute suite). One suite at a time
        # (``_suite``): the test machine's memory holds the house model and one suite.
        async with self._lock:
            if fix.state == "waiting":
                try:
                    turn = await self._take_turn(caller, fix)
                except Exception:  # the database is away: the next connect queues the click again
                    log.exception("fix %s: its turn could not be taken", fix.id)
                    self._line.pop(fix.id, None)
                    turn = False
                if not turn:
                    return False
            await self._given_back()
            started = await self._guarded(caller, fix.id, self._apply_steps(caller, fix))
        if not started:
            return (await self.get(caller.user_id, fix.id)).state != "draft"
        node, job = started
        self.schedule_self_test()  # the workshop is free for the next waiting draft
        await self._guarded(
            caller, fix.id, self._follow(caller, fix.id, node, job, holds_suite=True)
        )
        return (await self.get(caller.user_id, fix.id)).state != "draft"

    async def _guarded(self, caller: Caller, fix_id: uuid.UUID, work: Awaitable[Any]) -> Any:
        """``work``'s result; a failure is told on the fix (``None`` then)."""
        try:
            return await work
        except FixError as exc:
            if exc.code in WORKSHOP_CODES or is_infra_failure(exc.message):
                await self._infra(fix_id, exc.message)
                return None
            await self._failed(caller, fix_id, exc.message, retry=True)
        except ToolError as exc:
            msg = f"{exc.code}: {exc.message}"
            # the hub refuses a call for its input (the draft's), or because the node is away,
            # slow, or may not (the workshop's)
            if exc.code != "invalid_input" or is_infra_failure(msg):
                await self._infra(fix_id, msg)
                return None
            await self._failed(caller, fix_id, msg, retry=True)
        except Exception as exc:  # the outcome is unknown: say so, never "nothing happened"
            log.exception("fix %s: applying failed", fix_id)
            await self._failed(caller, fix_id, f"unexpected: {exc}", retry=False)
        return None

    async def tidy_workshop(self, caller: Caller, node: uuid.UUID) -> dict[str, Any]:
        """The state of the workshop copy (``repo.status``), after it was put back to the live code
        when a draft or a try was cut off in it (the node or the hub went away in the middle).
        Left there, every later draft was refused for "unsaved changes", and whoever read "the live
        code" read that draft. Nothing is lost: a draft's text is in its row. Changes that are not
        that draft's stay where they are, and so do changes on a draft's branch after its commit:
        the hub writes nothing there any more. The caller holds ``_lock``: no draft is at work."""
        repo = {"repo": work_repo.current()}
        status = await self._read(caller, node, "repo.status", repo)
        branch = str(status.get("branch") or "")
        changed = {str(c).split(" ", 1)[-1] for c in status.get("changed") or []}
        if branch.startswith(PROBE_PREFIX):
            ours = all(p.startswith("hub/tests/_probe_") for p in changed)
        else:
            async with self.sessionmaker() as db:
                left = await db.scalar(select(IssueFix).where(IssueFix.branch == branch).limit(1))
            if left is not None and not left.commit:
                changed = await self._files_of(caller, node, changed)
                ours = changed <= set(_draft_paths(left))
            else:
                ours = left is not None and not changed
        if not ours:
            return status
        log.info("fixes: the workshop was left on %s, it goes back to the live code", branch)
        back = {**repo, "topic": LIVE_TOPIC, "discard": True}
        res = await self.tools.invoke(caller, node, "repo.start", back)
        if not res.get("ok", True):
            return status  # as it was: what follows says what is wrong with it
        return await self._read(caller, node, "repo.status", repo)

    async def _files_of(self, caller: Caller, node: uuid.UUID, changed: set[str]) -> set[str]:
        """The changed files of ``repo.status``: git names a folder that is new as a whole
        ("hub/src/new/"), so its files are asked for. One that cannot be told stays as it is."""
        files: set[str] = set()
        for path in changed:
            inside: list[str] = []
            if path.endswith("/"):
                args = {"repo": work_repo.current(), "path": path.rstrip("/"), "limit": 1000}
                with contextlib.suppress(FixError, ToolError):
                    out = await self._read(caller, node, "repo.list", args)
                    inside = [] if out.get("next_after") else list(out.get("files") or [])
            files.update(inside or [path])
        return files

    async def _tidy_after_restart(self) -> None:
        """A node connected: a workshop left in the middle of a draft goes back to the live code
        now, not at the next draft, so the runs until then read the code the hub runs. Each
        repository has a scratch copy of its own, so each is looked at; a measuring case's only
        for a day (:data:`TIDY_EVAL_AGE`): it is taken away when its measurement is over."""
        repo = IssueFix.tests["repo"].astext
        async with self.sessionmaker() as db:
            newest = list(
                await db.scalars(
                    select(IssueFix)
                    .where(
                        IssueFix.branch.is_not(None),
                        IssueFix.decided_by.is_not(None),
                        or_(repo.is_(None), IssueFix.updated_at > _now() - TIDY_EVAL_AGE),
                    )
                    .ext(distinct_on(repo))
                    .order_by(repo, IssueFix.updated_at.desc())
                )
            )
        for last in newest:
            caller = Caller(last.decided_by, True, "gui")
            with work_repo.working_on(work_repo.named((last.tests or {}).get("repo"))):
                if self._lock.locked():
                    continue
                try:
                    async with self._lock:
                        await self._given_back()
                        await self.tidy_workshop(caller, await self._dev_node(caller))
                except Exception as exc:  # not there yet: the next connect looks again
                    log.info("fixes: %s was not looked at (%s)", work_repo.current(), exc)

    async def _start_quick(
        self,
        caller: Caller,
        node: uuid.UUID,
        fix: IssueFix,
        repo: dict[str, Any],
        batch: list[str],
    ) -> Any:
        """One quick run of ``batch`` (test files): all in one run, so the gate runs once (a run
        of one file is about a minute, nearly all of it lint and type check). ``None``: the node
        takes one file only (a node before ``paths``); the caller then runs them one by one."""
        args = {**repo, "paths": batch} if len(batch) > 1 else {**repo, "path": batch[0]}
        try:
            return await self._run(caller, node, fix, "repo.test_start", args)
        except (FixError, ToolError) as exc:  # the hub refuses it by the older node's schema
            if len(batch) > 1 and "paths" in exc.message:
                return None
            raise

    async def _suite_args(
        self, caller: Caller, node: uuid.UUID, fix: IssueFix, repo: dict[str, Any]
    ) -> dict[str, Any]:
        """What the whole run of ``fix`` is started with: a draft of web/ alone runs the hub tests
        that read the GUI only (live 2026-12-29: 9 of 12 minutes a round were hub tests)."""
        paths = _draft_paths(fix)
        if self._old_image or not paths or not all(p.startswith("web/") for p in paths):
            return repo
        if await self._live_text(caller, node, f"hub/{GUI_TESTS}") is None:
            return repo
        return {**repo, "path": GUI_TESTS}

    async def _apply_steps(self, caller: Caller, fix: IssueFix) -> tuple[uuid.UUID, str] | None:
        async with self.sessionmaker() as db:
            issue = await db.get(ProjectNode, fix.issue_id)
        if issue is None:
            raise FixError(404, "not_found", "the issue is gone")
        node = await self._workshop(caller)
        repo = {"repo": work_repo.current()}
        status = await self.tidy_workshop(caller, node)
        if not status.get("clean", False):
            raise FixError(
                409, "dirty", "the workshop copy has unsaved changes; nothing was applied"
            )
        base = str(status.get("head") or "")
        # one branch per draft: a second draft of the same issue starts from the live code again,
        # and the branch of the first one is not its history (live 2026-11-18: "rejected
        # (non-fast-forward)" on topcoat/issue-2-2)
        topic = next_branch(f"{topic_of(issue.number)}-{fix.id.hex[:6]}", fix.branch)
        branch = f"topcoat/{topic}"
        broken = {"broken": n} if (n := int((fix.tests or {}).get("broken") or 0)) else {}
        # no commit yet in this try: tidy_workshop tells by it whose changes it finds
        await self._set(fix.id, base_commit=base, branch=branch, commit=None)
        own, maybe = quick_tests(fix.edits, fix.files)
        existing = await self.read_live(fix.user_id, maybe) if maybe else {}
        quick = [*own, *[p for p in maybe if existing.get(p)]]
        quick = [p.removeprefix("hub/") for p in quick][:MAX_QUICK]
        await self._run(caller, node, fix, "repo.start", {**repo, "topic": topic})
        try:
            for e in fix.edits:
                await self._run(caller, node, fix, "repo.edit", {**repo, **e})
            for f in fix.files:
                await self._run(caller, node, fix, "repo.write", {**repo, **f})
            diff = await self._read(caller, node, "repo.diff", repo)
            text = str(diff.get("diff") or "")
            # the fix keeps saying which repository it is about (create)
            measured = {"repo": work_repo.current()} if work_repo.measuring() else {}
            notes = []
            if diff.get("truncated"):
                notes.append("the diff was cut")
            if diff.get("masked"):
                notes.append("the diff had masked values")
            message = f"Fix {issue.number}: {fix.summary or issue.title}"[:300]
            await self._run(caller, node, fix, "repo.commit", {**repo, "message": message})
            head = await self._read(caller, node, "repo.status", repo)
            # while the draft is in the workshop: the browser takes its copy of it (D158)
            await self._film(caller, node, fix, repo["repo"], text)
            # the draft's own tests and the tests of what it edits first, in one run, the whole
            # suite only when they are green (live 2026-12-11: nine of fifteen red drafts failed
            # in their own test, each found after the whole run)
            batches: list[list[str]] = [quick] if quick else []
            while batches:
                batch = batches.pop(0)
                started = await self._start_quick(caller, node, fix, repo, batch)
                if started is None:  # an older node: one file at a time
                    batches[:0] = [[p] for p in batch]
                    continue
                await self._set(
                    fix.id,
                    state="testing",
                    diff=text,
                    commit=str(head.get("head") or ""),
                    tests={
                        "job_id": str((started or {}).get("job_id") or ""),
                        "state": "running",
                        "phase": "quick",
                        "quick": ", ".join(batch),
                        "started_at": _now().isoformat(),
                        "notes": notes,
                        **measured,
                        **broken,
                    },
                )
                self._following.add(fix.id)  # resume() leaves it to this wait
                try:
                    ran = await self._wait_job(
                        caller, node, str((started or {}).get("job_id") or "")
                    )
                finally:
                    self._following.discard(fix.id)
                if str(ran.get("state") or "") != "passed":
                    await self._run(caller, node, fix, "repo.start", {**repo, "topic": LIVE_TOPIC})
                    await self._ended(caller, fix.id, ran)
                    return None
            # one whole suite at a time; held until _apply has followed it to its end
            await self._suite.acquire()
            try:
                suite = await self._suite_args(caller, node, fix, repo)
                started = await self._run(caller, node, fix, "repo.test_start", suite)
            except BaseException:
                self._suite.release()
                raise
            job = str((started or {}).get("job_id") or "")
        except BaseException:
            # back to the live code, the fix's branch keeps what was done
            with contextlib.suppress(Exception):
                await self._run(
                    caller, node, fix, "repo.start", {**repo, "topic": LIVE_TOPIC, "discard": True}
                )
            raise
        try:
            # the tests run on a copy: the workshop goes back to the live code at once
            await self._run(caller, node, fix, "repo.start", {**repo, "topic": LIVE_TOPIC})
            await self._set(
                fix.id,
                state="testing",
                diff=text,
                commit=str(head.get("head") or ""),
                tests={
                    "job_id": job,
                    "state": "running",
                    "started_at": _now().isoformat(),
                    # what makes the recorded diff not whole (the roll-out reads it)
                    "notes": notes,
                    **broken,
                    **measured,
                    **({"gui_only": True} if suite.get("path") == GUI_TESTS else {}),
                    **({"quick": f"{', '.join(quick)}: passed"} if quick else {}),
                },
            )
        except BaseException:
            self._suite.release()
            raise
        return node, job

    async def _film(
        self, caller: Caller, node: uuid.UUID, fix: IssueFix, repo: str, diff: str
    ) -> None:
        if SCENES_FILE not in _draft_paths(fix):
            return
        try:
            source = await self._live_text(caller, node, SCENES_FILE)  # the branch, at this point
        except Exception as exc:
            log.warning("film of fix %s: %s could not be read (%s)", fix.id, SCENES_FILE, exc)
            return
        await self.films.start(caller, node, fix, repo, changed_scenes(source or "", diff))

    async def _follow(
        self,
        caller: Caller,
        fix_id: uuid.UUID,
        node: uuid.UUID,
        job: str,
        *,
        holds_suite: bool = False,
    ) -> None:
        self._following.add(fix_id)
        try:
            try:
                red = await self._follow_run(caller, fix_id, node, job)
            finally:
                if holds_suite:
                    self._suite.release()
            if red is not None:
                # only after the suite is free: this waits for the workshop, and whoever has the
                # workshop may wait for the suite
                await self._judge_red(caller, fix_id, node, red)
        finally:
            self._following.discard(fix_id)

    async def _wait_job(
        self, caller: Caller, node: uuid.UUID, job: str, *, stop_at: str = ""
    ) -> dict[str, Any]:
        """The end of a workshop test run (``repo.test_status`` when it no longer runs). A run
        whose output shows ``stop_at`` is decided: it is stopped and counts as failed."""
        # wall-clock time, not 15 s per call: a node that answers at once would otherwise end
        # the follow after TEST_POLL_LIMIT / 15 quick calls (#606)
        started = time.monotonic()
        out: dict[str, Any] = {}
        while True:
            asked = time.monotonic()
            out = await self._read(
                caller,
                node,
                "repo.test_status",
                {"repo": work_repo.current(), "job_id": job, "wait_seconds": 15},
            )
            if not out.get("running") or time.monotonic() - started >= TEST_POLL_LIMIT:
                return out
            if stop_at and stop_at in str(out.get("log") or ""):
                with contextlib.suppress(FixError, ToolError):  # it then only runs on unread
                    await self._read(
                        caller,
                        node,
                        "repo.test_cancel",
                        {"repo": work_repo.current(), "job_id": job},
                    )
                return {**out, "running": False, "state": "failed"}
            rest = TEST_POLL_PAUSE - (time.monotonic() - asked)
            if rest > 0:
                await asyncio.sleep(rest)

    async def _ran_too_little(self, fix: IssueFix, out: dict[str, Any]) -> bool:
        """A workshop image from before the short run takes its file for a quick check and runs no
        web test: never a result. The next try runs the whole suite."""
        tests = fix.tests or {}
        if not tests.get("gui_only") or out.get("state") not in ("passed", "failed"):
            return False
        log_text = str(out.get("log") or "")
        if any(mark in log_text for mark in (GUI_MARK, WEB_MARK, WEB_GATE_FAILED)):
            return False  # the web checks ran
        self._old_image = True
        await self._infra(
            fix.id,
            "the workshop test image is older than the hub: rebuild it; until then every run is "
            "the whole suite",
            {**tests, "state": "error"},
        )
        return True

    async def _follow_run(
        self, caller: Caller, fix_id: uuid.UUID, node: uuid.UUID, job: str
    ) -> dict[str, Any] | None:
        """Follow a test run to its end and tell it on the fix. A red whole suite of a draft of the
        hub alone is returned instead: :meth:`_judge_red` looks whether the draft caused it."""
        fix = await self.get(caller.user_id, fix_id)
        stop_at = WEB_GATE_FAILED if touches_web(_draft_paths(fix)) else ""
        out = await self._wait_job(caller, node, job, stop_at=stop_at)
        fix = await self.get(caller.user_id, fix_id)
        if await self._ran_too_little(fix, out):
            return None
        if (fix.tests or {}).get("phase") == "quick" and str(out.get("state")) == "passed":
            # followed again after a restart: the quick check passed, the whole run never started
            # (the workshop went back to the live code); the draft waits for its click again
            await self._set(
                fix_id,
                state="draft",
                tests={
                    **(fix.tests or {}),
                    "state": "passed",
                    "note": (
                        "quick check passed; the hub restarted before the whole run: apply again"
                    ),
                },
            )
            return None
        if (
            out.get("state") == "failed"
            and out.get("exit_code") in (None, 1)  # pytest ran to its end with red tests
            and (fix.tests or {}).get("phase") != "quick"
            and not touches_web(_draft_paths(fix))
        ):
            return out
        await self._ended(caller, fix_id, out)
        return None

    async def _judge_red(
        self, caller: Caller, fix_id: uuid.UUID, node: uuid.UUID, out: dict[str, Any]
    ) -> None:
        """The end of a red whole suite: tests that are red without the draft too are not its
        failure (known_red.py)."""
        from topcoat_hub import known_red  # it runs tests through this module

        fix = await self.get(caller.user_id, fix_id)
        known, all_known = await known_red.without_the_draft(
            self,
            caller,
            node,
            output=without_web(str(out.get("log") or "")),
            base=str(fix.base_commit or ""),
            written=_draft_paths(fix),
            about=await self._asked_for(fix),
        )
        await self._ended(caller, fix_id, out, known_red=known, excused=all_known)

    async def _asked_for(self, fix: IssueFix) -> str:
        """What the draft was asked for: the issue and what it is a part of, what the person said
        about its results, its investigations with their plans, and the draft's own summary."""
        from topcoat_hub.project_programs import INVESTIGATE_PROGRAM

        async with self.sessionmaker() as db:
            above = fix.issue_id
            seen: set[uuid.UUID] = set()
            nodes: list[ProjectNode] = []
            while above is not None and above not in seen:
                seen.add(above)
                node = await db.get(ProjectNode, above)
                if node is None or node.user_id != fix.user_id:
                    break
                nodes.append(node)
                above = node.parent_id
            said = await db.scalars(
                select(ProjectNode.feedback).where(
                    ProjectNode.user_id == fix.user_id,
                    ProjectNode.parent_id == fix.issue_id,
                    ProjectNode.feedback.is_not(None),
                )
            )
            # the hub's own feedback quotes the red tests of a draft: nobody asked for those
            parts = [f for f in said if f and not f.startswith((FEEDBACK_FAILED, FEEDBACK_REPAIR))]
            looked = await db.scalars(
                select(AgentTask.diagnosis["report"])
                .where(
                    AgentTask.user_id == fix.user_id,
                    AgentTask.diagnosis["node"].astext == str(fix.issue_id),
                    AgentTask.diagnosis["program"].astext == INVESTIGATE_PROGRAM,
                )
                .order_by(AgentTask.created_at.desc())
                .limit(5)
            )
            for report in looked:
                parts += _texts(report)
        for node in nodes:
            parts += [node.title, node.body or "", *_texts(node.requirements)]
        return "\n".join([*parts, fix.summary or ""])

    async def _ended(
        self,
        caller: Caller,
        fix_id: uuid.UUID,
        out: dict[str, Any],
        *,
        known_red: Sequence[str] = (),
        excused: bool = False,
    ) -> None:
        """A test run of the fix ended with ``out`` (``repo.test_status``): passed or failed.
        ``known_red``: its red tests that are red on the live code too; ``excused``: there are no
        others."""
        fix = await self.get(caller.user_id, fix_id)
        state = str(out.get("state") or "unknown")
        tests = {
            **(fix.tests or {}),
            "state": state,
            "output": kept_log(str(out.get("log") or "")),
            "ended_at": _now().isoformat(),
        }
        if state in ENDED_WITHOUT_RESULT or state not in ("passed", "failed"):
            # "running": the hub stopped waiting (TEST_POLL_LIMIT)
            await self._infra(fix_id, f"the tests ended {state}", tests)
            return
        if state == "failed" and out.get("exit_code") in RUN_BROKEN:
            why = f"the test run broke off: {RUN_BROKEN[out['exit_code']]}"
            await self._infra(fix_id, why, tests)
            return
        # before any way to "passed": a red hub test known from before, or a web part that is the
        # image's fault, says nothing about the node
        node = node_problem(_draft_paths(fix), str(out.get("log") or ""))
        if node and (state == "passed" or NODE_FAILED in str(out.get("log") or "")):
            tests["state"] = "failed"
            await self._set(fix_id, tests=tests)
            await self._failed(caller, fix_id, node, retry=NODE_FAILED in tests["output"])
            return
        if state == "passed":
            await self._set(fix_id, state="passed", tests=tests)
            return
        text = str(out.get("log") or "")
        if not touches_node(_draft_paths(fix)):
            text = without_node(text)
            tests["output"] = kept_log(text)
        if not touches_web(_draft_paths(fix)):
            # a fix of the hub alone: a red web part is the image's (older packages), not the fix's
            # the node was judged above; its lines would push the hub's summary out of what is read
            web = web_only_failure(without_node(text)[-6000:])
            if web is not None and not node:
                tests["web"] = f"the web checks of the workshop failed, not part of this fix: {web}"
                await self._set(fix_id, state="passed", tests=tests)
                return
            tests["output"] = kept_log(without_web(text))
        if known_red:
            tests["known_red"] = list(known_red)
            if excused and not node:
                await self._set(fix_id, state="passed", tests=tests)
                return
        await self._set(fix_id, tests=tests)
        why = f"the tests ended {state}"
        if known_red:
            why += f" (red without this draft too, not to be repaired: {', '.join(known_red)})"
        await self._failed(caller, fix_id, why, retry=True)

    async def _failed(self, caller: Caller, fix_id: uuid.UUID, why: str, *, retry: bool) -> None:
        fix = await self._set(fix_id, state="failed", error=why[:2000])
        if retry:
            await self.next_draft(fix, why)

    async def next_draft(self, fix: IssueFix, why: str) -> None:
        """The next draft of a failed fix, with what went wrong and the last version at the place
        that failed. None when the same failure came twice in a row (failure_print.py), when a
        repair made no headway (two drafts the same, or refused for the same reason), when no model
        answered two repair rounds in a row (one such round is not counted), or when the
        issue's drafts already failed AUTO_RETRIES times in a row (a failed draft the person
        discarded ends the row): then the person decides, told by an inbox item."""
        if self.runs is None:
            return
        failed: list[IssueFix] = []
        drafts = await self.of_issue(fix.user_id, fix.issue_id)
        # as it stands now: a caller may hold the row from before it was refused, without its error,
        # and a draft that stopped half way would go to a repair as if it were whole
        fix = next((f for f in drafts if f.id == fix.id), fix)
        if await self.program_of(fix) == HANDBOOK_PROGRAM:
            # texts only, in a file the hub built: a repair would let a model write code for them
            await self._blocked(fix, why)
            return
        fresh = await self._fresh_runs(fix.user_id, [f.run_id for f in drafts if f.run_id])
        for f in reversed(drafts):
            if f.state == "failed":
                failed.append(f)
                if f.run_id in fresh:
                    # a run someone started anew (no run before it in its chain) begins the row:
                    # the drafts before it were judged then (live 2026-12-16, 2.56/2.58: a new
                    # start got no repair, "7 drafts failed in a row" counted the evening before)
                    break
            elif f.state != "discarded" or f.error or tested(f):
                # a failed draft the person discarded starts the count again: they looked at it
                # and asked for a new start (live 2026-12-11: "11 drafts failed in a row" kept a
                # fresh run on another model from getting a single repair); a draft the hub set
                # aside unapplied (a newer one came) stays transparent
                break
        if len(failed) > 1 and all(failure_print.unanswered(f) for f in failed[:2]):
            await self._blocked(fix, f"no model answered two repair rounds in a row: {why[:400]}")
            return
        # a round no model answered is no draft: it gets another round and is not counted
        failed = failure_print.judged(failed)
        prints = [failure_print.of_fix(f) for f in failed]
        same = failure_print.repeats(prints)
        # a whole red draft is repaired round by round from its code and its error, a fresh
        # context each round (the maintainer, 2026-12-11), not planned anew
        repair, tried = await self._repair_row(fix, failed)
        limit = REPAIR_SAME_FAILURE_STOP if repair else SAME_FAILURE_STOP
        if same >= limit and not (repair and failure_print.moving(failed[:same])):
            await self._blocked(fix, f"the same failure {same} times in a row: {prints[0]}")
            return
        if repair and (stuck := failure_print.no_headway(tried)):
            await self._blocked(fix, stuck)
            return
        if len(tried) > (REPAIR_ROUNDS if repair else AUTO_RETRIES):
            await self._blocked(fix, f"{len(tried)} drafts failed in a row")
            return
        if tried and repair_age(tried, _now()) > timedelta(minutes=REPAIR_MINUTES):
            await self._blocked(fix, f"no green draft after {REPAIR_MINUTES} minutes: {why[:400]}")
            return
        if repair:
            await self._start_repair(fix, why)
            return
        await self._plan_anew(fix, why)

    async def _what_failed(self, fix: IssueFix, why: str, output: str) -> str:
        """The start of the next draft's feedback: what failed, and what its film measured."""
        said = f"{FEEDBACK_FAILED}{why}." + (f"\n\nTestausgabe:\n{output}" if output else "")
        if filmed := await self.films.said(fix.user_id, fix.id):
            said += f"\n\nAnimation, measured in the workshop browser:\n{filmed}"
        return said

    async def _plan_anew(self, fix: IssueFix, why: str) -> None:
        """The next draft of a fix that never became a whole one: planned again, in steps."""
        if self.runs is None:
            return
        if await self.program_of(fix) == "issue_plan" and await self._plan_given(fix):
            # planned anew, the person's steps and test would be gone unsaid (Tesseract 3)
            await self._blocked(
                fix, f"your own plan was not carried out, not replaced: {why[:400]}"
            )
            return
        output = str((fix.tests or {}).get("output") or "")[-2500:]
        feedback = await self._what_failed(fix, why, output)
        # a fix in steps is planned again in steps, from the live code, with the draft that failed
        # beside it (the failed branch is not what the hub runs)
        stale = outdated(fix)
        spot = failure_print.spot_paths(
            [x.get("path", "") for x in [*(fix.edits or []), *(fix.files or [])]], why, output
        )
        if stale:
            feedback += (
                "\n\nDer Entwurf zitiert Code, der so nicht (mehr) im Projekt steht. Plane vom "
                "heutigen Code aus neu; baue nicht auf dem Entwurf auf."
            )
        elif fix.edits or fix.files:
            # stopped half way (a whole draft goes to a repair): the steps after the one that failed
            # were never carried out, and the planner sees only what stands
            feedback += (
                "\n\nDer Entwurf ist noch nicht vollständig: scheiterte ein Schritt, so fehlen er "
                "und alle nach ihm. Seine Edits und neuen Dateien bleiben, der neue Plan baut "
                "darauf auf: plane alles, was für die Lösung noch fehlt, und schreibe nicht neu, "
                "was schon steht. Fehlt nur der Test, genügt der Test:\n"
                + render(fix.summary, fix.edits, fix.files)[:5000]
            )
        if spot and not half_made(fix):  # a half-made draft lacks a part, what stands may stay
            feedback += (
                f"\n\nEin neuer Entwurf muss an der Fehlerstelle ({', '.join(spot)}) etwas "
                "ändern; bleibt er dort gleich, wird er abgelehnt."
            )
        try:
            from topcoat_hub.project_events import PERSON
            from topcoat_hub.project_iterations import IterationStore

            await IterationStore(self.sessionmaker, PERSON).begin(
                fix.user_id, fix.issue_id, based_on=None, feedback=feedback, keep=False
            )
            await self.runs.start_node(
                fix.user_id,
                fix.issue_id,
                iterate=True,
                program="issue_steps",
                model=await self.model_of(fix),  # a pinned run's repair stays pinned (#262)
                parent_run=fix.run_id,  # the run chain (#264)
            )
        except Exception as exc:  # the person can still start it by hand
            log.info("fix %s: the next iteration did not start (%s)", fix.id, exc)
            if half_made(fix):
                # that start follows no draft and begins from the live code: it must not be told
                # that the edits of this one stay
                with contextlib.suppress(Exception):
                    store = IterationStore(self.sessionmaker, PERSON)
                    await store.cancel(fix.user_id, fix.issue_id)

    async def _plan_given(self, fix: IssueFix) -> bool:
        """Whether the issue's newest settled plan is the person's own ("Plan vorgeben")."""
        from topcoat_hub.project_programs import INVESTIGATE_PROGRAM

        async with self.sessionmaker() as db:
            diagnosis = await db.scalar(
                select(AgentTask.diagnosis)
                .where(
                    AgentTask.user_id == fix.user_id,
                    AgentTask.diagnosis["node"].astext == str(fix.issue_id),
                    AgentTask.diagnosis["program"].astext == INVESTIGATE_PROGRAM,
                )
                .order_by(AgentTask.created_at.desc())
                .limit(1)
            )
        return bool((diagnosis or {}).get("given"))

    async def _repair_row(
        self, fix: IssueFix, failed: list[IssueFix]
    ) -> tuple[bool, list[IssueFix]]:
        """Whether the row of red drafts ``failed`` (newest first, ``fix`` among them) goes on as a
        repair, and the drafts that used up its rounds.

        A repair's rounds are the red whole drafts: the plans that never became one before it do
        not use them up (live 2026-12-12, 2.54: stopped after its first whole draft, seven refused
        plans before it). A repair round whose answer did not fit (no whole draft of its own) is a
        round of the repair too, not a new plan: the next round repairs the last whole draft again
        (live 2026-12-16, 2.58: the second round gave a file in the wrong form, the row was counted
        as plans, and it stopped after three drafts instead of five rounds)."""
        whole = [f for f in failed if repairable(f)]
        if outdated(fix):  # planned anew: only the plans before it count, not the repair's rounds
            return False, [f for f in failed if not repairable(f)]
        if repairable(fix):
            return True, whole
        if not whole or await self.program_of(fix) != REPAIR_PROGRAM:
            return False, failed
        rounds = [f for f in failed if repairable(f) or await self.program_of(f) == REPAIR_PROGRAM]
        return True, rounds

    async def _start_repair(self, fix: IssueFix, why: str) -> None:
        """The next round of the repair of ``fix``: a run of ``issue_repair`` (project_runs._repair
        gives the draft, its error and the definitions to a fresh ``fix_repair``)."""
        if self.runs is None:
            return
        try:
            from topcoat_hub.project_events import PERSON
            from topcoat_hub.project_iterations import IterationStore

            await IterationStore(self.sessionmaker, PERSON).begin(
                fix.user_id,
                fix.issue_id,
                based_on=None,
                feedback=f"{FEEDBACK_REPAIR}{why}"[:1000],
                keep=False,
            )
            await self.runs.start_node(
                fix.user_id,
                fix.issue_id,
                iterate=True,
                program=REPAIR_PROGRAM,
                model=await self.model_of(fix),  # a pinned run's repair stays pinned (#262)
                parent_run=fix.run_id,  # the run chain (#264)
            )
        except Exception as exc:  # the person can still start it by hand
            log.info("fix %s: the repair round did not start (%s)", fix.id, exc)

    async def unchanged_at_failure(
        self,
        user_id: uuid.UUID,
        issue_id: uuid.UUID,
        edits: list[dict[str, str]],
        files: list[dict[str, str]],
    ) -> str | None:
        """Why a new draft is refused at once: it writes the same as the issue's last failed
        draft (None when it changes something, or when the last draft did not fail). A plan made
        anew must change the files the failure named; a whole draft repaired may be right to
        change another one only (live 2026-12-12, 2.54: mypy named the caller, the fault was the
        missing ``async`` in the called module), and one that finishes a half-made draft keeps what
        stood in the file whose step failed. Call it before :meth:`create` (which discards
        older drafts)."""
        last = None
        for f in reversed(await self.of_issue(user_id, issue_id)):
            if f.state != "discarded":
                last = f
                break
        if last is None or last.state != "failed":
            return None
        before_edits, before_files = list(last.edits or []), list(last.files or [])
        if repairable(last) or half_made(last):
            everywhere = [x.get("path", "") for x in [*before_edits, *before_files, *edits, *files]]
            if failure_print.at_spot(edits, files, everywhere) == failure_print.at_spot(
                before_edits, before_files, everywhere
            ):
                return "the draft is the same as the failed one: it would fail the same way"
            return None
        spot = failure_print.spot_paths(
            [x.get("path", "") for x in [*before_edits, *before_files]],
            str(last.error or ""),
            str((last.tests or {}).get("output") or ""),
        )
        before = failure_print.at_spot(before_edits, before_files, spot)
        if before and failure_print.at_spot(edits, files, spot) == before:
            return (
                "the draft is the same as the failed one at the place that failed "
                f"({', '.join(spot)}): it would fail the same way"
            )
        return None

    async def _blocked(self, fix: IssueFix, why: str) -> None:
        """The automatic drafts stop: an inbox item says why and opens the issue. One per issue:
        a later stop replaces it, and it goes once the issue moved on (inbox.settle_stopped)."""
        from topcoat_hub.inbox import Candidate, InboxStore
        from topcoat_hub.project_base import APPLICATION

        log.info("fix %s: no further draft (%s)", fix.id, why)
        async with self.sessionmaker() as db:
            node = await db.get(ProjectNode, fix.issue_id)
            if node is None or node.user_id != fix.user_id:
                return
            # A sub-task of a large task gets this item too: the coordinator would replan its
            # branch first (D109), but nothing ticks it in the background yet, so without the
            # item nobody would hear of the stop.
            await InboxStore(db, fix.user_id).tell_stopped(
                Candidate(
                    kind=KIND_BLOCKED,
                    source_type="issue_fix",
                    source_ref=str(fix.id),
                    title=f"Fix blocked: {node.number} {node.title}",
                    summary=why,
                    application=APPLICATION,
                    ref={
                        "module": "page.project",
                        "props": {"project": str(node.project_id), "node": str(node.id)},
                        "project_id": str(node.project_id),
                        "node_id": str(node.id),
                    },
                )
            )
            await db.commit()
        if self.bus is not None:
            self.bus.publish("inbox", {"_user": str(fix.user_id)})

    async def resume(self) -> None:
        """After a restart: fixes whose tests were being followed are followed again. Called at
        the start and again whenever a node connects: right after a restart the dev node is not
        back yet (live 2026-12-10: a fix stayed "testing" for good after an overlay deploy)."""
        await self._tidy_after_restart()  # may take a while: the rows are read after it
        async with self.sessionmaker() as db:
            rows = list(await db.scalars(select(IssueFix).where(IssueFix.state == "testing")))
        await self._requeue()  # the clicks first, then what a scope covers
        self.schedule_self_test(retry_infra=True)  # a draft may have waited for the dev node
        for fix in rows:
            job = str((fix.tests or {}).get("job_id") or "")
            if not job or fix.decided_by is None or fix.id in self._following:
                continue
            caller = Caller(fix.decided_by, True, "gui")
            self._following.add(fix.id)  # before the await: a second resume skips it
            try:
                node = await self._dev_node(caller)
            except FixError:
                self._following.discard(fix.id)
                continue
            with work_repo.working_on(await self._repo_of(fix)):
                task = asyncio.ensure_future(self._follow(caller, fix.id, node, job))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    # -- made again after a deploy (Akten A8, 2026-12-18) --

    async def rebuild_once(self) -> int:
        """``rebuild_stale`` on the first node connect after the start; later connects do nothing
        (a deploy restarts the hub, so each build looks once)."""
        if self._rebuilt:
            return 0
        self._rebuilt = True
        return await self.rebuild_stale()

    async def rebuild_stale(self, *, delay: float = REBUILD_DELAY) -> int:
        """After a deploy the fixes that passed on an older build can no longer be rolled out
        (``base_changed``). Each is made again on the code that runs: the same edits and files as
        a new draft, applied in the workshop as the person who applied the first one. The content
        is the one that person already sent to the workshop, so no new decision is taken here; the
        roll-out stays the person's click on the new, tested diff. A copy that does not fit or goes
        red takes the usual way (the repair rounds). Waits ``delay`` seconds first, so the other
        nodes are back after the restart; the workshop is woken when it sleeps (Lu, 2026-12-18)."""
        async with self.sessionmaker() as db:
            passed = list(
                await db.scalars(
                    select(IssueFix).where(IssueFix.state == "passed").order_by(IssueFix.updated_at)
                )
            )

        # the label does not matter for "base_changed": a passed fix on the running build is no
        # candidate, and no wait is taken without one (most connects find nothing)
        def stale(f: IssueFix) -> bool:
            if work_repo.is_eval((f.tests or {}).get("repo")):
                return False  # a measuring case stands on its own old base
            refusal = base_refusal(build_info.BUILD, f.base_commit or "", "")
            return refusal is not None and refusal[0] == "base_changed"

        passed = [f for f in passed if stale(f)]
        if not passed:
            return 0
        await self.sleep(delay)
        made = 0
        for fix in passed:
            try:
                copy = await self._remake(fix)
            except Exception:  # one fix never stops the others
                log.exception("fix %s: could not be made again", fix.id)
                continue
            if copy is None:
                continue
            made += 1
            try:  # it stands in line when the workshop is busy
                await self.apply(Caller(copy.decided_by or copy.user_id, True, "gui"), copy.id)
            except FixError as exc:
                log.info("fix %s: not applied: %s", copy.id, exc)
        return made

    async def _remake(self, fix: IssueFix) -> IssueFix | None:
        """The new draft for a passed ``fix`` on an older build, or None when it is not one to make
        again: the build is current or unknown, nobody applied it, its issue is settled, or the
        issue already has a newer fix on its way."""
        # a node fix waits for its pull request, not for a roll-out: a new base changes nothing
        if fix.decided_by is None or _touches(_draft_paths(fix), "node/"):
            return None
        async with self.sessionmaker() as db:
            issue = await db.get(ProjectNode, fix.issue_id)
            user = await db.get(User, fix.decided_by)
            others = list(
                await db.scalars(
                    select(IssueFix).where(IssueFix.issue_id == fix.issue_id, IssueFix.id != fix.id)
                )
            )
        if issue is None or user is None or user.role != "admin":
            return None
        # a blocked issue waits for the person; a fix nobody took for days is no longer the one
        # (live 2026-12-18: two passed fixes of 12-10 no longer fitted the code at all)
        if issue.status in ("done", "dropped", "blocked"):
            return None
        if fix.updated_at is not None and _now() - fix.updated_at > REBUILD_MAX_AGE:
            return None
        refusal = base_refusal(build_info.BUILD, fix.base_commit or "", f"fix-{issue.number}")
        if refusal is None or refusal[0] != "base_changed":
            return None
        busy = ("draft", "applying", "testing", "queued", "waiting", "live")
        if any(o.state in busy or (o.state == "passed" and o.created_at > fix.created_at)
               for o in others):  # fmt: skip
            return None
        copy = await self.create(
            fix.user_id, fix.issue_id, fix.run_id, fix.summary, list(fix.edits or []),
            list(fix.files or []),
        )  # fmt: skip
        copy = await self._set(copy.id, decided_by=fix.decided_by)
        await self._set(
            fix.id,
            state="discarded",
            error=f"made again on {build_info.BUILD.split(' ', 1)[0]} as {copy.id}"[:2000],
        )
        log.info("fix %s: made again as %s on the running build", fix.id, copy.id)
        return copy

    # -- roll-out (D104) --

    def _spool(self) -> Path | None:
        raw = str(getattr(self.settings, "fix_spool_dir", "") or "").strip()
        if not raw:
            return None
        path = Path(raw)
        return path if path.is_dir() else None

    async def rollout(
        self, caller: Caller, fix_id: uuid.UUID, diff_sha256: str | None = None
    ) -> IssueFix:
        """The second click: a passed fix goes to the host's roll-out (D104). The click names the
        print of the diff the person saw (``diff_sha256``); a diff into the security core is
        refused here and goes through the maintainer's checkout and a pull request."""
        if caller.via != "gui" or not caller.admin:
            raise FixError(403, "gui_admin", "only the signed-in admin rolls a fix out")
        fix = await self.get(caller.user_id, fix_id)
        if fix.state != "passed":
            raise FixError(
                409, "not_passed", f"only a fix whose tests passed is rolled out ({fix.state})"
            )
        if not diff_sha256 or diff_sha256 != diff_hash(fix.diff):
            raise FixError(
                409,
                "diff_changed",
                "the click does not name the diff of this fix: reload it and look again",
            )
        why = rollout_refusal(fix)
        if why is not None:
            raise FixError(409, *why)
        patch, left_out, _ = overlay_patch(fix.diff)
        if not patch.strip():
            await self._set(
                fix.id,
                state="live",
                rollout={
                    "state": "nothing",
                    "message": "only tests or docs changed",
                    "at": _now().isoformat(),
                },
            )
            return await self.get(caller.user_id, fix_id)
        spool = self._spool()
        if spool is None:
            raise FixError(409, "no_spool", "this hub has no roll-out spool (fix_spool_dir)")
        async with self.sessionmaker() as db:
            issue = await db.get(ProjectNode, fix.issue_id)
        number = issue.number if issue is not None else "?"
        refusal = base_refusal(build_info.BUILD, fix.base_commit or "", f"fix-{number}")
        if refusal is not None:
            raise FixError(409, *refusal)
        request = spool / "request" / str(fix.id)
        manifest = {
            "id": str(fix.id),
            "label": f"fix-{number}",
            "base_commit": (fix.base_commit or "")[:12],
            "migrations": "migrations/" in patch,
            # the host builds the GUI anew from web-src (typecheck, tests, build) before the swap
            "web": "web-src/" in patch,
            "left_out": left_out,
        }

        def write() -> None:
            # the host's path unit watches request/ only (inotify on the glob's parent): a directory
            # that appears empty and gets READY a moment later is never seen. So the request is
            # written under a hidden name (the glob's `*` skips it) and appears whole by one rename.
            staging = request.parent / f".{request.name}.tmp"
            shutil.rmtree(staging, ignore_errors=True)
            staging.mkdir(parents=True)
            (staging / "fix.patch").write_text(patch, encoding="utf-8")
            (staging / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            (staging / "READY").write_text("", encoding="utf-8")  # the host acts on this file
            shutil.rmtree(request, ignore_errors=True)
            staging.rename(request)

        await asyncio.to_thread(write)
        return await self._set(
            fix.id,
            state="queued",
            rollout={"state": "queued", "label": manifest["label"], "at": _now().isoformat()},
        )

    async def sync_rollouts(self) -> int:
        """Read the host's outcomes (spool/done/<id>.json) into the fixes waiting for one."""
        spool = self._spool()
        if spool is None:
            return 0
        async with self.sessionmaker() as db:
            waiting = list(await db.scalars(select(IssueFix).where(IssueFix.state == "queued")))
        done = 0
        for fix in waiting:
            path = spool / "done" / f"{fix.id}.json"
            try:
                result = json.loads(await asyncio.to_thread(path.read_text, encoding="utf-8"))
            except (OSError, ValueError):
                continue
            outcome = str(result.get("state") or "")
            state = {"live": "live", "rolled_back": "rolled_back"}.get(outcome, "refused")
            if state == "live":
                await self._issue_done(fix)
            await self._set(
                fix.id,
                state=state,
                rollout={
                    **(fix.rollout or {}),
                    **{k: result.get(k) for k in ("state", "build", "message", "output", "at")},
                },
            )
            done += 1
        return done

    async def follow_rollouts(self) -> None:
        """The hub's own loop over :meth:`sync_rollouts`, from its start on: the host writes an
        outcome after the restart, or without one when it refuses the fix. It is the only caller:
        an outcome can close an issue, so no read of the API may take one in."""
        while True:  # the lifespan (main.py) cancels it when the hub stops
            try:
                await self.sync_rollouts()
            except Exception:
                log.exception("fixes: reading the roll-out outcomes failed")
            await asyncio.sleep(ROLLOUT_POLL_PAUSE)

    async def _issue_done(self, fix: IssueFix) -> None:
        """A fix that runs on the hub closes its issue: it no longer waits for anyone. An issue the
        person closed or dropped meanwhile stays as it is."""
        from topcoat_hub.project_errors import ProjectError
        from topcoat_hub.project_events import SYSTEM
        from topcoat_hub.project_store import ProjectStore

        store = ProjectStore(self.sessionmaker).with_actor(SYSTEM)
        try:
            await store.settle_status(
                fix.user_id, fix.issue_id, "done",
                only_from=("todo", "in_progress", "in_review", "blocked"),
            )  # fmt: skip
        except ProjectError:
            log.info("fix %s is live, its issue could not be closed", fix.id)

    async def _infra(
        self, fix_id: uuid.UUID, message: str, tests: dict[str, Any] | None = None
    ) -> None:
        """The draft waits, the workshop could not judge it. A test run that broke off is counted:
        the draft itself may be why (a test that hangs, or takes the node down with it), so a scope
        starts it again by itself only ``AUTO_RETRIES`` times (:meth:`self_test`)."""
        async with self.sessionmaker() as db:
            fix = await db.get(IssueFix, fix_id)
        before = dict((fix.tests if fix else None) or {})
        fields: dict[str, Any] = {}
        if before.get("state") == "running":
            broken = int(before.get("broken") or 0) + 1
            state = (tests or {}).get("state")
            ended = state if state and state != "running" else "lost"
            fields["tests"] = {**before, **(tests or {}), "state": ended, "broken": broken}
            if broken > AUTO_RETRIES:
                message += f"; {broken} test runs broke off: it waits for a click"
        await self._set(fix_id, state="draft", error=f"infra: {message}"[:2000], **fields)


async def sweep_interrupted(sessionmaker: Any) -> int:
    """At startup: a fix that was being applied when the hub died, or whose test run has no job to
    follow (:meth:`FixService.resume` follows the others). How far it came is unknown: it ends as
    failed and says so. It is not put back to "draft": a scope would apply it again by itself."""
    async with sessionmaker() as db:
        rows = [
            fix
            for fix in await db.scalars(
                select(IssueFix)
                .where(IssueFix.state.in_(("applying", "testing")))
                .with_for_update()
            )
            if fix.state == "applying" or not (fix.tests or {}).get("job_id")
        ]
        for fix in rows:
            fix.state, fix.error, fix.updated_at = "failed", CUT_OFF, _now()
        await db.commit()
    return len(rows)


_INFRA_PATTERNS = (
    "node offline",
    "node_asleep",
    "busy",
    "cannot connect to the docker daemon",
    "context deadline exceeded",
)


def is_infra_failure(message: str, state: str = "") -> bool:
    if state in ENDED_WITHOUT_RESULT:
        return True
    lowered = message.lower()
    return any(pat in lowered for pat in _INFRA_PATTERNS)
