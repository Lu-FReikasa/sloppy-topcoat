"""The pipeline drafts and tests node/ too, and lets it leave only through a pull request (D155)."""

import json
from typing import Any

import pytest

from topcoat_hub import (
    code_symbols,
    draft_checks,
    failure_print,
    fix_steps,
    issue_fixes,
    issue_investigation,
)
from topcoat_hub.models import IssueFix

GO = """package reaper

import (
	"io"
)

// Settings of REAPER.ini.
type Settings struct {
	Theme string
}

const (
	maxInput = 1 << 20
)

// ParseSettings reads them.
func ParseSettings(r io.Reader) Settings {
	return Settings{}
}

func (s *Settings) Empty() bool { return s.Theme == "" }
"""


def test_go_files_have_named_places() -> None:
    found = {s.name: (s.start, s.end) for s in code_symbols.symbols("node/a.go", GO)}
    assert found["imports"] == (2, 5)
    assert found["Settings"] == (6, 10)
    assert found["maxInput"] == (12, 13)
    assert found["ParseSettings"] == (15, 19)
    assert found["Settings.Empty"] == (20, 21)


def test_a_go_declaration_is_found_whole() -> None:
    """Its end decides what a step replaces and where "after" puts new code."""
    text = """package x

func Long(
\ta int,
) error {
\treturn nil
}

const sample = `{
}
func inText() {
}
`

var names = []string{"a", // it's `quoted`
\t"b"}

var (
\tone = map[string]int{
\t\t"a": 1,
\t}
\ttwo = 2
)

func Short() int { return 1 }
func Next() {}
"""
    found = {s.name: (s.start, s.end) for s in code_symbols.symbols("node/x.go", text)}
    assert found.pop("imports") == (0, 1)
    assert found == {
        "Long": (2, 7),
        "sample": (8, 13),
        "names": (14, 16),
        "one": (18, 21),
        "two": (21, 22),
        "Short": (24, 25),
        "Next": (25, 26),
    }


def test_a_node_path_is_inside_with_its_test() -> None:
    assert issue_fixes._path_ok("node/internal/reaper/parse.go")
    assert not issue_fixes._path_ok("desktop/src-tauri/src/main.rs")
    test = "node/internal/reaper/parse_test.go"
    assert draft_checks.is_test_file(test) and fix_steps._is_test_file(test)
    assert fix_steps.nearest_tests("node/internal/reaper/parse.go") == [test]
    assert issue_investigation.outside_part(["node/a.go"], {"node/a.go": "x"}) == ""


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("taken", "free"),
    [
        ("node/internal/a/parse_test.go", "node/internal/a/parse_2_test.go"),
        # the system stays at the end: Go reads it there
        ("node/internal/a/list_windows_test.go", "node/internal/a/list_2_windows_test.go"),
    ],
)
async def test_a_taken_go_test_name_gives_one_go_runs(taken: str, free: str) -> None:
    async def read(paths: list[str]) -> dict[str, str | None]:
        return {p: "package a\n" if p == taken else None for p in paths}

    # a file a draft gives as new, or one too large to show whole, gets a name beside it
    assert (await fix_steps.free_test_path(taken, read, extend=False))[0] == free
    # a small one takes the new test in
    assert (await fix_steps.free_test_path(taken, read))[0] == taken


@pytest.mark.asyncio
async def test_the_step_that_writes_a_go_test_is_told_about_go() -> None:
    step: dict[str, Any] = {"path": "node/a/x.go", "symbol": "ParseSettings", "do": "check"}
    test = {"path": "node/a/x_2_test.go", "do": "an empty file gives no theme"}
    plan, problems = fix_steps.parse_plan(
        json.dumps({"summary": "s", "steps": [step], "test": test})
    )
    assert plan is not None, problems
    text = fix_steps.test_step_text(plan, 2)
    assert "func Test" in text and "pytest" not in text and "topcoat_hub" not in text

    async def read(paths: list[str]) -> dict[str, str | None]:
        return {p: "package reaper\n\nfunc helper() {}\n" for p in paths if p == "node/a/x_test.go"}

    shown = await fix_steps.test_context(plan, {"node/a/x.go": GO}, read)
    assert "func ParseSettings(r io.Reader) Settings {" in shown and "func helper()" in shown
    assert "tests.<name>" not in shown


def _plan(paths: list[str], test: str) -> str:
    steps = [{"path": p, "where": "file", "do": "write it"} for p in paths]
    return json.dumps({"steps": steps, "test": {"path": test, "do": "the parser reads it"}})


@pytest.mark.parametrize(
    ("paths", "test", "ok"),
    [
        (["node/internal/x/parse.go"], "hub/tests/test_parse.py", False),
        (["node/internal/x/parse.go", "docs/X.md"], "hub/tests/test_parse.py", False),
        (["node/internal/x/parse.go"], "node/internal/x/parse_test.go", True),
        # the hub reads the protocol too: a change of both may be tested on the hub
        (["node/internal/x/parse.go", "proto/x.json"], "hub/tests/test_parse.py", True),
    ],
)
def test_a_change_of_go_code_alone_is_tested_in_go(paths: list[str], test: str, ok: bool) -> None:
    plan, problems = fix_steps.parse_plan(_plan(paths, test))
    assert (plan is not None) == ok, problems
    if not ok:
        assert "_test.go" in problems[0]


def test_a_go_test_among_the_steps_replaces_a_python_test() -> None:
    plan, problems = fix_steps.parse_plan(
        _plan(["node/internal/x/parse.go", "node/internal/x/parse_test.go"], "hub/tests/test_p.py")
    )
    assert plan is not None, problems
    assert plan.test_path == "node/internal/x/parse_test.go" and len(plan.steps) == 1


def test_the_parts_that_guard_a_node_are_named_on_the_card() -> None:
    diff = "diff --git a/{0} b/{0}\n"
    for path in (
        "node/internal/tools/cap_new.go",
        "node/internal/winreg/list.go",
        "node/internal/providers/capability/registry.go",
        "node/Makefile",
    ):
        assert issue_fixes.core_paths(diff.format(path)) == [path]
    assert issue_fixes.core_paths(diff.format("node/internal/gguf/parse.go")) == []


def test_only_plain_paths_and_readable_headers_get_through() -> None:
    assert not issue_fixes._path_ok("node/internal/pairing/neu_\u00fc.go")
    assert not issue_fixes._path_ok("hub/a b.py")
    for header in (
        'diff --git "a/hub/x\\303.py" "b/hub/x\\303.py"\n',
        "diff --git a/hub/a b.py b/hub/a b.py\n",
    ):
        assert issue_fixes.overlay_patch(header)[2]


def test_the_overlay_refuses_node_files() -> None:
    diff = "diff --git a/node/internal/reaper/a.go b/node/internal/reaper/a.go\n"
    assert issue_fixes.overlay_patch(diff)[2] == ["node/internal/reaper/a.go"]


def test_a_node_draft_passes_only_with_the_nodes_own_line() -> None:
    node, hub, proto = ["node/a.go"], ["hub/a.py"], ["proto/a.json"]
    ok = "1 passed\n=== node: ok\n"
    red = "1 passed\n=== node: failed\n"
    assert issue_fixes.node_problem(node, ok) == ""
    assert "did not run" in issue_fixes.node_problem(node, "1 passed\n")
    assert "failed" in issue_fixes.node_problem(node, red)
    assert "failed" in issue_fixes.node_problem(proto, red)
    assert issue_fixes.node_problem(proto, "1 passed\n") == ""
    assert issue_fixes.node_problem(hub, red) == ""


def test_the_nodes_part_stays_when_the_web_part_is_cut_away() -> None:
    log = f"{issue_fixes.WEB_MARK}\nweb line\n=== node: gofmt, vet, test\n--- FAIL: TestX\n"
    assert "--- FAIL: TestX" in issue_fixes.without_web(log)
    assert "web line" not in issue_fixes.without_web(log)


def test_two_red_go_tests_are_two_failures() -> None:
    def printed(name: str) -> str:
        log = f"--- FAIL: {name} (0.00s)\n    a_test.go:7: got 1\n=== node: failed\n"
        return failure_print.fingerprint("the node's checks failed", log)

    assert printed("TestA") != printed("TestB")
    assert "TestA" in printed("TestA")
    broken = failure_print.fingerprint("w", "internal/x/a.go:3:5: undefined: y\n")
    assert "undefined: y" in broken


def test_which_fixes_pull_fixes_is_given() -> None:
    node = [{"path": "node/internal/gguf/a.go", "content": ""}]
    whole = IssueFix(edits=[], files=node, tests={})
    assert issue_fixes.pullable(whole)
    assert issue_fixes._new_node_files(whole) == ["node/internal/gguf/a.go"]
    cut = IssueFix(edits=[], files=node, tests={"notes": ["the diff was cut"]})
    assert issue_fixes.pullable(cut)  # the script names it and makes no branch
    assert not issue_fixes.pullable(IssueFix(edits=[{"path": "hub/a.py"}], files=[], tests={}))
