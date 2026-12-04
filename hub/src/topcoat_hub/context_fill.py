"""Which work may fill the card (D135, amends D79).

A load's context is the floor the work needs; only heavy work asks the node to grow it as far as
the card holds (``models.load`` ``fill``), with one slot. Heavy is decided by the kind of run,
not by the node: research (it reads whole pages), Development and the person's own tasks (a chat
hand-over included), block programs, reports and the sub-tasks of a large task (D109). Everyday
work stays small: chat answers and the checks of a chat answer (origin ``chat``), also for the
research and Development applications (a chat question must not take the whole card), second looks
(``review``), memory care (``care``), the project planner and proposals, voice, and the hub's
chores, which never run as agent tasks of these origins.
"""

# runs of these origins are heavy whatever their application
FILL_ORIGINS = frozenset({"tasks", "block", "report", "child", "batch"})
# runs of these applications are heavy unless they are a second look or memory care
FILL_APPLICATIONS = frozenset({"research", "dev"})
# never heavy: a chat answer (whatever its application), a second look at a message, memory care
NEVER_ORIGINS = frozenset({"chat", "review", "care"})
# never heavy: quick admin answers
NEVER_APPLICATIONS = frozenset({"admin"})


def wants_fill(origin: str | None, application: str | None, enabled: bool = True) -> bool:
    """Should an agent run of this origin and application ask for a fill load?"""
    if not enabled or origin in NEVER_ORIGINS or application in NEVER_APPLICATIONS:
        return False
    return origin in FILL_ORIGINS or application in FILL_APPLICATIONS
