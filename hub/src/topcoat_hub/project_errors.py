"""The errors of the Projekte application's store, in a module of their own so the event log
(``project_events``) can raise one without importing the store."""


class ProjectError(Exception):
    """Base of the errors the application's callers handle."""


class NotFound(ProjectError):
    """No row of this person in this application (also for another person's row)."""


class Conflict(ProjectError):
    """The row changed since the caller read it (stale ``revision``)."""


class Invalid(ProjectError):
    """A value outside the allowed set, a tree rule that is broken, or a title already taken."""


class Closed(Invalid):
    """The project is closed (D138): it is read-only until it is reopened with a reason."""
