"""The turns of the conversation find their place by themselves (D138 step 5).

The chat's own model only suggests a place while a person waits for the answer
(:mod:`topcoat_hub.akten_place`): right in 83 % of the turns. A larger model that passed the
bar of nine in ten (setting ``akten_file_models``) is asked the same question afterwards and files
the turn. Nobody waits for it:

* it runs only where that model is **loaded** on a node that background work may use and that does
  nothing else now. Filing loads no model;
* a turn that just ended may wake the node whose house model that is (2026-12-22), when that node
  fell asleep by its own idle rule: the node loads the model itself when it comes up. One that a
  person put to sleep, or that is gone for a reason the hub does not know, stays off.
  Only a turn that needs the question wakes, and only at its end: a restart of the hub, a freed
  place or a node that connects wakes nothing;
* until such a model is there, the turn keeps the suggestion and waits. A place that frees, or a
  node that connects, starts the waiting turns (:meth:`AktenSorter.kick`; there is no timer);
* what the person decided stays: a turn filed, moved or undone by hand is never touched, nor one
  that waits on the card of a new Akte;
* the turns are taken in their order, because a turn usually stays where the one before it is.
"""

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub import akten, akten_place
from topcoat_hub.chat_review import BLOCKED_STATES
from topcoat_hub.clock import hub_now
from topcoat_hub.gateway import GatewayError, asked_by_person, background_work, spawn
from topcoat_hub.job_log import set_job_context
from topcoat_hub.models import Conversation, Message, TurnFiling
from topcoat_hub.project_base import NotFound
from topcoat_hub.reaction import emoji_for

log = logging.getLogger(__name__)

EVENT = "turn_filed"  # on the live stream: the page reads the places of the conversation again
# a turn older than this keeps its suggestion, after a restart and while the hub runs: a model
# loaded again after days would else file all of them at once
KEEP = timedelta(days=1)
TRIES = 3  # then the turn keeps its suggestion
# the last messages the question sees, each cut: as the routing sees them (chat_engine.answer)
HISTORY = 4
HISTORY_CHARS = 300
# how long a woken node gets to load its house model, and how often that is looked at
LOAD_SECONDS = 300.0
LOAD_POLL_SECONDS = 3.0


@dataclass
class _Turn:
    user_id: uuid.UUID
    conversation_id: uuid.UUID
    since: datetime
    tries: int = 0
    fresh: bool = False  # it just ended: the next look may wake a node for it


class AktenSorter:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        gateway: Any,
        settings: Any,
        bus: Any,
        digester: Any = None,
    ) -> None:
        self.sm = sessionmaker
        self.gateway = gateway
        self.settings = settings
        self.bus = bus
        self.digester = digester
        self._waiting: dict[int, _Turn] = {}  # by the answer's message id, which is their order
        self._running = False
        self._again = False
        self._stopped = False

    def after_turn(self, user_id: uuid.UUID, conversation_id: uuid.UUID, message_id: int) -> None:
        """An answer of the conversation is finished: its turn waits for its place."""
        if self.settings.akten_file_models.strip():
            turn = _Turn(user_id, conversation_id, hub_now())
            self._waiting.setdefault(message_id, turn).fresh = True
            self.kick()

    async def catch_up(self) -> int:
        """After a restart: the turns of the last day that are only suggested. Older ones are the
        person's own to file, and test chats are left out, as in the chat digest. Returns how many
        wait."""
        if not self.settings.akten_file_models.strip():
            return 0
        async with self.sm() as db:
            rows = await db.execute(
                select(
                    TurnFiling.message_id,
                    TurnFiling.user_id,
                    TurnFiling.conversation_id,
                    TurnFiling.created_at,
                )
                .join(Conversation, Conversation.id == TurnFiling.conversation_id)
                .where(
                    Conversation.title.not_like("TEST%"),
                    TurnFiling.state == akten.SUGGESTED,
                    TurnFiling.by == "routing",
                    TurnFiling.created_at > hub_now() - KEEP,
                )
            )
            for message_id, user_id, conversation_id, since in rows:
                self._waiting.setdefault(message_id, _Turn(user_id, conversation_id, since))
        self.kick()
        return len(self._waiting)

    def stop(self) -> None:
        self._stopped = True

    def kick(self) -> None:
        """Something changed (a turn, a free place, a node): file what can be filed now."""
        if self._stopped or not self._waiting:
            return
        if self._running:
            self._again = True
            return
        self._running = True  # claimed here, so a second call in the same breath waits
        spawn(self._work())

    @background_work
    async def _work(self) -> None:
        # whoever kicked the queue started this: the turns need not be theirs
        set_job_context(
            user_id=None, conversation_id=None, message_id=None, task_id=None, program_id=None
        )
        try:
            while self._waiting and not self._stopped:
                self._again = False
                self._drop_old()
                fresh = {m: t for m, t in self._waiting.items() if t.fresh}
                for turn in fresh.values():
                    turn.fresh = False  # one look each, whatever comes of it
                if not self._waiting:
                    return
                model = await self._model()
                if model is None and fresh:
                    model = await self._woken(fresh)
                if model is None:
                    if self._again:
                        continue
                    return
                message_id = min(self._waiting)
                turn = self._waiting[message_id]
                set_job_context(
                    user_id=turn.user_id,
                    conversation_id=turn.conversation_id,
                    message_id=message_id,
                )
                try:
                    mine = await self._model()  # one this person may use (D157)
                    settled = mine is not None and await self._settled(mine, message_id, turn)
                except Exception:  # this turn's own trouble: it must not hold up the others
                    log.exception("akten: turn %d could not be filed", message_id)
                    settled = False
                if settled:
                    self._waiting.pop(message_id, None)
                    continue
                turn.tries += 1
                if turn.tries >= TRIES:
                    log.info("akten: turn %d keeps its suggestion", message_id)
                    self._waiting.pop(message_id, None)
        except Exception:
            log.exception("akten: filing the turns stopped")
        finally:
            self._running = False

    def _drop_old(self) -> None:
        oldest = hub_now() - KEEP
        self._waiting = {m: t for m, t in self._waiting.items() if t.since > oldest}

    async def _model(self) -> str | None:
        """``model@node`` of a model that passed the bar and can answer now, else ``None``."""
        allowed = self.gateway.background_allowed()
        busy = {a["node"] for a in self.gateway.activity()}
        for m in await self.gateway.list_models():
            if not akten.passed_bar(self.settings, m["id"]):
                continue
            for entry in m["topcoat"]["nodes"]:
                if (
                    entry.get("loaded")
                    and entry["node"] not in busy
                    and (allowed is None or entry["node"] in allowed)
                    and entry.get("state", "available") not in BLOCKED_STATES
                ):
                    return f"{m['id']}@{entry['node']}"
        return None

    def _asleep(self) -> list[str]:
        """``model@node`` of the nodes that hold a measured model loaded as their house model,
        when background work may use them. Not one whose last wake failed a moment ago."""
        policy, allowed = self.gateway.policy, self.gateway.background_allowed()
        return [
            f"{model}@{node}"
            for node, model in policy.house.items()
            if akten.passed_bar(self.settings, model)
            and policy.keeps_house_loaded(node)
            and (allowed is None or node in allowed)
            and not self.gateway.wake_failed_lately(node)
        ]

    async def _needed(self, turns: dict[int, _Turn]) -> bool:
        """Whether one of these turns needs the question; what is settled stops waiting."""
        needed = False
        for message_id, turn in turns.items():
            try:
                question = await self._question(message_id, turn)
            except Exception:  # this turn's own trouble: it wakes nothing and holds up no other
                log.exception("akten: turn %d could not be read", message_id)
                continue
            if question is None:
                self._waiting.pop(message_id, None)
            elif emoji_for(question[0]) is None:  # a mere "thanks" waits for the next occasion
                needed = True
        return needed

    async def _woken(self, fresh: dict[int, _Turn]) -> str | None:
        """Wake a sleeping node when one of the turns that just ended (``fresh``) needs the
        question, and wait until its house model is loaded and free. A turn that waited before is
        no reason to wake; it is filed along. ``None``: there is no such node, it did not come, or
        it has other work (the place that frees starts the turns then)."""
        if not await self._needed(fresh):
            return None
        for requested in self._asleep():
            try:
                if not await self.gateway.offline_nodes(requested):
                    continue  # it is up: busy, in a game or still loading
                if not await self.gateway.fell_asleep_by_itself(requested.partition("@")[2]):
                    log.info("akten: %s stays off, it did not fall asleep by itself", requested)
                    continue
                with asked_by_person():  # the person's turn, not a timer
                    await self.gateway.route(requested)
            except GatewayError as exc:  # also: background work is paused by an admin
                log.info("akten: %s was not woken (%s)", requested, exc.code)
                continue
            deadline = asyncio.get_running_loop().time() + LOAD_SECONDS
            while not self._stopped:
                model = await self._model()
                if model is not None or asyncio.get_running_loop().time() >= deadline:
                    return model
                await asyncio.sleep(LOAD_POLL_SECONDS)
        return None

    async def _question(self, message_id: int, turn: _Turn) -> tuple[str, str, akten.Desk] | None:
        """What the model is asked for this turn: the message, the turns before it and the places.
        ``None``: nothing to ask (it is settled, gone, or the person has no place yet)."""
        user_id, conversation_id = turn.user_id, turn.conversation_id
        async with self.sm() as db:
            row = await db.scalar(
                select(TurnFiling).where(
                    TurnFiling.user_id == user_id, TurnFiling.message_id == message_id
                )
            )
            if row is not None and akten.is_decided(row):
                return None
            said = await _said(db, user_id, conversation_id, message_id)
            if said is None:
                return None  # the conversation or the message is gone
            desk = await akten.desk(db, user_id, conversation_id, before=message_id)
        return (*said, desk) if desk.keys else None

    async def _settled(self, model: str, message_id: int, turn: _Turn) -> bool:
        """Ask for the place of one turn and file it. ``False``: no usable answer, try again."""
        user_id, conversation_id = turn.user_id, turn.conversation_id
        question = await self._question(message_id, turn)
        if question is None:
            return True
        text, history, desk = question
        answer = await akten_place.ask(self.gateway, model, text, history, desk)
        if answer is None:
            return False
        place = desk.place(akten_place.settled(text, answer, desk))
        try:
            filed = await akten.TurnFilings(self.sm).file_undecided(
                user_id, conversation_id, message_id, place.id if place is not None else None
            )
        except NotFound:
            return True  # deleted, or the place was closed meanwhile
        except IntegrityError:
            return False  # filed at the same moment by someone else: look again
        if filed is not None:
            if place is not None and place.confidential and self.digester is not None:
                # the chat's summary may already hold this turn: the digest drops it, as after
                # the person's click (api/chat.py file_turn)
                self.digester.after_answer(user_id, conversation_id)
            self.bus.publish(
                EVENT,
                {
                    "conversation_id": str(conversation_id),
                    "message_id": message_id,
                    "_user": str(user_id),
                },
            )
        return True


async def _said(
    db: AsyncSession, user_id: uuid.UUID, conversation_id: uuid.UUID, message_id: int
) -> tuple[str, str] | None:
    """The person's message that ``message_id`` answers and the last turns before it."""
    rows = list(
        await db.execute(
            select(Message.role, Message.content)
            .where(
                Message.user_id == user_id,
                Message.conversation_id == conversation_id,
                Message.id < message_id,
                Message.role.in_(("user", "assistant")),
            )
            .order_by(Message.id.desc())
            .limit(HISTORY + 1)
        )
    )
    if not rows or rows[0][0] != "user" or not (rows[0][1] or "").strip():
        return None
    earlier = [
        f"{role}: {' '.join((content or '').split())[:HISTORY_CHARS]}"
        for role, content in reversed(rows[1:])
    ]
    return rows[0][1], "\n".join(earlier)
