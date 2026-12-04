# ruff: noqa: E501  (the stand-in scripts and table rows read better on one line)
"""scripts/dev/tools-docker-move.sh and tools_docker_check.py (#388, #406): the order of the move from
tcp:// to the read proxy. Stand-ins for ssh, sudo, curl, ss and docker play the hub and a tool host,
so nothing real is touched."""

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

DEV = Path(__file__).resolve().parents[2] / "scripts" / "dev"
SCRIPT = DEV / "tools-docker-move.sh"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None, reason="bash scripts for Linux hosts"
)

FAKES = {
    # the hub host answers the check; every other host runs the remote script here
    "ssh": """#!/usr/bin/env bash
while [ "$1" = "-o" ]; do shift 2; done
host=$1; shift
echo "ssh $host" >>"$FAKE_LOG"
if [ "$host" = hub ]; then
  cat >/dev/null
  echo "tools-a	tcp://127.0.0.1:2375	TCP"
  case "$*" in *--fail-on-tcp*) [ -z "${FAKE_HUB_TCP:-}" ] ;; esac
  exit
fi
exec bash -c "$*"
""",
    "sudo": """#!/usr/bin/env bash
while :; do case "$1" in -n) shift ;; -u) shift 2 ;; *) break ;; esac; done
exec "$@"
""",
    "curl": """#!/usr/bin/env bash
args="$*"
case "$args" in
  *"-X POST"*) printf '%s' "${FAKE_POST_CODE:-403}" ;;
  *images/json*) printf 403 ;;
  *containers/json*) printf '[{"Id":"abc123"}]' ;;
  *containers/abc123/json*) if [ -n "${FAKE_ENV:-}" ]; then printf '{"Config":{"Env":["A=b"]}}'; else printf '{"Config":{}}'; fi ;;
esac
""",
    "ss": """#!/usr/bin/env bash
[ -n "${FAKE_PORT_BUSY:-}" ] && echo "LISTEN 0 4096 127.0.0.1:2375 0.0.0.0:*"
exit 0
""",
    "docker": """#!/usr/bin/env bash
case "$*" in *"config --services"*) printf '%s\\n' ${FAKE_SERVICES-proxy}; exit ;; esac
echo "docker $*" >>"$FAKE_LOG"
""",
    "systemctl": """#!/usr/bin/env bash
echo active
""",
}


@pytest.fixture
def box(tmp_path: Path) -> dict[str, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, text in FAKES.items():
        f = bin_dir / name
        f.write_text(text)
        f.chmod(0o755)
    sock = tmp_path / "read.sock"
    subprocess.run(
        [sys.executable, "-c", f"import socket; socket.socket(socket.AF_UNIX).bind({str(sock)!r})"],
        check=True,
    )
    old = tmp_path / "compose.yaml"
    old.write_text("services: {}\n")
    return {"bin": bin_dir, "sock": sock, "old": old, "log": tmp_path / "log"}


def run(box: dict[str, Path], *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": f"{box['bin']}:{os.environ['PATH']}",
        "HOME": str(box["bin"].parent),
        "TOPCOAT_TOOL_HOSTS": "tool-a",
        "TOPCOAT_OVERLAY_HOST": "hub",
        "TOPCOAT_TEST_READ_SOCK": str(box["sock"]),
        "TOPCOAT_OLD_PROXY": str(box["old"]),
        "FAKE_LOG": str(box["log"]),
        **extra,
    }
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def log(box: dict[str, Path]) -> str:
    return box["log"].read_text() if box["log"].exists() else ""


def test_cleanup_waits_for_the_hub_to_drop_tcp(box: dict[str, Path]) -> None:
    result = run(box, "cleanup", FAKE_HUB_TCP="1")
    assert result.returncode == 1
    assert "deploy the hub with dh01 first" in result.stderr
    assert "ssh tool-a" not in log(box) and "docker compose" not in log(box)


def test_cleanup_stops_the_old_proxy_once_the_new_one_passes(box: dict[str, Path]) -> None:
    result = run(box, "cleanup")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "read proxy: ok" in result.stdout
    assert f"docker compose -f {box['old']} down" in log(box)
    assert "nothing listens" in result.stdout


@pytest.mark.parametrize(
    ("fault", "says"),
    [
        ({"FAKE_POST_CODE": "200"}, "a restart was not refused"),
        ({"FAKE_ENV": "1"}, "carries the environment"),
    ],
)
def test_cleanup_keeps_the_old_proxy_when_the_new_one_fails(
    box: dict[str, Path], fault: dict[str, str], says: str
) -> None:
    result = run(box, "cleanup", **fault)
    assert result.returncode == 1
    assert says in result.stdout
    assert "docker compose" not in log(box)


def test_cleanup_says_when_the_old_port_is_still_taken(box: dict[str, Path]) -> None:
    result = run(box, "cleanup", FAKE_PORT_BUSY="1")
    assert result.returncode == 1
    assert "still listens on port 2375" in result.stdout


def test_check_shows_the_hub_and_each_host(box: dict[str, Path]) -> None:
    result = run(box, "check")
    assert result.returncode == 0
    assert "tools-a\ttcp://127.0.0.1:2375" in result.stdout
    assert "== tool-a" in result.stdout and "old port 2375: free" in result.stdout


def test_an_unknown_step_prints_the_usage(box: dict[str, Path]) -> None:
    result = run(box, "everything")
    assert result.returncode == 2
    assert "cleanup" in result.stdout


def _check_module():  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location(
        "tools_docker_check", DEV / "tools_docker_check.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_hub_check_names_what_each_node_needs() -> None:
    verdict = _check_module().verdict
    moved = [{"kind": "config_changed", "data": {"source": "dh01_docker_host_unix"}}]
    assert verdict({"roles": ["inference"]}, []) is None
    assert verdict({"tools": {"docker_host": "tcp://127.0.0.1:2375"}}, [])[1].startswith("TCP")
    assert "daemon" in verdict({"roles": ["tools"]}, [])[0]
    assert (
        "daemon's own socket"
        in verdict({"tools": {"docker_host": "unix:///var/run/docker.sock"}}, [])[1]
    )
    proxy = {"tools": {"docker_host": "unix:///run/topcoat-docker-read.sock"}}
    assert verdict(proxy, []) == ("unix:///run/topcoat-docker-read.sock", "ok")
    assert verdict(proxy, moved)[1].startswith("moved by dh01")


def test_cleanup_refuses_without_the_hub_check(box: dict[str, Path]) -> None:
    result = run(box, "cleanup", TOPCOAT_OVERLAY_HOST="")
    assert result.returncode == 1
    assert "cannot ask the hub" in result.stderr
    assert "ssh tool-a" not in log(box) and "docker compose" not in log(box)


def test_cleanup_keeps_a_compose_file_with_other_services(box: dict[str, Path]) -> None:
    result = run(box, "cleanup", FAKE_SERVICES="proxy plex")
    assert result.returncode == 1
    assert "holds more than the old proxy (proxy plex)" in result.stdout
    assert "docker compose" not in log(box)


@pytest.mark.parametrize("step", ["check", "proxy", "cleanup"])
def test_no_hosts_stops_the_step(box: dict[str, Path], step: str) -> None:
    result = run(box, step, TOPCOAT_TOOL_HOSTS="")
    assert result.returncode == 2
    assert "TOPCOAT_TOOL_HOSTS is not set" in result.stderr
    assert "next:" not in result.stdout and "ssh" not in log(box)


def test_the_read_test_passes_with_no_running_container(box: dict[str, Path]) -> None:
    # proxy runs the read test under `set -e`: an empty list must not end it silently
    fake = box["bin"] / "curl"
    fake.write_text(fake.read_text().replace('printf \'[{"Id":"abc123"}]\'', "printf '[]'"))
    script = SCRIPT.read_text().replace("\r\n", "\n")
    test = script.split("REMOTE_TEST='", 1)[1].split("\n'\n", 1)[0]
    result = subprocess.run(
        ["bash", "-c", "set -euo pipefail\n" + test],
        env={
            "PATH": f"{box['bin']}:{os.environ['PATH']}",
            "READ_SOCK": str(box["sock"]),
            "NODE_USER": "n",
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "read proxy: ok" in result.stdout


def test_odd_values_reach_the_host_quoted(box: dict[str, Path]) -> None:
    marker = box["bin"].parent / "pwned"
    odd = f"2375'; touch {marker}; '"
    result = run(box, "check", TOPCOAT_OLD_PORT=odd)
    assert f"old port {odd}: free" in result.stdout
    assert not marker.exists()
