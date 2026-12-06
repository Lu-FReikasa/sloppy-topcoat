"""Guide plans (D131, #318): the hub decides like the node and the helper on the shared cases."""

from __future__ import annotations

import json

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
