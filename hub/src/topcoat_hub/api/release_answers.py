"""The typed answers of Administration -> Releases (``api/releases.py``). A build's artifacts,
smoke test and roll-out steps are stored JSON and stay loose maps."""

from typing import Any

from topcoat_hub.api.answers import Answer


class BuildOut(Answer):
    """A release build (``releases.build_view``)."""

    id: str
    kind: str
    source: str
    ref: str
    commit: str | None
    version: str | None
    state: str
    node: str | None
    changes: str
    artifacts: list[dict[str, Any]]
    smoke: dict[str, Any] | None
    rollout: list[dict[str, Any]]
    log: str
    error: str | None
    channel: str | None
    key_id: str | None
    created_at: str | None
    started_at: str | None
    finished_at: str | None
    published_at: str | None


class BuildNode(Answer):
    id: str
    name: str
    state: str


class PublishedRelease(Answer):
    """A release in the update store (``updates.Release.public``)."""

    channel: str
    os: str
    arch: str
    version: str
    size: int
    sha256: str
    created: str


class ReleasesOverview(Answer):
    enabled: bool
    channel_enabled: bool
    key_ids: list[str]
    build_nodes: list[BuildNode]
    rollout_node: str | None
    builds: list[BuildOut]
    published: list[PublishedRelease]


class Manifest(Answer):
    platform: str
    name: str
    size: int
    sha256: str
    manifest: str


class Manifests(Answer):
    """What the admin signs: the manifests, their time and the keys the hub accepts."""

    channel: str
    created: str
    previous_version: str | None
    key_ids: list[str]
    build: BuildOut
    manifests: list[Manifest]
