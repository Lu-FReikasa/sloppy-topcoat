"""scripts/dev/remote-ci.sh with stand-ins for ssh, scp and Docker: with nothing to do it says so,
instead of ending without a word (``set -e`` and a ``grep`` that finds nothing) or
running everything."""

import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts" / "dev"

STAND_INS = {
    # the "test machine" is a second home folder on this one
    "ssh": 'while [ "$1" = -o ]; do shift 2; done; shift; HOME="$FAKE_HOME" exec bash -c "$*"',
    "scp": "exit 0",
    # only the emptying of the old tree has an effect here
    "docker": 'case "$*" in *"rm -rf /w/src"*) rm -rf "$FAKE_HOME"/tc-ci/{src,manifest} ;; esac',
    # every test, lint and format run goes through it: what would run is written down
    "systemd-inhibit": 'printf "%s\\n" "$*" >> "$RAN"',
}

Run = Callable[[str], tuple[subprocess.CompletedProcess[str], str]]


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A checkout that is exactly origin/main."""
    root = tmp_path / "checkout"
    for name in ("hub/src/topcoat_hub/pools.py", "hub/tests/test_pools.py", "web/a.ts"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("a = 1\n")
    (root / "scripts" / "dev").mkdir(parents=True)
    shutil.copy(SCRIPTS / "remote-ci.sh", root / "scripts" / "dev")
    git(tmp_path, "init", "-q", "-b", "main", str(root))
    for k, v in (("user.name", "Test"), ("user.email", "test@example.invalid")):
        git(root, "config", k, v)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    return root


@pytest.fixture
def run(repo: Path, tmp_path: Path) -> Run:
    """Calls the script in one mode; gives its result and what the machine was asked to run."""
    bin_dir, home, ran = tmp_path / "bin", tmp_path / "home", tmp_path / "ran"
    bin_dir.mkdir()
    home.mkdir()
    for name, body in STAND_INS.items():
        (bin_dir / name).write_text(f"#!/usr/bin/env bash\n{body}\n")
        (bin_dir / name).chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith("TOPCOAT_")} | {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "TOPCOAT_CI_HOST": "ci.example.lan",
        "FAKE_HOME": str(home),
        "RAN": str(ran),
    }

    def call(mode: str) -> tuple[subprocess.CompletedProcess[str], str]:
        ran.write_text("")
        script = repo / "scripts" / "dev" / "remote-ci.sh"
        done = subprocess.run(
            ["bash", str(script), mode], env=env, capture_output=True, text=True, timeout=60
        )
        return done, ran.read_text()

    return call


@pytest.mark.parametrize("change", [None, "web/a.ts"])
@pytest.mark.parametrize(
    ("mode", "says"),
    [("changed", "nothing under hub/ changed"), ("fmt", "no changed Python files")],
)
def test_with_nothing_to_do_it_says_so_and_runs_nothing(
    repo: Path, run: Run, mode: str, says: str, change: str | None
) -> None:
    if change:
        (repo / change).write_text("a = 2\n")
    done, ran = run(mode)
    assert done.returncode == 0, done.stderr
    assert says in done.stdout
    assert ran == ""


def test_changed_runs_the_tests_of_the_changed_files_once(repo: Path, run: Run) -> None:
    for name in ("hub/src/topcoat_hub/pools.py", "hub/tests/test_pools.py"):
        (repo / name).write_text("a = 2\n")
    done, ran = run("changed")
    assert done.returncode == 0, done.stderr
    assert ran.split("remote-hub-tests.sh")[1].split() == ["tests/test_pools.py"]


def test_changed_runs_everything_when_no_test_has_the_name(repo: Path, run: Run) -> None:
    (repo / "hub/src/topcoat_hub/other.py").write_text("a = 1\n")
    done, ran = run("changed")
    assert done.returncode == 0, done.stderr
    assert "running everything" in done.stdout
    assert ran.split("remote-hub-tests.sh")[1].split() == []


def test_fmt_formats_what_is_left_when_the_last_changed_file_is_deleted(
    repo: Path, run: Run
) -> None:
    run("reset")  # the machine has the whole tree, as after any earlier run
    (repo / "hub/src/topcoat_hub/pools.py").write_text("a = 2\n")
    (repo / "hub/tests/test_pools.py").unlink()
    done, ran = run("fmt")
    assert done.returncode == 0, done.stderr
    assert "formatted: src/topcoat_hub/pools.py" in done.stdout
    assert "ruff format src/topcoat_hub/pools.py" in ran


@pytest.mark.parametrize("mode", ["reset", "changed"])
def test_the_first_run_ships_the_tree_without_a_file_deleted_but_not_staged(
    repo: Path, run: Run, tmp_path: Path, mode: str
) -> None:
    (repo / "web/a.ts").unlink()
    done, _ = run(mode)
    assert done.returncode == 0, done.stderr
    shipped = tmp_path / "home" / "tc-ci" / "src"
    assert (shipped / "hub/src/topcoat_hub/pools.py").exists()
    assert not (shipped / "web/a.ts").exists()


def test_a_file_that_reached_main_since_the_last_run_is_shipped(
    repo: Path, run: Run, tmp_path: Path
) -> None:
    """The delta is against origin/main: a merge there changes files the delta does not name."""
    run("reset")
    (repo / "hub/src/topcoat_hub/pools.py").write_text("a = 3\n")
    (repo / "web/a.ts").unlink()
    git(repo, "commit", "-q", "-a", "-m", "merged")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    done, _ = run("changed")
    assert done.returncode == 0, done.stderr
    shipped = tmp_path / "home" / "tc-ci" / "src"
    assert (shipped / "hub/src/topcoat_hub/pools.py").read_text() == "a = 3\n"
    assert not (shipped / "web/a.ts").exists()


@pytest.mark.parametrize("run_before_the_merge", [True, False])
def test_a_file_renamed_on_main_has_only_its_new_name_after_the_merge(
    repo: Path, run: Run, tmp_path: Path, run_before_the_merge: bool
) -> None:
    """A run before the merge notes the new origin/main while the host has only the old name."""
    run("reset")
    git(repo, "checkout", "-q", "-b", "feature")
    git(repo, "mv", "web/a.ts", "web/b.ts")
    git(repo, "commit", "-q", "-m", "renamed on main")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "reset", "-q", "--hard", "main")
    if run_before_the_merge:
        run("changed")
    git(repo, "merge", "-q", "origin/main")
    done, _ = run("changed")
    assert done.returncode == 0, done.stderr
    shipped = tmp_path / "home" / "tc-ci" / "src"
    assert (shipped / "web/b.ts").exists()
    assert not (shipped / "web/a.ts").exists()


def test_a_fetch_during_a_run_does_not_hide_what_it_brought(
    repo: Path, run: Run, tmp_path: Path
) -> None:
    run("reset")
    git(repo, "checkout", "-q", "-b", "feature")
    (repo / "hub/src/topcoat_hub/pools.py").write_text("a = 3\n")
    git(repo, "commit", "-q", "-a", "-m", "new on main")
    git(repo, "tag", "new-main")
    git(repo, "reset", "-q", "--hard", "main")
    (repo / "web/a.ts").write_text("a = 2\n")  # something to ship, so that there is an upload
    ssh = tmp_path / "bin" / "ssh"
    plain = ssh.read_text()
    fetch = f'git -C "{repo}" update-ref refs/remotes/origin/main new-main'
    ssh.write_text(plain.replace("\n", f'\ncase "$*" in *"tar -x"*) {fetch} ;; esac\n', 1))
    run("changed")
    ssh.write_text(plain)
    git(repo, "merge", "-q", "origin/main")
    done, _ = run("changed")
    assert done.returncode == 0, done.stderr
    shipped = tmp_path / "home" / "tc-ci" / "src"
    assert (shipped / "hub/src/topcoat_hub/pools.py").read_text() == "a = 3\n"


@pytest.mark.parametrize("noted", [None, "0123456789" * 4])
def test_without_a_commit_this_checkout_knows_the_whole_tree_goes_again(
    repo: Path, run: Run, tmp_path: Path, noted: str | None
) -> None:
    """A tree shipped before the commit was noted, or from another clone."""
    run("reset")
    base = tmp_path / "home" / "tc-ci" / "base"
    base.unlink()
    if noted:
        base.write_text(f"{noted}\n")
    shipped = tmp_path / "home" / "tc-ci" / "src"
    (shipped / "web/a.ts").write_text("a = 0\n")  # out of date, and in no list of changed files
    done, _ = run("changed")
    assert done.returncode == 0, done.stderr
    assert (shipped / "web/a.ts").read_text() == "a = 1\n"
