"""Tests for unused_locals (ruff F841): local variables assigned but never read."""

import pytest

from topcoat_hub import draft_lint as dl

LIVE = {
    "hub/src/topcoat_hub/a.py": "def f():\n    return 1\n",
}


async def read(paths: list[str]) -> dict[str, str | None]:
    return {p: LIVE.get(p) for p in paths}


def test_assigned_but_never_read_is_named() -> None:
    text = "def f():\n    result = 1\n"
    [p] = dl.unused_locals("hub/src/topcoat_hub/a.py", dl._tree(text))
    assert "hub/src/topcoat_hub/a.py:2: local variable result is assigned but never used" in p


def test_underscore_prefixed_is_skipped() -> None:
    text = "def f():\n    _result = 1\n"
    assert dl.unused_locals("hub/src/topcoat_hub/a.py", dl._tree(text)) == []


def test_assigned_and_read_is_fine() -> None:
    text = "def f():\n    x = 1\n    return x\n"
    assert dl.unused_locals("hub/src/topcoat_hub/a.py", dl._tree(text)) == []


def test_tuple_target_is_skipped() -> None:
    text = "def f():\n    a, b = g()\n"
    assert dl.unused_locals("hub/src/topcoat_hub/a.py", dl._tree(text)) == []


def test_read_in_nested_function_is_fine() -> None:
    text = (
        "def outer():\n"
        "    x = 1\n"
        "    def inner():\n"
        "        return x\n"
        "    return inner\n"
    )
    assert dl.unused_locals("hub/src/topcoat_hub/a.py", dl._tree(text)) == []


@pytest.mark.asyncio
async def test_new_lint_problems_reports_only_new_finding() -> None:
    text = "def f():\n    result = 1\n"
    before = "def f():\n    pass\n"
    [p] = await dl.new_lint_problems("hub/src/topcoat_hub/a.py", text, before, read)
    assert "local variable result is assigned but never used" in p
    assert await dl.new_lint_problems("hub/src/topcoat_hub/a.py", text, text, read) == []
