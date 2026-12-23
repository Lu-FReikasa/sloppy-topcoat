#!/usr/bin/env bash
# The roll-out of a fix onto the hub's overlay (ARCHITECTURE D104), run on the hub host by systemd
# (topcoat-fix-overlay.path watches the spool), never by the hub itself. The hub only writes a
# request into the spool: request/<id>/{manifest.json, fix.patch, READY}. This script, for each
# request:
#
#   0. copies manifest.json and fix.patch once into a folder of its own (plain files up to 4 MiB);
#      every step below works on that copy;
#   1. checks the patch: only files of topcoat_hub/, migrations/, proto/ and web-src/src/ (the
#      GUI's source, since 2026-11-20), no "..", no absolute path, no rename or mode change;
#   2. checks the base: an overlay that already holds the fix (the patch applies backwards) ends
#      as live with nothing done; one whose BUILD already names the label (another fix of the same
#      issue) is refused; else the overlay that runs must be the
#      commit the fix was made on (its BUILD starts with that commit; fixes rolled out before stack
#      on top), or the request is refused with "base changed";
#   3. applies the patch to a copy of the overlay (git apply --check first, nothing is touched when
#      it does not fit); a copy that holds a symbolic link afterwards, or whose files
#      outside the parts of step 1 differ from the overlay's, is refused;
#   4. a patch of the GUI: typecheck and build of web-src in a throw-away node container (its
#      package files are not part of any patch), the new build replaces web-dist of the copy;
#      nothing is swapped when it fails;
#   5. dumps the database when the patch changes migrations (one file per run, mode 600);
#   6. swaps the copy in, recreates the hub with the new build name and waits for its health;
#   7. goes back to the overlay before (and recreates again) when the hub does not answer. If the
#      fix had migrated the database by then, the code before would refuse to start: the hub stays
#      stopped, the log and the outcome carry the commands that restore the dump and start it, and
#      requests that still wait are refused;
#   8. writes done/<id>.json (state live | rolled_back | refused, build, message, the log's end).
#
# Installed once (deploy/fix-overlay/install.sh): this file as /usr/local/sbin/topcoat-fix-overlay
# (root-owned), the path and service units, the spool directory. Configuration: TOPCOAT_DIR (the
# directory holding deploy/ and overlay/, default /home/administrator/topcoat), TOPCOAT_FIX_SPOOL
# (default $TOPCOAT_DIR/hub-spool), TOPCOAT_HEALTH_WAIT (seconds, default 120), TOPCOAT_NODE_IMAGE
# (the image the GUI is built in, default node:22-slim).
set -euo pipefail
umask 022

dir="${TOPCOAT_DIR:-/home/administrator/topcoat}"
spool="${TOPCOAT_FIX_SPOOL:-$dir/hub-spool}"
wait_s="${TOPCOAT_HEALTH_WAIT:-120}"
node_image="${TOPCOAT_NODE_IMAGE:-node:22-slim}"
compose=(docker compose -f docker-compose.yml -f docker-compose.overlay.yml --env-file hub.env)
log_file="$(mktemp)"
taken="$(mktemp -d)"  # the request being worked on, see take()
trap 'rm -rf "$log_file" "$taken"' EXIT

say() { echo "$(date -u +%H:%M:%S) $*" | tee -a "$log_file" >&2; }

healthy() {
  local waited=0
  while [ "$waited" -lt "$wait_s" ]; do
    if curl -ksf -m 4 -o /dev/null https://127.0.0.1:8443/api/health; then return 0; fi
    sleep 3
    waited=$((waited + 3))
  done
  return 1
}

recreate() { # recreate <build>
  (cd "$dir/deploy" && TOPCOAT_OVERLAY_BUILD="$1" "${compose[@]}" up -d --force-recreate hub) >>"$log_file" 2>&1
}

# the database's migration revision; empty when it cannot be asked
database_revision() {
  (cd "$dir/deploy" && "${compose[@]}" exec -T db psql -U topcoat topcoat -tAc 'select version_num from alembic_version') 2>/dev/null | tr -d '[:space:]' || true
}

overlay_knows_revision() { # <revision>
  grep -rqsE "^revision *(: *str *)?= *[\"']$1[\"']" "$dir/overlay/migrations/versions"
}

# The commands that bring the database back to <dump> and start the hub as <build>. The restore
# drops and recreates the database: --clean alone leaves the newer schema's tables behind, which
# breaks the restore and the next migration. The hub starts only after a complete restore.
restore_commands() { # restore_commands <dump> <build>
  printf '  cd %q &&\n' "$dir/deploy"
  printf '  %s exec -T db pg_restore -U topcoat -d postgres --clean --if-exists --create --exit-on-error < %q &&\n' "${compose[*]}" "$1"
  printf '  TOPCOAT_OVERLAY_BUILD=%q %s up -d --force-recreate hub\n' "$2" "${compose[*]}"
}

stopped=""  # set once the hub waits for its database to be restored: nothing may start it

finish() { # finish <id> <state> <build> <message>
  local id="$1" state="$2" build="$3" message="${4:0:2000}"  # it may quote the request
  mkdir -p "$spool/done"
  python3 - "$spool/done/$id.json.new" "$id" "$state" "$build" "$message" "$log_file" <<'PY'
import json, sys, datetime
out, id_, state, build, message, log = sys.argv[1:7]
tail = open(log, encoding="utf-8", errors="replace").read()[-6000:]
json.dump({"id": id_, "state": state, "build": build, "message": message, "output": tail,
           "at": datetime.datetime.now(datetime.UTC).isoformat()}, open(out, "w"))
PY
  mv -f "$spool/done/$id.json.new" "$spool/done/$id.json"
  chmod 0644 "$spool/done/$id.json"
}

take() { # take <request dir>: its two files copied into $taken; fails when one is not a plain file
  rm -f "$taken/manifest.json" "$taken/fix.patch"
  python3 - "$1" "$taken" <<'PY'
import os, stat, sys
LIMIT = 4 * 1024 * 1024
source, target = sys.argv[1:3]
try:
    folder = os.open(source, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    for name in ("manifest.json", "fix.patch"):
        # non-blocking: opening a pipe would wait for its writer
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        with os.fdopen(fd, "rb") as f:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                sys.exit(1)
            data = f.read(LIMIT + 1)
        if len(data) > LIMIT:
            sys.exit(1)
        with open(os.path.join(target, name), "xb") as out:
            out.write(data)
except OSError:
    sys.exit(1)
PY
}

check_patch() { # check_patch <file>: every path inside the overlay's parts
  # 1. the text: only `diff --git a/X b/X` sections (the same X on both sides), whose ---/+++ lines
  #    name a/X, b/X or /dev/null; no renames, copies, mode changes, binaries or links
  # 2. what git itself will touch (`git apply --numstat -z`): every path must be one of those
  #    sections' X, so a plain unified diff hidden in the patch (git strips its first path
  #    component) cannot reach web-dist/ or web-src/package.json
  local named touched
  named="$(python3 - "$1" <<'PY'
import re, sys
text = open(sys.argv[1], encoding="utf-8", newline="").read()
allowed = ("topcoat_hub/", "migrations/", "proto/", "web-src/src/")
bad, named = [], []
def ok(p):
    return not p.startswith("/") and ".." not in p.split("/") and p.startswith(allowed)
lines = text.split("\n")  # a line ends where it ends for git: splitlines() knows more line ends
if lines and not lines[0].startswith("diff --git "):
    bad.append("text before the first diff --git")
current, in_header = None, False
for line in lines:
    if line.startswith(("rename ", "copy ", "old mode", "new mode", "similarity index", "dissimilarity index", "GIT binary patch", "Binary files")):
        bad.append(line)
    if re.match(r"^(new file|deleted file) mode (?!(100644|100755)$)", line):
        bad.append(line)  # a symbolic link or anything but a plain file
    if line.startswith("diff --git "):
        m = re.fullmatch(r"diff --git a/(\S+) b/(\S+)", line)
        if not m or m.group(1) != m.group(2):
            bad.append(line)
            current = None
        else:
            current = m.group(1)
            if not ok(current):
                bad.append(current)
            named.append(current)
        in_header = True
        continue
    if line.startswith("@@"):
        in_header = False
    if in_header:
        m = re.match(r"^(---|\+\+\+) (\S+)$", line)
        if m:
            want = ("a/" if m.group(1) == "---" else "b/") + (current or "")
            if m.group(2) not in (want, "/dev/null"):
                bad.append(line)
        elif line.startswith(("--- ", "+++ ")):
            bad.append(line)
if bad:
    print("not allowed: " + ", ".join(sorted(set(bad))[:8]))
    sys.exit(1)
print("\n".join(sorted(set(named))))
PY
)" || { echo "$named"; return 1; }
  # from an empty directory: inside a repository git leaves out paths outside the current one
  local patch empty
  patch="$(realpath "$1")"; empty="$(mktemp -d)"
  touched="$(cd "$empty" && git apply --numstat -z "$patch" 2>/dev/null | python3 -c '
import sys
raw = sys.stdin.buffer.read().decode("utf-8", "replace")
paths = [rec.split("\t", 2)[2] for rec in raw.split("\0") if rec.count("\t") >= 2]
print("\n".join(sorted(set(paths))))
')" || { rmdir "$empty"; echo "git cannot read the patch"; return 1; }
  rmdir "$empty"
  if [ -z "$touched" ]; then
    echo "git finds no change in the patch"; return 1
  fi
  local extra
  extra="$(LC_ALL=C comm -23 <(printf '%s\n' "$touched") <(printf '%s\n' "$named"))"
  if [ -n "$extra" ]; then
    echo "not allowed: git would also touch $(printf '%s' "$extra" | head -8 | tr '\n' ' ')"
    return 1
  fi
}

other_files() { # other_files <overlay>: the files no fix may change, each with its checksum
  (cd "$1" && find . \( -path ./topcoat_hub -o -path ./migrations -o -path ./proto -o -path ./web-src/src \) -prune \
    -o -type f -exec sha256sum {} + | LC_ALL=C sort)
}

build_web() { # build_web <overlay copy>: web-src typechecked and built, web-dist replaced
  local copy="$1" out
  [ -f "$copy/web-src/package-lock.json" ] || { say "the overlay holds no web-src: deploy one first"; return 1; }
  out="$(mktemp -d)"
  mkdir -p "$dir/web-npm-cache"
  # the source read-only, built in the container's /tmp; npm fetches the packages of the lock file
  # (cached between fixes); the result is copied out. The GUI imports JSON from ../proto (the
  # shared cases of web and hub), so proto sits next to it as in the repository.
  if ! docker run --rm -v "$copy/web-src:/src:ro" -v "$copy/proto:/proto:ro" \
      -v "$dir/web-npm-cache:/npm" -v "$out:/out" \
      -e npm_config_cache=/npm "$node_image" sh -c \
      'mkdir -p /tmp/b && cp -r /src /tmp/b/web && cp -r /proto /tmp/b/proto && cd /tmp/b/web \
       && npm ci --no-audit --no-fund --prefer-offline >/dev/null \
       && npm run --silent build && cp -r dist/. /out/' >>"$log_file" 2>&1; then
    rm -rf "$out"; return 1
  fi
  [ -f "$out/index.html" ] || { rm -rf "$out"; say "the build made no index.html"; return 1; }
  [ -z "$(find "$out" ! -type f ! -type d -print -quit)" ] || { rm -rf "$out"; say "the build made more than plain files"; return 1; }
  rm -rf "$copy/web-dist"
  mkdir -p "$copy/web-dist"
  cp -r "$out/." "$copy/web-dist/"
  rm -rf "$out"
}

one() { # one <request dir>
  local req="$1" id manifest patch base label migrations web cur new_build dump="" rev_before="" rev_after="" owner
  id="$(basename "$req")"
  [[ "$id" =~ ^[0-9a-f-]{36}$ ]] || { rm -rf "$req"; return; }
  : >"$log_file"
  if [ -n "$stopped" ]; then
    finish "$id" refused "" "the hub is stopped until its database is restored: roll this fix out again afterwards"
    rm -rf "$req"; return
  fi
  if ! take "$req"; then
    finish "$id" refused "" "the request is incomplete: it needs manifest.json and fix.patch as plain files of at most 4 MiB"
    rm -rf "$req"; return
  fi
  manifest="$taken/manifest.json"
  patch="$taken/fix.patch"
  base="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["base_commit"])' "$manifest" 2>/dev/null || true)"
  label="$(python3 -c 'import json,re,sys;l=json.load(open(sys.argv[1]))["label"];print(l if re.fullmatch(r"[A-Za-z0-9.-]{1,40}",l) else "")' "$manifest" 2>/dev/null || true)"
  migrations="$(python3 -c 'import json,sys;print("1" if json.load(open(sys.argv[1])).get("migrations") else "0")' "$manifest" 2>/dev/null || echo 0)"
  # the patch decides, not only the manifest: a change of web-src is always built, and one of the
  # migrations always dumped
  grep -q '^diff --git a/migrations/' "$patch" 2>/dev/null && migrations=1
  web=0
  grep -q '^diff --git a/web-src/' "$patch" 2>/dev/null && web=1
  if [ -z "$label" ]; then
    finish "$id" refused "" "the request is incomplete"; rm -rf "$req"; return
  fi
  if ! msg="$(check_patch "$patch")"; then
    finish "$id" refused "" "the patch touches files outside the overlay: $msg"; rm -rf "$req"; return
  fi
  cur="$(sed -n '1s/ .*//p' "$dir/overlay/BUILD" 2>/dev/null || true)"
  if [ -z "$cur" ]; then
    finish "$id" refused "" "the hub runs no overlay: deploy one first"; rm -rf "$req"; return
  fi
  # the overlay already holds the change (the fix was merged into the checkout and deployed with
  # it, or rolled out before): nothing to roll out a second time, and no restart. The content
  # decides: the label is the issue's number, so another fix of the same issue carries it too
  if (cd "$dir/overlay" && git apply --reverse --check "$patch") >/dev/null 2>&1; then
    finish "$id" live "$cur" "the hub runs $cur, which already holds $label: nothing to roll out"
    rm -rf "$req"; return
  fi
  if [[ "+$cur+" == *"+$label+"* ]]; then
    finish "$id" refused "$cur" "the hub runs $cur, which already carries another $label: a further fix of the same issue goes through the maintainer's checkout"
    rm -rf "$req"; return
  fi
  if [ -z "$base" ] || [ "${cur:0:7}" != "${base:0:7}" ]; then
    finish "$id" refused "$cur" "base changed: the hub runs ${cur:-?}, the fix was made on ${base:-?}; make it again on the code that runs"
    rm -rf "$req"; return
  fi
  say "fix $label on $cur"
  rm -rf "$dir/overlay.new"
  cp -a "$dir/overlay" "$dir/overlay.new"
  if ! (cd "$dir/overlay.new" && git apply --check "$patch") >>"$log_file" 2>&1; then
    rm -rf "$dir/overlay.new"
    finish "$id" refused "$cur" "the patch does not fit the code that runs (git apply --check)"
    rm -rf "$req"; return
  fi
  (cd "$dir/overlay.new" && git apply "$patch") >>"$log_file" 2>&1
  if [ -n "$(find "$dir/overlay.new" -type l -print -quit)" ]; then
    rm -rf "$dir/overlay.new"
    finish "$id" refused "$cur" "the overlay with the fix holds a symbolic link: it takes plain files only"
    rm -rf "$req"; return
  fi
  if [ "$(other_files "$dir/overlay")" != "$(other_files "$dir/overlay.new")" ]; then
    rm -rf "$dir/overlay.new"
    finish "$id" refused "$cur" "the fix changes files outside its parts of the overlay"
    rm -rf "$req"; return
  fi
  if [ "$web" = 1 ]; then
    say "the GUI changes: typecheck and build"
    if ! build_web "$dir/overlay.new"; then
      rm -rf "$dir/overlay.new"
      finish "$id" refused "$cur" "the GUI did not build with the fix (typecheck or build failed, see the output)"
      rm -rf "$req"; return
    fi
  fi
  new_build="${cur}+${label}"
  sums="$(sed -n '1s/^[^ ]* //p' "$dir/overlay/BUILD")"
  echo "$new_build $sums" >"$dir/overlay.new/BUILD"
  # this runs as root (the request files belong to the hub's user): the overlay stays the deploy
  # user's, so the next deploy from the maintainer's checkout can replace it
  chown -R "$(stat -c %U:%G "$dir/overlay")" "$dir/overlay.new"
  chmod -R a+rX "$dir/overlay.new"
  if [ "$migrations" = 1 ]; then
    say "migrations change: dump first"
    # what root makes here is the deploy user's, like the overlay: the backup rules prune it
    owner="$(stat -c %U:%G "$dir/overlay")"
    [ -d "$dir/backup" ] || { mkdir -m 0700 "$dir/backup"; chown "$owner" "$dir/backup"; }
    dump="$dir/backup/topcoat-before-$new_build-$(date +%Y%m%d-%H%M%S).dump"
    # read back to its end: --list would accept a dump that was cut off, and the restore drops the
    # database before it reads the data
    if ! (umask 077; cd "$dir/deploy" && "${compose[@]}" exec -T db pg_dump -U topcoat -Fc topcoat >"$dump.part") 2>>"$log_file" \
        || [ ! -s "$dump.part" ] \
        || ! (cd "$dir/deploy" && "${compose[@]}" exec -T db pg_restore -f /dev/null) <"$dump.part" >/dev/null 2>>"$log_file"; then
      rm -rf "$dump.part" "$dir/overlay.new"
      finish "$id" refused "$cur" "the database could not be dumped before its migration: nothing was changed (see the output)"
      rm -rf "$req"; return
    fi
    mv "$dump.part" "$dump"
    chown "$owner" "$dump"
    rev_before="$(database_revision)"
  fi
  rm -rf "$dir/overlay.old"
  mv "$dir/overlay" "$dir/overlay.old"
  mv "$dir/overlay.new" "$dir/overlay"
  if recreate "$new_build" && healthy; then
    say "live: $new_build"
    finish "$id" live "$new_build" "the hub runs $new_build"
  else
    say "the hub did not answer with $new_build: back to $cur"
    (cd "$dir/deploy" && "${compose[@]}" logs --tail 40 hub) >>"$log_file" 2>&1 || true
    rm -rf "$dir/overlay.failed"
    mv "$dir/overlay" "$dir/overlay.failed"
    mv "$dir/overlay.old" "$dir/overlay"
    if [ -n "$dump" ]; then
      # stop it before asking: it may be in the middle of its migrations
      (cd "$dir/deploy" && "${compose[@]}" stop hub) >>"$log_file" 2>&1 || true
      rev_after="$(database_revision)"
      if [ -n "$rev_after" ] && [ "$rev_after" != "$rev_before" ] && ! overlay_knows_revision "$rev_after"; then
        stopped=1
        say "THE HUB IS STOPPED: the fix moved the database from ${rev_before:-no revision} to $rev_after, which $cur refuses to start on. To go back, restore the dump from before the fix (what was written since then is lost):"
        restore_commands "$dump" "$cur" | tee -a "$log_file" >&2
        finish "$id" rolled_back "$cur" "the hub did not answer with the fix, which had migrated the database; it was stopped until the dump $dump is restored (commands in the output)"
        rm -rf "$req"; return
      fi
    fi
    if recreate "$cur" && healthy; then
      finish "$id" rolled_back "$cur" "the hub did not answer with the fix; it runs $cur again"
    else
      finish "$id" rolled_back "$cur" "the hub did not answer with the fix, nor after going back: look at it by hand${dump:+; the database dump from before the fix is $dump}"
    fi
  fi
  rm -rf "$req"
}

exec 9>"$spool/.lock"
flock -n 9 || exit 0
queued() {
  local req
  for req in "$spool"/request/*/; do
    [ -f "$req/READY" ] || continue
    one "${req%/}"
  done
}
queued
# what the hub queued while this ran would start this script again, which would start the hub
if [ -n "$stopped" ]; then queued; fi
