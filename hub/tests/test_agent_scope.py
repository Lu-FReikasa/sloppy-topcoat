"""A claim that something is absent, against the range its evidence searched (U12, gap 4), and
the loop's other U12 gaps: empty results are no repeat of each other, a repeat refusal names the
tool's own inputs, and "looked" means a result came back (gaps 3, 7)."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from tests.test_agent import finish, start, tool, use, vm, wait_for  # noqa: F401
from tests.test_tools import tools_node
from topcoat_hub.agent_scope import missed_range, searched
from topcoat_hub.question_time import named_window

NOW = datetime(2026, 12, 7, 20, 0)
WINDOW = named_window("am 6. Dezember 2026 gegen 14:47", date(2026, 12, 7))
CRASH = {"E1": ("windows.events", {"preset": "system_crash"}), "E2": ("windows.events", {})}


def test_nothing_found_in_the_default_day_is_no_answer_for_the_day_before() -> None:
    findings = [{"claim": "No Kernel-Power crash events recorded", "evidence": ["E1", "E2"]}]
    note = missed_range("No crash events were found.", findings, CRASH, WINDOW, NOW)
    assert "looked at another time" in note and "[E1] windows.events 2026-12-06 20:00" in note
    assert 'since="2026-12-06T13:47:00"' in note and "2026-12-06 14:47" in note


def test_a_read_of_the_named_time_or_a_range_over_it_is_fine() -> None:
    for since in ("2026-12-06T13:00:00", "3d", "2026-12-06"):
        reads = {"E1": ("windows.events", {"since": since})}
        assert missed_range("Keine Absturz-Ereignisse gefunden [E1].", [], reads, WINDOW, NOW) == ""
    # one of several reads covering it is enough
    both = {**CRASH, "E3": ("windows.events", {"since": "yesterday"})}
    assert missed_range("No crash events were found.", [], both, WINDOW, NOW) == ""


def test_no_absence_no_window_or_an_unreadable_range_says_nothing() -> None:
    assert missed_range("A Kernel-Power 41 event at 14:48 [E1].", [], CRASH, WINDOW, NOW) == ""
    assert missed_range("No crash events were found.", [], CRASH, None, NOW) == ""
    odd = {"E1": ("windows.events", {"since": "last week"})}
    assert missed_range("No crash events were found [E1].", [], odd, WINDOW, NOW) == ""
    untimed = {"E1": ("docker.ps", {"all": True})}
    assert missed_range("No container was found [E1].", [], untimed, WINDOW, NOW) == ""


def test_the_range_a_read_looked_at() -> None:
    ev = "windows.events"
    assert searched({}, NOW, ev) == (datetime(2026, 12, 6, 20, 0), NOW)
    assert searched({"since": "yesterday"}, NOW, ev) == (datetime(2026, 12, 6), NOW)
    assert searched({"since": "2026-12-06T13:47:00Z", "until": "2026-12-06T15:47:00"}, NOW, ev) == (
        datetime(2026, 12, 6, 13, 47),
        datetime(2026, 12, 6, 15, 47),
    )
    assert searched({"since": "sometime"}, NOW, ev) is None
    # each tool's own default: logs.search reads the last hour
    assert searched({}, NOW, "logs.search") == (datetime(2026, 12, 7, 19, 0), NOW)


def test_a_read_without_since_that_reads_lines_of_any_age_is_not_judged() -> None:
    # journal/docker/compose logs, files.search and media.history read the last N lines or rows
    # without a since, at any age: "the last 24 hours" would send a sound answer back
    for cap in ("journal.logs", "docker.logs", "compose.logs", "files.search", "media.history"):
        assert searched({}, NOW, cap) is None
        reads = {"E1": (cap, {"lines": 200})}
        assert missed_range("No crash entries were found [E1].", [], reads, WINDOW, NOW) == ""
    # with a since they are judged like any other read
    reads = {"E1": ("journal.logs", {"since": "2h"})}
    assert missed_range("No crash entries were found [E1].", [], reads, WINDOW, NOW)


def test_a_no_that_answers_the_question_is_no_claim_of_absence() -> None:
    text = "No, the crash came from the power supply: errors at 14:48 [E1]."
    assert missed_range(text, [], CRASH, WINDOW, NOW) == ""


def test_a_window_in_the_persons_zone_is_compared_in_utc() -> None:
    """The window carries the person's offset; a since/until without a zone is UTC on the node,
    except on windows.events, which reads it in the PC's local zone (#777)."""
    berlin = named_window(
        "am 6. Dezember 2026 gegen 14:47", date(2026, 12, 7), ZoneInfo("Europe/Berlin")
    )
    assert berlin is not None  # 13:47-15:47 Berlin = 12:47-14:47 UTC
    utc_read = {
        "E1": ("logs.search", {"since": "2026-12-06T12:00:00", "until": "2026-12-06T13:00:00"})
    }
    assert missed_range("No crash entries were found [E1].", [], utc_read, berlin, NOW) == ""
    late = {"E1": ("logs.search", {"since": "2026-12-06T15:00:00", "until": "2026-12-06T16:00:00"})}
    assert "UTC" in missed_range("No crash entries were found [E1].", [], late, berlin, NOW)
    zoned = {"E1": ("windows.events", {"since": "2026-12-06T13:00:00+01:00"})}
    assert missed_range("No crash events were found [E1].", [], zoned, berlin, NOW) == ""


def test_windows_events_without_a_zone_are_the_pcs_local_time() -> None:
    """#777: the node reads a zone-less since/until, today and yesterday of windows.events in the
    PC's zone; the hub takes the person's zone for it, so a read of the named local hours counts
    and the same hours read as UTC would not."""
    berlin = named_window(
        "am 6. Dezember 2026 gegen 14:47", date(2026, 12, 7), ZoneInfo("Europe/Berlin")
    )
    assert berlin is not None  # 13:47-15:47 Berlin = 12:47-14:47 UTC
    zone = berlin.since.tzinfo
    ev = "windows.events"
    # Gemma's own window in U12: 14:00-16:00 on the PC = 13:00-15:00 UTC, over the named time
    local = {"E1": (ev, {"since": "2026-12-06 14:00", "until": "2026-12-06 16:00"})}
    assert missed_range("No crash events were found [E1].", [], local, berlin, NOW) == ""
    assert searched(local["E1"][1], NOW, ev, zone) == (
        datetime(2026, 12, 6, 13, 0),
        datetime(2026, 12, 6, 15, 0),
    )
    # 12:00-12:45 on the PC = 11:00-11:45 UTC: before the named time (as UTC it would overlap)
    early = {"E1": (ev, {"since": "2026-12-06T12:00:00", "until": "2026-12-06T12:45:00"})}
    assert "11:00 to 2026-12-06 11:45 UTC" in missed_range(
        "No crash events were found [E1].", [], early, berlin, NOW
    )
    # today/yesterday start at the PC's midnight; NOW 20:00 UTC is 21:00 in Berlin
    assert searched({"since": "yesterday"}, NOW, ev, zone) == (datetime(2026, 12, 5, 23, 0), NOW)
    assert searched({"since": "today"}, datetime(2026, 12, 7, 23, 30), ev, zone) == (
        datetime(2026, 12, 7, 23, 0),
        datetime(2026, 12, 7, 23, 30),
    )
    # other reads keep UTC; a zoned time is that instant everywhere
    assert searched({"since": "2026-12-06T14:00:00"}, NOW, "logs.search", zone) == (
        datetime(2026, 12, 6, 14, 0),
        NOW,
    )
    assert searched({"since": "2026-12-06T14:00:00Z"}, NOW, ev, zone) == (
        datetime(2026, 12, 6, 14, 0),
        NOW,
    )
    # summer time: 2026-07-01 14:00 in Berlin is 12:00 UTC
    assert searched({"since": "2026-07-01T14:00:00"}, NOW, ev, zone) == (
        datetime(2026, 7, 1, 12, 0),
        NOW,
    )


# --- in a run -----------------------------------------------------------------------------------


def _observations(model) -> list[str]:  # type: ignore[no-untyped-def]
    return [str(c[-1]["content"]) for c in model.calls[1:]]


def test_two_empty_results_are_no_repeat_and_a_repeat_names_the_tools_inputs(
    client: TestClient,
    vm,  # noqa: F811
) -> None:
    _, node = vm
    node.capability_answers["docker.logs"] = lambda given: {
        "container": "web",
        "log": "",
        "lines": [],
    }
    model = use(
        client,
        tool("vm-docker", "docker.logs", container="web", lines=3),
        tool("vm-docker", "docker.logs", container="db", lines=3),  # another question, also empty
        tool("vm-docker", "docker.logs", container="db", lines=3),  # the same call again
        finish(),
        max_same_results=0,
    )
    wait_for(client, start(client).json()["id"], "done")
    obs = _observations(model)
    assert "the same result as" not in obs[1]
    assert "change what docker.logs is asked (lines, container)" in obs[2]
    assert "start_line" not in obs[2]


def test_a_finish_after_only_failed_calls_is_sent_back_once(client: TestClient, vm) -> None:  # noqa: F811
    _, node = vm
    node.capability_answers["docker.logs"] = {"error": {"code": "invalid_args", "message": "no"}}
    model = use(
        client,
        tool("vm-docker", "docker.logs", container="web", lines=3),
        finish("Nothing was found."),
        finish("Nothing was found."),
    )
    t = wait_for(client, start(client).json()["id"], "done")
    assert "None of your calls brought back a result" in model.calls[2][-1]["content"]
    assert len(model.calls) == 3 and t["status"] == "done"


def test_nothing_found_from_another_time_goes_back_once(client: TestClient, connect) -> None:
    _, node = tools_node(client, connect, "vm-docker", files=True)
    node.capability_answers["logs.search"] = {"matches": [], "files_searched": 3}
    model = use(
        client,
        # the model's own since wins over the question's time, and looks at the last 2 hours
        tool("vm-docker", "logs.search", pattern="crash", since="2h"),
        finish("No crash entries were found [E1]."),
        finish("No crash entries were found [E1]."),
        max_same_results=0,
    )
    prompt = "Ist web am 1. Dezember 2026 gegen 03:00 abgestürzt?"
    t = wait_for(client, start(client, prompt).json()["id"], "done")
    sent = model.calls[2][-1]["content"]
    assert "looked at another time" in sent and "2026-12-01 03:00" in sent
    assert len(model.calls) == 3  # once: the second draft is delivered, with a remark
    assert any("another time range" in h for h in t["diagnosis"].get("notes", []))
