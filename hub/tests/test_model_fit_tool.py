"""#672: ``models.fit``, the fit as a number for the Verwaltung agent, from the header facts the
node reports in its inventory and its last heartbeat."""

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.fakenode import online_node
from tests.test_agent import finish, start, tool, use, wait_for
from tests.test_tools import set_config, tools_node
from topcoat_hub.model_fit_tool import FitService, judge, machine, meta_from_facts
from topcoat_hub.models import DEV_ADMIN_ID
from topcoat_hub.tools import Caller, ToolError

GB = 1024**3
# a llama-style 8B: 32 layers, 8 KV heads of 128 -> 128 KiB of KV cache per token
LLAMA = {
    "architecture": "llama",
    "context_length": 131072,
    "embedding_length": 4096,
    "chat_template": True,
    "block_count": 32,
    "head_count": 32,
    "head_count_kv": 8,
}
MODEL = {"name": "llama-8b-q4", "size_bytes": 5 * GB, "format": "gguf", "gguf": LLAMA}
OLD = {
    "name": "old-node-model",
    "size_bytes": 5 * GB,
    "format": "gguf",
    "gguf": {"architecture": "llama"},
}


def inventory(vram: int = 12288, integrated: bool = False, ram: int = 32768) -> dict[str, Any]:
    gpu = {"index": 0, "name": "Fake GPU", "vendor": "amd", "vram_total_mb": vram}
    if integrated:
        gpu["integrated"] = True
    return {"hardware": {"ram_total_mb": ram, "gpus": [gpu]}, "models": [MODEL]}


def status(vram_used: int = 800, foreign: int | None = None, loaded: list | None = None) -> dict:
    g: dict[str, Any] = {"index": 0, "vram_used_mb": vram_used}
    if foreign is not None:
        g["foreign_vram_used_mb"] = foreign
    return {"ram_used_mb": 8000, "gpus": [g], "loaded": loaded or []}


def test_the_node_reported_shapes_become_the_header() -> None:
    meta = meta_from_facts(LLAMA)
    assert meta is not None and meta.kv_cache_bytes(8192) == 32 * 8 * 256 * 2 * 8192
    per_layer = meta_from_facts(
        {
            **LLAMA,
            "block_count": 2,
            "head_count_kv_layers": [8, 1],
            "sliding_window": 1024,
            "sliding_window_layers": [True, False],
        }
    )
    assert per_layer is not None and per_layer.head_count_kv_layers == (8, 1)
    assert per_layer.swa_layers == (True, False)
    # a node older than #672 reports no layers: no header, the estimate guesses
    assert meta_from_facts({"architecture": "llama", "context_length": 4096}) is None
    assert meta_from_facts(None) is None
    assert meta_from_facts({**LLAMA, "block_count": 1 << 40}) is None


def test_the_fit_on_a_card_counts_other_programs_and_the_nodes_margin() -> None:
    row = judge("llama-8b-q4", MODEL, "node-nvidia", {"runner": {}}, inventory(), status())
    # 5120 weights + 1024 KV (8192 tokens) + 402 overhead = 6546 MB on 12288 - 800 = 11488 free
    assert row["verdict"] == "fits" and row["kv_cache_mb"] == 1024 and row["kv_from_header"]
    assert (row["need_mb"], row["vram_free_mb"], row["vram_margin_mb"]) == (6546, 11488, 300)
    assert row["layers_on_gpu"] == "32 of 32"
    # the node's own margin (#673) decides at the edge
    tight = inventory(vram=6546 + 800 + 200)
    assert judge("m", MODEL, "n", {"runner": {}}, tight, status())["verdict"] == "partial_offload"
    small = {"runner": {"fit_margin_mb": 128}}
    assert judge("m", MODEL, "n", small, tight, status())["verdict"] == "fits"


def test_the_nodes_context_and_slots_are_the_defaults() -> None:
    config = {"runner": {"model_context_lengths": {"llama-8b-q4": 32768}, "n_parallel": 2}}
    row = judge("llama-8b-q4", MODEL, "n", config, inventory(), status())
    assert (row["context"], row["slots"], row["kv_cache_mb"]) == (32768, 2, 8192)
    asked = judge("llama-8b-q4", MODEL, "n", config, inventory(), status(), context=4096, slots=1)
    assert (asked["context"], asked["kv_cache_mb"]) == (4096, 512)
    long = judge("llama-8b-q4", MODEL, "n", {}, inventory(), status(), context=262144)
    assert any("trained for 131072" in r for r in long["reasons"])


def test_topcoats_own_models_count_as_free() -> None:
    loaded = [{"name": "other", "vram_used_mb": 6000, "ram_used_mb": 2000}]
    node, notes = machine({}, inventory(), status(vram_used=6800, loaded=loaded), "m")
    assert node.vram_foreign_mb == 800 and node.ram_free_mb == 32768 - 8000 + 2000
    assert any("counted as unloaded" in n for n in notes)
    # a node that measures other programs itself is believed
    node, _ = machine({}, inventory(), status(vram_used=6800, foreign=1500, loaded=loaded), "m")
    assert node.vram_foreign_mb == 1500
    # the automatic RAM reserve: the larger of 4096 MB and 12 % of the RAM
    assert node.ram_reserve_mb == 4096
    assert machine({}, inventory(ram=65536), status(), "m")[0].ram_reserve_mb == 65536 * 12 // 100


def test_an_integrated_gpu_counts_against_ram() -> None:
    row = judge("m", MODEL, "laptop", {}, inventory(integrated=True), status())
    assert row["vram_total_mb"] == 0 and row["verdict"] == "fits"
    assert any("integrated GPU" in r for r in row["reasons"]) and "layers_on_gpu" not in row


def test_without_layer_shapes_the_kv_cache_is_a_guess() -> None:
    row = judge("old-node-model", OLD, "n", {}, inventory(), status())
    assert not row["kv_from_header"] and "layers_on_gpu" not in row
    assert "guessed" in row["reasons"][0]


ADMIN = Caller(user_id=DEV_ADMIN_ID, admin=True, via="agent")


@pytest.fixture
def fit(client: TestClient, connect) -> FitService:
    node = online_node(client, connect, "node-nvidia", extra_inventory={"models": [MODEL, OLD]})
    set_config(client, node.node_id, lambda c: c["runner"].update({"fit_margin_mb": 512}))
    return FitService(client.app.state.sessionmaker)


def test_the_agent_gets_the_fit_from_the_stored_inventory(client: TestClient, fit) -> None:
    assert [t["capability"] for t in client.portal.call(fit.offer, ADMIN)] == ["models.fit"]
    out = client.portal.call(fit.run_tool, ADMIN, {"model": "LLAMA-8b-q4", "context": 16384})
    result = out["output"]
    assert result["model"] == "llama-8b-q4" and result["on_nodes"] == ["node-nvidia"]
    (row,) = result["fits"]
    # the fake node: 16000 MB card, 500 MB used; its config's margin of 512 MB counts
    assert row["node"] == "node-nvidia" and row["vram_free_mb"] == 15500
    assert row["vram_margin_mb"] == 512 and row["kv_cache_mb"] == 2048
    assert row["verdict"] == "fits"


def test_unknown_names_and_non_admins_are_refused(client: TestClient, fit) -> None:
    with pytest.raises(ToolError) as e:
        client.portal.call(fit.run_tool, ADMIN, {"model": "nope"})
    assert e.value.code == "unknown_model" and "llama-8b-q4" in e.value.message
    with pytest.raises(ToolError) as e:
        client.portal.call(fit.run_tool, ADMIN, {"model": "llama-8b-q4", "node": "elsewhere"})
    assert e.value.code == "unknown_node"
    with pytest.raises(ToolError) as e:
        client.portal.call(fit.run_tool, ADMIN, {"model": "llama-8b-q4", "context": 10})
    assert e.value.code == "invalid_input"
    user = Caller(user_id=DEV_ADMIN_ID, admin=False, via="agent")
    assert client.portal.call(fit.offer, user) == []
    with pytest.raises(ToolError) as e:
        client.portal.call(fit.run_tool, user, {"model": "llama-8b-q4"})
    assert e.value.code == "admin_only"


def test_the_agent_is_offered_the_tool_and_reads_its_numbers(
    client: TestClient, connect, fit
) -> None:
    tools_node(client, connect)  # an agent run needs one tool node, as for models.downloads
    model = use(client, tool("models", "models.fit", model="llama-8b-q4"), finish("It fits."))
    r = start(client, "does llama-8b-q4 fit on node-nvidia?")
    assert r.status_code < 300, r.text
    wait_for(client, r.json()["id"], "done")
    assert "models.fit" in model.calls[0][0]["content"]
    shown = model.calls[1][-1]["content"].splitlines()
    out = json.loads(next(line for line in shown if line.startswith('{"model"')))
    assert out["fits"][0]["verdict"] == "fits" and out["fits"][0]["vram_margin_mb"] == 512


def test_a_model_is_split_over_the_cards_the_build_can_use() -> None:
    inv = inventory()
    inv["hardware"]["gpus"] = [
        {"index": 0, "vendor": "nvidia", "vram_total_mb": 8192},
        {"index": 1, "vendor": "nvidia", "vram_total_mb": 8192},
    ]
    st = status()
    st["gpus"] = [{"index": 0, "vram_used_mb": 700}, {"index": 1, "vram_used_mb": 200}]
    row = judge("llama-8b-q4", MODEL, "two", {}, inv, st)
    assert row["vram_total_mb"] == 16384
    assert row["vram_free_mb"] == (8192 - 200) + (8192 - 700 - 300 - 300)
    assert any("2 cards together" in r for r in row["reasons"])
    # auto with NVIDIA and AMD runs vulkan, which sees both; a CUDA build sees the NVIDIA card only
    inv["hardware"]["gpus"][1]["vendor"] = "amd"
    assert judge("llama-8b-q4", MODEL, "mixed", {}, inv, st)["vram_total_mb"] == 16384
    cuda = {"runner": {"backend": "cuda"}}
    assert judge("llama-8b-q4", MODEL, "mixed", cuda, inv, st)["vram_total_mb"] == 8192


def test_the_cards_follow_the_build_that_runs_the_model() -> None:
    inv = inventory()
    inv["hardware"]["gpus"] = [
        {"index": 0, "vendor": "nvidia", "vram_total_mb": 8192},
        {"index": 1, "vendor": "amd", "vram_total_mb": 8192},
    ]

    def total(runner: dict[str, Any]) -> int:
        return judge("llama-8b-q4", MODEL, "mixed", {"runner": runner}, inv, status())[
            "vram_total_mb"
        ]

    own = {"llama-8b-q4": {"backend": "cuda"}}
    assert total({"model_backends": own}) == 8192  # the model's own backend wins
    assert total({"backend": "cuda", "model_backends": {"other": {"backend": "vulkan"}}}) == 8192
    # a node older than the rule for mixed cards runs CUDA under auto, and says so
    inv["runner"] = {"backend": "cuda"}
    assert total({"backend": "auto"}) == 8192
    assert total({"backend": "vulkan"}) == 16384


def test_a_model_on_the_cpu_build_uses_no_card() -> None:
    row = judge("m", MODEL, "n", {"runner": {"backend": "cpu"}}, inventory(), status())
    assert row["vram_total_mb"] == 0 and "gpu_layer_share" not in row


def test_a_loaded_split_model_is_counted_as_free_once() -> None:
    inv = inventory()
    inv["hardware"]["gpus"] = [
        {"index": i, "vendor": "nvidia", "vram_total_mb": 12288} for i in range(2)
    ]
    st = status(loaded=[{"name": "other", "vram_used_mb": 8000}])
    # 4000 MB of the model on each card, and 5000 MB of another program on the second
    st["gpus"] = [{"index": 0, "vram_used_mb": 4000}, {"index": 1, "vram_used_mb": 9000}]
    node, _ = machine({}, inv, st, "m")
    free = node.vram_total_mb - node.vram_foreign_mb + sum(node.other_cards_free_mb)
    assert free == 2 * 12288 - 5000
