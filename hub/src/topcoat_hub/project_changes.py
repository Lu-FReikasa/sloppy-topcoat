"""Changes the Projekte chat prepared and the person confirms (ARCHITECTURE D15).

A chat may read everything of its own application, but it changes nothing by itself: a check that
runs for a chat (``Caller.stage_writes``) answers a writing project tool with "prepared", and the
exact call is kept for the person's click, on that one change, or refused; there is no blanket
approval.

Since X4 such a single change is a change set of one ``call`` operation
(``project_changesets.stage_call``): one stored object, one hash, one claim, one way to apply. This
module keeps what is left of the old single change: the list of the read-only tools, and the shape
of ``/api/project/changes``, which stays one release as a deprecated view over those sets (its ids
are the set ids) for clients built before the change. The ``project_changes`` table is no longer
written; its rows were copied into sets (migration ``xs01``) and it goes with the view.

``preview`` is data for the card, never prose: the target (a project or the ref of a node, such as
``Topcoat 1.3.2``) and the fields that would change. The web side words it in the person's language.
"""

from typing import Any

from topcoat_hub.models import ProjectChangeSet
from topcoat_hub.project_changesets import call_of, call_preview
from topcoat_hub.project_read_tools import READ_NAMES

READ_ONLY = READ_NAMES


def view(row: ProjectChangeSet) -> dict[str, Any]:
    """A set of one call in the shape ``/api/project/changes`` always had (deprecated)."""
    capability, tool_input = call_of(row)
    return {
        "id": str(row.id),
        "task_id": str(row.task_id) if row.task_id else None,
        "capability": capability,
        "input": tool_input,
        "preview": call_preview(row),
        "status": row.status,
        "result": row.result,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
    }
