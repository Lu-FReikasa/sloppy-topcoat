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


def test_only_sheets_reads_before_the_order_is_written() -> None:
    """D149: the chat reads the sheet first; Research's reading is the work itself."""
    sheets, research = agent_contract.get("sheets"), agent_contract.get("research")
    assert sheets is not None and research is not None
    assert sheets.brief_reads_first() and not research.brief_reads_first()
