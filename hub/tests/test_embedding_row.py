"""Embeddings follow their own row of the table (``embed``), not the row of the work that asks
(#944): a chat whose row leaves out the node with the embedding model still recalls by vector."""

import pytest
from fastapi.testclient import TestClient

from tests.fakenode import online_node
from topcoat_hub.embedding import GatewayEmbedder
from topcoat_hub.gateway import Gateway, GatewayError, embedding_work
from topcoat_hub.job_log import set_job_context
from topcoat_hub.node_policy import AppRow, NodePolicy, parse_policy


def _policy(gw: Gateway, **kw) -> None:
    gw.set_policy(NodePolicy(**kw))


def test_a_chat_row_without_the_embedding_node_still_embeds(client: TestClient, connect) -> None:
    online_node(client, connect, "node-amd", loaded=["chat-model"])
    laptop = online_node(client, connect, "node-laptop", loaded=["bge-m3"])
    laptop.embedding_dim = 8
    gw: Gateway = client.app.state.gateway
    _policy(gw, applications={"chat": AppRow(nodes=("node-amd",))}, workers=("node-laptop",))

    async def plain() -> None:  # any other request of the chat keeps the chat's row
        set_job_context(application="chat")
        await gw.route("bge-m3")

    with pytest.raises(GatewayError) as exc:
        client.portal.call(plain)
    assert exc.value.code == "node_kept_free"

    async def recall() -> list[list[float]]:
        set_job_context(application="chat")
        return await GatewayEmbedder(gw, "bge-m3").embed(["RAM and VRAM"])

    vectors = client.portal.call(recall)
    assert len(vectors) == 1 and len(vectors[0]) == 8


def test_embeddings_go_to_workers_first_then_the_embed_row_decides(
    client: TestClient, connect
) -> None:
    online_node(client, connect, "node-amd", loaded=["bge-m3"])
    online_node(client, connect, "node-laptop", loaded=["bge-m3"])
    gw: Gateway = client.app.state.gateway

    async def first() -> str:
        set_job_context(application="chat")
        with embedding_work():
            return (await gw.route("bge-m3")).candidates[0].name

    _policy(gw, workers=("node-laptop",))
    assert client.portal.call(first) == "node-laptop"
    # the row names the order (and, without ``all``, the only nodes)
    _policy(gw, applications={"embed": AppRow(nodes=("node-amd",))}, workers=("node-laptop",))
    assert client.portal.call(first) == "node-amd"


def test_the_embed_row_is_a_system_row_of_the_table(client: TestClient) -> None:
    policy = parse_policy({"applications": {"embed": {"nodes": ["node-laptop", "all"]}}})
    assert policy.embed_order() == ["node-laptop"]
    from tests.conftest import AUTH

    view = client.get("/api/scheduling/applications", headers=AUTH).json()
    assert "embed" in view["system_keys"] and "embed" in view["keys"]
    assert view["preview"]["embed"]["why"] == "embed"


def test_the_embed_rows_priority_decides_the_place_of_an_embedding(client: TestClient) -> None:
    gw: Gateway = client.app.state.gateway

    async def places() -> tuple[int, int]:
        set_job_context(application="chat")
        plain = gw._place(1)
        with embedding_work():
            return plain, gw._place(1)

    _policy(gw, applications={"chat": AppRow(priority="low")})
    assert client.portal.call(places) == (2, 2)  # no priority of its own: the asking row's
    _policy(gw, applications={"chat": AppRow(priority="low"), "embed": AppRow(priority="high")})
    assert client.portal.call(places) == (2, 0)
