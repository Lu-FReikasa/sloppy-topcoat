"""Will a model fit a node, as a number (#672): the Verwaltung agent's ``models.fit``.

A virtual tool of the hub on the node ``models`` (next to ``models.downloads``): it asks no node
and changes nothing. For a model in a node's inventory it reads the file size and the header facts
the node reported (``models[].gguf``: layers, KV heads, head sizes, sliding window) and judges the
fit on each compute node from its last heartbeat with ``model_fit.estimate``: the card's VRAM
after other programs, the node's own VRAM margin (#673) and its free RAM. The answer names the
parts (weights, KV cache, overhead), the layers that would stay on the card and why.

Topcoat's own loaded models count as free: the hub unloads them for a load (D129). A node older
than #672 reports no layer shapes; the KV cache is then memfit's guess and the row says so.

Admins only, like ``models.downloads``: it shows every node's memory.
"""

from collections.abc import Mapping
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from topcoat_hub import model_fit
from topcoat_hub.model_downloads import MODELS_NODE, MODELS_NODE_ID
from topcoat_hub.models import Node, NodeInventory
from topcoat_hub.tools import Caller, ToolError

CAPABILITY = "models.fit"
DEFAULT_CONTEXT = 8192
MAX_CONTEXT = 1 << 20
MAX_SLOTS = 16
MAX_NODES = 12
MAX_LAYERS = 4096  # as the header reader and the protocol's per-layer arrays

SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["model"],
    "properties": {
        "model": {
            "type": "string",
            "maxLength": 200,
            "description": "the model's name as a node's inventory lists it",
        },
        "node": {
            "type": "string",
            "maxLength": 63,
            "description": "judge the fit on this node only (its name); default: every compute "
            "node",
        },
        "context": {
            "type": "integer",
            "minimum": 512,
            "maximum": MAX_CONTEXT,
            "description": "tokens of context per slot; default: the node's setting for the model, "
            f"else its default context, else {DEFAULT_CONTEXT}",
        },
        "slots": {
            "type": "integer",
            "minimum": 1,
            "maximum": MAX_SLOTS,
            "description": "parallel slots; default: the node's setting for the model, else 1",
        },
    },
}
DESCRIPTION = (
    "Whether a model that is on a node fits a node's graphics card, computed (read only, it asks "
    "no node): from the file size and the model's header (layers, KV heads) the weights, the KV "
    "cache for the context and the runner's overhead, against the card's VRAM after other "
    "programs and the node's VRAM margin, and the free RAM for what does not fit. Verdict per "
    "node: fits, partial_offload (with the layers that stay on the card) or does_not_fit, with "
    "each number and the reasons. Use it for 'will X fit on Y', 'how big is the KV cache at 32k', "
    "'how much context fits'. Give the numbers it returns; do not estimate them yourself."
)


def tool() -> dict[str, Any]:
    return {
        "node_id": str(MODELS_NODE_ID),
        "node": MODELS_NODE,
        "capability": CAPABILITY,
        "description": DESCRIPTION,
        "input_schema": SCHEMA,
    }


def _obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def meta_from_facts(facts: Mapping[str, Any] | None) -> model_fit.GgufMeta | None:
    """The header facts a node reported (inventory ``models[].gguf``) as ``GgufMeta``; None when
    they hold no layer count (a node older than #672, or a file it could not read)."""
    if not isinstance(facts, Mapping):
        return None

    def n(key: str) -> int:
        v = _int(facts.get(key))
        return v if v is not None and v > 0 else 0

    blocks = n("block_count")
    if not blocks or blocks > MAX_LAYERS:
        return None
    kv_layers = facts.get("head_count_kv_layers")
    swa_layers = facts.get("sliding_window_layers")
    return model_fit.GgufMeta(
        architecture=str(facts.get("architecture") or ""),
        block_count=blocks,
        embedding_length=n("embedding_length"),
        head_count=n("head_count"),
        head_count_kv=n("head_count_kv"),
        key_length=n("key_length"),
        value_length=n("value_length"),
        context_length=n("context_length"),
        expert_count=n("expert_count"),
        sliding_window=n("sliding_window"),
        swa_pattern=n("sliding_window_pattern"),
        swa_layers=tuple(bool(f) for f in swa_layers) if isinstance(swa_layers, list) else (),
        key_length_swa=n("key_length_swa"),
        value_length_swa=n("value_length_swa"),
        shared_kv_layers=n("shared_kv_layers"),
        head_count_kv_layers=(
            tuple(v if _int(v) is not None and v > 0 else 0 for v in kv_layers)
            if isinstance(kv_layers, list)
            else ()
        ),
    )


def _setting(runner: dict[str, Any], per_model: str, default: str, model: str) -> int | None:
    value = _int(_obj(runner.get(per_model)).get(model))
    if value is None or value <= 0:
        value = _int(runner.get(default))
    return value if value is not None and value > 0 else None


def _split_cards(
    runner: Mapping[str, Any], reported: Any, hardware: Mapping[str, Any], model: str
) -> list[dict[str, Any]]:
    """The discrete GPUs a model can be split over. The CUDA build sees NVIDIA cards only, the CPU
    build none. Which build runs: the model's own backend, else the node's configured one, else
    (auto) the one the node ``reported``; a node that reported none picks it as its
    llamacpp.SelectBackendFor does."""
    cards = [
        g for g in hardware.get("gpus") or [] if isinstance(g, dict) and not g.get("integrated")
    ]
    backend = _obj(_obj(runner.get("model_backends")).get(model)).get("backend")
    if not backend:
        backend = runner.get("backend") or "auto"
        if backend == "auto" and reported:
            backend = reported
    if backend == "cpu":
        return []
    vendors = {g.get("vendor") for g in cards}
    if backend == "cuda" or (backend == "auto" and "nvidia" in vendors and "amd" not in vendors):
        return [g for g in cards if g.get("vendor") == "nvidia"]
    return cards


def machine(
    config: Mapping[str, Any] | None,
    inventory: Mapping[str, Any] | None,
    status: Mapping[str, Any] | None,
    model: str,
) -> tuple[model_fit.Node, list[str]]:
    """What the fit needs of a node from its config, inventory and last heartbeat, and notes on
    how it was read. ``model`` is split over the discrete GPUs its llama.cpp build can use;
    an integrated GPU counts as system memory. Topcoat's own loaded models count as free."""
    inv, st = _obj(inventory), _obj(status)
    hardware = _obj(inv.get("hardware"))
    usage = {g.get("index"): g for g in st.get("gpus") or [] if isinstance(g, dict)}
    loaded = [m for m in st.get("loaded", inv.get("loaded")) or [] if isinstance(m, dict)]
    notes: list[str] = []
    cards: list[tuple[int, int]] = []  # (total, foreign)
    runner = _obj(_obj(config).get("runner"))
    reported = _obj(inv.get("runner")).get("backend")
    # Topcoat's own model processes; a split model lies on several cards, so each MB counts once
    own = sum(_int(m.get("vram_used_mb")) or 0 for m in loaded)
    for g in _split_cards(runner, reported, hardware, model):
        total = _int(g.get("vram_total_mb")) or 0
        used = _obj(usage.get(g.get("index")))
        foreign = _int(used.get("foreign_vram_used_mb"))
        if foreign is None:  # all use minus Topcoat's own model processes
            in_use = _int(used.get("vram_used_mb")) or 0
            foreign = max(in_use - own, 0)
            own -= in_use - foreign
        if total > 0:
            cards.append((total, foreign))
    cards.sort(key=lambda card: card[0] - card[1], reverse=True)
    best = cards[0] if cards else None
    if len(cards) > 1:
        notes.append(f"{len(cards)} GPUs: the model's layers are split over them")
    if best is None and any(_obj(g).get("integrated") for g in hardware.get("gpus") or []):
        notes.append("integrated GPU: the model counts against system RAM")
    ram_total = _int(hardware.get("ram_total_mb"))
    ram_used = _int(st.get("ram_used_mb"))
    ram_free = None
    if ram_total is not None and ram_used is not None:
        own_ram = sum(_int(m.get("ram_used_mb")) or 0 for m in loaded)
        ram_free = max(ram_total - ram_used + own_ram, 0)
    guard = _obj(_obj(_obj(config).get("runner")).get("memory_guard"))
    reserve = _int(guard.get("reserve_mb")) or 0
    if reserve <= 0 and ram_total:
        reserve = max(4096, ram_total * 12 // 100)  # the node's automatic reserve (memfit)
    if loaded:
        notes.append("Topcoat's own loaded models are counted as unloaded")
    node = model_fit.Node(
        vram_total_mb=best[0] if best else 0,
        vram_foreign_mb=best[1] if best else 0,
        other_cards_free_mb=tuple(max(total - foreign, 0) for total, foreign in cards[1:]),
        other_cards_total_mb=sum(total for total, _ in cards[1:]),
        ram_free_mb=ram_free,
        ram_reserve_mb=reserve,
    )
    return node, notes


def judge(
    model: str,
    holder: Mapping[str, Any],
    target_name: str,
    config: Mapping[str, Any] | None,
    inventory: Mapping[str, Any] | None,
    status: Mapping[str, Any] | None,
    context: int | None = None,
    slots: int | None = None,
) -> dict[str, Any]:
    """One node's row: the fit of the inventory entry ``holder`` on that node."""
    runner = _obj(_obj(config).get("runner"))
    ctx = (
        context
        or _setting(runner, "model_context_lengths", "default_context_length", model)
        or DEFAULT_CONTEXT
    )
    n_slots = slots or _setting(runner, "model_n_parallel", "n_parallel", model) or 1
    meta = meta_from_facts(_obj(holder.get("gguf")))
    node, notes = machine(config, inventory, status, model)
    margin = model_fit.node_margin_mb(config)
    fit = model_fit.estimate(
        _int(holder.get("size_bytes")) or 0, meta, ctx, node, slots=n_slots, margin_mb=margin
    )
    out: dict[str, Any] = {
        "node": target_name,
        "verdict": fit.verdict,
        "context": ctx,
        "slots": n_slots,
        "weights_mb": fit.weights_mb,
        "kv_cache_mb": fit.kv_mb,
        "kv_from_header": fit.kv_from_header,
        "overhead_mb": fit.overhead_mb,
        "need_mb": fit.need_mb,
        "vram_total_mb": node.vram_total_mb + node.other_cards_total_mb,
        "vram_free_mb": fit.vram_free_mb,
        "vram_margin_mb": margin,
        "ram_need_mb": fit.ram_need_mb,
        "ram_free_mb": node.ram_free_mb,
        "reasons": fit.reasons + notes,
    }
    if node.vram_total_mb > 0:
        out["gpu_layer_share"] = round(fit.gpu_layer_share, 2)
        if meta:
            on_gpu = round(fit.gpu_layer_share * meta.block_count)
            out["layers_on_gpu"] = f"{on_gpu} of {meta.block_count}"
    if meta and meta.context_length and ctx > meta.context_length:
        out["reasons"].append(f"the model was trained for {meta.context_length} tokens only")
    return out


class FitService:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self.sessionmaker = sessionmaker

    async def _nodes(self) -> list[tuple[Node, NodeInventory | None]]:
        async with self.sessionmaker() as db:
            rows = (
                await db.execute(
                    select(Node, NodeInventory)
                    .outerjoin(NodeInventory, NodeInventory.node_id == Node.id)
                    .order_by(Node.name)
                )
            ).all()
        return [(n, i) for n, i in rows]

    async def offer(self, caller: Caller) -> list[dict[str, Any]]:
        """For an admin, while some node lists a model."""
        if not caller.admin:
            return []
        for _, inv in await self._nodes():
            if inv is not None and _obj(inv.inventory).get("models"):
                return [tool()]
        return []

    async def run_tool(self, caller: Caller, tool_input: dict[str, Any]) -> dict[str, Any]:
        if not caller.admin:
            raise ToolError(403, "admin_only", "only an admin sees the memory of the nodes")
        unknown = set(tool_input) - set(SCHEMA["properties"])
        if unknown:
            raise ToolError(
                422,
                "invalid_input",
                f"unknown input: {', '.join(sorted(unknown))}; remove it. {CAPABILITY} takes "
                f"only: {', '.join(SCHEMA['properties'])}",
            )
        model = tool_input.get("model")
        if not isinstance(model, str) or not model.strip() or len(model) > 200:
            raise ToolError(422, "invalid_input", "model must be a model's name")
        model = model.strip()
        only = tool_input.get("node")
        if only is not None and (not isinstance(only, str) or len(only) > 63):
            raise ToolError(422, "invalid_input", "node must be a node's name")
        context, slots = tool_input.get("context"), tool_input.get("slots")
        if context is not None and (_int(context) is None or not 512 <= context <= MAX_CONTEXT):
            raise ToolError(422, "invalid_input", f"context must be 512 to {MAX_CONTEXT}")
        if slots is not None and (_int(slots) is None or not 1 <= slots <= MAX_SLOTS):
            raise ToolError(422, "invalid_input", f"slots must be 1 to {MAX_SLOTS}")

        nodes = await self._nodes()
        holder: dict[str, Any] | None = None
        held_on: list[str] = []
        for node, inv in nodes:
            for m in _obj(inv.inventory if inv else None).get("models") or []:
                if not isinstance(m, dict) or str(m.get("name", "")).lower() != model.lower():
                    continue
                held_on.append(node.name)
                # the entry with layer shapes wins (a node with the newer build)
                if holder is None or (
                    meta_from_facts(_obj(m.get("gguf")))
                    and not meta_from_facts(_obj(holder.get("gguf")))
                ):
                    holder = m
        if holder is None:
            known = sorted(
                {
                    str(m.get("name"))
                    for _, inv in nodes
                    for m in _obj(inv.inventory if inv else None).get("models") or []
                    if isinstance(m, dict) and m.get("name")
                }
            )
            raise ToolError(
                404,
                "unknown_model",
                f"no node lists a model {model!r}; the nodes list: "
                + (", ".join(known[:40]) or "none"),
            )
        rows = []
        for node, inv in nodes:
            config = node.config if isinstance(node.config, dict) else {}
            if only is not None and node.name.lower() != only.strip().lower():
                continue
            if only is None and "gpu" not in (config.get("roles") or []):
                continue  # a tool node holds no models
            rows.append(
                judge(
                    str(holder.get("name")),
                    holder,
                    node.name,
                    config,
                    inv.inventory if inv else None,
                    inv.status if inv else None,
                    context,
                    slots,
                )
            )
            if len(rows) >= MAX_NODES:
                break
        if only is not None and not rows:
            raise ToolError(404, "unknown_node", f"no node is called {only!r}")
        out: dict[str, Any] = {
            "model": holder.get("name"),
            "size_mb": -(-(_int(holder.get("size_bytes")) or 0) // model_fit.MB),
            "on_nodes": held_on,
            "fits": rows,
        }
        return {"ok": True, "output": out, "bytes": len(str(out))}
