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
