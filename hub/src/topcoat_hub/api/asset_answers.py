"""The typed answers of the images of themes and personas (``api/assets.py``)."""

from topcoat_hub.api.answers import Answer


class AssetOwnerOut(Answer):
    """A theme's key or a persona's id: the one that is not the owner is absent."""

    theme: str | None = None
    persona: str | None = None


class AssetOut(Answer):
    """An image (``ui/assets.view``)."""

    id: str
    ref: str
    url: str
    owner: AssetOwnerOut
    version: int
    name: str
    content_type: str
    width: int
    height: int
    frames: int
    size: int
    created_at: str | None
