"""What machine a note is about (#945). A note that describes a machine's hardware ("the laptop has
an Intel Iris Xe with 0 GB graphics memory") is a fact about that machine, not about the person: it
is stored with its *subject* (a node the hub knows, or the device the note names) and is recalled
only when a question concerns that device. Decided by fixed rules over the note's text and the node
list, never by a model, so it holds for every model.

* :func:`is_device_fact`: the note describes hardware or a machine's system (GPU, RAM, VRAM, CPU,
  disks, the operating system's version).
* :func:`subject_for`: for such a note, the node it names (by name or an earlier name), else the
  device it names ("worker laptop", "Gaming-PC"), else the generic ``computer``.
* :func:`concerns`: does a question concern the machine of a device fact? It names the node (or
  the chat's chosen servers include it), names that kind of device, or speaks of a computer in
  general. A question that names no machine ("What is the difference between RAM and VRAM?")
  concerns none, and the note stays out of the answer.
* :func:`inventory_copy`: a hardware fact about a node the hub knows copies the node's inventory
  (which the chat reads live anyway): such a note is not stored, the inventory answers it.

Pure functions besides :func:`known_nodes`; the node list is not personal (D20)."""

import re
import uuid
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub.embedding import _fold
from topcoat_hub.models import Node, NodeAlias

GENERIC = "computer"  # the subject of a device fact that names no device
# the kinds of note that can be a device fact: a preference ("likes NVIDIA cards", "explain the
# graphics memory briefly") is about the person even when it names hardware
DEVICE_KINDS = ("person", "operational")
SUBJECT_MAX = 80

# hardware and a machine's system, in English and German; whole words
_HARDWARE = re.compile(
    r"(?<![\w-])(?:"
    r"v?ram|gpus?|cpus?|apus?|npus?|ssds?|hdds?|nvme|m\.2|"
    r"grafikkarten?|grafikspeicher|grafikchips?|onboard-grafik|"
    r"graphics[ -](?:cards?|memory|chips?|adapters?)|uhd graphics|video[ -]?memory|"
    r"arbeitsspeicher|hauptspeicher|festplatten?|"
    r"prozessor(?:en|s)?|processors?|cpu[ -]?kerne|cpu[ -]?cores|mainboards?|motherboards?|"
    r"iris ?xe|geforce|rtx ?\d{3,4}\w*|gtx ?\d{3,4}\w*|radeon|"
    r"ryzen|threadripper|xeon|core ?i[3579]|celeron|pentium|snapdragon|apple m[1-9]\w*|"
    r"vulkan|cuda|rocm|"
    r"windows (?:1[01]|server)|macos|ubuntu \d+|debian \d+"
    r")(?![\w-])",
    re.I,
)
# a size or a clock speed: hardware only beside a device ("the NAS has 4 TB"), not on its own
# ("a 50 GB data plan", "the photo library is 200 GB")
_SIZE = re.compile(r"(?<![\w-])\d+(?:[.,]\d+)? ?(?:gb|gib|tb|tib|ghz)(?![\w-])", re.I)
# what a device is called; the word before it, when it is no article or possessive, belongs to it.
# The longer words also end a compound ("Arbeitslaptop", "Homeserver", "Gaming-Rechner").
_LONG_DEVICES = (
    r"laptops?|notebooks?|rechner|computers?|desktops?|servers?|workstations?|tablets?|"
    r"smartphones?|macbooks?|maschinen?|machines?"
)
_SHORT_DEVICES = (
    r"pcs?|nas|handys?|phones?|macs?|raspberry pis?|vms?|ger(?:ä|ae)te?|devices?|mini-?pcs?|"
    r"gaming-?pcs?"
)
# the qualifier is no possessive's tail ("the admin's laptop" names a "laptop", not an "s laptop")
_DEVICE = re.compile(
    rf"(?:(?<!['\u2019])\b([\w-]+)\s+)?\b([\w-]*(?:{_LONG_DEVICES})|(?:{_SHORT_DEVICES}))\b", re.I
)
_NOT_A_QUALIFIER = frozenset(
    {"the", "a", "an", "my", "your", "his", "her", "our", "their", "this", "that", "on", "in"}
    | {"of", "for", "with", "der", "die", "das", "den", "dem", "des", "ein", "eine", "einen"}
    | {"einem", "einer", "mein", "meine", "meinem", "meinen", "meiner", "dein", "deine"}
    | {"deinem", "deinen", "sein", "seine", "ihr", "ihre", "unser", "unsere", "auf", "im"}
    | {"am", "vom", "zum", "mit", "für", "fuer", "has", "hat", "is", "ist", "and", "und"}
)
# words that mean "a computer" whatever kind: a question with one of them concerns any device
_GENERIC_WORDS = frozenset(
    {"computer", "computers", "rechner", "pc", "pcs", "maschine", "machine", "machines"}
    | {"gerät", "geraet", "geräte", "device", "devices", "hardware"}
)  # not "system": "the system prompt" names no machine

# the person speaking of their own things ("do I have", "mein Laptop")
_FIRST_PERSON = frozenset(
    {"i", "my", "mine", "me", "ich", "mein", "meine", "meinem", "meinen", "meiner", "mir", "mich"}
)


@dataclass(frozen=True)
class NodeRef:
    """A node the hub knows: its id, its name and the names it had before (node_rename.py)."""

    id: uuid.UUID
    name: str
    aliases: tuple[str, ...] = field(default=())

    @property
    def names(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)


@dataclass(frozen=True)
class Subject:
    """What a device fact is about: a node (``node_id`` and its name then) or a named device."""

    name: str
    node_id: uuid.UUID | None = None


async def known_nodes(db: AsyncSession) -> list[NodeRef]:
    """Every node with its earlier names (the node list is the hub's, not a person's)."""
    aliases: dict[uuid.UUID, list[str]] = {}
    for name, node_id in (await db.execute(select(NodeAlias.name, NodeAlias.node_id))).all():
        aliases.setdefault(node_id, []).append(name)
    return [
        NodeRef(node_id, name, tuple(aliases.get(node_id, ())))
        for node_id, name in (await db.execute(select(Node.id, Node.name))).all()
    ]


def is_device_fact(text: str) -> bool:
    """Does the note describe a machine's hardware or system?"""
    if _HARDWARE.search(text) is not None:
        return True
    return _SIZE.search(text) is not None and _DEVICE.search(text) is not None


def _names(text: str, names: Iterable[str]) -> bool:
    from topcoat_hub.chat_tools import names_a_node  # the chat's own rule; late: chat_tools is big

    return names_a_node(text, list(names), ability_tails=False)


def named_node(text: str, nodes: Sequence[NodeRef]) -> NodeRef | None:
    """The node the text names (by its name or an earlier one); the longest name wins, so
    "node-alpha" is not taken for "alpha"."""
    for node in sorted(nodes, key=lambda n: -len(n.name)):
        if _names(text, node.names):
            return node
    return None


def named_device(text: str) -> str | None:
    """The device the text names ("worker laptop", "gaming-pc"), lower case; None if none."""
    found = _DEVICE.search(text)
    if found is None:
        return None
    qualifier, noun = found.group(1), found.group(2)
    if qualifier and _fold(qualifier.lower()) not in _NOT_A_QUALIFIER and not qualifier.isdigit():
        return f"{qualifier} {noun}".lower()[:SUBJECT_MAX]
    return noun.lower()[:SUBJECT_MAX]


def subject_for(text: str, nodes: Sequence[NodeRef]) -> Subject | None:
    """The subject of a device fact (None: the note is no device fact)."""
    if not is_device_fact(text):
        return None
    node = named_node(text, nodes)
    if node is not None:
        return Subject(node.name, node.id)
    return Subject(named_device(text) or GENERIC)


def inventory_copy(text: str, nodes: Sequence[NodeRef]) -> str | None:
    """The node whose inventory this note copies (a hardware fact about a node the hub knows):
    the note is not stored, the inventory is where that is read. None: not such a note."""
    if not is_device_fact(text):
        return None
    node = named_node(text, nodes)
    return node.name if node is not None else None


_BASE = re.compile(rf"(?:{_LONG_DEVICES}|{_SHORT_DEVICES})$", re.I)


def _base(device: str) -> str:
    """The kind of device a name ends in ("arbeitslaptop" -> "laptop", "gaming-pcs" -> "pc")."""
    found = _BASE.search(device.lower())
    word = found.group(0) if found else device.lower()
    word = re.sub(r"^(?:gaming-?|mini-?)", "", word)
    if word.endswith("s") and len(word) > 3 and word not in ("nas",):
        word = word[:-1]
    return {"maschinen": "maschine", "geraete": "gerät", "geräte": "gerät", "handy": "phone"}.get(
        word, word
    )


def _devices_in(text: str) -> set[str]:
    return {_base(m.group(2)) for m in _DEVICE.finditer(text)}


def concerns(
    item: Any,
    question: str,
    nodes: Sequence[NodeRef],
    scope_nodes: Collection[str] | None = None,
) -> bool:
    """Does ``question`` concern the machine a device fact is about? Always for a note that is no
    device fact. A note from before #945 that carries no subject gets one from its text now."""
    subject = getattr(item, "subject", None)
    node_id = getattr(item, "subject_node_id", None)
    if subject is None and node_id is None:
        if getattr(item, "kind", "operational") not in DEVICE_KINDS or getattr(item, "core", False):
            return True  # as MemoryStore._set_subject: preferences, the pinned core
        found = subject_for(getattr(item, "text", ""), nodes)
        if found is None:
            return True
        subject, node_id = found.name, found.node_id
    subject = str(subject or GENERIC)
    if node_id is not None or any(subject in n.names for n in nodes):
        node = next((n for n in nodes if n.id == node_id or subject in n.names), None)
        names = (*node.names, subject) if node is not None else (subject,)
        chosen = set(scope_nodes or ())
        if node is not None and (node.name in chosen or str(node.id) in chosen):
            return True
        return _names(question, names)
    asked = _devices_in(question)
    words = {_fold(w) for w in re.findall(r"[\w-]+", question.lower())}
    if words & {_fold(w) for w in _GENERIC_WORDS}:
        return True  # "my computer", "Rechner", "the machine": any device of the person
    if words & _FIRST_PERSON and is_device_fact(question):
        return True  # "How much VRAM do I have?": the person's own hardware
    if subject == GENERIC:
        return bool(asked)  # a note that names no device: any device the question names
    return _base(subject) in asked
