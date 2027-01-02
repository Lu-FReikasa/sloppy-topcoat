#!/bin/bash
# Starts and stops Topcoat on Unraid (D163): the node in its jail and the Docker read proxy, each
# under its own unprivileged user. Run as root by the plugin's events and its settings page.
# Settings: /boot/config/plugins/topcoat/topcoat.cfg, read.list and write.list (one folder a line).

CONF=${TOPCOAT_CONF:-/boot/config/plugins/topcoat}
BIN=${TOPCOAT_BIN:-/usr/local/sbin/topcoat-node}
RUN=${TOPCOAT_RUN:-/run/topcoat}
LOG=${TOPCOAT_LOG:-/var/log/topcoat}
NODE_UID=10001 NODE_GID=100 PROXY_UID=2102 SOCKET_GID=2100

die() { echo "topcoat: $*" >&2; exit 1; }

# setting NAME: the value of NAME="..." in topcoat.cfg. The file is never sourced.
setting() { sed -n "s/^$1=\"\(.*\)\"\r\{0,1\}\$/\1/p" "$CONF/topcoat.cfg" 2>/dev/null | head -n1; }

# jail_args: the node's jail flags, one per line. A line that is empty or starts with # is skipped.
jail_args() {
  local data kind line
  data=$(setting DATA)
  [ -n "$data" ] || die "set the data folder (DATA) on the Topcoat settings page first"
  printf '%s\n' --uid "$NODE_UID" --gid "$NODE_GID" --group "$SOCKET_GID" --data-dir "$data"
  for kind in read write; do
    [ -f "$CONF/$kind.list" ] || continue
    while IFS= read -r line || [ -n "$line" ]; do
      line=${line%$'\r'}
      case $line in '' | '#'*) continue ;; esac
      printf '%s\n' "--$kind" "$line"
    done <"$CONF/$kind.list"
  done
}

# supervise NAME CMD...: restart CMD when it ends, in its own process group.
supervise() {
  local name=$1
  shift
  setsid bash -c 'while true; do "$@"; echo "topcoat: ended ($?), again in 10 s"; sleep 10; done' "$name" "$@" \
    >>"$LOG/$name.log" 2>&1 </dev/null &
  echo $! >"$RUN/$name.pid"
}

running() { [ -f "$RUN/$1.pid" ] && kill -0 -- "-$(cat "$RUN/$1.pid")" 2>/dev/null; }

start() {
  running node && { echo "topcoat: already running"; return; }
  local data args docker_gid
  args=$(jail_args) || exit 1
  mapfile -t args <<<"$args"
  data=$(setting DATA)
  [ -f "$data/node.json" ] || die "the node is not paired: $data holds no node.json"
  mkdir -p "$RUN" "$LOG" "$RUN/docker"
  : >"$LOG/node.log"
  : >"$LOG/docker-read.log"
  chown -R "$NODE_UID:$NODE_GID" "$data" && chmod 0700 "$data"
  if [ -S /var/run/docker.sock ]; then
    docker_gid=$(stat -c %g /var/run/docker.sock)
    chown "$PROXY_UID:$SOCKET_GID" "$RUN/docker" && chmod 0750 "$RUN/docker"
    supervise docker-read setpriv --reuid "$PROXY_UID" --regid "$SOCKET_GID" --groups "$docker_gid" --no-new-privs \
      "$BIN" docker-read-proxy --listen "unix://$RUN/docker/docker.sock" --socket-group "$SOCKET_GID" \
      --docker unix:///var/run/docker.sock
  fi
  supervise node env -i PATH=/usr/bin:/bin HOME="$data" TOPCOAT_NODE_DATA_DIR="$data" \
    "$BIN" jail "${args[@]}" -- "$BIN" run --data-dir "$data"
}

# stop ends everything: the node's mounts would keep the array from stopping.
stop() {
  local name pid
  for name in node docker-read; do
    running "$name" || { rm -f "$RUN/$name.pid"; continue; }
    pid=$(cat "$RUN/$name.pid")
    kill -TERM -- "-$pid" 2>/dev/null
    for _ in $(seq 1 100); do running "$name" || break; sleep 0.1; done
    running "$name" && kill -KILL -- "-$pid" 2>/dev/null
    rm -f "$RUN/$name.pid"
  done
}

status() {
  local name
  for name in node docker-read; do
    if running "$name"; then echo "$name: running"; else echo "$name: stopped"; fi
  done
}

case ${1:-} in
  start) start ;;
  stop) stop ;;
  restart) stop; start ;;
  status) status ;;
  jail-args) jail_args ;;
  *) die "usage: topcoat.sh start|stop|restart|status" ;;
esac
