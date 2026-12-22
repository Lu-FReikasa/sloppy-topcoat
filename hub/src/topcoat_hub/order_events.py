"""An order that was made or changed its state is told to its owner's open pages (the event
``order_changed`` of the GUI stream), so its work card is up to date at once.

The end of the run itself (``agent_task``) comes too early for that: the order follows it a moment
later, and a card that asks in between still reads "running" (2026-12-22: up to two minutes old).
As with ``project_changed`` it is told after the commit, never before, whoever wrote the order.
``on_change`` is set by the app (main.py); none in scripts and tests."""

import logging
from collections.abc import Callable
from typing import Any

from sqlalchemy import event as sa_event
from sqlalchemy import inspect
from sqlalchemy.orm import Session, object_session

from topcoat_hub.models import Order

log = logging.getLogger(__name__)

_CHANGED = "order_changed"
on_change: Callable[[dict[str, Any]], None] | None = None


def _note(order: Order) -> None:
    session = object_session(order)
    if session is not None:
        session.info.setdefault(_CHANGED, {})[order.id] = {
            "id": str(order.id),
            "conversation_id": str(order.conversation_id) if order.conversation_id else None,
            "status": order.status,
            "_user": str(order.user_id),
        }


@sa_event.listens_for(Order, "after_insert")
def _made(_mapper: Any, _connection: Any, order: Order) -> None:
    _note(order)


@sa_event.listens_for(Order, "after_update")
def _updated(_mapper: Any, _connection: Any, order: Order) -> None:
    if inspect(order).attrs.status.history.has_changes():
        _note(order)


@sa_event.listens_for(Session, "after_commit")
def _announce(session: Session) -> None:
    changed = session.info.pop(_CHANGED, None)
    if not changed or on_change is None:
        return
    for data in changed.values():
        try:
            on_change(data)
        except Exception:  # telling a page must never fail a change
            log.exception("could not announce an order's change")


@sa_event.listens_for(Session, "after_rollback")
def _forget(session: Session) -> None:
    session.info.pop(_CHANGED, None)
