# ruff: noqa: E501  (the fixture files are host data, kept on one line each)
"""deploy/unraid/topcoat-snapshot.sh copies a fixed list of host files and masks secrets on the way
(issue #391, D132 section 3). It runs against a fake /boot + /var/local/emhttp tree with placeholder
secrets: none of them may survive, and user and device names must stay (agents may see them)."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "deploy" / "unraid" / "topcoat-snapshot.sh"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None, reason="the script is bash for Unraid"
)

FILES = {
    "var/local/emhttp/var.ini": 'version="7.2.3"\nNAME="unraid-host"\nmdState="STARTED"\n'
    'csrf_token="0123456789ABCDEF0123456789ABCDEF"\n',
    "var/local/emhttp/disks.ini": '["disk1"]\nname="disk1"\nstatus="DISK_OK"\ntemp="34"\n',
    "var/local/emhttp/shares.ini": '["media"]\nname="media"\nwriteList="alice,bob"\n',
    "var/local/emhttp/smart/disk1": "SMART overall-health: PASSED\n",
    "boot/config/ident.cfg": 'NAME="unraid-host"\nCOMMENT="Media server"\n'
    'ROOT_PASSWD="placeholder-secret-1"\nUSE_SSL="yes"\n',
    "boot/config/shadow": "root:placeholder-secret-shadow:19000::::::\n",
    "boot/config/docker.cfg": 'DOCKER_ENABLED="yes"\n'
    'DOCKER_OPTS="--log-opt max-size=50m -e API_TOKEN=placeholder-secret-2"\n'
    'DB_URL="postgres://app:placeholder-secret-3@db/app"\n'
    "weird line without equals placeholder-secret-4\n",
    "boot/config/go": "#!/bin/bash\n/usr/local/sbin/emhttp &\nexport GITHUB_TOKEN=placeholder-secret-5\n",
    "boot/config/plugins/user.scripts.plg": '<!ENTITY version "2024.01.01">\n',
    "boot/config/plugins/dockerMan/templates-user/my-media.xml": """<?xml version="1.0"?>
<Container version="2">
  <Name>media</Name>
  <Repository>example/media:latest</Repository>
  <ExtraParams>--restart unless-stopped -e CLAIM_TOKEN=placeholder-secret-6</ExtraParams>
  <Config Name="Claim" Target="PLEX_CLAIM" Default="placeholder-secret-7" Type="Variable" Mask="false">placeholder-secret-8</Config>
  <Config Name="Web password" Target="WEBPW" Default="" Type="Variable">placeholder-secret-9</Config>
  <Config Name="Hidden" Target="HIDDEN_X" Default="" Type="Variable" Mask="true">placeholder-secret-10</Config>
  <Config Name="Media" Target="/data" Default="/mnt/user/media" Mode="ro" Type="Path">/mnt/user/media</Config>
  <Config Name="User" Target="PLEX_USER" Default="" Type="Variable">alice</Config>
</Container>
""",
    "boot/config/plugins/dockerMan/templates-user/broken.xml": """<Container>
  <Config Name="x" Target="X" Type="Variable">line one
line two placeholder-secret-11</Config>
</Container>
""",
    "boot/config/plugins/compose.manager/projects/media/docker-compose.yml": """services:
  app:
    image: example/app
    environment:
      - DB_PASSWORD=placeholder-secret-12
      - TZ=Europe/Berlin
""",
    "boot/config/plugins/compose.manager/projects/media/.env": "APP_SECRET=placeholder-secret-13\nUSER_NAME=bob\n",
    "boot/config/plugins/user.scripts/scripts/backup/name": "Nightly backup\n",
    "boot/config/plugins/user.scripts/scripts/backup/script": "rsync --password-file=/x token=placeholder-secret-14\n",
    "var/log/syslog": "Dec  4 10:00:00 unraid-host sshd: Accepted for alice\n"
    "Dec  4 10:00:01 app: Authorization: Bearer placeholder-secret-15\n"
    "Dec  4 10:00:02 app: key deadbeefdeadbeefdeadbeefdeadbeef01 loaded\n",
}


def run(root: Path, out: Path) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "TOPCOAT_SNAPSHOT_ROOT": str(root),
        "TOPCOAT_SNAPSHOT_DIR": str(out),
    }
    return subprocess.run(
        ["bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=60, check=False
    )


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    root = tmp_path / "host"
    for rel, text in FILES.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())  # LF on every checkout, like the host
    return root


def everything(out: Path) -> str:
    return "\n".join(p.read_text(errors="replace") for p in sorted(out.rglob("*")) if p.is_file())


def test_no_secret_survives_and_names_stay(tree: Path, tmp_path: Path) -> None:
    out = tmp_path / "snap"
    result = run(tree, out)
    text = everything(out)
    assert "placeholder-secret" not in text
    assert "deadbeefdeadbeefdeadbeefdeadbeef" not in text
    assert "0123456789ABCDEF0123456789ABCDEF" not in text
    for kept in (
        "unraid-host",
        "alice",
        "bob",
        "disk1",
        "DISK_OK",
        "/mnt/user/media",
        "Europe/Berlin",
        "Nightly backup",
    ):
        assert kept in text, kept
    assert "2024.01.01" in (out / "plugins.txt").read_text()
    assert not result.stderr.count("placeholder-secret")


def test_the_manifest_says_what_landed_and_what_failed(tree: Path, tmp_path: Path) -> None:
    out = tmp_path / "snap"
    result = run(tree, out)
    assert result.returncode == 1  # broken.xml failed, the rest still landed
    manifest = json.loads((out / "manifest.json").read_text())
    states = {row["source"]: row["state"] for row in manifest["sources"]}
    assert states["templates/broken.xml"] == "failed"
    assert states["templates/my-media.xml"] == "ok"
    assert states["config/ident.cfg"] == "ok"
    assert states["emhttp/network.ini"] == "skipped"
    assert manifest["unraid_version"] == "7.2.3"
    assert not (out / "templates" / "broken.xml").exists()
    names = {p.name for p in out.rglob("*")}
    assert "shadow" not in names and not any(
        n.endswith(".plg") or n.endswith(".tmp") for n in names
    )


def test_a_clean_tree_exits_zero_and_a_rerun_drops_stale_files(tree: Path, tmp_path: Path) -> None:
    (tree / "boot/config/plugins/dockerMan/templates-user/broken.xml").unlink()
    out = tmp_path / "snap"
    assert run(tree, out).returncode == 0
    (tree / "boot/config/plugins/dockerMan/templates-user/my-media.xml").unlink()
    assert run(tree, out).returncode == 0
    assert not (out / "templates" / "my-media.xml").exists()


def test_a_file_the_run_did_not_write_is_removed(tree: Path, tmp_path: Path) -> None:
    out = tmp_path / "snap"
    run(tree, out)
    (out / "config" / "id_rsa").write_text("placeholder-secret-planted\n")
    run(tree, out)
    assert not (out / "config" / "id_rsa").exists()  # not in this run's list, so it goes


def test_it_never_cleans_a_folder_it_did_not_make(tree: Path, tmp_path: Path) -> None:
    # the run removes every file it did not write: a folder with other files is refused, not emptied
    out = tmp_path / "busy"
    out.mkdir()
    (out / "keep.txt").write_text("someone else's file\n")
    assert run(tree, out).returncode == 2
    assert (out / "keep.txt").exists()


def test_it_refuses_a_link_on_the_way_or_inside(tree: Path, tmp_path: Path) -> None:
    real = tmp_path / "elsewhere"
    (real / "snap").mkdir(parents=True)
    (tmp_path / "via").symlink_to(real)
    assert run(tree, tmp_path / "via" / "snap").returncode == 2
    assert not any((real / "snap").iterdir())
    out = tmp_path / "snap"
    assert run(tree, out).returncode == 1
    (out / "emhttp" / ".var.ini.tmp").symlink_to(tmp_path / "victim")
    assert run(tree, out).returncode == 2
    assert not (tmp_path / "victim").exists()


TRICKY = {
    "var/local/emhttp/var.ini": 'version="7.2.3"\n',
    "boot/config/ident.cfg": 'NAME="unraid-host"\nIPADDR[0]="10.0.0.2"\nLICENSE_KEY=placeholder-secret-20\n'
    'MOTD="first line\nplaceholder-secret-21 = second line"\n'
    "MIIEvQIBADANBgkqhkiG9w0BAQEFAAplaceholdersecret22BKcwggSjAgEAAoIBAQC7VJTUt9Us8cKj=\n",
    "boot/config/plugins/compose.manager/projects/media/docker-compose.yml": """services:
  app:
    environment:
      MYSQL_PASSWORD: placeholder secret 23
      ADMIN_PW: placeholder-secret-24
      TZ: Europe/Berlin
    command: ["--token", "placeholder secret 25"]
    labels:
      - "example.dsn=https://alice:placeholder@secret-26@db.example.lan/x"
  other:
    secrets:
      private_key: |
        placeholder-secret-27
        placeholder-secret-28
    user: bob
""",
    "boot/config/plugins/dockerMan/templates-user/my-old.xml": """<?xml version="1.0"?>
<Container version="2">
  <Name>old</Name>
  <ExtraParams>-e "DB_PASS=placeholder secret 29" --restart unless-stopped</ExtraParams>
  <Environment>
    <Variable>
      <Value>placeholder-secret-30</Value>
      <Name>APP_PASSWORD</Name>
    </Variable>
  </Environment>
  <Config Name="Admin" Target="ADMIN_PW" Default="placeholder-secret-31" Type="Variable">placeholder-secret-32</Config>
</Container>
""",
    "var/log/syslog": 'Dec  4 10:00:00 unraid-host app: {"password": "placeholder secret 33", "user": "alice"}\n',
}


def test_tricky_shapes_do_not_leak(tmp_path: Path) -> None:
    # values with spaces, quotes around KEY=value, YAML block scalars, @ in a URL password, values over
    # several ini lines, a stray base64 line, the older <Environment> template form
    root = tmp_path / "host"
    for rel, text in TRICKY.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
    out = tmp_path / "snap"
    run(root, out)
    text = everything(out)
    for n in range(20, 34):
        assert (
            f"secret-{n}" not in text and f"secret {n}" not in text and f"secret{n}" not in text
        ), n
    for kept in (
        "unraid-host",
        "10.0.0.2",
        "Europe/Berlin",
        "alice",
        "bob",
        "unless-stopped",
        "db.example.lan",
    ):
        assert kept in text, kept


@pytest.mark.parametrize(
    "bad", ["/mnt/user/appdata/snap", "/boot/snap", "/root/snap", "relative/snap"]
)
def test_it_refuses_an_unsafe_output_folder(tree: Path, bad: str) -> None:
    result = run(tree, Path(bad))
    assert result.returncode == 2
    assert "topcoat-snapshot:" in result.stderr


def test_it_refuses_a_symlinked_output_folder(tree: Path, tmp_path: Path) -> None:
    real = tmp_path / "elsewhere"
    real.mkdir()
    link = tmp_path / "snap"
    link.symlink_to(real)
    assert run(tree, link).returncode == 2
    assert not any(real.iterdir())
