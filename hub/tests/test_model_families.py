"""A row of the table names a model family: every quantisation of it serves (D143, step S2)."""

from types import SimpleNamespace
from typing import Any

import pytest

from topcoat_hub.model_facts import family
from topcoat_hub.model_resolver import ModelResolver
from topcoat_hub.node_policy import AppRow, NodePolicy, PolicyError, parse_policy


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Qwen3-30B-A3B-Q4_K_M", "qwen3-30b-a3b"),
        ("qwen3-30b-a3b-UD-IQ4_XS", "qwen3-30b-a3b"),
        ("Qwen3-Coder-30B-A3B-IQ4_NL", "qwen3-coder-30b-a3b"),
        ("gemma-4-12B-it-QAT-Q4_0", "gemma-4-12b-it"),
        ("gemma-4-26B-A4B-it-UD-Q2_K_XL", "gemma-4-26b-a4b-it"),
        ("openai_gpt-oss-20b-MXFP4", "openai_gpt-oss-20b"),
        ("bge-m3-FP16", "bge-m3"),
        ("bge-m3.Q8_0", "bge-m3"),
        ("Qwen3-30B-A3B.i1-Q4_K_M", "qwen3-30b-a3b"),
        ("Qwen3-30B-A3B-i1-IQ3_XXS", "qwen3-30b-a3b"),
        ("Qwen3-30B-A3B-Q4_K_M-imat", "qwen3-30b-a3b"),
        ("Qwen3-30B-A3B-UD-TQ1_0", "qwen3-30b-a3b"),
        ("Qwen3-30B-A3B-Q4_0_4_4", "qwen3-30b-a3b"),
        ("Qwen3-30B-A3B-F32", "qwen3-30b-a3b"),
        ("gpt-oss-20b-MXFP4_MOE", "gpt-oss-20b"),
        ("nomic-embed-text-v1.5.f16", "nomic-embed-text-v1.5"),
        ("Qwen3-30B-A3B-heretic-Q4_K_M", "qwen3-30b-a3b-heretic"),  # another model
        ("gemma-12b", "gemma-12b"),  # nothing to take away
    ],
)
def test_the_family_is_the_name_without_the_quantisation(name: str, expected: str) -> None:
    assert family(name) == expected
    assert family(expected) == expected


def test_another_size_or_version_is_another_family() -> None:
    names = [
        "Qwen3-4B-Q4_K_M",
        "Qwen3-30B-A3B-Q4_K_M",
        "Qwen3.5-4B-Q4_K_M",
        "Qwen3-4B-Instruct-Q8_0",
    ]
    assert len({family(n) for n in names}) == 4


def row(*models: str) -> AppRow:
    return parse_policy({"applications": {"dev": {"models": list(models)}}}).applications["dev"]


def test_a_family_is_stored_in_one_spelling_and_a_file_as_it_is() -> None:
    stored = row("family:Qwen3-4B-Q4_K_M", "Qwen3-4B-Q8_0")
    assert stored.models == ("family:qwen3-4b", "Qwen3-4B-Q8_0")
    assert row(*stored.to_json()["models"]) == stored


@pytest.mark.parametrize("bad", [["family:"], ["family:Qwen3-4B", "family:qwen3-4b-Q8_0"]])
def test_an_empty_or_repeated_family_is_refused(bad: list[str]) -> None:
    with pytest.raises(PolicyError):
        row(*bad)


def test_a_row_names_a_file_by_its_family_a_pin_names_one_file() -> None:
    assert row("family:qwen3-4b").names("Qwen3-4B-Q8_0")
    assert not row("family:qwen3-4b").names("Qwen3-30B-Q8_0")
    assert not row("Qwen3-4B-Q4_K_M").names("Qwen3-4B-Q8_0")


# --- the entries of a row -----------------------------------------------------------------------


def view(name: str, models: dict[str, bool], **kw: Any) -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        connected=True,
        models=models,
        **{"loading": set(), "sizes_mb": {}, "speeds": {}, **kw},
    )


VIEWS = [
    view("node-amd", {"Qwen4-35B-IQ4_XS": False, "Qwen4-35B-Q8_0": True, "other-Q4_0": True}),
    view("node-laptop", {"small-Q4_0": True}),
    view(
        "node-nvidia",
        {"Qwen4-35B-F16": False, "Qwen4-35B-Q4_K_M": False, "Qwen4-35B-Q5_K_M": False},
        speeds={"Qwen4-35B-Q5_K_M": 40.0},
        sizes_mb={"Qwen4-35B-F16": 70000.0, "Qwen4-35B-Q4_K_M": 20000.0},
    ),
]


async def chain(
    models: tuple[str, ...], nodes: tuple[str, ...] = (), views: list[SimpleNamespace] = VIEWS
) -> list[tuple[str, str]]:
    async def node_views(all_models: bool = False) -> list[SimpleNamespace]:
        return views

    gateway: Any = SimpleNamespace(
        policy=NodePolicy(applications={"dev": AppRow(models=models, nodes=nodes)}),
        node_views=node_views,
        choice_mode="alt",
        _order_key=lambda name: (0, name),
    )
    return await ModelResolver(gateway).chain("agent", "dev")


async def test_every_quantisation_serves_the_family_the_loaded_one_first() -> None:
    assert await chain(("family:qwen4-35b",)) == [
        ("node-amd", "Qwen4-35B-Q8_0"),
        ("node-amd", "Qwen4-35B-IQ4_XS"),
        ("node-nvidia", "Qwen4-35B-Q5_K_M"),  # measured there
        ("node-nvidia", "Qwen4-35B-Q4_K_M"),  # then the smallest
        ("node-nvidia", "Qwen4-35B-F16"),
    ]


async def test_a_file_that_is_loading_comes_before_a_faster_one_on_disk() -> None:
    node = view(
        "node-amd",
        {"Qwen4-35B-Q4_K_M": False, "Qwen4-35B-Q8_0": False},
        loading={"Qwen4-35B-Q8_0"},
        speeds={"Qwen4-35B-Q4_K_M": 40.0},
    )
    assert await chain(("family:qwen4-35b",), views=[node]) == [
        ("node-amd", "Qwen4-35B-Q8_0"),
        ("node-amd", "Qwen4-35B-Q4_K_M"),
    ]


async def test_the_nodes_and_the_order_of_the_row_still_count() -> None:
    models = ("Qwen4-35B-F16", "family:qwen4-35b", "family:small")
    assert await chain(models, ("node-nvidia", "node-laptop")) == [
        ("node-nvidia", "Qwen4-35B-F16"),
        ("node-laptop", "Qwen4-35B-F16"),  # a pin asks every node of the row, as before
        ("node-nvidia", "Qwen4-35B-Q5_K_M"),
        ("node-nvidia", "Qwen4-35B-Q4_K_M"),
        ("node-laptop", "small-Q4_0"),
    ]


async def test_a_family_no_node_has_stays_in_the_list_so_the_refusal_names_it() -> None:
    assert await chain(("family:gone",), ("node-amd",)) == [("node-amd", "family:gone")]
