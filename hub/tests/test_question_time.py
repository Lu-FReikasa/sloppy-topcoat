"""The date or moment a question names, as the window a time-filtered read looks at (U12)."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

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
        "show the errors of the 3 decoders",  # a word that starts like a month is none
        "ich habe 10 Mails bekommen, warum Fehler?",
        "it may 3 times fail",  # the verb
        "Kernel 6.12. Seitdem stürzt er ab",  # a version at the end of a sentence
        "nach dem Treiber 5.10. hängt er",
    ],
)
def test_no_date_no_window(question: str) -> None:
    assert named_window(question, TODAY) is None


def test_a_version_number_before_the_date_is_no_time() -> None:
    w = named_window("updated to kernel 6.12 and it crashed on 6 December", TODAY)
    assert w is not None and w.named == "2026-12-06"  # the whole day, not 06:12


def test_a_month_with_a_capital_may_is_a_date() -> None:
    w = named_window("crashed on May 3 at 14:00", TODAY)
    assert w is not None and w.named == "2026-05-03 14:00"


def test_with_the_persons_zone_the_window_carries_its_offset() -> None:
    berlin = ZoneInfo("Europe/Berlin")
    winter = named_window("am 6.12.2026 um 14:47", TODAY, berlin)
    assert winter is not None and winter.since_text() == "2026-12-06T13:47:00+01:00"
    summer = named_window("am 6.7.2026 um 14:47", TODAY, berlin)
    assert summer is not None and summer.until_text() == "2026-07-06T15:47:00+02:00"
    day = named_window("am 6.12.2026", TODAY, berlin)
    assert day is not None and day.since_text() == "2026-12-06T00:00:00+01:00"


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
