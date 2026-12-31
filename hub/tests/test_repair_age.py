"""The time budget of a repair row counts work, not waiting for the person."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from topcoat_hub.issue_fixes import repair_age

T0 = datetime(2026, 12, 31, 14, 0, tzinfo=UTC)


def draft(written: int, tested: int | None = None) -> SimpleNamespace:
    """A draft written and, maybe, tested so many minutes after T0."""
    started = None if tested is None else (T0 + timedelta(minutes=tested)).isoformat()
    return SimpleNamespace(
        created_at=T0 + timedelta(minutes=written),
        tests=None if started is None else {"started_at": started},
    )


def test_waiting_for_the_click_does_not_use_up_the_budget() -> None:
    now = T0 + timedelta(minutes=331)
    assert repair_age([draft(0, 330)], now) == timedelta(minutes=1)


def test_work_between_the_drafts_counts() -> None:
    rows = [draft(40, 41), draft(0, 1), draft(20)]
    assert repair_age(rows, T0 + timedelta(minutes=70)) == timedelta(minutes=68)
