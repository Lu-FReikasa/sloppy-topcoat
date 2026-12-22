#!/usr/bin/env python3
"""The eval repository of one Development test case (scripts/dev/dev_cases.py, issue #552).

    eval_repo.py bundle CASE [--base SHA] [--out FILE] [--repo PATH]
    eval_repo.py verify FILE CASE [--base SHA]
    eval_repo.py push CASE [--base SHA] [--lanes N] [--repo PATH]
    eval_repo.py restore

``bundle`` writes a git bundle whose only ref is ``main`` at the case's base commit: the base's
history and nothing after it (no later commits, no tags, no other branch), so the workshop's log
cannot show the fix. It reads the objects of a full clone (``--repo``, default: this checkout)
through a throw-away repository and changes nothing in that clone. ``verify`` checks a bundle:
one ref, ``refs/heads/main`` at the base, and none of the case's fix commits in it.

``push`` (the maintainer's PC, like push-live-to-devnode.sh) builds and checks the bundle, copies it
to the dev node and runs ``topcoat-eval-swap load`` there (scripts/dev/devnode-eval-swap.sh): the
case gets a repository of its own in the workshop, ``topcoat-eval-<case>-1``, and with ``--lanes N``
one for each lane (``-1`` to ``-N``). The live repository is not touched. The hub has to know these
repositories first (``live_dev_cases.py repos``, once); ``live_dev_cases.py run`` syncs them.
``restore`` is only for a dev node on which a round before #979 left a case in the live
repository's place; otherwise it changes nothing.

Nothing is created on GitHub. DF8 (the control) has no fixed base: give ``--base`` (main at the
round's start; it must hold DF5's fix).

Environment (or .dev/hosts.env): TOPCOAT_DEVNODE_HOST  ssh target of the dev node,
TOPCOAT_OVERLAY_HOST  ssh target of the hub host (then a restore also runs workshop_live.py there).
"""

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dev_cases

ROOT = Path(__file__).resolve().parents[2]
REMOTE_DIR = "/var/tmp"  # noqa: S108 - a path on the remote dev machine
_SHA = re.compile(r"^[0-9a-f]{7,40}$")


def git(*args: str, cwd: Path | None = None, check: bool = True) -> str:
    out = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if check and out.returncode != 0:
        raise SystemExit(f"git {' '.join(args)}: {out.stderr.strip() or out.stdout.strip()}")
    return out.stdout.strip() if out.returncode == 0 else ""


def base_of(case: dev_cases.Case, given: str | None, repo: Path) -> str:
    """The full id of the case's base commit, checked against the case."""
    base = given or case.base
    if not base:
        raise SystemExit(f"{case.key} has no fixed base: give --base (main at the round's start)")
    if (
        given
        and case.base
        and not case.base.startswith(given[:12])
        and not given.startswith(case.base)
    ):
        raise SystemExit(f"{case.key}'s base is {case.base}, not {given}")
    if not _SHA.match(base):
        raise SystemExit(f"the base must be a commit id, not {base!r}")
    full = git("rev-parse", "--verify", "--quiet", f"{base}^{{commit}}", cwd=repo, check=False)
    if not full:
        raise SystemExit(
            f"{base} is not in {repo}: fetch the full history first (git fetch --unshallow)"
        )
    if case.expect_solved:  # the control: the base must already hold DF5's fix
        fix = git(
            "rev-parse",
            "--verify",
            "--quiet",
            f"{dev_cases.DF5_FIX_MERGE}^{{commit}}",
            cwd=repo,
            check=False,
        )
        if (
            not fix
            or subprocess.run(
                ["git", "merge-base", "--is-ancestor", fix, full], cwd=repo
            ).returncode
            != 0
        ):
            raise SystemExit(f"{case.key}'s base must hold DF5's fix ({dev_cases.DF5_FIX_MERGE})")
    return full


def bundle(case: dev_cases.Case, base: str, out: Path, repo: Path) -> Path:
    """A bundle whose only ref is ``refs/heads/main`` = ``base``. The objects come from ``repo``
    through an alternate of a throw-away bare repository, so ``repo`` itself is not changed."""
    if git("rev-parse", "--is-shallow-repository", cwd=repo) == "true":
        raise SystemExit(
            f"{repo} is a shallow clone: git fetch --unshallow first (the bundle needs the whole history)"
        )
    objects = (
        Path(git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=repo)) / "objects"
    )
    with tempfile.TemporaryDirectory(prefix="eval-bundle-") as tmp:
        bare = Path(tmp) / "eval.git"
        git("init", "--quiet", "--bare", "--initial-branch=main", str(bare))
        # bytes, so Windows writes no CRLF: git would read the path with a trailing \r
        (bare / "objects" / "info" / "alternates").write_bytes(f"{objects}\n".encode())
        git("update-ref", "refs/heads/main", base, cwd=bare)
        out.parent.mkdir(parents=True, exist_ok=True)
        git("bundle", "create", "--quiet", str(out), "main", cwd=bare)
    verify(out, case, base)
    return out


def verify(path: Path, case: dev_cases.Case, base: str) -> None:
    """One ref (``refs/heads/main`` at ``base``) and no fix commit in the bundle; raises otherwise."""
    heads = [
        line.split() for line in git("bundle", "list-heads", str(path)).splitlines() if line.strip()
    ]
    if len(heads) != 1 or heads[0][1] != "refs/heads/main":
        raise SystemExit(f"{path}: the bundle must hold exactly refs/heads/main, it holds {heads}")
    if not heads[0][0].startswith(base) and not base.startswith(heads[0][0]):
        raise SystemExit(f"{path}: main is {heads[0][0]}, not the base {base}")
    with tempfile.TemporaryDirectory(prefix="eval-verify-") as tmp:
        bare = Path(tmp) / "check.git"
        git("init", "--quiet", "--bare", str(bare))
        git("fetch", "--quiet", "--no-tags", str(path), "refs/heads/main:refs/heads/main", cwd=bare)
        refs = git("for-each-ref", "--format=%(refname)", cwd=bare).split()
        if refs != ["refs/heads/main"]:
            raise SystemExit(f"{path}: unexpected refs {refs}")
        for fix in case.fixes:
            if (
                subprocess.run(
                    ["git", "cat-file", "-e", f"{fix}^{{commit}}"], cwd=bare, capture_output=True
                ).returncode
                == 0
            ):
                raise SystemExit(f"{path}: the fix commit {fix} is in the bundle")


def hosts() -> dict[str, str]:
    """TOPCOAT_* from the environment, else from .dev/hosts.env (never printed)."""
    found: dict[str, str] = {}
    env = ROOT / ".dev" / "hosts.env"
    if env.exists():
        for line in env.read_text().splitlines():
            m = re.match(r"^\s*(?:export\s+)?(TOPCOAT_[A-Z_]+)=(.*)$", line)
            if m:
                found[m[1]] = m[2].strip().strip("'\"")
    found.update({k: v for k, v in os.environ.items() if k.startswith("TOPCOAT_")})
    return found


def ssh(host: str, command: str) -> None:
    subprocess.run(["ssh", "-o", "BatchMode=yes", host, command], check=True)


def push(case: dev_cases.Case, base: str, repo: Path, lanes: int = 1) -> None:
    host = hosts().get("TOPCOAT_DEVNODE_HOST", "")
    if not host:
        raise SystemExit("TOPCOAT_DEVNODE_HOST is not set (environment or .dev/hosts.env)")
    with tempfile.TemporaryDirectory(prefix="eval-push-") as tmp:
        out = bundle(case, base, Path(tmp) / f"{case.key}.bundle", repo)
        for n in range(1, lanes + 1):
            name = dev_cases.repo_name(case, n)
            remote = f"{REMOTE_DIR}/{name}.bundle"
            subprocess.run(
                ["scp", "-q", "-o", "BatchMode=yes", str(out), f"{host}:{remote}.new"], check=True
            )
            ssh(
                host,
                f"chmod 0644 {remote}.new && mv -f {remote}.new {remote} && "
                f"sudo -n -u topcoat-dev /usr/local/sbin/topcoat-eval-swap load {name}",
            )
            print(f"{case.key}: {name} holds {base[:12]} only")


def restore() -> None:
    found = hosts()
    host = found.get("TOPCOAT_DEVNODE_HOST", "")
    if not host:
        raise SystemExit("TOPCOAT_DEVNODE_HOST is not set (environment or .dev/hosts.env)")
    ssh(host, "sudo -n -u topcoat-dev /usr/local/sbin/topcoat-eval-swap restore")
    print(
        "restored; if the hub was deployed during the round, run push-live-to-devnode.sh (the import was refused)"
    )
    hub = found.get("TOPCOAT_OVERLAY_HOST", "")
    script = ROOT / "scripts" / "dev" / "workshop_live.py"
    if hub:
        with script.open("rb") as f:
            subprocess.run(
                [
                    "ssh",
                    "-o",
                    "BatchMode=yes",
                    hub,
                    "TOPCOAT_ENV_FILE=$HOME/topcoat/deploy/hub.env python3 -",
                ],
                stdin=f,
                check=True,
            )
    else:
        print(
            "TOPCOAT_OVERLAY_HOST is not set: run workshop_live.py on the hub host (repo.sync, repo.start live)"
        )


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("bundle", "push"):
        s = sub.add_parser(name)
        s.add_argument("case")
        s.add_argument("--base")
        s.add_argument("--repo", type=Path, default=ROOT)
        if name == "bundle":
            s.add_argument("--out", type=Path)
        else:
            s.add_argument("--lanes", type=int, default=1, help="one repository for each lane")
    v = sub.add_parser("verify")
    v.add_argument("file", type=Path)
    v.add_argument("case")
    v.add_argument("--base")
    v.add_argument("--repo", type=Path, default=ROOT)
    sub.add_parser("restore")
    a = p.parse_args(argv)
    if a.cmd == "restore":
        restore()
        return 0
    case = dev_cases.case(a.case)
    base = base_of(case, a.base, a.repo)
    if a.cmd == "bundle":
        out = bundle(case, base, a.out or Path(f"eval-{case.key}.bundle"), a.repo)
        print(f"{out}: main = {base[:12]}, {len(case.fixes)} fix commit(s) checked absent")
    elif a.cmd == "verify":
        verify(a.file, case, base)
        print(f"{a.file}: ok")
    else:
        if not 1 <= a.lanes <= 9:
            p.error("--lanes takes 1 to 9")
        push(case, base, a.repo, a.lanes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
