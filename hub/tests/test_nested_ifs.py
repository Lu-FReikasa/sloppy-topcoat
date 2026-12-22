"""Tests for nested_ifs: detects nested if-without-else blocks (ruff SIM102)."""

import pytest

from topcoat_hub import draft_lint as dl


def test_nested_if_without_else_is_named() -> None:
    text = "def f():\n    if a:\n        if b:\n            x()\n"
    tree = dl._tree(text)
    [p] = dl.nested_ifs("hub/src/topcoat_hub/a.py", tree)
    assert p.startswith("hub/src/topcoat_hub/a.py:2:")
    assert "an if whose whole body is another if: join the two conditions with and" in p


def test_inner_if_with_else_is_fine() -> None:
    text = "def f():\n    if a:\n        if b:\n            x()\n        else:\n            y()\n"
    tree = dl._tree(text)
    assert dl.nested_ifs("hub/src/topcoat_hub/a.py", tree) == []


def test_outer_if_with_else_is_fine() -> None:
    text = "def f():\n    if a:\n        if b:\n            x()\n    else:\n        y()\n"
    tree = dl._tree(text)
    assert dl.nested_ifs("hub/src/topcoat_hub/a.py", tree) == []


def test_two_statements_in_body_is_fine() -> None:
    text = "def f():\n    if a:\n        z = 1\n        if b:\n            x()\n"
    tree = dl._tree(text)
    assert dl.nested_ifs("hub/src/topcoat_hub/a.py", tree) == []


def test_main_guard_is_skipped() -> None:
    text = 'if __name__ == "__main__":\n    if a:\n        x()\n'
    tree = dl._tree(text)
    assert dl.nested_ifs("hub/src/topcoat_hub/a.py", tree) == []


@pytest.mark.asyncio
async def test_new_lint_problems_reports_nested_ifs() -> None:
    async def read(paths: list[str]) -> dict[str, str | None]:
        return {p: None for p in paths}

    path = "hub/src/topcoat_hub/a.py"
    before = "def f():\n    pass\n"
    after = "def f():\n    if a:\n        if b:\n            x()\n"
    [p] = await dl.new_lint_problems(path, after, before, read)
    assert "an if whose whole body is another if" in p
