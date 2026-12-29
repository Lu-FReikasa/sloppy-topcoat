"""The workshop image's test script (deploy/workshop/pytest/run-tests.sh) with stand-ins for the
interpreter, npm and PostgreSQL: which checks run, and what the hub makes of the output (#981)."""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from topcoat_hub import fix_repair, known_red
from topcoat_hub import issue_fixes as fx

SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "workshop" / "pytest" / "run-tests.sh"
TS = "src/lib/i18n.ts(3,1): error TS2769: No overload matches this call."
LINT = "3:1  error  x is never used"

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the script runs in a Linux container")


def _program(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)


class Image:
    """The container's paths below one folder."""

    def __init__(self, root: Path) -> None:
        self.root = root
        for d in ("work/hub/src/topcoat_hub", "work/hub/tests", "work/hub/scripts", "work/web",
                  "work/proto", "opt/web/node_modules/pkg", "tmp"):  # fmt: skip
            (root / d).mkdir(parents=True)
        for f in ("hub/pyproject.toml", "hub/scripts/mypy_baseline.py", "web/package.json"):
            (root / "work" / f).write_text("{}", encoding="utf-8")
        for name in ("initdb", "pg_ctl", "createdb"):
            _program(root / "pg/16/bin" / name, "exit 0")
        self.python()
        self.npm()

    def python(self, *, ruff: int = 0, tests: str = "3 passed in 1.0s", rc: int = 0) -> None:
        _program(
            self.root / "opt/venv/bin/python",
            f'case "$2" in ruff) exit {ruff} ;; pytest) echo "{tests}"; exit {rc} ;; esac',
        )

    def npm(self, *, lint: int = 0, typecheck: int = 0) -> None:
        _program(
            self.root / "bin/npm",
            f'case "$*" in *lint) [ {lint} = 0 ] || echo "{LINT}"; exit {lint} ;; '
            f'*typecheck) [ {typecheck} = 0 ] || echo "{TS}"; exit {typecheck} ;; '
            'test) echo "web tests ran" ;; esac',
        )

    def go(self, *, unformatted: str = "", tests: int = 0, diff: str = "+\treturn error") -> None:
        """A node/ folder, and stand-ins for ``go`` and ``gofmt``."""
        (self.root / "work/node").mkdir(parents=True, exist_ok=True)
        (self.root / "work/node/go.mod").write_text("module x", encoding="utf-8")
        _program(
            self.root / "go/bin/go",
            f'[ "$1" = test ] || exit 0; [ {tests} = 0 ] && echo "ok x" || '
            f'echo "    p_test.go:3: boom"; exit {tests}',
        )
        _program(
            self.root / "go/bin/gofmt",
            f'case "$1" in -l) printf "%s" "{unformatted}" ;; -d) echo "{diff}"; '
            # like the real one when there is something to change
            "exit 1 ;; esac",
        )

    def run(self, *args: str) -> tuple[int, str]:
        text = SCRIPT.read_text(encoding="utf-8").replace("/usr/lib/postgresql", "/pg")
        text = re.sub(r"(?<![\w/$}\"])/(work|opt|tmp|pg)\b", rf"{self.root}/\1", text)
        text = re.sub(r"(?m)^export LD_PRELOAD=.*$", "", text)
        text = text.replace("/usr/local/go/bin", f"{self.root}/go/bin")
        script = self.root / "run.sh"
        script.write_text(text, encoding="utf-8")
        done = subprocess.run(
            [shutil.which("sh") or "/bin/sh", str(script), "-q", *args],
            capture_output=True,
            text=True,
            timeout=60,
            env={
                "PATH": f"{self.root}/bin:{os.environ['PATH']}",
                "WORKSHOP_PYTEST_WORKERS": "1",
            },
        )
        return done.returncode, done.stdout


@pytest.fixture
def image(tmp_path: Path) -> Image:
    return Image(tmp_path)


def test_a_green_run_goes_through_all_checks(image: Image) -> None:
    rc, out = image.run()
    assert rc == 0, out
    assert "3 passed" in out and "web tests ran" in out and fx.WEB_GATE_FAILED not in out


def test_a_red_web_gate_leaves_the_hub_its_checks_and_the_run_red(image: Image) -> None:
    image.npm(typecheck=2)
    rc, out = image.run()
    assert rc == 2
    assert out.index(fx.WEB_GATE_FAILED) < out.index("=== hub gate") < out.index("3 passed")
    assert "web tests ran" not in out
    # what the hub reads from it: the hub passed, the web part alone is red, named by its error
    assert TS in (fx.web_only_failure(out[-6000:]) or "")


def test_a_red_lint_does_not_hide_a_type_error_and_stays_red_alone(image: Image) -> None:
    image.npm(lint=1, typecheck=2)
    rc, out = image.run()
    gate = out[: out.index(fx.WEB_GATE_FAILED)]
    assert rc != 0 and LINT in gate and TS in gate
    image.npm(lint=1)
    rc, out = image.run()
    assert rc == 1 and fx.WEB_GATE_FAILED in out and "web tests ran" not in out


def test_the_hub_part_of_a_red_run_names_no_web_fault(image: Image) -> None:
    image.npm(typecheck=2)
    image.python(tests="FAILED tests/test_x.py::test_a - assert 1 == 2\n1 failed", rc=1)
    rc, out = image.run()
    assert rc == 1 and fx.web_only_failure(out) is None
    left = fx.without_web(out)
    assert "TS2769" in out and "TS2769" not in left and "=== web" not in left
    assert left.count("FAILED tests/test_x.py::test_a") == 2  # the tests', and said again
    image.python(ruff=1)
    rc, out = image.run()
    assert rc == 65 and "=== hub gate" in fx.without_web(out)


def test_a_quick_check_of_a_test_file_runs_no_web_gate(image: Image) -> None:
    image.npm(typecheck=2)
    rc, out = image.run("tests/test_x.py")
    assert rc == 0 and "3 passed" in out and "TS2769" not in out


def test_a_red_run_says_why_so_that_two_runs_can_be_compared(image: Image) -> None:
    """The real pytest: the words of the summary are the same, the error behind them is not."""
    _program(
        image.root / "opt/venv/bin/python",
        f'case "$2" in ruff) exit 0 ;; pytest) exec "{sys.executable}" "$@" ;; esac',
    )
    work = image.root / "work/hub"
    (work / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    test = work / "tests/test_a_file_with_a_rather_long_name.py"

    def suite(got: int, *args: str) -> str:
        test.write_text(
            "def test_ok() -> None:\n    pass\n\n\n"
            "def test_the_answer_of_the_hub_is_the_one_the_person_waits_for() -> None:\n"
            f"    got = {got}\n    assert got == 200, 'the hub said something else'\n",
            encoding="utf-8",
        )
        rc, out = image.run(*args)
        assert rc == 1, out
        # what is kept when the web part pushes the summary out
        return out[out.index("=== hub failures (again)") :]

    draft, live = suite(500), suite(500, f"tests/{test.name}")
    red = known_red.red_tests(draft)
    assert list(red.values()) == ["AssertionError: the hub said something else"]
    assert known_red.red_tests(live) == red and not known_red.new_errors(draft, live)
    other = suite(503)
    assert known_red.red_tests(other) == red and known_red.new_errors(other, live)


def test_an_unformatted_go_file_is_named_and_hides_no_test(image: Image) -> None:
    image.go(unformatted="internal/x/p_test.go", tests=1)
    # the node's part is read from the last line, not from the exit code
    _, out = image.run()
    assert out.rstrip().endswith(fx.NODE_FAILED), out
    # the run goes on to the tests, and the short list at the end says both
    again = out[out.index("=== node failures (again)") :]
    assert "gofmt: internal/x/p_test.go is not formatted" in again
    assert "p_test.go:3: boom" in again
    assert "gofmt| +\treturn error" in again
    # and the repair is told all three; a line of Go in the diff does not stand for the failure
    told = fix_repair.failure_text("red", out)
    assert "gofmt: internal/x/p_test.go is not formatted" in told
    assert "p_test.go:3: boom" in told and "gofmt| +\treturn error" in told


def test_a_long_gofmt_diff_does_not_push_out_what_the_tests_said(image: Image) -> None:
    long = "\n".join(f"+\tcase{n} := {'x' * 150}" for n in range(60))
    image.go(unformatted="internal/x/p_test.go", tests=1, diff=long)
    _, out = image.run()
    again = out[out.index("=== node failures (again)") :]
    assert "gofmt| +\tcase0 " in again and len(again) < 3000
    # last, because of a long text the end is what is kept
    assert again.index("gofmt| ") < again.index("p_test.go:3: boom")


def test_an_unformatted_go_file_alone_still_fails_the_node(image: Image) -> None:
    image.go(unformatted="internal/x/p.go")
    _, out = image.run()
    assert out.rstrip().endswith(fx.NODE_FAILED), out


def test_formatted_go_code_with_green_tests_passes(image: Image) -> None:
    image.go()
    rc, out = image.run()
    assert rc == 0 and out.rstrip().endswith(fx.NODE_OK), out


def test_a_change_of_the_gui_alone_runs_the_hub_tests_that_read_it(image: Image) -> None:
    (image.root / "work/hub/tests/test_gui_readers.py").write_text(
        'READERS = (\n    "test_hub_texts.py",\n    "test_theme_lint.py",\n)\n', encoding="utf-8"
    )
    image.go()
    _program(
        image.root / "opt/venv/bin/python",
        'case "$2" in pytest) echo "ran $*"; echo "3 passed in 1.0s" ;; esac',
    )
    rc, out = image.run(fx.GUI_TESTS)
    assert rc == 0, out
    assert fx.GUI_MARK in out and "web tests ran" in out
    assert "tests/test_hub_texts.py tests/test_theme_lint.py" in out
    assert "=== node" not in out
