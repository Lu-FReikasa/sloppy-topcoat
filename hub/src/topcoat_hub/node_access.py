"""Who may have a node's models answer for them (D157): the one rule, for the gateway and for the
node capabilities that run a model (voice)."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub.models import Node, NodeShare, User


def node_users(
    owner_id: uuid.UUID | None, admins: frozenset[uuid.UUID], shares: frozenset[uuid.UUID]
) -> frozenset[uuid.UUID]:
    """The house's nodes (an admin's, or nobody's) serve every administrator, another person's
    node its owner; both also whoever it is shared with."""
    house = owner_id is None or owner_id in admins
    return (admins if house else frozenset({owner_id} if owner_id else ())) | shares


async def closed_nodes(db: AsyncSession, person: uuid.UUID) -> set[uuid.UUID]:
    """The ids of the nodes that may not answer for ``person``."""
    admins = frozenset((await db.scalars(select(User.id).where(User.role == "admin"))).all())
    shared = set(
        (await db.scalars(select(NodeShare.node_id).where(NodeShare.user_id == person))).all()
    )
    rows = (await db.execute(select(Node.id, Node.owner_id))).all()
    return {
        node_id
        for node_id, owner in rows
        if node_id not in shared and person not in node_users(owner, admins, frozenset())
    }
