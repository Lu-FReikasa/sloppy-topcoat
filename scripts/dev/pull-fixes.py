#!/usr/bin/env python3
"""Bring the fixes the hub rolled out itself (issue_fixes.py, ARCHITECTURE D104) into this checkout.

A fix of an issue is made in the dev node's workshop and rolled out onto the hub's overlay; this
checkout does not have it, and scripts/dev/deploy-overlay.sh refuses to push over it. This asks the
hub (through scripts/dev/hubapi.py on the hub host, so the token never leaves it) for the fixes that
run, and makes each one a clean commit on its own branch ``topcoat/fix-<n>``, with the trailer
``Topcoat-Fix: fix-<n>`` that deploy-overlay.sh looks for. Merge the branch (a pull request, or
``git merge``) and the next overlay from this checkout carries the fix.

    python scripts/dev/pull-fixes.py            make a branch for every fix that is missing
    python scripts/dev/pull-fixes.py --list     only list

The commit is made without touching the working tree: the patch is applied to a scratch index on
the fix's base commit (the commit the workshop made it on; HEAD when this checkout does not have
it). So a Windows checkout with ``core.autocrlf`` gets the same LF blobs as Linux, and uncommitted
work stays where it is. A fix whose trailer is already on HEAD's history, or whose change HEAD
already holds (merged without its trailer, a squash), is ``here`` and gets no second branch; one
whose branch exists but is not merged yet is ``branch``.

Environment (or .dev/hosts.env): TOPCOAT_OVERLAY_HOST, the ssh target of the hub host.
"""

import contextlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
LABEL = re.compile(r"^fix-[A-Za-z0-9.-]{1,40}$")


def hosts() -> dict[str, str]:
    out = dict(os.environ)
    env = ROOT / ".dev" / "hosts.env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out.setdefault(k.strip().removeprefix("export ").strip(), v.strip().strip("'\""))
    return out


def git(
    root: Path, *args: str, env: dict[str, str] | None = None, data: bytes | None = None
) -> str:
    """One git call; its output as text with LF line ends (git on Windows may answer CRLF)."""
    done = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        input=data,
        env={**os.environ, **(env or {})},
    )
    return done.stdout.decode("utf-8", "replace").replace("\r\n", "\n")


def lf_patch(diff: str) -> bytes:
    """The patch as bytes with LF line ends, ending in one: written in binary, so Windows' text
    mode cannot turn it into CRLF (which ``git apply`` refuses against LF blobs)."""
    text = diff.replace("\r\n", "\n")
    return (text if text.endswith("\n") else text + "\n").encode("utf-8")


def has_commit(root: Path, sha: str) -> bool:
    if not re.fullmatch(r"[0-9a-f]{7,40}", sha or ""):
        return False
    try:
        git(root, "cat-file", "-e", f"{sha}^{{commit}}")
    except subprocess.CalledProcessError:
        return False
    return True


def _scratch(root: Path, ref: str, patch: bytes, *args: str) -> tuple[bool, str, dict[str, str]]:
    """Apply ``patch`` to a scratch index holding ``ref``'s tree; the working tree is never
    touched. Returns whether it applied, git's reason when not, and the index to use or drop."""
    fd, index = tempfile.mkstemp(prefix="pull-fixes-", suffix=".index")
    os.close(fd)
    os.unlink(index)  # git creates it itself
    env = {"GIT_INDEX_FILE": index}
    git(root, "read-tree", ref, env=env)
    fd, name = tempfile.mkstemp(suffix=".patch")
    with os.fdopen(fd, "wb") as tmp:
        tmp.write(patch)
    try:
        git(root, "apply", "--cached", *args, name, env=env)
        return True, "", env
    except subprocess.CalledProcessError as exc:
        return False, exc.stderr.decode("utf-8", "replace").strip(), env
    finally:
        os.unlink(name)


def _drop(env: dict[str, str]) -> None:
    with contextlib.suppress(OSError):
        os.unlink(env["GIT_INDEX_FILE"])


def already_in(root: Path, patch: bytes, ref: str = "HEAD") -> bool:
    """Whether ``ref`` already holds the change: the patch applies backwards there."""
    ok, _, env = _scratch(root, ref, patch, "--reverse", "--check")
    _drop(env)
    return ok


def state_of(root: Path, label: str, patch: bytes, fix_id: str = "") -> str:
    """``here`` when HEAD's history has a commit of this fix (its trailer and its id) or HEAD holds
    the change, ``branch`` when such a commit is only on another branch, else ``missing``. The
    label is the issue's number, so the id tells two fixes of the same issue apart."""
    marks = [f"--grep=^Topcoat-Fix: {re.escape(label)}$"]
    if fix_id:
        marks += ["--all-match", f"--grep=, fix {re.escape(fix_id)})"]
    if git(root, "log", "HEAD", "-1", "--format=%h", *marks).strip():
        return "here"
    if already_in(root, patch):
        return "here"
    if git(root, "log", "--all", "-1", "--format=%h", *marks).strip():
        return "branch"
    return "missing"


def branch_name(root: Path, label: str, fix_id: str) -> str:
    """``topcoat/<label>``; with the fix's id added when another fix of the issue has it."""
    name = f"topcoat/{label}"
    try:
        git(root, "rev-parse", "-q", "--verify", f"refs/heads/{name}")
    except subprocess.CalledProcessError:
        return name
    return f"{name}-{re.sub(r'[^A-Za-z0-9]', '', fix_id)[:8] or 'next'}"


def label_of(fix: dict[str, Any]) -> str:
    """The roll-out's label; a tested fix that only a pull request can carry has none (D155)."""
    if fix.get("pr_only") and not fix.get("rollout"):
        return "fix-pr-" + re.sub(r"[^A-Za-z0-9]", "", str(fix.get("id") or ""))[:8]
    return str((fix.get("rollout") or {}).get("label") or "")


def make_branch(root: Path, fix: dict[str, Any]) -> str:
    """The fix as one commit on ``topcoat/<label>``, made on its base commit; returns the line to
    print. Raises ``SystemExit`` with the reason when it does not apply."""
    label = label_of(fix)
    issue = fix.get("issue") or {}
    base = str(fix.get("base_commit") or "")
    note = ""
    if not has_commit(root, base):
        note = f" (base {base or '?'} is not in this checkout: made on HEAD)"
        base = "HEAD"
    ok, why, env = _scratch(root, base, lf_patch(fix["diff"]), "--3way")
    try:
        if not ok:
            raise SystemExit(f"{label} does not apply on {base}: {why}")
        tree = git(root, "write-tree", env=env).strip()
    finally:
        _drop(env)
    message = (
        f"Fix {issue.get('number', '?')}: {fix.get('summary') or issue.get('title', '')}\n\n"
        f"Made by Topcoat (issue {issue.get('number', '?')}, fix {fix['id']}).\n\n"
        f"Topcoat-Fix: {label}\n"
    )
    parent = git(root, "rev-parse", f"{base}^{{commit}}").strip()
    commit = git(root, "commit-tree", tree, "-p", parent, "-F", "-", data=message.encode()).strip()
    name = branch_name(root, label, str(fix["id"]))
    git(root, "branch", name, commit)
    return f"branch {name} at {commit[:10]}{note}: merge it (a pull request or git merge)"


def fetch(host: str) -> list[dict[str, Any]]:
    helper = (ROOT / "scripts" / "dev" / "hubapi.py").read_bytes()
    remote = (
        "d=$(mktemp -d) && cat > $d/hubapi.py && "
        "TOPCOAT_ENV_FILE=$HOME/topcoat/deploy/hub.env python3 $d/hubapi.py GET '/api/project/fixes?passed=true'; "
        "rm -rf $d"
    )
    raw = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", host, remote], input=helper, capture_output=True, check=True
    ).stdout
    return list(json.loads(raw)["fixes"])


def main(argv: list[str], root: Path = ROOT, fixes: list[dict[str, Any]] | None = None) -> int:
    if fixes is None:
        host = hosts().get("TOPCOAT_OVERLAY_HOST")
        if not host:
            sys.exit("TOPCOAT_OVERLAY_HOST is not set")
        fixes = fetch(host)
    todo = []
    for f in fixes:
        label = label_of(f)
        issue = f.get("issue") or {}
        state = "?"
        if LABEL.match(label) and f.get("diff"):
            state = state_of(root, label, lf_patch(f["diff"]), str(f.get("id") or ""))
        # a diff the workshop cut or masked is not the change: never a branch of it
        notes = (f.get("tests") or {}).get("notes")
        if f.get("pr_only") and notes and state == "missing":
            state = "skipped: " + "; ".join(str(n) for n in notes)
        number = str(issue.get("number", "?"))
        print(f"{label or '?':<20} {number:<10} {state:<8} {str(f.get('summary', ''))[:70]}")
        if state == "missing":
            todo.append(f)
    if "--list" in argv:
        return 0
    for f in todo:
        print(make_branch(root, f))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
