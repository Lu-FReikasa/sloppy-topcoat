#!/usr/bin/env bash
# Run the hub tests, lint and formatting on a dedicated Linux machine with Docker (more cores than
# a laptop, no WSL). Only the files that differ from origin/main are shipped after the first run,
# the throw-away pgvector keeps running between runs, so a targeted run takes seconds.
#
#   scripts/dev/remote-ci.sh                    all hub tests (~2 minutes on 12 cores)
#   scripts/dev/remote-ci.sh changed            only the tests that belong to the changed files
#   scripts/dev/remote-ci.sh tests/test_x.py -k pools     any pytest arguments
#   scripts/dev/remote-ci.sh slow [pytest args]  slow mode: node delays, each test 3 times, 4 workers
#                                               (hub/tests/slowmode.py; SLOW_* settings pass through)
#   scripts/dev/remote-ci.sh lint               ruff check + format --check + mypy (baseline)
#   scripts/dev/remote-ci.sh fmt                ruff format on the changed Python files, copied back here
#   scripts/dev/remote-ci.sh reset              ship the whole tree again (when the copy there looks wrong)
#   scripts/dev/remote-ci.sh stop               stop the pgvector container on the machine
#
# Configuration: TOPCOAT_CI_HOST (an ssh target) comes from the environment or from .dev/hosts.env
# (gitignored; template: scripts/dev/hosts.env.example). Optional: WORKERS (default 10),
# TOPCOAT_CI_DIR (directory on the machine, default tc-ci). Nothing of the repository's history is
# sent; the release-script tests get a throw-away git repository on branch main.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
here="$root/scripts/dev"
# shellcheck disable=SC1091
[ -f "$root/.dev/hosts.env" ] && . "$root/.dev/hosts.env"
host="${TOPCOAT_CI_HOST:?set TOPCOAT_CI_HOST (environment or .dev/hosts.env)}"
dir="${TOPCOAT_CI_DIR:-tc-ci}"
cd "$root"

mode="tests"
case "${1:-}" in
  changed | lint | fmt | reset | stop | slow) mode="$1"; shift ;;
esac

# --- wake: the test host sleeps when idle (#947); the hub wakes it by name (#949) --------------
# TOPCOAT_CI_NODE names the host's node on the hub; the hub is asked on TOPCOAT_OVERLAY_HOST with the
# admin token of its hub.env, so no token leaves that machine. Without both, the script only waits.
# a run holds the test host awake: its node's idle sleep would suspend it mid-suite (2026-12-12)
INHIBIT="systemd-inhibit --what=sleep --mode=block --who=remote-ci --why=tests"

wake_host() {
  ssh -o ConnectTimeout=5 -o BatchMode=yes "$host" true 2>/dev/null && return 0
  local node="${TOPCOAT_CI_NODE:-}" hubhost="${TOPCOAT_OVERLAY_HOST:-}"
  local rdir="${TOPCOAT_OVERLAY_DIR:-topcoat}"
  if [ -n "$node" ] && [ -n "$hubhost" ]; then
    echo "test host asleep: asking the hub to wake node $node"
    # shellcheck disable=SC2087  # $node is expanded here on purpose, the rest on the hub host
    ssh "$hubhost" sh -s <<EOF || echo "wake request failed; waiting anyway"
set -e
tok="\$(grep -E '^TOPCOAT_DEV_ADMIN_TOKEN=' "\$HOME/$rdir/deploy/hub.env" | head -1 | cut -d= -f2- | tr -d "'\"")"
id="\$(curl -sk -H "Authorization: Bearer \$tok" https://127.0.0.1:8443/api/nodes \
  | python3 -c 'import json,sys; print(next((n["id"] for n in json.load(sys.stdin) if n.get("name")=="$node"),""))')"
[ -n "\$id" ] || { echo "no node named $node"; exit 1; }
# a host that just fell asleep is still "connected" for about a minute: the hub answers 409
# already_online then, so ask again until it sees the node gone (2026-12-18)
for try in 1 2 3 4 5 6; do
  code="\$(curl -sk -o /dev/null -w "%{http_code}" -X POST -H "Authorization: Bearer \$tok" \
    "https://127.0.0.1:8443/api/nodes/\$id/wake")"
  echo "wake: HTTP \$code"
  [ "\$code" = 409 ] || break
  sleep 15
done
EOF
  else
    echo "test host does not answer (set TOPCOAT_CI_NODE in .dev/hosts.env to wake it through the hub)"
  fi
  for _ in $(seq 1 36); do
    ssh -o ConnectTimeout=5 -o BatchMode=yes "$host" true 2>/dev/null && { echo " awake"; return 0; }
    printf '.'
    sleep 5
  done
  echo " the test host did not answer within 3 minutes" >&2
  exit 1
}
wake_host

if [ "$mode" = "stop" ]; then
  ssh "$host" "docker rm -f tc-ci-pg >/dev/null 2>&1; echo stopped"
  exit 0
fi

# --- ship: the full tree once, afterwards only the delta against origin/main -------------------
# read once: a fetch in another checkout of this repository can move origin/main during the run, and the
# commit noted on the test host must be the one the delta was made against
main_commit="$(git rev-parse origin/main)"
# a renamed file counts under both names: the host has to drop the old one or get it back
changed_files() {
  { git diff --name-only --no-renames "$main_commit"; git ls-files --others --exclude-standard; } | sed '/^nul$/d' | sort -u
}

ship_full() {
  local list
  list="$(mktemp)"
  # a tracked file whose deletion is not staged is still listed; tar would fail on it (its message is hidden)
  git ls-files --cached --others --exclude-standard -z | grep -zv '^nul$' \
    | while IFS= read -r -d '' f; do if [ -e "$f" ] || [ -L "$f" ]; then printf '%s\0' "$f"; fi; done > "$list"
  ssh "$host" "mkdir -p ~/$dir && docker run --rm -v ~/$dir:/w alpine rm -rf /w/src /w/manifest && mkdir -p ~/$dir/src"
  tar --null -T "$list" -cf - 2>/dev/null | ssh "$host" "tar -xmf - -C ~/$dir/src"
  ssh "$host" "cd ~/$dir/src && git init -q -b main && git add -A && git -c user.email=ci@example.lan -c user.name=ci commit -qm ci && : > ~/$dir/manifest"
  rm -f "$list"
}

ship_delta() {
  local now prev all gone have
  now="$(mktemp)"; prev="$(mktemp)"; all="$(mktemp)"; gone="$(mktemp)"; have="$(mktemp)"
  changed_files > "$now"
  { ssh "$host" "cat ~/$dir/manifest 2>/dev/null || true"
    git diff --name-only --no-renames "$shipped" "$main_commit"; } > "$prev"   # what main itself changed since the last run
  # what was shipped last time is sent again, so a file that went back to origin/main is restored
  sort -u "$now" "$prev" > "$all"
  : > "$gone"; : > "$have"
  while IFS= read -r f; do
    [ -z "$f" ] && continue
    if [ -e "$f" ]; then printf '%s\n' "$f" >> "$have"; else printf '%s\n' "$f" >> "$gone"; fi
  done < "$all"
  if [ -s "$gone" ]; then
    ssh "$host" "cd ~/$dir/src && xargs -r rm -f" < "$gone"
  fi
  if [ -s "$have" ]; then
    tar -T "$have" -cf - 2>/dev/null | ssh "$host" "tar -xmf - -C ~/$dir/src"
  fi
  ssh "$host" "cat > ~/$dir/manifest && echo $main_commit > ~/$dir/base" < "$now"
  CHANGED_FILE="$now"
  rm -f "$prev" "$all" "$gone" "$have"
}

# The tree on the test host was made from this origin/main. Without it, or when this checkout does not
# know that commit, the delta would miss what main changed since: the whole tree goes again.
shipped="$(ssh "$host" "test -f ~/$dir/manifest && cat ~/$dir/base 2>/dev/null" || true)"
if [ "$mode" = "reset" ] || ! git cat-file -e "${shipped:-none}^{commit}" 2>/dev/null; then
  ship_full
  shipped="$main_commit"
  CHANGED_FILE="$(mktemp)"
  changed_files > "$CHANGED_FILE"
  ssh "$host" "cat > ~/$dir/manifest && echo $shipped > ~/$dir/base" < "$CHANGED_FILE"
  [ "$mode" = "reset" ] && { echo "tree shipped"; exit 0; }
  ship_delta   # the first run may already have uncommitted changes the full tar did not see
else
  ship_delta
fi
scp -q "$here/remote-hub-tests.sh" "$host:$dir/remote-hub-tests.sh"

uvrun() { # uvrun <shell command inside the hub directory>
  ssh "$host" "mkdir -p ~/$dir/venv ~/$dir/uvcache && $INHIBIT docker run --rm -v ~/$dir/src:/src -v ~/$dir/venv:/venv -v ~/$dir/uvcache:/uvcache -e UV_PROJECT_ENVIRONMENT=/venv -e UV_CACHE_DIR=/uvcache -e UV_LINK_MODE=copy -w /src/hub tc-ci-uv bash -c 'uv sync --quiet --frozen; $1'"
}
# sed and if, not grep and &&: no match, or a deleted file as the last one, would end the script (pipefail)
hub_py_changed() { sed -n '/^hub\/.*\.py$/p' "$CHANGED_FILE" | while IFS= read -r f; do if [ -e "$f" ]; then printf '%s\n' "${f#hub/}"; fi; done; }

case "$mode" in
  lint)
    uvrun 'uv run --frozen ruff check src tests && uv run --frozen ruff format --check src tests && uv run --frozen python scripts/mypy_baseline.py && uv run --frozen python scripts/code_rules_baseline.py'
    ;;
  fmt)
    files="$(hub_py_changed | tr '\n' ' ')"
    if [ -z "$files" ]; then echo "no changed Python files"; exit 0; fi
    uvrun "uv run --frozen ruff check --fix -q $files; uv run --frozen ruff format $files"
    # copy the formatted files back (the Windows tree keeps its own line endings out of it: ruff writes LF,
    # git's autocrlf turns it into the working-tree style on the next add)
    # shellcheck disable=SC2086
    ssh "$host" "cd ~/$dir/src/hub && tar -cf - $files" | tar -xf - -C "$root/hub"
    echo "formatted: $files"
    ;;
  changed)
    sel=""
    while IFS= read -r f; do
      case "$f" in
        hub/tests/test_*.py) [ -e "$f" ] && sel="$sel ${f#hub/}" ;;
        hub/src/topcoat_hub/*.py) # a case pattern's * matches / too: this covers the subpackages
          stem="$(basename "$f" .py)"
          for t in hub/tests/test_${stem}*.py; do [ -e "$t" ] && sel="$sel ${t#hub/}"; done ;;
      esac
    done < "$CHANGED_FILE"
    if [ -n "$sel" ]; then
      sel="$(printf '%s\n' $sel | sort -u | tr '\n' ' ')"
    else
      if ! grep -q '^hub/' "$CHANGED_FILE"; then echo "nothing under hub/ changed: no hub test picked (some read proto/, scripts/ or web/: name them or run all)"; exit 0; fi
      echo "no test is named after the changed files; running everything"
    fi
    # shellcheck disable=SC2086
    ssh "$host" "WORKERS=${WORKERS:-10} TOPCOAT_CI_DIR=\$HOME/$dir $INHIBIT bash ~/$dir/remote-hub-tests.sh $sel"
    ;;
  slow)
    slowenv="SLOW_MODE=1 SLOW_COUNT=${SLOW_COUNT:-3} SLOW_NODE_MS=${SLOW_NODE_MS:-250}"
    slowenv="$slowenv SLOW_WAIT_FACTOR=${SLOW_WAIT_FACTOR:-2} ${SLOW_SEED:+SLOW_SEED=$SLOW_SEED}"
    ssh "$host" "$slowenv WORKERS=${WORKERS:-4} TOPCOAT_CI_DIR=\$HOME/$dir $INHIBIT bash ~/$dir/remote-hub-tests.sh $*"
    ;;
  tests)
    ssh "$host" "WORKERS=${WORKERS:-10} TOPCOAT_CI_DIR=\$HOME/$dir $INHIBIT bash ~/$dir/remote-hub-tests.sh $*"
    ;;
esac
