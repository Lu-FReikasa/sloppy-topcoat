#!/usr/bin/env bash
# Move the tool nodes that read Docker over tcp:// to the node's own read proxy on a unix socket
# (#388, #406). The order matters, because the hub with the dh01 migration refuses tcp:// and moves
# every stored tcp:// value to unix:///run/topcoat-docker-read.sock:
#
#   scripts/dev/tools-docker-move.sh check            which nodes still use tcp://, and each tool host's state
#   scripts/dev/tools-docker-move.sh proxy [HOST...]  1. set up the read proxy on the tool hosts (INSTALL-NODE section 4)
#   (deploy the hub with dh01 as usual)               2. the hub moves the stored values to the proxy's socket
#   scripts/dev/tools-docker-move.sh cleanup [HOST...] 3. stop the old TCP proxy, once the new one answers
#
# Every step can run again: it changes only what is not yet as it should be. `cleanup` refuses
# while the hub still has a tcp:// node or the read proxy on that host fails its test.
#
# Environment (or .dev/hosts.env):
#   TOPCOAT_TOOL_HOSTS     ssh targets of the tool hosts, separated by spaces (user@vm-docker1.example.lan ...)
#   TOPCOAT_OVERLAY_HOST   ssh target of the hub host, for `check` and the guard of `cleanup` (unset = skipped)
#   TOPCOAT_NODE_BIN       the node binary on the tool hosts (default /usr/local/bin/topcoat-node)
#   TOPCOAT_NODE_USER      the node's service user there (default topcoat-node)
#   TOPCOAT_OLD_PROXY      compose file of the old TCP proxy (default /opt/docker-proxy/compose.yaml)
#   TOPCOAT_OLD_PORT       its port (default 2375)
# The tool hosts need sudo without a password for the ssh user, curl and ss.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck disable=SC1091
[ -f "$root/.dev/hosts.env" ] && . "$root/.dev/hosts.env"

NODE_BIN="${TOPCOAT_NODE_BIN:-/usr/local/bin/topcoat-node}"
NODE_USER="${TOPCOAT_NODE_USER:-topcoat-node}"
OLD_PROXY="${TOPCOAT_OLD_PROXY:-/opt/docker-proxy/compose.yaml}"
OLD_PORT="${TOPCOAT_OLD_PORT:-2375}"
READ_SOCK=/run/topcoat-docker-read.sock # the path INSTALL-NODE and the dh01 migration use
[ -n "${TOPCOAT_TEST_READ_SOCK:-}" ] && READ_SOCK=$TOPCOAT_TEST_READ_SOCK # tests only
SSH=(ssh -o BatchMode=yes)

usage() {
	sed -n '2,21p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
	exit 2
}

# --- what runs on a tool host (bash -s under sudo); variables come in through env ---------------

# The read test of INSTALL-NODE section 4, as the node's user: a read answers, a write and an image
# list are refused, an inspect answer carries no environment. Prints one line, exits 1 on a failure.
REMOTE_TEST='
S=$READ_SOCK
fail() { echo "read proxy: $*"; exit 1; }
[ -S "$S" ] || fail "no socket at $S"
list=$(sudo -u "$NODE_USER" curl -s --max-time 10 --unix-socket "$S" http://x/containers/json) || fail "the node user cannot read the socket"
case "$list" in "["*) ;; *) fail "the container list is not JSON" ;; esac
code=$(sudo -u "$NODE_USER" curl -s -o /dev/null -w "%{http_code}" --max-time 10 --unix-socket "$S" -X POST http://x/containers/topcoat-move-test/restart)
[ "$code" = 403 ] || fail "a restart was not refused (HTTP $code)"
code=$(sudo -u "$NODE_USER" curl -s -o /dev/null -w "%{http_code}" --max-time 10 --unix-socket "$S" http://x/images/json)
[ "$code" = 403 ] || fail "the image list was not refused (HTTP $code)"
id=$(printf "%s" "$list" | grep -o "\"Id\":\"[0-9a-f]*\"" | head -n 1 | cut -d\" -f4 || true)
if [ -n "$id" ]; then
	env=$(sudo -u "$NODE_USER" curl -s --max-time 10 --unix-socket "$S" "http://x/containers/$id/json" | grep -c "\"Env\"" || true)
	[ "$env" = 0 ] || fail "an inspect answer carries the environment"
fi
echo "read proxy: ok"
'

REMOTE_PROXY='
set -euo pipefail
[ -x "$NODE_BIN" ] || { echo "no node binary at $NODE_BIN (set TOPCOAT_NODE_BIN)"; exit 1; }
# the flag package of Go exits 2 on --help: look for the flag in the text, not at the exit code
help=$("$NODE_BIN" docker-read-proxy --help 2>&1 || true)
case "$help" in *"-listen string"*) ;; *) echo "$NODE_BIN has no docker-read-proxy: update the node first"; exit 1 ;; esac
id "$NODE_USER" >/dev/null 2>&1 || { echo "no user $NODE_USER (set TOPCOAT_NODE_USER)"; exit 1; }
command -v curl >/dev/null || { echo "curl is missing (apt install curl)"; exit 1; }
if ! id topcoat-dockerr >/dev/null 2>&1; then
	useradd --system --no-create-home --shell /usr/sbin/nologin --groups docker topcoat-dockerr
	echo "created user topcoat-dockerr"
fi
tmp=$(mktemp -d); trap "rm -rf $tmp" EXIT
cat >"$tmp/topcoat-docker-read-proxy.socket" <<EOF
[Unit]
Description=sloppy-topcoat Docker read proxy socket (for the node only)

[Socket]
ListenStream=/run/topcoat-docker-read.sock
SocketUser=$NODE_USER
SocketGroup=$NODE_USER
SocketMode=0600

[Install]
WantedBy=sockets.target
EOF
cat >"$tmp/topcoat-docker-read-proxy.service" <<EOF
[Unit]
Description=sloppy-topcoat Docker read proxy (GET of container list, inspect without env, logs)
After=docker.service
Requires=topcoat-docker-read-proxy.socket

[Service]
User=topcoat-dockerr
ExecStart=$NODE_BIN docker-read-proxy --listen systemd --docker unix:///var/run/docker.sock
Restart=on-failure
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
ProtectKernelModules=true
RestrictAddressFamilies=AF_UNIX

[Install]
WantedBy=multi-user.target
EOF
changed=0
for u in topcoat-docker-read-proxy.socket topcoat-docker-read-proxy.service; do
	if ! cmp -s "$tmp/$u" "/etc/systemd/system/$u"; then
		install -m 0644 "$tmp/$u" "/etc/systemd/system/$u"
		echo "wrote /etc/systemd/system/$u"
		changed=1
	fi
done
if [ "$changed" = 1 ]; then
	systemctl daemon-reload
	systemctl restart topcoat-docker-read-proxy.socket
	systemctl try-restart topcoat-docker-read-proxy.service
fi
systemctl enable --now topcoat-docker-read-proxy.socket >/dev/null 2>&1
'"$REMOTE_TEST"

REMOTE_CLEANUP='
set -uo pipefail
( '"$REMOTE_TEST"' ) || { echo "not removing the old proxy: the read proxy does not pass its test"; exit 3; }
if [ -f "$OLD_PROXY" ]; then
	# `down` removes every service of the file: only a file that holds the proxy alone
	services=$(docker compose -f "$OLD_PROXY" config --services) || { echo "cannot read $OLD_PROXY"; exit 3; }
	if [ "$(printf "%s\n" "$services" | grep -c .)" != 1 ]; then
		echo "not stopping $OLD_PROXY: it holds more than the old proxy ($(echo $services)); stop that service by hand"; exit 3
	fi
	docker compose -f "$OLD_PROXY" down && echo "stopped the old proxy ($OLD_PROXY)"
else
	echo "no $OLD_PROXY: nothing to stop"
fi
if ss -Hltn "sport = :$OLD_PORT" | grep -q .; then
	echo "something still listens on port $OLD_PORT:"; ss -Hltnp "sport = :$OLD_PORT"; exit 4
fi
echo "port $OLD_PORT: nothing listens"
'

REMOTE_STATE='
printf "socket unit: %s\n" "$(systemctl is-active topcoat-docker-read-proxy.socket 2>/dev/null || true)"
if ss -Hltn "sport = :$OLD_PORT" 2>/dev/null | grep -q .; then echo "old port $OLD_PORT: listening"; else echo "old port $OLD_PORT: free"; fi
( '"$REMOTE_TEST"' ) || true
'

on_host() { # host, remote script
	local vars
	vars=$(printf ' %s=%q' NODE_BIN "$NODE_BIN" NODE_USER "$NODE_USER" OLD_PROXY "$OLD_PROXY" OLD_PORT "$OLD_PORT" READ_SOCK "$READ_SOCK")
	"${SSH[@]}" "$1" "sudo -n env$vars bash -s" <<<"$2"
}

hub_check() { # extra args for tools_docker_check.py; returns its exit code
	local hub="${TOPCOAT_OVERLAY_HOST:-}"
	if [ -z "$hub" ]; then
		echo "TOPCOAT_OVERLAY_HOST is not set: the hub's view is skipped" >&2
		return 2
	fi
	"${SSH[@]}" "$hub" "TOPCOAT_ENV_FILE=\$HOME/topcoat/deploy/hub.env python3 - $*" <"$root/scripts/dev/tools_docker_check.py"
}

hosts=()
hosts_or_args() { # fills hosts; not in a $(...), so its exit stops the script
	if [ $# -gt 0 ]; then
		hosts=("$@")
	else
		[ -n "${TOPCOAT_TOOL_HOSTS:-}" ] || { echo "TOPCOAT_TOOL_HOSTS is not set and no host was named" >&2; exit 2; }
		read -r -a hosts <<<"$TOPCOAT_TOOL_HOSTS"
	fi
}

cmd="${1:-}"
[ $# -gt 0 ] && shift
case "$cmd" in check | proxy | cleanup) hosts_or_args "$@" ;; esac
rc=0
case "$cmd" in
check)
	echo "== hub"
	hub_check || true
	for h in "${hosts[@]}"; do
		echo "== $h"
		on_host "$h" "$REMOTE_STATE" || rc=1
	done
	;;
proxy)
	for h in "${hosts[@]}"; do
		echo "== $h"
		on_host "$h" "$REMOTE_PROXY" || rc=1
	done
	[ "$rc" = 0 ] && echo "next: deploy the hub with dh01, check that docker.ps answers on each node page, then: $0 cleanup"
	;;
cleanup)
	hub_rc=0
	hub_check --fail-on-tcp >/dev/null || hub_rc=$?
	if [ "$hub_rc" = 1 ]; then
		echo "the hub still has a node with a tcp:// docker_host: deploy the hub with dh01 first ($0 check)" >&2
		exit 1
	elif [ "$hub_rc" != 0 ]; then
		echo "cannot ask the hub whether a node still uses tcp:// (exit $hub_rc): not removing anything" >&2
		exit 1
	fi
	for h in "${hosts[@]}"; do
		echo "== $h"
		on_host "$h" "$REMOTE_CLEANUP" || rc=1
	done
	;;
*) usage ;;
esac
exit "$rc"
