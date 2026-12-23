#!/usr/bin/env bash
# Wake a sleeping machine through the hub and wait until ssh answers (up to 3 minutes).
#
#   scripts/dev/wake-node.sh SSH_HOST NODE_NAME
#
# The hub is asked on TOPCOAT_OVERLAY_HOST with the admin token of its hub.env, so no token leaves
# that machine (as remote-ci.sh does it). An empty NODE_NAME only waits. Exit 1 when the host does
# not answer in time.
set -euo pipefail
host="$1"
node="${2:-}"
ssh -o ConnectTimeout=5 -o BatchMode=yes "$host" true 2>/dev/null && exit 0
# a caller that only read hosts.env does not hand its values on to this process: without the hub's
# address the script waited its three minutes and woke nothing (2026-12-23)
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck disable=SC1091
if [ -z "${TOPCOAT_OVERLAY_HOST:-}" ] && [ -f "$root/.dev/hosts.env" ]; then . "$root/.dev/hosts.env"; fi
hubhost="${TOPCOAT_OVERLAY_HOST:-}"
[ -n "$node" ] && [ -n "$hubhost" ] || echo "no node name or hub address: only waiting for $host" >&2
rdir="${TOPCOAT_OVERLAY_DIR:-topcoat}"
# The hub still counts a machine that just suspended as connected for about a minute and answers
# 409 already_online: ask again every 30 seconds while waiting.
wake() {
  [ -n "$node" ] && [ -n "$hubhost" ] || return 0
  echo "$host asleep: asking the hub to wake node $node"
  # shellcheck disable=SC2087  # $node is expanded here on purpose, the rest on the hub host
  ssh "$hubhost" sh -s <<EOF || echo "wake request failed; waiting anyway"
set -e
tok="\$(grep -E '^TOPCOAT_DEV_ADMIN_TOKEN=' "\$HOME/$rdir/deploy/hub.env" | head -1 | cut -d= -f2- | tr -d "'\"")"
id="\$(curl -sk -H "Authorization: Bearer \$tok" https://127.0.0.1:8443/api/nodes \
  | python3 -c 'import json,sys; print(next((n["id"] for n in json.load(sys.stdin) if n.get("name")=="$node"),""))')"
[ -n "\$id" ] || { echo "no node named $node"; exit 1; }
curl -sk -o /dev/null -w "wake: HTTP %{http_code}\n" -X POST -H "Authorization: Bearer \$tok" \
  "https://127.0.0.1:8443/api/nodes/\$id/wake"
EOF
}
wake
for _ in $(seq 1 36); do
  ssh -o ConnectTimeout=5 -o BatchMode=yes "$host" true 2>/dev/null && { echo " awake"; exit 0; }
  printf '.'
  sleep 5
  i=$((${i:-0} + 1))
  [ $((i % 6)) -eq 0 ] && wake
done
echo " $host did not answer within 3 minutes" >&2
exit 1
