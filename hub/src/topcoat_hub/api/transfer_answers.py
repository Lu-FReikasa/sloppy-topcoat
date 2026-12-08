"""The typed answers of the model transfers (``api/model_transfers.py``)."""

from topcoat_hub.api.answers import Answer


class TransferOut(Answer):
    """A model transfer (``model_transfers.view``); it never carries a token."""

    id: str
    user_id: str
    source_node_id: str
    target_node_id: str
    model: str
    target_name: str
    size: int | None
    sha256: str | None
    move: bool
    status: str
    error_code: str | None
    error: str | None
    created_at: str | None
    updated_at: str | None


class TransferList(Answer):
    transfers: list[TransferOut]
