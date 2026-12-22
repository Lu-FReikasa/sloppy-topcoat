#!/usr/bin/env bash
# Local mirror of the CI jobs, so a push does not turn red for something a laptop or a
# cloud session could have caught. See docs/DEVELOPMENT.md ("Check before you push").
#
#   scripts/dev/local-ci.sh [--fast] [part ...]
#
# parts: node web hub e2e desktop shell audit
#   (default: all; --fast skips the slow ones: -race, layout checks, full pytest, e2e, desktop clippy and
#   client tests, audit)
#
# shell runs shellcheck (version as in ci.yml) through uvx, so it needs uv.
# desktop needs cargo (skipped with a line without it); its client tests need the GTK/WebKit dev packages
# CI installs, its Windows clippy the x86_64-pc-windows-gnu target (rustup) and for the client MinGW.
# audit needs network to the advisory databases; the desktop crates are checked when cargo-audit is installed.
# Its findings are listed as `warn` and do not fail the run (like CI's advisories job, which gates nothing):
# an advisory published upstream, or no route to vuln.go.dev, must not turn every branch's check red.
#
# Not covered (CI only): Windows tests (node-windows), Docker image + smoke test.
# `hub` and `e2e` need a PostgreSQL 16 server with pgvector (postgresql-16 + postgresql-16-pgvector);
# the script starts a throw-away cluster in a temp dir on 127.0.0.1:55432 and removes it again.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
FAST=0
PARTS=()
for a in "$@"; do
  case "$a" in
    --fast) FAST=1 ;;
    node | web | hub | e2e | desktop | shell | audit) PARTS+=("$a") ;;
    *) echo "unknown argument: $a" >&2; exit 2 ;;
  esac
done
[ ${#PARTS[@]} -eq 0 ] && PARTS=(node web hub e2e desktop shell audit)

FAILED=()
WARNED=()
SUMMARY=()
run() { # run <label> <dir> <cmd...>
  local label="$1" dir="$2"
  shift 2
  local t0=$SECONDS
  echo "::: $label"
  if (cd "$ROOT/$dir" && "$@"); then
    SUMMARY+=("ok    $((SECONDS - t0))s  $label")
  else
    SUMMARY+=("FAIL  $((SECONDS - t0))s  $label")
    FAILED+=("$label")
  fi
}

advise() { # advise <label> <dir> <cmd...>: like run, but a failure is a warning, not a FAIL
  local label="$1" dir="$2"
  shift 2
  local t0=$SECONDS
  echo "::: $label"
  if (cd "$ROOT/$dir" && "$@"); then
    SUMMARY+=("ok    $((SECONDS - t0))s  $label")
  else
    SUMMARY+=("warn  $((SECONDS - t0))s  $label (advisories found or database unreachable, see above)")
    WARNED+=("$label")
  fi
}

PGPORT=55432
PGDIR=""
pg_start() {
  [ -n "$PGDIR" ] && return 0
  local bin
  bin="$(ls -d /usr/lib/postgresql/*/bin 2>/dev/null | sort -V | tail -1)"
  if [ -z "$bin" ]; then
    echo "no PostgreSQL server found (apt install postgresql postgresql-16-pgvector)" >&2
    return 1
  fi
  PGDIR="$(mktemp -d /tmp/topcoat-pg.XXXXXX)"
  local as=""
  if [ "$(id -u)" = 0 ]; then
    chown postgres "$PGDIR"
    as="su postgres -c"
  fi
  sh_run() { if [ -n "$as" ]; then su postgres -c "$*"; else bash -c "$*"; fi; }
  sh_run "$bin/initdb -D $PGDIR/data -U topcoat --auth=trust >/dev/null" || return 1
  sh_run "$bin/pg_ctl -D $PGDIR/data -o '-p $PGPORT -k $PGDIR -c listen_addresses=127.0.0.1 -c fsync=off -c synchronous_commit=off -c full_page_writes=off' -l $PGDIR/log -w start >/dev/null" || return 1
  sh_run "$bin/createdb -h 127.0.0.1 -p $PGPORT -U topcoat topcoat_test" || return 1
  PG_BIN="$bin"
  export TOPCOAT_TEST_DATABASE_URL="postgresql+psycopg://topcoat@127.0.0.1:$PGPORT/topcoat_test"
  export TOPCOAT_DATABASE_URL="$TOPCOAT_TEST_DATABASE_URL"
  # extension must exist before the migrations run (superuser = topcoat here)
  "$bin/psql" -h 127.0.0.1 -p $PGPORT -U topcoat -d topcoat_test -qc "CREATE EXTENSION IF NOT EXISTS vector" || return 1
}
pg_stop() {
  [ -z "$PGDIR" ] && return 0
  if [ "$(id -u)" = 0 ]; then
    su postgres -c "$PG_BIN/pg_ctl -D $PGDIR/data -m immediate stop >/dev/null" || true
  else
    "$PG_BIN/pg_ctl" -D "$PGDIR/data" -m immediate stop >/dev/null || true
  fi
  rm -rf "$PGDIR"
}
trap pg_stop EXIT

for part in "${PARTS[@]}"; do
  case "$part" in
    node)
      run "node: go vet" node go vet ./...
      run "node: go vet (windows)" node env GOOS=windows go vet ./...
      if [ $FAST -eq 1 ]; then
        run "node: go test" node go test ./...
      else
        run "node: go test -race" node go test -race ./...
      fi
      if command -v golangci-lint >/dev/null; then
        run "node: golangci-lint" node golangci-lint run
        run "node: golangci-lint (windows)" node env GOOS=windows golangci-lint run
      else
        SUMMARY+=("skip  -     node: golangci-lint (install: cd node && go install github.com/golangci/golangci-lint/v2/cmd/golangci-lint@v2.14.0)")
      fi
      run "node: cross-compile" node env CGO_ENABLED=0 ../scripts/build-node-release.sh "local" /tmp/topcoat-node-local
      ;;
    web)
      [ -d "$ROOT/web/node_modules" ] || run "web: npm ci" web npm ci
      run "web: lint" web npm run lint
      run "web: typecheck" web npm run typecheck
      run "web: vitest" web npm test
      run "web: build" web npm run build
      # the layout checks need a Chromium (npx playwright install chromium; CHROMIUM=<path> for another)
      if [ $FAST -eq 1 ]; then
        SUMMARY+=("skip  -     web: shell-layout/sheets-layout/akten-layout/overlay-layout (--fast)")
      else
        run "web: shell-layout" web npm run shell-layout
        run "web: sheets-layout" web npm run sheets-layout
        run "web: akten-layout" web npm run akten-layout
        run "web: overlay-layout" web npm run overlay-layout
      fi
      ;;
    hub)
      run "hub: uv sync" hub uv sync --frozen
      run "hub: ruff check" hub uv run ruff check .
      run "hub: ruff format --check" hub uv run ruff format --check .
      run "scripts/dev: ruff check" hub uv run ruff check ../scripts/dev
      run "scripts: ruff format --check" hub uv run ruff format --check ../scripts ../node/scripts
      run "hub: mypy (baseline)" hub uv run python scripts/mypy_baseline.py
      run "hub: code rules (baseline)" hub uv run python scripts/code_rules_baseline.py
      if [ $FAST -eq 1 ]; then
        SUMMARY+=("skip  -     hub: pytest/migrations (--fast)")
      elif pg_start; then
        run "hub: migrations up/down/check" hub bash -c \
          "uv run alembic upgrade head && uv run alembic check && uv run alembic downgrade base"
        run "hub: pytest" hub uv run pytest -q -x -n "${TOPCOAT_PYTEST_WORKERS:-4}"
      else
        SUMMARY+=("FAIL  -     hub: no database"); FAILED+=("hub db")
      fi
      ;;
    e2e)
      if [ $FAST -eq 1 ]; then
        SUMMARY+=("skip  -     e2e (--fast)")
      elif pg_start; then
        run "e2e: build node" node env CGO_ENABLED=0 go build -o bin/topcoat-node ./cmd/topcoat-node
        run "e2e: integration test" hub env TOPCOAT_NODE_BIN="$ROOT/node/bin/topcoat-node" \
          uv run pytest -m integration -q -x
      else
        SUMMARY+=("FAIL  -     e2e: no database"); FAILED+=("e2e db")
      fi
      ;;
    desktop)
      if command -v node >/dev/null; then
        run "browser extension: node --test" desktop/browser-extension npm test
      fi
      if ! command -v cargo >/dev/null; then
        SUMMARY+=("skip  -     desktop: no cargo (install Rust from https://rustup.rs)")
        continue
      fi
      run "desktop helper: cargo fmt --check" desktop/helper cargo fmt --check
      run "desktop helper: cargo test" desktop/helper cargo test --locked
      run "desktop client: cargo fmt --check" desktop/src-tauri cargo fmt --check
      if [ $FAST -eq 1 ]; then
        SUMMARY+=("skip  -     desktop: windows clippy, client tests (--fast)")
        continue
      fi
      WIN_TARGET=0
      rustup target list --installed 2>/dev/null | grep -qx x86_64-pc-windows-gnu && WIN_TARGET=1
      if [ $WIN_TARGET -eq 1 ]; then
        run "desktop helper: clippy (windows)" desktop/helper \
          cargo clippy --locked --target x86_64-pc-windows-gnu -- -D warnings
      else
        SUMMARY+=("skip  -     desktop: windows clippy (rustup target add x86_64-pc-windows-gnu)")
      fi
      if pkg-config --exists webkit2gtk-4.1 gtk+-3.0 2>/dev/null; then
        run "desktop client: cargo test --lib" desktop/src-tauri cargo test --locked --lib
      else
        SUMMARY+=("skip  -     desktop client: cargo test (needs libwebkit2gtk-4.1-dev libgtk-3-dev, see ci.yml)")
      fi
      if [ $WIN_TARGET -eq 1 ] && command -v x86_64-w64-mingw32-gcc >/dev/null; then
        run "desktop client: clippy (windows)" desktop/src-tauri \
          cargo clippy --locked --target x86_64-pc-windows-gnu -- -D warnings
      else
        SUMMARY+=("skip  -     desktop client: windows clippy (needs the windows target and gcc-mingw-w64-x86-64)")
      fi
      ;;
    shell)
      if command -v uvx >/dev/null; then
        sc_version="$(sed -n 's/^  SHELLCHECK_VERSION: "\(.*\)"$/\1/p' "$ROOT/.github/workflows/ci.yml")"
        run "shell: shellcheck" . bash -c \
          "git ls-files -z '*.sh' | xargs -0 uvx -q --from 'shellcheck-py==$sc_version' shellcheck -S warning"
      else
        SUMMARY+=("skip  -     shell: shellcheck (needs uv: https://docs.astral.sh/uv/)")
      fi
      ;;
    audit)
      if [ $FAST -eq 1 ]; then
        SUMMARY+=("skip  -     audit (--fast)")
        continue
      fi
      advise "audit: web, hub, node (make audit)" . make audit
      if command -v cargo-audit >/dev/null; then
        advise "audit: desktop crates (make audit-desktop)" . make audit-desktop
      else
        SUMMARY+=("skip  -     audit: desktop crates (cargo install cargo-audit --locked --version 0.23.0)")
      fi
      ;;
  esac
done

echo
echo "=== summary (CI-only: windows tests, docker image + smoke test) ==="
printf '%s\n' "${SUMMARY[@]}"
[ ${#WARNED[@]} -gt 0 ] && echo "WARNINGS (not failing): ${WARNED[*]}"
[ ${#FAILED[@]} -eq 0 ] && echo "ALL OK" || { echo "FAILED: ${FAILED[*]}"; exit 1; }
