#!/bin/sh
# Installed on the dev node as /usr/local/sbin/topcoat-eval-swap (root-owned, 0755) and run as the
# workshop's user through one sudo rule, like topcoat-live-import. It puts one Development test case
# (scripts/dev/dev_cases.py, issue #552) into the workshop, in a repository of its own (#979):
#
#   load NAME  the case's bundle (one branch, main = the case's base; eval_repo.py built and checked
#              it) becomes the origin of the measuring repository NAME, and its clone is removed, so
#              the next repo.sync clones only the base history. What NAME held before is replaced.
#   restore    only after a round with the script before #979, which put a case in the live
#              repository's place: the live origin and clone come back. Otherwise it does nothing.
#   status     the measuring repositories and their bases.
#
# NAME must begin with topcoat-eval- (hub: work_repo.py), so nothing here can touch a repository
# somebody works in, and several cases stand side by side. The hub must know the repository
# (live_dev_cases.py repos NAME), else it hands the node no call for it.
#
# Install (once, as root on the dev node; the paths are the defaults of the node agent):
#   install -o root -g root -m 0755 devnode-eval-swap.sh /usr/local/sbin/topcoat-eval-swap
#   echo '<ssh-user> ALL=(topcoat-dev) NOPASSWD: /usr/local/sbin/topcoat-eval-swap' \
#     > /etc/sudoers.d/topcoat-eval-swap && chmod 0440 /etc/sudoers.d/topcoat-eval-swap
#   visudo -cf /etc/sudoers.d/topcoat-eval-swap
#
# The TOPCOAT_EVAL_* variables exist for the tests; sudo's env_reset drops them, so through the
# sudo rule only the fixed paths below are reached.
set -eu

WORKSHOP=${TOPCOAT_EVAL_WORKSHOP:-/srv/topcoat/node-data/workshop}
REPO=sloppy-topcoat-local
BUNDLES=${TOPCOAT_EVAL_BUNDLES:-/var/tmp}   # NAME.bundle in it
WORKSHOP_USER=${TOPCOAT_EVAL_USER:-topcoat-dev}

ORIGIN="$WORKSHOP/.origin/$REPO.git"
CLONE="$WORKSHOP/$REPO"
KEEP="$WORKSHOP/.eval-keep"   # a name no repository can have (they start with a letter or digit)
MARK=topcoat-eval-base        # in the eval origin: the case's base; never in a live origin

[ "$(id -un)" = "$WORKSHOP_USER" ] || { echo "run as $WORKSHOP_USER (sudo -u $WORKSHOP_USER)" >&2; exit 2; }
if [ -z "${TOPCOAT_EVAL_WORKSHOP:-}" ]; then
  # sudo keeps the caller's HOME; git must not read the caller's configuration
  HOME=$(getent passwd "$WORKSHOP_USER" | cut -d: -f6)
  export HOME
fi
umask 077
LC_ALL=C   # a-z below means just these letters
export LC_ALL

loaded() { [ -d "$KEEP" ]; }

alone() {
  # one load or restore at a time, whatever it is about: two loads of one name would delete each
  # other's half-built origin. The lock ends with the script; the next one waits for it.
  exec 9>"$WORKSHOP/.eval-lock"
  flock -w 300 9 || { echo "another load or restore is still at work: try again" >&2; exit 6; }
}

drop_eval() {
  # only what load made: the origin carries the mark, a live origin never does
  if [ -d "$ORIGIN" ]; then
    [ -f "$ORIGIN/$MARK" ] || { echo "$ORIGIN is not an eval origin: left alone" >&2; exit 5; }
    rm -rf "$ORIGIN"
  fi
  rm -rf "$CLONE"
}

case "${1:-}" in
load)
  name=${2:-}
  # the whole name is checked here, before it becomes part of a path
  case "$name" in
    *[!a-z0-9-]* | topcoat-eval--* | *-) name= ;;   # the hub takes no such name either
    topcoat-eval-?*) [ "${#name}" -le 53 ] || name= ;;
    *) name= ;;
  esac
  [ -n "$name" ] || { echo "load takes the name of a measuring repository (topcoat-eval-...)" >&2; exit 2; }
  bundle="$BUNDLES/$name.bundle"
  origin="$WORKSHOP/.origin/$name.git"
  new="$WORKSHOP/.eval-new-$name.git"   # no repository can have this name
  [ -f "$bundle" ] || { echo "no bundle at $bundle" >&2; exit 3; }
  heads=$(git bundle list-heads "$bundle" 2>/dev/null) || { echo "the bundle at $bundle is not valid" >&2; exit 4; }
  # exactly one ref, refs/heads/main: no tags, no other branch (eval_repo.py checks the fixes)
  [ "$(printf '%s\n' "$heads" | wc -l)" -eq 1 ] || { echo "the bundle must hold one ref, it holds: $heads" >&2; exit 4; }
  base=$(printf '%s\n' "$heads" | awk '$2 == "refs/heads/main" { print $1 }')
  [ -n "$base" ] || { echo "the bundle's only ref must be refs/heads/main, it is: $heads" >&2; exit 4; }
  alone
  # built aside and moved in whole: a load that stops half way leaves no origin at all, and the
  # next load starts afresh
  rm -rf "$new"
  git init --quiet --bare --initial-branch=main "$new"
  git --git-dir="$new" fetch --quiet --no-tags "$bundle" refs/heads/main:refs/heads/main
  # the bundle may have been replaced since it was looked at
  [ "$(git --git-dir="$new" rev-parse refs/heads/main)" = "$base" ] || { echo "the bundle at $bundle changed meanwhile: load it again" >&2; exit 4; }
  printf '%s\n' "$base" >"$new/$MARK"
  mkdir -p "$WORKSHOP/.origin"
  rm -rf "$origin" "${WORKSHOP:?}/$name"
  mv "$new" "$origin"
  echo "loaded: $name main=$base (run repo.sync next)"
  ;;
restore)
  alone
  loaded || { echo "the live repository is in its place: nothing to restore"; exit 0; }
  [ -d "$KEEP/origin.git" ] || { echo "$KEEP holds no origin: restore by hand" >&2; exit 5; }
  drop_eval
  rm -rf "$KEEP/eval-new.git"
  mv "$KEEP/origin.git" "$ORIGIN"
  if [ -d "$KEEP/clone" ]; then mv "$KEEP/clone" "$CLONE"; fi
  rmdir "$KEEP"
  echo "restored: the live origin and clone are back"
  ;;
status)
  if loaded; then echo "a case of an older round is in the live repository's place: run restore"; fi
  for mark in "$WORKSHOP"/.origin/topcoat-eval-*.git/"$MARK"; do
    [ -f "$mark" ] || continue
    dir=${mark%/*}
    name=${dir##*/}
    echo "${name%.git}: main=$(cat "$mark")"
  done
  ;;
*)
  echo "usage: topcoat-eval-swap load NAME|restore|status" >&2
  exit 2
  ;;
esac
