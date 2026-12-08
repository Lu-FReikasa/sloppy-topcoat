"""The typed answers of the gateway's API keys (``api/keys.py``)."""

from topcoat_hub.api.answers import Answer


class KeyOut(Answer):
    id: str
    name: str
    prefix: str
    created_at: str | None
    last_used_at: str | None


class KeyCreated(KeyOut):
    """The new key: the only answer that shows it."""

    key: str
