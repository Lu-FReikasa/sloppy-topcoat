"""Changes the Projekte chat prepared and the person confirms (ARCHITECTURE D15).

A chat may read everything of its own application, but it changes nothing by itself: a check that
runs for a chat (``Caller.stage_writes``) answers a writing project tool with "prepared", and the
exact call is kept for the person's click, on that one change, or refused; there is no blanket
approval.

Since X4 such a single change is a change set of one ``call`` operation
(``project_changesets.stage_call``): one stored object, one hash, one claim, one way to apply. The
deprecated ``/api/project/changes`` and the ``project_changes`` table went one release later
(#348, migration ``xc01``); this module keeps the list of the read-only tools.
"""

from topcoat_hub.project_read_tools import READ_NAMES

READ_ONLY = READ_NAMES
