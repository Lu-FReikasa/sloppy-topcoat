"""The fingerprint of a failed fix (failure_print.py, plan step 1.13): the same failure in two
runs gives the same print although numbers, ids and paths differ; another failure does not."""

from types import SimpleNamespace
from typing import Any

from topcoat_hub import failure_print as fp
from topcoat_hub import issue_fixes

RUN_A = """\
hub/tests/test_chat_review.py::test_pick F
E       AssertionError: assert 3 == 2
E        +  where 3 = len([...])
=========================== short test summary info ============================
FAILED hub/tests/test_chat_review.py::test_pick[gpt-oss-1] - AssertionError: assert 3 == 2
1 failed, 3541 passed in 102.31s
"""

RUN_B = """\
/work/copy-8f3a9c/hub/tests/test_chat_review.py::test_pick F
E       AssertionError: assert 4 == 2
=========================== short test summary info ============================
FAILED hub/tests/test_chat_review.py::test_pick[gpt-oss-2] - AssertionError: assert 4 == 2
1 failed, 3542 passed in 98.10s
"""

OTHER = """\
E       KeyError: 'family'
FAILED hub/tests/test_chat_review.py::test_pick - KeyError: 'family'
"""


def test_the_same_failure_gives_the_same_print_across_runs() -> None:
    a = fp.fingerprint("the tests ended failed", RUN_A)
    assert a == fp.fingerprint("the tests ended failed", RUN_B)
    assert a.startswith("AssertionError | test_chat_review.py::test_pick | ")
    assert "3" not in a and "hub/tests" not in a


def test_another_failure_gives_another_print() -> None:
    assert fp.fingerprint("x", RUN_A) != fp.fingerprint("x", OTHER)
    assert fp.fingerprint("x", OTHER).startswith("KeyError | ")


def test_a_refused_draft_is_printed_by_its_reason() -> None:
    why = "die Edits passen nicht zum Code: edit 2 (hub/src/topcoat_hub/x.py): the old text at 41"
    again = "die Edits passen nicht zum Code: edit 2 (hub/src/topcoat_hub/x.py): the old text at 57"
    assert fp.fingerprint(why) == fp.fingerprint(again)
    assert fp.fingerprint(why) != fp.fingerprint("the draft has no JSON object")


def test_web_failures_are_printed_too() -> None:
    log = "src/project/Panel.tsx(12,3): error TS2304: Cannot find name 'foo'.\n"
    assert fp.fingerprint("x", log).startswith("TS2304 | ")
    vitest = " FAIL  src/project/Panel.test.tsx > panel > shows the count\nAssertionError: x\n"
    assert "Panel.test.tsx > panel > shows the count" in fp.fingerprint("x", vitest)


def test_eslint_and_unknown_logs_are_printed_by_their_error_line() -> None:
    """Live 2026-11-25: a red web lint printed only "the tests ended failed", which would make two
    different red runs look the same."""
    lint = (
        "3734 passed, 6 skipped in 483.74s\n/w/web/src/project/ProjectPage.tsx\n"
        "  425:5  error  Error: Calling setState synchronously within an effect  "
        "react-hooks/set-state-in-effect\n✖ 1 problem (1 error, 0 warnings)\n"
    )
    a = fp.fingerprint("the tests ended failed", lint)
    assert a.startswith("react-hooks/set-state-in-effect |") and "setState" in a
    other = "  12:1  error  'x' is defined but never used  no-unused-vars\n"
    assert fp.fingerprint("the tests ended failed", other) != a
    odd = "step 3\nbuild error: module not found\n"
    assert "module not found" in fp.fingerprint("the tests ended failed", odd)


def test_the_diff_of_gofmt_is_not_the_error() -> None:
    """The workshop prints it under a red node part; Go code says "error" often."""
    why = "the node's checks failed"
    head = "gofmt: internal/x/p.go is not formatted (its layout, not its code)\n"
    one = fp.fingerprint(why, head + "gofmt| +\treturn error(nil)\n=== node: failed\n")
    assert one == fp.fingerprint(why, head + "gofmt| +\tvar e *net.OpError\n=== node: failed\n")
    assert "return" not in one and why in one


def test_repeats_counts_the_newest_equal_prints() -> None:
    assert fp.repeats([]) == 0
    assert fp.repeats(["a"]) == 1
    assert fp.repeats(["a", "a", "b", "a"]) == 2


def test_the_spot_is_the_files_the_failure_names() -> None:
    paths = ["hub/src/topcoat_hub/chat_review.py", "hub/tests/test_chat_review.py"]
    assert fp.spot_paths(paths, "failed", RUN_A) == ["hub/tests/test_chat_review.py"]
    assert fp.spot_paths(paths, "failed", "no names here") == paths
    edits = [{"path": paths[0], "old": "a", "new": "b"}, {"path": paths[1], "old": "c", "new": "d"}]
    only_test = fp.at_spot(edits, [], [paths[1]])
    assert only_test == {("edit", paths[1], "c", "d")}


def test_a_captured_log_record_is_not_a_red_test() -> None:
    log = (
        "ERROR [topcoat_hub.issue_fixes] fix 9063: applying failed\n"
        "FAILED tests/test_a.py::test_b - KeyError: 'x'\n"
    )
    assert "test_a.py::test_b" in fp.fingerprint("the tests ended failed", log)


def _draft(new: str, why: str, output: str = "") -> SimpleNamespace:
    edits = [{"path": "hub/x.py", "old": "a", "new": new}] if new else []
    tests = {"output": output} if output else None
    return SimpleNamespace(edits=edits, files=[], error=why, tests=tests)


def test_a_repair_makes_no_headway_with_the_same_draft_or_the_same_refusal() -> None:
    red = _draft("b", "the tests ended failed", "E   KeyError: 'k'\n")
    assert fp.no_headway([red]) is None
    unchanged = _draft("b", "die Reparatur passte zweimal nicht: x", "E   KeyError: 'k'\n")
    assert "are the same" in str(fp.no_headway([unchanged, red]))
    # red tests all end with one sentence: other values are headway, left to repeats; the very
    # same values after a change are none
    assert fp.no_headway([_draft("c", red.error, "E   KeyError: 'm'\n"), red]) is None
    assert "same values" in str(fp.no_headway([_draft("c", red.error, "E   KeyError: 'k'\n"), red]))
    silent = _draft("c", red.error, "1 failed\n")  # no value named: nothing to compare
    assert fp.no_headway([silent, _draft("b", red.error, "1 failed\n")]) is None

    refused = _draft("b", "passt nicht: hub/x.py:3: f() misses a; hub/x.py:9: f is defined 3 times")
    moved = _draft("c", "passt nicht: hub/x.py:5: f() misses a; hub/x.py:12: f is defined 3 times")
    assert "the same reason: passt nicht" in str(fp.no_headway([moved, refused]))
    fewer = _draft("d", "passt nicht: hub/x.py:5: f() misses a; hub/x.py:12: f is defined 2 times")
    assert fp.no_headway([fewer, moved]) is None
    # answers in the wrong form hold no draft: they are compared by their reason
    assert fp.no_headway([_draft("", "form: cut"), _draft("", "form: no path")]) is None
    assert fp.no_headway([_draft("", "form: cut"), _draft("", "form: cut")])


def test_a_second_place_named_in_a_refusal_may_move_too() -> None:
    def refused(new: str, name: str, at: str, also: str) -> SimpleNamespace:
        return _draft(new, f"passt nicht: hub/x.py:{at}: {name} is defined 2 times, also at {also}")

    old = refused("b", "f", "9", "x.py:4; keep one")
    assert fp.no_headway([refused("c", "f", "12:3", "x.py:7; keep one"), old])
    assert fp.no_headway([refused("c", "g", "9", "x.py:4; keep one"), old]) is None
    assert fp.no_headway([refused("c", "f", "9", "y.py:4; keep one"), old]) is None


def test_a_round_no_model_answered_is_not_counted_until_a_second_one_follows() -> None:
    red = _draft("b", "the tests ended failed", "E   KeyError: 'k'\n")
    silent = _draft("b", fp.NO_ANSWER + "the node is away", "E   KeyError: 'k'\n")
    assert fp.judged([silent, red]) == [red] == fp.judged([red, silent])
    assert fp.judged([silent, silent, red]) == [silent, silent, red]
    assert fp.judged([]) == []


def test_a_repair_whose_values_change_every_round_is_moving() -> None:
    def red(share: str) -> Any:
        log = f"AssertionError: share of pictures on the edge\nseen| {share} of 260 pictures\n"
        return SimpleNamespace(tests={"output": log}, error="the tests ended failed")

    assert "share of pictures on the edge" in fp.of_fix(red("192"))
    assert fp.moving([red("148"), red("183"), red("192")])
    assert not fp.moving([red("192"), red("183"), red("192")])
    assert not fp.moving([SimpleNamespace(tests={}, error="x")] * 3)


def test_a_long_log_keeps_the_name_of_every_red_web_test() -> None:
    picture = "seen| box 44x16\n" + "seen| ####\n" * 300
    log = "".join(
        f" FAIL  src/a.test.tsx > {name}\nAssertionError: {name} touches the edge\n{picture}"
        for name in ("torus", "cube")
    )
    kept = issue_fixes.kept_log(log)
    assert "src/a.test.tsx > torus" in kept and "cube touches the edge" in kept
    assert len(kept) < issue_fixes.KEPT_LOG + issue_fixes.KEPT_HEADS + 100
    assert "torus" in fp.of_fix(SimpleNamespace(tests={"output": kept}, error="x"))
    assert issue_fixes.kept_log("short") == "short"
