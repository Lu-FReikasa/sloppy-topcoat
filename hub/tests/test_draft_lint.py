"""Gate faults of fix drafts found before the workshop (draft_lint): the ones that cost four of the
eight red rounds of issue 2.58 on 2026-12-16."""

import pytest

from topcoat_hub import draft_lint as dl

CHAIN = "hub/src/topcoat_hub/node_chain.py"
PIPE = "hub/src/topcoat_hub/chat_engine/pipeline.py"
LIVE = {CHAIN: "async def pick(gateway, chain):\n    return None\n\n\ndef plain():\n    return 1\n"}


async def read(paths: list[str]) -> dict[str, str | None]:
    return {p: LIVE.get(p) for p in paths}


@pytest.mark.asyncio
async def test_a_coroutine_used_as_its_result_is_named() -> None:
    text = (
        "from topcoat_hub import node_chain\n\n\n"
        "async def reserve(gw, chain):\n"
        "    found = node_chain.pick(gw, chain)\n"
        "    return found.model\n"
    )
    [p] = await dl.lint_problems(PIPE, text, read)
    assert p.startswith(f"{PIPE}:5: node_chain.pick(...) is async and is not awaited")


@pytest.mark.asyncio
async def test_awaited_gathered_or_plain_calls_are_fine() -> None:
    text = (
        "import asyncio\nfrom topcoat_hub import node_chain\n\n\n"
        "async def reserve(gw, chain):\n"
        "    a = await node_chain.pick(gw, chain)\n"
        "    t = asyncio.create_task(node_chain.pick(gw, chain))\n"
        "    b = node_chain.plain()\n"
        "    return a, t, b.real\n"
    )
    assert await dl.lint_problems(PIPE, text, read) == []


@pytest.mark.asyncio
async def test_an_own_async_method_called_without_await_is_named() -> None:
    text = (
        "class S:\n"
        "    async def load(self):\n        return 1\n\n"
        "    async def run(self):\n        self.load()\n"
    )
    [p] = await dl.lint_problems("hub/src/topcoat_hub/s.py", text, read)
    assert "self.load(...) is async and is not awaited" in p


@pytest.mark.asyncio
async def test_the_same_exception_caught_twice_is_named() -> None:
    text = (
        "def f():\n    try:\n        g()\n    except KeyError:\n        pass\n"
        "    except (ValueError, KeyError):\n        pass\n"
    )
    [p] = await dl.lint_problems("hub/src/topcoat_hub/a.py", text, read)
    assert p.startswith("hub/src/topcoat_hub/a.py:6: KeyError is caught twice")


@pytest.mark.asyncio
async def test_percent_formatting_is_named() -> None:
    [p] = await dl.lint_problems("hub/src/topcoat_hub/a.py", 'x = "%s" % 1\n', read)
    assert "'%' string formatting" in p
    assert await dl.lint_problems("hub/src/topcoat_hub/a.py", "x = 7 % 3\n", read) == []


@pytest.mark.asyncio
async def test_only_what_the_draft_added_counts() -> None:
    before = 'x = "%s" % 1\n'
    after = '\n\nx = "%s" % 1\ny = "%d" % 2\n'
    found = await dl.new_lint_problems("hub/src/topcoat_hub/a.py", after, before, read)
    assert len(found) == 1 and found[0].startswith("hub/src/topcoat_hub/a.py:4:")


GATE = "hub/src/topcoat_hub/gateway.py"
COPIED = {
    PIPE: (
        "from topcoat_hub.gateway import GatewayError\n\n\n"
        "async def reserve(gw):\n"
        "    try:\n        return await gw.reserve()\n"
        "    except GatewayError:\n        return None\n"
    ),
    GATE: "class GatewayError(Exception):\n    pass\n",
}


async def read_copied(paths: list[str]) -> dict[str, str | None]:
    return {p: COPIED.get(p) for p in paths}


@pytest.mark.asyncio
async def test_a_test_that_copies_the_exception_the_code_catches_is_named() -> None:
    """Live 2026-12-16 (2.58): the test wrote its own GatewayError; reserve() never caught it."""
    text = (
        "from topcoat_hub.chat_engine.pipeline import reserve\n\n\n"
        "class GatewayError(Exception):\n    pass\n\n\n"
        "class Turn:\n    pass\n"
    )
    [p] = await dl.lint_problems("hub/tests/test_reserve.py", text, read_copied)
    assert p.startswith("hub/tests/test_reserve.py:4: class GatewayError copies")
    assert "from topcoat_hub.gateway import GatewayError" in p


@pytest.mark.asyncio
async def test_own_stand_ins_and_exceptions_of_code_files_are_fine() -> None:
    text = (
        "from topcoat_hub.chat_engine.pipeline import reserve\n\n\n"
        "class NotTheirs(Exception):\n    pass\n\n\n"
        "class Turn:\n    pass\n"
    )
    assert await dl.lint_problems("hub/tests/test_reserve.py", text, read_copied) == []
    # a code file may define its own error class of that name: only tests are held to this
    code = "from topcoat_hub.gateway import x\n\n\nclass GatewayError(Exception):\n    pass\n"
    assert await dl.lint_problems(PIPE, code, read_copied) == []


@pytest.mark.asyncio
async def test_an_unused_loop_variable_and_a_nested_with_are_named() -> None:
    """Live 2026-12-16 (2.58): B007 and SIM117 each cost a workshop round."""
    text = (
        "def f(xs):\n"
        "    for attempt in range(2):\n        print(1)\n"
        "    for _ in range(2):\n        print(2)\n"
        "    for x in xs:\n        print(x)\n"
        "    with open('a') as a:\n        with open('b') as b:\n            return a, b\n"
    )
    found = await dl.lint_problems(PIPE, text, read)
    assert any("variable attempt is not used" in p and p.startswith(f"{PIPE}:2:") for p in found)
    assert any("another with" in p and p.startswith(f"{PIPE}:8:") for p in found)
    assert len(found) == 2
    # a with that does more than open the next one is fine
    ok = (
        "def g():\n    with open('a') as a:\n        x = 1\n"
        "        with open('b') as b:\n            return a, b, x\n"
    )
    assert await dl.lint_problems(PIPE, ok, read) == []
