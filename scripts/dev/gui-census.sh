#!/usr/bin/env bash
# GUI census of the live hub (web/scripts/gui-census.mjs): forwards the hub's port to this machine
# over ssh and reads the dev-admin token on the hub host into this process only (never to disk).
#
#   scripts/dev/gui-census.sh [OUT]                    default OUT: ../sloppy-topcoat-docs/gui-census/<date>
#   scripts/dev/gui-census.sh review <OUT> [MODEL]     a local model reads every view (gui-census-review.py)
#   scripts/dev/gui-census.sh pictures                 the pictures of the handbook pages: taken over the
#                                                      faked hub, then stored on the live one
#
# Extra settings go through the environment (VIEWS, SIZES, LANGS, SHELLS, OPEN, SHOTS, CHANNEL, see the
# .mjs). Without a hub: `cd web && npm run gui-census` (the faked hub).
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck disable=SC1091
[ -f "$root/.dev/hosts.env" ] && . "$root/.dev/hosts.env"
host="${TOPCOAT_OVERLAY_HOST:-hub.example.lan}"
rdir="${TOPCOAT_OVERLAY_DIR:-topcoat}"
port="${CENSUS_PORT:-18443}"
mode=census
case "${1:-}" in review | pictures) mode="$1"; shift ;; esac
out="${1:-$root/../sloppy-topcoat-docs/gui-census/$(date +%Y-%m-%d-%H%M)}"

ssh -o BatchMode=yes -o ExitOnForwardFailure=yes -N -L "$port:127.0.0.1:8443" "$host" &
tunnel=$!
trap 'kill $tunnel 2>/dev/null || true' EXIT
sleep 2
TC_TOKEN="$(ssh -o BatchMode=yes "$host" "sed -n 's/^TOPCOAT_DEV_ADMIN_TOKEN=//p' \$HOME/$rdir/deploy/hub.env" | tr -d '\r"'"'")"
[ -n "$TC_TOKEN" ] || { echo "no dev-admin token on the hub host" >&2; exit 1; }
export TC_TOKEN
export BASE="https://127.0.0.1:$port"
if [ "$mode" = review ]; then
  python "$root/scripts/dev/gui-census-review.py" "$out" ${2:+"$2"}
elif [ "$mode" = pictures ]; then
  cd "$root/web"
  export CHANNEL="${CHANNEL-msedge}"
  npm run build
  npm run handbook-pictures
else
  cd "$root/web"
  export CHANNEL="${CHANNEL-msedge}"
  # an open entry on the board; it sits in the "View" menu since Akten A2
  export DEEP="${DEEP-project=Ablage: Topcoat>Board>2.66}"
  OUT="$out" node scripts/gui-census.mjs
fi
