"""What the hub knows about the person's own machines, handed to a Research run first (#551).

Live r10: a research about a game that crashes on one of the person's machines named a GPU that
machine does not have, and built its advice on an old driver "consensus" from forum threads.
Research has no tool that sees the nodes (its contract gives it the web, the notes and the wiki),
so it took the hardware from the web or from the model's memory, although every node reports its
own hardware (inventory: OS, CPU, RAM, GPUs with VRAM).

So the hub reads those reports and puts them into the task as a short block, one line per machine,
with the date of each report. The block names node names only: they are refused in a web query by
the provenance guard (``web_access.guard``). A machine's display name (``machines`` setting) is not
guarded, and addresses and network interfaces are none of Research's business, so neither is shown.

Pure functions; the loop (``agent_loop.py``) reads the rows and adds the hint.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub import machines
from topcoat_hub.chat_store import get_hub_setting
from topcoat_hub.models import Node, NodeInventory

# more machines than a home lab has: the block stays a hint, not a page
MAX_MACHINES = 16


@dataclass(frozen=True)
class NodeFacts:
    name: str
    os: str | None
    arch: str | None
    hardware: dict[str, Any] | None
    reported: datetime | None
    # inventory.parts: the node's stack parts (#845); only those that do not answer are named
    parts: Any = None


def _text(value: Any, limit: int = 120) -> str:
    """A string a node reported, on one line and short: it lands inside the task message."""
    return " ".join(str(value).split())[:limit]


def _mb(value: Any) -> str | None:
    if not isinstance(value, int) or value <= 0:
        return None
    return f"{round(value / 1024)} GB" if value >= 1024 else f"{value} MB"


def _cpu(cpu: Any) -> str | None:
    if not isinstance(cpu, dict) or not cpu.get("model"):
        return None
    counts = []
    if isinstance(cpu.get("cores"), int):
        counts.append(f"{cpu['cores']} cores")
    if isinstance(cpu.get("threads"), int):
        counts.append(f"{cpu['threads']} threads")
    return f"CPU {_text(cpu['model'])}" + (f" ({', '.join(counts)})" if counts else "")


def _gpu(gpu: Any) -> str | None:
    if not isinstance(gpu, dict) or not gpu.get("name"):
        return None
    parts = []
    vram = _mb(gpu.get("vram_total_mb"))
    if gpu.get("integrated"):
        parts.append("integrated")
    if vram and not gpu.get("integrated"):
        parts.append(f"{vram} VRAM")
    return f"GPU {_text(gpu['name'])}" + (f" ({', '.join(parts)})" if parts else "")


def node_facts(n: NodeFacts) -> list[str]:
    """The hardware and system of one node as short phrases; empty without a hardware report."""
    hw = n.hardware if isinstance(n.hardware, dict) else None
    if not hw:
        return []
    out = []
    system = " ".join(p for p in (n.os, n.arch) if p)
    if system:
        out.append(system)
    cpu = _cpu(hw.get("cpu"))
    if cpu:
        out.append(cpu)
    ram = _mb(hw.get("ram_total_mb"))
    if ram:
        out.append(f"RAM {ram}")
    gpus = [g for g in (_gpu(g) for g in hw.get("gpus") or []) if g]
    out.extend(gpus or ["no GPU reported"])
    # an object {code, message} (inventory.schema.json): the node cannot use a GPU it should have
    problem = hw.get("gpu_problem")
    if isinstance(problem, dict) and problem.get("code"):
        said = _text(problem.get("message") or "", 200)
        out.append(
            f"GPU problem reported: {_text(problem['code'])}" + (f" ({said})" if said else "")
        )
    return out


def _part_problems(parts: Any) -> list[str]:
    """A part of the node's stack that does not answer (D132 amendment, #845): its capabilities are
    not offered, which a model should know before it asks for them."""
    out = []
    for part in parts if isinstance(parts, list) else []:
        if not isinstance(part, dict) or part.get("state") in (None, "ok"):
            continue
        said = _text(part.get("detail") or "", 200)
        out.append(
            f"part {_text(part.get('name') or '?')} {_text(part['state'])}"
            + (f" ({said})" if said else "")
        )
    return out


def lines(nodes: Iterable[NodeFacts], mapping: machines.MachineMap) -> list[str]:
    """One line per machine: the nodes on it, what their reports say and the date of the newest
    report. Nodes on the same machine (``node-x`` and ``tools-x``) share a line; the facts of the
    first node that reports hardware stand for the machine (they report the same box), and the
    date is that node's: another node's newer heartbeat says nothing about this hardware."""
    nodes = sorted(nodes, key=lambda n: n.name)
    on = machines.view(mapping, [n.name for n in nodes])["node_machine"]
    grouped: dict[str, list[NodeFacts]] = {}
    for n in nodes:
        grouped.setdefault(on[n.name], []).append(n)
    out = []
    for group in grouped.values():
        facts: list[str] = []
        source: NodeFacts | None = None
        for n in group:
            facts = node_facts(n)
            if facts:
                source = n
                break
        # every node's parts count, not only the one whose hardware stands for the machine: on a
        # host with a GPU node and a tools node the parts belong to the tools node (#845)
        for n in group:
            prefix = f"{n.name}: " if len(group) > 1 else ""
            facts.extend(prefix + p for p in _part_problems(n.parts))
        if not facts:
            continue
        names = " and ".join(n.name for n in group)
        same = " (same machine)" if len(group) > 1 else ""
        reported = source.reported if source is not None else None
        when = f"; reported {reported.strftime('%Y-%m-%d')}" if reported else ""
        out.append(f"- {names}{same}: {'; '.join(facts)}{when}")
        if len(out) >= MAX_MACHINES:
            break
    return out


def hint(found: list[str]) -> str:
    """The block the research task carries; empty when no machine reported anything."""
    if not found:
        return ""
    return (
        "Known facts about the person's own machines, from the reports Topcoat's nodes send "
        "about themselves (read these first):\n"
        + "\n".join(found)
        + "\nWhen the question is about one of these machines (by its name, or as 'my PC', 'my "
        "server', 'the node'), take its hardware and system from here: they outrank the web and "
        "your own memory, and you never name other hardware for it. Search the web for the "
        "hardware model, never for the machine's name (such a search is refused). Say that these "
        "facts come from Topcoat's node report. If the question is not about these machines, "
        "ignore this block."
    )


async def read(db: AsyncSession) -> list[str]:
    """The lines for every node that has sent an inventory."""
    rows = (
        await db.execute(
            select(Node, NodeInventory).outerjoin(NodeInventory, NodeInventory.node_id == Node.id)
        )
    ).all()
    mapping = machines.load(await get_hub_setting(db, machines.SETTING_KEY))
    nodes = [
        NodeFacts(
            name=node.name,
            os=node.os,
            arch=node.arch,
            hardware=((inv.inventory or {}).get("hardware") if inv is not None else None),
            reported=inv.updated_at if inv is not None else None,
            parts=((inv.inventory or {}).get("parts") if inv is not None else None),
        )
        for node, inv in rows
    ]
    return lines(nodes, mapping)
