"""The hub takes the pictures of the handbook pages itself (handbook_photos.py): only what is
missing, only while nobody needs the dev node, in parts that fit into the node's answers."""

import asyncio
import base64
import io
import json
import struct
import uuid
import zlib
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from tests.conftest import AUTH
from tests.fakenode import online_node
from topcoat_hub import gui_map, handbook, handbook_photos, handbook_pictures, topcoat_self
from topcoat_hub.handbook_photos import HandbookPhotos
from topcoat_hub.models import DevRepo, HandbookPicture, User
from topcoat_hub.tools import ToolError

ROOT = topcoat_self.PROTO_ROOT
NODE = uuid.uuid4()
SIZE = (900, 700)
LIMIT = 34 * 1024  # what the helper puts into one answer


def painted(seed: int) -> Image.Image:
    """A flat picture with a busy corner, which does not fit into one answer."""
    whole = Image.new("RGB", SIZE, (seed * 7 % 256, 64, 96))
    whole.paste(Image.effect_noise((300, 200), 90).convert("RGB"), (0, 0))
    return whole


class Browser:
    """The dev node with the workshop browser: handbook.mjs in small."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.quiet = True
        self.branch, self.clean = "topcoat/live", True
        self.old_image = False
        self.busy = ""
        self.other_version: set[str] = set()
        self.sheet: list[tuple[dict[str, Any], Image.Image]] = []

    async def usable_tools(self, caller: Any) -> list[dict[str, Any]]:
        assert caller.admin
        caps = ("open", "shot", "console", "close")
        return [{"node_id": str(NODE), "capability": f"browser.{c}"} for c in caps]

    async def invoke(
        self, caller: Any, node: uuid.UUID, cap: str, data: dict[str, Any], quiet: bool = False
    ) -> dict[str, Any]:
        self.calls.append((cap, data))
        self.quiet &= quiet
        if cap == "repo.status":
            return self.ok({"branch": self.branch, "clean": self.clean})
        if cap == "browser.open":
            if self.busy:
                raise ToolError(502, "failed", self.busy)
            self.opened(data["path"])
            return self.ok({"session": "1"})
        if cap == "browser.console":
            return self.ok({"messages": self.said()[data["since"] :]})
        if cap == "browser.shot":
            return self.shot(**data["region"])
        return self.ok({"closed": True})

    @staticmethod
    def ok(output: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "output": output}

    def opened(self, path: str) -> None:
        assert len(path) <= 200
        query = [p.split("=") for p in path.removeprefix("/?").split("&")]
        language = dict(query)["language"]
        self.sheet = []
        for view in (v for k, v in query if k == "handbook"):
            seen = handbook_pictures.fingerprint(gui_map.load(ROOT).views[view], language)
            for name in sorted(handbook.load(ROOT)[view].pictures()):
                n = len(self.sheet)
                at = {"x": n % 4 * 1700, "y": n // 4 * 1060, "w": SIZE[0], "h": SIZE[1]}
                said = {"view": view, "name": name, "language": language, **at}
                said["fingerprint"] = "0" * 64 if view in self.other_version else seen
                self.sheet.append((said, painted(n)))

    def said(self) -> list[dict[str, Any]]:
        texts = ["started", *(json.dumps(s) for s, _ in self.sheet), "done"]
        lines = [("handbook", t) for t in texts]
        if self.old_image:
            lines = [("info", "the worktree has no web/dist: showing the GUI of the image")]
        return [{"n": i + 1, "kind": k, "text": t} for i, (k, t) in enumerate(lines)]

    def shot(self, x: int, y: int, w: int, h: int) -> dict[str, Any]:
        for said, picture in self.sheet:
            left, top = x - said["x"], y - said["y"]
            if 0 <= left <= said["w"] - w and 0 <= top <= said["h"] - h:
                out = io.BytesIO()
                picture.crop((left, top, left + w, top + h)).save(out, "PNG")
                data = base64.b64encode(out.getvalue()).decode()
                if len(data) > LIMIT:
                    return self.ok({"fits": False})
                return self.ok({"format": "png", "base64": data})
        return {"ok": False, "error": {"message": "no picture lies there"}}

    def count(self, cap: str) -> int:
        return [c for c, _ in self.calls].count(cap)


@pytest.fixture
def browser() -> Browser:
    return Browser()


@pytest.fixture
def photos(client: TestClient, browser: Browser, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Two windows have pictures; the live repository belongs to the admin."""
    client.get("/api/handbook", headers=AUTH)  # the admin's row
    pages = {v: handbook.load(ROOT)[v] for v in ("page.sheets", "page.wiki")}
    monkeypatch.setattr(handbook, "load", lambda root: pages)
    s = client.app.state  # type: ignore[attr-defined]

    async def idle(node: uuid.UUID) -> bool:
        return service.free  # type: ignore[no-any-return, attr-defined]

    async def register() -> None:
        async with s.sessionmaker() as db:
            admin = await db.scalar(select(User.id).where(User.role == "admin").limit(1))
            name = "sloppy-topcoat-local"
            db.add(DevRepo(user_id=admin, name=name, full_name=name, token_enc="", kind="local"))
            await db.commit()

    async def nap(seconds: float) -> None:
        return None

    service = HandbookPhotos(s.sessionmaker, browser, s.settings, idle, s.fixes.lent)
    service.free = True  # type: ignore[attr-defined]
    service.sleep = nap  # type: ignore[assignment]
    client.portal.call(register)  # type: ignore[union-attr]
    return service


def tick(client: TestClient, photos: HandbookPhotos) -> int:
    return client.portal.call(photos.tick)  # type: ignore[union-attr, no-any-return]


def names(view: str) -> int:
    return len(handbook.load(ROOT)[view].pictures())


def test_it_takes_what_is_missing_and_then_rests(
    client: TestClient, photos: HandbookPhotos, browser: Browser
) -> None:
    every = 2 * (names("page.sheets") + names("page.wiki"))
    assert tick(client, photos) == every
    assert browser.count("browser.open") == browser.count("browser.close") == 2  # per language
    assert browser.quiet  # the hub's own work leaves no audit row per part

    page = client.get("/api/handbook/page.sheets?language=de", headers=AUTH).json()
    assert page["picture"]["current"] is True
    assert (page["picture"]["width"], page["picture"]["height"]) == SIZE
    at = f"/api/handbook/page.sheets/pictures/{page['picture']['name']}?language=de"
    file = client.get(at, headers=AUTH).content
    order = sorted(handbook.load(ROOT)["page.sheets"].pictures())
    seen = Image.open(io.BytesIO(file)).convert("RGB").getpixel((850, 650))
    wanted = painted(order.index(page["picture"]["name"])).getpixel((850, 650))
    assert all(abs(a - b) < 6 for a, b in zip(seen, wanted, strict=True))  # type: ignore[arg-type]

    before = len(browser.calls)
    assert tick(client, photos) == 0
    assert len(browser.calls) == before


def test_a_window_with_other_controls_is_taken_again_alone(
    client: TestClient, photos: HandbookPhotos, browser: Browser
) -> None:
    tick(client, photos)

    async def outdate() -> None:
        async with photos.sessionmaker() as db:
            row = await db.scalar(
                select(HandbookPicture).where(
                    HandbookPicture.view == "page.wiki", HandbookPicture.language == "en"
                )
            )
            assert row is not None
            row.fingerprint = "0" * 64
            await db.commit()

    client.portal.call(outdate)  # type: ignore[union-attr]
    browser.calls.clear()
    assert tick(client, photos) == 0  # asked a moment ago: the next try is half a day later
    photos._asked.clear()
    assert tick(client, photos) == 1
    opened = [d["path"] for c, d in browser.calls if c == "browser.open"]
    assert opened == ["/?handbook=page.wiki&language=en"]


def test_nothing_starts_while_somebody_needs_the_node(
    client: TestClient, photos: HandbookPhotos, browser: Browser
) -> None:
    photos.free = False  # type: ignore[attr-defined]
    assert tick(client, photos) == 0 and browser.calls == []

    photos.free = True  # type: ignore[attr-defined]
    draft = client.app.state.fixes._lock  # type: ignore[attr-defined]
    client.portal.call(draft.acquire)  # type: ignore[union-attr]
    assert tick(client, photos) == 0 and browser.calls == []
    draft.release()


def test_it_gives_way_in_the_middle_and_goes_on_later(
    client: TestClient, photos: HandbookPhotos, browser: Browser
) -> None:
    real = browser.shot

    def interrupted(**region: int) -> dict[str, Any]:
        photos.free = False  # type: ignore[attr-defined]
        return real(**region)

    browser.shot = interrupted  # type: ignore[method-assign, assignment]
    pauses = []
    for _ in range(9):
        photos.free, photos._rest_until = True, None  # type: ignore[attr-defined]
        browser.calls.clear()
        before = handbook_photos._now()
        tick(client, photos)
        assert browser.count("browser.open") == browser.count("browser.close") == 1
        assert browser.count("browser.shot") == 1  # not the rest of the picture
        assert photos._rest_until is not None
        pauses.append(round((photos._rest_until - before) / timedelta(minutes=15)))
    assert pauses == [1, 2, 4, 8, 16, 32, 48, 48, 48]  # quarters of an hour, up to half a day

    browser.shot = real  # type: ignore[method-assign]
    photos.free = True  # type: ignore[attr-defined]
    browser.calls.clear()
    assert tick(client, photos) == 0 and browser.calls == []  # it still rests
    photos._rest_until = None
    assert tick(client, photos) == 2 * (names("page.sheets") + names("page.wiki"))
    assert photos._gave_way == 0


def test_a_node_that_goes_away_is_asked_again_soon(
    client: TestClient, photos: HandbookPhotos, browser: Browser
) -> None:
    def gone() -> list[dict[str, Any]]:
        photos.free = False  # type: ignore[attr-defined]
        raise ToolError(409, "node_offline", "the node is offline")

    browser.said = gone  # type: ignore[method-assign]
    assert tick(client, photos) == 0
    assert photos._asked == {} and photos._rest_until is not None


@pytest.mark.parametrize("state", [{"branch": "topcoat/fix-12"}, {"clean": False}])
def test_only_the_live_code_is_photographed(
    client: TestClient, photos: HandbookPhotos, browser: Browser, state: dict[str, Any]
) -> None:
    vars(browser).update(state)
    assert tick(client, photos) == 0
    assert browser.count("browser.open") == 0


def test_a_picture_of_another_version_is_not_stored(
    client: TestClient, photos: HandbookPhotos, browser: Browser
) -> None:
    browser.other_version = {"page.sheets"}
    assert tick(client, photos) == 2 * names("page.wiki")
    page = client.get("/api/handbook/page.sheets", headers=AUTH).json()
    assert page["picture"] is None


def test_an_old_image_and_a_busy_browser_are_not_asked_all_day(
    client: TestClient, photos: HandbookPhotos, browser: Browser
) -> None:
    browser.old_image = True
    assert tick(client, photos) == 0
    assert (browser.count("browser.open"), browser.count("browser.close")) == (1, 1)
    assert tick(client, photos) == 0
    assert browser.count("browser.open") == 1

    browser.old_image, browser.busy = False, "a browser session is open"
    photos._rest_until = None
    photos._asked.clear()
    assert tick(client, photos) == 0 == tick(client, photos)
    assert browser.count("browser.open") == 2
    assert photos._rest_until is not None
    photos._rest_until -= timedelta(hours=1)
    browser.busy = ""
    assert tick(client, photos) > 0  # nothing was marked as asked for


def png(size: tuple[int, int], *chunks: tuple[bytes, bytes]) -> str:
    """A PNG of these chunks after a header that claims this size."""
    head = struct.pack(">IIBBBBB", *size, 8, 2, 0, 0, 0)
    out = b"\x89PNG\r\n\x1a\n"
    for kind, data in ((b"IHDR", head), *chunks, (b"IEND", b"")):
        out += struct.pack(">I", len(data)) + kind + data
        out += struct.pack(">I", zlib.crc32(kind + data))
    return base64.b64encode(out).decode()


def test_a_picture_that_never_comes_keeps_no_other_away(
    client: TestClient, photos: HandbookPhotos, browser: Browser
) -> None:
    real = browser.shot
    first = sorted(handbook.load(ROOT)["page.sheets"].pictures())[0]

    def broken(**region: int) -> dict[str, Any]:
        said = browser.sheet[0][0]
        if said["name"] == first and region["x"] < 1700 and region["y"] < 1060:
            return browser.ok({"base64": "AAAA"})
        return real(**region)

    browser.shot = broken  # type: ignore[method-assign, assignment]
    assert tick(client, photos) == 2 * (names("page.sheets") + names("page.wiki") - 1)
    page = client.get("/api/handbook/page.sheets", headers=AUTH).json()
    assert page["picture"] is None or page["picture"]["name"] != first


def test_a_browser_that_stops_answering_ends_the_visit(
    client: TestClient, photos: HandbookPhotos, browser: Browser
) -> None:
    lines = browser.said
    gone: list[bool] = []

    def shot(**region: int) -> dict[str, Any]:
        gone.append(True)
        raise ToolError(504, "timeout", "the node did not answer in time")

    def said() -> list[dict[str, Any]]:
        if gone:
            raise ToolError(504, "timeout", "the node did not answer in time")
        return lines()

    browser.shot, browser.said = shot, said  # type: ignore[method-assign, assignment]
    assert tick(client, photos) == 0
    assert browser.count("browser.shot") < 10  # not every part of every picture
    assert browser.count("browser.close") == browser.count("browser.open")


@pytest.mark.parametrize(
    "data",
    [
        png((60000, 60000), (b"IDAT", b"")),  # a decompression bomb by its header
        png((41, 40), (b"IDAT", zlib.compress(b"\0" * 124 * 40))),  # another size
        png((40, 40), (b"IDAT", zlib.compress(b"\0" * 50))),  # cut off
        "«masked:api_key»",
        "",
    ],
)
def test_an_answer_that_is_no_picture_of_the_part(data: str) -> None:
    assert handbook_photos._png(Browser.ok({"base64": data}), (40, 40)) is None


def test_an_open_that_timed_out_is_closed(
    client: TestClient, photos: HandbookPhotos, browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    def late(path: str) -> None:
        raise ToolError(504, "timeout", "the node did not answer in time")

    monkeypatch.setattr(browser, "opened", late)
    assert tick(client, photos) == 0
    assert browser.count("browser.close") == 1


def test_the_browser_of_another_node_is_not_used(
    client: TestClient, photos: HandbookPhotos, browser: Browser, connect: Any
) -> None:
    other = uuid.UUID(online_node(client, connect, "node-other").node_id)

    async def move() -> None:
        async with photos.sessionmaker() as db:
            row = await db.scalar(select(DevRepo))
            assert row is not None
            row.node_id = other
            await db.commit()

    client.portal.call(move)  # type: ignore[union-attr]
    assert tick(client, photos) == 0 and browser.calls == []


def test_a_draft_waits_for_the_copy_and_is_not_refused(client: TestClient) -> None:
    """While the browser copies the live code, a person's click on Apply is no "another fix is
    being applied": the draft has the workshop and waits for the copy."""
    fixes = client.app.state.fixes  # type: ignore[attr-defined]

    async def run() -> None:
        async with fixes.lent() as free:
            assert free and not fixes._lock.locked()
            async with fixes._lock:
                waiting = asyncio.ensure_future(fixes._given_back())
                await asyncio.sleep(0)
                assert not waiting.done()
        async with fixes._lock:
            await waiting
            async with fixes.lent() as free:
                assert not free

    client.portal.call(run)  # type: ignore[union-attr]


def test_what_counts_as_somebody_needs_the_node(client: TestClient, connect: Any) -> None:
    """The hub's own rule (main.py), one reason after the other."""
    node = uuid.UUID(online_node(client, connect, "node-dev", loaded=["small"]).node_id)
    s = client.app.state  # type: ignore[attr-defined]

    def free() -> bool:
        return client.portal.call(s.handbook_photos.idle, node)  # type: ignore[union-attr, no-any-return]

    assert free()
    s.memory.activity.begin()
    assert not free()
    s.memory.activity.running = 0
    assert free()
    s.agents._running[node] = None  # a run anywhere may want the one browser
    assert not free()
    s.agents._parked[node] = node  # it only waits for a sleeping node
    assert free()
    del s.agents._running[node], s.agents._parked[node]
    key = s.gateway._track("node-dev", "small")
    assert not free()
    s.gateway._untrack(key)
    s.tools._running[1] = {
        "node_id": node, "capability": "repo.test_wait", "via": "gui", "task_id": None, "since": 0.0
    }  # fmt: skip
    assert not free()
    del s.tools._running[1]
    client.post("/api/scheduling/pause", headers=AUTH, json={"minutes": 5})
    assert not free()
    assert not client.portal.call(s.handbook_photos.idle, uuid.uuid4())  # type: ignore[union-attr]


def test_every_window_fits_on_a_sheet_and_into_the_address() -> None:
    """The limits of handbook.mjs and of browser.open."""
    text = (Path(ROOT).parent / "deploy/workshop/browser/handbook.mjs").read_text(encoding="utf-8")
    assert f"MAX_PICTURES = {handbook_photos.MAX_PICTURES};" in text
    for view, page in handbook.load(ROOT).items():
        assert len(page.pictures()) <= handbook_photos.MAX_PICTURES, view
        assert len(handbook_photos.address([view], "en")) <= handbook_photos.MAX_PATH
