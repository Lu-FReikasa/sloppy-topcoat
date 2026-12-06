#!/bin/sh
# Installed on the dev node as /usr/local/sbin/topcoat-eval-swap (root-owned, 0755) and run as the
# workshop's user through one sudo rule, like topcoat-live-import. It puts one Development test case
# (scripts/dev/dev_cases.py, issue #552) into the workshop and takes it out again:
#
#   load      the live origin and clone of the workshop repository go aside (kept as they are),
#             a fresh origin is made from the case's bundle (one branch, main = the case's base;
#             eval_repo.py built and checked it) and the clone is left out, so the next repo.sync
#             clones only the base history. A second load replaces only the eval origin and clone.
#   restore   the eval origin and clone are deleted, the live ones come back as they were.
#   status    whether a case is loaded, and its base.
#
# The issue pipeline reads one fixed repository (issue_fixes.LIVE_REPO = sloppy-topcoat-local), so a
# case has to sit in its place while it runs. Nothing of the live repository is changed: it is moved
# aside and moved back. Run it while no Development work runs on the hub.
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
BUNDLE=${TOPCOAT_EVAL_BUNDLE:-/var/tmp/topcoat-eval.bundle}
WORKSHOP_USER=${TOPCOAT_EVAL_USER:-topcoat-dev}

ORIGIN="$WORKSHOP/.origin/$REPO.git"
CLONE="$WORKSHOP/$REPO"
KEEP="$WORKSHOP/.eval-keep"   # a name no repository can have (they start with a letter or digit)
MARK=topcoat-eval-base        # in the eval origin: the case's base; never in a live origin
NEW="$KEEP/eval-new.git"      # the eval origin while it is built

[ "$(id -un)" = "$WORKSHOP_USER" ] || { echo "run as $WORKSHOP_USER (sudo -u $WORKSHOP_USER)" >&2; exit 2; }
if [ -z "${TOPCOAT_EVAL_WORKSHOP:-}" ]; then
  # sudo keeps the caller's HOME; git must not read the caller's configuration
  HOME=$(getent passwd "$WORKSHOP_USER" | cut -d: -f6)
  export HOME
fi
umask 077

loaded() { [ -d "$KEEP" ]; }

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
  [ -f "$BUNDLE" ] || { echo "no bundle at $BUNDLE" >&2; exit 3; }
  heads=$(git bundle list-heads "$BUNDLE" 2>/dev/null) || { echo "the bundle at $BUNDLE is not valid" >&2; exit 4; }
  # exactly one ref, refs/heads/main: no tags, no other branch (eval_repo.py checks the fixes)
  [ "$(printf '%s\n' "$heads" | wc -l)" -eq 1 ] || { echo "the bundle must hold one ref, it holds: $heads" >&2; exit 4; }
  base=$(printf '%s\n' "$heads" | awk '$2 == "refs/heads/main" { print $1 }')
  [ -n "$base" ] || { echo "the bundle's only ref must be refs/heads/main, it is: $heads" >&2; exit 4; }
  if loaded; then
    drop_eval
  else
    [ -d "$ORIGIN" ] || { echo "no live origin at $ORIGIN" >&2; exit 3; }
    # the clone first: if this stops half way, the live origin is still in place without a mark,
    # and the next load or restore refuses instead of deleting anything live
    mkdir "$KEEP"
    if [ -d "$CLONE" ]; then mv "$CLONE" "$KEEP/clone"; fi
    mv "$ORIGIN" "$KEEP/origin.git"
  fi
  # built aside and moved in whole: a load that stops here leaves no unmarked origin behind
  rm -rf "$NEW"
  git init --quiet --bare --initial-branch=main "$NEW"
  git --git-dir="$NEW" fetch --quiet --no-tags "$BUNDLE" refs/heads/main:refs/heads/main
  printf '%s\n' "$base" >"$NEW/$MARK"
  mv "$NEW" "$ORIGIN"
  echo "loaded: main=$base (the live origin and clone are kept in $KEEP; run repo.sync next)"
  ;;
restore)
  loaded || { echo "no case is loaded: nothing to restore" >&2; exit 3; }
  [ -d "$KEEP/origin.git" ] || { echo "$KEEP holds no origin: restore by hand" >&2; exit 5; }
  drop_eval
  rm -rf "$NEW"
  mv "$KEEP/origin.git" "$ORIGIN"
  if [ -d "$KEEP/clone" ]; then mv "$KEEP/clone" "$CLONE"; fi
  rmdir "$KEEP"
  echo "restored: the live origin and clone are back"
  ;;
status)
  if loaded && [ -f "$ORIGIN/$MARK" ]; then
    echo "loaded: main=$(cat "$ORIGIN/$MARK")"
  elif loaded; then
    echo "half loaded: $KEEP exists but the origin carries no mark (run load again or restore)"
  else
    echo "live: no case loaded"
  fi
  ;;
*)
  echo "usage: topcoat-eval-swap load|restore|status" >&2
  exit 2
  ;;
esac
