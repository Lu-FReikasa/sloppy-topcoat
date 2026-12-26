"""Will a model fit a node, estimated before the download (D134 S4, section 3 "The fit is code").

Pure: no database, no network, no node call. Two parts:

- ``read_header`` parses the metadata header of a GGUF file from bytes: the first part of a file, as
  the bounded range read of ``hf.files`` returns it, or a local file's first bytes. It reads the
  same fields as the node's ``node/internal/gguf`` package and skips everything else (vocabularies,
  merges). A header that ends before its last entry raises ``HeaderTruncated``: the caller reads a
  longer range or says "header not read", never guesses.
- ``estimate`` adds the file size, the KV cache for the application's context and the runner's
  overhead, and compares that with the card's VRAM after the foreign use, leaving a margin free (300
  MB, as ``scripts/dev/vram_fit.py`` judges a measured fit). The verdict is ``fits``,
  ``partial_offload`` (with the share of layers that would run on the CPU) or ``does_not_fit``.

The KV cache and overhead rules are the node's (``gguf.Meta.KVCacheBytesSlots``,
``memfit.Estimate``), so the estimate before a download and the node's memory guard at load time
agree. Once the model is measured on the node (D134 section 5), the measured numbers replace this
estimate.
"""

import struct
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

MB = 1 << 20

#: VRAM that stays free on the card after a fitting load when the node's config names no margin
#: (D134 section 3, #634). A node's own margin is ``runner.fit_margin_mb`` (#673): the node passes
#: it to llama-server as ``--fit-target`` and the estimate uses it too (``node_margin_mb``).
DEFAULT_MARGIN_MB = 300

#: RAM a discrete-GPU load needs on the host besides the spill-over (staging, host buffers), as
#: ``memfit.Estimate``.
HOST_STAGING_MB = 512

#: Compute buffers of each further card a model is split over, as ``memfit.PoolFreeMB``.
EXTRA_CARD_OVERHEAD_MB = 300

Verdict = Literal["fits", "partial_offload", "does_not_fit"]

_MAX_KV = 1 << 16
_MAX_STRING = 1 << 24
_MAX_LAYER_ARRAY = 1 << 12
_MAX_ARRAY_DEPTH = 4  # llama.cpp reads no nested arrays; a deep nest is a crafted file

# GGUF value types
_U8, _I8, _U16, _I16, _U32, _I32, _F32, _BOOL, _STRING, _ARRAY, _U64, _I64, _F64 = range(13)
_INT_FORMATS = {
    _U8: "<B",
    _I8: "<b",
    _BOOL: "<B",
    _U16: "<H",
    _I16: "<h",
    _U32: "<I",
    _I32: "<i",
    _U64: "<Q",
    _I64: "<q",
}
_FLOAT_SIZES = {_F32: 4, _F64: 8}


def node_margin_mb(config: Mapping[str, Any] | None) -> int:
    """The VRAM margin of a node: its config's ``runner.fit_margin_mb`` (the value its runner
    leaves free, #673), or ``DEFAULT_MARGIN_MB`` when the config names none (0 = automatic)."""
    runner = config.get("runner") if isinstance(config, Mapping) else None
    value = runner.get("fit_margin_mb") if isinstance(runner, Mapping) else None
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return DEFAULT_MARGIN_MB


class NotGGUF(ValueError):
    """The bytes are not a GGUF file (wrong magic, unknown version or value type, absurd sizes)."""


class HeaderTruncated(ValueError):
    """The bytes end before the header does: read a longer range, or report "header not read"."""

    def __init__(self, needed_at_least: int) -> None:
        super().__init__(f"the GGUF header goes on past {needed_at_least} bytes")
        self.needed_at_least = needed_at_least


@dataclass(frozen=True)
class GgufMeta:
    """The part of a GGUF header the fit needs; 0 means "not in the file" (as the node's
    ``gguf.Meta``)."""

    architecture: str = ""
    block_count: int = 0
    embedding_length: int = 0
    head_count: int = 0
    head_count_kv: int = 0
    key_length: int = 0
    value_length: int = 0
    context_length: int = 0
    expert_count: int = 0
    pooling_type: int = 0
    chat_template: bool = False
    sliding_window: int = 0
    swa_pattern: int = 0
    swa_layers: tuple[bool, ...] = ()
    key_length_swa: int = 0
    value_length_swa: int = 0
    shared_kv_layers: int = 0
    head_count_kv_layers: tuple[int, ...] = ()
    header_bytes: int = 0  # where the metadata ended (the tensor index follows)

    @property
    def head_dim_k(self) -> int:
        if self.key_length > 0:
            return self.key_length
        return self.embedding_length // self.head_count if self.head_count > 0 else 0

    @property
    def head_dim_v(self) -> int:
        return self.value_length if self.value_length > 0 else self.head_dim_k

    def _sliding(self, i: int) -> bool:
        """Whether layer i keeps only its window. Unknown counts as full attention: too much is the
        safe error."""
        if self.sliding_window <= 0:
            return False
        if len(self.swa_layers) == self.block_count:
            return self.swa_layers[i]
        if self.swa_pattern > 1:
            # llama.cpp set_swa_pattern(n): n-1 sliding layers, then a full one
            return i % self.swa_pattern < self.swa_pattern - 1
        return False

    def kv_cache_bytes(self, context: int, slots: int = 1) -> int:
        """The KV cache at 16-bit precision for ``context`` tokens summed over ``slots``; 0 if the
        header lacks it.

        Sliding-window layers keep their window per slot plus one micro-batch (never more than the
        context); layers that share an earlier layer's cache count nothing; per-layer KV head counts
        are read per layer.
        """
        if context <= 0 or self.block_count <= 0:
            return 0
        kv = self.head_count_kv or self.head_count
        layers = self.block_count - self.shared_kv_layers
        if layers <= 0:
            layers = self.block_count
        per_layer = len(self.head_count_kv_layers) == self.block_count
        total = 0
        for i in range(layers):
            heads = (
                self.head_count_kv_layers[i]
                if per_layer and self.head_count_kv_layers[i] > 0
                else kv
            )
            k, v, cells = self.head_dim_k, self.head_dim_v, context
            if self._sliding(i):
                k = self.key_length_swa or k
                v = self.value_length_swa or v
                cells = min(context, self.sliding_window * max(slots, 1) + 512)
            total += heads * (k + v) * 2 * cells
        return total


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data = memoryview(data)
        self.pos = 0

    def take(self, n: int) -> memoryview:
        end = self.pos + n
        if end > len(self.data):
            raise HeaderTruncated(end)
        out = self.data[self.pos : end]
        self.pos = end
        return out

    def unpack(self, fmt: str) -> int:
        view = self.take(struct.calcsize(fmt))
        return int(struct.unpack(fmt, view)[0])

    def string(self) -> str:
        n = self.unpack("<Q")
        if n > _MAX_STRING:
            raise NotGGUF(f"gguf: string of {n} bytes")
        return bytes(self.take(n)).decode("utf-8", "replace")

    def skip_string(self) -> None:
        n = self.unpack("<Q")
        if n > _MAX_STRING:
            raise NotGGUF(f"gguf: string of {n} bytes")
        self.take(n)

    def scalar(self, typ: int) -> int | None:
        """An integer (or bool) value, or None for a float; an unknown type is not GGUF."""
        if typ in _INT_FORMATS:
            return self.unpack(_INT_FORMATS[typ])
        if typ in _FLOAT_SIZES:
            self.take(_FLOAT_SIZES[typ])
            return None
        raise NotGGUF(f"gguf: unknown value type {typ}")

    def skip_array(self, depth: int = 0) -> None:
        if depth >= _MAX_ARRAY_DEPTH:
            raise NotGGUF("gguf: arrays nested too deep")
        typ = self.unpack("<I")
        n = self.unpack("<Q")
        if typ == _STRING:
            for _ in range(n):
                self.skip_string()
            return
        if typ in _INT_FORMATS or typ in _FLOAT_SIZES:
            self.take(n * struct.calcsize(_INT_FORMATS.get(typ, "<f" if typ == _F32 else "<d")))
            return
        if typ == _ARRAY:
            for _ in range(n):
                self.skip_array(depth + 1)
            return
        raise NotGGUF(f"gguf: unknown value type {typ}")

    def int_array(self) -> list[int]:
        typ = self.unpack("<I")
        n = self.unpack("<Q")
        if n > _MAX_LAYER_ARRAY:
            raise NotGGUF(f"gguf: array of {n} layers")
        if typ not in _INT_FORMATS:
            raise NotGGUF("gguf: array of non-integers")
        return [self.unpack(_INT_FORMATS[typ]) for _ in range(n)]


def read_header(data: bytes) -> GgufMeta:
    """The fit-relevant metadata of a GGUF file from its first bytes (a split model: its first
    part).

    Raises ``NotGGUF`` for anything that is not a GGUF v2/v3 header (or lacks layers and embedding
    length) and ``HeaderTruncated`` when ``data`` ends inside the header. The vocabulary sits in the
    header, so a header can pass 10 MB; D134 section 3 caps the range read at 32 MB.
    """
    r = _Reader(data)
    if bytes(r.take(4)) != b"GGUF":
        raise NotGGUF("not a GGUF file")
    version = r.unpack("<I")
    if version not in (2, 3):
        raise NotGGUF(f"gguf: unsupported version {version}")
    r.unpack("<Q")  # tensor count
    kvs = r.unpack("<Q")
    if kvs > _MAX_KV:
        raise NotGGUF(f"gguf: {kvs} metadata entries")
    ints: dict[str, int] = {}
    arrays: dict[str, list[int]] = {}
    arch = ""
    chat_template = False
    for _ in range(kvs):
        key = r.string()
        typ = r.unpack("<I")
        if typ == _STRING:
            value = r.string()
            if key == "general.architecture":
                arch = value
            elif key == "tokenizer.chat_template":
                chat_template = bool(value)
        elif typ == _ARRAY:
            if arch and key in (
                f"{arch}.attention.sliding_window_pattern",
                f"{arch}.attention.head_count_kv",
            ):
                arrays[key] = r.int_array()
            else:
                r.skip_array()
        else:
            v = r.scalar(typ)
            if v is not None:
                ints[key] = v

    def get(name: str) -> int:
        return ints.get(f"{arch}.{name}", 0)

    per_layer_kv = tuple(arrays.get(f"{arch}.attention.head_count_kv", ()))
    meta = GgufMeta(
        architecture=arch,
        block_count=get("block_count"),
        embedding_length=get("embedding_length"),
        head_count=get("attention.head_count"),
        head_count_kv=0 if per_layer_kv else get("attention.head_count_kv"),
        key_length=get("attention.key_length"),
        value_length=get("attention.value_length"),
        context_length=get("context_length"),
        expert_count=get("expert_count"),
        pooling_type=get("pooling_type"),
        chat_template=chat_template,
        sliding_window=get("attention.sliding_window"),
        swa_pattern=get("attention.sliding_window_pattern"),
        swa_layers=tuple(
            f != 0 for f in arrays.get(f"{arch}.attention.sliding_window_pattern", ())
        ),
        key_length_swa=get("attention.key_length_swa"),
        value_length_swa=get("attention.value_length_swa"),
        shared_kv_layers=get("attention.shared_kv_layers"),
        head_count_kv_layers=per_layer_kv,
        header_bytes=r.pos,
    )
    if meta.block_count == 0 or meta.embedding_length == 0:
        raise NotGGUF(f"gguf: no block_count / embedding_length for architecture {arch.strip()!r}")
    if not 0 < meta.block_count <= _MAX_LAYER_ARRAY:
        # kv_cache_bytes walks the layers: a crafted count must not stall the hub
        raise NotGGUF(f"gguf: {meta.block_count} layers")
    return meta


@dataclass(frozen=True)
class Node:
    """What the hub knows about the target node (from its heartbeat and policy)."""

    vram_total_mb: int = 0  # the card with the most room; 0 = no discrete GPU (CPU or iGPU node)
    vram_foreign_mb: int = 0  # what other programs hold on that card
    other_cards_free_mb: tuple[int, ...] = ()  # further cards the model is split over
    other_cards_total_mb: int = 0
    ram_free_mb: int | None = None  # None = not known: a spill-over is then not judged against RAM
    ram_reserve_mb: int = 0  # RAM that must stay free after the load (the node's guard reserve)


@dataclass(frozen=True)
class Fit:
    """An estimate, in MB, with each part named so a report or tool can show why."""

    verdict: Verdict
    weights_mb: int
    kv_mb: int
    overhead_mb: int
    need_mb: int  # weights + KV cache + overhead
    vram_free_mb: int  # the card after the foreign use, before the margin
    margin_mb: int
    kv_from_header: bool  # False: no usable header, the KV cache is memfit's guess
    gpu_layer_share: float  # 1.0 all on the card, 0.0 none (CPU-only node or nothing fits)
    ram_need_mb: int  # what lands in system RAM (the spill-over plus host buffers, or all of it)
    reasons: list[str] = field(default_factory=list)

    @property
    def cpu_layer_share(self) -> float:
        return round(1.0 - self.gpu_layer_share, 2)


def estimate(
    file_bytes: int,
    meta: GgufMeta | None,
    context: int,
    node: Node,
    *,
    slots: int = 1,
    margin_mb: int = DEFAULT_MARGIN_MB,
) -> Fit:
    """Whether a model file of ``file_bytes`` (all parts) with ``context`` tokens per slot fits
    ``node``.

    ``meta`` None (or a header without layers) falls back to memfit's guess for the KV cache, which
    errs high.
    """
    slots = max(slots, 1)
    weights = -(-max(file_bytes, 0) // MB)
    kv_bytes = meta.kv_cache_bytes(context * slots, slots) if meta else 0
    # without a header memfit's guess: about 1 MB per 1000 tokens per GB of weights (better too high
    # than swap)
    guess = context * slots * max(weights // 1024, 1) // 1000
    kv = -(-kv_bytes // MB) if kv_bytes > 0 else guess
    overhead = 300 + weights // 50
    need = weights + kv + overhead
    # memfit's PoolFreeMB: each further card counts after the margin and its own overhead
    vram_free = max(node.vram_total_mb - node.vram_foreign_mb, 0) + sum(
        max(free - margin_mb - EXTRA_CARD_OVERHEAD_MB, 0) for free in node.other_cards_free_mb
    )
    cards = 1 + len(node.other_cards_free_mb)
    holder = "the card has" if cards == 1 else f"the {cards} cards together have"
    reasons = [
        f"weights {weights} MB + KV cache {kv} MB for {context} tokens"
        + (f" x {slots} slots" if slots > 1 else "")
        + ("" if kv_bytes > 0 else " (guessed: no usable header)")
        + f" + overhead {overhead} MB = {need} MB"
    ]

    def result(verdict: Verdict, share: float, ram_need: int) -> Fit:
        return Fit(
            verdict,
            weights_mb=weights,
            kv_mb=kv,
            overhead_mb=overhead,
            need_mb=need,
            vram_free_mb=vram_free,
            margin_mb=margin_mb,
            kv_from_header=kv_bytes > 0,
            gpu_layer_share=share,
            ram_need_mb=ram_need,
            reasons=reasons,
        )

    def ram_short(ram_need: int) -> bool:
        return node.ram_free_mb is not None and ram_need + node.ram_reserve_mb > node.ram_free_mb

    if node.vram_total_mb <= 0:
        reasons.append("no discrete GPU: the whole model runs from system RAM")
        if ram_short(need):
            reasons.append(
                f"{node.ram_free_mb} MB RAM free, {node.ram_reserve_mb} MB must stay free"
            )
            return result("does_not_fit", 0.0, need)
        return result("fits", 0.0, need)

    if need + margin_mb <= vram_free:
        reasons.append(
            f"{holder} {vram_free} MB free after other programs; {vram_free - need} MB stay free"
        )
        return result("fits", 1.0, 0)

    # Partial offload: the overhead (compute buffers) stays on the card, the layers share what is
    # left. Each layer carries an even part of the weights and of the KV cache (estimate; MoE
    # runners move experts first, which keeps more of each layer on the card than this share says).
    layers = meta.block_count if meta and meta.block_count > 0 else 0
    room = vram_free - margin_mb - overhead
    share = max(min(room / (weights + kv), 1.0), 0.0) if weights + kv > 0 else 0.0
    on_gpu = int(share * layers)
    if layers:
        share = on_gpu / layers
    ram_need = min(need, round((weights + kv) * (1 - share)) + HOST_STAGING_MB)
    on_card = (
        f"{on_gpu} of {layers} layers" if layers else f"about {round(share * 100)} % of the layers"
    )
    reasons.append(
        f"{holder} {vram_free} MB free after other programs, {need + margin_mb} MB needed with "
        f"{margin_mb} MB left free: {on_card} on the card, the rest on the CPU ({ram_need} MB RAM)"
    )
    if ram_short(ram_need):
        reasons.append(f"{node.ram_free_mb} MB RAM free, {node.ram_reserve_mb} MB must stay free")
        return result("does_not_fit", share, ram_need)
    return result("partial_offload", share, ram_need)
