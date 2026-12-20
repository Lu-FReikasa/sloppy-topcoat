"""Tests for the brief_required() and brief_hint() methods on Contract."""

from topcoat_hub import agent_contract


def test_sheets_brief_required() -> None:
    sheets = agent_contract.get("sheets")
    assert sheets is not None
    assert sheets.brief_required() == ("goal", "scope", "instructions", "keep")


def test_contract_without_brief_returns_empty() -> None:
    assistant = agent_contract.get("assistant")
    assert assistant is not None
    assert assistant.brief_required() == ()
    assert assistant.brief_hint() == ""
    assert assistant.brief_hint("de") == ""
