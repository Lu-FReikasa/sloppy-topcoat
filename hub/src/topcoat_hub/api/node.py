"""Node-facing endpoints: pairing and the node WebSocket (docs/PROTOCOL.md)."""

import asyncio
import contextlib
import json
import logging
import secrets
import uuid
from collections.abc import Mapping
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub.api.misc_answers import Challenge
from topcoat_hub.auth import client_address, hash_secret
from topcoat_hub.db import get_db
from topcoat_hub.gateway import spawn
from topcoat_hub.house_residents import keep_house_resident
from topcoat_hub.live import NodeSession
from topcoat_hub.models import Node, NodeAlias, PairingCode
from topcoat_hub.nodeauth import parse_authorization, signed_message, verify_signature
from topcoat_hub.protocol import (
    PROTOCOL_VERSION,
    SUPPORTED_VERSIONS,
    ProtocolError,
    config_hash,
    default_build_config,
    default_dev_config,
    default_node_config,
    default_tools_config,
    envelope,
    parse_ts,
)
from topcoat_hub.ratelimit import AddressLimiter
from topcoat_hub.resident_keeper import EVENT_RELOAD_PAUSED, EVENT_RELOAD_READY
from topcoat_hub.service import NodeService, utcnow
from topcoat_hub.services import services

log = logging.getLogger(__name__)
router = APIRouter()

# Requests per client address and minute on the two endpoints a node reaches before it is known
# (ratelimit.py): pairing guesses one-time codes, a challenge flood would push out real nonces.
PAIRINGS_PER_MINUTE = 10
CHALLENGES_PER_MINUTE = 30
# The two bodies are a few hundred bytes (proto pair_request, challenge_request).
MAX_UNAUTHENTICATED_BODY = 8 * 1024

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I lookalikes

# WebSocket close codes (4000-4999 are application-defined).
CLOSE_UNAUTHORIZED = 4401
CLOSE_PROTOCOL = 4400
CLOSE_REPLACED = 4409
CLOSE_HELLO_TIMEOUT = 4408
CLOSE_ASLEEP = 1001  # going away: the machine sleeps
# Seconds between a node's word "sleeping" and the end of its session here. A frozen machine closes
# no connection: until the ping failed (over a minute, live 2026-12-23) the hub took it for awake,
# offered its voice and woke nobody. Longer than the node takes to unload and to fall asleep, so a
# node that reconnects at once does not do it just before it sleeps.
ASLEEP_AFTER = 8.0

# Messages a node may send after hello.
NODE_MESSAGE_TYPES = {
    "inventory",
    "heartbeat",
    "action_result",
    "event",
    "queued_events",
    "proxy_chunk",
    "proxy_end",
    "proxy_status",
    # a live dialogue's frames and its end (D127, #251): routed like gateway streams
    "dialogue_frame",
    "dialogue_end",
}


# what goes to a stream of the session as it comes, with no DB write per message
STREAM_MESSAGES = ("proxy_chunk", "proxy_end", "proxy_status", "dialogue_frame", "dialogue_end")


def new_pairing_code() -> str:
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


def _http_error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, detail={"code": code, "message": message})


def _limit(request: Request, name: str) -> None:
    """429 when the caller's address has used up its requests on this endpoint for now."""
    limiter: AddressLimiter | None = getattr(services(request), name, None)
    address = client_address(request.client)
    if limiter is not None and not limiter.take(address):
        wait = limiter.retry_after(address)
        raise HTTPException(
            429,
            detail={"code": "too_many_requests", "message": f"try again in {wait} s"},
            headers={"Retry-After": str(wait)},
        )


async def small_json(request: Request, limit: int = MAX_UNAUTHENTICATED_BODY) -> Any:
    """The JSON body of a request that is not signed in yet, read up to ``limit`` bytes: a larger
    body is refused before it is held in memory (uvicorn sets no limit of its own)."""
    declared = request.headers.get("content-length")
    if declared is not None and (not declared.isdigit() or int(declared) > limit):
        raise _http_error(413, "too_large", f"the body may hold at most {limit} bytes")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > limit:
            raise _http_error(413, "too_large", f"the body may hold at most {limit} bytes")
    try:
        return json.loads(data)
    except ValueError as exc:
        raise _http_error(400, "invalid_request", f"body is not JSON: {exc}") from exc


@router.post("/api/node/pair")
async def pair(request: Request, db: AsyncSession = Depends(get_db)) -> dict[str, str]:
    """Exchange a one-time pairing code for a node identity (the node keeps its private key)."""
    _limit(request, "pairings")
    schemas = services(request).schemas
    body = await small_json(request)
    try:
        schemas.validate("pair_request", body)
    except ProtocolError as exc:
        raise _http_error(400, "invalid_request", str(exc)) from exc

    code = await db.scalar(
        select(PairingCode)
        .where(PairingCode.code_hash == hash_secret(body["code"]))
        .with_for_update()
    )
    if code is None:
        raise _http_error(404, "invalid_code", "unknown pairing code")
    if code.used_at is not None or code.expires_at <= utcnow():
        raise _http_error(410, "code_expired", "pairing code expired or already used")
    if await db.scalar(select(Node.id).where(Node.name == body["name"])) is not None:
        raise _http_error(409, "name_taken", f"a node named {body['name']!r} already exists")
    if await db.get(NodeAlias, body["name"]) is not None:  # an earlier name still leads to a node
        raise _http_error(
            409, "name_taken", f"{body['name']!r} was the name of a node and still leads to it"
        )

    settings = services(request).settings
    if body.get("role") == "tools":
        config = default_tools_config(settings.heartbeat_interval_seconds)
    elif body.get("role") == "dev":
        config = default_dev_config(settings.heartbeat_interval_seconds)
    elif body.get("role") == "build":
        config = default_build_config(settings.heartbeat_interval_seconds)
    else:
        config = default_node_config(body["os"], settings.heartbeat_interval_seconds)
    node = Node(
        id=uuid.uuid4(),
        name=body["name"],
        os=body["os"],
        arch=body["arch"],
        public_key=body["public_key"],
        state="offline",
        agent_version=body.get("agent_version"),
        config=config,
        config_hash=config_hash(config),
        owner_id=code.user_id,  # D157: the code says whose machine this is
    )
    db.add(node)
    await db.flush()
    code.used_at = utcnow()
    code.node_id = node.id
    await db.commit()

    service: NodeService = services(request).nodes
    await service.record_event(node.id, "paired", {"name": node.name, "user_id": str(code.user_id)})
    await service.publish_node(node.id)
    response = {"node_id": str(node.id)}
    schemas.validate("pair_response", response)
    return response


@router.post("/api/node/challenge", response_model=Challenge)
async def challenge(request: Request) -> dict[str, Any]:
    """Hand out a single-use nonce for the WebSocket authentication (nodeauth.py)."""
    _limit(request, "challenge_limit")
    schemas = services(request).schemas
    body = await small_json(request)
    try:
        schemas.validate("challenge_request", body)
    except ProtocolError as exc:
        raise _http_error(400, "invalid_request", str(exc)) from exc
    store = services(request).challenges
    nonce = store.issue(uuid.UUID(body["node_id"]))
    response = {"nonce": nonce, "expires_in": int(store.ttl_seconds)}
    schemas.validate("challenge_response", response)
    return response


async def authenticate_node(state: Any, headers: Mapping[str, str]) -> Node | None:
    """Check the signed nonce of a request (WebSocket upgrade or node download); None refuses."""
    auth = parse_authorization(headers)
    if auth is None:
        return None
    if not state.challenges.consume(auth.node_id, auth.nonce):
        return None
    async with state.sessionmaker() as db:
        node = await db.get(Node, auth.node_id)
    if node is None:
        return None
    if not verify_signature(
        node.public_key, signed_message(str(auth.node_id), auth.nonce), auth.signature
    ):
        log.warning("node %s: invalid signature", auth.node_id)
        return None
    return node


async def _authenticate(ws: WebSocket) -> Node | None:
    return await authenticate_node(services(ws), ws.headers)


async def authenticated_node(request: Request) -> Node:
    """Dependency of the node-facing HTTP endpoints."""
    node = await authenticate_node(services(request), request.headers)
    if node is None:
        raise HTTPException(
            401, detail={"code": "unauthorized", "message": "missing or invalid node signature"}
        )
    return node


async def create_pairing_code(db: AsyncSession, user_id: str, ttl_seconds: int) -> dict[str, str]:
    code = new_pairing_code()
    expires_at = utcnow() + timedelta(seconds=ttl_seconds)
    db.add(
        PairingCode(code_hash=hash_secret(code), user_id=uuid.UUID(user_id), expires_at=expires_at)
    )
    await db.commit()
    return {"code": code, "expires_at": expires_at.isoformat()}


async def _send_error(
    session_ws: WebSocket, code: str, message: str, re: str | None, v: int = PROTOCOL_VERSION
) -> None:
    await session_ws.send_text(
        json.dumps(envelope("error", {"code": code, "message": message}, re, v))
    )


@router.websocket("/api/node/ws")
async def node_ws(ws: WebSocket) -> None:
    state = services(ws)
    service: NodeService = state.nodes
    schemas = state.schemas

    node = await _authenticate(ws)
    if node is None:
        await ws.close(code=CLOSE_UNAUTHORIZED)  # before accept(): handshake gets HTTP 403
        return
    await ws.accept()

    try:
        hello = json.loads(
            await asyncio.wait_for(ws.receive_text(), state.settings.hello_timeout_seconds)
        )
    except TimeoutError:
        await ws.close(code=CLOSE_HELLO_TIMEOUT)
        return
    except (WebSocketDisconnect, ValueError):
        await ws.close(code=CLOSE_PROTOCOL)
        return

    session = NodeSession(
        node_id=node.id, websocket=ws, peer_ip=ws.client.host if ws.client else None
    )
    version = hello.get("v") if isinstance(hello, dict) else None
    reject: str | None = None
    if version not in SUPPORTED_VERSIONS and isinstance(version, int):
        # Stay connected read-only: no config, no actions (docs/PROTOCOL.md "Versioning"). The
        # refusal is sent after the state is stored (below), so whoever acts on it reads "degraded".
        session.read_only = True
        reject = f"protocol version {version} not supported"
    else:
        try:
            if isinstance(version, int):
                session.version = version
            state.schema_sets.get(version, schemas).validate_message(hello)
            if hello["type"] != "hello":
                raise ProtocolError("first message must be hello")
            if hello["body"]["node_id"] != str(node.id):
                raise ProtocolError("node_id does not match the authenticated node")
            session.features = frozenset(hello["body"].get("features") or [])
        except ProtocolError as exc:
            await _send_error(ws, "invalid_message", str(exc), None, session.version)
            await ws.close(code=CLOSE_PROTOCOL)
            return

    config, config_hash_ = node.config, node.config_hash
    if not session.read_only:
        # before the session is registered, so the change is not pushed twice
        config, config_hash_ = await _keep_house_model(state, node)

    previous = state.sessions.add(session)
    if previous is not None:
        previous.fail_all()
        await _close_quietly(previous.websocket, CLOSE_REPLACED)

    values: dict[str, Any] = {"last_seen": utcnow(), "state": "degraded"}
    if not session.read_only:
        values.update(state="available", agent_version=hello["body"]["agent_version"])
    await service.update_node(node.id, **values)
    await service.record_event(
        node.id, "connected", {"read_only": session.read_only, "protocol_version": session.version}
    )
    if reject is not None:
        await _send_error(ws, "upgrade_required", reject, None)
    if session.version != PROTOCOL_VERSION and not session.read_only:
        log.warning(
            "node %s speaks protocol v%d; the hub speaks v%d and accepts v%d for one more "
            "release only: update the node",
            node.name,
            session.version,
            PROTOCOL_VERSION,
            session.version,
        )
    log.info("node %s (%s) connected", node.name, node.id)

    try:
        if not session.read_only:
            # hub mode (D129) and the node's live folder releases (D137)
            config, sent_hash = await service.sent_config(node.id, config, session.features)
            await session.send(
                envelope("config", {"config_hash": sent_hash or config_hash_, "config": config})
            )
            state.sessions.mark_ready(session)  # a read call that waited may go now (#397)
        await service.publish_node(node.id)
        while True:
            try:
                raw = await ws.receive_text()
            except RuntimeError:
                break  # we closed the socket ourselves (session replaced)
            await _handle_message(session, raw)
    except WebSocketDisconnect:
        pass
    finally:
        # Shielded: the cleanup must finish even if the handler task is being cancelled. It is a
        # task of the hub (``spawn``), so the shutdown ends it before the engine goes: a cleanup
        # dropped in the middle of its query kept its connection "idle in transaction" and hung
        # the next test's TRUNCATE (the last leak of the suite hang).
        cleanup = spawn(_on_disconnect(session))
        await asyncio.shield(cleanup)


async def _keep_house_model(state: Any, node: Node) -> tuple[dict[str, Any], str]:
    """Make the node's house model an auto-reloading resident again (plan step 1.6; an on-demand
    node: no resident) and return the config to send. A failure leaves the stored config as it
    was: the node still connects."""
    gateway = getattr(state, "gateway", None)
    if gateway is None:
        return node.config, node.config_hash
    model = gateway.policy.house.get(node.name)
    if not model:
        return node.config, node.config_hash
    keep = gateway.policy.keeps_house_loaded(node.name)
    try:
        config, hash_, _ = await keep_house_resident(
            state.nodes, state.schemas, node.id, model, keep=keep, source="house_reconnect"
        )
    except (LookupError, ProtocolError) as exc:
        log.warning("node %s: could not keep house model %s: %s", node.name, model, exc)
        return node.config, node.config_hash
    return config, hash_


async def _on_disconnect(session: NodeSession) -> None:
    state = services(session.websocket)
    if state.sessions.remove(session):
        state.metrics.forget(session.node_id)
        keeper = _keeper(state)
        if keeper is not None:
            keeper.forget(session.node_id)
        service: NodeService = state.nodes
        await service.update_node(session.node_id, state="offline")
        await service.record_event(session.node_id, "disconnected", {})
        await service.publish_node(session.node_id)
        log.info("node %s disconnected", session.node_id)


def _heed_sleep(session: NodeSession, kind: str) -> None:
    """The node says that its machine goes to sleep: end its session once it does. An ``error``
    after that is its word that the sleep failed: it stays."""
    if kind == "sleeping" and not session.going_to_sleep:
        session.going_to_sleep = True
        spawn(_end_asleep(session))
    elif kind == "error":
        session.going_to_sleep = False


async def _end_asleep(session: NodeSession) -> None:
    await asyncio.sleep(ASLEEP_AFTER)
    if session.going_to_sleep:
        await _on_disconnect(session)  # first: the close waits for an answer that never comes
        await _close_quietly(session.websocket, CLOSE_ASLEEP)


async def _close_quietly(ws: WebSocket, code: int) -> None:
    # the replaced socket is often already gone: starlette then raises WebSocketDisconnect, which
    # broke the new connection's handshake before its state was stored
    with contextlib.suppress(RuntimeError, OSError, WebSocketDisconnect):
        await ws.close(code=code)


async def _handle_message(session: NodeSession, raw: str) -> None:
    state = services(session.websocket)
    service: NodeService = state.nodes
    node_id = session.node_id

    if session.read_only:
        await service.update_node(node_id, last_seen=utcnow())
        return

    msg_id: str | None = None
    try:
        msg = json.loads(raw)
        msg_id = msg.get("id") if isinstance(msg, dict) else None
        state.schema_sets[session.version].validate_message(msg)
        if msg["type"] not in NODE_MESSAGE_TYPES:
            raise ProtocolError(f"nodes may not send {msg['type']!r}")
    except (ValueError, ProtocolError) as exc:
        log.warning("invalid message from node %s: %s", node_id, exc)
        await session.send(
            envelope("error", {"code": "invalid_message", "message": str(exc)}, msg_id)
        )
        return

    if msg["type"] in STREAM_MESSAGES:
        # Gateway traffic is hot: no DB write per chunk (last_seen comes with heartbeats).
        session.deliver(msg)
        return

    body = msg["body"]
    changed = False
    values: dict[str, Any] = {"last_seen": utcnow()}
    match msg["type"]:
        case "inventory":
            await service.store_inventory(node_id, inventory=body)
            changed = True
        case "heartbeat":
            await service.store_inventory(node_id, status=body)
            state.metrics.record(node_id, body)
            values["state"] = body["state"]
            changed = True
        case "action_result":
            if not session.resolve(msg):
                # The hub gave up waiting (a big model takes minutes to load); keep the outcome.
                name = session.pop_late(msg.get("re", ""))
                if name is not None:
                    await service.record_event(
                        node_id,
                        "action_late_result",
                        {"name": name, "ok": body["ok"], "error": body.get("error")},
                    )
        case "event" if body["kind"] == EVENT_RELOAD_READY:
            # a question to the hub, asked again while it holds: no row in the node's events
            keeper = _keeper(state)
            if keeper is not None:
                spawn(_answer_reload(keeper, node_id, body["data"]))
        case "event":
            await _store_event(service, node_id, msg, _keeper(state))
            _heed_sleep(session, body["kind"])
        case "queued_events":
            for event in body["events"]:
                await _store_event(service, node_id, event, _keeper(state))
    await service.update_node(node_id, **values)
    if changed:
        await service.publish_node(node_id)


def _keeper(state: Any) -> Any:
    """The hub's resident keeper (D129), or None (tests without a gateway)."""
    return getattr(getattr(state, "gateway", None), "residents", None)


async def _answer_reload(keeper: Any, node_id: uuid.UUID, data: dict[str, Any]) -> None:
    """The hub's word on a resident the node could load (D129); a load takes minutes, so it does
    not hold up the node's other messages."""
    try:
        await keeper.on_ready(node_id, data)
    except Exception:
        log.exception("reload_ready from node %s", node_id)


async def _store_event(
    service: NodeService, node_id: uuid.UUID, msg: dict[str, Any], keeper: Any = None
) -> None:
    body = msg["body"]
    kind, data = body["kind"], body["data"]
    if kind == EVENT_RELOAD_READY:
        return  # a question that held when it was asked; a queued one is stale (D129)
    is_new = await service.record_event(
        node_id, kind, data, ts=parse_ts(msg["ts"]), message_id=msg["id"]
    )
    # Side effects only for the first delivery; replays of queued events are no-ops.
    if is_new and kind == EVENT_RELOAD_PAUSED and keeper is not None:
        keeper.on_paused(node_id, data)  # the hub does not lift the node's flap guard (D129)
    if is_new and kind in ("transfer_ready", "transfer_progress") and service.transfers:
        await service.transfers.on_event(node_id, kind, data)  # model transfers (E2-07, D51)
        return
    if not (is_new and kind == "benchmark_finished" and "recommended_threads" in data):
        return
    threads = data["recommended_threads"]
    if await service.apply_recommended_threads(node_id, threads):
        await service.record_event(
            node_id, "config_changed", {"source": "benchmark", "threads": threads}
        )
        await service.publish_node(node_id)
