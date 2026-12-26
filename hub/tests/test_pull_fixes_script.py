"""scripts/dev/pull-fixes.py (D104, B2): a fix the hub rolled out becomes one clean commit on its
own branch topcoat/fix-<n>, on the commit it was made on, with LF blobs and the trailer
deploy-overlay.sh looks for; a fix HEAD already holds gets no second branch."""

import importlib.util
import subprocess
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "dev" / "pull-fixes.py"
spec = importlib.util.spec_from_file_location("pull_fixes", SCRIPT)
assert spec and spec.loader
pf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pf)

DIFF = (
    "diff --git a/hub/src/topcoat_hub/x.py b/hub/src/topcoat_hub/x.py\n"
    "--- a/hub/src/topcoat_hub/x.py\n"
    "+++ b/hub/src/topcoat_hub/x.py\n"
    "@@ -1,2 +1,2 @@\n"
    " first = 0\n"
    "-a = 1\n"
    "+a = 2\n"
)


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "checkout"
    (root / "hub" / "src" / "topcoat_hub").mkdir(parents=True)
    git(root.parent, "init", "-q", "-b", "main", str(root))
    for k, v in (("user.name", "Test"), ("user.email", "test@example.invalid")):
        git(root, "config", k, v)
    (root / "hub" / "src" / "topcoat_hub" / "x.py").write_bytes(b"first = 0\na = 1\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    return root


def fix(base: str, diff: str = DIFF, label: str = "fix-2.1", fid: str = "f-1") -> dict[str, Any]:
    return {
        "id": fid,
        "summary": "a is two",
        "diff": diff,
        "base_commit": base,
        "issue": {"number": "2.1", "title": "A"},
        "rollout": {"label": label},
    }


def test_a_missing_fix_becomes_a_branch_on_its_base(repo: Path) -> None:
    base = git(repo, "rev-parse", "HEAD")
    (repo / "later.txt").write_text("later\n")  # main moved on since the fix was made
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "later")
    (repo / "wip.txt").write_text("uncommitted\n")  # the person's work stays untouched
    assert pf.main([], root=repo, fixes=[fix(base[:12])]) == 0
    assert git(repo, "rev-parse", "topcoat/fix-2.1^") == base
    message = git(repo, "log", "-1", "--format=%B", "topcoat/fix-2.1")
    assert message.splitlines()[-1] == "Topcoat-Fix: fix-2.1"
    assert git(repo, "show", "topcoat/fix-2.1:hub/src/topcoat_hub/x.py") == "first = 0\na = 2"
    assert git(repo, "status", "--porcelain") == "?? wip.txt"
    assert git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"


def test_a_crlf_patch_on_an_autocrlf_checkout_still_gives_lf_blobs(repo: Path) -> None:
    """pull-fixes broke on Windows: the patch written in text mode, the files checked out CRLF."""
    git(repo, "config", "core.autocrlf", "true")
    (repo / "hub" / "src" / "topcoat_hub" / "x.py").write_bytes(b"first = 0\r\na = 1\r\n")
    base = git(repo, "rev-parse", "HEAD")
    pf.main([], root=repo, fixes=[fix(base, DIFF.replace("\n", "\r\n"))])
    blob = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "blob", "topcoat/fix-2.1:hub/src/topcoat_hub/x.py"],
        check=True,
        capture_output=True,
    ).stdout
    assert blob == b"first = 0\na = 2\n"


def test_no_second_branch_once_the_fix_is_merged_or_held(repo: Path, capsys: Any) -> None:
    base = git(repo, "rev-parse", "HEAD")
    pf.main([], root=repo, fixes=[fix(base)])
    pf.main(["--list"], root=repo, fixes=[fix(base)])
    assert " branch " in capsys.readouterr().out  # made, not merged yet: not made again
    git(repo, "merge", "-q", "--no-edit", "topcoat/fix-2.1")
    pf.main([], root=repo, fixes=[fix(base)])
    assert " here " in capsys.readouterr().out
    # merged as a squash without the trailer: HEAD holds the change, still no second branch
    other = fix(base, label="fix-2.2")
    pf.main([], root=repo, fixes=[other])
    out = capsys.readouterr().out
    assert "fix-2.2" in out and " here " in out
    assert "topcoat/fix-2.2" not in git(repo, "branch", "--list")


def test_a_second_fix_of_the_same_issue_gets_its_own_branch(repo: Path, capsys: Any) -> None:
    """The label is the issue's number: a later fix of the same issue is not taken for the first
    one, and its branch does not collide with the first one's."""
    base = git(repo, "rev-parse", "HEAD")
    pf.main([], root=repo, fixes=[fix(base)])
    git(repo, "merge", "-q", "--no-edit", "topcoat/fix-2.1")
    head = git(repo, "rev-parse", "HEAD")
    later = DIFF.replace("-a = 1", "-a = 2").replace("+a = 2", "+a = 3")
    pf.main([], root=repo, fixes=[fix(head, later, fid="f-2abcdef9")])
    out = capsys.readouterr().out
    assert " missing " in out and "branch topcoat/fix-2.1-f2abcdef at" in out
    assert git(repo, "show", "topcoat/fix-2.1-f2abcdef:hub/src/topcoat_hub/x.py").endswith("a = 3")


def test_a_fix_that_does_not_apply_stops_with_the_reason(repo: Path) -> None:
    base = git(repo, "rev-parse", "HEAD")
    wrong = DIFF.replace("-a = 1", "-a = 7")
    with pytest.raises(SystemExit, match=r"fix-2\.1 does not apply"):
        pf.main([], root=repo, fixes=[fix(base, wrong)])
    assert "topcoat/fix-2.1" not in git(repo, "branch", "--list")


def test_an_unknown_base_is_made_on_head_and_said(repo: Path, capsys: Any) -> None:
    pf.main([], root=repo, fixes=[fix("0123456789ab")])
    assert "not in this checkout: made on HEAD" in capsys.readouterr().out
    assert git(repo, "rev-parse", "topcoat/fix-2.1^") == git(repo, "rev-parse", "HEAD")


def test_a_cut_or_masked_node_diff_is_named_and_gets_no_branch(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    f = fix(git(repo, "rev-parse", "HEAD"))
    f.update(pr_only=True, rollout=None, tests={"notes": ["the diff was cut"]})
    assert pf.main([], root=repo, fixes=[f]) == 0
    assert "skipped: the diff was cut" in capsys.readouterr().out
    assert git(repo, "branch", "--list", "topcoat/*") == ""
