"""The typed answers of ``api/system_updates.py``."""

from topcoat_hub.api.answers import Answer


class Driver(Answer):
    gpu: str
    version: str


class Package(Answer):
    name: str
    version: str
    old: str
    research_task_id: str | None


class NodeUpdates(Answer):
    node_id: str
    node: str
    online: bool
    enabled: bool
    collected_at: str | None
    error: str | None
    distro: str | None
    lists_updated_at: str | None
    reboot_required: bool
    truncated: bool
    held: list[str]
    drivers: list[Driver]
    section_errors: dict[str, str]
    packages: list[Package]


class SystemUpdates(Answer):
    nodes: list[NodeUpdates]


class ResearchStarted(Answer):
    task_id: str
