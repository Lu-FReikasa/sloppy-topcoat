#!/bin/sh
# `pytest` of the workshop test image (see Dockerfile). Runs as an arbitrary unprivileged user.
set -u
PY=/opt/venv/bin/python

if [ ! -f /work/hub/pyproject.toml ] || [ ! -d /work/hub/src/topcoat_hub ]; then
    exec "$PY" -m pytest -p no:cacheprovider "$@"
fi

# One test file (the quick check: the template's `pytest -q` plus a path) is a check of the hub
# alone: no web gate, no workers. The whole run has no .py argument.
QUICK=""
GUI=""
for arg in "$@"; do
  case "$arg" in tests/test_gui_readers.py) GUI=1 ;; *.py) QUICK=1 ;; esac
done
# A change of web/ alone (issue_fixes.GUI_TESTS, given by the hub): the web gate, the hub tests that
# read web/ (the list in that file) and the web tests; not the whole hub suite, not the node.
GUI_MARK="=== gui-only change: the hub tests that read web/, then the web checks"
if [ -n "$GUI" ]; then
  QUICK=""
  # shellcheck disable=SC2046  # file names without blanks, one argument each
  set -- "$@" $(sed -n 's/^    "\(test_[a-z0-9_]*\.py\)",$/tests\/\1/p' /work/hub/tests/test_gui_readers.py)
  echo "$GUI_MARK"
fi

# Web gate first (live 2026-12-10: two of four drafts ran the 14 minute hub suite and then failed on one
# tsc or eslint line that takes seconds to find). Lint and typecheck of web/ run before the hub tests.
# A failure does not end the run (#981): the packages are the image's, so on a checkout with another
# web/ the typecheck fails whatever was changed, and a change of the hub alone must still be judged by
# the hub's checks. This script cannot see what was changed; the hub can: it stops the run at
# "=== web gate failed" (issue_fixes.WEB_GATE_FAILED) when the draft touches web/ or proto/. A run that
# goes on repeats the failure below WEB_MARK and stays red.
web_links() {
  ( cd "$1/web" && mkdir -p node_modules \
    && for pkg in /opt/web/node_modules/* /opt/web/node_modules/.[!.]*; do \
         ln -sfn "$pkg" "node_modules/$(basename "$pkg")"; done )
}
GATE=/work
web_gate=0
if [ -z "$QUICK" ] && [ -f /work/web/package.json ] && [ -d /opt/web/node_modules ] && [ -d /work/hub/src/topcoat_hub ]; then
  if [ ! -e /work/.git ]; then   # /work may not be writable for this user (see below)
    GATE=/tmp/gate; mkdir -p "$GATE" && cp -R --no-preserve=ownership /work/web /work/proto "$GATE"/ || GATE=""
  fi
  if [ -n "$GATE" ]; then
    echo "=== web gate: lint, typecheck"
    export HOME=/tmp
    # both run: a lint line must not hide a type error (live 2026-12-27: a doubled function showed
    # two repair rounds late)
    ( web_links "$GATE" && cd "$GATE/web" && { rc=0; npm run --silent lint || rc=$?; \
      npm run --silent typecheck || rc=$?; exit "$rc"; } ) \
      > /tmp/web-gate.log 2>&1 || web_gate=$?
    head -c 8000 /tmp/web-gate.log
    if [ "$web_gate" -ne 0 ]; then
      echo
      echo "=== web gate failed: the hub's checks go on"
    fi
  fi
fi

# Hub gate: ruff and the type check against its baseline, before the hub suite (live 2026-12-11, 2.37:
# a draft passed a NodeInventory row where a dict was wanted and called node_summary with keywords it
# does not take; mypy names both in 15 s, the suite found them after 15 min). Line length and import
# order are left to the formatter (mechanical; RUF100 then flags the noqa of E501). Both checks run, so
# one run names all faults. Caches go to /tmp: the copy may not be writable for this user.
if [ -f /work/hub/scripts/mypy_baseline.py ]; then
  echo "=== hub gate: ruff, mypy"
  export HOME=/tmp MYPY_CACHE_DIR=/tmp/mypy-cache RUFF_CACHE_DIR=/tmp/ruff-cache
  HUBGATE=/work/hub
  if [ ! -w /work/hub ]; then
    mkdir -p /tmp/hubgate && cp -R --no-preserve=ownership /work/hub /tmp/hubgate/ && HUBGATE=/tmp/hubgate/hub
  fi
  gate=0
  ( cd "$HUBGATE" && "$PY" -m ruff check --output-format concise --extend-ignore E501,I001,RUF100 src tests ) || gate=1
  ( cd "$HUBGATE" && "$PY" scripts/mypy_baseline.py ) || gate=1
  [ "$gate" = 0 ] || exit 65
fi

# The hub tests need PostgreSQL with pgvector. The container has no network and a read-only root,
# so the database lives in /tmp and is gone with the container.
PGBIN=$(ls -d /usr/lib/postgresql/*/bin | tail -n 1)
export HOME=/tmp
ME=$(id -u)
# PostgreSQL refuses to run as a user without an entry in the passwd file.
printf 'tester:x:%s:%s:tester:/tmp:/bin/sh\n' "$ME" "$(id -g)" > /tmp/passwd
printf 'tester:x:%s:\n' "$(id -g)" > /tmp/group
export NSS_WRAPPER_PASSWD=/tmp/passwd NSS_WRAPPER_GROUP=/tmp/group
export LD_PRELOAD=/usr/lib/x86_64-linux-gnu/libnss_wrapper.so

"$PGBIN/initdb" -D /tmp/pgdata -U topcoat --auth=trust --no-sync -E UTF8 --locale=C.UTF-8 \
    > /tmp/initdb.log 2>&1 || { cat /tmp/initdb.log; exit 70; }
"$PGBIN/pg_ctl" -D /tmp/pgdata -l /tmp/pg.log -w -t 60 \
    -o "-c listen_addresses=127.0.0.1 -c unix_socket_directories=/tmp -c fsync=off -c synchronous_commit=off -c full_page_writes=off -c shared_buffers=128MB -c max_connections=200" \
    start > /dev/null || { cat /tmp/pg.log; exit 71; }
"$PGBIN/createdb" -h 127.0.0.1 -U topcoat topcoat_test || exit 72

export TOPCOAT_TEST_DATABASE_URL=postgresql+psycopg://topcoat@127.0.0.1:5432/topcoat_test
# The workshop copy has no .git, and the release-script tests need a repository. /work may not be
# writable for this user (a rootless Docker daemon maps the user to another owner than the copy's),
# so the throw-away repository is made in a copy of the tree in /tmp, and the tests run there.
WORK=/work
if [ ! -e /work/.git ]; then
  WORK=/tmp/work
  mkdir -p "$WORK" && cp -R --no-preserve=ownership /work/. "$WORK"/ || exit 74
  ( cd "$WORK" && git init -q && git add -A >/dev/null 2>&1 \
    && git -c user.name=workshop -c user.email=workshop@example.lan commit -q -m workshop \
    && git update-ref refs/remotes/origin/main HEAD ) >/dev/null 2>&1 || true
fi
export PYTHONPATH="$WORK/hub/src" TOPCOAT_PROTO_ROOT="$WORK/proto"
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0="$WORK"
cd "$WORK/hub" || exit 73
# The output streams (the workshop kills a run that is silent too long) and is kept in a file for
# the summary at the end; plain sh has no pipefail, so the exit code goes through a file.
# Workers: the container's CPU quota (cgroup v2 cpu.max) less one, and at most one per 450 MB of
# /tmp, where the suite keeps its database and every worker's throw-away databases (live
# 2026-12-11: four workers filled a 1 GB /tmp, PostgreSQL stopped and hundreds of tests failed);
# WORKSHOP_PYTEST_WORKERS, when set, wins.
# A quick check runs without workers: starting them costs more than the file.
if [ -z "${WORKSHOP_PYTEST_WORKERS:-}" ] && [ -n "$QUICK" ]; then
  WORKSHOP_PYTEST_WORKERS=0
fi
if [ -z "${WORKSHOP_PYTEST_WORKERS:-}" ]; then
  cpus=$(awk '$1 != "max" { printf "%d", $1 / $2 }' /sys/fs/cgroup/cpu.max 2>/dev/null)
  case "$cpus" in ''|*[!0-9]*|0) cpus=$(nproc 2>/dev/null || echo 2) ;; esac
  tmp_mb=$(df -Pm /tmp 2>/dev/null | awk 'NR == 2 { print $2 }')
  case "$tmp_mb" in ''|*[!0-9]*) tmp_mb=1024 ;; esac
  WORKSHOP_PYTEST_WORKERS=$((cpus - 1))
  [ "$WORKSHOP_PYTEST_WORKERS" -gt $((tmp_mb / 450)) ] && WORKSHOP_PYTEST_WORKERS=$((tmp_mb / 450))
  [ "$WORKSHOP_PYTEST_WORKERS" -lt 1 ] && WORKSHOP_PYTEST_WORKERS=1
fi
# pytest's summary lines name a test file; captured log records also start with ERROR (live
# 2026-12-12: fifteen of them filled the list and no red test was named)
SUMMARY='^(FAILED|ERROR) [^ []*tests/'
# What failed, said again at the end: only the start and the end of the output are kept, and the web
# part can push the hub's summary out. With the line that counts it, the hub knows that the list is
# whole. A summary line often says only "assert 'failed' == 'passed'"; the exception behind it
# stands in a captured log far above the cut (live 2026-12-12, 2.53). known_red.py compares the
# errors of two runs by the last part: its header, its 12 lines and their 300 characters are known there.
say_again() {
  echo "=== hub failures (again)"
  grep -E "$SUMMARY" /tmp/hub-tests.log | head -n 15 | cut -c1-800
  grep -E '^[= ]*[0-9]+ (passed|failed|error|skipped).* in [0-9.]+s' /tmp/hub-tests.log | tail -n 1
  echo "=== the errors behind them, asserts too (times seen)"
  grep -E "^(E +)?[A-Za-z_.]*(Error|Exception): |^E +assert " /tmp/hub-tests.log | cut -c1-300 \
    | sed -E 's/^E +//' | sort | uniq -c | sort -rn | head -n 12
}
echo "=== hub tests: $WORKSHOP_PYTEST_WORKERS workers"
rm -f /tmp/hub-rc
# COLUMNS: without a terminal pytest cuts a summary line at 80 characters, often before the message
{ COLUMNS=200 "$PY" -m pytest -p no:cacheprovider -n "$WORKSHOP_PYTEST_WORKERS" "$@"; echo $? > /tmp/hub-rc; } 2>&1 | tee /tmp/hub-tests.log
rc=$(cat /tmp/hub-rc 2>/dev/null)
case "$rc" in
  ''|*[!0-9]*)
    # no exit code: the file could not be written (a full /tmp) or pytest never ended. Never green.
    echo "=== the hub tests left no exit code (is /tmp full?): the run counts as failed"
    rc=75 ;;
esac
"$PGBIN/pg_ctl" -D /tmp/pgdata -m immediate stop > /dev/null 2>&1

# A run of one test file (repo.test_start with path, the hub's quick check of a draft's new test
# before the whole suite, 2026-12-11) ends here: the web tests belong to the whole run.
if [ -n "$QUICK" ]; then
  echo "=== quick check of $*: the web tests are left to the whole run"
  [ "$rc" -eq 0 ] || say_again
  exit $rc
fi

# The web checks of the same repository: lint and typecheck ran in the gate above (GATE is set), the
# tests run here. The header stays the one the hub looks for (issue_fixes.WEB_MARK). The packages
# are in the image; the root file system is read-only, so the copy gets a writable node_modules of
# links to them. A failure fails the run.
if [ -f "$WORK/web/package.json" ] && [ -d /opt/web/node_modules ]; then
  echo "=== web: lint, typecheck, tests"
  web=0
  if [ "$web_gate" -ne 0 ]; then
    # again, below the hub's summary: the hub reads the end of the output
    grep -v '^[[:space:]]*$' /tmp/web-gate.log | head -n 12 | cut -c1-200
    echo "(lint or typecheck failed before the hub's checks; the web tests were not run)"
    web=$web_gate
  elif [ -n "${GATE:-}" ]; then
    ( web_links "$WORK" && cd "$WORK/web" && npm test ) || web=$?
  else
    ( web_links "$WORK" && cd "$WORK/web" && npm run --silent lint && npm run --silent typecheck && npm test ) || web=$?
  fi
  [ "$rc" -eq 0 ] && rc=$web
fi
# The node (Go, D155), last so that its result stands at the end of the kept output. It does not
# change the exit code: the hub judges a draft that touches node/ or proto/ by the last line
# (issue_fixes.NODE_OK), and a red node part is not the fault of a draft that touches neither. No
# network: the modules of node/go.sum are in the image. The output streams (the workshop ends a run
# that is silent too long).
node=""
if [ -z "$GUI" ] && [ -f "$WORK/node/go.mod" ] && [ -x /usr/local/go/bin/go ]; then
  echo "=== node: gofmt, vet, test"
  rm -rf /tmp/pgdata /tmp/gate /tmp/mypy-cache /tmp/ruff-cache
  rm -f /tmp/node-rc /tmp/gofmt.diff
  { ( cd "$WORK/node" \
    && export HOME=/tmp GOCACHE=/tmp/go-build GOMODCACHE=/opt/gomod GOPROXY=off GOTOOLCHAIN=local \
         PATH="/usr/local/go/bin:$PATH" \
    && unformatted=$(gofmt -l .) \
    && { for f in $unformatted; do echo "gofmt: $f is not formatted (its layout, not its code)"; done; \
         [ -z "$unformatted" ] || gofmt -d $unformatted | head -n 40 > /tmp/gofmt.diff; } \
    && echo "go vet (linux)" && go vet ./... && echo "go vet (windows)" && GOOS=windows go vet ./... \
    && echo "go test" && go test ./... && [ -z "$unformatted" ] ); echo $? > /tmp/node-rc; } 2>&1 | tee /tmp/node.log | stdbuf -oL cut -c1-300
  node=$(cat /tmp/node-rc 2>/dev/null)
  if [ "$node" != 0 ]; then
    # again and short, after the logs of the tests: the lines a repair needs
    echo "=== node failures (again)"
    grep '^gofmt: ' /tmp/node.log | head -n 6 | cut -c1-200
    # what gofmt would change: here, because the packages' lines would push it out of what is kept;
    # above the tests and short (2000 bytes), because of a long text only the end is kept. Marked, so
    # that a line of Go in it is not read as an error of the run (fix_repair, failure_print)
    [ ! -s /tmp/gofmt.diff ] || cut -c1-200 /tmp/gofmt.diff \
      | awk '(n += length($0) + 8) > 2000 { exit } { print "gofmt| " $0 }'
    # which tests first, all of them, then the lines that say why
    grep -E '^ *--- FAIL|^FAIL|^panic:' /tmp/node.log | head -n 12 | cut -c1-200
    grep -E '_test\.go:[0-9]+:|\.go:[0-9]+:[0-9]+:' /tmp/node.log | head -n 12 | cut -c1-200
  fi
fi
[ "$rc" -eq 0 ] || say_again
if [ -n "$node" ]; then
  if [ "$node" = 0 ]; then echo "=== node: ok"; else echo "=== node: failed"; fi
fi
[ -z "$GUI" ] || echo "$GUI_MARK"  # again: the hub reads the end of the output
exit $rc
