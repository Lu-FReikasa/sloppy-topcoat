"""D134 S4: the fit estimate before a download, on GGUF header fixtures built here.

The fixtures follow the node's ``gguf_test.go`` (same keys, same shapes), so the expected KV cache
sizes are the node's: the estimate before a download and the node's memory guard at load time must
agree."""

import struct

import pytest

from topcoat_hub.model_fit import (
    MB,
    GgufMeta,
    HeaderTruncated,
    Node,
    NotGGUF,
    estimate,
    node_margin_mb,
    read_header,
)

U32, F32, BOOL, STRING, ARRAY = 4, 6, 7, 8, 9


class Builder:
    def __init__(self, entries: int, version: int = 3) -> None:
        self.buf = bytearray(b"GGUF")
        self.buf += struct.pack("<IQQ", version, 0, entries)

    def str(self, s: str) -> None:
        raw = s.encode()
        self.buf += struct.pack("<Q", len(raw)) + raw

    def kv_str(self, key: str, value: str) -> "Builder":
        self.str(key)
        self.buf += struct.pack("<I", STRING)
        self.str(value)
        return self

    def kv_u32(self, key: str, value: int) -> "Builder":
        self.str(key)
        self.buf += struct.pack("<II", U32, value)
        return self

    def kv_f32(self, key: str, value: float) -> "Builder":
        self.str(key)
        self.buf += struct.pack("<If", F32, value)
        return self

    def kv_array(self, key: str, values: list[int], *, bools: bool = False) -> "Builder":
        self.str(key)
        self.buf += struct.pack("<IIQ", ARRAY, BOOL if bools else U32, len(values))
        for v in values:
            self.buf += struct.pack("<B" if bools else "<I", v)
        return self

    def kv_strings(self, key: str, values: list[str]) -> "Builder":
        self.str(key)
        self.buf += struct.pack("<IIQ", ARRAY, STRING, len(values))
        for v in values:
            self.str(v)
        return self

    def bytes(self) -> bytes:
        return bytes(self.buf)


def llama_file(vocab: int = 3) -> bytes:
    """A llama-style GQA header (8 KV heads of 32, head size 128): general keys, a float, a
    vocabulary to skip."""
    b = Builder(10)
    b.kv_str("general.architecture", "llama").kv_str("general.name", "tiny")
    b.kv_u32("llama.context_length", 4096).kv_u32("llama.embedding_length", 4096).kv_u32(
        "llama.block_count", 32
    )
    b.kv_u32("llama.attention.head_count", 32).kv_u32("llama.attention.head_count_kv", 8)
    b.kv_f32("llama.rope.freq_base", 100000.0)
    b.kv_strings(
        "tokenizer.ggml.tokens", ["<unk>", "hello", "wörld"] + [f"t{i}" for i in range(vocab - 3)]
    )
    b.kv_str("tokenizer.chat_template", "{{ messages }}")
    return b.bytes()


def gemma4_file() -> bytes:
    """gemma-4-12B's shapes (as in the node's test): 48 layers, 40 sliding with 8 KV heads of 256, 8
    full with 1 KV head of 512, window 1024, one flag and one KV head count per layer."""
    b = Builder(15)
    b.kv_str("general.architecture", "gemma4")
    b.kv_u32("gemma4.block_count", 48).kv_u32("gemma4.context_length", 262144)
    b.kv_u32("gemma4.embedding_length", 3840).kv_u32("gemma4.attention.head_count", 16)
    full = [i % 6 == 5 for i in range(48)]
    b.kv_array("gemma4.attention.head_count_kv", [1 if f else 8 for f in full])
    b.kv_u32("gemma4.attention.key_length", 512).kv_u32("gemma4.attention.value_length", 512)
    b.kv_u32("gemma4.attention.key_length_swa", 256).kv_u32(
        "gemma4.attention.value_length_swa", 256
    )
    b.kv_u32("gemma4.attention.sliding_window", 1024)
    b.kv_array("gemma4.attention.sliding_window_pattern", [0 if f else 1 for f in full], bools=True)
    b.kv_u32("gemma4.attention.shared_kv_layers", 0)
    b.kv_f32("gemma4.rope.freq_base", 1e6).kv_f32("gemma4.rope.freq_base_swa", 1e4)
    return b.bytes()


def test_a_llama_header_gives_layers_heads_and_the_kv_cache() -> None:
    m = read_header(llama_file())
    assert (m.architecture, m.block_count, m.head_count, m.head_count_kv, m.context_length) == (
        "llama",
        32,
        32,
        8,
        4096,
    )
    assert m.chat_template and m.head_dim_k == 128
    # the node's TestReadMetaAndKVSize: layers x KV heads x (key + value) x 2 bytes x tokens
    assert m.kv_cache_bytes(8192) == 32 * 8 * 256 * 2 * 8192
    assert m.kv_cache_bytes(0) == 0 and GgufMeta().kv_cache_bytes(100) == 0


def test_a_gemma4_header_counts_sliding_layers_by_their_window() -> None:
    m = read_header(gemma4_file())
    assert (
        m.head_count_kv == 0
        and len(m.head_count_kv_layers) == 48
        and sum(not s for s in m.swa_layers) == 8
    )
    ctx = 16384
    want_full = 8 * 1 * (512 + 512) * 2 * ctx
    want_slide = 40 * 8 * (256 + 256) * 2 * (1024 + 512)
    assert (
        m.kv_cache_bytes(ctx) == want_full + want_slide
    )  # under 1 GB, where all-full layers would be 24 GB
    # two slots: each keeps its own window; ctx is the total over the slots, as on the node
    assert m.kv_cache_bytes(2 * ctx, 2) == 8 * 1024 * 2 * 2 * ctx + 40 * 8 * 512 * 2 * (
        2 * 1024 + 512
    )


def test_an_integer_window_pattern_and_shared_layers_follow_the_node() -> None:
    b = Builder(12)
    b.kv_str("general.architecture", "gemmax")
    b.kv_u32("gemmax.block_count", 12).kv_u32("gemmax.embedding_length", 2048)
    b.kv_u32("gemmax.attention.head_count", 8).kv_u32("gemmax.attention.key_length", 256)
    b.kv_u32("gemmax.attention.value_length", 256).kv_u32("gemmax.attention.sliding_window", 512)
    b.kv_u32("gemmax.attention.key_length_swa", 128).kv_u32(
        "gemmax.attention.value_length_swa", 128
    )
    b.kv_u32("gemmax.attention.sliding_window_pattern", 6).kv_u32(
        "gemmax.attention.head_count_kv", 4
    )
    b.kv_u32("gemmax.attention.shared_kv_layers", 6)
    m = read_header(b.bytes())
    # the first 6 layers own a cache: 0-4 slide (window + one micro-batch), 5 is full
    assert m.kv_cache_bytes(16384) == 4 * 512 * 2 * 16384 + 5 * 4 * 256 * 2 * (512 + 512)


def test_a_big_vocabulary_is_skipped_and_the_header_end_is_known() -> None:
    data = llama_file(vocab=50_000)
    m = read_header(data + b"\x00" * 64)  # the tensor index follows the metadata
    assert m.block_count == 32 and m.header_bytes == len(data)


def test_a_header_cut_short_asks_for_more_bytes_instead_of_guessing() -> None:
    data = llama_file(vocab=2_000)
    for cut in (3, 20, len(data) // 2, len(data) - 1):
        with pytest.raises(HeaderTruncated) as err:
            read_header(data[:cut])
        assert err.value.needed_at_least > cut


@pytest.mark.parametrize(
    "data",
    [
        b"PK\x03\x04" + b"\x00" * 40,  # a zip
        b"GGUF" + struct.pack("<IQQ", 1, 0, 0),  # version 1
        b"GGUF" + struct.pack("<IQQ", 3, 0, 1 << 20),  # absurd entry count
        Builder(1).kv_str("general.architecture", "llama").bytes(),  # no layers
        Builder(1).bytes()
        + struct.pack("<Q", 1)
        + b"k"
        + struct.pack("<I", 99),  # unknown value type
        # arrays nested 5000 deep (Python's recursion limit is 1000)
        Builder(1).bytes()
        + struct.pack("<Q", 1)
        + b"k"
        + struct.pack("<I", ARRAY)
        + struct.pack("<IQ", ARRAY, 1) * 5000
        + struct.pack("<IQ", U32, 0),
        # a crafted layer count would make kv_cache_bytes loop for hours
        Builder(3)
        .kv_str("general.architecture", "llama")
        .kv_u32("llama.embedding_length", 4096)
        .bytes()
        + struct.pack("<Q", len(b"llama.block_count"))
        + b"llama.block_count"
        + struct.pack("<IQ", 10, 1 << 40),
    ],
)
def test_what_is_not_a_usable_gguf_header_is_refused(data: bytes) -> None:
    with pytest.raises(NotGGUF):
        read_header(data)


# ---- the fit ----

GB = 1024 * MB
LLAMA = read_header(llama_file())  # 32 layers, 1 MB KV cache per 8 tokens (128 KiB per token)


def test_a_model_that_fits_leaves_the_margin_free() -> None:
    fit = estimate(5 * GB, LLAMA, 8192, Node(vram_total_mb=12288, vram_foreign_mb=800))
    assert fit.verdict == "fits" and fit.gpu_layer_share == 1.0 and fit.ram_need_mb == 0
    # 5120 MB weights + 1024 MB KV + 300 + 2 % overhead
    assert (fit.weights_mb, fit.kv_mb, fit.overhead_mb, fit.need_mb) == (5120, 1024, 402, 6546)
    assert fit.kv_from_header and fit.vram_free_mb == 11488
    assert "KV cache 1024 MB for 8192 tokens" in fit.reasons[0]


def test_the_foreign_use_and_the_margin_decide_at_the_edge() -> None:
    need = estimate(5 * GB, LLAMA, 8192, Node(vram_total_mb=100_000)).need_mb
    assert estimate(5 * GB, LLAMA, 8192, Node(vram_total_mb=need + 300)).verdict == "fits"
    assert (
        estimate(5 * GB, LLAMA, 8192, Node(vram_total_mb=need + 299)).verdict == "partial_offload"
    )
    assert (
        estimate(5 * GB, LLAMA, 8192, Node(vram_total_mb=need + 1300, vram_foreign_mb=1001)).verdict
        == "partial_offload"
    )
    assert (
        estimate(5 * GB, LLAMA, 8192, Node(vram_total_mb=need + 1024), margin_mb=1024).verdict
        == "fits"
    )


def test_a_partial_offload_names_the_layers_on_the_card_and_the_ram_it_needs() -> None:
    fit = estimate(
        10 * GB,
        LLAMA,
        8192,
        Node(vram_total_mb=8192, vram_foreign_mb=0, ram_free_mb=32768, ram_reserve_mb=4096),
    )
    assert fit.verdict == "partial_offload"
    # room on the card: 8192 - 300 margin - 504 overhead = 7388 MB for 10240 weights + 1024 KV over
    # 32 layers
    assert fit.gpu_layer_share == 20 / 32 and fit.cpu_layer_share == 0.38
    assert fit.ram_need_mb == round(11264 * 12 / 32) + 512
    assert "20 of 32 layers on the card" in fit.reasons[-1]


def test_a_spill_that_the_ram_cannot_hold_does_not_fit() -> None:
    fit = estimate(
        30 * GB, LLAMA, 32768, Node(vram_total_mb=8192, ram_free_mb=16384, ram_reserve_mb=4096)
    )
    assert fit.verdict == "does_not_fit" and 0 < fit.gpu_layer_share < 1
    assert "16384 MB RAM free" in fit.reasons[-1]


def test_a_cpu_node_fits_by_its_free_ram() -> None:
    small = estimate(2 * GB, LLAMA, 4096, Node(ram_free_mb=16384, ram_reserve_mb=4096))
    assert (
        small.verdict == "fits"
        and small.gpu_layer_share == 0.0
        and small.ram_need_mb == small.need_mb
    )
    big = estimate(14 * GB, LLAMA, 4096, Node(ram_free_mb=16384, ram_reserve_mb=4096))
    assert big.verdict == "does_not_fit"
    unknown = estimate(14 * GB, LLAMA, 4096, Node())  # free RAM unknown: not judged against it
    assert unknown.verdict == "fits"


def test_slots_multiply_the_kv_cache() -> None:
    one = estimate(5 * GB, LLAMA, 8192, Node(vram_total_mb=24576))
    two = estimate(5 * GB, LLAMA, 8192, Node(vram_total_mb=24576), slots=2)
    assert two.kv_mb == 2 * one.kv_mb and "x 2 slots" in two.reasons[0]


def test_without_a_header_the_kv_cache_is_memfits_guess() -> None:
    fit = estimate(8 * GB, None, 16384, Node(vram_total_mb=12288))
    # memfit: context x max(GB of weights, 1) / 1000
    assert fit.kv_mb == 16384 * 8 // 1000 and not fit.kv_from_header
    assert "guessed" in fit.reasons[0]
    no_layers = estimate(8 * GB, None, 16384, Node(vram_total_mb=4096))
    assert no_layers.verdict == "partial_offload" and "% of the layers" in no_layers.reasons[-1]


def test_the_margin_is_the_nodes_own_or_300_mb() -> None:
    # a node that runs only Topcoat may use almost the whole card, a desktop PC keeps more (#673)
    assert node_margin_mb({"runner": {"type": "llamaserver", "fit_margin_mb": 128}}) == 128
    assert node_margin_mb({"runner": {"type": "llamaserver", "fit_margin_mb": 3072}}) == 3072
    for automatic in ({"runner": {"fit_margin_mb": 0}}, {"runner": {}}, {}, None, {"runner": 1}):
        assert node_margin_mb(automatic) == 300
    assert node_margin_mb({"runner": {"fit_margin_mb": True}}) == 300
    tight = Node(vram_total_mb=6546 + 200)  # the 5 GB model of the cases above needs 6546 MB
    margin = node_margin_mb({"runner": {"fit_margin_mb": 128}})
    assert estimate(5 * GB, LLAMA, 8192, tight, margin_mb=margin).verdict == "fits"
    assert estimate(5 * GB, LLAMA, 8192, tight).verdict == "partial_offload"
