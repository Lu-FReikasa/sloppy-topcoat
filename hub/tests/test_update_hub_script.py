"""deploy/update-hub.sh: which old images the last step removes (#68) and
the way back when the new hub does not answer. Docker and curl are fakes on PATH; the script itself
runs unchanged."""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "update-hub.sh"

CI = "ghcr.io/example-owner/sloppy-topcoat-hub"
LOCAL = "sloppy-topcoat-hub"

# FAKE_IMAGES has one line per tag: "<repo>:<tag> <id> [<other name of the same image>...]".
# `docker images` lists "<repo>:<tag> <id>"; `docker image inspect` finds an image by any of its
# names, by "<repo>" for "<repo>:latest", and prints its id like the real one.
FAKE_DOCKER = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$FAKE_LOG"
case "$1" in
  images) while read -r ref id _; do printf '%s %s\\n' "$ref" "$id"; done < "$FAKE_IMAGES" ;;
  image)
    ref="${!#}"
    while read -r name id others; do
      for n in "$name" $others; do
        if [ "$n" = "$ref" ] || [ "$n" = "$ref:latest" ]; then echo "$id"; exit 0; fi
      done
    done < "$FAKE_IMAGES"
    exit 1 ;;
  compose) case "$*" in *pg_dump*) echo dump ;; esac ;;
esac
exit 0
"""


def update(tmp_path: Path, prev: str, new: str, images: list[str]) -> tuple[str, list[str]]:
    """Runs update-hub.sh from prev to new with `docker images` listing images; returns the
    output and the images it removed."""
    deploy = tmp_path / "deploy"
    deploy.mkdir()
    script = SCRIPT.read_text(encoding="utf-8")
    (deploy / "update-hub.sh").write_text(script, encoding="utf-8", newline="\n")
    (deploy / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    (deploy / "hub.env").write_text(f"TOPCOAT_IMAGE={prev}\n", encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("docker", FAKE_DOCKER), ("curl", "#!/usr/bin/env bash\nexit 0\n")):
        (bin_dir / name).write_text(body, encoding="utf-8", newline="\n")
        (bin_dir / name).chmod(0o755)
    # every tag is its own image unless the line already names its id
    lines = [i if " " in i else f"{i} sha256:{n:064x}" for n, i in enumerate(images, 1)]
    (tmp_path / "images.txt").write_text("".join(f"{i}\n" for i in lines), encoding="utf-8")
    log = tmp_path / "docker.log"
    env = {k: v for k, v in os.environ.items() if not k.startswith("TOPCOAT_")} | {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "FAKE_LOG": str(log),
        "FAKE_IMAGES": str(tmp_path / "images.txt"),
        "TOPCOAT_BACKUP_DIR": str(tmp_path / "backup"),
    }
    r = subprocess.run(
        ["bash", str(deploy / "update-hub.sh"), "--db-revision", "abc123", new],
        env=env, capture_output=True, text=True, timeout=60, check=False,
    )  # fmt: skip
    assert r.returncode == 0, r.stdout + r.stderr
    calls = log.read_text(encoding="utf-8").splitlines()
    return r.stdout, [c.split(" ", 1)[1] for c in calls if c.startswith("rmi ")]


def test_a_ci_image_prunes_old_images_of_its_registry_repository_and_of_local_builds(
    tmp_path: Path,
) -> None:
    prev, new = f"{CI}:sha-1111111", f"{CI}:sha-2222222"
    images = [
        new,
        prev,
        f"{CI}:sha-0000000",
        f"{CI}:sha-0000001",
        f"{LOCAL}:local-aaaaaaa",
        f"{CI}-other:sha-0000000",  # another repository with the same prefix stays
        "postgres:16",
        f"{CI}:<none>",
    ]
    out, removed = update(tmp_path, prev, new, images)
    assert sorted(removed) == sorted(
        [f"{CI}:sha-0000000", f"{CI}:sha-0000001", f"{LOCAL}:local-aaaaaaa"]
    )
    assert f"kept for the way back: {prev}" in out


def test_a_local_build_still_prunes_only_the_local_repository(tmp_path: Path) -> None:
    prev, new = f"{LOCAL}:local-1111111", f"{LOCAL}:local-2222222"
    images = [new, prev, f"{LOCAL}:local-0000000", f"{CI}:sha-0000000"]
    _, removed = update(tmp_path, prev, new, images)
    assert removed == [f"{LOCAL}:local-0000000"]


def test_the_previous_image_stays_when_it_came_from_the_other_repository(tmp_path: Path) -> None:
    """The first switch from a local build to a CI image keeps the local build as the way back."""
    prev, new = f"{LOCAL}:local-1111111", f"{CI}:sha-2222222"
    images = [new, prev, f"{LOCAL}:local-0000000", f"{CI}:sha-0000000"]
    _, removed = update(tmp_path, prev, new, images)
    assert sorted(removed) == sorted([f"{LOCAL}:local-0000000", f"{CI}:sha-0000000"])


def test_a_registry_with_a_port_is_not_taken_for_a_tag(tmp_path: Path) -> None:
    repo = "localhost:5000/sloppy-topcoat-hub"
    prev, new = f"{repo}:sha-1111111", f"{repo}:sha-2222222"
    images = [new, prev, f"{repo}:sha-0000000", "localhost:5000/other:x"]
    _, removed = update(tmp_path, prev, new, images)
    assert removed == [f"{repo}:sha-0000000"]


def test_an_untagged_previous_name_keeps_its_latest_tag(tmp_path: Path) -> None:
    """hub.env may name the running image without a tag; docker lists it as ":latest". That tag
    is the way back and must stay."""
    prev, new = CI, f"{CI}:sha-2222222"
    images = [new, f"{CI}:latest", f"{CI}:sha-0000000"]
    _, removed = update(tmp_path, prev, new, images)
    assert removed == [f"{CI}:sha-0000000"]


def test_a_digest_name_keeps_every_tag_of_that_image(tmp_path: Path) -> None:
    """A previous or new image named by digest is found by its id, so none of its tags goes."""
    prev, new = f"{CI}@sha256:{'a' * 64}", f"{CI}@sha256:{'b' * 64}"
    images = [
        f"{CI}:sha-1111111 sha256:{'1' * 64} {prev}",
        f"{CI}:sha-2222222 sha256:{'2' * 64} {new}",
        f"{CI}:main sha256:{'2' * 64}",
        f"{CI}:sha-0000000 sha256:{'3' * 64}",
    ]
    _, removed = update(tmp_path, prev, new, images)
    assert removed == [f"{CI}:sha-0000000"]


def test_nothing_is_removed_when_the_previous_image_cannot_be_read(tmp_path: Path) -> None:
    prev, new = f"{CI}:sha-1111111", f"{CI}:sha-2222222"
    out, removed = update(tmp_path, prev, new, [new, f"{CI}:sha-0000000"])
    assert removed == []
    assert "no old images removed" in out


# --- the way back (step 5) -------------------------------------------------------------------

# A hub host with state: which image the hub runs, which image a tag names, the database's revision.
# FAKE_STATE/images: "<name> <id>" per line (the last line of a name wins, like a tag that moved).
# FAKE_STATE/knows-<id>: the revisions an image contains; its last one is where a start migrates to.
# FAKE_STATE/broken: ids that never answer. As in dbrevision.py, an image that does not know the
# database's revision refuses to start.
STATEFUL_DOCKER = """#!/usr/bin/env bash
s="$FAKE_STATE"
printf '%s\\n' "$*" >> "$s/log"
id_of() {
  case "$1" in sha256:*) echo "$1"; return ;; esac
  awk -v n="$1" '$1 == n { id = $2 } END { if (id) print id; else exit 1 }' "$s/images"
}
case "$1" in
  image) id_of "${!#}" ;;
  images) cat "$s/images" ;;
  inspect) cat "$s/running" ;;
  tag) echo "$3 $(id_of "$2")" >> "$s/images" ;;
  run)  # image_knows_revision: run --rm --entrypoint sh <image> -c <grep ... rev ...>
    id="$(id_of "$5")"
    for rev in $(cat "$s/knows-${id#sha256:}"); do
      case "$7" in *"$rev"*) exit 0 ;; esac
    done
    exit 1 ;;
  compose)
    case "$*" in
      *pg_dump*) [ -e "$s/dump-fails" ] && exit 1; echo dump ;;
      # like the real one: --list reads only the start of a dump, so it does not notice a cut
      *pg_restore*--list*) cat > /dev/null ;;
      *pg_restore*) cat > /dev/null; [ ! -e "$s/dump-cut-off" ] ;;
      *psql*) [ -e "$s/db-down" ] && exit 1; cat "$s/rev" ;;
      *" ps -a "*) [ -e "$s/running" ] && echo container-1 ;;
      *" ps "*) [ -e "$s/running" ] && [ ! -e "$s/stopped" ] && echo container-1 ;;
      *" stop hub") rm -f "$s/up"; touch "$s/stopped" ;;
      *" up -d hub")
        id="$(id_of "$(sed -n 's/^TOPCOAT_IMAGE=//p' "$FAKE_ENV")")"
        rm -f "$s/up" "$s/stopped"
        grep -qx "$id" "$s/cannot-be-created" 2>/dev/null && exit 1
        echo "$id" > "$s/running"
        knows="$(cat "$s/knows-${id#sha256:}")"
        case " $knows " in *" $(cat "$s/rev") "*) ;; *) exit 0 ;; esac
        echo "${knows##* }" > "$s/rev"
        grep -qx "$id" "$s/broken" || touch "$s/up" ;;
    esac ;;
esac
"""
STATEFUL_CURL = '#!/usr/bin/env bash\n[ -e "$FAKE_STATE/up" ]\n'
OLD_ID, NEW_ID = f"sha256:{'1' * 64}", f"sha256:{'2' * 64}"


class Host:
    """A fake hub host that runs image `prev` (OLD_ID) at revision r1."""

    def __init__(self, tmp_path: Path, prev: str, images: list[str], new_knows: str) -> None:
        self.deploy = tmp_path / "deploy dir"  # a space: what the script prints must be quoted
        self.state, self.backup = tmp_path / "state", tmp_path / "backup"
        self.bin = tmp_path / "bin"
        for d in (self.deploy, self.state, self.bin):
            d.mkdir()
        self.env_file = self.deploy / "hub.env"
        script = SCRIPT.read_text(encoding="utf-8")
        (self.deploy / "update-hub.sh").write_text(script, encoding="utf-8", newline="\n")
        (self.deploy / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
        self.env_file.write_text(f"TOPCOAT_IMAGE={prev}\n", encoding="utf-8", newline="\n")
        for name, body in (("docker", STATEFUL_DOCKER), ("curl", STATEFUL_CURL)):
            (self.bin / name).write_text(body, encoding="utf-8", newline="\n")
            (self.bin / name).chmod(0o755)
        self.put("images", *images)
        self.put("running", OLD_ID)
        self.put("rev", "r1")
        self.put("broken", NEW_ID)
        self.put(f"knows-{'1' * 64}", "r0 r1")
        self.put(f"knows-{'2' * 64}", new_knows)

    def put(self, name: str, *lines: str) -> None:
        text = "".join(f"{x}\n" for x in lines)
        (self.state / name).write_text(text, encoding="utf-8", newline="\n")

    def update(self, new: str, *args: str) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith("TOPCOAT_")} | {
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "FAKE_STATE": str(self.state),
            "FAKE_ENV": str(self.env_file),
            "TOPCOAT_BACKUP_DIR": str(self.backup),
            "TOPCOAT_HEALTH_WAIT": "1",
        }
        return subprocess.run(
            ["bash", "-c", 'umask 022; exec bash "$@"', "-", str(self.deploy / "update-hub.sh"),
             *args, new],
            env=env, capture_output=True, text=True, timeout=60, check=False,
        )  # fmt: skip

    @property
    def dumps(self) -> list[Path]:
        return sorted(self.backup.glob("topcoat-before-*.dump"))

    @property
    def image(self) -> str:
        return self.env_file.read_text(encoding="utf-8").split("=", 1)[1].strip()

    @property
    def answers(self) -> bool:
        return (self.state / "up").exists()

    @property
    def running(self) -> str:
        return (self.state / "running").read_text(encoding="utf-8").strip()


PREV, NEW = f"{CI}:sha-1111111", f"{CI}:sha-2222222"
TWO = [f"{PREV} {OLD_ID}", f"{NEW} {NEW_ID}"]


def test_a_failed_update_without_a_migration_goes_back_by_itself(tmp_path: Path) -> None:
    host = Host(tmp_path, PREV, TWO, new_knows="r0 r1")
    r = host.update(NEW)
    assert r.returncode == 1 and f"rolled back to {PREV}" in r.stderr
    assert host.answers and host.image == PREV
    assert "pg_restore" not in r.stderr  # nothing to restore: do not suggest it


def test_a_failed_update_that_migrated_names_the_dump_and_the_restore_command(
    tmp_path: Path,
) -> None:
    """The old image refuses a database that is ahead of it: the script says how to restore the
    dump instead of starting that image, and leaves the hub stopped for it."""
    host = Host(tmp_path, PREV, TWO, new_knows="r0 r1 r2")
    r = host.update(NEW)
    assert r.returncode == 1
    assert "r1 to r2" in r.stderr
    assert host.image == PREV and not host.answers
    calls = (host.state / "log").read_text(encoding="utf-8").splitlines()
    assert sum(c.endswith(" up -d hub") for c in calls) == 1  # only the new image was started
    # the printed commands work as they are, pasted into a shell, also with a space in the path
    commands = [ln.strip() for ln in r.stderr.splitlines() if ln.startswith("  docker compose ")]
    assert len(commands) == 2
    [dump] = host.dumps
    assert "pg_restore" in commands[0] and commands[0].endswith(f"< {dump} &&")
    host.put("rev", "r1")  # what the restore does to the database
    env = os.environ | {
        "PATH": f"{host.bin}{os.pathsep}{os.environ['PATH']}",
        "FAKE_STATE": str(host.state),
        "FAKE_ENV": str(host.env_file),
    }
    # a restore that fails does not start the hub on what is left of the database
    host.put("dump-cut-off")
    subprocess.run(["bash", "-c", "\n".join(commands)], env=env, check=False, timeout=60)
    assert not host.answers and host.running == NEW_ID
    (host.state / "dump-cut-off").unlink()
    subprocess.run(["bash", "-ec", "\n".join(commands)], env=env, check=True, timeout=60)
    assert host.answers and host.running == OLD_ID


def test_an_unreadable_revision_still_tries_the_way_back_and_names_the_dump(tmp_path: Path) -> None:
    host = Host(tmp_path, PREV, TWO, new_knows="r0 r1 r2")
    host.put("db-down")
    r = host.update(NEW, "--db-revision", "r1")
    assert r.returncode == 1 and "ROLLBACK ALSO FAILED" in r.stderr
    [dump] = host.dumps
    assert "pg_restore" in r.stderr and str(dump) in r.stderr


def test_the_way_back_from_a_moving_tag_is_the_image_that_ran(tmp_path: Path) -> None:
    """hub.env names ":test", and ":test" was pulled again: the name now means the new image."""
    tag = f"{CI}:test"
    host = Host(tmp_path, tag, [f"{tag} {OLD_ID}", f"{tag} {NEW_ID}"], new_knows="r0 r1")
    r = host.update(tag)
    assert r.returncode == 1 and "rolled back" in r.stderr
    assert host.answers and host.running == OLD_ID
    assert host.image != tag and host.image in r.stderr  # it says that hub.env names another tag


def test_a_second_try_does_not_take_the_failed_image_for_the_way_back(tmp_path: Path) -> None:
    """After a failed update that migrated, the stopped container is the failed image's. The next
    try goes back to (and keeps) the image hub.env names, and offers no dump that cannot help."""
    third_id, third = f"sha256:{'3' * 64}", f"{CI}:sha-3333333"
    host = Host(tmp_path, PREV, [*TWO, f"{third} {third_id}"], new_knows="r0 r1 r2")
    host.put(f"knows-{'3' * 64}", "r0 r1 r2")
    assert host.update(NEW).returncode == 1
    host.put("broken", NEW_ID, third_id)
    r = host.update(third)
    assert r.returncode == 1 and host.image == PREV
    assert "was at r2 before this update already" in r.stderr and "pg_restore" not in r.stderr
    host.update(PREV)  # refused: the database is ahead of it
    host.put("broken", NEW_ID)
    r = host.update(third)
    assert r.returncode == 0 and f"kept for the way back: {PREV}" in r.stdout


def test_a_hub_that_cannot_even_be_created_takes_the_way_back(tmp_path: Path) -> None:
    host = Host(tmp_path, PREV, TWO, new_knows="r0 r1")
    host.put("cannot-be-created", NEW_ID)
    r = host.update(NEW)
    assert r.returncode == 1 and "rolled back" in r.stderr
    assert host.answers and host.image == PREV


def test_every_run_keeps_its_own_dump_that_only_its_owner_can_read(tmp_path: Path) -> None:
    host = Host(tmp_path, PREV, TWO, new_knows="r0 r1")
    host.backup.mkdir()
    # an earlier run's dump under the name used before
    old = host.backup / f"topcoat-before-{NEW.replace('/', '_').replace(':', '_')}.dump"
    old.write_text("earlier", encoding="utf-8")
    host.update(NEW)
    assert old.read_text(encoding="utf-8") == "earlier"
    [dump] = [d for d in host.dumps if d != old]
    assert dump.stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("fault", ["dump-fails", "dump-cut-off"])
def test_without_a_usable_dump_nothing_is_switched(tmp_path: Path, fault: str) -> None:
    host = Host(tmp_path, PREV, TWO, new_knows="r0 r1 r2")
    host.put(fault)
    r = host.update(NEW)
    assert r.returncode != 0 and host.image == PREV and host.running == OLD_ID
    assert list(host.backup.iterdir()) == []
