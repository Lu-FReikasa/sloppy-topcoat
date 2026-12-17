"""Tests for the pure function is_infra_failure in issue_fixes.py."""

from topcoat_hub.issue_fixes import is_infra_failure


def test_infra_failure_true_for_lost_state() -> None:
    assert is_infra_failure("anything", state="lost") is True


def test_infra_failure_true_for_busy_message() -> None:
    assert is_infra_failure("workshop: busy") is True


def test_infra_failure_false_for_plain_failure() -> None:
    assert is_infra_failure("the tests ended failed", state="failed") is False
