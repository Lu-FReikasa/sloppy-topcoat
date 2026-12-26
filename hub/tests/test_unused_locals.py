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
    text = "def outer():\n    x = 1\n    def inner():\n        return x\n    return inner\n"
    assert dl.unused_locals("hub/src/topcoat_hub/a.py", dl._tree(text)) == []


def test_an_attribute_of_a_class_in_a_function_is_no_local_variable() -> None:
    text = (
        "def test_x():\n"
        "    class Fake:\n"
        "        connected: bool = True\n"
        "        limit = 3\n"
        "        def run(self):\n"
        "            lost = 1\n"
        "    return Fake()\n"
    )
    [p] = dl.unused_locals("hub/tests/test_a.py", dl._tree(text))
    assert ":6: local variable lost " in p


def test_an_unread_variable_of_an_inner_function_is_named_once() -> None:
    text = "def outer():\n    def inner():\n        x = 1\n    return inner\n"
    assert len(dl.unused_locals("hub/tests/test_a.py", dl._tree(text))) == 1


def test_a_variable_an_inner_function_rebinds_is_fine() -> None:
    text = "def f():\n    n = 0\n    def g():\n        nonlocal n\n        n = 1\n    return g\n"
    assert dl.unused_locals("hub/tests/test_a.py", dl._tree(text)) == []


def test_a_variable_assigned_twice_is_named_at_its_last_line_like_ruff() -> None:
    text = "def f():\n    a = 1\n    if g():\n        a = 2\n"
    [p] = dl.unused_locals("hub/tests/test_a.py", dl._tree(text))
    assert ":4: local variable a " in p


@pytest.mark.parametrize("use", ["del n", "n += 1", "return locals()"])
def test_a_use_ruff_accepts_is_no_finding(use: str) -> None:
    text = f"def f():\n    n = 1\n    {use}\n"
    assert dl.unused_locals("hub/tests/test_a.py", dl._tree(text)) == []


@pytest.mark.asyncio
async def test_new_lint_problems_reports_only_new_finding() -> None:
    text = "def f():\n    result = 1\n"
    before = "def f():\n    pass\n"
    [p] = await dl.new_lint_problems("hub/src/topcoat_hub/a.py", text, before, read)
    assert "local variable result is assigned but never used" in p
    assert await dl.new_lint_problems("hub/src/topcoat_hub/a.py", text, text, read) == []
