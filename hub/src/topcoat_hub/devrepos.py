"""Registered repositories (E6-01 S0, D52, D76).

* **External** — it lives elsewhere (GitHub): a person adds it once (URL, token, branch, test
  template) and the assistant's GitHub tool reads it. Only reading happens here: the token is used
  for ``GET`` through :class:`GitHubReader`, never to write anything.
* **Local** (D76) — its origin lives in the workshop of a dev node, where the assistant edits and
  tests it on work branches. It is created there, or made as a local clone of an external one (its
  upstream, where it is published to). The person's own steps (create, clone, branch, take a
  branch into the default branch, publish, pull, remove) run on the node through the action
  ``workshop.manage`` (:func:`topcoat_hub.tools.manage`), only from the hub's page.

Rows are per person (D8) and every query is scoped by ``user_id``. The token is stored encrypted
(:mod:`topcoat_hub.secretbox`) and is never returned.
"""

import asyncio
import contextlib
import re
import time
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub import screen_reads
from topcoat_hub.config import Settings
from topcoat_hub.github_access import GitHubError, GitHubReader
from topcoat_hub.models import DevRepo, DevWorktree, Node, NodeInventory
from topcoat_hub.secretbox import SecretBox, SecretError
from topcoat_hub.tools import ToolError, offered

MODES = ("read", "test-branch")
KINDS = ("external", "local")
# the workshop capabilities that change the scratch worktree or run its tests: only a repository in
# mode test-branch gets them (a read-only repository can be cloned, read and searched, nothing more)
WORKTREE_CAPABILITIES = frozenset(
    {
        "repo.start",
        "repo.edit",
        "repo.write",
        "repo.apply_patch",
        "repo.reset",
        "repo.test",
        "repo.test_start",
        "repo.test_cancel",
        "repo.build_node",
        "repo.push",
    }
)
# the test commands a repository may use: a name, never free text (D52)
TEMPLATES = ("none", "make-check", "npm-test", "go-test", "pytest")
TEST_BRANCH_PREFIX = "topcoat/"

# the name is also the directory of the clone on the workshop node: a short lower-case slug
_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")
_URL = re.compile(
    r"^(?:https://github\.com/|git@github\.com:)?"
    r"(?P<owner>[A-Za-z0-9_.-]{1,100})/(?P<repo>[A-Za-z0-9_.-]{1,100}?)(?:\.git)?/?$"
)


# A local clone may take minutes. It runs in a task of the hub, so it ends well when nobody waits:
# one request waits CLONE_ANSWER_S and is then told to ask again; the node is asked in steps of
# CLONE_STEP_S. A result nobody asked for is forgotten after CLONE_KEEP_S (the saved repository
# stays, of course). The node ends a clone after 15 minutes.
CLONE_ANSWER_S = 10.0
CLONE_STEP_S = 15
CLONE_KEEP_S = 60.0
CLONE_MAX_S = 20 * 60.0
CLONE_RETRY_S = 5.0
CLONE_RETRIES = 6


class CloneRun:
    """A clone on its way, by the person and the name it gets."""

    def __init__(self, source: uuid.UUID, node: uuid.UUID, task: "asyncio.Task[DevRepo]") -> None:
        self.source = source
        self.node = node
        self.task = task
        self.ended: float | None = None
        task.add_done_callback(self._end)

    def _end(self, task: "asyncio.Task[DevRepo]") -> None:
        self.ended = time.monotonic()
        if not task.cancelled():
            task.exception()  # looked at: a failure nobody waits for is no "never retrieved"

    def saved(self) -> bool:
        return self.task.done() and not self.task.cancelled() and self.task.exception() is None

    def stale(self) -> bool:
        return self.ended is not None and time.monotonic() - self.ended > CLONE_KEEP_S


class RepoError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def parse_repo(text: str) -> str:
    """``owner/name`` from ``owner/name``, an https GitHub URL or an ssh one."""
    m = _URL.match(text.strip())
    if m is None:
        raise RepoError(422, "invalid_repo", "use owner/name or a github.com address")
    return f"{m['owner']}/{m['repo']}"


def check_fields(name: str, mode: str, template: str) -> None:
    if not _NAME.match(name):
        raise RepoError(
            422, "invalid_name", "the name must be a short slug: lower-case letters, digits, . _ -"
        )
    if mode not in MODES:
        raise RepoError(422, "invalid_mode", f"mode must be one of: {', '.join(MODES)}")
    if template not in TEMPLATES:
        raise RepoError(422, "invalid_template", f"template must be one of: {', '.join(TEMPLATES)}")


async def read_state(reader: GitHubReader) -> dict[str, Any]:
    """What the repository looks like now, from three ``GET``s."""
    info = await reader.get(f"/repos/{reader.repo}")
    if not isinstance(info, dict):
        raise GitHubError(502, "bad_answer", "GitHub answered with an unexpected shape")
    branches = await reader.branches(1)
    try:
        prs: Any = await reader.prs("open", 1)
    except GitHubError as exc:
        # reading pull requests is optional (a token without that right still clones and pushes)
        if exc.code != "forbidden_or_limit":
            raise
        prs = None
    names = [str(b.get("name", "")) for b in branches if isinstance(b, dict)]
    return {
        "default_branch": str(info.get("default_branch") or "main"),
        "private": bool(info.get("private")),
        "pushed_at": info.get("pushed_at"),
        "open_prs": len(prs) if isinstance(prs, list) else None,
        "branches": len(names),
        "test_branches": [n for n in names if n.startswith(TEST_BRANCH_PREFIX)][:20],
        "can_push": bool((info.get("permissions") or {}).get("push")),
    }


def view(row: DevRepo) -> dict[str, Any]:
    """The row as the GUI sees it; the token is never part of it."""
    return {
        "id": str(row.id),
        "kind": row.kind,
        "node_id": str(row.node_id) if row.node_id else None,
        "upstream_id": str(row.upstream_id) if row.upstream_id else None,
        "name": row.name,
        "full_name": row.full_name,
        "default_branch": row.default_branch,
        "mode": row.mode,
        "test_template": row.test_template,
        "token_set": bool(row.token_enc),
        "state": row.last_state,
        "checked_at": row.last_checked_at.isoformat() if row.last_checked_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


class DevRepoStore:
    def __init__(
        self, sessionmaker: async_sessionmaker[AsyncSession], box: SecretBox, settings: Settings
    ) -> None:
        self.sessionmaker = sessionmaker
        self.box = box
        self.settings = settings
        # the tool service (set at start): the person's steps on local repositories run through it
        self.tools: Any = None
        # local clones on their way (person, name)
        self.clones: dict[tuple[uuid.UUID, str], CloneRun] = {}

    async def remember_tokens(self) -> None:
        """Read every stored token once, so that the prompt filter knows them from the start."""
        async with self.sessionmaker() as db:
            sealed = (await db.execute(select(DevRepo.token_enc))).scalars().all()
        for one in sealed:
            if one:
                with contextlib.suppress(SecretError, OSError):
                    self.box.decrypt(one)

    def reader(self, row: DevRepo) -> GitHubReader:
        try:
            token = self.box.decrypt(row.token_enc)
        except SecretError as exc:
            raise RepoError(409, "token_unreadable", str(exc)) from exc
        return GitHubReader.for_repo(self.settings, token, row.full_name)

    async def call_spec(self, user_id: uuid.UUID, capability: str, ref: Any) -> dict[str, str]:
        """What a dev node needs to work on one repository for one call: its address, default
        branch, test template and token. The node gets it with the call only and never keeps it.
        ``ref`` is the repository as the caller named it (name, id or ``owner/name``)."""
        if not isinstance(ref, str) or not ref:
            raise ToolError(422, "repo_needed", "name the repository in `repo`")
        row = await self.workshop_row(user_id, ref)
        if row is None:
            names = ", ".join(r.name for r in await self.list(user_id)) or "none registered"
            raise ToolError(422, "unknown_repo", f"no such repository; registered: {names}")
        if row.kind == "local":
            # D76: the origin is in the workshop of its dev node; the node clones from there
            return {
                "name": row.name,
                "url": "",
                "branch": row.default_branch,
                "template": row.test_template,
                "token": "",
                "local": True,  # type: ignore[dict-item]
                "node_id": str(row.node_id) if row.node_id else "",
            }
        if capability in ("repo.commit", "repo.branches"):
            raise ToolError(
                403,
                "repo_external",
                f"{row.name} lives elsewhere: make a local clone of it to keep work there",
            )
        if capability in WORKTREE_CAPABILITIES and row.mode != "test-branch":
            raise ToolError(
                403,
                "repo_read_only",
                f"{row.name} lives elsewhere and is only read: make a local clone of it to "
                "edit and test it",
            )
        try:
            token = self.box.decrypt(row.token_enc)
        except SecretError as exc:
            raise ToolError(409, "token_unreadable", str(exc)) from exc
        return {
            "name": row.name,  # the node's directory for it
            "url": f"https://github.com/{row.full_name}.git",
            "branch": row.default_branch,
            "template": row.test_template,
            "token": token,
        }

    async def worktree_marked(
        self, user_id: uuid.UUID, node_id: uuid.UUID, name: str, branch: str | None = None
    ) -> bool:
        """Does the scratch copy of the person's repository ``name`` on this node hold code of a
        run that read the screen (D131, #477)? ``branch`` is the branch the node just said the copy
        is on; it counts instead of the one the hub remembers."""
        async with self.sessionmaker() as db:
            row = await db.get(DevWorktree, (user_id, node_id, name))
            state = row.screen_read if row is not None else None
            if state and branch:
                state = {**state, "current": branch}
            return screen_reads.worktree_marked(state)

    async def note_worktree(
        self,
        user_id: uuid.UUID,
        node_id: uuid.UUID,
        name: str,
        change: Callable[[dict[str, Any] | None], dict[str, Any] | None],
    ) -> None:
        """Change the screen-read mark of the scratch copy of the person's repository ``name`` on
        this node (``screen_reads.worktree_before`` / ``worktree_after``), the row locked
        meanwhile. The row stays when the copy is clean again, so two calls always lock the same."""
        key = {"user_id": user_id, "node_id": node_id, "name": name}
        async with self.sessionmaker() as db:
            await db.execute(insert(DevWorktree).values(key).on_conflict_do_nothing())
            row = await db.get_one(DevWorktree, tuple(key.values()), with_for_update=True)
            row.screen_read = change(row.screen_read) or None
            await db.commit()

    async def list(self, user_id: uuid.UUID) -> list[DevRepo]:
        async with self.sessionmaker() as db:
            rows = await db.scalars(
                select(DevRepo).where(DevRepo.user_id == user_id).order_by(DevRepo.name)
            )
            return list(rows)

    async def workshop_row(self, user_id: uuid.UUID, ref: str) -> DevRepo | None:
        """The repository the workshop works on for ``ref``: once an external repository has a
        local clone (D76), the clone is where its code is read, changed and pushed (the node's own
        copy of the remote may be old)."""
        row = await self.find(user_id, ref)
        if row is None or row.kind == "local":
            return row
        rows = await self.list(user_id)
        clone = (r for r in rows if r.kind == "local" and r.upstream_id == row.id)
        return next(clone, row)

    async def find(self, user_id: uuid.UUID, ref: str) -> DevRepo | None:
        """By id, name or ``owner/name`` (case does not matter, a GitHub URL or a bare repository
        name is enough when only one row fits); always one of this person's rows."""
        rows = await self.list(user_id)
        for row in rows:
            if ref in (str(row.id), row.name, row.full_name):
                return row
        wanted = ref.strip().casefold().removesuffix(".git").rstrip("/")
        wanted = wanted.removeprefix("https://github.com/").removeprefix("github.com/")
        fits = [r for r in rows if wanted in (r.name.casefold(), r.full_name.casefold())]
        if not fits:  # the repository part alone: "sloppy-topcoat" for acme/sloppy-topcoat
            fits = [r for r in rows if r.full_name.casefold().rsplit("/", 1)[-1] == wanted]
        return fits[0] if len(fits) == 1 else None

    async def add(
        self,
        user_id: uuid.UUID,
        *,
        name: str,
        repo: str,
        token: str,
        mode: str,
        template: str,
    ) -> DevRepo:
        check_fields(name, mode, template)
        full = parse_repo(repo)
        if not token.strip():
            raise RepoError(422, "token_missing", "a token is needed to read the repository")
        if await self.find(user_id, name) or self._cloning(user_id, name.strip()):
            raise RepoError(409, "name_taken", "a repository with this name exists")
        reader = GitHubReader.for_repo(self.settings, token.strip(), full)
        try:
            state = await read_state(reader)
        except GitHubError as exc:
            raise RepoError(422, exc.code, exc.message) from exc
        if mode == "test-branch" and not state["can_push"]:
            raise RepoError(
                422, "token_cannot_push", "mode test-branch needs a token that may push there"
            )
        row = DevRepo(
            user_id=user_id,
            name=name.strip(),
            full_name=full,
            default_branch=state["default_branch"],
            mode=mode,
            test_template=template,
            token_enc=self.box.encrypt(token.strip()),
            last_state=state,
            last_checked_at=datetime.now(UTC),
        )
        async with self.sessionmaker() as db:
            db.add(row)
            await db.commit()
            await db.refresh(row)
        return row

    async def update(
        self,
        user_id: uuid.UUID,
        ref: str,
        *,
        mode: str | None = None,
        template: str | None = None,
        token: str | None = None,
    ) -> DevRepo:
        """Change the mode, the test template or the token of a registered repository (the name
        and the address stay: that is another repository). A new token is read once like on
        adding; a change to ``test-branch`` needs a token that may push. A local repository has
        neither mode nor token to change, only its test template, and nobody is asked for that."""
        row = await self.find(user_id, ref)
        if row is None:
            raise RepoError(404, "not_found", "unknown repository")
        if row.kind == "local":
            if mode is not None or token is not None:
                raise RepoError(422, "local_repo", "a local repository has only a test command")
            return await self._set_template(row, template)
        new_mode = mode if mode is not None else row.mode
        new_template = template if template is not None else row.test_template
        check_fields(row.name, new_mode, new_template)
        new_token = token.strip() if token is not None else ""
        if token is not None and not new_token:
            raise RepoError(422, "token_missing", "the new token is empty")
        reader = (
            GitHubReader.for_repo(self.settings, new_token, row.full_name)
            if new_token
            else self.reader(row)
        )
        try:
            state = await read_state(reader)
        except GitHubError as exc:
            raise RepoError(422, exc.code, exc.message) from exc
        if new_mode == "test-branch" and not state["can_push"]:
            raise RepoError(
                422, "token_cannot_push", "mode test-branch needs a token that may push there"
            )
        async with self.sessionmaker() as db:
            fresh = await db.get(DevRepo, row.id)
            if fresh is None or fresh.user_id != user_id:
                raise RepoError(404, "not_found", "unknown repository")
            fresh.mode = new_mode
            fresh.test_template = new_template
            if new_token:
                fresh.token_enc = self.box.encrypt(new_token)
            fresh.default_branch = state["default_branch"]
            fresh.last_state = state
            fresh.last_checked_at = datetime.now(UTC)
            await db.commit()
            await db.refresh(fresh)
            return fresh

    async def _set_template(self, row: DevRepo, template: str | None) -> DevRepo:
        new = template if template is not None else row.test_template
        check_fields(row.name, row.mode, new)
        async with self.sessionmaker() as db:
            fresh = await db.get(DevRepo, row.id)
            if fresh is None or fresh.user_id != row.user_id:
                raise RepoError(404, "not_found", "unknown repository")
            fresh.test_template = new
            await db.commit()
            await db.refresh(fresh)
            return fresh

    async def refresh(self, user_id: uuid.UUID, ref: str) -> DevRepo:
        row = await self.find(user_id, ref)
        if row is None:
            raise RepoError(404, "not_found", "unknown repository")
        try:
            state: dict[str, Any] = await read_state(self.reader(row))
        except GitHubError as exc:
            state = {"error": exc.code, "message": exc.message}
        async with self.sessionmaker() as db:
            fresh = await db.get(DevRepo, row.id)
            if fresh is None or fresh.user_id != user_id:
                raise RepoError(404, "not_found", "unknown repository")
            fresh.last_state = state
            fresh.last_checked_at = datetime.now(UTC)
            if "default_branch" in state:
                fresh.default_branch = state["default_branch"]
            await db.commit()
            await db.refresh(fresh)
            return fresh

    async def remove(self, user_id: uuid.UUID, ref: str) -> None:
        row = await self.find(user_id, ref)
        if row is None:
            raise RepoError(404, "not_found", "unknown repository")
        async with self.sessionmaker() as db:
            fresh = await db.get(DevRepo, row.id)
            if fresh is not None and fresh.user_id == user_id:
                await db.delete(fresh)
                await db.commit()

    # --- local repositories (D76) ------------------------------------------------------------

    async def dev_nodes(self) -> Sequence[Node]:
        """The dev nodes that can hold local repositories: role dev, ``workshop.manage`` allowed."""
        async with self.sessionmaker() as db:
            rows = await db.scalars(select(Node).order_by(Node.name))
            return [
                n
                for n in rows
                if "dev" in (n.config or {}).get("roles", [])
                and "workshop.manage" in (n.config or {}).get("allowed_actions", [])
            ]

    async def pick_node(self, node_id: uuid.UUID | None) -> Node:
        nodes = await self.dev_nodes()
        if node_id is not None:
            found = next((n for n in nodes if n.id == node_id), None)
            if found is None:
                raise RepoError(422, "no_dev_node", "that node cannot hold local repositories")
            return found
        if len(nodes) == 1:
            return nodes[0]
        if not nodes:
            raise RepoError(409, "no_dev_node", "no dev node can hold local repositories")
        raise RepoError(422, "choose_node", "several dev nodes: choose one")

    async def _manage(
        self,
        caller: Any,
        node_id: uuid.UUID | None,
        capability: str,
        tool_input: dict[str, Any],
        repo: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        from topcoat_hub.tools import manage

        if self.tools is None or node_id is None:
            raise RepoError(409, "no_dev_node", "the repository's dev node is not known")
        try:
            return await manage(self.tools, caller, node_id, capability, tool_input, repo)
        except ToolError as exc:
            raise RepoError(exc.status, exc.code, exc.message) from exc

    def _remote(self, row: DevRepo) -> dict[str, Any]:
        """The address and token of an external repository for one call of the node."""
        try:
            token = self.box.decrypt(row.token_enc)
        except SecretError as exc:
            raise RepoError(409, "token_unreadable", str(exc)) from exc
        return {
            "url": f"https://github.com/{row.full_name}.git",
            "branch": row.default_branch,
            "token": token,
        }

    async def _taken(self, user_id: uuid.UUID, name: str) -> bool:
        """The exact name is used (``find`` also matches the repository part of owner/name)."""
        return any(r.name == name.strip() for r in await self.list(user_id))

    def _cloning(self, user_id: uuid.UUID, name: str) -> bool:
        """A clone on its way gets this name of the person."""
        run = self.clones.get((user_id, name))
        return run is not None and run.ended is None

    async def _local(self, user_id: uuid.UUID, ref: str) -> DevRepo:
        row = await self.find(user_id, ref)
        if row is None:
            raise RepoError(404, "not_found", "unknown repository")
        if row.kind != "local":
            raise RepoError(409, "not_local", f"{row.name} is not a local repository")
        return row

    async def _save(self, row: DevRepo) -> DevRepo:
        async with self.sessionmaker() as db:
            db.add(row)
            await db.commit()
            await db.refresh(row)
        return row

    async def create_local(
        self,
        caller: Any,
        *,
        name: str,
        node_id: uuid.UUID | None,
        branch: str,
        template: str,
        title: str = "",
        description: str = "",
    ) -> DevRepo:
        """A new repository in the workshop of a dev node, with a first commit."""
        check_fields(name, "test-branch", template)
        if await self._taken(caller.user_id, name) or self._cloning(caller.user_id, name.strip()):
            raise RepoError(409, "name_taken", "a repository with this name exists")
        node = await self.pick_node(node_id)
        out = await self._manage(
            caller,
            node.id,
            "workshop.create",
            {"repo": name, "branch": branch or "main", "title": title, "description": description},
        )
        await self.note_worktree(caller.user_id, node.id, name, screen_reads.repository_new)
        return await self._save(
            DevRepo(
                user_id=caller.user_id,
                kind="local",
                node_id=node.id,
                name=name,
                full_name="",
                default_branch=str(out.get("default_branch") or branch or "main"),
                mode="test-branch",
                test_template=template,
                token_enc="",
                last_state={"created": True, "commit": out.get("commit")},
                last_checked_at=datetime.now(UTC),
            )
        )

    async def clone_local(
        self, caller: Any, ref: str, *, name: str, node_id: uuid.UUID | None
    ) -> DevRepo | None:
        """A local clone of an external repository, for editing and testing in the workshop; the
        external one stays its upstream (where it is published to). ``None``: it is still being
        made; the same call again waits for it."""
        source = await self.find(caller.user_id, ref)
        if source is None:
            raise RepoError(404, "not_found", "unknown repository")
        if source.kind != "external":
            raise RepoError(409, "not_external", "only an external repository is cloned")
        self.clones = {k: c for k, c in self.clones.items() if not c.stale()}
        key = (caller.user_id, name)
        run = self.clones.get(key)
        if run is not None and run.ended is not None:
            # it ended while nobody waited: the answer for the same request only, and only while
            # the repository is still there
            same = run.source == source.id and node_id in (None, run.node)
            if not same or (run.saved() and not await self._taken(caller.user_id, name)):
                if self.clones.get(key) is run:  # not one a second click began while we looked
                    del self.clones[key]
                run = None
        if run is None:
            check_fields(name, "test-branch", source.test_template)
            if await self._taken(caller.user_id, name):
                raise RepoError(409, "name_taken", "a repository with this name exists")
            node = await self.pick_node(node_id)
            run = self.clones.get(key)  # a second click may have started it while we looked
            if run is None:
                if any(
                    k[1] == name and c.node == node.id and c.ended is None
                    for k, c in self.clones.items()
                ):  # somebody else's: the node has one repository of a name
                    raise RepoError(409, "name_taken", "another clone is getting this name")
                run = CloneRun(
                    source.id, node.id, asyncio.create_task(self._clone(caller, source, name, node))
                )
                self.clones[key] = run
        if run.source != source.id or node_id not in (None, run.node):
            raise RepoError(409, "name_taken", "another clone is getting this name")
        done, _ = await asyncio.wait({run.task}, timeout=CLONE_ANSWER_S)
        if not done:
            return None
        if self.clones.get(key) is run:
            del self.clones[key]
        return run.task.result()

    async def _clone(self, caller: Any, source: DevRepo, name: str, node: Node) -> DevRepo:
        out = await self._clone_on_node(caller, source, name, node.id)
        await self.note_worktree(caller.user_id, node.id, name, screen_reads.repository_new)
        # the external one may have been removed meanwhile: the clone is then a plain local one
        upstream = await self.find(caller.user_id, str(source.id))
        return await self._save(
            DevRepo(
                user_id=caller.user_id,
                kind="local",
                node_id=node.id,
                upstream_id=upstream.id if upstream is not None else None,
                name=name,
                full_name="",
                default_branch=str(out.get("default_branch") or source.default_branch),
                mode="test-branch",
                test_template=source.test_template,
                token_enc="",
                last_state={"cloned_from": source.full_name, "branches": out.get("branches")},
                last_checked_at=datetime.now(UTC),
            )
        )

    async def _clone_on_node(
        self, caller: Any, source: DevRepo, name: str, node_id: uuid.UUID
    ) -> dict[str, Any]:
        """``workshop.clone`` until it is done. A node that knows ``wait_seconds`` answers
        ``running`` with a job to ask for; an older one makes the clone within the one call."""
        body: dict[str, Any] = {"repo": name}
        async with self.sessionmaker() as db:
            inventory = await db.get(NodeInventory, node_id)
            info = offered(inventory.inventory if inventory else None).get("workshop.clone") or {}
        if "wait_seconds" in ((info.get("input_schema") or {}).get("properties") or {}):
            body["wait_seconds"] = CLONE_STEP_S
        missed = 0
        until = time.monotonic() + CLONE_MAX_S
        while True:  # ends with the node's result, after CLONE_RETRIES or at CLONE_MAX_S
            try:
                out = await self._manage(
                    caller, node_id, "workshop.clone", body, self._remote(source)
                )
            except RepoError as exc:
                # the clone goes on in the node while the connection is away for a moment
                lost = exc.code in ("node_offline", "timeout", "busy") and "job_id" in body
                if not lost or missed >= CLONE_RETRIES:
                    raise
                missed += 1
                await asyncio.sleep(CLONE_RETRY_S)
                continue
            missed = 0
            if out.get("running") is not True:
                return out
            if time.monotonic() > until:
                raise RepoError(504, "timeout", "the clone did not end in time")
            body["job_id"] = str(out.get("job_id") or "")

    async def shutdown(self) -> None:
        """Stop waiting for clones; the node makes them to the end. Asked for again within the
        hour, such a clone is taken over instead of made twice."""
        tasks = [c.task for c in self.clones.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.clones.clear()

    async def branches(self, caller: Any, ref: str) -> dict[str, Any]:
        """The branches of a local repository, as its dev node sees them (read-only).
        ``screen_read`` is the hub's own word on each: it holds work of a run that read the
        person's screen or a released folder (D131), and the question before publishing says so."""
        row = await self._local(caller.user_id, ref)
        if self.tools is None or row.node_id is None:
            raise RepoError(409, "no_dev_node", "the repository's dev node is not known")
        try:
            run = await self.tools.invoke(caller, row.node_id, "repo.branches", {"repo": row.name})
        except ToolError as exc:
            raise RepoError(exc.status, exc.code, exc.message) from exc
        if not run.get("ok"):
            err = run.get("error") or {}
            raise RepoError(502, str(err.get("code", "error")), str(err.get("message", "failed")))
        out = run.get("output")
        if not isinstance(out, dict):
            return {}
        # read after the node answered: a branch in its list was marked before
        async with self.sessionmaker() as db:
            copy = await db.get(DevWorktree, (row.user_id, row.node_id, row.name))
            state = copy.screen_read if copy is not None else None
        got = out.get("branches")
        listed = [b for b in (got if isinstance(got, list) else []) if isinstance(b, dict)]
        marked = screen_reads.listed_marked(state, listed)
        return {
            **out,
            "branches": [{**b, "screen_read": str(b.get("name") or "") in marked} for b in listed],
        }

    async def create_branch(self, caller: Any, ref: str, name: str, start: str) -> dict[str, Any]:
        row = await self._local(caller.user_id, ref)
        body: dict[str, Any] = {"repo": row.name, "name": name}
        if start:
            body["from"] = start
        out = await self._manage(caller, row.node_id, "workshop.branch", body)
        await self._carry(row, start or row.default_branch, name)
        return out

    async def merge(self, caller: Any, ref: str, branch: str, message: str) -> dict[str, Any]:
        """Take a branch into the default branch: the person's click after seeing the change."""
        row = await self._local(caller.user_id, ref)
        body: dict[str, Any] = {"repo": row.name, "branch": branch, "into": row.default_branch}
        if message:
            body["message"] = message
        out = await self._manage(caller, row.node_id, "workshop.merge", body)
        if not out.get("conflicts"):  # taken now, or the default branch had it all before
            await self._carry(row, branch, row.default_branch)
        return out

    async def _carry(self, row: DevRepo, source: str, target: str) -> None:
        """``target`` holds all of ``source`` now, its screen-read mark (D131) as well."""
        if row.node_id is None:  # cannot happen: the step ran there
            return
        await self.note_worktree(
            row.user_id,
            row.node_id,
            row.name,
            lambda st: screen_reads.branch_carried(st, source, target),
        )

    async def _upstream(self, caller: Any, row: DevRepo) -> DevRepo:
        if row.upstream_id is None:
            raise RepoError(409, "no_upstream", f"{row.name} is not connected to a remote")
        up = next((r for r in await self.list(caller.user_id) if r.id == row.upstream_id), None)
        if up is None:
            raise RepoError(409, "no_upstream", "the remote of this repository is gone")
        return up

    async def publish(self, caller: Any, ref: str, branch: str) -> dict[str, Any]:
        """Push a branch to the upstream (never forced): the person's click."""
        row = await self._local(caller.user_id, ref)
        up = await self._upstream(caller, row)
        return await self._manage(
            caller,
            row.node_id,
            "workshop.publish",
            {"repo": row.name, "branch": branch},
            self._remote(up),
        )

    async def pull(self, caller: Any, ref: str, branch: str) -> dict[str, Any]:
        """Bring a branch up to date with the upstream (fast-forward only)."""
        row = await self._local(caller.user_id, ref)
        up = await self._upstream(caller, row)
        return await self._manage(
            caller,
            row.node_id,
            "workshop.pull",
            {"repo": row.name, "branch": branch or row.default_branch},
            self._remote(up),
        )

    async def connect(self, caller: Any, ref: str, upstream: str | None) -> DevRepo:
        """Connect a local repository to an external one (its remote), or cut it off (None)."""
        row = await self._local(caller.user_id, ref)
        up_id: uuid.UUID | None = None
        if upstream:
            up = await self.find(caller.user_id, upstream)
            if up is None or up.kind != "external":
                raise RepoError(422, "not_external", "connect it to an external repository")
            up_id = up.id
        async with self.sessionmaker() as db:
            fresh = await db.get(DevRepo, row.id)
            if fresh is None or fresh.user_id != caller.user_id:
                raise RepoError(404, "not_found", "unknown repository")
            fresh.upstream_id = up_id
            await db.commit()
            await db.refresh(fresh)
            return fresh

    async def remove_local(self, caller: Any, ref: str) -> None:
        """Delete a local repository in its workshop and here (it cannot be undone). The mark of its
        scratch copy stays (``DevWorktree``): the node answers ``removed`` also when files of the
        copy could not be deleted. The first ``repo.start`` of a new repository clears it."""
        row = await self._local(caller.user_id, ref)
        await self._manage(
            caller, row.node_id, "workshop.remove", {"repo": row.name, "confirm": True}
        )
        await self.remove(caller.user_id, row.name)
