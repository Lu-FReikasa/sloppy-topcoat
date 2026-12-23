"""deploy/fix-overlay/hub-fix-overlay.sh (D104): a request in the spool is checked, applied to a
copy of the overlay and swapped in; a hub that does not answer gets the overlay before back. A
stand-in ``docker`` and ``curl`` play the hub, so nothing real is touched."""

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "fix-overlay" / "hub-fix-overlay.sh"

FAKE_DOCKER = """#!/usr/bin/env bash
echo "docker $*" >> "$FAKE_LOG"
case "$*" in
  *pg_dump*) [ -n "${FAKE_DUMP_FAIL:-}" ] && exit 1; echo DUMP ;;
  # like the real one: --list reads only the start of a dump, so it does not notice a cut
  *pg_restore*--list*) ;;
  *pg_restore*) [ -z "${FAKE_DUMP_CUT:-}" ] || exit 1 ;;
  *" stop hub") [ -z "${FAKE_LATE:-}" ] || mv "$FAKE_LATE" "$FAKE_SPOOL/request/" ;;
  # the database is where the newest migration of an overlay that was started left it
  *psql*) cat "$FAKE_LOG.rev" 2>/dev/null || echo r1 ;;
  *" up -d "*)
    if [ -e ../overlay/migrations/versions/r2.py ] && [ -z "${FAKE_NO_MIGRATE:-}" ]; then
      echo r2 > "$FAKE_LOG.rev"
    fi ;;
esac
# the GUI's build: writes index.html into the directory mounted as /out, or fails on FAKE_BUILD_FAIL
if [ "${1:-}" = run ]; then
  [ -n "${FAKE_BUILD_FAIL:-}" ] && { echo "error TS2304: x"; exit 1; }
  for a in "$@"; do case "$a" in *:/out)
    echo built > "${a%:/out}/index.html"
    [ -z "${FAKE_BUILD_LINK:-}" ] || ln -s index.html "${a%:/out}/b.html" ;;
  esac; done
fi
"""
# the health check: answers unless FAKE_DOWN names the build that runs
FAKE_CURL = """#!/usr/bin/env bash
want="TOPCOAT_OVERLAY_BUILD=${FAKE_DOWN:-}"
[ -n "${FAKE_DOWN:-}" ] && grep -q "$want" "$FAKE_LOG.env" 2>/dev/null && exit 7
exit 0
"""

PATCH = """diff --git a/topcoat_hub/x.py b/topcoat_hub/x.py
--- a/topcoat_hub/x.py
+++ b/topcoat_hub/x.py
@@ -1 +1 @@
-a = 1
+a = 2
"""


@pytest.fixture
def box(tmp_path: Path) -> dict[str, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # the script calls python3 as the host has it; the workshop's test image has only python3.12
    # (live 2026-11-18: every fix ended red on "python3: command not found")
    python = f'#!/bin/sh\nexec "{sys.executable}" "$@"\n'
    for name, text in (("docker", FAKE_DOCKER), ("curl", FAKE_CURL), ("python3", python)):
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    top = tmp_path / "topcoat"
    (top / "deploy").mkdir(parents=True)
    (top / "overlay" / "topcoat_hub").mkdir(parents=True)
    (top / "overlay" / "topcoat_hub" / "x.py").write_text("a = 1\n")
    (top / "overlay" / "BUILD").write_text("643dde6-overlay migrations=abc\n")
    (top / "overlay" / "web-src" / "src").mkdir(parents=True)
    (top / "overlay" / "web-src" / "src" / "a.ts").write_text("export const a = 1;\n")
    (top / "overlay" / "web-src" / "package-lock.json").write_text("{}\n")
    (top / "overlay" / "web-dist").mkdir()
    (top / "overlay" / "web-dist" / "index.html").write_text("old\n")
    spool = top / "hub-spool"
    (spool / "request").mkdir(parents=True)
    return {"bin": bin_dir, "top": top, "spool": spool, "log": tmp_path / "docker.log"}


def queue(box: dict[str, Path], patch: str = PATCH, base: str = "643dde6abcde") -> str:
    rid = str(uuid.uuid4())
    req = box["spool"] / "request" / rid
    req.mkdir()
    (req / "fix.patch").write_text(patch)
    (req / "manifest.json").write_text(
        json.dumps({"id": rid, "label": "fix-1.9.3", "base_commit": base, "migrations": False})
    )
    (req / "READY").write_text("")
    return rid


def run(box: dict[str, Path], **extra: str) -> dict:
    # the fake docker cannot see the variable compose gets: a wrapper notes it for the fake curl
    wrapper = box["bin"] / "docker"
    wrapper.write_text(
        FAKE_DOCKER + 'echo "TOPCOAT_OVERLAY_BUILD=${TOPCOAT_OVERLAY_BUILD:-}" > "$FAKE_LOG.env"\n'
    )
    env = {
        **os.environ,
        "PATH": f"{box['bin']}:{os.environ['PATH']}",
        "TOPCOAT_DIR": str(box["top"]),
        "TOPCOAT_FIX_SPOOL": str(box["spool"]),
        "TOPCOAT_HEALTH_WAIT": "3",
        "FAKE_LOG": str(box["log"]),
        **extra,
    }
    res = subprocess.run(
        ["bash", str(SCRIPT)], env=env, capture_output=True, text=True, check=False
    )
    assert res.returncode == 0, res.stderr
    return {"stderr": res.stderr}


def outcome(box: dict[str, Path], rid: str) -> dict:
    return json.loads((box["spool"] / "done" / f"{rid}.json").read_text())


def test_a_fitting_fix_goes_live_with_its_build_name(box: dict[str, Path]) -> None:
    rid = queue(box)
    run(box)
    out = outcome(box, rid)
    assert out["state"] == "live" and out["build"] == "643dde6-overlay+fix-1.9.3"
    assert (box["top"] / "overlay" / "topcoat_hub" / "x.py").read_text() == "a = 2\n"
    assert (
        (box["top"] / "overlay" / "BUILD")
        .read_text()
        .startswith("643dde6-overlay+fix-1.9.3 migrations=abc")
    )
    assert (box["top"] / "overlay.old" / "topcoat_hub" / "x.py").read_text() == "a = 1\n"
    assert not (box["spool"] / "request" / rid).exists()


def test_a_hub_that_does_not_answer_gets_the_overlay_before(box: dict[str, Path]) -> None:
    rid = queue(box)
    run(box, FAKE_DOWN="643dde6-overlay+fix-1.9.3")
    out = outcome(box, rid)
    assert out["state"] == "rolled_back" and out["build"] == "643dde6-overlay"
    assert (box["top"] / "overlay" / "topcoat_hub" / "x.py").read_text() == "a = 1\n"


@pytest.mark.parametrize(
    ("patch", "base", "why"),
    [
        (PATCH.replace("topcoat_hub/x.py", "../etc/x.py"), "643dde6", "outside the overlay"),
        (PATCH, "1111111", "the fix was made on"),
        (PATCH.replace("-a = 1", "-a = 9"), "643dde6", "does not fit"),
    ],
)
def test_a_request_that_does_not_fit_is_refused_and_nothing_changes(
    box: dict[str, Path], patch: str, base: str, why: str
) -> None:
    rid = queue(box, patch, base)
    run(box)
    out = outcome(box, rid)
    assert out["state"] == "refused" and why in out["message"]
    assert (box["top"] / "overlay" / "topcoat_hub" / "x.py").read_text() == "a = 1\n"
    assert not box["log"].exists() or "up -d" not in box["log"].read_text()


WEB_PATCH = """diff --git a/web-src/src/a.ts b/web-src/src/a.ts
--- a/web-src/src/a.ts
+++ b/web-src/src/a.ts
@@ -1 +1 @@
-export const a = 1;
+export const a = 2;
"""


def test_a_fix_of_the_gui_is_built_on_the_host_and_goes_live(box: dict[str, Path]) -> None:
    """2026-11-20: Topcoat fixes its own GUI; the host builds web-src into web-dist."""
    rid = queue(box, WEB_PATCH)
    run(box)
    out = outcome(box, rid)
    assert out["state"] == "live"
    overlay = box["top"] / "overlay"
    assert (overlay / "web-src" / "src" / "a.ts").read_text() == "export const a = 2;\n"
    assert (overlay / "web-dist" / "index.html").read_text() == "built\n"
    assert "docker run --rm" in box["log"].read_text()


def test_a_gui_that_does_not_build_is_refused_and_nothing_changes(box: dict[str, Path]) -> None:
    rid = queue(box, WEB_PATCH)
    run(box, FAKE_BUILD_FAIL="1")
    out = outcome(box, rid)
    assert out["state"] == "refused" and "did not build" in out["message"]
    assert "TS2304" in out["output"]
    overlay = box["top"] / "overlay"
    assert (overlay / "web-src" / "src" / "a.ts").read_text() == "export const a = 1;\n"
    assert (overlay / "web-dist" / "index.html").read_text() == "old\n"
    assert "up -d" not in box["log"].read_text()


def test_the_package_files_of_the_gui_are_out_of_reach(box: dict[str, Path]) -> None:
    rid = queue(box, WEB_PATCH.replace("web-src/src/a.ts", "web-src/package-lock.json"))
    run(box)
    assert "outside the overlay" in outcome(box, rid)["message"]


# a plain unified diff: git strips the first path component, so "topcoat_hub/web-dist/..." would
# patch the served web-dist/ (A1 finding 04)
PLAIN = """--- topcoat_hub/web-dist/index.html
+++ topcoat_hub/web-dist/index.html
@@ -1 +1 @@
-old
+changed
"""


@pytest.mark.parametrize(
    "patch",
    [
        PLAIN,
        PATCH + PLAIN,  # hidden after a proper section, past the end of its hunk
        PATCH.replace(
            "diff --git a/topcoat_hub/x.py b/topcoat_hub/x.py",
            "diff --git a/topcoat_hub/x.py b/topcoat_hub/y.py",
        ),
        PATCH.replace("--- a/topcoat_hub/x.py", "--- topcoat_hub/web-dist/index.html"),
    ],
    ids=["plain", "hidden", "two-names", "other-header"],
)
def test_only_what_the_git_sections_name_is_touched(box: dict[str, Path], patch: str) -> None:
    rid = queue(box, patch)
    run(box)
    out = outcome(box, rid)
    assert out["state"] == "refused" and "outside the overlay" in out["message"]
    assert (box["top"] / "overlay" / "web-dist" / "index.html").read_text() == "old\n"
    assert (box["top"] / "overlay" / "topcoat_hub" / "x.py").read_text() == "a = 1\n"


def test_a_fix_the_overlay_already_holds_is_not_rolled_out_again(box: dict[str, Path]) -> None:
    """B2: after main with the fix was deployed (another commit, the change already in it), or a
    second request of the same fix, the script ends it as live without touching the hub."""
    (box["top"] / "overlay" / "topcoat_hub" / "x.py").write_text("a = 2\n")
    (box["top"] / "overlay" / "BUILD").write_text("9f00aa1-overlay migrations=abc\n")
    rid = queue(box)
    run(box)
    out = outcome(box, rid)
    assert out["state"] == "live" and "already holds fix-1.9.3" in out["message"]
    assert not box["log"].exists() or "up -d" not in box["log"].read_text()  # no restart
    (box["top"] / "overlay" / "BUILD").write_text("643dde6-overlay+fix-1.9.3 migrations=abc\n")
    rid = queue(box)
    run(box)
    assert outcome(box, rid)["state"] == "live"  # label and content: held


def test_another_fix_of_an_issue_whose_label_runs_is_refused_not_marked_live(
    box: dict[str, Path],
) -> None:
    """The label is the issue's number: a second, different fix of the same issue must not end as
    live while its change is not on the overlay."""
    (box["top"] / "overlay" / "BUILD").write_text("643dde6-overlay+fix-1.9.3 migrations=abc\n")
    rid = queue(box)
    run(box)
    out = outcome(box, rid)
    assert out["state"] == "refused" and "already carries another fix-1.9.3" in out["message"]
    assert (box["top"] / "overlay" / "topcoat_hub" / "x.py").read_text() == "a = 1\n"


def test_a_fix_made_on_another_base_is_refused_with_the_reason(box: dict[str, Path]) -> None:
    (box["top"] / "overlay" / "BUILD").write_text("9f00aa1-overlay migrations=abc\n")
    rid = queue(box)
    run(box)
    out = outcome(box, rid)
    assert out["state"] == "refused" and out["message"].startswith("base changed: the hub runs")
    assert (box["top"] / "overlay" / "topcoat_hub" / "x.py").read_text() == "a = 1\n"


MIGRATION = """diff --git a/migrations/versions/r2.py b/migrations/versions/r2.py
new file mode 100644
--- /dev/null
+++ b/migrations/versions/r2.py
@@ -0,0 +1 @@
+revision: str = "r2"
"""


@pytest.fixture
def migrated(box: dict[str, Path]) -> dict[str, Path]:
    versions = box["top"] / "overlay" / "migrations" / "versions"
    versions.mkdir(parents=True)
    (versions / "r1.py").write_text('revision: str = "r1"\n')
    return box


def starts(box: dict[str, Path]) -> int:
    return box["log"].read_text().count(" up -d ")


def test_a_failed_fix_that_migrated_leaves_the_hub_stopped_with_the_restore_commands(
    migrated: dict[str, Path],
) -> None:
    """The code before refuses a database that is ahead of it: the outcome names the dump and the
    commands, and a request that waits behind it does not start the hub either."""
    box = migrated
    first, second = sorted([queue(box, MIGRATION), queue(box, MIGRATION)])
    run(box, FAKE_DOWN="643dde6-overlay+fix-1.9.3")
    out = outcome(box, first)
    [dump] = (box["top"] / "backup").iterdir()
    assert out["state"] == "rolled_back" and str(dump) in out["message"]
    assert "from r1 to r2" in out["output"]
    assert f"--create --exit-on-error < {dump} &&\n" in out["output"]
    assert "TOPCOAT_OVERLAY_BUILD=643dde6-overlay docker compose" in out["output"]
    assert not (box["top"] / "overlay" / "migrations" / "versions" / "r2.py").exists()
    assert starts(box) == 1 and " stop hub" in box["log"].read_text()
    waiting = outcome(box, second)
    assert waiting["state"] == "refused" and "stopped until its database" in waiting["message"]


def test_a_failed_fix_whose_migration_did_not_run_goes_back_by_itself(
    migrated: dict[str, Path],
) -> None:
    rid = queue(migrated, MIGRATION)
    run(migrated, FAKE_DOWN="643dde6-overlay+fix-1.9.3", FAKE_NO_MIGRATE="1")
    out = outcome(migrated, rid)
    assert out["state"] == "rolled_back" and "runs 643dde6-overlay again" in out["message"]
    assert starts(migrated) == 2 and "pg_restore -U" not in out["output"]


def test_the_dump_before_a_fix_is_private_and_kept_per_run(migrated: dict[str, Path]) -> None:
    backup = migrated["top"] / "backup"
    backup.mkdir()
    old = backup / "topcoat-before-643dde6-overlay+fix-1.9.3.dump"
    old.write_text("earlier")
    rid = queue(migrated, MIGRATION)  # its manifest says "no migrations": the patch decides
    run(migrated)
    assert outcome(migrated, rid)["state"] == "live"
    assert old.read_text() == "earlier"
    [dump] = [d for d in backup.iterdir() if d != old]
    assert dump.stat().st_mode & 0o077 == 0
    # the overlay itself stays readable for the hub's container user
    new = migrated["top"] / "overlay" / "migrations" / "versions" / "r2.py"
    assert new.stat().st_mode & 0o004


def test_a_request_queued_meanwhile_does_not_start_the_stopped_hub(
    migrated: dict[str, Path], tmp_path: Path
) -> None:
    """The path unit starts the script again as long as a request waits: none may be left."""
    late = queue(migrated, MIGRATION)
    requests = migrated["spool"] / "request"
    (requests / late).rename(tmp_path / late)
    queue(migrated, MIGRATION)
    run(
        migrated,
        FAKE_DOWN="643dde6-overlay+fix-1.9.3",
        FAKE_LATE=str(tmp_path / late),
        FAKE_SPOOL=str(migrated["spool"]),
    )
    assert outcome(migrated, late)["state"] == "refused"
    assert list(requests.iterdir()) == [] and starts(migrated) == 1


@pytest.mark.parametrize("fault", ["FAKE_DUMP_FAIL", "FAKE_DUMP_CUT"])
def test_a_fix_with_a_migration_is_refused_without_a_usable_dump(
    migrated: dict[str, Path], fault: str
) -> None:
    rid = queue(migrated, MIGRATION)
    run(migrated, **{fault: "1"})
    out = outcome(migrated, rid)
    assert out["state"] == "refused" and "could not be dumped" in out["message"]
    assert starts(migrated) == 0 and list((migrated["top"] / "backup").iterdir()) == []


def test_a_request_is_read_once(box: dict[str, Path]) -> None:
    """The change that goes live is the one the request held when its turn began."""
    rid = queue(box)
    later = box["spool"] / "later.patch"
    later.write_text(PATCH.replace("+a = 2", "+a = 3"))
    request = box["spool"] / "request" / rid / "fix.patch"
    marker = box["spool"] / "replaced"
    # the script copies the overlay between the check and the apply
    stand_in = box["bin"] / "cp"
    stand_in.write_text(
        f'#!/bin/sh\nPATH="${{PATH#*:}}"\n[ ! -e "{later}" ] || {{ mv "{later}" "{request}"; '
        f': > "{marker}"; }}\nexec cp "$@"\n'
    )
    stand_in.chmod(0o755)
    run(box)
    assert marker.exists()  # the file did change on the way
    assert outcome(box, rid)["state"] == "live"
    assert (box["top"] / "overlay" / "topcoat_hub" / "x.py").read_text() == "a = 2\n"


@pytest.mark.parametrize("name", ["fix.patch", "manifest.json"])
@pytest.mark.parametrize("kind", ["missing", "link", "hard link", "pipe", "folder", "too large"])
def test_a_request_is_two_plain_files(
    box: dict[str, Path], tmp_path: Path, name: str, kind: str
) -> None:
    rid = queue(box)
    path = box["spool"] / "request" / rid / name
    other = tmp_path / name
    path.rename(other)
    if kind == "link":
        path.symlink_to(other)
    elif kind == "hard link":
        path.hardlink_to(other)
    elif kind == "pipe":
        os.mkfifo(path)
    elif kind == "folder":
        path.mkdir()
    elif kind == "too large":
        path.write_text(other.read_text() + "\n" * (4 * 1024 * 1024))
    run(box)
    out = outcome(box, rid)
    assert out["state"] == "refused" and "plain files" in out["message"]
    assert (box["top"] / "overlay" / "topcoat_hub" / "x.py").read_text() == "a = 1\n"
    assert not (box["spool"] / "request" / rid).exists()


def test_a_request_folder_is_a_folder(box: dict[str, Path], tmp_path: Path) -> None:
    rid = queue(box)
    request = box["spool"] / "request" / rid
    request.rename(tmp_path / rid)
    request.symlink_to(tmp_path / rid)
    run(box)
    assert outcome(box, rid)["state"] == "refused"
    assert not request.is_symlink() and (tmp_path / rid / "fix.patch").exists()


LINK = """diff --git a/topcoat_hub/y.py b/topcoat_hub/y.py
new file mode 120000
--- /dev/null
+++ b/topcoat_hub/y.py
@@ -0,0 +1 @@
+x.py
\\ No newline at end of file
"""


@pytest.mark.parametrize("mode", ["120000", "100644120000", "100755120000", "1006440"])
def test_a_patch_names_the_mode_of_a_plain_file(box: dict[str, Path], mode: str) -> None:
    rid = queue(box, LINK.replace("120000", mode))
    run(box)
    out = outcome(box, rid)
    assert out["state"] == "refused" and "new file mode" in out["message"]
    assert not os.path.lexists(box["top"] / "overlay" / "topcoat_hub" / "y.py")


def test_an_overlay_with_a_link_is_refused_before_the_swap(box: dict[str, Path]) -> None:
    (box["top"] / "overlay" / "topcoat_hub" / "y.py").symlink_to("x.py")
    rid = queue(box)
    run(box)
    out = outcome(box, rid)
    assert out["state"] == "refused" and "symbolic link" in out["message"]
    assert not (box["top"] / "overlay.new").exists()
    assert not box["log"].exists() or "up -d" not in box["log"].read_text()


NEW_FILE = """diff --git a/migrations/q.py b/migrations/q.py
new file mode 100644
--- /dev/null
+++ b/migrations/q.py
@@ -0,0 +1 @@
+b = 1
"""


@pytest.mark.parametrize("sign", ["\x0b", "\x0c", "\x1c", "\x85", "\u2028", "\r"])
def test_a_line_of_a_patch_ends_where_it_ends_for_git(box: dict[str, Path], sign: str) -> None:
    """A control character inside a line starts no new line, in a header and in the content."""
    header = NEW_FILE.replace("--- /dev/null", f"index 0000000..1111111{sign}@@\n--- a/BUILD")
    middle = PATCH + NEW_FILE.replace("diff --git", f"x{sign}diff --git").replace(
        "new file mode 100644\n", ""
    )
    content = PATCH.replace("+a = 2", f"+a = 2  # {sign}rename from x")
    rids = []
    for patch in (header, middle, content):
        rids.append(queue(box))
        (box["spool"] / "request" / rids[-1] / "fix.patch").write_text(
            patch, encoding="utf-8", newline=""
        )
        run(box)
    assert [outcome(box, rid)["state"] for rid in rids] == ["refused", "refused", "live"]
    assert not (box["top"] / "overlay" / "migrations").exists()


@pytest.mark.parametrize("name", ["BUILD", "web-dist/index.html", "web-src/package-lock.json"])
def test_the_other_files_of_the_overlay_stay_as_they_are(box: dict[str, Path], name: str) -> None:
    """Looked at in the copy itself, whatever the patch said."""
    rid = queue(box)
    path = box["top"] / "overlay.new" / name
    stand_in = box["bin"] / "git"
    stand_in.write_text(
        f'#!/bin/sh\nPATH="${{PATH#*:}}"\ngit "$@" || exit\n'
        f'[ "$#" != 2 ] || [ ! -e "{path}" ] || echo more >> "{path}"\n'
    )
    stand_in.chmod(0o755)
    run(box)
    out = outcome(box, rid)
    assert out["state"] == "refused" and "outside its parts" in out["message"]
    assert "more" not in (box["top"] / "overlay" / name).read_text()
    assert not (box["top"] / "overlay.new").exists()


def test_a_long_value_of_a_request_is_cut_in_the_outcome(box: dict[str, Path]) -> None:
    rid = queue(box, base="a" * 200_000)
    run(box)
    out = outcome(box, rid)
    assert out["state"] == "refused" and len(out["message"]) == 2000
    assert not (box["spool"] / "request" / rid).exists()


def test_a_build_of_the_gui_is_plain_files(box: dict[str, Path]) -> None:
    patch = PATCH.replace("topcoat_hub/x.py", "web-src/src/a.ts")
    patch = patch.replace("-a = 1", "-export const a = 1;").replace(
        "+a = 2", "+export const a = 2;"
    )
    rid = queue(box, patch)
    run(box, FAKE_BUILD_LINK="1")
    out = outcome(box, rid)
    assert out["state"] == "refused" and "plain files" in out["output"]
    assert (box["top"] / "overlay" / "web-dist" / "index.html").read_text() == "old\n"
