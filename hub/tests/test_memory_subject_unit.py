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


# --- recall: only when the question concerns the machine ------------------------------------------


def fact(text: str, subject: str | None = None, node_id: uuid.UUID | None = None) -> object:
    return type("Note", (), {"text": text, "subject": subject, "subject_node_id": node_id})()


IRIS = fact("Has an Intel Iris Xe with 0 GB graphics memory", ms.GENERIC)
LAPTOP = fact("Der Arbeitslaptop hat 16 GB RAM", "arbeitslaptop")
AMD_VRAM = fact("node-amd has 24 GB VRAM", "node-amd", AMD.id)


@pytest.mark.parametrize("note", [IRIS, LAPTOP, AMD_VRAM])
def test_a_general_question_concerns_no_machine(note: object) -> None:
    assert not ms.concerns(note, "What is the difference between RAM and VRAM?", NODES)
    assert not ms.concerns(note, "Was ist der Unterschied zwischen RAM und VRAM?", NODES)


def test_a_question_about_the_device_or_the_persons_own_hardware_concerns_it() -> None:
    assert ms.concerns(LAPTOP, "Wie viel RAM hat mein Laptop?", NODES)
    assert ms.concerns(LAPTOP, "How much VRAM do I have?", NODES)
    assert ms.concerns(IRIS, "Can my laptop run a 7B model?", NODES)
    assert ms.concerns(IRIS, "Reicht mein Rechner dafür?", NODES)
    assert not ms.concerns(LAPTOP, "Is a NAS a good place for backups?", NODES)
    assert not ms.concerns(LAPTOP, "Does the server need more RAM?", NODES)


def test_a_node_fact_needs_the_node_named_or_chosen() -> None:
    assert ms.concerns(AMD_VRAM, "Can node-amd load a 30B model?", NODES)
    assert ms.concerns(AMD_VRAM, "Can old-amd load a 30B model?", NODES)  # its earlier name
    assert not ms.concerns(AMD_VRAM, "How much VRAM do I have?", NODES)
    assert not ms.concerns(AMD_VRAM, "Can tools-alpha load it?", NODES)
    assert ms.concerns(AMD_VRAM, "Can it load a 30B model?", NODES, scope_nodes=["node-amd"])
    assert ms.concerns(AMD_VRAM, "Can it load a 30B model?", NODES, scope_nodes=[str(AMD.id)])


def test_other_notes_always_concern_and_old_notes_get_their_subject_from_the_text() -> None:
    assert ms.concerns(fact("Lebt in Hamburg"), "What is RAM?", NODES)
    legacy = fact("Has an Intel Iris Xe with 0 GB graphics memory")
    assert not ms.concerns(legacy, "What is the difference between RAM and VRAM?", NODES)
    assert ms.concerns(legacy, "How much graphics memory does my laptop have?", NODES)


def test_a_system_prompt_is_no_machine_and_the_pinned_core_always_concerns() -> None:
    assert not ms.concerns(IRIS, "Explain the system prompt to me", NODES)
    pinned = type("Note", (), {"text": IRIS.text, "subject": None, "subject_node_id": None})()
    pinned.core = True  # type: ignore[attr-defined]
    pinned.kind = "person"  # type: ignore[attr-defined]
    assert ms.concerns(pinned, "What is the difference between RAM and VRAM?", NODES)
