"""The read-only shell's setup script writes a systemd unit that real hosts reject if a listed
path is missing or written as a glob (systemd 255: status=226/NAMESPACE). Guard against it."""

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "readshell" / "setup-readshell.sh"


def test_script_is_valid_bash() -> None:
    subprocess.run(["bash", "-n", str(SCRIPT)], check=True)


def test_unit_paths_are_optional_and_have_no_globs() -> None:
    text = SCRIPT.read_text()
    lines = [ln for ln in text.splitlines() if ln.startswith("InaccessiblePaths=")]
    assert lines, "no InaccessiblePaths line found"
    for line in lines:
        value = line.split("=", 1)[1]
        if value.startswith("$"):  # the drop-in; its paths are prefixed by the script
            continue
        for path in value.split():
            assert path.startswith("-/"), f"{path}: a missing path would stop the unit"
            assert not re.search(r"[*?\[]", path), f"{path}: systemd does not expand globs here"


def _unit() -> dict[str, str]:
    """The [Service] settings the script writes for one command."""
    text = SCRIPT.read_text(encoding="utf-8")
    body = text.split('topcoat-readshell@.service" 0644 <<EOF', 1)[1]
    lines = re.split(r"\r?\n", re.split(r"\r?\nEOF\r?\n", body, maxsplit=1)[0])
    return dict(ln.split("=", 1) for ln in lines if "=" in ln and not ln.startswith("#"))


def test_the_command_opens_netlink_sockets_only() -> None:
    unit = _unit()
    assert unit["RestrictAddressFamilies"].split() == ["AF_NETLINK"]
    # the same for 32-bit system calls, for io_uring and for socketpair
    assert unit["SystemCallArchitectures"] == "native"
    assert unit["SystemCallFilter"].startswith("~")
    denied = unit["SystemCallFilter"].removeprefix("~").split()
    assert {"socketpair", "io_uring_setup"} <= set(denied)
    assert unit["SystemCallErrorNumber"] == "EPERM"  # an error for the command, not its end


@pytest.mark.skipif(sys.platform == "win32", reason="bash")
@pytest.mark.parametrize(
    ("line", "opens"),
    [
        ("RestrictAddressFamilies=AF_NETLINK\nSystemCallFilter=~socketpair io_uring_setup", False),
        ("RestrictAddressFamilies=AF_NETLINK\nSystemCallFilter=~io_uring_setup socketpair", False),
        ("RestrictAddressFamilies=AF_NETLINK\nSystemCallFilter=~io_uring_setup", True),
        ("RestrictAddressFamilies=AF_NETLINK", True),
        ("RestrictAddressFamilies=AF_UNIX AF_NETLINK\nSystemCallFilter=~socketpair", True),
        ("", True),
    ],
)
def test_audit_knows_whether_the_installed_unit_is_the_current_one(
    tmp_path: Path, line: str, opens: bool
) -> None:
    unit = tmp_path / "unit.service"
    unit.write_text(f"[Service]\n{line}\n")
    script = f"source {shlex.quote(str(SCRIPT))}\nunit_opens_unix_sockets {shlex.quote(str(unit))}"
    done = subprocess.run(["bash", "-c", script], check=False)
    assert (done.returncode == 0) is opens


@pytest.mark.skipif(sys.platform == "win32", reason="bash")
def test_audit_reads_the_drop_ins_of_the_unit_too(tmp_path: Path) -> None:
    unit = tmp_path / "unit.service"
    unit.write_text("RestrictAddressFamilies=AF_NETLINK\nSystemCallFilter=~socketpair\n")
    drop_in = tmp_path / "unit.service.d" / "local.conf"
    drop_in.parent.mkdir()
    drop_in.write_text("[Service]\nRestrictAddressFamilies=AF_UNIX\n")
    script = f"source {shlex.quote(str(SCRIPT))}\nunit_opens_unix_sockets {shlex.quote(str(unit))}"
    assert subprocess.run(["bash", "-c", script], check=False).returncode == 0


@pytest.mark.skipif(sys.platform == "win32", reason="bash")
def test_the_command_audit_prints_keeps_the_installed_settings(tmp_path: Path) -> None:
    unit = tmp_path / "topcoat-readshell@.service"
    unit.write_text("[Service]\nSupplementaryGroups=systemd-journal adm\n")
    (tmp_path / "topcoat-readshell.socket").write_text("[Socket]\nSocketGroup=nodes\n")
    drop_in = tmp_path / "topcoat-readshell@.service.d" / "hide.conf"
    drop_in.parent.mkdir()
    drop_in.write_text("[Service]\nInaccessiblePaths=-/srv/compose -/opt/app\n")
    script = (
        f"source {shlex.quote(str(SCRIPT))}\nUNITDIR={shlex.quote(str(tmp_path))}\nrerun_command"
    )
    out = subprocess.run(["bash", "-c", script], check=True, capture_output=True, text=True).stdout
    assert 'NODE_GROUP="nodes"' in out
    assert 'READ_GROUPS="systemd-journal adm"' in out
    assert 'HIDE_PATHS="-/srv/compose -/opt/app"' in out


def test_hide_paths_get_the_optional_prefix() -> None:
    text = SCRIPT.read_text()
    assert 'case $p in -*) ;; *) p="-$p" ;; esac' in text


def _bind_socket(path: Path) -> None:
    subprocess.run(
        [sys.executable, "-c", f"import socket; socket.socket(socket.AF_UNIX).bind({str(path)!r})"],
        check=True,
    )


@pytest.mark.skipif(sys.platform == "win32", reason="Unix sockets and bash")
@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="root may write every file")
def test_audit_lists_the_sockets_the_read_user_may_connect_to(tmp_path: Path) -> None:
    """The audit names every socket the read user can write (connect), and only those."""
    open_sock = tmp_path / "open.sock"
    closed_sock = tmp_path / "closed.sock"
    _bind_socket(open_sock)
    _bind_socket(closed_sock)
    open_sock.chmod(0o666)
    closed_sock.chmod(0o444)
    script = (
        f"source {shlex.quote(str(SCRIPT))}\n"
        # in the test the read user is the current user, and ss stays out of it
        'as_user() { shift; "$@"; }\n'
        "ss() { return 1; }\n"
        f"SOCKET_DIRS={shlex.quote(str(tmp_path))}\n"
        "writable_sockets nobody\n"
    )
    out = subprocess.run(["bash", "-c", script], check=True, capture_output=True, text=True).stdout
    lines = [ln.strip() for ln in re.split(r"\r?\n", out) if ln.strip()]
    assert str(open_sock) in lines
    assert str(closed_sock) not in lines


@pytest.mark.skipif(sys.platform == "win32", reason="bash")
def test_audit_says_none_when_no_socket_is_writable(tmp_path: Path) -> None:
    script = (
        f"source {shlex.quote(str(SCRIPT))}\n"
        'as_user() { shift; "$@"; }\n'
        "ss() { return 1; }\n"
        f"SOCKET_DIRS={shlex.quote(str(tmp_path))}\n"
        "writable_sockets nobody\n"
    )
    out = subprocess.run(["bash", "-c", script], check=True, capture_output=True, text=True).stdout
    assert out.strip() == "none"
