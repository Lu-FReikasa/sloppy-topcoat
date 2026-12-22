"""The typed answer of the infrastructure map (``api/infra_map.py``)."""

from topcoat_hub.api.answers import Answer


class InfraLink(Answer):
    to: str
    port: int | None
    wireless: bool
    ssid: str | None
    speed_mbit: int | None
    profile: str | None
    native_vlan: int | None
    tagged_vlans: list[int]


class InfraEntry(Answer):
    """One device, machine or client; ``inferred``: its kind or host is the map's conclusion."""

    id: str
    kind: str
    name: str
    online: bool | None
    host: str | None
    inferred: bool
    model: str | None
    macs: list[str]
    ips: list[str]
    vlans: list[int]
    links: list[InfraLink]
    nodes: list[str]
    machine: str | None


class InfraNetwork(Answer):
    vlan: int
    name: str | None
    subnet: str | None  # estimated from the addresses seen in the VLAN


class InfraWarning(Answer):
    code: str
    entry: str
    name: str
    other: str | None


class InfraSource(Answer):
    node: str
    part: str
    capability: str
    state: str
    error: str | None
    read_at: str | None
    age_seconds: int | None
    truncated: bool
    notes: list[str]


class InfraMap(Answer):
    entries: list[InfraEntry]
    networks: list[InfraNetwork]
    warnings: list[InfraWarning]
    sources: list[InfraSource]
