"""Ablagen and Akten (D138 step 1): the default Ablagen, the depth rule's flag and links between
Akten.

In the surface a top-level project is an *Ablage* and a project directly below one is an *Akte*;
code, API and database keep ``project``. An Akte never holds an Akte (the store refuses it, see
``ProjectStore.create_project`` and ``update_project``); an Akte that builds on or refers to another
is *linked* here instead. A link is versioned like a node relation: ending it sets ``valid_to``, and
each change is a line in the Verlauf (``project_events``) of both projects, tied by one
``group_id``.

The default Ablagen are set up once per person, the first time their projects are listed after
this change: the mark ``users.ablagen_seeded_at`` is set in the same transaction, so a deleted
default Ablage does not come back, and a name the person already uses is skipped.
"""

import uuid
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub.clock import hub_now
from topcoat_hub.models import Conversation, Project, ProjectEvent, ProjectLink, User
from topcoat_hub.project_base import (
    APPLICATION,
    Invalid,
    NotFound,
    StoreBase,
    flush,
    get_project,
    give_short_name,
    lock_projects,
    owned,
)
from topcoat_hub.project_events import SYSTEM, EventLog

LINK_KINDS = ("builds_on", "refers_to")
MAX_OPEN_LINKS = 200
MAX_LINKED_CONVERSATIONS = 100

# the default Ablagen in the person's language (D138, Lu's answer 2); unknown languages get English
DEFAULT_ABLAGEN: dict[str, tuple[str, ...]] = {
    "en": ("Homelab", "Media", "PC", "Research", "Development", "General"),
    "de": ("Homelab", "Medien", "PC", "Recherche", "Entwicklung", "Allgemein"),
}


def default_names(language: str | None) -> tuple[str, ...]:
    return DEFAULT_ABLAGEN.get((language or "en")[:2].lower(), DEFAULT_ABLAGEN["en"])


def too_deep(projects: list[Project]) -> set[uuid.UUID]:
    """The projects that sit deeper than Ablage/Akte (their parent has a parent). They were made
    before D138 and are left where they are; the surface flags them (Lu's answer 3)."""
    parent_of = {p.id: p.parent_id for p in projects}
    return {
        p.id for p in projects if p.parent_id is not None and parent_of.get(p.parent_id) is not None
    }


class LinkMixin(StoreBase):
    # --- default Ablagen --------------------------------------------------------------------------

    async def seed_ablagen(self, user_id: uuid.UUID) -> list[Project]:
        """Set up the default Ablagen for the person once. Returns the Ablagen made now (empty when
        the person had them already). Safe against two calls at once: only the call that sets the
        mark seeds."""
        async with self._sessionmaker() as db:
            language = await db.scalar(
                update(User)
                .where(User.id == user_id, User.ablagen_seeded_at.is_(None))
                .values(ablagen_seeded_at=hub_now())
                .returning(func.coalesce(User.language, "en"))
            )
            if language is None:  # seeded before, or no such person
                await db.rollback()
                return []
            taken = {
                t.casefold()
                for t in await db.scalars(select(Project.title).where(owned(Project, user_id)))
            }
            made: list[Project] = []
            for title in default_names(language):
                if title.casefold() in taken:
                    continue
                project = Project(
                    id=uuid.uuid4(),
                    user_id=user_id,
                    application=APPLICATION,
                    title=title,
                    description="",
                    status="active",
                    scope={},
                    next_child=0,
                    revision=1,
                    favorite=False,
                )
                await give_short_name(db, project)
                db.add(project)
                await flush(db, "a project with this title exists")
                await EventLog.record(
                    db,
                    user_id,
                    project,
                    "project.seeded",
                    payload={"title": title},
                    actor=SYSTEM,
                )
                made.append(project)
            await db.commit()
            return made

    async def deep_project_ids(self, user_id: uuid.UUID) -> set[uuid.UUID]:
        """The person's projects that sit deeper than Ablage/Akte (see :func:`too_deep`)."""
        async with self._sessionmaker() as db:
            projects = list(await db.scalars(select(Project).where(owned(Project, user_id))))
            return too_deep(projects)

    # --- links ------------------------------------------------------------------------------------

    async def link_projects(
        self, user_id: uuid.UUID, from_id: uuid.UUID, to_id: uuid.UUID, kind: str
    ) -> ProjectLink:
        """``from_id`` builds on / refers to ``to_id``. Both are the person's, neither in the
        trash."""
        if kind not in LINK_KINDS:
            raise Invalid(f"kind must be one of {', '.join(LINK_KINDS)}")
        if from_id == to_id:
            raise Invalid("a project cannot be linked to itself")
        async with self._sessionmaker() as db:
            projects = await lock_projects(db, user_id, [from_id, to_id])
            source, target = projects[from_id], projects[to_id]
            if source.trashed_at is not None or target.trashed_at is not None:
                raise Invalid("a project in the trash cannot be linked; restore it first")
            existing = await db.scalar(
                select(ProjectLink.id).where(
                    ProjectLink.user_id == user_id,
                    ProjectLink.from_id == from_id,
                    ProjectLink.to_id == to_id,
                    ProjectLink.kind == kind,
                    ProjectLink.valid_to.is_(None),
                )
            )
            if existing is not None:
                raise Invalid("this link exists")
            if len(await self._open_links(db, user_id, from_id)) >= MAX_OPEN_LINKS:
                raise Invalid(f"a project has at most {MAX_OPEN_LINKS} open links")
            link = ProjectLink(
                id=uuid.uuid4(),
                user_id=user_id,
                from_id=from_id,
                to_id=to_id,
                kind=kind,
                valid_from=hub_now(),
            )
            db.add(link)
            await flush(db, "this link exists")
            await self._link_lines(db, user_id, "project.linked", link, source, target)
            await db.commit()
            return link

    async def end_project_link(self, user_id: uuid.UUID, link_id: uuid.UUID) -> ProjectLink:
        """End a link: it stays in the history with the time it stopped to hold."""
        async with self._sessionmaker() as db:
            link = await db.scalar(
                select(ProjectLink).where(ProjectLink.id == link_id, ProjectLink.user_id == user_id)
            )
            if link is None:
                raise NotFound("link")
            projects = await lock_projects(db, user_id, [link.from_id, link.to_id])
            source, target = projects[link.from_id], projects[link.to_id]
            await db.refresh(link)  # under the locks
            if link.valid_to is not None:
                raise NotFound("link")
            link.valid_to = hub_now()
            await self._link_lines(db, user_id, "project.unlinked", link, source, target)
            await db.commit()
            return link

    async def links_of(
        self, user_id: uuid.UUID, project_id: uuid.UUID, *, include_ended: bool = False
    ) -> list[tuple[ProjectLink, Project]]:
        """The links a project takes part in (either side), each with the project on the other
        side."""
        async with self._sessionmaker() as db:
            await get_project(db, user_id, project_id)
            statement = select(ProjectLink).where(
                ProjectLink.user_id == user_id,
                or_(ProjectLink.from_id == project_id, ProjectLink.to_id == project_id),
            )
            if not include_ended:
                statement = statement.where(ProjectLink.valid_to.is_(None))
            out: list[tuple[ProjectLink, Project]] = []
            for link in await db.scalars(statement.order_by(ProjectLink.valid_from)):
                far = link.to_id if link.from_id == project_id else link.from_id
                other = await db.scalar(
                    select(Project).where(Project.id == far, owned(Project, user_id))
                )
                if other is not None:
                    out.append((link, other))
            return out

    async def _open_links(
        self, db: AsyncSession, user_id: uuid.UUID, project_id: uuid.UUID
    ) -> list[uuid.UUID]:
        return list(
            await db.scalars(
                select(ProjectLink.id).where(
                    ProjectLink.user_id == user_id,
                    ProjectLink.valid_to.is_(None),
                    or_(ProjectLink.from_id == project_id, ProjectLink.to_id == project_id),
                )
            )
        )

    async def _link_lines(
        self,
        db: AsyncSession,
        user_id: uuid.UUID,
        kind: str,
        link: ProjectLink,
        source: Project,
        target: Project,
    ) -> None:
        group = uuid.uuid4()
        payload = {
            "link_id": str(link.id),
            "kind": link.kind,
            "from": {"id": str(source.id), "title": source.title},
            "to": {"id": str(target.id), "title": target.title},
        }
        for project in (source, target):
            await self._record(db, user_id, project, kind, payload=payload, group_id=group)

    # --- linked conversations (D138 step 2) ------------------------------------------------------

    async def linked_conversations(
        self, user_id: uuid.UUID, project_id: uuid.UUID
    ) -> list[dict[str, Any]]:
        """The person's conversations that caused lines in this project's Verlauf, the most recent
        first: id, title, how many lines and the time of the last. A conversation deleted since is
        left out (its lines keep the id)."""
        async with self._sessionmaker() as db:
            await get_project(db, user_id, project_id)
            rows = (
                await db.execute(
                    select(
                        ProjectEvent.conversation_id,
                        func.count().label("lines"),
                        func.max(ProjectEvent.at).label("last_at"),
                    )
                    .where(
                        ProjectEvent.user_id == user_id,
                        ProjectEvent.application == APPLICATION,
                        ProjectEvent.project_id == project_id,
                        ProjectEvent.conversation_id.is_not(None),
                    )
                    .group_by(ProjectEvent.conversation_id)
                    .order_by(func.max(ProjectEvent.at).desc())
                    .limit(MAX_LINKED_CONVERSATIONS)
                )
            ).all()
            titles = {
                c.id: (c.title, c.application)
                for c in await db.scalars(
                    select(Conversation).where(
                        Conversation.user_id == user_id,
                        Conversation.id.in_([r.conversation_id for r in rows]),
                    )
                )
            }
            return [
                {
                    "id": str(r.conversation_id),
                    "title": titles[r.conversation_id][0],
                    "application": titles[r.conversation_id][1],
                    "lines": int(r.lines),
                    "last_at": r.last_at.isoformat(),
                }
                for r in rows
                if r.conversation_id in titles
            ]
