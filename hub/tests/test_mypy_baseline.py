"""The hub's mypy baseline (scripts/mypy_baseline.py): only errors beyond the listed ones fail."""

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "mypy_baseline.py"
spec = importlib.util.spec_from_file_location("mypy_baseline", SCRIPT)
assert spec is not None and spec.loader is not None
mb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mb)

A = 'src/topcoat_hub/a.py:10: error: Item "None" of "X | None" has no attribute "y"  [union-attr]'
A_MOVED = A.replace(":10:", ":42:")
B = 'src/topcoat_hub/b.py:3: error: Name "z" already defined on line 1  [no-redef]'


@pytest.fixture
def baseline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "mypy-baseline.txt"
    monkeypatch.setattr(mb, "BASELINE", path)
    return path


def mypy_says(monkeypatch: pytest.MonkeyPatch, *lines: str) -> None:
    out = [*lines, f"Found {len(lines)} errors"] if lines else ["Success: no issues found"]
    monkeypatch.setattr(mb, "run_mypy", lambda: (1 if lines else 0, out))


def test_the_key_has_no_line_number() -> None:
    assert mb.key(A) == mb.key(A_MOVED)
    assert (
        mb.key(A)
        == 'src/topcoat_hub/a.py: [union-attr] Item "None" of "X | None" has no attribute "y"'
    )
    assert mb.key("src/x.py:1: note: see here") is None


def test_listed_errors_pass_even_when_moved_and_new_ones_fail(
    baseline: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    mypy_says(monkeypatch, A)
    assert mb.main(["--update"]) == 0
    mypy_says(monkeypatch, A_MOVED)
    assert mb.main([]) == 0
    mypy_says(monkeypatch, A_MOVED, A, B)  # a second A and a B: both new
    capsys.readouterr()
    assert mb.main([]) == 1
    out = capsys.readouterr().out
    assert B in out and out.count("a.py") == 1


def test_fixed_errors_pass_and_are_reported(
    baseline: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    baseline.write_text(f"{mb.key(A)}\n{mb.key(B)}\n", encoding="utf-8")
    mypy_says(monkeypatch)
    assert mb.main([]) == 0
    assert "2 listed errors are gone" in capsys.readouterr().out


def test_a_mypy_that_crashes_is_not_a_pass(baseline: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    baseline.write_text("", encoding="utf-8")
    monkeypatch.setattr(mb, "run_mypy", lambda: (2, ["mypy: error: bad config"]))
    assert mb.main([]) == 2


def test_the_key_hides_line_numbers_in_the_message_and_windows_paths() -> None:
    moved = B.replace("line 1", "line 7")
    windows = B.replace("src/topcoat_hub/", "src\\topcoat_hub\\")
    assert mb.key(B) == mb.key(moved) == mb.key(windows)
    assert mb.key(B) == 'src/topcoat_hub/b.py: [no-redef] Name "z" already defined on line N'


def test_an_error_line_the_pattern_cannot_read_is_not_a_pass(
    baseline: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    baseline.write_text(f"{mb.key(A)}\n", encoding="utf-8")
    odd = 'src/topcoat_hub/c.py: error: Duplicate module named "c"'
    monkeypatch.setattr(mb, "run_mypy", lambda: (1, [A, odd, "Found 2 errors"]))
    assert mb.main([]) == 2
