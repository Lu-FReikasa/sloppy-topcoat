"""The typed answers of the handbook routes (``api/handbook.py``)."""

from topcoat_hub.api.answers import Answer


class HandbookWindow(Answer):
    """A window that has a page."""

    view: str
    title: str
    area: str


class HandbookList(Answer):
    pages: list[HandbookWindow]


class HandbookControl(Answer):
    key: str
    name: str
    text: str


class HandbookGroup(Answer):
    title: str
    controls: list[HandbookControl]


class HandbookPage(HandbookWindow):
    # opens the window; null when it needs something to show (one node)
    link: str | None
    admin: bool
    about: str
    groups: list[HandbookGroup]
    # the names of controls nobody has described yet
    undescribed: list[str]
