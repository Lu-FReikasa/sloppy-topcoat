"""The typed answers of the machine map (``api/machines.py``)."""

from topcoat_hub.api.answers import Answer


class MachineOut(Answer):
    key: str
    name: str
    kind: str
    host: str | None
    configured: bool
    nodes: list[str]


class MachineMap(Answer):
    """Every machine with its nodes, and for every node its machine (``machines.view``)."""

    machines: list[MachineOut]
    node_machine: dict[str, str]
    assign: dict[str, str]
