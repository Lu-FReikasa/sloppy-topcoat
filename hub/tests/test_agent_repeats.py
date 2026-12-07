"""What a run does when the model asks the same thing again (live 2026-11-08/09: a quarter of the
runs ended early). A call that failed is not run again; a result that was cut shows its next part;
a result that left the prompt to save room is shown once more; only a real repeat counts."""

from fastapi.testclient import TestClient

from tests.test_agent import finish, start, task, tool, use, vm, wait_for  # noqa: F401
from topcoat_hub.agent_loop import _START_CUT, KeptOutput, refusal_reason


def _observations(model) -> list[str]:
    return [str(call[-1]["content"]) for call in model.calls[1:]]


def test_a_failed_call_asked_again_is_not_run_again(client: TestClient, vm) -> None:  # noqa: F811
    _, node = vm
    node.capability_answers["docker.logs"] = {
        "error": {"code": "invalid_args", "message": "no container named ghost"}
    }
    model = use(
        client,
        tool("vm-docker", "docker.logs", container="ghost", lines=5),
        tool("vm-docker", "docker.logs", container="ghost", lines=5),
        finish("The container does not exist."),
    )
    wait_for(client, start(client).json()["id"], "done")
    assert len(node.capability_calls) == 1  # the second one never reached the node
    second = _observations(model)[1]
    assert "This exact call failed a moment ago (invalid_args: no container named ghost)" in second


def test_a_call_that_timed_out_may_be_tried_again(client: TestClient, vm) -> None:  # noqa: F811
    _, node = vm
    node.capability_answers["docker.logs"] = {"error": {"code": "timeout", "message": "slow"}}
    use(
        client,
        tool("vm-docker", "docker.logs", container="web", lines=5),
        tool("vm-docker", "docker.logs", container="web", lines=5),
        finish(),
    )
    wait_for(client, start(client).json()["id"], "done")
    assert len(node.capability_calls) == 2


def test_a_cut_result_asked_again_shows_its_next_part(client: TestClient, vm) -> None:  # noqa: F811
    _, node = vm
    node.capability_answers["system.info"] = {"blob": "a" * 1200 + "MIDDLE" + "b" * 1200 + "END"}
    model = use(
        client,
        tool("vm-docker", "system.info"),
        tool("vm-docker", "system.info"),
        tool("vm-docker", "system.info"),
        finish("Read it all."),
        observation_chars=500,
    )
    t = wait_for(client, start(client).json()["id"], "done")
    assert len(node.capability_calls) == 1
    first, second, third = _observations(model)[:3]
    assert "the same call again shows the next part" in first and "MIDDLE" not in first
    assert "continued: characters 501-1000" in second and "[E1]" in second
    assert "MIDDLE" in third
    assert t["stop_reason"] in (None, "")  # no repeated_calls


def test_reading_on_in_a_cut_result_is_progress(client: TestClient, vm) -> None:  # noqa: F811
    # live 2026-11-17: a client list in five parts; three parts read and one repeat ended the run
    # as no_progress before the phone was found
    _, node = vm
    node.capability_answers["system.info"] = {"blob": "a" * 1800 + "PHONE" + "b" * 300}
    model = use(
        client,
        tool("vm-docker", "system.info"),
        tool("vm-docker", "system.info"),
        tool("vm-docker", "system.info"),
        tool("vm-docker", "system.info"),
        finish("Found the phone."),
        observation_chars=500,
        max_stalled_turns=3,
    )
    t = wait_for(client, start(client).json()["id"], "done")
    assert t["stop_reason"] in (None, "")
    assert any("PHONE" in o for o in _observations(model))


def test_a_result_dropped_from_the_prompt_is_shown_once_more(client: TestClient, vm) -> None:  # noqa: F811
    _, node = vm
    model = use(
        client,
        tool("vm-docker", "system.info"),
        tool("vm-docker", "docker.logs", container="web", lines=3),
        tool("vm-docker", "docker.logs", container="db", lines=3),
        tool("vm-docker", "system.info"),  # E1 left the prompt (tiny budget): shown again
        tool("vm-docker", "system.info"),  # now it is a real repeat
        finish(),
        context_chars=100,
        max_same_results=0,  # the shown-again path, without the wrap-up of a server check
    )
    tid = start(client).json()["id"]
    wait_for(client, tid, "done")
    infos = [c for c in node.capability_calls if c["capability"] == "system.info"]
    assert len(infos) == 1
    obs = _observations(model)
    assert "shown again" in obs[3] and "[E1]" in obs[3]
    assert "You already made this call" in obs[4]
    kinds = [
        s["data"]["tool"]["code"]
        for s in task(client, tid)["steps"]
        if s["kind"] == "observation" and (s["data"].get("tool") or {}).get("code")
    ]
    assert "shown_again" in kinds and "repeat" in kinds


def test_kept_output_goes_on_forward_and_a_log_goes_back() -> None:
    text = "x" * 1000
    kept = KeptOutput.kept(text, text[:500] + "\n[… cut]", newest=False)
    part, note = kept.next_part(500) or ("", "")
    assert (
        part.startswith("x" * 500)
        and "all of it has been shown" in part
        and "501-1000 of 1000" in note
    )
    assert kept.next_part(500) is None
    log = "\n".join(f"line {i}" for i in range(400))
    shown = "[… earlier lines left out]\n" + log[-300:].split("\n", 1)[1]
    back = KeptOutput.kept(log, shown, newest=True)
    part, note = back.next_part(500) or ("", "")
    assert "earlier lines" in note and log.endswith(shown.split("\n", 1)[1])
    assert part and log.index(part[:20]) < log.index(shown.split("\n", 1)[1][:20])


def test_the_refusal_names_the_right_reason() -> None:
    offered = [{"node": "vm", "capability": "system.info"}]
    usable = [
        *offered,
        {"node": "vm", "capability": "docker.logs"},
        {"node": "pc", "capability": "windows.events"},
    ]
    assert "not part of this run's scope" in refusal_reason("pc", "windows.events", offered, usable)
    group = refusal_reason("vm", "docker.logs", offered, usable)
    assert group.startswith("you cannot use that") and "tool group" in group
    assert refusal_reason("vm", "docker.restart", offered, usable) == "you cannot use that."


def test_results_that_bring_nothing_new_are_named_and_counted(client: TestClient, vm) -> None:  # noqa: F811
    model = use(
        client,
        tool("vm-docker", "docker.logs", container="web", lines=3),
        tool("vm-docker", "docker.logs", container="web", lines=4),  # the same output again
        tool("vm-docker", "docker.logs", container="web", lines=5),
        tool("vm-docker", "docker.logs", container="web", lines=6),
        finish(),
        max_same_results=0,  # the hint, without the wrap-up of a server check
    )
    wait_for(client, start(client).json()["id"], "done")
    obs = _observations(model)
    assert "the same result as [E1]" in obs[1] and "nothing new" not in obs[1]
    assert (
        "the same result as [E1]" in obs[3]
        and "Your last three calls brought nothing new" in obs[3]
    )


def test_a_line_search_over_a_growing_log_is_the_same_result() -> None:
    # live U1 r14: the same three matches, only scanned_bytes grew (Plex kept writing its log)
    from topcoat_hub.agent_loop import result_digest

    def search(scanned: int, size: int, related: bool = False) -> dict:
        out = {
            "files": [
                {
                    "path": "/logs/Plex Media Scanner.log",
                    "mtime": "2026-12-06T03:41:11Z",
                    "size": size,
                    "matches": 1,
                    "shown": [{"line": 6, "text": "Opening input file: LA.mkv"}],
                    "scanned_bytes": size,
                }
            ],
            "files_searched": 50,
            "files_not_searched": 10,
            "matches": 1,
            "scanned_bytes": scanned,
        }
        return {**out, "related_ids": 0} if related else out

    a, b = search(66435947, 817714, related=True), search(66436532, 817800)
    assert result_digest("files.search", a, "a") == result_digest("files.search", b, "b")
    other = {**b, "files": [{**b["files"][0], "shown": [{"line": 7, "text": "Closing LA.mkv"}]}]}
    assert result_digest("files.search", a, "a") != result_digest("files.search", other, "c")
    # any other tool compares the text it showed: a size there may be the finding
    assert result_digest("files.list", a, "x") != result_digest("files.list", b, "y")


def test_windows_events_with_a_moving_window_is_the_same_result() -> None:
    # #753: every windows.events answer echoes its resolved window; "since 24h" is another time
    # stamp on each call, so the echo must not make the same events a new result
    from topcoat_hub.agent_loop import result_digest

    def events(since: str, data: list) -> dict:
        return {
            "query": "windows.events",
            "masked": 0,
            "data": data,
            "scope": {"log": "System", "since": since, "since_default": "24h", "until": "now"},
        }

    ev = [
        {"time": "2026-12-06T03:41:11Z", "Id": 41, "ProviderName": "Microsoft-Windows-Kernel-Power"}
    ]
    a, b = events("2026-12-06T12:00:00Z", ev), events("2026-12-06T12:00:07Z", ev)
    assert result_digest("windows.events", a, "a") == result_digest("windows.events", b, "b")
    other = events("2026-12-06T12:00:07Z", [{**ev[0], "Id": 6008}])
    assert result_digest("windows.events", a, "a") != result_digest("windows.events", other, "c")


def test_a_shown_again_output_pages_from_its_second_part_again() -> None:
    # live U1 r15: part two was read, the result left the prompt and was shown again from part one;
    # asking for the rest was then refused as a repeat
    text = "a" * 3000 + "b" * 2000
    kept = KeptOutput.kept(text, "a" * 3000 + _START_CUT, False)
    assert kept.next_part(3000) is not None and kept.next_part(3000) is None
    assert kept.rewind()
    part = kept.next_part(3000)
    assert part is not None and part[0].startswith("b")
    whole = KeptOutput.kept("short", "short", False)
    assert not whole.rewind()  # nothing more to ask for: the note does not promise a part


def test_an_empty_output_says_nothing() -> None:
    from topcoat_hub.agent_loop import says_nothing

    assert says_nothing({"data": [], "masked": 0, "query": "windows.events"})
    assert says_nothing({"query": "x", "hits": [], "count": 0})
    assert not says_nothing({"data": [{"Id": 225}]})
    assert not says_nothing({"hostname": "vm"})


def test_a_tool_name_written_as_the_action_is_read_as_the_call(client: TestClient, vm) -> None:  # noqa: F811
    # live 2026-11-10: {"action": "project.list"} three times ended four project runs as bad_format
    import json as _json

    _, node = vm
    use(
        client,
        _json.dumps({"action": "system.info", "reason": "look"}),
        _json.dumps({"action": "docker.logs", "container": "web", "lines": 5}),
        finish(),
    )
    t = wait_for(client, start(client).json()["id"], "done")
    assert [c["capability"] for c in node.capability_calls] == ["system.info", "docker.logs"]
    assert node.capability_calls[1]["input"] == {"container": "web", "lines": 5}
    assert t["stop_reason"] in (None, "")


def test_an_action_that_names_no_tool_is_still_refused() -> None:
    import pytest

    from topcoat_hub.agent_prompts import ActionError, action_from_obj

    with pytest.raises(ActionError):
        action_from_obj({"action": "think"})
    call = action_from_obj({"action": "project.list"})
    assert call.capability == "project.list" and call.node == "" and call.input == {}


def test_reading_past_the_end_of_a_file_is_the_end_not_a_failure(client: TestClient, vm) -> None:  # noqa: F811
    _, node = vm
    node.capability_answers["docker.logs"] = {
        "error": {"code": "invalid_args", "message": "docs/THEMES.md has only 67 lines"}
    }
    model = use(
        client,
        tool("vm-docker", "docker.logs", container="web", lines=100),
        finish("Read all of it."),
    )
    t = wait_for(client, start(client).json()["id"], "done")
    seen = _observations(model)[0]
    assert "end of file: docs/THEMES.md has 67 lines" in seen
    assert not (t["diagnosis"] or {}).get("failed_calls")


def test_a_table_nobody_asked_for_is_left_out() -> None:
    from topcoat_hub.agent_prompts import asks_for_table

    assert asks_for_table("Ziel: x\nErgebnisform: Aussage | Beleg")
    assert asks_for_table('When you are done, finish with a table: the field "table" holds')
    assert not asks_for_table("Was läuft auf vm-b?")


def test_empty_results_are_no_progress(client: TestClient, vm) -> None:  # noqa: F811
    # live 2026-11-20: a Development check searched for function names that do not exist, each
    # time a little differently; every empty search counted as progress and the run went on for
    # 49 steps
    _, node = vm
    node.capability_answers["docker.logs"] = {"lines": []}
    use(
        client,
        tool("vm-docker", "docker.logs", container="a", lines=5),
        tool("vm-docker", "docker.logs", container="b", lines=5),
        tool("vm-docker", "docker.logs", container="c", lines=5),
        tool("vm-docker", "docker.logs", container="d", lines=5),
        finish("Nothing found in the logs."),
        max_stalled_turns=3,
    )
    t = wait_for(client, start(client).json()["id"], "done")
    assert t["stop_reason"] == "no_progress"
    assert len(node.capability_calls) < 4


def test_a_check_whose_calls_bring_back_what_it_had_is_asked_for_its_answer(
    client: TestClient,
    vm,  # noqa: F811
) -> None:
    # live: after the hub's search the model searched variants of it, each marked "the same
    # result", until the time budget ended the run
    _, node = vm
    model = use(
        client,
        tool("vm-docker", "docker.logs", container="web", lines=3),
        tool("vm-docker", "docker.logs", container="web", lines=4),  # the same output again
        tool("vm-docker", "docker.logs", container="web", lines=5),  # and again: enough
        finish("The web container ran out of memory."),  # the turn without tools
        max_same_results=2,
    )
    t = wait_for(client, start(client).json()["id"], "done")
    assert len(node.capability_calls) == 3
    ask = next(str(c[-1]["content"]) for c in model.calls if "brought back" in str(c[-1]))
    assert "Your last 2 calls brought back what you already had ([E2] = [E1], [E3] = [E1])" in ask
    assert t["stop_reason"] in (None, "")  # the run answered; nothing was cut
    assert t["diagnosis"]["summary"] == "The web container ran out of memory."


def test_an_empty_result_does_not_end_the_count_and_a_new_one_does(
    client: TestClient,
    vm,  # noqa: F811
) -> None:
    _, node = vm
    node.capability_answers["docker.ps"] = {"items": []}
    use(
        client,
        tool("vm-docker", "docker.logs", container="web", lines=3),
        tool("vm-docker", "docker.logs", container="web", lines=4),  # same 1
        tool("vm-docker", "system.info"),  # something new: the count starts again
        tool("vm-docker", "docker.logs", container="web", lines=5),  # same 1
        tool("vm-docker", "docker.ps"),  # empty: not counted, the count goes on
        tool("vm-docker", "docker.logs", container="web", lines=6),  # same 2: enough
        finish(),
        max_same_results=2,
    )
    t = wait_for(client, start(client).json()["id"], "done")
    assert [c["capability"] for c in node.capability_calls][-1] == "docker.logs"
    assert len(node.capability_calls) == 6
    assert t["stop_reason"] in (None, "")


def test_no_answer_after_the_ask_is_a_stall(client: TestClient, vm) -> None:  # noqa: F811
    use(
        client,
        tool("vm-docker", "docker.logs", container="web", lines=3),
        tool("vm-docker", "docker.logs", container="web", lines=4),
        tool("vm-docker", "docker.logs", container="web", lines=5),
        tool("vm-docker", "docker.logs", container="web", lines=6),  # no finish at the ask
        max_same_results=2,
    )
    t = wait_for(client, start(client).json()["id"], "done")
    assert t["stop_reason"] == "no_progress"
    assert "same_results" not in t["diagnosis"]["summary"]  # an inner code, not for the card


def test_only_a_server_check_is_asked_for_its_answer_after_repeats() -> None:
    from types import SimpleNamespace

    from topcoat_hub.agent_loop import enough_seen

    def run(application, limit=2, seen=2, depth=None, stages=None):
        return SimpleNamespace(
            limits=SimpleNamespace(max_same_results=limit),
            caller=SimpleNamespace(application=application),
            research_depth=depth,
            stages=stages,
            same_results=["[E2] = [E1]"] * seen,
        )

    assert enough_seen(run(None)) and enough_seen(run("admin"))
    assert not enough_seen(run("admin", seen=1))
    assert not enough_seen(run("admin", limit=0))
    # a test run that fails the same way again is news in Development; research has its guard
    for application in ("dev", "project", "research"):
        assert not enough_seen(run(application))
    assert not enough_seen(run(None, depth="fast"))
    assert not enough_seen(run(None, stages=object()))


def test_a_part_shown_again_after_a_rewind_is_no_news() -> None:
    text = "a" * 3000
    kept = KeptOutput.kept(text, text[:1000] + _START_CUT, newest=False)
    assert kept.next_part(1000) and kept.last_new  # part 2: read for the first time
    assert kept.next_part(1000) and kept.last_new  # part 3
    assert kept.rewind()  # the result left the prompt and was shown again
    assert kept.next_part(1000) and not kept.last_new  # part 2 once more
    assert kept.next_part(1000) and not kept.last_new  # part 3 once more


def test_a_refused_repeat_counts_toward_the_answer(client: TestClient, vm) -> None:  # noqa: F811
    _, node = vm
    model = use(
        client,
        tool("vm-docker", "docker.logs", container="web", lines=3),
        tool("vm-docker", "docker.logs", container="web", lines=4),  # the same result
        tool("vm-docker", "docker.logs", container="web", lines=4),  # refused as a repeat
        finish("The web container ran out of memory."),
        max_same_results=2,
    )
    t = wait_for(client, start(client).json()["id"], "done")
    assert len(node.capability_calls) == 2
    ask = next(str(c[-1]["content"]) for c in model.calls if "brought back" in str(c[-1]))
    assert "([E2] = [E1], a repeat of [E2])" in ask
    assert t["stop_reason"] in (None, "")


def test_a_failed_call_asked_again_counts_toward_the_answer(
    client: TestClient,
    vm,  # noqa: F811
) -> None:
    # review of #574: a refused repeat of a failed call is a look the run already had
    _, node = vm
    node.capability_answers["docker.logs"] = {
        "error": {"code": "invalid_args", "message": "no container named ghost"}
    }
    model = use(
        client,
        tool("vm-docker", "docker.logs", container="ghost", lines=5),
        tool("vm-docker", "docker.logs", container="ghost", lines=5),  # refused: 1
        tool("vm-docker", "docker.logs", container="ghost", lines=5),  # refused: 2, enough
        finish("The container does not exist."),
        max_same_results=2,
    )
    t = wait_for(client, start(client).json()["id"], "done")
    assert len(node.capability_calls) == 1
    ask = next(str(c[-1]["content"]) for c in model.calls if "brought back" in str(c[-1]))
    assert "a repeat of a failed call, a repeat of a failed call" in ask
    assert t["stop_reason"] in (None, "")
