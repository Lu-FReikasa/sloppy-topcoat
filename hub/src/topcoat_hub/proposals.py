"""Proposals: the changes the agent may suggest and the user may confirm (E3-01b, D15, D43).

The agent never changes anything. After its diagnosis it may attach up to a few *proposals*: the
exact action (node, capability, input), the reason (evidence it saw), what it does, who notices and
the way back. The hub checks each one mechanically — the capability must be one the task's user may
run, the input must fit its schema, the evidence must be live and must mention what the input
names — then stores it, immutable (``content_hash``), with an expiry.

Execution is a different door: :meth:`ProposalService.execute` is called only from the signed-in
user's click (the REST route refuses API keys), runs ONE proposal once, re-checks owner, state,
expiry and hash, claims the row atomically (a second click finds it ``running``), sends the one
action to the node (which checks again) and records the outcome. There is no blanket approval, no
"remember my answer", and nothing that reads a proposal's text can confirm it.

Every statement filters by ``user_id`` (D20): another user's proposal is "not found".
"""

import asyncio
import hashlib
import json
import logging
import re
import uuid
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import jsonschema
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub import (
    desktop_guide,
    extensions,
    folder_releases,
    kb_proposals,
    memory_filter,
    node_actions,
    place_proposals,
    prompt_filter,
    restart_target,
    screen_reads,
    sheet_proposals,
    sheet_scope,
    sort_tools,
    work_repo,
)
from topcoat_hub.agent_store import AgentStore
from topcoat_hub.agent_workshop import CHANGES as WORKSHOP_EDITS
from topcoat_hub.config import Settings
from topcoat_hub.devrepos import DevRepoStore
from topcoat_hub.live import ActionTimeout, NodeOffline, NodeReadOnly
from topcoat_hub.models import AgentEvidence, AgentProposal, Node, ProjectMandate, User
from topcoat_hub.project_events import SYSTEM
from topcoat_hub.project_mandates import active as mandate_active
from topcoat_hub.project_store import ProjectError, ProjectStore
from topcoat_hub.tools import Caller, ToolError, ToolService, granted

if TYPE_CHECKING:
    from topcoat_hub.model_downloads import DownloadsService

log = logging.getLogger(__name__)

Publish = Callable[[str, dict[str, Any]], None]

MAX_TEXT = 600
# What a proposal's input may name is shown to the agent by a tool that lists or describes things
# (structure), never by one that returns text somebody else wrote (logs, pages, notes, files): a
# line in a log that says "restart prod-db" must not be able to put prod-db into a proposal.
STRUCTURAL = (
    frozenset(
        {"docker.ps", "docker.inspect", "service.status", "service.failed", "compose.projects"}
    )
    | sort_tools.READS
)
FINAL = ("executed", "failed", "refused", "expired")
# A card that changes something inside the hub waits until the person decides (Lu, 2026-12-22; live
# every sheet card had expired after 30 minutes, unseen). The click still checks the version the
# change was made on. An action on a machine keeps ``proposal_ttl_seconds``.
HUB_KINDS = (kb_proposals.KB_CHANGE, sheet_proposals.SHEET_EDIT, sheet_scope.SHEET_SCOPE)
STAYS_OPEN = timedelta(days=3650)
# the cards without a deadline: those, and the "open this place" card (D139 item 4), whose click
# reaches no machine either; it names a node, so it is none of HUB_KINDS
LASTING_KINDS = (*HUB_KINDS, place_proposals.OPEN_PLACE)
# the result of a card whose action a restart of the hub cut off
CUT_OFF: dict[str, Any] = {
    "ok": False,
    "error": {
        "code": "unknown",
        "message": "the hub restarted while this was running: the outcome is unknown, please check",
    },
}

# What grounds a file edit of the workshop's scratch copy (D99). The structure rule above is for
# actions on machines; an edit names a file and carries text of the model's own, so its ground is a
# read of that file (or a look at the repository, for a new file) in this run. The person sees the
# change as a diff before the click, and the node checks it again when it runs.
WORKSHOP_READS = frozenset({"repo.read"})
WORKSHOP_LOOKS = frozenset({"repo.list", "repo.status", "repo.read", "repo.diff"})
PREVIEW_CHARS = 20_000
# A guide (D131, #318): the steps the person does themselves, framed on their screen. What it
# points at must be a program a desktop read of this run showed on that node (or one the plan
# opens itself); the element names are the agent's reading of that tree and change nothing.
GUIDE = "desktop.guide"
DESKTOP_READS = frozenset({"desktop.windows", "desktop.tree", "desktop.focus"})
# The hub follows a started guide for the card: one status read a second (quiet: no audit row per
# read), for at most the helper's own limit plus a margin.
GUIDE_POLL_SECONDS = 1.0
GUIDE_FOLLOW_SECONDS = 16 * 60
GUIDE_MISSES = 5
GUIDE_EVENTS = 200
PREVIEW_WRITE_LINES = 80
# the node's check before a folder release card (D137): no answer in time is no refusal
CHECK_WAIT_SECONDS = 15.0


def _norm_path(value: Any) -> str:
    return str(value or "").strip().replace("\\", "/").removeprefix("./").lstrip("/")


def workshop_ground(
    cap: str, tool_input: dict[str, Any], live: list[str], evidence: dict[str, AgentEvidence]
) -> str | None:
    """``None`` when the cited live evidence grounds the file change, else why it does not."""
    repo = tool_input.get("repo")
    if not isinstance(repo, str) or not repo:
        return "it names no repository"
    sources = [(evidence[r].source or {}) for r in live]

    def seen(capabilities: frozenset[str], path: str | None = None) -> bool:
        for src in sources:
            inp = src.get("input") if isinstance(src.get("input"), dict) else {}
            if src.get("capability") not in capabilities or inp.get("repo") != repo:
                continue
            if path is None or _norm_path(inp.get("path")) == path:
                return True
        return False

    if cap == "repo.apply_patch":
        return None if seen(WORKSHOP_LOOKS) else f"no cited result looked at {repo}"
    path = _norm_path(tool_input.get("path"))
    if not path:
        return "it names no file"
    if seen(WORKSHOP_READS, path):
        return None
    if cap == "repo.write" and seen(WORKSHOP_LOOKS):
        return None  # a new file: the repository was looked at
    return f"no cited result is a read of {path}"


def workshop_preview(cap: str, tool_input: dict[str, Any]) -> str:
    """The change as the person reviews it before the click: what goes, what comes."""
    path = _norm_path(tool_input.get("path"))
    if cap == "repo.edit":
        old, new = str(tool_input.get("old", "")), str(tool_input.get("new", ""))
        lines = [f"--- {path}", f"+++ {path}"]
        lines += [f"-{x}" for x in old.splitlines()] + [f"+{x}" for x in new.splitlines()]
        text = "\n".join(lines)
    elif cap == "repo.write":
        body = str(tool_input.get("content", "")).splitlines()
        more = len(body) - PREVIEW_WRITE_LINES
        text = "\n".join(
            [f"+++ {path} (the whole file is replaced, or created; {len(body)} lines)"]
            + [f"+{x}" for x in body[:PREVIEW_WRITE_LINES]]
            + ([f"... {more} more lines"] if more > 0 else [])
        )
    else:
        text = str(tool_input.get("patch", ""))
    return text[:PREVIEW_CHARS]


# What a button's proposal says, per capability and language. The person is asked to confirm the
# exact action, so the four sentences are fixed text with only the names filled in.
_MANUAL: dict[str, dict[str, dict[str, str]]] = {
    "docker.restart": {
        "en": {
            "reason": "You asked for this restart in the inventory.",
            "effect": "Container {container} is stopped (it gets up to {timeout} s to stop "
            "cleanly) and started again. Its service is unreachable meanwhile.",
            "who_notices": "Everyone who uses {container}: connections to it are cut for a few "
            "seconds.",
            "way_back": "Nothing to undo: the container starts again by itself. If it does not "
            "come back, the inventory shows its state and its logs.",
        },
        "de": {
            "reason": "Du hast diesen Neustart im Inventar angefordert.",
            "effect": "Der Container {container} wird angehalten (bis zu {timeout} s zum sauberen "
            "Beenden) und neu gestartet. Sein Dienst ist solange nicht erreichbar.",
            "who_notices": "Alle, die {container} nutzen: Verbindungen brechen für ein paar "
            "Sekunden ab.",
            "way_back": "Es gibt nichts zurückzunehmen: der Container startet von selbst wieder. "
            "Kommt er nicht zurück, zeigt das Inventar seinen Zustand und seine Logs.",
        },
    },
    "compose.restart": {
        "en": {
            "reason": "You asked for this restart of the whole stack in the inventory.",
            "effect": "Every running container of stack {project} is restarted one after the "
            "other, the ones others depend on first (each gets up to {timeout} s to stop). "
            "Stopped containers stay stopped. The stack's services are unreachable meanwhile.",
            "who_notices": "Everyone who uses a service of {project}: connections are cut, for "
            "the whole stack one container after the other.",
            "way_back": "Nothing to undo: the containers start again by themselves. If the node "
            "stops half-way it says which container failed; the rest of the stack is then "
            "untouched.",
        },
        "de": {
            "reason": "Du hast diesen Neustart des ganzen Stacks im Inventar angefordert.",
            "effect": "Jeder laufende Container des Stacks {project} wird nacheinander neu "
            "gestartet, zuerst die, von denen andere abhängen (je bis zu {timeout} s zum "
            "Beenden). Gestoppte Container bleiben gestoppt. Die Dienste des Stacks sind "
            "solange nicht erreichbar.",
            "who_notices": "Alle, die einen Dienst von {project} nutzen: Verbindungen brechen ab, "
            "für den ganzen Stack Container für Container.",
            "way_back": "Es gibt nichts zurückzunehmen: die Container starten von selbst wieder. "
            "Bricht der Node in der Mitte ab, nennt er den Container, der gescheitert ist; der "
            "Rest des Stacks bleibt dann unberührt.",
        },
    },
    "service.restart": {
        "en": {
            "reason": "You asked for this restart in the inventory.",
            "effect": "The systemd unit {unit} is restarted. The service is unreachable while it "
            "restarts.",
            "who_notices": "Everyone who uses the service behind {unit}.",
            "way_back": "Nothing to undo: the unit starts again by itself. If it does not, its "
            "status and journal are in the chat or on the node page.",
        },
        "de": {
            "reason": "Du hast diesen Neustart im Inventar angefordert.",
            "effect": "Die systemd-Unit {unit} wird neu gestartet. Der Dienst ist beim Neustart "
            "kurz nicht erreichbar.",
            "who_notices": "Alle, die den Dienst hinter {unit} nutzen.",
            "way_back": "Es gibt nichts zurückzunehmen: die Unit startet von selbst wieder. Tut "
            "sie es nicht, stehen Status und Journal im Chat oder auf der Node-Seite.",
        },
    },
    "repo.push": {
        "en": {
            "reason": "You asked to send the workshop's change in {repo} to GitHub.",
            "effect": "The change shown below ({files} file(s)) is committed with your message and "
            "pushed to the branch {branch} of {repo}. The default branch is not touched, nothing "
            "is forced, nothing is merged.",
            "who_notices": "Everyone who watches the repository: a new or updated branch {branch} "
            "appears on GitHub.",
            "way_back": "Delete the branch {branch} on GitHub, or throw the change away in the "
            "workshop. The default branch never changed.",
        },
        "de": {
            "reason": "Du wolltest die Änderung der Werkstatt in {repo} nach GitHub schicken.",
            "effect": "Die unten gezeigte Änderung ({files} Datei(en)) wird mit deiner Nachricht "
            "committet und auf den Branch {branch} von {repo} gepusht. Der Standard-Branch bleibt "
            "unberührt, nichts wird erzwungen, nichts wird gemergt.",
            "who_notices": "Alle, die das Repository beobachten: auf GitHub erscheint ein neuer "
            "oder aktualisierter Branch {branch}.",
            "way_back": "Den Branch {branch} auf GitHub löschen oder die Änderung in der Werkstatt "
            "verwerfen. Der Standard-Branch hat sich nie geändert.",
        },
    },
}
MANUAL_CAPABILITIES = tuple(_MANUAL)

# a line on the push card whose change carries the screen-read mark (D131); part of ``effect``, so
# the card's hash covers it
_PUSH_ORIGIN = {
    "en": "Please check: a run that read your screen or a released folder worked on this branch or "
    "its project, so text from there may be in the change or in the message.",
    "de": "Bitte prüfen: Ein Lauf, der deinen Bildschirm oder einen freigegebenen Ordner gelesen "
    "hat, hat an diesem Branch oder seinem Projekt gearbeitet. Text von dort kann in der Änderung "
    "oder in der Nachricht stehen.",
}


def manual_texts(
    capability: str,
    tool_input: dict[str, Any],
    language: str | None,
    extra: dict[str, str] | None = None,
) -> dict[str, str] | None:
    """The four sentences of a manual proposal, in the user's language (English when unknown);
    ``None`` for a capability that has no button."""
    by_lang = _MANUAL.get(capability)
    if by_lang is None:
        return None
    texts = by_lang["de" if language == "de" else "en"]
    values = {
        "container": str(tool_input.get("container", "")),
        "project": str(tool_input.get("project", "")),
        "unit": str(tool_input.get("unit", "")),
        "timeout": str(tool_input.get("timeout_seconds") or 10),
        "repo": str(tool_input.get("repo", "")),
        "branch": str(tool_input.get("branch", "")),
        "files": "?",
        **(extra or {}),
    }
    return {k: v.format(**values) for k, v in texts.items()}


@dataclass
class MandatePush:
    """What came of a push under a mandate. ``stopped`` says why it did not happen: ``refusal`` (a
    check said no: nothing to retry), ``same_error`` (the same technical error twice), ``retries``
    (technical errors until the attempts were used up), ``mandate`` (revoked, expired, no push)."""

    pushed: bool
    attempts: int
    stopped: str = ""
    code: str = ""
    message: str = ""
    proposal: dict[str, Any] | None = None


MANDATE_ATTEMPTS = 3  # the first try and two more, for technical errors only
# the codes of an executed proposal that failed for a reason of the network or the node
TECHNICAL_CODES = ("unknown", "node_offline", "node_timeout", "timeout", "unavailable")


class ProposalError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def utcnow() -> datetime:
    return datetime.now(UTC)


def content_hash(p: AgentProposal) -> str:
    """SHA-256 over everything the user is shown and everything that will be sent. A proposal that
    changes after it was stored (a DB edit) no longer matches and is not run."""
    body = {
        "v": 1,
        "user": str(p.user_id),
        "task": str(p.task_id),
        "node": str(p.node_id),
        "capability": p.capability,
        "input": p.input,
        "reason": p.reason,
        "effect": p.effect,
        "who_notices": p.who_notices,
        "way_back": p.way_back,
        "evidence": p.evidence,
    }
    if p.preview:  # only when set, so a proposal stored before the column keeps its hash
        body["preview"] = p.preview
    if p.target:  # a restart card's target as shown (D132 section 6); only when set, as preview
        body["target"] = p.target
    if p.kind in (
        node_actions.NODE_ACTION,
        folder_releases.FOLDER_RELEASE,
        kb_proposals.KB_CHANGE,
        sheet_proposals.SHEET_EDIT,
        sheet_scope.SHEET_SCOPE,
        place_proposals.OPEN_PLACE,
    ) or extensions.is_card(p.kind):
        body["kind"] = p.kind  # only then, so every earlier proposal keeps its hash
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _text(v: Any) -> str:
    return " ".join(v.split())[:MAX_TEXT] if isinstance(v, str) else ""


def _same_action(listed: str, given: str) -> bool:
    """Whether the name the model wrote is the action the hub lists. The names use dots between
    the parts (``project.changeset.propose``); the model sometimes writes an underscore there
    (``project.changeset_propose``), which is the same action and was refused for it (live,
    2026-11-06). Only the spelling differs: the action must still be one that is listed."""
    return listed == given or listed == given.replace("_", ".")


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [t for v in value.values() for t in _strings(v)]
    if isinstance(value, list):
        return [t for v in value for t in _strings(v)]
    return []


def view(p: AgentProposal) -> dict[str, Any]:
    return {
        "id": str(p.id),
        "task_id": str(p.task_id) if p.task_id else None,
        "origin": p.origin,
        "kind": p.kind or node_actions.CAPABILITY_KIND,
        "node": p.node_name,
        "capability": p.capability,
        "input": p.input,
        "reason": p.reason,
        "effect": p.effect,
        "who_notices": p.who_notices,
        "way_back": p.way_back,
        "evidence": p.evidence,
        "preview": p.preview,
        "target": p.target,
        "hash": p.content_hash,
        "status": p.status,
        "expires_at": p.expires_at.isoformat()
        if p.expires_at and p.kind not in LASTING_KINDS and not extensions.is_card(p.kind)
        else None,
        "decided_at": p.decided_at.isoformat() if p.decided_at else None,
        "result": p.result,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        **_guide_view(p),
    }


def _guide_view(p: AgentProposal) -> dict[str, Any]:
    """A guide's card also warns, in the person's language, of a Settings page that changes how
    the PC is secured: which pages those are is the list's, not the plan's."""
    plan = (p.input or {}).get("plan") if p.capability == GUIDE else None
    if not isinstance(plan, dict) or desktop_guide.check(plan) is not None:
        return {}
    return {
        "guide_sensitive": [
            {"page": page.page, "why": page.why} for page in desktop_guide.sensitive_pages(plan)
        ]
    }


# the ID of a commit or a Gerrit change
_COMMIT_ID = re.compile(r"\bI?[0-9a-f]{40}(?:[0-9a-f]{24})?\b")


def _message_rule(msg: str) -> str | None:
    """The rule of the secret filter that a commit message breaks. The ID of a commit, the path of a
    link and the name of a branch are long, but no long token."""
    rule = memory_filter.check(msg, prose=True)
    if rule != "long_token":
        return rule
    return memory_filter.check(memory_filter.without_names(_COMMIT_ID.sub(" ", msg)), prose=True)


def _push_message(message: str) -> str:
    """The commit message of a push, checked like the change (the node checks it again)."""
    msg = message.strip()
    if not 3 <= len(msg) <= 2000 or "\x00" in msg:
        raise ProposalError(422, "invalid_message", "the commit message needs 3 to 2000 characters")
    if _message_rule(msg):
        raise ProposalError(
            422,
            "secrets_found",
            "the commit message contains something that looks like a secret: not sent",
        )
    return msg


class ProposalService:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        tools: ToolService,
        settings: Settings,
        publish: Publish,
    ) -> None:
        self.sessionmaker = sessionmaker
        self.tools = tools
        self.settings = settings
        self.publish = publish
        # the registered repositories (set by main.py); only a push proposal needs them
        self.repos: DevRepoStore | None = None
        # the guides the hub follows for their cards, by proposal (held so the tasks are not
        # collected, and so Stop knows whether anyone will close the card)
        self._guides: dict[uuid.UUID, asyncio.Task[None]] = {}
        # a node action's click (D134 S2): the hub's view of the nodes' downloads, for the re-check,
        # and the node event log the action is written to like the admin's own click (main.py)
        self.downloads: DownloadsService | None = None
        self.record_event: Callable[..., Awaitable[bool]] | None = None
        # one-off folder releases (D137): a folder_release card's click makes one
        self.releases: folder_releases.FolderReleases | None = None

    @property
    def enabled(self) -> bool:
        return self.settings.proposals_enabled

    def _announce(self, p: AgentProposal) -> None:
        self.publish(
            "agent_proposal",
            {
                "id": str(p.id),
                "task_id": str(p.task_id) if p.task_id else None,
                "status": p.status,
                "_user": str(p.user_id),
            },
        )

    # --- the agent proposes ---------------------------------------------------------------

    async def precheck(
        self,
        caller: Caller,
        task_id: uuid.UUID,
        raw: list[dict[str, Any]],
        evidence_tags: dict[str, str],
        allowed: list[dict[str, Any]] | None = None,
    ) -> list[str]:
        """Why each proposal of a draft finish would be dropped, without storing anything: the run
        hears it once and may fix it before the finish counts (live D137: a release proposed with a
        doubled backslash was dropped, only a diagnosis note said so, and no card came)."""
        if not self.enabled or not raw:
            return []
        try:
            proposable = await self.tools.proposable_tools(caller)
            if allowed is not None:
                offered = {(str(t.get("node")), str(t.get("capability"))) for t in allowed}
                proposable = [t for t in proposable if (t["node"], t["capability"]) in offered]
            async with self.sessionmaker() as db:
                evidence = {
                    e.ref: e
                    for e in await db.scalars(
                        select(AgentEvidence).where(
                            AgentEvidence.task_id == task_id,
                            AgentEvidence.user_id == caller.user_id,
                        )
                    )
                }
            items = raw[: self.settings.proposals_max_per_task]
            node_says = await self._release_refusals(caller, items, proposable)
            await self._kb_prepare(caller, items, proposable)
            await self._sheet_prepare(caller, items, proposable)
            await self._extension_prepare(caller, items, proposable, None)
            await self._place_prepare(caller, items, proposable)
            out: list[str] = []
            for i, item in enumerate(items):
                _, why = self._check(caller, task_id, item, proposable, evidence, evidence_tags)
                why = why or node_says.get(i, "")
                if why:
                    out.append(why)
            return out
        except Exception:  # a check before the finish never stops a finish
            log.exception("agent task %s: the proposal precheck failed", task_id)
            return []

    async def create_from_finish(
        self,
        caller: Caller,
        task_id: uuid.UUID,
        raw: list[dict[str, Any]],
        evidence_tags: dict[str, str],
        allowed: list[dict[str, Any]] | None = None,
    ) -> list[str]:
        """Check and store what the model proposed. Returns notes for the diagnosis (what was
        dropped and why). Never raises: a bad proposal is dropped, the diagnosis stays.
        ``allowed`` is what the run was offered to propose (its application and scope); an action
        outside it is dropped even where the person could confirm it from another run."""
        if not self.enabled or not raw:
            return []
        notes: list[str] = []
        try:
            proposable = await self.tools.proposable_tools(caller)
            if allowed is not None:
                offered = {(str(t.get("node")), str(t.get("capability"))) for t in allowed}
                proposable = [t for t in proposable if (t["node"], t["capability"]) in offered]
            async with self.sessionmaker() as db:
                user = await db.get(User, caller.user_id)
                language = user.language if user else None
                evidence = {
                    e.ref: e
                    for e in await db.scalars(
                        select(AgentEvidence).where(
                            AgentEvidence.task_id == task_id,
                            AgentEvidence.user_id == caller.user_id,
                        )
                    )
                }
            # the nodes are asked with no database connection in hand (#1032); what comes of it is
            # stored below, in one transaction
            made: list[AgentProposal] = []
            items = raw[: self.settings.proposals_max_per_task]
            node_says = await self._release_refusals(caller, items, proposable)
            await self._kb_prepare(caller, items, proposable)
            await self._sheet_prepare(caller, items, proposable)
            await self._extension_prepare(caller, items, proposable, language)
            await self._place_prepare(caller, items, proposable)
            for i, item in enumerate(items):
                p, why = self._check(
                    caller, task_id, item, proposable, evidence, evidence_tags, language
                )
                if p is not None and i in node_says:
                    p, why = None, node_says[i]
                if p is None:
                    notes.append(f"a proposal was dropped: {why}")
                    continue
                if p.node_id is not None:
                    p.target = await restart_target.collect(
                        self.tools, caller, p.node_id, p.capability, p.input
                    )
                    if p.target is not None:  # the hash covers what the card shows
                        p.content_hash = content_hash(p)
                made.append(p)
            if len(raw) > self.settings.proposals_max_per_task:
                notes.append(
                    f"only {self.settings.proposals_max_per_task} proposals are kept per task"
                )
            async with self.sessionmaker() as db:
                # a new diagnosis replaces what an earlier run of this task had put forward
                await db.execute(
                    update(AgentProposal)
                    .where(
                        AgentProposal.task_id == task_id,
                        AgentProposal.user_id == caller.user_id,
                        AgentProposal.status == "pending",
                    )
                    .values(status="expired")
                )
                db.add_all(made)
                replaced = await self._replace_older(db, made)
                await db.commit()
                for p in replaced:  # their cards are open somewhere: the page asks again
                    self._announce(p)
                if made:
                    ids = [p.id for p in made]
                    notes.extend(await self._save_under_scope(made))
                    for p in await db.scalars(
                        select(AgentProposal)
                        .where(AgentProposal.id.in_(ids), AgentProposal.user_id == caller.user_id)
                        .execution_options(populate_existing=True)
                    ):
                        self._announce(p)
        except Exception:
            log.exception("agent: could not store the proposals of task %s", task_id)
            notes.append("the proposals could not be stored")
        return notes

    def _check(
        self,
        caller: Caller,
        task_id: uuid.UUID,
        item: dict[str, Any],
        proposable: list[dict[str, Any]],
        evidence: dict[str, AgentEvidence],
        tags: dict[str, str],
        language: str | None = None,
    ) -> tuple[AgentProposal | None, str]:
        node_name, cap = _text(item.get("node")), _text(item.get("capability"))
        tool = next(
            (
                t
                for t in proposable
                if _same_action(t["capability"], cap) and t["node"].lower() == node_name.lower()
            ),
            None,
        )
        if tool is None:
            return None, f"{cap or '?'} on {node_name or '?'} is not an action you may confirm"
        # the name as the node offers it, not as the model wrote it ("docker_restart"): the click
        # sends the stored name, and the node knows only its own
        cap = tool["capability"]
        tool_input = item.get("input")
        if not isinstance(tool_input, dict):
            return None, f"{cap}: the input is not an object"
        # a note, a sheet or a file written back with the placeholder would lose the real value
        if prompt_filter.holds_hidden(tool_input):
            return None, f"{cap}: {prompt_filter.NOT_THE_TEXT}"
        if (other := work_repo.refusal(cap, tool_input)) is not None:
            return None, f"{cap}: {other}"
        try:
            jsonschema.Draft202012Validator(tool["input_schema"]).validate(tool_input)
        except jsonschema.ValidationError as exc:
            return None, f"{cap}: the input does not fit ({exc.message[:120]})"
        if tool.get("kind") == node_actions.NODE_ACTION:
            return self._check_node_action(
                caller, task_id, item, tool, tool_input, evidence, tags, language
            )
        if tool.get("kind") == folder_releases.FOLDER_RELEASE:
            return self._check_folder_release(caller, task_id, item, tool, tool_input, language)
        if tool.get("kind") == kb_proposals.KB_CHANGE:
            return self._check_kb_change(caller, task_id, item, tool, language)
        if tool.get("kind") == sheet_proposals.SHEET_EDIT:
            return self._check_sheet_edit(caller, task_id, item, tool, language)
        if tool.get("kind") == sheet_scope.SHEET_SCOPE:
            return self._check_sheet_scope(caller, task_id, item, tool, language)
        if extensions.is_card(str(tool.get("kind") or "")):
            return self._check_extension_card(caller, task_id, item, tool)
        if tool.get("kind") == place_proposals.OPEN_PLACE:
            return self._check_open_place(caller, task_id, item, tool, language)
        fields = {k: _text(item.get(k)) for k in ("reason", "effect", "who_notices", "way_back")}
        missing = [k for k, v in fields.items() if not v]
        if missing:
            return None, f"{cap}: missing {', '.join(missing)}"
        refs_in = item.get("evidence") if isinstance(item.get("evidence"), list) else []
        refs = [r for r in dict.fromkeys(r for r in refs_in if isinstance(r, str)) if r in evidence]
        live = [r for r in refs if tags.get(r) == "live"]
        if not live and cap in WORKSHOP_EDITS:
            # a file change rests on a read of the file, which the record of the run shows: the hub
            # takes the live results of that repository itself when the model cited none (seen
            # live: it proposed the change right and left "evidence" empty)
            repo = tool_input.get("repo")
            live = [
                ref
                for ref, e in evidence.items()
                if tags.get(ref) == "live"
                and (e.source or {}).get("capability") in WORKSHOP_LOOKS
                and isinstance((e.source or {}).get("input"), dict)
                and e.source["input"].get("repo") == repo
            ]
        if not live:
            return None, f"{cap}: it cites no live evidence"
        why_not, preview = self._ground(tool, tool_input, live, evidence, fields, language)
        if why_not:
            return None, f"{cap}: {why_not}"
        p = AgentProposal(
            id=uuid.uuid4(),
            task_id=task_id,
            user_id=caller.user_id,
            node_id=uuid.UUID(tool["node_id"]),
            node_name=tool["node"],
            capability=cap,
            input=tool_input,
            evidence=live,
            preview=preview,
            status="pending",
            expires_at=utcnow() + timedelta(seconds=self.settings.proposal_ttl_seconds),
            **fields,
        )
        p.content_hash = content_hash(p)
        return p, ""

    def _ground(
        self,
        tool: dict[str, Any],
        tool_input: dict[str, Any],
        live: list[str],
        evidence: dict[str, AgentEvidence],
        fields: dict[str, str],
        language: str | None,
    ) -> tuple[str | None, str]:
        """Why the cited evidence does not carry this action, else the card's preview."""
        cap = tool["capability"]
        if sort_tools.handles(cap):
            return sort_tools.card(cap, tool_input, live, evidence, fields, language)
        if cap == GUIDE:
            if unfit := self._guide_ground(tool, tool_input, live, evidence):
                return unfit, ""
            return None, desktop_guide.preview(tool_input["plan"])
        if cap in WORKSHOP_EDITS:
            # a file change of the scratch copy: grounded in a read of the file (D99), shown as diff
            if why_not := workshop_ground(cap, tool_input, live, evidence):
                return why_not, ""
            return None, workshop_preview(cap, tool_input)
        # What the action names (a container, a unit) must have been shown by a tool that lists
        # or describes things, and that result must be among the evidence cited.
        haystack = "\n".join(
            evidence[r].excerpt or ""
            for r in live
            if (evidence[r].source or {}).get("capability") in STRUCTURAL
        )
        named = [s for s in _strings(tool_input) if s]
        absent = [
            s for s in named if not re.search(rf"(?<![\w.-]){re.escape(s)}(?![\w.-])", haystack)
        ]
        if absent:
            return f"no cited listing or status shows {absent[0]!r}", ""
        return None, ""

    def _check_node_action(
        self,
        caller: Caller,
        task_id: uuid.UUID,
        item: dict[str, Any],
        tool: dict[str, Any],
        args: dict[str, Any],
        evidence: dict[str, AgentEvidence],
        tags: dict[str, str],
        language: str | None,
    ) -> tuple[AgentProposal | None, str]:
        """A node action (D134 S2): admins only; what it acts on was shown by the read tool of
        this run (``node_actions.ground``); the card's texts but the reason are the hub's."""
        cap = tool["capability"]
        if not caller.admin:
            return None, f"{cap}: only an admin confirms a node action"
        reason = _text(item.get("reason"))
        if not reason:
            return None, f"{cap}: missing reason"
        cited = item.get("evidence")
        refs_in: list[Any] = cited if isinstance(cited, list) else []
        live = [
            r
            for r in dict.fromkeys(r for r in refs_in if isinstance(r, str))
            if r in evidence and tags.get(r) == "live"
        ]

        def read(ref: str) -> bool:
            return (evidence[ref].source or {}).get("capability") == node_actions.DOWNLOADS

        if not any(read(r) for r in live):
            # the record of the run shows the read: take its live results of the read tool when
            # the model cited none of them (as for a file change)
            live += [
                ref for ref in evidence if tags.get(ref) == "live" and read(ref) and ref not in live
            ]
        why = node_actions.ground(
            tool["node"],
            args,
            [(evidence[r].source or {}, evidence[r].excerpt or "") for r in live],
        )
        if why:
            return None, f"{cap}: {why}"
        p = AgentProposal(
            id=uuid.uuid4(),
            task_id=task_id,
            user_id=caller.user_id,
            node_id=uuid.UUID(tool["node_id"]),
            node_name=tool["node"],
            kind=node_actions.NODE_ACTION,
            capability=cap,
            input=args,
            evidence=live,
            preview="",
            status="pending",
            expires_at=utcnow() + timedelta(seconds=self.settings.proposal_ttl_seconds),
            reason=reason,
            **node_actions.texts(cap, tool["node"], args, language),
        )
        p.content_hash = content_hash(p)
        return p, ""

    async def _kb_prepare(
        self, caller: Caller, items: list[dict[str, Any]], proposable: list[dict[str, Any]]
    ) -> None:
        """Each knowledge base change among ``items`` checked as a write would be, with its diff
        (kb_proposals.prepare), put on the item for :meth:`_check`. The hub's own object: a key the
        model wrote into the item is replaced, never read."""
        offered = any(t.get("kind") == kb_proposals.KB_CHANGE for t in proposable)
        for item in items:
            item.pop("_kb", None)
            if not offered or not _same_action(
                kb_proposals.CAPABILITY, _text(item.get("capability"))
            ):
                continue
            given = item.get("input")
            args: dict[str, Any] = given if isinstance(given, dict) else {}
            item["_kb"] = await kb_proposals.prepare(self.sessionmaker, caller.user_id, args)

    def _check_kb_change(
        self,
        caller: Caller,
        task_id: uuid.UUID,
        item: dict[str, Any],
        tool: dict[str, Any],
        language: str | None,
    ) -> tuple[AgentProposal | None, str]:
        """A change of the knowledge base (D145 B3): the page as the hub checked it, the version it
        was read at and the diff; the card's other texts are the hub's. No evidence rule: the
        person decides on the diff and the reason the card shows."""
        cap = tool["capability"]
        prepared = item.get("_kb")
        if not isinstance(prepared, kb_proposals.Prepared):
            return None, f"{cap}: not checked"
        if prepared.why:
            return None, prepared.why
        reason = _text(item.get("reason"))
        if not reason:
            return None, f"{cap}: missing reason (what was seen that the page does not say)"
        text = str((item.get("input") or {}).get("text") or "")
        p = AgentProposal(
            id=uuid.uuid4(),
            task_id=task_id,
            user_id=caller.user_id,
            node_id=None,
            node_name=kb_proposals.NODE,
            kind=kb_proposals.KB_CHANGE,
            capability=cap,
            input={"name": prepared.name, "text": text, "base_version": prepared.version},
            evidence=[],
            preview=prepared.preview,
            status="pending",
            expires_at=utcnow() + STAYS_OPEN,
            reason=reason[:MAX_TEXT],
            **kb_proposals.texts(prepared.name, prepared.version, language),
        )
        p.content_hash = content_hash(p)
        return p, ""

    async def _sheet_prepare(
        self, caller: Caller, items: list[dict[str, Any]], proposable: list[dict[str, Any]]
    ) -> None:
        """Each sheet change among ``items`` made on the sheet as it is, with its diff
        (sheet_proposals.prepare), put on the item for :meth:`_check`; as :meth:`_kb_prepare`, a
        key the model wrote into the item is replaced, never read."""
        offered = any(t.get("kind") == sheet_proposals.SHEET_EDIT for t in proposable)
        async with self.sessionmaker() as db:
            scope = await sheet_scope.active(db, caller.user_id)
            scoped = scope is not None and scope.covers >= sheet_scope.WIDER
            scoped = scoped and not caller.card_only
        for item in items:
            item["_scoped"] = scoped
            item.pop("_sheet", None)
            if not offered or not _same_action(
                sheet_proposals.CAPABILITY, _text(item.get("capability"))
            ):
                continue
            given = item.get("input")
            args: dict[str, Any] = given if isinstance(given, dict) else {}
            item["_sheet"] = await sheet_proposals.prepare(self.sessionmaker, caller.user_id, args)

    def _check_sheet_edit(
        self,
        caller: Caller,
        task_id: uuid.UUID,
        item: dict[str, Any],
        tool: dict[str, Any],
        language: str | None,
    ) -> tuple[AgentProposal | None, str]:
        """A change of one of the person's sheets (issue 2.56): the edits, the hash of the text
        they were made on and the diff; the card's other texts are the hub's."""
        cap = tool["capability"]
        prepared = item.get("_sheet")
        if not isinstance(prepared, sheet_proposals.Prepared):
            return None, f"{cap}: not checked"
        if prepared.why:
            return None, prepared.why
        reason = _text(item.get("reason"))
        if not reason:
            return None, f"{cap}: missing reason (what the person asked for)"
        edits = list((item.get("input") or {}).get("edits") or [])
        p = AgentProposal(
            id=uuid.uuid4(),
            task_id=task_id,
            user_id=caller.user_id,
            node_id=None,
            node_name=sheet_proposals.NODE,
            kind=sheet_proposals.SHEET_EDIT,
            capability=cap,
            input={"id": prepared.sheet_id, "edits": edits, "base": prepared.base},
            evidence=[],
            preview=prepared.preview,
            status="pending",
            expires_at=utcnow() + STAYS_OPEN,
            reason=reason[:MAX_TEXT],
            **sheet_proposals.texts(prepared.title, language),
        )
        p.content_hash = content_hash(p)
        return p, ""

    def _check_sheet_scope(
        self,
        caller: Caller,
        task_id: uuid.UUID,
        item: dict[str, Any],
        tool: dict[str, Any],
        language: str | None,
    ) -> tuple[AgentProposal | None, str]:
        """The standing scope for sheet changes (D150): the card shows the whole of it in the hub's
        words; only the reason is the model's."""
        cap = tool["capability"]
        if item.get("_scoped") is not False:
            return None, f"{cap}: the person allowed this already, it is in force"
        reason = _text(item.get("reason"))
        if not reason:
            return None, f"{cap}: missing reason (what the person said)"
        p = AgentProposal(
            id=uuid.uuid4(),
            task_id=task_id,
            user_id=caller.user_id,
            node_id=None,
            node_name=sheet_proposals.NODE,
            kind=sheet_scope.SHEET_SCOPE,
            capability=cap,
            input={"days": sheet_scope.DAYS, "covers": sheet_scope.WIDER},
            evidence=[],
            preview="",
            status="pending",
            expires_at=utcnow() + STAYS_OPEN,
            reason=reason[:MAX_TEXT],
            **sheet_scope.texts(language),
        )
        p.content_hash = content_hash(p)
        return p, ""

    async def _extension_prepare(
        self,
        caller: Caller,
        items: list[dict[str, Any]],
        proposable: list[dict[str, Any]],
        language: str | None,
    ) -> None:
        """Each card of an extension (D156) among ``items``, prepared by it and put on the item for
        :meth:`_check`. A key the model wrote into the item is replaced, never read."""
        lang = "de" if language == "de" else "en"
        for item in items:
            item.pop("_extension", None)
            cap = _text(item.get("capability"))
            for tool in proposable:
                found = extensions.card(str(tool.get("kind") or ""))
                if found is None or not _same_action(tool["capability"], cap):
                    continue
                card = found[1]
                given = item.get("input")
                if (why := extensions.input_problem(card.input_schema, given)) is not None:
                    item["_extension"] = extensions.Prepared(
                        why=f"{card.capability}: the input does not fit ({why})"
                    )
                else:
                    item["_extension"] = await card.prepare(
                        self.sessionmaker, caller.user_id, dict(given or {}), lang
                    )

    def _check_extension_card(
        self,
        caller: Caller,
        task_id: uuid.UUID,
        item: dict[str, Any],
        tool: dict[str, Any],
    ) -> tuple[AgentProposal | None, str]:
        """The card of an extension's change: the core binds it to the person, the run and its
        hash; the extension gives the input, the diff and the fixed sentences."""
        cap = tool["capability"]
        prepared = item.get("_extension")
        if not isinstance(prepared, extensions.Prepared):
            return None, f"{cap}: not checked"
        if prepared.why:
            return None, prepared.why
        reason = _text(item.get("reason"))
        if not reason:
            return None, f"{cap}: missing reason (what the person asked for)"
        p = AgentProposal(
            id=uuid.uuid4(),
            task_id=task_id,
            user_id=caller.user_id,
            node_id=None,
            node_name=tool["node"],
            kind=tool["kind"],
            capability=cap,
            input=prepared.input,
            evidence=[],
            preview=prepared.preview,
            status="pending",
            expires_at=utcnow() + STAYS_OPEN,
            reason=reason[:MAX_TEXT],
            effect=prepared.effect,
            who_notices=prepared.who_notices,
            way_back=prepared.way_back,
        )
        p.content_hash = content_hash(p)
        return p, ""

    async def _place_prepare(
        self, caller: Caller, items: list[dict[str, Any]], proposable: list[dict[str, Any]]
    ) -> None:
        """Each "open this place" card among ``items`` looked up in the file it names
        (place_proposals.prepare), put on the item for :meth:`_check_open_place`; as
        :meth:`_kb_prepare`, a key the model wrote into the item is replaced, never read."""
        for item in items:
            item.pop("_place", None)
            cap, name = _text(item.get("capability")), _text(item.get("node"))
            tool = next(
                (
                    t
                    for t in proposable
                    if t.get("kind") == place_proposals.OPEN_PLACE
                    and _same_action(t["capability"], cap)
                    and t["node"].lower() == name.lower()
                ),
                None,
            )
            given = item.get("input")
            if tool is None or not isinstance(given, dict):
                continue
            node_id = uuid.UUID(tool["node_id"])

            async def read(args: dict[str, Any], node: uuid.UUID = node_id) -> dict[str, Any]:
                try:
                    # no task: the read is the person's own, so it never takes a folder release of
                    # the conversation (D139 item 2)
                    return await self.tools.invoke(
                        caller, node, place_proposals.READ, args, wait_seconds=CHECK_WAIT_SECONDS
                    )
                except ToolError as exc:
                    return {"ok": False, "error": {"code": exc.code, "message": exc.message}}

            item["_place"] = await place_proposals.prepare(read, given)

    def _check_open_place(
        self,
        caller: Caller,
        task_id: uuid.UUID,
        item: dict[str, Any],
        tool: dict[str, Any],
        language: str | None,
    ) -> tuple[AgentProposal | None, str]:
        """A place for the person to open (D139 item 4): node, path, lines and the suggestion as
        the hub found them; the card's other texts are the hub's. No evidence rule: the hub read
        the lines itself, and the click changes nothing."""
        cap = tool["capability"]
        prepared = item.get("_place")
        if not isinstance(prepared, place_proposals.Prepared):
            return None, f"{cap}: not checked"
        if prepared.why or prepared.input is None:
            return None, prepared.why
        reason = _text(item.get("reason"))
        if not reason:
            return None, f"{cap}: missing reason (what the change repairs)"
        p = AgentProposal(
            id=uuid.uuid4(),
            task_id=task_id,
            user_id=caller.user_id,
            node_id=uuid.UUID(tool["node_id"]),
            node_name=tool["node"],
            kind=place_proposals.OPEN_PLACE,
            capability=cap,
            input=prepared.input,
            evidence=[],
            preview=prepared.preview,
            status="pending",
            expires_at=utcnow() + STAYS_OPEN,
            reason=reason[:MAX_TEXT],
            **place_proposals.texts(tool["node"], prepared.input, language),
        )
        p.content_hash = content_hash(p)
        return p, ""

    async def _save_under_scope(self, made: list[AgentProposal]) -> list[str]:
        """The one sheet change of a finish, saved at once when the person's scope covers it (D150):
        proposal, sheet, version and use in one transaction. Whatever does not pass leaves the card
        that waits for the click, and nothing else. Returns notes for the diagnosis."""
        edits = [p for p in made if p.kind == sheet_proposals.SHEET_EDIT]
        if len(edits) != 1:  # none, or several at once: those wait for their clicks
            return []
        user_id, pid = edits[0].user_id, edits[0].id
        try:
            async with self.sessionmaker() as db:
                p = await db.scalar(
                    select(AgentProposal)
                    .where(
                        AgentProposal.id == pid,
                        AgentProposal.user_id == user_id,
                        AgentProposal.status == "pending",
                    )
                    .with_for_update()
                )
                if p is None or content_hash(p) != p.content_hash:
                    return []
                p.result = await sheet_scope.save(db, p)
                p.status, p.decided_at = "executed", utcnow()
                title = p.result["output"]["title"]
                await db.commit()
                await self._note(db, p, f"Saved under the person's sheet scope: {p.capability}")
            return [f"the change to the sheet {json.dumps(title, ensure_ascii=False)} is saved"]
        except sheet_scope.NotCovered as exc:
            why = str(exc)
        except ValueError as exc:  # the refusal the click would get
            why = str(exc)
        except Exception:
            log.exception("proposal %s: saving under the sheet scope failed", pid)
            why = "it could not be saved at once"
        return [f"the sheet change waits for the person's click: {why}"] if why else []

    async def _release_refusals(
        self, caller: Caller, items: list[dict[str, Any]], proposable: list[dict[str, Any]]
    ) -> dict[int, str]:
        """Why the node would refuse the folder of each release proposal, by its place in
        ``items`` (live D137: a card was offered for a junction, and the node refused the release
        only at the first read). The node runs the rules of every read under a release on the
        path (``files.list`` with ``check_release``) and reads nothing. A node that cannot be
        asked (offline, an older build, ``files.list`` not switched on) is no refusal: the node
        still checks at the read, and the card says so."""
        out: dict[int, str] = {}
        for i, item in enumerate(items):
            cap, name = _text(item.get("capability")), _text(item.get("node"))
            tool = next(
                (
                    t
                    for t in proposable
                    if t.get("kind") == folder_releases.FOLDER_RELEASE
                    and _same_action(t["capability"], cap)
                    and t["node"].lower() == name.lower()
                ),
                None,
            )
            args = item.get("input")
            if tool is None or not isinstance(args, dict):
                continue
            path = folder_releases.normal_path(args.get("path"))
            if folder_releases.path_refused(path):
                continue  # the hub's own reason comes from _check_folder_release
            why = await self._node_refusal(caller, uuid.UUID(tool["node_id"]), str(path))
            if why:
                # the node's words are data: quoted, never the hub's own sentence
                out[i] = (
                    f"{tool['capability']}: the node {tool['node']} would refuse this folder, "
                    f"so a card would not help: {json.dumps(why[:400], ensure_ascii=False)}"
                )
        return out

    async def _node_refusal(self, caller: Caller, node_id: uuid.UUID, path: str) -> str:
        """The node's reason for refusing ``path`` as a released folder, or ""."""
        try:
            # no task: a check must never claim a release of the conversation (bind_for_call)
            out = await self.tools.invoke(
                caller,
                node_id,
                folder_releases.CHECK_CAPABILITY,
                {"path": path, "check_release": True},
                quiet=True,
                release_check=True,
                # a slow node must not hold the run: no answer is no refusal
                wait_seconds=CHECK_WAIT_SECONDS,
            )
        except Exception as exc:  # not switched on, an older node, offline: no answer
            log.info("folder release: the node could not check %s (%s)", path, exc)
            return ""
        output = out.get("output") if out.get("ok") else None
        if not isinstance(output, dict) or output.get("releasable") is not False:
            return ""
        return " ".join(str(output.get("reason") or "the node refuses this folder").split())

    def _check_folder_release(
        self,
        caller: Caller,
        task_id: uuid.UUID,
        item: dict[str, Any],
        tool: dict[str, Any],
        args: dict[str, Any],
        language: str | None,
    ) -> tuple[AgentProposal | None, str]:
        """A one-off folder release (D137): the folder and the model's reason; the path rules the
        hub can check; the card's other texts are the hub's. No evidence: the person decides on the
        folder and the reason the card shows."""
        cap = tool["capability"]
        reason = _text(item.get("reason"))
        if not reason:
            return None, f"{cap}: missing reason (why the folder must be read)"
        # a path written with JSON escaping twice (C:\\X\\y) means C:\X\y (live D137 on a
        # Windows node); the card shows the path as it will be released
        path = folder_releases.normal_path(args.get("path"))
        why = folder_releases.path_refused(path)
        if why:
            return None, f"{cap}: {why}"
        p = AgentProposal(
            id=uuid.uuid4(),
            task_id=task_id,
            user_id=caller.user_id,
            node_id=uuid.UUID(tool["node_id"]),
            node_name=tool["node"],
            kind=folder_releases.FOLDER_RELEASE,
            capability=cap,
            input={"path": path},
            evidence=[],
            preview="",
            status="pending",
            expires_at=utcnow() + timedelta(seconds=self.settings.proposal_ttl_seconds),
            reason=reason[: folder_releases.MAX_REASON],
            **folder_releases.texts(tool["node"], str(path), language),
        )
        p.content_hash = content_hash(p)
        return p, ""

    @staticmethod
    def _guide_ground(
        tool: dict[str, Any],
        tool_input: dict[str, Any],
        live: list[str],
        evidence: dict[str, AgentEvidence],
    ) -> str:
        """Why a guide may not go on a card, or "". The plan keeps the rules all three sides
        check (pages, paths, deny list, browsers; the node adds its own deny list), and every
        program it points at was shown by a desktop read of this run on the same node."""
        plan = tool_input.get("plan")
        err = desktop_guide.check(plan)
        if err is not None:
            at = f" (step {err.step + 1})" if err.step is not None else ""
            return f"the plan breaks a rule: {err.code}{at}"
        if not isinstance(plan, dict):  # check() refused anything else already
            return "the plan is not an object"
        node = tool["node"]

        def on_node(src: dict[str, Any]) -> bool:
            if src.get("node_id"):
                return str(src["node_id"]) == str(tool["node_id"])
            return str(src.get("node", "")).lower() == node.lower()

        seen = "\n".join(
            evidence[r].excerpt or ""
            for r in live
            if (evidence[r].source or {}).get("capability") in DESKTOP_READS
            and on_node(evidence[r].source or {})
        ).lower()
        own = desktop_guide.opened(plan)
        for process in desktop_guide.processes(plan):
            if process in own:
                continue
            if not re.search(rf"(?<![\w.-]){re.escape(process)}(?![\w.-])", seen):
                return f"no cited desktop read on {node} shows {process!r}"
        return ""

    # --- the person proposes (the inventory's buttons) --------------------------------------

    async def create_manual(
        self,
        caller: Caller,
        node_id: uuid.UUID,
        capability: str,
        tool_input: dict[str, Any],
    ) -> dict[str, Any]:
        """A proposal the person asked for themselves (a "Restart" button in the inventory). It goes
        the same way as the agent's: stored immutable with its hash and an expiry, shown with its
        exact effect, and run only by a second, separate click on :meth:`execute`. The texts are the
        hub's own (templates in the user's language), so nothing a log or a page says is in them.
        Whoever may not run the capability on that node learns nothing about the node (404)."""
        if not self.enabled:
            raise ProposalError(403, "proposals_off", "proposals are switched off on this hub")
        if caller.via != "gui":
            raise ProposalError(403, "gui_only", "only the signed-in user asks for a change")
        tool = next(
            (
                t
                for t in await self.tools.proposable_tools(caller)
                if t["capability"] == capability and t["node_id"] == str(node_id)
            ),
            None,
        )
        if tool is None:
            raise ProposalError(
                404, "not_found", f"{capability} is not an action you may run on that node"
            )
        try:
            jsonschema.Draft202012Validator(tool["input_schema"]).validate(tool_input)
        except jsonschema.ValidationError as exc:
            raise ProposalError(
                422, "invalid_input", f"the input does not fit ({exc.message[:120]})"
            ) from exc
        target = await restart_target.collect(self.tools, caller, node_id, capability, tool_input)
        async with self.sessionmaker() as db:
            user = await db.get(User, caller.user_id)
            texts = manual_texts(capability, tool_input, user.language if user else None)
            if texts is None:
                raise ProposalError(422, "no_manual_action", f"{capability} has no button")
            # the same restart asked for twice is one proposal: a second click on the button
            # while the first card is open must not stack a duplicate
            await db.execute(
                update(AgentProposal)
                .where(
                    AgentProposal.user_id == caller.user_id,
                    AgentProposal.origin == "manual",
                    AgentProposal.status == "pending",
                    AgentProposal.node_id == node_id,
                    AgentProposal.capability == capability,
                    AgentProposal.input == tool_input,
                )
                .values(status="expired")
            )
            p = AgentProposal(
                id=uuid.uuid4(),
                task_id=None,
                origin="manual",
                user_id=caller.user_id,
                node_id=node_id,
                node_name=tool["node"],
                capability=capability,
                input=tool_input,
                evidence=[],
                status="pending",
                expires_at=utcnow() + timedelta(seconds=self.settings.proposal_ttl_seconds),
                target=target,
                **texts,
            )
            p.content_hash = content_hash(p)
            db.add(p)
            await db.commit()
            self._announce(p)
            return view(p)

    async def _push_marked(
        self,
        user_id: uuid.UUID,
        node_id: uuid.UUID,
        repo: str,
        branch: str,
        projects: Collection[uuid.UUID],
    ) -> bool:
        """Does a push of ``branch`` carry the screen-read mark (D131): the node's copy holds
        changes of a marked run, or one of ``projects`` (the order's, with its tasks) is marked?
        A local repository's push stays in the workshop (its origin is there, D76), like
        ``repo.commit``: nothing leaves the network, so the mark does not matter for it."""
        if self.repos is not None:
            target = await self.repos.workshop_row(user_id, repo)
            if target is not None and target.kind == "local":
                return False
            if await self.repos.worktree_marked(user_id, node_id, repo, branch):
                return True
        if not projects:
            return False
        async with self.sessionmaker() as db:
            return await screen_reads.projects_marked(db, user_id, set(projects))

    async def create_push(
        self,
        caller: Caller,
        ref: str,
        message: str,
        node_id: uuid.UUID | None = None,
        *,
        projects: Collection[uuid.UUID] = (),
    ) -> dict[str, Any]:
        """The proposal to push the workshop's change of one repository (D52): the hub reads the
        diff from the dev node itself, refuses what must not leave (nothing changed, cut off,
        secrets found, not on a ``topcoat/`` branch) and stores the diff with the proposal. The
        input carries the diff's hash, so the node commits exactly what the person saw. Pushing
        is the second click, on :meth:`execute`, like every other change (D15). A change with the
        screen-read mark says so on its card; ``projects`` are looked at for the mark as well."""
        if not self.enabled:
            raise ProposalError(403, "proposals_off", "proposals are switched off on this hub")
        if caller.via != "gui" or not caller.admin:
            raise ProposalError(403, "gui_only", "only the signed-in admin sends a change out")
        if self.repos is None:
            raise ProposalError(503, "unavailable", "not ready")
        msg = _push_message(message)
        row = await self.repos.find(caller.user_id, ref)
        if row is None:
            raise ProposalError(404, "unknown_repo", "no such repository")
        if row.mode != "test-branch":
            raise ProposalError(
                403,
                "repo_read_only",
                f"{row.name} is read only: change its mode to test-branch first",
            )
        if node_id is None:
            # a local repository, or an external one's local clone, lives on one node (D76)
            worked = await self.repos.workshop_row(caller.user_id, ref)
            node_id = worked.node_id if worked is not None else None
        tool = next(
            (
                t
                for t in await self.tools.proposable_tools(caller)
                if t["capability"] == "repo.push"
                and (node_id is None or t["node_id"] == str(node_id))
            ),
            None,
        )
        if tool is None:
            raise ProposalError(404, "no_dev_node", "no connected dev node can push")
        node = uuid.UUID(tool["node_id"])
        try:
            run = await self.tools.invoke(caller, node, "repo.diff", {"repo": row.name})
        except ToolError as exc:
            raise ProposalError(exc.status, exc.code, exc.message) from exc
        out = run.get("output") if run.get("ok") else None
        if not isinstance(out, dict):
            err = (run.get("error") or {}).get("message", "the node did not answer")
            raise ProposalError(502, "diff_failed", f"could not read the change: {err}")
        branch, digest = str(out.get("branch", "")), str(out.get("sha256", ""))
        for refusal in (
            (out.get("empty") is True, "no_change", "there is no change to send"),
            (
                out.get("truncated") is True,
                "too_big",
                "the change is too large to review here: make it smaller",
            ),
            (
                int(out.get("masked") or 0) > 0,
                "secrets_found",
                "the change contains something that looks like a secret: not sent",
            ),
            (
                not branch.startswith("topcoat/"),
                "not_on_work_branch",
                "the workshop is not on a topcoat/ branch: start one first",
            ),
            (len(digest) != 64, "node_too_old", "the node does not report a hash of the change"),
        ):
            if refusal[0]:
                raise ProposalError(422, refusal[1], refusal[2])
        tool_input = {"repo": row.name, "message": msg, "branch": branch, "diff_sha256": digest}
        try:
            jsonschema.Draft202012Validator(tool["input_schema"]).validate(tool_input)
        except jsonschema.ValidationError as exc:
            raise ProposalError(
                422, "invalid_input", f"the input does not fit ({exc.message[:120]})"
            ) from exc
        files = out.get("files")
        marked = await self._push_marked(caller.user_id, node, row.name, branch, projects)
        async with self.sessionmaker() as db:
            user = await db.get(User, caller.user_id)
            texts = manual_texts(
                "repo.push",
                tool_input,
                user.language if user else None,
                {"files": str(len(files) if isinstance(files, list) else "?")},
            )
            if texts is None:  # cannot happen: the table above has repo.push
                raise ProposalError(500, "no_manual_action", "repo.push has no texts")
            if marked:
                line = _PUSH_ORIGIN["de" if user and user.language == "de" else "en"]
                texts["effect"] = f"{texts['effect']} {line}"
            await db.execute(  # one open push per node: a newer diff replaces the older card
                update(AgentProposal)
                .where(
                    AgentProposal.user_id == caller.user_id,
                    AgentProposal.origin == "manual",
                    AgentProposal.status == "pending",
                    AgentProposal.node_id == node,
                    AgentProposal.capability == "repo.push",
                )
                .values(status="expired")
            )
            p = AgentProposal(
                id=uuid.uuid4(),
                task_id=None,
                origin="manual",
                user_id=caller.user_id,
                node_id=node,
                node_name=tool["node"],
                capability="repo.push",
                input=tool_input,
                preview=str(out.get("diff", "")),
                evidence=[],
                status="pending",
                expires_at=utcnow() + timedelta(seconds=self.settings.proposal_ttl_seconds),
                **texts,
            )
            p.content_hash = content_hash(p)
            db.add(p)
            await db.commit()
            self._announce(p)
            return view(p)

    # --- push under a mandate ---------------------------------------------------------------

    async def push_under_mandate(
        self,
        user_id: uuid.UUID,
        mandate_id: uuid.UUID,
        message: str,
        *,
        project_id: uuid.UUID | None = None,
    ) -> MandatePush:
        """The second way to a push (PPH-05, 05d): no click now, because the person's click made a
        mandate earlier. It is the same path as the click: the proposal is made by
        :meth:`create_push` (diff read from the dev node, refused when empty, cut off, with a secret
        or off a ``topcoat/`` branch) and run by :meth:`execute` (hash, state, expiry, owner, the
        node's own checks), so nothing the click path checks is skipped. On top, every attempt
        re-checks the mandate itself: owned by this person, not revoked, not expired, push allowed,
        the repository and the branch of the diff are the mandated ones. A change with the
        screen-read mark (D131: on the scratch copy, on the mandate's project or on the order's,
        ``project_id``) is not pushed here: its card stays open for the person's click. Only
        technical errors are tried again, and not when the same error comes twice; a refusal stops
        and the person is asked."""
        store = ProjectStore(self.sessionmaker, SYSTEM)
        last_code = ""
        for attempt in range(1, MANDATE_ATTEMPTS + 1):
            out = await self._push_once(store, user_id, mandate_id, message, project_id)
            if out.pushed or out.stopped:
                out.attempts = attempt
                return out
            out.attempts = attempt
            if out.code == last_code:
                out.stopped = "same_error"
                return out
            last_code = out.code
            if attempt == MANDATE_ATTEMPTS:
                out.stopped = "retries"
                return out
        raise AssertionError("unreachable")  # pragma: no cover

    async def _push_once(
        self,
        store: ProjectStore,
        user_id: uuid.UUID,
        mandate_id: uuid.UUID,
        message: str,
        project_id: uuid.UUID | None,
    ) -> MandatePush:
        try:
            mandate = await store.get_mandate(user_id, mandate_id)
        except ProjectError:
            return MandatePush(False, 1, "mandate", "no_mandate", "there is no such mandate")
        if not mandate_active(mandate) or not mandate.push:
            return MandatePush(
                False,
                1,
                "mandate",
                "mandate_ended",
                "the mandate is revoked, expired or has no push",
            )
        async with self.sessionmaker() as db:
            user = await db.get(User, user_id)
        if user is None or user.role != "admin":
            return MandatePush(False, 1, "refusal", "not_admin", "only an admin's mandate pushes")
        caller = Caller(user_id, True, "gui")
        # an order that joined another Akte is no longer in the mandate's project
        projects = {mandate.project_id} | ({project_id} if project_id else set())
        try:
            proposal = await self.create_push(caller, mandate.repo, message, projects=projects)
        except ProposalError as exc:
            return self._failed(exc.status, exc.code, exc.message)
        stopped = await self._mandate_refusal(store, user_id, mandate, proposal, projects)
        if stopped is not None:
            return stopped
        try:
            done = await self.execute(caller, uuid.UUID(proposal["id"]))
        except ProposalError as exc:
            return self._failed(exc.status, exc.code, exc.message, proposal)
        if done["status"] != "executed":
            error = (done.get("result") or {}).get("error") or {}
            code = str(error.get("code") or "failed")
            result = self._failed(
                503 if code in TECHNICAL_CODES else 422, code, str(error.get("message") or ""), done
            )
            return result
        await store.use_mandate(
            user_id,
            mandate_id,
            what="push",
            payload={
                "proposal": proposal["id"],
                "diff_sha256": proposal["input"].get("diff_sha256"),
            },
        )
        return MandatePush(True, 1, proposal=done)

    async def _mandate_refusal(
        self,
        store: ProjectStore,
        user_id: uuid.UUID,
        mandate: ProjectMandate,
        proposal: dict[str, Any],
        projects: Collection[uuid.UUID],
    ) -> MandatePush | None:
        """Why the proposal of a push does not go out under ``mandate``, or None when it does."""
        pid = uuid.UUID(proposal["id"])
        given = proposal["input"]
        if given.get("repo") != mandate.repo or given.get("branch") != mandate.branch:
            await self.refuse(user_id, pid)
            return MandatePush(
                False, 1, "refusal", "outside_mandate",
                f"the change is on {given.get('branch')}, the mandate covers {mandate.branch}",
                proposal,
            )  # fmt: skip
        try:  # revoked while the diff was read: it does not go
            now = await store.get_mandate(user_id, mandate.id)
        except ProjectError:
            now = None
        if now is None or not mandate_active(now):
            await self.refuse(user_id, pid)
            return MandatePush(False, 1, "mandate", "mandate_ended", "the mandate ended", proposal)
        # asked after the diff was read: the hash binds the push to that diff, and a marked run's
        # change is marked before it is written
        async with self.sessionmaker() as db:
            node_id = (await self._get(db, user_id, pid)).node_id
        if node_id is None or await self._push_marked(
            user_id, node_id, mandate.repo, mandate.branch, projects
        ):
            return MandatePush(
                False, 1, "refusal", screen_reads.REFUSED_CODE,
                "a run that read the screen or a released folder worked on this branch or its "
                "project, so the push waits for your click",
                proposal,
            )  # fmt: skip
        return None

    @staticmethod
    def _failed(
        status: int, code: str, message: str, proposal: dict[str, Any] | None = None
    ) -> MandatePush:
        """A technical error (status 5xx, a known network code) may be tried again; everything
        else is a refusal that stops."""
        technical = status >= 500 or code in TECHNICAL_CODES
        return MandatePush(False, 1, "" if technical else "refusal", code, message, proposal)

    # --- reading --------------------------------------------------------------------------

    async def for_task(self, user_id: uuid.UUID, task_id: uuid.UUID) -> list[dict[str, Any]]:
        async with self.sessionmaker() as db:
            await self._expire(db, user_id)
            rows = await db.scalars(
                select(AgentProposal)
                .where(AgentProposal.task_id == task_id, AgentProposal.user_id == user_id)
                .order_by(AgentProposal.created_at, AgentProposal.id)
            )
            return [view(p) for p in rows]

    async def pending(self, user_id: uuid.UUID) -> list[dict[str, Any]]:
        """Every proposal of the agent that still waits for this user's click (newest first). A
        manual one is not listed: the person has the card open in front of them."""
        async with self.sessionmaker() as db:
            await self._expire(db, user_id)
            return await self.pending_in(db, user_id)

    async def pending_in(self, db: AsyncSession, user_id: uuid.UUID) -> list[dict[str, Any]]:
        """:meth:`pending` in the session of the caller: no second connection, and nothing is
        saved (a caller may hold a lock that ends with its transaction). One that is past its time
        is left out, whether or not that is written down yet."""
        rows = await db.scalars(
            select(AgentProposal)
            .where(
                AgentProposal.user_id == user_id,
                AgentProposal.status == "pending",
                AgentProposal.origin == "agent",
                or_(AgentProposal.expires_at.is_(None), AgentProposal.expires_at > utcnow()),
            )
            .order_by(AgentProposal.created_at.desc(), AgentProposal.id)
        )
        return [view(p) for p in rows]

    async def get(self, user_id: uuid.UUID, pid: uuid.UUID) -> dict[str, Any]:
        """One proposal of this user, as it is now."""
        async with self.sessionmaker() as db:
            await self._expire(db, user_id)
            return view(await self._get(db, user_id, pid))

    async def _replace_older(
        self, db: AsyncSession, made: list[AgentProposal]
    ) -> list[AgentProposal]:
        """A newer card for the same sheet, page or file takes the place of the ones still waiting:
        these cards do not run out by themselves, and two for one target contradict each other.
        Returns the replaced ones, for the caller to announce after its commit. Called last before
        that commit: a click on an old card waits for the rows this touches."""
        keys = {
            sheet_proposals.SHEET_EDIT: "id",
            kb_proposals.KB_CHANGE: "name",
            sheet_scope.SHEET_SCOPE: "days",  # the same for all: one card per person
            place_proposals.OPEN_PLACE: "path",  # none: the settings page of the node
        }
        for ext in extensions.installed():
            keys.update({c.kind: c.target for c in ext.cards if c.target})

        def target(p: AgentProposal) -> tuple[str, uuid.UUID | None, Any]:
            return p.kind, p.node_id, p.input.get(keys[p.kind])

        targets = {target(p) for p in made if p.kind in keys}
        if not targets:
            return []
        user_id, task_id = made[0].user_id, made[0].task_id
        # one run of a person at a time: two that finish together would not see each other's card
        # (neither is committed), and both would stay open
        await db.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(f"proposals:{user_id}", 0)))
        )
        waiting = await db.scalars(
            select(AgentProposal).where(
                AgentProposal.user_id == user_id,
                AgentProposal.kind.in_(keys),
                AgentProposal.status == "pending",
                AgentProposal.task_id.is_distinct_from(task_id),
            )
        )
        old = [p.id for p in waiting if target(p) in targets]
        if not old:
            return []
        # only what still waits: a click that was faster keeps its result
        return list(
            await db.scalars(
                update(AgentProposal)
                .where(
                    AgentProposal.id.in_(old),
                    AgentProposal.user_id == user_id,
                    AgentProposal.status == "pending",
                )
                .values(status="expired")
                .returning(AgentProposal)
                .execution_options(populate_existing=True)
            )
        )

    async def _expire(self, db: AsyncSession, user_id: uuid.UUID) -> None:
        await db.execute(
            update(AgentProposal)
            .where(
                AgentProposal.user_id == user_id,
                AgentProposal.status == "pending",
                AgentProposal.expires_at <= utcnow(),
            )
            .values(status="expired")
        )
        await db.commit()

    async def _get(self, db: AsyncSession, user_id: uuid.UUID, pid: uuid.UUID) -> AgentProposal:
        p = await db.scalar(
            select(AgentProposal).where(AgentProposal.id == pid, AgentProposal.user_id == user_id)
        )
        if p is None:
            raise ProposalError(404, "not_found", "unknown proposal")
        return p

    # --- the user decides -----------------------------------------------------------------

    async def refuse(self, user_id: uuid.UUID, pid: uuid.UUID) -> dict[str, Any]:
        async with self.sessionmaker() as db:
            await self._expire(db, user_id)
            res = await db.execute(
                update(AgentProposal)
                .where(
                    AgentProposal.id == pid,
                    AgentProposal.user_id == user_id,
                    AgentProposal.status == "pending",
                )
                .values(status="refused", decided_at=utcnow(), decided_by=user_id)
            )
            await db.commit()
            p = await self._get(db, user_id, pid)
            if res.rowcount == 0:
                raise ProposalError(409, "not_pending", f"this proposal is {p.status}")
            await self._note(db, p, f"Proposal refused: {p.capability} on {p.node_name}")
            self._announce(p)
            return view(p)

    async def execute(self, caller: Caller, pid: uuid.UUID) -> dict[str, Any]:
        """The one click. ``caller`` is the signed-in GUI user (the route refuses an API key)."""
        if not self.enabled:
            raise ProposalError(403, "proposals_off", "proposals are switched off on this hub")
        if caller.via != "gui":
            raise ProposalError(403, "gui_only", "only the signed-in user confirms a proposal")
        async with self.sessionmaker() as db:
            await self._expire(db, caller.user_id)
            p = await self._get(db, caller.user_id, pid)
            if p.status != "pending":
                raise ProposalError(409, "not_pending", f"this proposal is {p.status}")
            if p.kind == node_actions.NODE_ACTION and not caller.admin:
                # model actions act on the whole node (D134 8.1); the card stays for an admin
                raise ProposalError(403, "admin_only", "only an admin confirms a node action")
            if p.kind == place_proposals.OPEN_PLACE and not caller.admin:
                # the pages it opens are an admin's (the card has no deadline: the role may be gone)
                raise ProposalError(403, "admin_only", "only an admin opens a place on a machine")
            if extensions.is_card(p.kind) and extensions.card(p.kind) is None:
                # the card stays: it works again once the extension is back
                raise ProposalError(
                    409, "extension_missing", "the extension of this proposal is not installed"
                )
            # the knowledge base, the sheets and extensions live in the hub: no node
            nodeless = p.kind in HUB_KINDS or extensions.is_card(p.kind)
            if content_hash(p) != p.content_hash or (p.node_id is None and not nodeless):
                await db.execute(
                    update(AgentProposal).where(AgentProposal.id == pid).values(status="refused")
                )
                await db.commit()
                raise ProposalError(
                    409, "content_changed", "the proposal does not match its hash: not run"
                )
            # claim: exactly one click gets past this statement
            claimed = await db.execute(
                update(AgentProposal)
                .where(
                    AgentProposal.id == pid,
                    AgentProposal.user_id == caller.user_id,
                    AgentProposal.status == "pending",
                    AgentProposal.expires_at > utcnow(),
                )
                .values(status="running", decided_at=utcnow(), decided_by=caller.user_id)
            )
            await db.commit()
            if claimed.rowcount == 0:
                raise ProposalError(409, "not_pending", "this proposal was already decided")
            node_id, cap, task_id = p.node_id, p.capability, p.task_id
        self.publish(
            "agent_proposal",
            {
                "id": str(pid),
                "task_id": str(task_id) if task_id else None,
                "status": "running",
                "_user": str(caller.user_id),
            },
        )
        outcome: dict[str, Any]
        status = "executed"
        call_id: int | None = None
        try:
            run = await self._carry_out(caller, p)
            call_id = run.get("call_id")
            if run.get("ok"):
                outcome = {"ok": True, "output": run.get("output"), "at": run.get("at")}
            else:
                status = "failed"
                outcome = {"ok": False, "error": run.get("error")}
        except ToolError as exc:
            status, call_id = "failed", exc.call_id
            outcome = {"ok": False, "error": {"code": exc.code, "message": exc.message}}
        except Exception:  # the click happened: say that the outcome is unknown, never "not run"
            log.exception("proposal %s: executing failed unexpectedly", pid)
            status = "failed"
            outcome = {
                "ok": False,
                "error": {"code": "unknown", "message": "the outcome is unknown: check the node"},
            }
        async with self.sessionmaker() as db:
            await db.execute(
                update(AgentProposal)
                .where(AgentProposal.id == pid, AgentProposal.user_id == caller.user_id)
                .values(status=status, result=outcome, tool_call_id=call_id)
            )
            await db.commit()
            p = await self._get(db, caller.user_id, pid)
            verb = "executed" if status == "executed" else "failed"
            await self._note(db, p, f"Proposal {verb}: {p.capability} on {p.node_name}")
            self._announce(p)
            out = view(p)
        guide = _guide_id(cap, outcome)
        if guide and node_id is not None:
            self._follow(caller, pid, node_id, guide)
        return out

    async def _carry_out(self, caller: Caller, p: AgentProposal) -> dict[str, Any]:
        """Do what the claimed proposal ``p`` says, by its kind; every kind checks its own
        conditions again there."""
        node_id, given = p.node_id, dict(p.input)
        if p.kind == kb_proposals.KB_CHANGE:
            return await self._kb_change(caller, given, p.reason, p.task_id)
        if p.kind == sheet_proposals.SHEET_EDIT:
            # the sheet's text and the edits are checked again there (D83)
            return await sheet_proposals.apply(
                self.sessionmaker,
                caller.user_id,
                given,
                reason=p.reason,
                proposal_id=p.id,
                task_id=p.task_id,
            )
        if p.kind == sheet_scope.SHEET_SCOPE:
            scope = await sheet_scope.click(self.sessionmaker, caller.user_id, p.id, given)
            return {"ok": True, "output": scope}
        if (found := extensions.card(p.kind)) is not None:
            async with self.sessionmaker() as db:
                marked = p.task_id is not None and await screen_reads.task_marked(
                    db, caller.user_id, p.task_id
                )
            return await found[1].apply(self.sessionmaker, caller.user_id, given, marked)
        if node_id is None:  # refused before the claim; kept for the types
            raise ToolError(409, "content_changed", "the proposal names no node: not run")
        if p.kind == place_proposals.OPEN_PLACE:  # no machine is asked: the page goes there
            return place_proposals.opened(node_id, p.node_name, given)
        if p.kind == node_actions.NODE_ACTION:
            return await self._node_action(caller, node_id, p.capability, given)
        if p.kind == folder_releases.FOLDER_RELEASE:
            return await self._folder_release(caller, p.id, node_id, given, p.task_id, p.reason)
        return await self.tools.execute_confirmed(
            caller, node_id, p.capability, given, p.id, p.content_hash, p.task_id
        )

    async def _kb_change(
        self, caller: Caller, args: dict[str, Any], reason: str, task_id: uuid.UUID | None
    ) -> dict[str, Any]:
        """Write ONE confirmed change of the knowledge base, after :meth:`execute` checked owner,
        state, expiry and hash and claimed the row; the page's version and every check of a write
        are checked again in kb_proposals.apply."""
        async with self.sessionmaker() as db:
            user = await db.get(User, caller.user_id)
        who = user.name if user is not None else str(caller.user_id)
        language = user.language if user is not None else None
        confirmed = "bestätigt von" if language == "de" else "confirmed by"
        author = f"agent:admin, {confirmed} {who}"
        return await kb_proposals.apply(
            self.sessionmaker,
            caller.user_id,
            args,
            reason=reason,
            author=author,
            task_id=task_id,
        )

    async def _node_action(
        self, caller: Caller, node_id: uuid.UUID, action: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        """Send ONE confirmed node action (D134 S2), after :meth:`execute` checked owner, state,
        expiry and hash and claimed the row. Checked again here: it is still on the list, the
        node's whitelist allows it, and the hub's events still show the download running; the node
        then checks it as for the admin's own click. Written to the node's event log as that click
        is (``action``), with the proposal's owner as the one who clicked."""
        if action not in node_actions.ACTIONS:
            raise ToolError(403, "not_allowed", f"{action} is not an action a proposal may name")
        try:
            jsonschema.Draft202012Validator(node_actions.ACTIONS[action]["schema"]).validate(args)
        except jsonschema.ValidationError as exc:
            raise ToolError(
                422, "invalid_input", f"the input does not fit ({exc.message[:120]})"
            ) from exc
        async with self.sessionmaker() as db:
            node = await db.get(Node, node_id)
            allowed = node.config.get("allowed_actions", []) if node is not None else []
        if node is None:
            raise ToolError(404, "not_found", "unknown node")
        if action not in allowed:
            raise ToolError(403, "not_allowed", f"{action} is not allowed on this node")
        if action == node_actions.CANCEL and self.downloads is not None:
            model, kind = str(args.get("model")), node_actions.kind_of(args)
            if not await self.downloads.running(node_id, model, kind):
                raise ToolError(
                    409, "not_running", f"the download of {model} ({kind}) no longer runs"
                )
        sessions = self.tools.sessions
        try:
            result = await sessions.dispatch(
                node_id, action, args, self.settings.action_timeout_seconds
            )
        except NodeOffline as exc:
            raise ToolError(409, "node_offline", "node is not connected") from exc
        except NodeReadOnly as exc:
            raise ToolError(409, "upgrade_required", "node speaks an unsupported protocol") from exc
        except ActionTimeout as exc:
            raise ToolError(504, "timeout", "node did not answer in time") from exc
        if self.record_event is not None:
            try:
                await self.record_event(
                    node_id,
                    "action",
                    {
                        "name": action,
                        "args": args,
                        "user_id": str(caller.user_id),
                        "ok": result.get("ok"),
                        "error": result.get("error"),
                        "via": "proposal",
                    },
                )
            except Exception:  # the action happened; a failing log must not turn it into "failed"
                log.exception("proposal: could not record node action %s", action)
        if result.get("ok"):
            return {"ok": True, "output": result.get("result"), "at": utcnow().isoformat()}
        return {"ok": False, "error": result.get("error")}

    async def _folder_release(
        self,
        caller: Caller,
        pid: uuid.UUID,
        node_id: uuid.UUID,
        args: dict[str, Any],
        task_id: uuid.UUID | None,
        reason: str,
    ) -> dict[str, Any]:
        """Make ONE folder release (D137) after :meth:`execute` checked owner, state, expiry and
        hash and claimed the row. Checked again here: the person may still read files on the node
        (a grant taken back since the card fails), and the path rules."""
        if self.releases is None:
            raise ToolError(409, "releases_off", "folder releases are not available on this hub")
        async with self.sessionmaker() as db:
            grants = await self.tools.grants_of(db, caller.user_id, node_id)
            node = await db.get(Node, node_id)
        if node is None:
            raise ToolError(404, "not_found", "unknown node")
        if not granted(caller, grants, "files.read") or "files.read" not in node.config.get(
            "capabilities", []
        ):
            raise ToolError(403, "not_granted", "you may not read files on this node")
        try:
            out = await self.releases.create(
                caller.user_id, node_id, str(args.get("path", "")), reason, pid, task_id
            )
        except folder_releases.ReleaseError as exc:
            raise ToolError(exc.status, exc.code, exc.message) from exc
        return {"ok": True, "output": out, "at": utcnow().isoformat()}

    # --- a started guide (D131, #318) -------------------------------------------------------

    def _follow(self, caller: Caller, pid: uuid.UUID, node_id: uuid.UUID, guide: str) -> None:
        t = asyncio.create_task(self.follow_guide(caller, pid, node_id, guide))
        self._guides[pid] = t
        t.add_done_callback(lambda _: self._guides.pop(pid, None))

    async def follow_guide(
        self,
        caller: Caller,
        pid: uuid.UUID,
        node_id: uuid.UUID,
        guide: str,
        poll: float = GUIDE_POLL_SECONDS,
        limit: float = GUIDE_FOLLOW_SECONDS,
    ) -> None:
        """Read the guide's step events for its card until it ends. Each change is stored on the
        proposal (``result.guide``) and announced, so an open card follows the steps; the end
        becomes a line in the task's transcript. A read that fails is tried again a few times; the
        guide runs on in the helper whatever the hub sees."""
        events: list[dict[str, Any]] = []
        after, misses, why = 0, 0, ""
        loop = asyncio.get_running_loop()
        until = loop.time() + limit
        ended = False
        while not ended:
            if loop.time() > until:
                why = "the hub stopped following the guide"
                break
            await asyncio.sleep(poll)
            try:
                run = await self.tools.invoke(
                    caller,
                    node_id,
                    "desktop.guide_status",
                    {"guide": guide, "after": after},
                    quiet=True,
                )
            except ToolError as exc:
                run = {"ok": False, "error": {"code": exc.code, "message": exc.message}}
            except Exception:
                log.exception("proposal %s: reading the guide failed", pid)
                run = {"ok": False, "error": {"code": "error", "message": "reading failed"}}
            if not run.get("ok"):
                misses += 1
                if misses >= GUIDE_MISSES:
                    why = str((run.get("error") or {}).get("message") or "the guide cannot be read")
                    break
                continue
            misses = 0
            got = run.get("output")
            output: dict[str, Any] = got if isinstance(got, dict) else {}
            new = [e for e in output.get("events") or [] if isinstance(e, dict)]
            for e in new:
                if isinstance(e.get("n"), int) and e["n"] > after:
                    after = e["n"]
            ended = bool(output.get("ended"))
            if output.get("gone"):
                why = "the desktop helper no longer knows the guide"
            if new or ended:
                events = (events + new)[-GUIDE_EVENTS:]
                await self._store_guide(caller.user_id, pid, guide, events, ended, why)
        if not ended:
            await self._store_guide(caller.user_id, pid, guide, events, True, why)

    async def _store_guide(
        self,
        user_id: uuid.UUID,
        pid: uuid.UUID,
        guide: str,
        events: list[dict[str, Any]],
        ended: bool,
        why: str,
    ) -> None:
        async with self.sessionmaker() as db:
            p = await self._get(db, user_id, pid)
            result = dict(p.result or {})
            state: dict[str, Any] = {"id": guide, "events": events, "ended": ended}
            if why:
                state["why"] = why
            result["guide"] = state
            await db.execute(
                update(AgentProposal)
                .where(AgentProposal.id == pid, AgentProposal.user_id == user_id)
                .values(result=result)
            )
            await db.commit()
            p = await self._get(db, user_id, pid)
            if ended:
                await self._note(db, p, guide_summary(p.input, events, why))
            self._announce(p)

    async def guide_control(self, caller: Caller, pid: uuid.UUID, do: str) -> dict[str, Any]:
        """The card's Stop or Skip: only the signed-in person, only a guide of theirs that runs.
        It takes something away (a frame, a step), so it needs no proposal of its own."""
        if caller.via != "gui":
            raise ProposalError(403, "gui_only", "only the signed-in user stops or skips a guide")
        if do not in ("stop", "skip"):
            raise ProposalError(422, "invalid_input", "do: stop or skip")
        async with self.sessionmaker() as db:
            p = await self._get(db, caller.user_id, pid)
        guide = _guide_id(p.capability, p.result or {}) if p.status == "executed" else None
        if guide is None or p.node_id is None:
            raise ProposalError(409, "no_guide", "this proposal has no guide")
        if ((p.result or {}).get("guide") or {}).get("ended"):
            raise ProposalError(409, "guide_ended", "the guide is over")
        try:
            run = await self.tools.invoke(
                caller, p.node_id, "desktop.guide_control", {"guide": guide, "do": do}
            )
        except ToolError as exc:
            raise ProposalError(exc.status, exc.code, exc.message) from exc
        if not run.get("ok"):
            err = run.get("error") or {}
            raise ProposalError(
                502, str(err.get("code") or "error"), str(err.get("message") or "failed")
            )
        output = run.get("output")
        if isinstance(output, dict) and output.get("gone") and pid not in self._guides:
            # nobody follows this guide any more (the hub restarted) and the helper no longer
            # knows it: close the card, or it offers Stop and Skip for ever
            events = list(((p.result or {}).get("guide") or {}).get("events") or [])
            await self._store_guide(
                caller.user_id,
                pid,
                guide,
                events,
                True,
                "the desktop helper no longer knows the guide",
            )
        return {"ok": True, "output": output}

    @staticmethod
    async def _note(db: AsyncSession, p: AgentProposal, text: str) -> None:
        """The outcome becomes a line in the task's transcript (the steps of a finished task are
        still shown)."""
        if p.task_id is None:  # a manual proposal has no transcript; the audit log has the run
            return
        try:
            store = AgentStore(db, p.user_id)
            task = await store.get(p.task_id)
            if task is not None:
                await store.add_step(task, "note", {"text": text, "proposal": str(p.id)})
        except Exception:
            log.exception("could not note the outcome of proposal %s", p.id)


async def sweep_interrupted(sessionmaker: async_sessionmaker[AsyncSession]) -> int:
    """At startup: a card whose action was running when the hub died. The action may have happened
    or not, so the card ends as failed with "the outcome is unknown"; nothing runs it again."""
    async with sessionmaker() as db:
        rows = list(
            await db.scalars(
                update(AgentProposal)
                .where(AgentProposal.status == "running")
                .values(status="failed", result=CUT_OFF)
                .returning(AgentProposal)
            )
        )
        await db.commit()
        for p in rows:
            await ProposalService._note(
                db,
                p,
                f"Proposal cut off by a restart of the hub, outcome unknown: {p.capability} on "
                f"{p.node_name}",
            )
    return len(rows)


def _guide_id(cap: str, outcome: dict[str, Any]) -> str | None:
    """The id of the guide a run of ``desktop.guide`` started, or None."""
    if cap != GUIDE or not outcome.get("ok"):
        return None
    output = outcome.get("output")
    if not isinstance(output, dict) or not output.get("started"):
        return None
    guide = output.get("guide")
    return guide if isinstance(guide, str) and guide else None


def guide_summary(tool_input: dict[str, Any], events: list[dict[str, Any]], why: str) -> str:
    """The transcript's line when a guide is over: how many steps were done, and how it ended."""
    steps = tool_input.get("plan", {}).get("steps", []) if isinstance(tool_input, dict) else []
    last: dict[int, dict[str, Any]] = {}
    for e in events:
        if isinstance(e.get("step"), int):
            last[e["step"]] = e
    done = sum(1 for e in last.values() if e.get("state") == "done")
    text = f"Guide over: {done} of {len(steps)} steps done"
    end = next(
        (e for e in reversed(events) if e.get("state") not in ("active", "done", "skipped")), None
    )
    if end is not None:
        text += f"; step {int(end.get('step', 0)) + 1} {end.get('state')}"
        if end.get("reason"):
            text += f" ({end['reason']})"
    if why:
        text += f"; {why}"
    return text
