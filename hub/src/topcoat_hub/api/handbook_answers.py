"""The typed answers of the handbook routes (``api/handbook.py``)."""

from typing import Literal

from topcoat_hub.api.answers import Answer


class HandbookWindow(Answer):
    """A window that has a page."""

    view: str
    title: str
    area: str


class HandbookListed(HandbookWindow):
    # how many controls nobody has described yet; null for a person who cannot change that
    open: int | None


class HandbookList(Answer):
    pages: list[HandbookListed]


class HandbookIssue(Answer):
    """The issue in which the agent drafts the missing texts of a window."""

    project: str
    task: str
    number: str
    # draft: one waits for the person's click; open: nothing runs, it can be started again
    state: Literal["running", "draft", "open"]


class HandbookControl(Answer):
    key: str
    name: str
    text: str


class HandbookPicture(Answer):
    """A picture of the window; its file is at ``/api/handbook/{view}/pictures/{name}``."""

    name: str
    shows: str
    width: int
    height: int
    # another one for another file: part of the address, so a browser may keep the file
    version: str
    # false: the window has other controls now than in the picture
    current: bool


class HandbookGroup(Answer):
    title: str
    picture: HandbookPicture | None
    controls: list[HandbookControl]


class HandbookPage(HandbookWindow):
    # opens the window; null when it needs something to show (one node)
    link: str | None
    admin: bool
    about: str
    picture: HandbookPicture | None
    groups: list[HandbookGroup]
    # the names of controls nobody has described yet
    undescribed: list[str]
    # the agent may be asked for the missing texts: an admin, and there are some
    can_describe: bool
    issue: HandbookIssue | None
