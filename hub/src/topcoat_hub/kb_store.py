"""The infrastructure knowledge base (D145): the person's own servers, networks and services,
kept in the hub as the one source the agents of Administration work from.

**One format everywhere.** A page is a Markdown text whose first two lines are its header::

    # node-storage — storage and Docker host
    name: node-storage · kind: profile · aliases: nas, array · depends on: node-hv ·
      verified: 2026-12-17 live · scope: open      (one line in the page)
    check: `mdcmd status`, `docker ps`

    The body ...

The GUI's editor, the API, the export and the agents read and write exactly this text; the header's
fields are kept in columns too, for the list and the lookup. ``kind`` is ``profile`` (one host or
service, its current state only), ``rule`` (a rule that holds system-wide), ``procedure`` (how a
recurring job is done) or ``decision`` (why something is as it is). ``verified`` says how far the
page can be trusted: ``live`` (read on the system on that day), ``confirmed`` (the person said so)
or ``doc`` (taken over unchecked).

**Like git.** Every write is a :class:`~topcoat_hub.models.KbChange` with author, kind and reason,
and one immutable :class:`~topcoat_hub.models.KbPageVersion` per page it wrote. A restore writes
the pages back as a change made them, as a change of its own. Nothing is ever rewritten.

**No secrets.** A text in which the secret filter (D19, ``memory_filter.check`` in its prose form)
finds a secret is refused, and the refusal names the page, the line and the rule, so the writer
replaces the value with a placeholder; nothing is dropped silently.

Personal (D20): every query is scoped by ``user_id``.
"""

import difflib
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub import memory_filter, screen_reads
from topcoat_hub.models import KbChange, KbPage, KbPageVersion

KINDS = ("profile", "rule", "procedure", "decision")
VERIFIED = ("live", "confirmed", "doc")
SCOPES = ("open", "people")
CHANGE_KINDS = ("edit", "import", "restore")
TEXT_MAX = 20_000
PROFILE_SOFT_MAX = 4_000  # a profile longer than this is a hint that it holds history
REASON_MAX = 500
AUTHOR_MAX = 120
PAGES_PER_CHANGE = 200
CORE_MAX_CHARS = 9_000  # the standing context of Administration stays small (~2k tokens)
STALE_DAYS = 90

_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,79}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TITLE = re.compile(r"^#[ \t]+(?P<t>\S.*?)[ \t#]*$")
_KEYS = {
    "name": "name",
    "kind": "kind",
    "aliases": "aliases",
    "alias": "aliases",
    "depends on": "depends_on",
    "depends": "depends_on",
    "verified": "verified",
    "scope": "scope",
}


class KbError(Exception):
    """A page or change the knowledge base refuses; ``code`` is stable for the API."""

    def __init__(self, code: str, message: str, page: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.page = page


@dataclass(frozen=True)
class Parsed:
    """A page's header fields and its whole text."""

    name: str
    kind: str
    title: str
    aliases: tuple[str, ...]
    depends_on: tuple[str, ...]
    verified_on: str | None
    verified_how: str
    scope: str
    text: str
    warnings: tuple[str, ...] = field(default=())


def _split_list(value: str) -> tuple[str, ...]:
    out: list[str] = []
    for item in value.split(","):
        item = item.strip().lower()
        if item and item not in out:
            out.append(item)
    return tuple(out)


def _verified(value: str, name: str) -> tuple[str | None, str]:
    parts = value.split()
    if len(parts) == 1 and parts[0] in VERIFIED:
        day, how = None, parts[0]
    elif len(parts) == 2 and _DATE.match(parts[0]) and parts[1] in VERIFIED:
        day, how = parts[0], parts[1]
    else:
        raise KbError(
            "bad_header",
            f"'verified: {value}' is not 'YYYY-MM-DD live|confirmed|doc' or 'doc'",
            name,
        )
    if day is not None:
        try:
            date.fromisoformat(day)
        except ValueError as exc:
            raise KbError("bad_header", f"'{day}' is no date", name) from exc
    if how in ("live", "confirmed") and day is None:
        raise KbError("bad_header", f"'verified: {how}' needs the day it was checked", name)
    return day, how


def parse(text: str) -> Parsed:
    """Read a page's header. Raises :class:`KbError` with what is wrong, never guesses."""
    text = text.replace("\r\n", "\n").strip("\n") + "\n"
    lines = text.split("\n")
    title_match = _TITLE.match(lines[0]) if lines else None
    if title_match is None:
        raise KbError("bad_header", "the first line must be the title: '# <title>'")
    title = title_match.group("t").strip()[:200]
    if len(lines) < 2 or not lines[1].strip():
        raise KbError("bad_header", "the second line must be the header: 'name: … · kind: …'")
    fields: dict[str, str] = {}
    for part in lines[1].split("·"):
        if not part.strip():
            continue
        key, sep, value = part.partition(":")
        key = key.strip().lower()
        if not sep or key not in _KEYS:
            raise KbError("bad_header", f"unknown header field '{part.strip()}'")
        fields[_KEYS[key]] = value.strip()
    name = fields.get("name", "").strip().lower()
    if not _NAME.match(name):
        raise KbError("bad_name", f"'{name}' is no page name (a-z, 0-9, '-', at most 80)")
    kind = fields.get("kind", "").strip().lower()
    if kind not in KINDS:
        raise KbError("bad_header", f"kind must be one of {', '.join(KINDS)}", name)
    scope = (fields.get("scope") or "open").strip().lower()
    if scope not in SCOPES:
        raise KbError("bad_header", f"scope must be one of {', '.join(SCOPES)}", name)
    verified_on, verified_how = _verified(fields.get("verified") or "doc", name)
    aliases = tuple(a for a in _split_list(fields.get("aliases", "")) if a != name)
    depends = _split_list(fields.get("depends_on", ""))
    for dep in depends:
        if not _NAME.match(dep):
            raise KbError("bad_header", f"'depends on: {dep}' is no page name", name)
    if len(text) > TEXT_MAX:
        raise KbError("too_long", f"the page has {len(text)} characters, at most {TEXT_MAX}", name)
    warnings: list[str] = []
    if kind == "profile" and len(text) > PROFILE_SOFT_MAX:
        warnings.append(
            f"{name}: a profile of {len(text)} characters — does it hold history? "
            "Keep the current state only."
        )
    return Parsed(
        name, kind, title, aliases, depends, verified_on, verified_how, scope, text, tuple(warnings)
    )


_PATH_SEGMENT_MAX = 24


def _path_like(token: str) -> bool:
    """A long run of path characters made of short segments (``/mnt/disk4/admin/backup-x``) is a
    path, not a key: a base64 key that happens to hold a ``/`` has long segments between them."""
    parts = [p for p in token.split("/") if p]
    return "/" in token and len(parts) > 1 and all(len(p) <= _PATH_SEGMENT_MAX for p in parts)


def _check(text: str) -> str | None:
    """The secret filter in its prose form, except that a long token which is only a path does
    not count (infrastructure notes are full of paths)."""
    rule = memory_filter.check(text, prose=True)
    if rule != "long_token":
        return rule
    tokens = memory_filter._LONG_TOKEN.findall(text)
    if tokens and all(_path_like(t) for t in tokens):
        return memory_filter.check(memory_filter._LONG_TOKEN.sub(" ", text), prose=True)
    return rule


def secret_in(text: str) -> tuple[int, str] | None:
    """The first line (1-based) and rule where the secret filter finds a secret, or None. Lines
    are checked one by one and then in neighbouring pairs ("Passwort:" / value on the next line)."""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        rule = _check(line) if line.strip() else None
        if rule:
            return i + 1, rule
    for i in range(len(lines) - 1):
        pair = lines[i] + "\n" + lines[i + 1]
        if lines[i].strip() and lines[i + 1].strip():
            rule = _check(pair)
            if rule:
                return i + 1, rule
    rule = _check(text)
    return (0, rule) if rule else None


def diff_lines(old: str, new: str) -> list[str]:
    """A unified diff of two texts of a page, without the file header lines."""
    out = difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=2)
    return list(out)[2:]


def _clean_reason(reason: str) -> str:
    reason = " ".join((reason or "").split())[:REASON_MAX]
    if not reason:
        raise KbError("no_reason", "a change needs a reason")
    return reason


def stale(page: KbPage, today: date | None = None) -> bool:
    """Is the page unchecked (``doc``) or checked longer ago than ``STALE_DAYS``?"""
    if page.verified_how == "doc" or not page.verified_on:
        return True
    today = today or datetime.now(UTC).date()
    try:
        return (today - date.fromisoformat(page.verified_on)).days > STALE_DAYS
    except ValueError:
        return True


_Planned = tuple[KbPage | None, Parsed | None, str]


def _vetted(text: str, name: str) -> Parsed:
    """A page's text parsed and checked: the name the request gives is the header's, and the
    secret filter finds nothing (else a refusal that names the line and the rule)."""
    parsed = parse(text)
    if name and name != parsed.name:
        raise KbError("name_mismatch", f"the header says '{parsed.name}', not '{name}'", name)
    found = secret_in(parsed.text)
    if found:
        line, rule = found
        where = f"line {line}" if line else "the text"
        raise KbError(
            "secret",
            f"{parsed.name}: {where} holds what the secret filter calls '{rule}'; replace the "
            "value with a placeholder (secrets never go into the knowledge base)",
            parsed.name,
        )
    return parsed


@dataclass
class Edit:
    """One page of a change: its new text, or its deletion. ``screen_read``: whether the text
    carries the screen-read mark (D131); None keeps what the page it replaces has."""

    name: str
    text: str | None = None
    delete: bool = False
    screen_read: bool | None = None


class KbStore:
    """The knowledge base of one person."""

    def __init__(self, db: AsyncSession, user_id: uuid.UUID) -> None:
        self.db = db
        self.user_id = user_id

    # ---- reading -------------------------------------------------------------------------------

    async def pages(self, kind: str | None = None, deleted: bool = False) -> list[KbPage]:
        q = select(KbPage).where(KbPage.user_id == self.user_id)
        if not deleted:
            q = q.where(KbPage.deleted.is_(False))
        if kind:
            q = q.where(KbPage.kind == kind)
        rows = (await self.db.execute(q.order_by(KbPage.kind, KbPage.name))).scalars().all()
        return list(rows)

    async def page(self, name: str, *, lock: bool = False) -> KbPage | None:
        q = select(KbPage).where(KbPage.user_id == self.user_id, KbPage.name == name.lower())
        if lock:
            q = q.with_for_update()
        return (await self.db.execute(q)).scalar_one_or_none()

    async def lookup(self, term: str) -> KbPage | None:
        """The live page whose name or one of whose aliases is ``term`` (case ignored)."""
        term = " ".join(term.lower().split())
        if not term:
            return None
        found = await self.page(term)
        if found is not None and not found.deleted:
            return found
        for page in await self.pages():
            if term in page.aliases:
                return page
        return None

    async def dependents(self, name: str) -> list[str]:
        """The live pages that name ``name`` under ``depends on``."""
        return [p.name for p in await self.pages() if name in p.depends_on]

    async def versions(self, page: KbPage) -> list[KbPageVersion]:
        q = (
            select(KbPageVersion)
            .where(KbPageVersion.page_id == page.id)
            .order_by(KbPageVersion.number.desc())
        )
        return list((await self.db.execute(q)).scalars().all())

    async def change(self, change_id: int) -> KbChange | None:
        row = await self.db.get(KbChange, change_id)
        return row if row is not None and row.user_id == self.user_id else None

    async def history(self, name: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        """The changes, newest first, each with the diff of every page it wrote (only the changes
        that wrote ``name`` when one is given)."""
        q = select(KbChange).where(KbChange.user_id == self.user_id)
        if name:
            page = await self.page(name)
            if page is None:
                return []
            sub = select(KbPageVersion.change_id).where(KbPageVersion.page_id == page.id)
            q = q.where(KbChange.id.in_(sub))
        changes = (
            (await self.db.execute(q.order_by(KbChange.id.desc()).limit(limit))).scalars().all()
        )
        out = []
        for change in changes:
            out.append(
                {
                    "id": change.id,
                    "at": change.at,
                    "author": change.author,
                    "kind": change.kind,
                    "reason": change.reason,
                    "pages": await self._change_pages(change.id, only=name),
                }
            )
        return out

    async def _change_pages(self, change_id: int, only: str | None = None) -> list[dict[str, Any]]:
        q = (
            select(KbPageVersion, KbPage.name)
            .join(KbPage, KbPage.id == KbPageVersion.page_id)
            .where(KbPageVersion.change_id == change_id)
            .order_by(KbPage.name)
        )
        out = []
        for version, page_name in (await self.db.execute(q)).all():
            if only and page_name != only:
                continue
            before = await self._version(version.page_id, version.number - 1)
            old = before.content if before is not None and not before.deleted else ""
            new = "" if version.deleted else version.content
            out.append(
                {
                    "name": page_name,
                    "version": version.number,
                    "deleted": version.deleted,
                    "created": before is None or before.deleted,
                    "diff": diff_lines(old, new),
                }
            )
        return out

    async def _version(self, page_id: uuid.UUID, number: int) -> KbPageVersion | None:
        if number < 1:
            return None
        q = select(KbPageVersion).where(
            KbPageVersion.page_id == page_id, KbPageVersion.number == number
        )
        return (await self.db.execute(q)).scalar_one_or_none()

    # ---- writing -------------------------------------------------------------------------------

    async def apply(
        self, edits: list[Edit], *, reason: str, author: str, kind: str = "edit"
    ) -> tuple[KbChange | None, list[str]]:
        """Write the edits as one change. Returns the change (None when nothing changed) and the
        warnings. Everything is checked before anything is written; the caller commits."""
        reason = _clean_reason(reason)
        author = " ".join((author or "").split())[:AUTHOR_MAX] or "unknown"
        if kind not in CHANGE_KINDS:
            raise KbError("bad_kind", f"kind must be one of {', '.join(CHANGE_KINDS)}")
        if not edits:
            raise KbError("empty", "a change needs at least one page")
        if len(edits) > PAGES_PER_CHANGE:
            raise KbError("too_many", f"at most {PAGES_PER_CHANGE} pages in one change")
        planned, warnings = await self._plan(edits)
        if not planned:
            return None, warnings
        change = KbChange(user_id=self.user_id, author=author, kind=kind, reason=reason)
        self.db.add(change)
        await self.db.flush()
        given = {(e.name or "").strip().lower(): e.screen_read for e in edits}
        for current, parsed, name in planned:
            marked = given.get(name)
            if marked is None:
                marked = await self._marked(current)
            await self._write(change.id, current, parsed, name, marked)
        await self.db.flush()
        return change, warnings

    async def check(self, edits: list[Edit]) -> tuple[list[_Planned], list[str]]:
        """What :meth:`apply` would write, each page with the one it replaces, checked as for a
        write (a proposal, kb_proposals.py); nothing is written. Raises KbError as apply does."""
        return await self._plan(edits)

    async def _plan(self, edits: list[Edit]) -> tuple[list[_Planned], list[str]]:
        """Every edit checked (header, name, secrets, duplicates, deletions, aliases) before
        anything is written; an unchanged page is left out."""
        planned: list[_Planned] = []
        seen: set[str] = set()
        warnings: list[str] = []
        for edit in edits:
            name = (edit.name or "").strip().lower()
            parsed: Parsed | None = None
            if not edit.delete:
                parsed = _vetted(edit.text or "", name)
                name = parsed.name
                warnings += parsed.warnings
            if name in seen:
                raise KbError("duplicate", f"'{name}' twice in one change", name)
            seen.add(name)
            current = await self.page(name)
            if edit.delete:
                if current is None or current.deleted:
                    raise KbError("not_found", f"no page '{name}' to delete", name)
            elif (
                parsed is not None
                and current is not None
                and not current.deleted
                and current.content == parsed.text
            ):
                continue  # unchanged: not part of the change
            planned.append((current, parsed, name))
        warnings += await self._alias_clashes([p for _, p, _ in planned if p is not None])
        return planned, warnings

    async def _marked(self, page: KbPage | None) -> bool:
        """Does the live page carry the screen-read mark (D131)? A page written anew after its
        deletion starts without the old text."""
        if page is None or page.deleted:
            return False
        version = await self._version(page.id, page.version)
        return version is not None and version.screen_read

    async def _write(
        self,
        change_id: int,
        current: KbPage | None,
        parsed: Parsed | None,
        name: str,
        marked: bool,
    ) -> None:
        """One page of a change: its new version (or its deletion) and the row as it stands."""
        now = datetime.now(UTC)
        if parsed is None:
            if current is None:  # checked in _plan: a deletion needs a page
                raise KbError("not_found", f"no page '{name}' to delete", name)
            current.deleted = True
            current.version += 1
            current.updated_at = now
            self.db.add(
                KbPageVersion(
                    page_id=current.id,
                    change_id=change_id,
                    number=current.version,
                    content="",
                    deleted=True,
                    screen_read=marked,
                )
            )
            return
        if current is None:
            current = KbPage(user_id=self.user_id, name=name, version=0)
            self.db.add(current)
        self._fill(current, parsed)
        current.deleted = False
        current.version = (current.version or 0) + 1
        current.updated_at = now
        await self.db.flush()
        self.db.add(
            KbPageVersion(
                page_id=current.id,
                change_id=change_id,
                number=current.version,
                content=parsed.text,
                screen_read=marked,
            )
        )

    @staticmethod
    def _fill(row: KbPage, parsed: Parsed) -> None:
        row.kind = parsed.kind
        row.title = parsed.title
        row.aliases = list(parsed.aliases)
        row.depends_on = list(parsed.depends_on)
        row.verified_on = parsed.verified_on
        row.verified_how = parsed.verified_how
        row.scope = parsed.scope
        row.content = parsed.text

    async def _alias_clashes(self, incoming: list[Parsed]) -> list[str]:
        """An alias must lead to one page: refuse one that is another page's name or alias."""
        taken: dict[str, str] = {}
        incoming_names = {p.name for p in incoming}
        for page in await self.pages():
            if page.name in incoming_names:
                continue
            taken[page.name] = page.name
            for alias in page.aliases:
                taken.setdefault(alias, page.name)
        for p in incoming:
            owner = taken.get(p.name)
            if owner and owner != p.name:
                raise KbError("alias_taken", f"'{p.name}' is already an alias of '{owner}'", p.name)
            taken[p.name] = p.name
        for p in incoming:
            for alias in p.aliases:
                owner = taken.get(alias)
                if owner and owner != p.name:
                    raise KbError(
                        "alias_taken", f"{p.name}: '{alias}' already leads to '{owner}'", p.name
                    )
                taken[alias] = p.name
        known = {p.name for p in await self.pages()} | incoming_names
        return [
            f"{p.name}: depends on '{dep}', which has no page yet"
            for p in incoming
            for dep in p.depends_on
            if dep not in known
        ]

    async def restore(self, change_id: int, *, author: str) -> tuple[KbChange | None, list[str]]:
        """Write every page of that change back as the change left it, as a new change."""
        change = await self.change(change_id)
        if change is None:
            raise KbError("not_found", f"no change {change_id}")
        q = (
            select(KbPageVersion, KbPage.name)
            .join(KbPage, KbPage.id == KbPageVersion.page_id)
            .where(KbPageVersion.change_id == change_id)
        )
        edits = []
        for version, name in (await self.db.execute(q)).all():
            page = await self.page(name)
            if version.deleted:
                if page is not None and not page.deleted:
                    edits.append(Edit(name=name, delete=True))
            else:
                edits.append(Edit(name=name, text=version.content, screen_read=version.screen_read))
        if not edits:
            return None, []
        return await self.apply(
            edits,
            reason=f"restore: the pages as change {change_id} left them ({change.reason[:200]})",
            author=author,
            kind="restore",
        )

    # ---- what the agents and the export read ---------------------------------------------------

    async def core(self) -> str:
        """The standing context of Administration (D145), built from the pages without a model:
        every host and service in one line, the dependencies, the system-wide rules. Small by
        design; whatever does not fit is named, not cut silently. A page with the screen-read
        mark (D131) is only named: a run that needs it reads it by name, and carries the mark from
        then on; the core alone marks no run."""
        everything = await self.pages()
        if not everything:
            return ""
        marked = await screen_reads.kb_marked(self.db, self.user_id, [p.name for p in everything])
        pages = [p for p in everything if p.name not in marked]
        out = ["Infrastructure (knowledge base; a profile holds the details, read it by name):"]
        for p in pages:
            if p.kind != "profile":
                continue
            line = f"- {p.name}: {_short_title(p)}"
            if p.aliases:
                line += f" (also: {', '.join(p.aliases)})"
            if p.depends_on:
                line += f"; depends on {', '.join(p.depends_on)}"
            line += f"; verified {p.verified_on or '-'} {p.verified_how}"
            out.append(line)
        rules = [p for p in everything if p.kind == "rule"]
        if rules:
            out.append("Rules that hold everywhere:")
            for p in rules:
                if p.name in marked:
                    out.append(f"- {p.name}: read this rule by name before you act")
                    continue
                body = _first_paragraph(p.content)
                out.append(f"- {p.title}" + (f": {body}" if body else ""))
        others = [p.name for p in pages if p.kind in ("procedure", "decision")]
        if others:
            out.append("Procedures and decisions (read by name): " + ", ".join(others))
        more = [p.name for p in everything if p.name in marked and p.kind != "rule"]
        if more:
            out.append("More pages (read by name): " + ", ".join(more))
        text = "\n".join(out)
        if len(text) > CORE_MAX_CHARS:
            cut = text[:CORE_MAX_CHARS].rsplit("\n", 1)[0]
            text = cut + "\n(more pages than fit here: look them up by name)"
        return text

    async def export(self) -> dict[str, str]:
        """Every live page as a file ``<kind>/<name>.md`` (the emergency read path, D145)."""
        return {f"{p.kind}/{p.name}.md": p.content for p in await self.pages()}

    async def count(self) -> int:
        q = select(func.count(KbPage.id)).where(
            KbPage.user_id == self.user_id, KbPage.deleted.is_(False)
        )
        return int((await self.db.execute(q)).scalar_one())


def _short_title(page: KbPage) -> str:
    """The title without a leading repetition of the page's name (``node-storage — NAS`` →
    ``NAS``): the core names the page already."""
    head, sep, rest = page.title.partition(" — ")
    return rest.strip() if sep and head.strip().lower() == page.name else page.title


def _first_paragraph(text: str, limit: int = 300) -> str:
    """The body's first paragraph in one line (after the two header lines and a ``check:``)."""
    lines = text.split("\n")[2:]
    para: list[str] = []
    for line in lines:
        s = line.strip()
        if not s:
            if para:
                break
            continue
        if s.lower().startswith(("check:", "prüfen:")) and not para:
            continue
        para.append(s)
    joined = " ".join(para)
    return joined if len(joined) <= limit else joined[: limit - 1].rstrip() + "…"
