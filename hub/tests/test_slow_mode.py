"""Slow mode (tests/slowmode.py): the delayed sender keeps order and really delays; in a slow run
the fake node is patched. Without these a green slow run might just be a normal run."""

import time

import pytest

from tests import slowmode
from tests.slowmode import DelayedSender


def test_three_hundred_messages_come_out_in_order() -> None:
    got: list[int] = []
    sender = DelayedSender(got.append, 0.005)
    for i in range(300):
        sender.put(i)
    sender.close()
    assert got == list(range(300))


def test_the_slowest_of_eight_waits_at_least_a_quarter_of_the_maximum() -> None:
    longest = 0.2
    put: dict[int, float] = {}
    waited: list[float] = []
    sender = DelayedSender(lambda i: waited.append(time.monotonic() - put[i]), longest)
    for i in range(8):
        put[i] = time.monotonic()
        sender.put(i)
    sender.close()
    assert len(waited) == 8 and max(waited) >= longest / 4


def test_a_failing_sink_loses_the_item_not_the_order() -> None:
    got: list[int] = []

    def sink(i: int) -> None:
        if i == 1:
            raise OSError("closed")
        got.append(i)

    sender = DelayedSender(sink, 0.001)
    for i in range(3):
        sender.put(i)
    sender.close()
    assert got == [0, 2] and len(sender.errors) == 1


@pytest.mark.skipif(not slowmode.ON, reason="only in a slow run (SLOW_MODE=1)")
def test_slow_mode_is_on_for_the_fake_node() -> None:
    from tests import fakenode

    assert getattr(fakenode.FakeNode, "_slow_mode", False)
    assert fakenode.eventually.__name__ == "slow_eventually"
