"""``eventually`` (tests/fakenode.py) waits on an assert and on a check that returns False."""

import pytest

from tests.fakenode import eventually


def test_a_false_check_is_retried_until_it_turns_true() -> None:
    calls = iter([False, False, True])
    assert eventually(lambda: next(calls), timeout=1) is True


def test_a_check_that_stays_false_fails_at_the_deadline() -> None:
    with pytest.raises(AssertionError, match="stayed False"):
        eventually(lambda: False, timeout=0.05)


def test_other_values_are_returned_at_once() -> None:
    assert eventually(lambda: None) is None
    assert eventually(lambda: []) == []
