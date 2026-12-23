"""The pictures of the handbook pages (handbook_pictures.py): an admin stores them, encoded again,
and everybody who can open the window sees them with the page."""

import base64
import io
import struct
import zlib
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image, PngImagePlugin

from tests.conftest import AUTH, TEST_DB_URL
from tests.users import make_user
from topcoat_hub import gui_map, handbook, handbook_pictures, topcoat_self

ROOT = topcoat_self.PROTO_ROOT
NOW = handbook_pictures.fingerprint(gui_map.load(ROOT).views["page.sheets"], "de")
AT = "/api/handbook/page.sheets/pictures/library?language=de"
PAGE = "/api/handbook/page.sheets?language=de"


def png(size: tuple[int, int] = (40, 20), color: str = "#204060", kind: str = "PNG") -> str:
    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", "taken at home")
    out = io.BytesIO()
    extra: dict[str, Any] = {"pnginfo": info} if kind == "PNG" else {}
    Image.new("RGB", size, color).save(out, kind, **extra)
    return base64.b64encode(out.getvalue()).decode()


def broken_after_the_pixels() -> str:
    """A PNG whose last chunk but one is an empty colour profile; Pillow trips over its length."""
    raw = base64.b64decode(png())
    end = raw.rindex(b"IEND") - 4
    empty = struct.pack(">I", 0) + b"iCCP" + struct.pack(">I", zlib.crc32(b"iCCP"))
    return base64.b64encode(raw[:end] + empty + raw[end:]).decode()


def put(client: TestClient, url: str = AT, **body: str) -> Any:
    return client.put(url, headers=AUTH, json={"fingerprint": NOW, "data": png(), **body})


def test_the_fingerprint_is_the_one_the_command_sends() -> None:
    """web/scripts/lib/handbook-shots.test.mjs holds the same value."""
    control = {"key": "a.save", "kind": "button", "en": "Save", "de": "Speichern"}
    view = {"id": "page.x", "en": "X", "de": "Ä", "controls": [control]}
    assert handbook_pictures.fingerprint(view, "de") == (
        "8e178a4748bb0a8a11ebb78e14b901bbbec77dd1e17dbee44f8cf4f1c75638ce"
    )


def test_a_stored_picture_stands_on_the_page_in_its_language(client: TestClient) -> None:
    assert client.get(PAGE, headers=AUTH).json()["picture"] is None
    assert client.get(AT, headers=AUTH).status_code == 404
    assert put(client).status_code == 204

    page = client.get(PAGE, headers=AUTH).json()
    shown = page["picture"]
    assert (shown["width"], shown["height"], shown["current"]) == (40, 20, True)
    assert shown["shows"] == "Die Liste deiner Songs."
    assert all(g["picture"] is None for g in page["groups"])
    assert client.get(PAGE.replace("=de", "=en"), headers=AUTH).json()["picture"] is None

    file = client.get(AT, headers=AUTH)
    assert file.headers["content-type"] == "image/webp"
    assert "sandbox" in file.headers["content-security-policy"]
    assert b"taken at home" not in file.content
    with Image.open(io.BytesIO(file.content)) as kept:
        assert (kept.format, kept.size) == ("WEBP", (40, 20))


def test_a_new_picture_takes_the_place_of_the_old_one(client: TestClient) -> None:
    # taken from a checkout whose window has other controls
    assert put(client, fingerprint="0" * 64).status_code == 204
    old = client.get(PAGE, headers=AUTH).json()["picture"]
    assert old["current"] is False
    assert put(client, data=png(color="#ffffff")).status_code == 204
    new = client.get(PAGE, headers=AUTH).json()["picture"]
    assert new["current"] is True and new["version"] != old["version"]


def test_only_an_admin_stores_and_only_a_picture_the_page_names(client: TestClient) -> None:
    _, guest = make_user(TEST_DB_URL, "guest")
    body = {"fingerprint": NOW, "data": png()}
    assert client.put(AT, headers=guest, json=body).status_code == 403
    assert client.put(AT, json=body).status_code == 401
    assert put(client, AT.replace("library", "holiday")).status_code == 404
    assert put(client, AT.replace("page.sheets", "page.nothing")).status_code == 404


def test_a_window_a_person_cannot_open_shows_them_no_picture(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, guest = make_user(TEST_DB_URL, "guest")
    page = handbook.load(ROOT)["page.sheets"].model_copy(update={"view": "page.node"})
    monkeypatch.setattr(handbook, "load", lambda root: {"page.node": page})
    at = AT.replace("page.sheets", "page.node")
    assert put(client, at).status_code == 204
    assert client.get(at, headers=AUTH).status_code == 200
    assert client.get(at, headers=guest).status_code == 404


@pytest.mark.parametrize(
    ("data", "status"),
    [
        ("not base64!", 400),
        (base64.b64encode(b"<svg/>").decode(), 400),
        (png(kind="JPEG"), 400),
        (base64.b64encode(base64.b64decode(png())[:-40]).decode(), 400),
        (broken_after_the_pixels(), 400),
        (png((handbook_pictures.MAX_SIDE + 1, 1)), 413),
    ],
)
def test_anything_but_a_png_of_a_sane_size_is_refused(
    client: TestClient, data: str, status: int
) -> None:
    assert put(client, data=data).status_code == status
    assert client.get(AT, headers=AUTH).status_code == 404
