"""The date or moment a question names, as the window a time-filtered read looks at (U12)."""

from datetime import date, datetime

import pytest

from topcoat_hub.question_time import named_window
from topcoat_hub.tool_inputs import time_window

TODAY = date(2026, 12, 7)
AT = (datetime(2026, 12, 6, 13, 47), datetime(2026, 12, 6, 15, 47))


@pytest.mark.parametrize(
    "question",
    [
        "Mein PC node-amd ist am 6. Dezember 2026 gegen 14:47 beim Spielen abgestürzt.",
        "am 06.12.2026 um 14.47 Uhr abgestürzt",
        "my PC crashed on Dec 6 at 2:47 pm",
        "crashed on December 6th, 2026, 14:47",
        "2026-12-06 14:47",
        "2026-12-06T14:47",
        "um 14:47 am 6. Dez. ist er hängen geblieben",
    ],
)
def test_a_named_moment_gives_an_hour_before_and_after(question: str) -> None:
    w = named_window(question, TODAY)
    assert w is not None and (w.since, w.until) == AT and w.named == "2026-12-06 14:47"
    assert w.since_text() == "2026-12-06T13:47:00"


def test_a_date_alone_is_the_whole_day_and_without_a_year_the_last_one() -> None:
    w = named_window("am 6.12. abgestürzt", TODAY)
    assert w is not None and (w.since, w.until) == (datetime(2026, 12, 6), datetime(2026, 12, 7))
    later = named_window("am 24. Dezember", TODAY)  # not yet this year: last year's
    assert later is not None and later.since == datetime(2025, 12, 24)


@pytest.mark.parametrize(
    "question",
    [
        "gestern abgestürzt",
        "Version 1.2.3 hat 4 GB",
        "Kernel 6.12 crashed",
        "warum transkodiert Plex LA.mkv?",
        "am 31.02.2026",  # no such day
    ],
)
def test_no_date_no_window(question: str) -> None:
    assert named_window(question, TODAY) is None


SCHEMA = {
    "type": "object",
    "properties": {"since": {"type": "string"}, "until": {"type": "string"}},
}
WINDOW = named_window("2026-12-06 14:47", TODAY)


def test_a_read_without_a_range_gets_the_named_one() -> None:
    out, notes = time_window("files.search", {"path": "/logs"}, SCHEMA, WINDOW)
    assert out == {"path": "/logs", "since": "2026-12-06T13:47:00", "until": "2026-12-06T15:47:00"}
    assert notes == [
        "added since=2026-12-06T13:47:00, until=2026-12-06T15:47:00: "
        "the question names 2026-12-06 14:47"
    ]
    only_since = {"properties": {"since": {"type": "string"}}}
    out, _ = time_window("windows.events", {"preset": "system_crash"}, only_since, WINDOW)
    assert out == {"preset": "system_crash", "since": "2026-12-06T13:47:00"}


def test_the_models_own_range_and_code_tools_are_left_alone() -> None:
    for own in ({"since": "3d"}, {"until": "2026-12-06"}):
        assert time_window("files.search", own, SCHEMA, WINDOW) == (own, [])
    assert time_window("github.read", {"what": "commits"}, SCHEMA, WINDOW)[1] == []
    assert time_window("docker.ps", {}, {"properties": {"all": {}}}, WINDOW) == ({}, [])
    assert time_window("files.search", {}, SCHEMA, None) == ({}, [])
