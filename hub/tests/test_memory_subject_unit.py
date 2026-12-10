"""#945: device facts carry the machine they are about (memory_subject.py), by fixed rules."""

import uuid

import pytest

from topcoat_hub import memory_subject as ms

AMD = ms.NodeRef(uuid.uuid4(), "node-amd", ("old-amd",))
ALPHA = ms.NodeRef(uuid.uuid4(), "tools-alpha")
NODES = [AMD, ALPHA]


@pytest.mark.parametrize(
    "text",
    [
        "Has an Intel Iris Xe with 0 GB graphics memory",
        "Der Laptop hat 16 GB Arbeitsspeicher",
        "The worker laptop has an RTX 4070",
        "node-amd runs a Radeon RX 7900 XTX with 24 GB VRAM",
        "Mein PC läuft mit Windows 11",
        "Der Rechner hat einen Ryzen 7 Prozessor",
        "The NAS has 4 TB free",
    ],
)
def test_hardware_notes_are_device_facts(text: str) -> None:
    assert ms.is_device_fact(text)


@pytest.mark.parametrize(
    "text",
    [
        "Lebt in Hamburg",
        "Mag Grafikdesign und Fotografie",
        "Likes graphic novels",
        "Docker läuft auf vm-docker",
        "Arbeitet gern am Laptop im Garten",
        "The container web listens on port 8080",
        "Has a 50 GB mobile data plan",
        "Die Fotobibliothek ist etwa 200 GB groß",
    ],
)
def test_other_notes_are_not(text: str) -> None:
    assert not ms.is_device_fact(text)
    assert ms.subject_for(text, NODES) is None


def test_the_subject_is_the_node_the_note_names_else_the_device_else_computer() -> None:
    assert ms.subject_for("node-amd has 24 GB VRAM", NODES) == ms.Subject("node-amd", AMD.id)
    # an earlier name of the node finds it too; the current name is stored
    assert ms.subject_for("old-amd has 24 GB VRAM", NODES) == ms.Subject("node-amd", AMD.id)
    assert ms.subject_for("The worker laptop has an Iris Xe", NODES) == ms.Subject("worker laptop")
    assert ms.subject_for("Der Laptop hat 16 GB RAM", NODES) == ms.Subject("laptop")
    # a possessive is no qualifier: the device is the laptop, not an "s laptop"
    assert ms.subject_for("The admin's laptop has 16 GB RAM", NODES) == ms.Subject("laptop")
    assert ms.subject_for("Mein Gaming-PC hat eine RTX 4090", NODES) == ms.Subject("gaming-pc")
    assert ms.subject_for("Has an Intel Iris Xe with 0 GB graphics memory", NODES) == ms.Subject(
        ms.GENERIC
    )


def test_a_hardware_fact_about_a_known_node_copies_its_inventory() -> None:
    assert ms.inventory_copy("node-amd has 24 GB VRAM", NODES) == "node-amd"
    assert ms.inventory_copy("The worker laptop has an Iris Xe", NODES) is None
    assert ms.inventory_copy("node-amd runs Jellyfin", NODES) is None
