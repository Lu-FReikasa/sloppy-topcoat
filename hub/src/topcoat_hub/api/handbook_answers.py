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
