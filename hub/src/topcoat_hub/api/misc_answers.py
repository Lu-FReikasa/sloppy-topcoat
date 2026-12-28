"""The typed answers of a few one-route or two-route routers: the stored answers of tasks
(``api/artifacts.py``), the nodes' load history (``api/metrics.py``), the node's
authentication nonce (``api/node.py``) and the update store's overview (``api/updates.py``)."""

from topcoat_hub.api.answers import Answer
from topcoat_hub.api.release_answers import PublishedRelease


class ArtifactOut(Answer):
    """A stored answer of a task (``artifacts.artifact_view``); ``body`` only on its own route
    (``response_model_exclude_unset``)."""

    id: str
    kind: str
    application: str | None
    auto: bool
    title: str
    task_id: str | None
    conversation_id: str | None
    unread: bool
    created_at: str | None
    updated_at: str | None
    body: str | None = None


class ArtifactList(Answer):
    artifacts: list[ArtifactOut]
    unread: int


class MetricPoint(Answer):
    """One heartbeat's numbers (``metrics.NodeMetrics.record``); a number the node did not send
    is null."""

    t: float  # epoch seconds
    ram_used_mb: int | float | None
    cpu_util: int | float | None
    gpu_util: int | float | None
    vram_used_mb: int | float | None


class NodeMetrics(Answer):
    window_seconds: int
    nodes: dict[str, list[MetricPoint]]  # node id -> points, oldest first


class Challenge(Answer):
    """A single-use nonce for the node's WebSocket authentication (proto ``challenge_response``)."""

    nonce: str
    expires_in: int


class DesktopUpdate(Answer):
    version: str | None
    size: int | None
    manifest: str | None
    signature: str | None


class UpdatesOverview(Answer):
    enabled: bool
    signature_check: bool
    key_ids: list[str]
    releases: list[PublishedRelease]
