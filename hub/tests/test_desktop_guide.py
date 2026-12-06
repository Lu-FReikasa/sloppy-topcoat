"""Guide plans (D131, #318): the hub decides like the node and the helper on the shared cases."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from topcoat_hub import desktop_guide
from topcoat_hub.agent_contract import REPO_ROOT

CASES = json.loads((REPO_ROOT / "proto" / "desktop" / "guide-cases.json").read_text("utf-8"))


@pytest.mark.parametrize("case", CASES["plans"], ids=lambda c: c["why"])
def test_plan_cases(case):
    got = desktop_guide.check(case["plan"], case.get("deny", ()))
    if case["error"] is None:
        assert got is None, got
    else:
        assert got is not None
        assert (got.code, got.step) == (case["error"], case.get("step"))


@pytest.mark.parametrize("case", CASES["paths"], ids=lambda c: c["why"])
def test_path_cases(case):
    assert desktop_guide.local_path_ok(case["path"]) is case["ok"]


def test_every_listed_page_is_a_plain_name_and_none_opens_a_denied_program():
    pages = desktop_guide.pages()
    assert "windowsdefender" not in pages  # Windows Security is never read (deny.json)
    for page in pages.values():
        assert page.page == page.page.lower()
        assert not page.sensitive or page.why, page.page


def test_sensitive_pages_are_named_once_for_the_card():
    step = CASES["plans"][1]["plan"]["steps"][0]
    plan = {"v": 1, "steps": [step, step]}
    assert desktop_guide.sensitive_pages(plan) == []
    risky = {**step, "open": {"kind": "settings", "page": "remotedesktop"}}
    got = desktop_guide.sensitive_pages({"v": 1, "steps": [risky, risky]})
    assert [p.page for p in got] == ["remotedesktop"]


def _patterns(node):
    if isinstance(node, dict):
        if isinstance(node.get("pattern"), str):
            yield node["pattern"]
        for value in node.values():
            yield from _patterns(value)
    elif isinstance(node, list):
        for value in node:
            yield from _patterns(value)


def test_schema_patterns_mean_the_same_in_go_and_rust():
    # Go's regexp (the node's schema library) has no \\u escape: such a pattern does not compile
    # there. Escapes are written \\xHH, which ECMA-262, Python, Go and Rust all read alike.
    schema = json.loads((REPO_ROOT / "proto" / "desktop" / "guide.schema.json").read_text("utf-8"))
    patterns = list(_patterns(schema))
    assert len(patterns) >= 4
    for pattern in patterns:
        assert "\\u" not in pattern, pattern


def test_a_plan_too_large_for_the_helpers_request_line_is_refused():
    step = CASES["plans"][0]["plan"]["steps"][0]
    target = {
        "window": step["target"]["window"],
        "path": [{"control_type": "Group", "name": "ü" * 200} for _ in range(16)],
    }
    big = {**step, "target": target, "expect": {"kind": "appears", "target": target}}
    got = desktop_guide.check({"v": 1, "steps": [big] * 12})
    assert got is not None and got.code == desktop_guide.TOO_LARGE


def test_the_card_strips_exactly_what_a_steps_line_refuses() -> None:
    """``shown`` (names on the card) and the schema's ``say`` pattern hide the same characters."""
    schema = json.loads((Path(desktop_guide._desktop()) / "guide.schema.json").read_text())
    pattern = schema["$defs"]["step"]["properties"]["say"]["pattern"]
    line = re.compile(pattern[:-1] + r"\Z")
    for c in range(0x110000):
        if 0xD800 <= c <= 0xDFFF:
            continue
        ch = chr(c)
        assert bool(line.match(ch)) != bool(desktop_guide._HIDDEN.search(ch)), hex(c)
