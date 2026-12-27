"""Mandates: the person's written release of one branch (PPH-05, 05d), the store side.

A mandate is made only by the person's click (``api/mandates.py``); nothing in this module is
reachable from an agent tool. It names one repository, one branch ``topcoat/*``, the actions it
covers, whether the hub may push that branch, and an expiry. An order that matches it exactly
(project, repository, branch, action, not expired, not revoked) is sent without a further click;
anything else waits for one. Every creation, use and revocation is a line of the Akte.
"""

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select

from topcoat_hub import clock
from topcoat_hub.models import Project, ProjectMandate
from topcoat_hub.project_base import (
    Invalid,
    NotFound,
    ProjectError,
    StoreBase,
    get_project,
    owned,
)

# what an order's mandate covers (the release of an order gives exactly these)
ORDER_ACTIONS = ("create_prototype", "fix")
# probe: the tries of an issue's investigation, a mandate of its own (issue_probes.py)
# workshop: the drafts of a large task's sub-tasks on its branch topcoat/v-<nr> (D110, vorhaben.py);
# a mandate of its own, never with another action and never with the push flag
WORKSHOP = "workshop"
# selftest: apply and test the drafts of one issue (fix_selftest.py, D144); a mandate of its own
SELFTEST = "selftest"
ACTIONS = (*ORDER_ACTIONS, "probe", WORKSHOP, SELFTEST)
# akten: the standing scope of one Ablage (D146): agents edit the entries of its open Akten and add
# reports without a card, each change with a reason. Target "akten", no repository, no branch; the
# mandate's project is the Ablage. Never one of the dev actions above.
AKTEN = "akten"
AKTEN_ACTIONS = ("akte_edit", "akte_report")
AKTEN_DAYS = 30
REASON_MAX = 300


class ScopeRefused(ProjectError):
    """A write that an Akten scope does not cover (or no longer does): nothing was written, and it
    becomes the card it is without a scope (D146)."""


DEFAULT_DAYS = 14
MAX_DAYS = 90
BRANCH_PREFIX = "topcoat/"


def mandate_view(m: ProjectMandate, now: datetime | None = None) -> dict[str, Any]:
    now = now or clock.hub_now()
    state = "revoked" if m.revoked_at else "expired" if m.expires_at <= now else "active"
    return {
        "id": str(m.id),
        "project_id": str(m.project_id),
        "chain_id": str(m.chain_id) if m.chain_id else None,
        "target": m.target,
        "actions": list(m.actions),
        "repo": m.repo,
        "branch": m.branch,
        "push": bool(m.push),
        "text": m.text,
        "expires_at": m.expires_at.isoformat(),
        "created_at": m.created_at.isoformat() if m.created_at else None,
        "revoked_at": m.revoked_at.isoformat() if m.revoked_at else None,
        "uses": m.uses,
        "last_used_at": m.last_used_at.isoformat() if m.last_used_at else None,
        "state": state,
        # what the card says a mandate does not cover, so the page never has to guess
        "not_covered": AKTEN_NOT_COVERED
        if m.target == AKTEN
        else [
            "other branches",
            "other repositories",
            "merging",
            "force pushes",
            "deploying",
        ],
    }


AKTEN_NOT_COVERED = [
    "deleting or archiving entries",
    "creating, moving, closing, reopening or merging Akten",
    "other Ablagen",
    "closed Akten",
]


def active(m: ProjectMandate, now: datetime | None = None) -> bool:
    return m.revoked_at is None and m.expires_at > (now or clock.hub_now())


def matches(m: ProjectMandate, repo: str, branch: str, action: str) -> bool:
    """Exactly this repository, exactly this branch, an action the mandate covers."""
    return m.repo == repo and m.branch == branch and action in (m.actions or [])


class MandateMixin(StoreBase):
    async def create_mandate(
        self,
        user_id: uuid.UUID,
        project_id: uuid.UUID,
        *,
        repo: str,
        branch: str,
        actions: list[str],
        push: bool = True,
        text: str = "",
        days: int = DEFAULT_DAYS,
        chain_id: uuid.UUID | None = None,
    ) -> ProjectMandate:
        repo, branch = repo.strip(), branch.strip()
        if not repo or len(repo) > 200:
            raise Invalid("a mandate names one repository")
        if not branch.startswith(BRANCH_PREFIX) or len(branch) > 200 or "*" in branch:
            raise Invalid("a mandate names one exact branch below topcoat/")
        if branch.endswith("/") or ".." in branch or any(c.isspace() for c in branch):
            raise Invalid("that is not a branch name")
        if not actions or not set(actions) <= set(ACTIONS):
            raise Invalid(f"a mandate covers {' and '.join(ACTIONS)}, nothing else")
        if WORKSHOP in actions and (push or len(set(actions)) > 1):
            raise Invalid("a workshop scope covers only the workshop and never pushes (D110)")
        if SELFTEST in actions and (push or len(set(actions)) > 1):
            raise Invalid("a self-test scope covers only testing and never pushes (D144)")
        if not 1 <= days <= MAX_DAYS:
            raise Invalid(f"a mandate runs 1 to {MAX_DAYS} days")
        async with self._sessionmaker() as db:
            project = await get_project(db, user_id, project_id, lock=True)
            now = clock.hub_now()
            mandate = ProjectMandate(
                id=uuid.uuid4(),
                user_id=user_id,
                application="project",
                project_id=project.id,
                chain_id=chain_id,
                target="dev",
                actions=sorted(set(actions)),
                repo=repo,
                branch=branch,
                push=push,
                text=text.strip()[:2000],
                expires_at=now + timedelta(days=days),
            )
            db.add(mandate)
            await db.flush()
            await self._record(
                db,
                user_id,
                project,
                "mandate.created",
                payload={
                    "mandate": str(mandate.id),
                    "repo": repo,
                    "branch": branch,
                    "actions": mandate.actions,
                    "push": push,
                    "expires_at": mandate.expires_at.isoformat(),
                },
            )
            await db.commit()
            await db.refresh(mandate)
            return mandate

    async def get_mandate(self, user_id: uuid.UUID, mandate_id: uuid.UUID) -> ProjectMandate:
        async with self._sessionmaker() as db:
            return await _mandate(db, user_id, mandate_id)

    async def mandates_of(self, user_id: uuid.UUID, project_id: uuid.UUID) -> list[ProjectMandate]:
        async with self._sessionmaker() as db:
            await get_project(db, user_id, project_id)
            rows = await db.scalars(
                select(ProjectMandate)
                .where(
                    ProjectMandate.user_id == user_id,
                    ProjectMandate.application == "project",
                    ProjectMandate.project_id == project_id,
                )
                .order_by(ProjectMandate.created_at.desc())
            )
            return list(rows)

    async def find_mandate(
        self, user_id: uuid.UUID, project_id: uuid.UUID, repo: str, branch: str, action: str
    ) -> ProjectMandate | None:
        """The active mandate this order matches exactly, if there is one."""
        async with self._sessionmaker() as db:
            rows = await db.scalars(
                select(ProjectMandate)
                .where(
                    ProjectMandate.user_id == user_id,
                    ProjectMandate.application == "project",
                    ProjectMandate.project_id == project_id,
                    ProjectMandate.repo == repo,
                    ProjectMandate.branch == branch,
                )
                .order_by(ProjectMandate.created_at.desc())
            )
            now = clock.hub_now()
            return next(
                (m for m in rows if active(m, now) and matches(m, repo, branch, action)), None
            )

    async def revoke_mandate(self, user_id: uuid.UUID, mandate_id: uuid.UUID) -> ProjectMandate:
        async with self._sessionmaker() as db:
            mandate, project = await _lock_mandate(db, user_id, mandate_id)
            if mandate.revoked_at is not None:
                return mandate
            if mandate.target == AKTEN:
                # the Ablage has one scope: taking it back leaves none in force, also when an
                # older one from before create_akten_scope replaced them is still active
                await self._end_akten_scopes(db, user_id, project)
            else:
                mandate.revoked_at = clock.hub_now()
                await self._record(
                    db, user_id, project, "mandate.revoked", payload={"mandate": str(mandate.id)}
                )
            await db.commit()
            await db.refresh(mandate)
            return mandate

    async def _end_akten_scopes(self, db: Any, user_id: uuid.UUID, ablage: Project) -> None:
        """Revoke every Akten scope of the (locked) Ablage that is not revoked yet, one line
        each."""
        rows = await db.scalars(
            select(ProjectMandate)
            .where(
                owned(ProjectMandate, user_id),
                ProjectMandate.project_id == ablage.id,
                ProjectMandate.target == AKTEN,
                ProjectMandate.revoked_at.is_(None),
            )
            .order_by(ProjectMandate.created_at)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        for row in list(rows):
            row.revoked_at = clock.hub_now()
            await self._record(
                db, user_id, ablage, "mandate.revoked", payload={"mandate": str(row.id)}
            )

    async def note_mandate(
        self, user_id: uuid.UUID, mandate_id: uuid.UUID, kind: str, payload: dict[str, Any]
    ) -> None:
        """A line about a mandate that is not a use (a push that was stopped, and why)."""
        async with self._sessionmaker() as db:
            mandate = await _mandate(db, user_id, mandate_id)
            project = await get_project(db, user_id, mandate.project_id, lock=True)
            await self._record(
                db, user_id, project, kind, payload={"mandate": str(mandate.id), **payload}
            )
            await db.commit()

    async def use_mandate(
        self,
        user_id: uuid.UUID,
        mandate_id: uuid.UUID,
        *,
        what: str,
        payload: dict[str, Any] | None = None,
    ) -> ProjectMandate:
        """Count one use and write the line (``mandate.used``: an order sent, a branch pushed).
        Refuses a mandate that is not active any more."""
        async with self._sessionmaker() as db:
            mandate, project = await _lock_mandate(db, user_id, mandate_id)
            if not active(mandate):
                raise Invalid("the mandate is revoked or expired")
            mandate.uses += 1
            mandate.last_used_at = clock.hub_now()
            await self._record(
                db,
                user_id,
                project,
                "mandate.used",
                payload={
                    "mandate": str(mandate.id),
                    "what": what,
                    "branch": mandate.branch,
                    "uses": mandate.uses,
                    **(payload or {}),
                },
            )
            await db.commit()
            return mandate


class AktenScopeMixin(MandateMixin):
    """The standing scope of one Ablage (D146). Made only by the person's click
    (``api/mandates.py``); an agent tool only finds and uses it."""

    async def create_akten_scope(
        self, user_id: uuid.UUID, ablage_id: uuid.UUID, *, text: str = "", days: int = AKTEN_DAYS
    ) -> ProjectMandate:
        if not 1 <= days <= MAX_DAYS:
            raise Invalid(f"a scope runs 1 to {MAX_DAYS} days")
        async with self._sessionmaker() as db:
            ablage = await get_project(db, user_id, ablage_id, lock=True)
            if ablage.parent_id is not None:
                raise Invalid("an Akten scope belongs to an Ablage, not to an Akte")
            await self._end_akten_scopes(db, user_id, ablage)  # one per Ablage (D146)
            now = clock.hub_now()
            mandate = ProjectMandate(
                id=uuid.uuid4(), user_id=user_id, application="project", project_id=ablage.id,
                target=AKTEN, actions=list(AKTEN_ACTIONS), repo="", branch="", push=False,
                text=text.strip()[:2000], expires_at=now + timedelta(days=days),
            )  # fmt: skip
            db.add(mandate)
            await db.flush()
            await self._record(
                db, user_id, ablage, "mandate.created",
                payload={
                    "mandate": str(mandate.id), "target": AKTEN, "actions": mandate.actions,
                    "expires_at": mandate.expires_at.isoformat(),
                },
            )  # fmt: skip
            await db.commit()
            await db.refresh(mandate)
            return mandate

    async def akten_scope_for(
        self, user_id: uuid.UUID, project_id: uuid.UUID | None
    ) -> ProjectMandate | None:
        """The active scope that covers a write into this project: the project is an open Akte
        (its parent is an Ablage) and that Ablage has an active Akten scope. None otherwise."""
        if project_id is None:
            return None
        async with self._sessionmaker() as db:
            ablage_id = await _open_ablage_of(db, user_id, project_id)
            if ablage_id is None:
                return None
            rows = await db.scalars(
                select(ProjectMandate)
                .where(
                    owned(ProjectMandate, user_id),
                    ProjectMandate.application == "project",
                    ProjectMandate.project_id == ablage_id,
                    ProjectMandate.target == AKTEN,
                )
                .order_by(ProjectMandate.created_at.desc())
            )
            now = clock.hub_now()
            return next((m for m in rows if active(m, now)), None)

    async def use_akten_scope(
        self,
        user_id: uuid.UUID,
        mandate_id: uuid.UUID,
        akte_id: uuid.UUID,
        *,
        what: str,
        reason: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        """Count one use and write it into the Akte's Verlauf with the agent's reason. Called in
        the transaction of the write itself, after it: the Akte and the scope are read again under
        their locks, so a scope taken back, an Akte moved or closed meanwhile rolls the write back
        (:class:`ScopeRefused`)."""
        async with self._sessionmaker() as db:
            akte = await get_project(db, user_id, akte_id, lock=True)
            mandate = await _mandate(db, user_id, mandate_id, lock=True)
            if not active(mandate) or mandate.target != AKTEN:
                raise ScopeRefused("the Akten scope is revoked or expired")
            if await _open_ablage_of(db, user_id, akte_id) != mandate.project_id:
                raise ScopeRefused("the Akte is not an open Akte of the scope's Ablage any more")
            mandate.uses += 1
            mandate.last_used_at = clock.hub_now()
            await self._record(
                db, user_id, akte, "mandate.used",
                payload={"mandate": str(mandate.id), "what": what, "uses": mandate.uses,
                         **(payload or {})},
                reason=reason,
            )  # fmt: skip
            await db.commit()


async def _open_ablage_of(db: Any, user_id: uuid.UUID, project_id: uuid.UUID) -> uuid.UUID | None:
    """The Ablage of an open Akte, when the Ablage is open too; None for anything else (an Ablage
    itself, a project deeper than an Akte, D138). Reads columns, never a row the session holds."""

    async def place(pid: uuid.UUID) -> Any:
        found = await db.execute(
            select(Project.parent_id, Project.status, Project.trashed_at).where(
                Project.id == pid, owned(Project, user_id)
            )
        )
        row = found.first()
        return None if row is None or row.status == "closed" or row.trashed_at else row

    akte = await place(project_id)
    if akte is None or akte.parent_id is None:
        return None
    ablage = await place(akte.parent_id)
    return akte.parent_id if ablage is not None and ablage.parent_id is None else None


def clean_reason(value: Any) -> str:
    """The agent's reason for a write under an Akten scope: one sentence, trimmed; empty when
    missing or not text."""
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:REASON_MAX]


async def _mandate(
    db: Any, user_id: uuid.UUID, mandate_id: uuid.UUID, *, lock: bool = False
) -> ProjectMandate:
    statement = select(ProjectMandate).where(
        ProjectMandate.id == mandate_id, owned(ProjectMandate, user_id)
    )
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    mandate = await db.scalar(statement)
    if mandate is None:
        raise NotFound("mandate")
    return mandate


async def _lock_mandate(
    db: Any, user_id: uuid.UUID, mandate_id: uuid.UUID
) -> tuple[ProjectMandate, Project]:
    """A mandate and its project for a change, the project locked first (project_base)."""
    found = await _mandate(db, user_id, mandate_id)
    project = await get_project(db, user_id, found.project_id, lock=True)
    return await _mandate(db, user_id, mandate_id, lock=True), project
