"""how a task is run, as a checked column (X2 step 1)

Revision ID: tr01_task_run
Revises: rr01_run_record
Create Date: 2026-11-30

Adds ``project_nodes.run`` (JSONB): the task's application, mode, result form, program, models,
area, files and page, which tasks held as German lines in their body (``Zielanwendung:`` ...). The
upgrade reads the lines of every task once into the column and leaves the bodies as they are: a
line went out of a body only when the body was written again, so nothing is lost if a line was read
wrong. The downgrade drops the column; the lines are still in the bodies.

The hub stopped reading these lines one release later (#348); the reader below is a frozen copy of
the one it had, so this migration still runs on a database that is behind.
"""

import re
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from topcoat_hub.task_run import check

revision: str = "tr01_task_run"
down_revision: str | None = "rr01_run_record"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# --- the old lines, as the hub read them until #348 (frozen) ------------------------------------
_APPLICATIONS = ("research", "dev", "project", "admin")
_LINE_NAMES = {
    "application": "Zielanwendung",
    "mode": "Modus",
    "result": "Ergebnisform",
    "program": "Programm",
    "models": "Modelle",
    "area": "Bereich",
    "files": "Dateien",
    "page": "Seite",
}
_LINE = re.compile(
    r"^[ \t]*(" + "|".join(_LINE_NAMES.values()) + r"):[ \t]*(.*?)[ \t]*$\n?",
    re.MULTILINE | re.IGNORECASE,
)
_KEY_OF = {name.lower(): key for key, name in _LINE_NAMES.items()}
_OLD_MODES = {"lesen": "read", "schreiben": "write", "read": "read", "write": "write"}
_PROGRAM = re.compile(r"^[a-z][a-z0-9_]{0,60}$")
_ROLE_MODEL = re.compile(r"([a-z][a-z0-9_]{0,30})\s*=\s*([A-Za-z0-9._\-]+(?:@[A-Za-z0-9._\-]+)?)")
_AREA = re.compile(r"^[A-Za-z0-9_./\-]{1,200}$")


def _from_line(key: str, raw: str) -> Any:
    if key == "application":
        name = raw.strip().lower()
        return name if name in _APPLICATIONS and re.fullmatch(r"[A-Za-z]+", raw.strip()) else None
    if key == "mode":
        return _OLD_MODES.get(raw.strip().lower())
    if key == "result":
        return [c.strip() for c in raw.split("|") if c.strip()][:20] or None
    if key == "program":
        name = raw.strip()
        if name in ("frei", "free"):
            return "free"
        return name if _PROGRAM.match(name) else None
    if key == "models":
        return dict(_ROLE_MODEL.findall(raw)) or None
    if key == "area":
        name = raw.strip()
        return name.strip("/") if _AREA.match(name) and ".." not in name else None
    if key == "files":
        names = [n.strip().strip("`") for n in re.split(r"[,;]", raw)]
        return [n for n in names if n][:50] or None
    return raw.strip() or None  # page


def from_lines(body: str | None) -> dict[str, Any]:
    """The settings the old lines of a body hold (the first line of each kind counts)."""
    out: dict[str, Any] = {}
    for m in _LINE.finditer(body or ""):
        key = _KEY_OF[m.group(1).lower()]
        if key in out:
            continue
        value = _from_line(key, m.group(2))
        if value is not None:
            out[key] = value
    return out


def upgrade() -> None:
    op.add_column("project_nodes", sa.Column("run", postgresql.JSONB(), nullable=True))
    conn = op.get_bind()
    nodes = sa.table(
        "project_nodes",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("kind", sa.String),
        sa.column("body", sa.Text),
        sa.column("run", postgresql.JSONB()),
    )
    rows = conn.execute(
        sa.select(nodes.c.id, nodes.c.body).where(nodes.c.kind == "task", nodes.c.body.op("~")(":"))
    ).all()
    for row in rows:
        found = from_lines(row.body)
        run = {}
        for key, value in found.items():
            try:
                run.update(check({key: value}) or {})
            except ValueError:
                continue
        if run:
            conn.execute(sa.update(nodes).where(nodes.c.id == row.id).values(run=run))


def downgrade() -> None:
    op.drop_column("project_nodes", "run")
