""" "Weck node-b": the person's own words wake a machine (live 2026-12-20: the hub knew how and
answered that the node is not connected). Read from the message and the node list, no model: like
"Problem: …" (project_issues.py) it is one named command, and all it does is send a Wake-on-LAN
packet to nodes the hub knows, for a person who may press the same button on the node's page."""

import asyncio
import logging
import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any

from fastapi import Request
from sqlalchemy import select

from topcoat_hub import chat, chat_tools
from topcoat_hub.auth import CurrentUser
from topcoat_hub.chat import hub_language
from topcoat_hub.chat_engine.turn import Turn
from topcoat_hub.models import Node, NodeInventory
from topcoat_hub.services import services
from topcoat_hub.wake import send_to, wake_addresses

log = logging.getLogger(__name__)

WAKE_WAIT_SECONDS = 90.0  # a machine from sleep is back in 10 to 40 s, from off in about a minute
WAKE_POLL_SECONDS = 1.0

SAY = {
    "en": {
        "awake": "{names} already runs and is connected.",
        "awake_many": "{names} already run and are connected.",
        "waking": "I am waking {names} …",
        "up": "{names} is awake and connected (after {seconds} s).",
        "down": "I sent the wake-up signal, but {names} has not reported back after {seconds} s. "
        "Either it takes longer to start, or it has no power.",
        "no_address": "I cannot wake {names}: the hub knows no network address of it yet.",
        "failed": "The wake-up signal for {names} could not be sent.",
        "and": "and",
    },
    "de": {
        "awake": "{names} läuft schon und ist verbunden.",
        "awake_many": "{names} laufen schon und sind verbunden.",
        "waking": "Ich wecke {names} …",
        "up": "{names} ist wach und verbunden (nach {seconds} s).",
        "down": "Ich habe das Wecksignal geschickt, aber {names} hat sich nach {seconds} s noch "
        "nicht gemeldet. Entweder dauert der Start länger, oder der Rechner hat keinen Strom.",
        "no_address": "Ich kann {names} nicht wecken: Der Hub kennt noch keine Netzwerkadresse "
        "davon.",
        "failed": "Das Wecksignal für {names} konnte nicht gesendet werden.",
        "and": "und",
    },
}


@dataclass(frozen=True)
class Asked:
    """The nodes the message asks to wake: those that sleep, else those that already run."""

    asleep: tuple[tuple[uuid.UUID, str], ...]
    awake: tuple[str, ...]


async def asked(request: Request, user: CurrentUser, turn: Turn) -> Asked | None:
    """What a new message of an administrator asks to wake, or ``None`` when it asks for nothing
    of the kind or names no node of the hub."""
    if (
        turn.continues is not None
        or turn.new_user_message is None
        or turn.from_hub
        or not user.is_admin
        or not chat_tools.asks_to_wake(turn.last_user_text)
    ):
        return None
    state = services(request)
    async with state.sessionmaker() as db:
        nodes = [(n.id, n.name) for n in await db.scalars(select(Node).order_by(Node.name))]
    text = turn.last_user_text
    up = [name for node_id, name in nodes if state.sessions.is_connected(node_id)]
    down = {name: node_id for node_id, name in nodes if name not in up}
    named = chat_tools.named_offline(text, up, down)
    if named:
        return Asked(tuple((down[n], n) for n in named), ())
    running = tuple(n for n in up if chat_tools.names_a_node(text, [n]))
    return Asked((), running) if running else None


async def _send(state: Any, user: CurrentUser, node_id: uuid.UUID) -> str:
    """``""`` when the packets went out, else the key of the sentence that says why not."""
    async with state.sessionmaker() as db:
        inventory = await db.get(NodeInventory, node_id)
        macs = wake_addresses(inventory.inventory if inventory else None)
    if not macs:
        return "no_address"
    try:
        await send_to(state.wake, macs, state.settings.wol_broadcast, state.settings.wol_port)
    except OSError:
        log.warning("chat: the wake packet could not be sent", exc_info=True)
        return "failed"
    data = {"user_id": user.id, "reason": "chat", "addresses": len(macs)}
    await state.nodes.record_event(node_id, "wake_sent", data)
    return ""


def _listed(names: list[str], conj: str) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} {conj} {names[-1]}"


async def events(
    request: Request, user: CurrentUser, turn: Turn, what: Asked
) -> AsyncGenerator[str, None]:
    """Wake them, wait until they are connected, and say how it went."""
    from topcoat_hub.chat_engine import answer as steps

    state = services(request)
    say = SAY[hub_language(turn.language, turn.last_user_text)]
    yield steps._meta_event(turn, "hub", None, None, 0, 0, 0, [])
    lines: list[str] = []
    waiting: list[tuple[uuid.UUID, str]] = []
    if what.awake:
        lines.append(
            say["awake_many" if len(what.awake) > 1 else "awake"].format(
                names=_listed(list(what.awake), say["and"])
            )
        )
    for node_id, name in what.asleep:
        problem = await _send(state, user, node_id)
        if problem:
            lines.append(say[problem].format(names=name))
        else:
            waiting.append((node_id, name))
    if waiting:
        first = say["waking"].format(names=_listed([n for _, n in waiting], say["and"]))
        yield chat.sse("delta", {"text": first + "\n\n"})
        started = asyncio.get_running_loop().time()

        def seconds() -> int:
            return round(asyncio.get_running_loop().time() - started)

        while waiting and seconds() < WAKE_WAIT_SECONDS:
            for node in [n for n in waiting if state.sessions.is_connected(n[0])]:
                waiting.remove(node)
                lines.append(say["up"].format(names=node[1], seconds=seconds()))
            if waiting:
                await asyncio.sleep(WAKE_POLL_SECONDS)
        lines += [say["down"].format(names=name, seconds=seconds()) for _, name in waiting]
    text = "\n".join(lines)
    message = await steps._store_answer(request, user, turn, text, status="complete", error=None)
    yield chat.sse("delta", {"text": text})
    yield chat.sse("done", {"message": message})
