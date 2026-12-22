#!/usr/bin/env bash
# Update the hub to another image with a way back.
#
#   deploy/update-hub.sh [options] <image>
#     --load <file.tar.gz|->   docker-load the image first (a file, or "-" for a stream on stdin)
#     --dry-run                run the checks only, change nothing
#     --db-revision <rev>      pretend the database is at <rev> (for testing the check)
#     --skip-revision-check    deploy even if the image does not know the database revision
#
# What it does, in this order, and stops at the first problem:
#   1. the image exists locally (after --load);
#   2. the image contains the migration the database is at (a database that is ahead of an
#      image makes the hub refuse to start - this is the check that would have caught it);
#   3. a database dump is written to the backup directory (one file per run, mode 600) and read back;
#   4. TOPCOAT_IMAGE in the env file is switched and only the hub is recreated;
#   5. the hub must answer its health URL within TOPCOAT_HEALTH_WAIT seconds - if not, the previous
#      image is put back and checked the same way (exit 1). If the new image had migrated the database
#      by then, the previous one would refuse to start: the hub stays stopped, and the script prints
#      the commands that restore the dump and start it. If the env file names a tag that has moved
#      (":test" pulled again), the image that ran gets a tag of its own as the way back;
#   6. only then are older hub images removed: the new and the previous one always stay, compared
#      by image id with all their tags. Pruned are TOPCOAT_IMAGE_REPO (local builds) and the
#      repository of the new image (a CI image from a registry, e.g. ghcr.io/<owner>/sloppy-topcoat-hub).
#
# Environment: TOPCOAT_ENV_FILE (default: hub.env next to this script), TOPCOAT_BACKUP_DIR
# (default: ../backup), TOPCOAT_HEALTH_URL (default: https://127.0.0.1:8443/api/health),
# TOPCOAT_HEALTH_WAIT (default: 90), TOPCOAT_IMAGE_REPO (default: sloppy-topcoat-hub).
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
env_file="${TOPCOAT_ENV_FILE:-$here/hub.env}"
backup_dir="${TOPCOAT_BACKUP_DIR:-$here/../backup}"
health_url="${TOPCOAT_HEALTH_URL:-https://127.0.0.1:8443/api/health}"
health_wait="${TOPCOAT_HEALTH_WAIT:-90}"
image_repo="${TOPCOAT_IMAGE_REPO:-sloppy-topcoat-hub}"
compose=(docker compose -f "$here/docker-compose.yml" --env-file "$env_file")

load="" dry=0 fake_rev="" skip_check=0 new_image=""
while [ $# -gt 0 ]; do
  case "$1" in
    --load) load="${2:?--load needs a file or -}"; shift 2 ;;
    --dry-run) dry=1; shift ;;
    --db-revision) fake_rev="${2:?--db-revision needs a value}"; shift 2 ;;
    --skip-revision-check) skip_check=1; shift ;;
    -h|--help) sed -n '2,/^[^#]/{/^#/p;}' "$0"; exit 0 ;;
    -*) echo "unknown option: $1" >&2; exit 64 ;;
    *) new_image="$1"; shift ;;
  esac
done
[ -n "$new_image" ] || { echo "usage: $0 [options] <image>   (see --help)" >&2; exit 64; }
[ -f "$env_file" ] || { echo "env file not found: $env_file" >&2; exit 66; }

# the dumps and the copy of the env file hold secrets
umask 077
stamp="$(date +%Y%m%d-%H%M%S)"

say() { printf '== %s\n' "$*"; }
current_image() { grep -E '^TOPCOAT_IMAGE=' "$env_file" | head -1 | cut -d= -f2-; }

wait_healthy() {
  local waited=0
  while [ "$waited" -lt "$health_wait" ]; do
    if curl -ksf -m 4 -o /dev/null "$health_url"; then return 0; fi
    sleep 3; waited=$((waited + 3))
  done
  return 1
}

image_knows_revision() { # <image> <revision>
  docker run --rm --entrypoint sh "$1" -c 'grep -rlE "^revision *(: *str *)?= *[\"'\'']'"$2"'[\"'\'']" /app/hub/migrations/versions' >/dev/null 2>&1
}

# the database's migration revision; empty when it has none or cannot be asked
database_revision() {
  "${compose[@]}" exec -T db psql -U topcoat topcoat -tAc 'select version_num from alembic_version' 2>/dev/null | tr -d '[:space:]' || true
}

id_of() { docker image inspect --format '{{.Id}}' "$1" 2>/dev/null || true; }

# the id of the image the hub runs: the env file's tag may name another one by now. Only a running
# hub counts: a stopped one may be what a failed update left behind, which is no way back
running_id() {
  local container
  container="$("${compose[@]}" ps -q hub 2>/dev/null | head -1 || true)"
  [ -z "$container" ] || docker inspect --format '{{.Image}}' "$container" 2>/dev/null || true
}

# The commands that bring the database back to the dump and start the image in the env file. The
# restore drops and recreates the database: --clean alone leaves the newer schema's tables behind,
# which breaks the restore (their foreign keys) and the next update (they exist already). The hub
# starts only after a complete restore: on a half restored database it would migrate what is there.
print_restore() {
  local c
  c="$(printf '%q ' "${compose[@]}")"
  {
    echo "To go back, restore the dump from before the update (what was written since then is lost):"
    printf '  %sexec -T db pg_restore -U topcoat -d postgres --clean --if-exists --create --exit-on-error < %q &&\n' "$c" "$dump"
    printf '  %sup -d hub\n' "$c"
  } >&2
}

prev_image="$(current_image)"
[ -n "$prev_image" ] || { echo "TOPCOAT_IMAGE is not set in $env_file" >&2; exit 66; }
prev_id="$(running_id)"
[ -n "$prev_id" ] || prev_id="$(id_of "$prev_image")"  # before --load, which may move the tag

if [ -n "$load" ]; then
  say "loading the image"
  if [ "$load" = "-" ]; then gunzip | docker load; else gunzip -c "$load" | docker load; fi
fi
docker image inspect "$new_image" >/dev/null 2>&1 || { echo "image not found locally: $new_image" >&2; exit 66; }

say "running: $prev_image  ->  new: $new_image"

rev_before="$(database_revision)"
db_rev="${fake_rev:-$rev_before}"
if [ -z "$db_rev" ]; then
  say "the database has no migration revision yet (a fresh database): revision check skipped"
elif [ "$skip_check" -eq 1 ]; then
  say "database revision $db_rev: check skipped on request"
elif image_knows_revision "$new_image" "$db_rev"; then
  say "database revision $db_rev: the new image knows it"
else
  echo "REFUSED: the database is at revision $db_rev, which $new_image does not contain." >&2
  echo "         This image is older than a build that was deployed before - deploy a newer one." >&2
  exit 2
fi

if [ "$dry" -eq 1 ]; then say "dry run: nothing was changed"; exit 0; fi

mkdir -p "$backup_dir"
tag="$(printf '%s' "$new_image" | tr -c 'A-Za-z0-9._-' '_')"
dump="$backup_dir/topcoat-before-$tag-$stamp.dump"
say "database dump -> $dump"
trap 'rm -f "$dump.part"' EXIT
"${compose[@]}" exec -T db pg_dump -U topcoat -Fc topcoat > "$dump.part" || { echo "the database dump failed - not switching" >&2; exit 3; }
[ -s "$dump.part" ] || { echo "the dump is empty - not switching" >&2; exit 3; }
# the way back may depend on it, and the restore drops the database first: read the dump to its end
# (--list reads only the table of contents at its start, so it accepts one that was cut off)
"${compose[@]}" exec -T db pg_restore -f /dev/null < "$dump.part" >/dev/null || { echo "the dump cannot be read back - not switching" >&2; exit 3; }
mv "$dump.part" "$dump"

# the env file's tag names another image than the one that runs: give that one a name of its own
if [ -n "$prev_id" ] && [ "$(id_of "$prev_image")" != "$prev_id" ]; then
  if docker tag "$prev_id" "$image_repo:before-$stamp"; then
    say "$prev_image names another image by now; the one that ran is $image_repo:before-$stamp"
    prev_image="$image_repo:before-$stamp"
  else
    echo "warning: the image that runs ($prev_id) could not be tagged; the way back is $prev_image" >&2
  fi
fi

set_image() { # <image>
  cp "$env_file" "$env_file.before-update"
  if grep -qE '^TOPCOAT_IMAGE=' "$env_file"; then
    sed -i "s|^TOPCOAT_IMAGE=.*|TOPCOAT_IMAGE=$1|" "$env_file"
  else
    printf 'TOPCOAT_IMAGE=%s\n' "$1" >> "$env_file"
  fi
}
switch_to() { # <image>
  set_image "$1" && "${compose[@]}" up -d hub >/dev/null
}

say "switching the hub"
# a hub that cannot even be created (up fails) takes the way back too
if switch_to "$new_image" && wait_healthy; then
  say "the hub answers: update done"
else
  echo "the new hub did not start or did not answer within ${health_wait}s - going back" >&2
  "${compose[@]}" logs --tail 25 hub >&2 || true
  # stop it before asking: it may be in the middle of its migrations
  "${compose[@]}" stop hub >/dev/null 2>&1 || true
  rev_after="$(database_revision)"
  if [ -n "$rev_after" ] && [ "$rev_after" != "$rev_before" ] && ! image_knows_revision "$prev_image" "$rev_after"; then
    set_image "$prev_image"
    echo "THE HUB IS STOPPED: $new_image moved the database from ${rev_before:-no revision} to $rev_after, which $prev_image refuses to start on." >&2
    echo "$env_file names $prev_image again." >&2
    print_restore
    echo "Or keep the database and fix the start of $new_image: its log is above, its name goes back into $env_file." >&2
    exit 1
  fi
  if switch_to "$prev_image" && wait_healthy; then
    echo "rolled back to $prev_image (now in $env_file), the hub answers again" >&2
  else
    echo "ROLLBACK ALSO FAILED - check: ${compose[*]} logs hub" >&2
    if [ -n "$rev_after" ] && [ "$rev_after" = "$rev_before" ] && ! image_knows_revision "$prev_image" "$rev_after"; then
      echo "The database was at $rev_after before this update already, which $prev_image does not know: deploy an image that does, or restore an earlier dump from $backup_dir." >&2
    elif [ -n "$rev_after" ]; then
      echo "The database is at $rev_after; the dump from before the update is $dump" >&2
    else
      echo "The database could not be asked for its revision. If the log says that it is at a revision this build does not know:" >&2
      print_restore
    fi
  fi
  exit 1
fi

# the repository of an image reference: the name without its tag (a port in the registry host,
# localhost:5000/..., is not a tag) and without a digest
repo_of() { local r="${1%%@*}"; case "${r##*/}" in *:*) r="${r%:*}" ;; esac; printf '%s' "$r"; }
# prune the local-build repository and the repository of the new image (a CI image from a
# registry, D123), each only once. The new and the previous image always stay: they are compared
# by image id, so no tag of theirs goes, also when hub.env names one without a tag (":latest") or
# by digest. If either id cannot be read, nothing is removed.
new_id="$(id_of "$new_image")" prev_id="$(id_of "$prev_image")"
if [ -z "$new_id" ] || [ -z "$prev_id" ]; then
  say "could not read the image id of $new_image or $prev_image: no old images removed"
else
  prune_repos="$image_repo"
  new_repo="$(repo_of "$new_image")"
  [ "$new_repo" = "$image_repo" ] || prune_repos="$prune_repos $new_repo"
  images="$(docker images --no-trunc --format '{{.Repository}}:{{.Tag}} {{.ID}}' || true)"
  for repo in $prune_repos; do
    while read -r img id; do
      [ -n "$img" ] && [ "$(repo_of "$img")" = "$repo" ] || continue
      case "$img" in *:\<none\>) continue ;; esac
      if [ "$id" != "$new_id" ] && [ "$id" != "$prev_id" ] && [ "$img" != "$new_image" ] && [ "$img" != "$prev_image" ]; then
        docker rmi "$img" >/dev/null 2>&1 && say "removed old image $img"
      fi
    done <<< "$images"
  done
fi
say "kept for the way back: $prev_image"
