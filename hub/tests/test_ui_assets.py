"""Images of themes and personas as hub files (D114, #47): checked, encoded again, owned, served."""

import base64
import io
import json
import uuid

import pytest
from fastapi.testclient import TestClient
from PIL import Image, PngImagePlugin
from sqlalchemy import create_engine, text

from tests import damaged
from tests.conftest import AUTH
from tests.users import make_user
from topcoat_hub.config import REPO_ROOT
from topcoat_hub.ui import assets, themes

WALL = {
    "key": "wall",
    "name": "Wall",
    "base": "terminal",
    "layout": {"kind": "columns"},
    "bar": {"position": "left", "items": ["programs", "status"]},
    "chrome": {"buttons": ["close"], "titlebar": "top"},
    "motion": {"style": "slide", "ms": 200},
}


def _png(size: tuple[int, int] = (8, 4), comment: str = "") -> bytes:
    info = PngImagePlugin.PngInfo()
    if comment:
        info.add_text("Comment", comment)
    out = io.BytesIO()
    Image.new("RGBA", size, (10, 20, 30, 128)).save(out, "PNG", pnginfo=info)
    return out.getvalue()


def _gif(frames: int) -> bytes:
    out = io.BytesIO()
    pics = [Image.new("RGB", (6, 6), (i * 40, 0, 0)) for i in range(frames)]
    pics[0].save(out, "GIF", save_all=True, append_images=pics[1:], duration=80, loop=0)
    return out.getvalue()


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


# --- the checks of a file ---------------------------------------------------------------------


def test_a_png_is_encoded_again_without_its_metadata() -> None:
    raw = _png(comment="secret location") + b"trailing payload"
    enc = assets.reencode(raw)
    assert enc.content_type == "image/png" and (enc.width, enc.height, enc.frames) == (8, 4, 1)
    assert b"secret location" not in enc.data and b"trailing payload" not in enc.data
    with Image.open(io.BytesIO(enc.data)) as back:
        assert back.format == "PNG" and "Comment" not in back.info


def test_an_animation_keeps_its_frames_and_webp_stays_webp() -> None:
    enc = assets.reencode(_gif(3))
    assert enc.content_type == "image/gif" and enc.frames == 3
    with Image.open(io.BytesIO(enc.data)) as back:
        assert back.n_frames == 3
    apng = io.BytesIO()
    pics = [Image.new("RGBA", (6, 6), (i * 60, 0, 0, 255)) for i in range(3)]
    pics[0].save(apng, "PNG", save_all=True, append_images=pics[1:], duration=90, loop=0)
    enc = assets.reencode(apng.getvalue())
    assert enc.content_type == "image/png" and enc.frames == 3
    with Image.open(io.BytesIO(enc.data)) as back:
        assert back.n_frames == 3
    out = io.BytesIO()
    Image.new("RGB", (5, 5), "red").save(out, "WEBP")
    assert assets.reencode(out.getvalue()).content_type == "image/webp"


def test_what_is_not_an_allowed_image_is_refused() -> None:
    jpeg = io.BytesIO()
    Image.new("RGB", (4, 4)).save(jpeg, "JPEG")
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>x()</script></svg>'
    for raw in (b"not an image at all", jpeg.getvalue(), svg, _png()[:40]):
        with pytest.raises(assets.AssetError) as exc:
            assets.reencode(raw)
        assert exc.value.code == "bad_image"


@pytest.mark.parametrize(
    "raw",
    [damaged.png_with_an_empty_profile(), damaged.gif_cut_in_its_second_frame()],
    ids=["png", "gif"],
)
def test_a_damaged_image_is_refused(client: TestClient, raw: bytes) -> None:
    assert client.put("/api/ui/themes/wall", headers=AUTH, json=WALL).status_code == 201
    answer = _add(client, {"theme": "wall"}, raw)
    assert answer.status_code == 400 and answer.json()["detail"]["code"] == "bad_image"


def test_an_animation_that_stands_still_too_long_is_refused(client: TestClient) -> None:
    """Two equal frames of 11 minutes each: Pillow writes them as one, whose time does not fit."""
    frame = b"\x21\xf9\x04\0\xff\xff\0\0" + b"\x2c\0\0\0\0\x01\0\x01\0\0" + b"\x02\x02\x44\x01\0"
    one = b"GIF89a\x01\0\x01\0\x80\0\0" + b"\0\0\0\xff\xff\xff" + frame
    assert assets.reencode(one + b";").frames == 1
    assert client.put("/api/ui/themes/wall", headers=AUTH, json=WALL).status_code == 201
    answer = _add(client, {"theme": "wall"}, one + frame + b";")
    assert answer.status_code == 400 and answer.json()["detail"]["code"] == "bad_image"


def test_limits_of_a_file(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(assets.AssetError) as exc:
        assets.reencode(_png((assets.MAX_SIDE + 1, 1)))
    assert exc.value.code == "image_too_large"
    monkeypatch.setattr(assets, "MAX_FRAMES", 2)
    with pytest.raises(assets.AssetError) as exc:
        assets.reencode(_gif(3))
    assert exc.value.code == "image_too_large"
    monkeypatch.setattr(assets, "MAX_UPLOAD_BYTES", 10)
    with pytest.raises(assets.AssetError) as exc:
        assets.decode_upload(_b64(_png()))
    assert exc.value.code == "image_too_large"


def test_a_url_is_never_fetched() -> None:
    for text_ in (
        "https://example.invalid/bg.png",
        "//example.invalid/x.png",
        "file:///etc/passwd",
    ):
        with pytest.raises(assets.AssetError) as exc:
            assets.decode_upload(text_)
        assert exc.value.code == "remote_url"
    assert assets.decode_upload("data:image/png;base64," + _b64(b"abc")) == b"abc"
    with pytest.raises(assets.AssetError):
        assets.decode_upload("data:text/html;base64," + _b64(b"<b>"))


# --- owners, rights, themes ---------------------------------------------------------------------


def _add(client: TestClient, owner: dict[str, str], raw: bytes, headers=AUTH):  # type: ignore[no-untyped-def]
    return client.post(
        "/api/ui/assets", headers=headers, json={"owner": owner, "name": "bg", "data": _b64(raw)}
    )


def _persona(db_url: str, user_id: uuid.UUID, scope: str = "user") -> str:
    pid = uuid.uuid4()
    with create_engine(db_url).begin() as conn:
        conn.execute(
            text(
                "INSERT INTO personas (id, user_id, scope, name, components, example, defaults) "
                "VALUES (:id, :u, :s, 'P', '{}', '{}', '{}')"
            ),
            {"id": str(pid), "u": str(user_id), "s": scope},
        )
    return str(pid)


def test_a_theme_uses_its_own_images_and_they_go_with_it(client: TestClient) -> None:
    assert client.put("/api/ui/themes/wall", headers=AUTH, json=WALL).status_code == 201
    r = _add(client, {"theme": "wall"}, _png())
    assert r.status_code == 201, r.text
    img = r.json()
    assert img["ref"] == f"asset:{img['id']}" and img["content_type"] == "image/png"
    assert img["owner"] == {"theme": "wall"}  # the other owner's key is absent, not null
    listed = client.get("/api/ui/assets?theme=wall", headers=AUTH).json()
    assert [(a["id"], a["owner"]) for a in listed] == [(img["id"], {"theme": "wall"})]
    css = f".dt-stage {{ background: url({img['ref']}) center / cover; }}"
    saved = client.put("/api/ui/themes/wall", headers=AUTH, json={**WALL, "css": css})
    assert saved.status_code == 200, saved.text
    # served as the hub's own address, which the web loads with the token
    assert f"url(/api/ui/assets/{img['id']})" in saved.json()["css"]
    served = client.get(img["url"], headers=AUTH)
    assert served.status_code == 200 and served.headers["content-type"] == "image/png"
    assert served.content == assets.reencode(_png()).data
    # what the sheet uses cannot be removed; another theme cannot use it
    assert client.delete(img["url"], headers=AUTH).status_code == 409
    other = {**WALL, "key": "other", "css": css}
    r = client.put("/api/ui/themes/other", headers=AUTH, json=other)
    assert r.status_code == 400 and "not an image of this theme" in str(r.json())
    # an id nobody has is refused as well
    ghost = {**WALL, "css": f".a {{ background: url(asset:{uuid.uuid4().hex}); }}"}
    assert client.put("/api/ui/themes/wall", headers=AUTH, json=ghost).status_code == 400
    # the theme goes, its images go
    assert client.delete("/api/ui/themes/wall", headers=AUTH).status_code == 204
    assert client.get(img["url"], headers=AUTH).status_code == 404


def test_only_an_admin_changes_a_themes_images_everybody_loads_them(client: TestClient) -> None:
    _, mia = make_user(client.app.state.settings.database_url, "mia")
    client.put("/api/ui/themes/wall", headers=AUTH, json=WALL)
    assert _add(client, {"theme": "wall"}, _png(), headers=mia).status_code == 403
    img = _add(client, {"theme": "wall"}, _png()).json()
    assert client.get(img["url"], headers=mia).status_code == 200
    assert client.delete(img["url"], headers=mia).status_code == 403
    assert client.delete(img["url"], headers=AUTH).status_code == 204
    assert _add(client, {"theme": "nothing"}, _png()).status_code == 404
    assert client.get("/api/ui/assets/not-an-id", headers=AUTH).status_code == 404
    bad = _add(client, {"theme": "wall"}, b"plain text")
    assert bad.status_code == 400 and bad.json()["detail"]["code"] == "bad_image"


def test_a_personal_personas_images_are_its_users_alone(client: TestClient) -> None:
    db_url = client.app.state.settings.database_url
    mia_id, mia = make_user(db_url, "mia")
    _, ben = make_user(db_url, "ben")
    pid = _persona(db_url, mia_id)
    r = _add(client, {"persona": pid}, _gif(2), headers=mia)
    assert r.status_code == 201, r.text
    img = r.json()
    assert img["frames"] == 2 and img["owner"] == {"persona": pid}
    assert client.get(img["url"], headers=mia).status_code == 200
    # another user and the admin do not see it (D20), and cannot add to it
    for other in (ben, AUTH):
        assert client.get(img["url"], headers=other).status_code == 404
        assert client.get(f"/api/ui/assets?persona={pid}", headers=other).status_code == 404
        assert _add(client, {"persona": pid}, _png(), headers=other).status_code == 404
        assert client.delete(img["url"], headers=other).status_code == 404
    assert client.delete(img["url"], headers=mia).status_code == 204


def test_limits_per_owner(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    client.put("/api/ui/themes/wall", headers=AUTH, json=WALL)
    monkeypatch.setattr(assets, "MAX_PER_OWNER", 2)
    assert _add(client, {"theme": "wall"}, _png()).status_code == 201
    assert _add(client, {"theme": "wall"}, _png()).status_code == 201
    r = _add(client, {"theme": "wall"}, _png())
    assert r.status_code == 409 and r.json()["detail"]["code"] == "too_many_assets"
    monkeypatch.setattr(assets, "MAX_PER_OWNER", 32)
    monkeypatch.setattr(assets, "MAX_OWNER_BYTES", 10)
    r = _add(client, {"theme": "wall"}, _png())
    assert r.status_code == 409 and r.json()["detail"]["code"] == "assets_too_large"


def test_a_theme_has_one_preview_per_kind_and_the_gallery_sees_them(client: TestClient) -> None:
    """The gallery (#42): images named preview:wide|narrow|overlay come with the theme's view; a
    new one of a kind replaces the old; a preview belongs to a theme, never to a persona."""
    client.put("/api/ui/themes/wall", headers=AUTH, json=WALL)
    first = client.post(
        "/api/ui/assets",
        headers=AUTH,
        json={"owner": {"theme": "wall"}, "name": "preview:wide", "data": _b64(_png())},
    ).json()
    second = client.post(
        "/api/ui/assets",
        headers=AUTH,
        json={"owner": {"theme": "wall"}, "name": "preview:wide", "data": _b64(_png((9, 9)))},
    ).json()
    assert client.get(first["url"], headers=AUTH).status_code == 404  # replaced
    listed = client.get("/api/ui/themes", headers=AUTH).json()
    assert listed[0]["previews"] == {"wide": second["url"]}
    boot = client.get("/api/ui/bootstrap", headers=AUTH).json()
    assert boot["themes"][0]["previews"] == {"wide": second["url"]}
    # the served document goes back into the editor: its previews are no field of the theme
    again = client.put("/api/ui/themes/wall", headers=AUTH, json=listed[0])
    assert again.status_code == 200, again.text
    bad = client.post(
        "/api/ui/assets",
        headers=AUTH,
        json={"owner": {"theme": "wall"}, "name": "preview:poster", "data": _b64(_png())},
    )
    assert bad.status_code == 400 and bad.json()["detail"]["code"] == "bad_preview"


def test_serving_a_sheet_does_not_change_how_the_browser_reads_it() -> None:
    """``asset:<id>`` becomes the hub's address only inside ``url(``: after a ``*`` its ``/`` would
    end a comment, and what the check saw as a comment would reach the browser as rules."""
    cases = json.loads((REPO_ROOT / "proto/ui/theme-css-cases.json").read_text(encoding="utf-8"))
    for case in cases["cases"]:
        if case["ok"]:
            assert themes.css_problems(assets.resolve_css(case["css"])) == [], case["css"]
    a = "0123456789abcdef0123456789abcdef"
    assert assets.resolve_css(f"/*x*asset:{a}*/ .a{{background:URL( 'asset:{a}')}}") == (
        f"/*x*asset:{a}*/ .a{{background:URL( '/api/ui/assets/{a}')}}"
    )
