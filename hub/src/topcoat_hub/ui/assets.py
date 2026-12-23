"""Images of themes and personas as hub files (D114, issue #47).

A theme's background or sprite sheet and a persona's figure are stored here, never as a remote URL
and never as the file the person gave: the file is decoded and a new one is encoded from its pixels
alone (PNG stays PNG, WebP stays WebP, GIF stays GIF, an animation keeps its frames and their
timing), so no metadata and no payload of the original comes along. Limits per file and per owner
keep a theme from filling the database.

An image belongs to exactly one theme or persona (``UiAsset``) and goes with it: removing the theme
or the persona removes its images (the foreign keys cascade). Theme CSS names an image as
``asset:<id>``; the hub turns that into its own address when it serves the theme
(:func:`resolve_css`), and the web loads it with the token (an ``<img>`` or a style sheet cannot
send it). Who may read and change an image follows its owner: a theme's and a household persona's
images everybody reads and an admin changes; a personal persona's only its user (D20).
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import io
import re
import struct
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub.chat_images import DAMAGED
from topcoat_hub.models import HOUSEHOLD_ID, Persona, UiAsset, UiTheme

FORMATS = ("PNG", "WEBP", "GIF")
CONTENT_TYPES = {"PNG": "image/png", "WEBP": "image/webp", "GIF": "image/gif"}
MAX_UPLOAD_BYTES = 8 * 1024 * 1024  # one file as it is sent (before re-encoding)
MAX_UPLOAD_CHARS = (MAX_UPLOAD_BYTES + 2) // 3 * 4 + 64  # its base64
MAX_SIDE = 4096  # either side of a picture
MAX_PIXELS = 16_777_216  # of one frame, checked before it is decoded (a decompression bomb)
MAX_FRAMES = 240
MAX_ANIMATION_PIXELS = 64_000_000  # of all frames together
MAX_STORED_BYTES = 4 * 1024 * 1024  # one file after re-encoding
MAX_PER_OWNER = 32
MAX_OWNER_BYTES = 16 * 1024 * 1024
NAME_MAX = 80
# the preview pictures of a theme in the gallery (#42): images named "preview:<kind>", one per kind
PREVIEW_KINDS = ("wide", "narrow", "overlay")
PREVIEW_PREFIX = "preview:"

# ``asset:<id>`` in a style sheet, and the hub's address it becomes (both are accepted in a sheet)
ASSET_REF = re.compile(r"asset:([0-9a-f]{32})")
ASSET_PATH = "/api/ui/assets/"
_SERVED_REF = re.compile(re.escape(ASSET_PATH) + r"([0-9a-f]{32})")
# ``asset:<id>`` only where it opens a ``url(``: anywhere else, the ``/`` of the address could turn
# a ``*`` before it into ``*/`` and end a comment the check saw going on
_URL_ASSET_REF = re.compile(r"""((?i:url)\(\s*['"]?)asset:([0-9a-f]{32})""")


class AssetError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


@dataclass(frozen=True)
class Encoded:
    data: bytes
    content_type: str
    width: int
    height: int
    frames: int


def decode_upload(text: str) -> bytes:
    """The bytes of one image sent as base64 (a ``data:image/...`` URL is accepted too). A URL to
    anywhere else is refused: the hub stores only what it was given and checked."""
    stripped = text.strip()
    if re.match(r"^[a-z][a-z0-9+.-]*://", stripped, re.I) or stripped.lower().startswith("//"):
        raise AssetError(400, "remote_url", "an image must be sent as a file, never as a URL")
    if stripped.lower().startswith("data:"):
        head, _, stripped = stripped.partition(",")
        if not head.lower().startswith("data:image/") or ";base64" not in head.lower():
            raise AssetError(400, "bad_image", "only a base64 data:image URL")
    if len(stripped) > MAX_UPLOAD_CHARS:
        raise AssetError(413, "image_too_large", f"at most {MAX_UPLOAD_BYTES // 1048576} MB")
    try:
        raw = base64.b64decode(stripped, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise AssetError(400, "bad_image", "the image is not valid base64") from exc
    if not raw:
        raise AssetError(400, "bad_image", "the image is empty")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise AssetError(413, "image_too_large", f"at most {MAX_UPLOAD_BYTES // 1048576} MB")
    return raw


def _write(fmt: str, frames: list[Any], durations: list[int], loop: int) -> bytes:
    """The file of ``frames`` in the format ``fmt``."""
    out = io.BytesIO()
    first, rest = frames[0], frames[1:]
    if fmt == "PNG" and rest:  # an APNG stays animated
        first.save(
            out,
            "PNG",
            save_all=True,
            append_images=rest,
            duration=durations,
            loop=loop,
            disposal=1,
        )
    elif fmt == "PNG":
        first.save(out, "PNG", optimize=True)
    elif fmt == "WEBP":
        extra: dict[str, Any] = {"save_all": True, "append_images": rest} if rest else {}
        if rest:
            extra.update(duration=durations, loop=loop)
        first.save(out, "WEBP", lossless=True, **extra)
    else:
        extra = {"save_all": True, "append_images": rest, "duration": durations} if rest else {}
        first.save(out, "GIF", loop=loop, disposal=2, **extra)
    return out.getvalue()


def reencode(raw: bytes) -> Encoded:
    """A new file of the picture in ``raw``, in the format it came in, made from its pixels alone
    (no EXIF, no colour profile, no comment, nothing after the image data). Raises
    :class:`AssetError` for anything that is not a PNG, WebP or GIF within the limits."""
    from PIL import Image  # Pillow loads its plug-ins on first use

    frames: list[Any] = []
    durations: list[int] = []
    try:
        with Image.open(io.BytesIO(raw), formats=FORMATS) as probe:
            fmt = probe.format or ""
            if fmt not in FORMATS:
                raise AssetError(400, "bad_image", "only PNG, WebP and GIF images")
            width, height = probe.size
            if width > MAX_SIDE or height > MAX_SIDE or width * height > MAX_PIXELS:
                raise AssetError(413, "image_too_large", f"at most {MAX_SIDE} px on each side")
            count = int(getattr(probe, "n_frames", 1) or 1)
            if count > MAX_FRAMES:
                raise AssetError(413, "image_too_large", f"at most {MAX_FRAMES} frames")
            if count * width * height > MAX_ANIMATION_PIXELS:
                raise AssetError(413, "image_too_large", "the animation has too many pixels")
            loop = int(probe.info.get("loop", 0) or 0)
            for index in range(count):
                probe.seek(index)
                frame = probe.convert("RGBA")
                frame.load()
                # a new image from the pixels alone: Pillow writes what ``info`` holds into the
                # file it saves, so nothing of it may come along
                frames.append(Image.frombytes("RGBA", frame.size, frame.tobytes()))
                durations.append(max(int(probe.info.get("duration", 100) or 100), 20))
    except AssetError:
        raise
    except (*DAMAGED, Image.DecompressionBombError) as exc:
        raise AssetError(400, "bad_image", "the file is not a readable PNG, WebP or GIF") from exc
    if not frames:
        raise AssetError(400, "bad_image", "the image has no frames")
    try:
        data = _write(fmt, frames, durations, loop)
    # Pillow adds up the times of frames that look the same, and the sum may not fit its field
    except (OverflowError, ValueError, struct.error) as exc:
        raise AssetError(400, "bad_image", "the animation runs too long") from exc
    if len(data) > MAX_STORED_BYTES:
        raise AssetError(413, "image_too_large", "the image is too large once encoded again")
    return Encoded(data, CONTENT_TYPES[fmt], frames[0].width, frames[0].height, len(frames))


def view(row: UiAsset) -> dict[str, Any]:
    owner = {"theme": row.theme_key} if row.theme_key else {"persona": str(row.persona_id)}
    return {
        "id": row.id.hex,
        "ref": f"asset:{row.id.hex}",
        "url": f"{ASSET_PATH}{row.id.hex}",
        "owner": owner,
        "version": row.version,
        "name": row.name,
        "content_type": row.content_type,
        "width": row.width,
        "height": row.height,
        "frames": row.frames,
        "size": row.size,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def css_refs(css: str) -> set[str]:
    """The ids of the images a style sheet names, as ``asset:<id>`` or by the hub's address."""
    return set(ASSET_REF.findall(css)) | set(_SERVED_REF.findall(css))


def resolve_css(css: str) -> str:
    """The style sheet as it is served: every ``url(asset:<id>)`` with the hub's address of that
    image. Only inside ``url(``, so the browser reads the served sheet as the check read the stored
    one (``css_problems`` agrees on both)."""
    return _URL_ASSET_REF.sub(lambda m: m.group(1) + ASSET_PATH + m.group(2), css)


def parse_id(text: str) -> uuid.UUID | None:
    text = text.removeprefix("asset:")
    if not re.fullmatch(r"[0-9a-f]{32}|[0-9a-f-]{36}", text):
        return None
    try:
        return uuid.UUID(text)
    except ValueError:
        return None


@dataclass(frozen=True)
class Owner:
    """A theme or a persona that images belong to, and who may change them."""

    theme: UiTheme | None
    persona: Persona | None

    @property
    def user_id(self) -> uuid.UUID:
        if self.persona is not None and self.persona.scope == "user":
            return self.persona.user_id
        return HOUSEHOLD_ID

    @property
    def version(self) -> int:
        if self.theme is not None:
            return self.theme.rev
        return self.persona.version if self.persona is not None else 1


def may_read(row_user: uuid.UUID, caller: uuid.UUID) -> bool:
    """Household images everybody reads; a personal one only its user (D20, even not an admin)."""
    return row_user in (HOUSEHOLD_ID, caller)


def may_change(row_user: uuid.UUID, caller: uuid.UUID, admin: bool) -> bool:
    return (row_user == HOUSEHOLD_ID and admin) or row_user == caller


class AssetStore:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def owner(self, theme: str | None, persona: str | None) -> Owner:
        """The owner a request names; 404 when there is none (or the caller may not know it is
        there: the store's callers check the user right after)."""
        if (theme is None) == (persona is None):
            raise AssetError(400, "bad_owner", "name either a theme or a persona")
        if theme is not None:
            row = await self.db.get(UiTheme, theme)
            if row is None:
                raise AssetError(404, "not_found", "there is no such theme")
            return Owner(row, None)
        pid = parse_id(str(persona))
        found = await self.db.get(Persona, pid) if pid else None
        if found is None:
            raise AssetError(404, "not_found", "there is no such persona")
        return Owner(None, found)

    async def of(self, owner: Owner) -> list[UiAsset]:
        query = select(UiAsset).order_by(UiAsset.created_at, UiAsset.id)
        if owner.theme is not None:
            query = query.where(UiAsset.theme_key == owner.theme.key)
        elif owner.persona is not None:
            query = query.where(UiAsset.persona_id == owner.persona.id)
        return list((await self.db.scalars(query)).all())

    async def add(self, owner: Owner, raw: bytes, name: str, by: uuid.UUID) -> UiAsset:
        """Store one image. A preview of a theme (``preview:<kind>``) replaces the one before it."""
        name = name.strip()[:NAME_MAX]
        replaced: list[UiAsset] = []
        if name.startswith(PREVIEW_PREFIX) and (
            owner.theme is None or name.removeprefix(PREVIEW_PREFIX) not in PREVIEW_KINDS
        ):
            raise AssetError(
                400,
                "bad_preview",
                "a preview belongs to a theme and is one of "
                + ", ".join(PREVIEW_PREFIX + k for k in PREVIEW_KINDS),
            )
        # decoding and encoding take seconds for a large animation: not on the event loop
        encoded = await asyncio.to_thread(reencode, raw)
        held = await self.of(owner)
        if name.startswith(PREVIEW_PREFIX):
            replaced = [a for a in held if a.name == name]
            held = [a for a in held if a.name != name]
        if len(held) >= MAX_PER_OWNER:
            raise AssetError(409, "too_many_assets", f"at most {MAX_PER_OWNER} images per owner")
        if sum(a.size for a in held) + len(encoded.data) > MAX_OWNER_BYTES:
            raise AssetError(
                409, "assets_too_large", f"at most {MAX_OWNER_BYTES // 1048576} MB per owner"
            )
        row = UiAsset(
            id=uuid.uuid4(),
            user_id=owner.user_id,
            theme_key=owner.theme.key if owner.theme else None,
            persona_id=owner.persona.id if owner.persona else None,
            version=owner.version,
            name=name,
            content_type=encoded.content_type,
            width=encoded.width,
            height=encoded.height,
            frames=encoded.frames,
            size=len(encoded.data),
            sha256=hashlib.sha256(encoded.data).hexdigest(),
            data=encoded.data,
            created_by=by,
        )
        self.db.add(row)
        for old in replaced:
            await self.db.delete(old)
        await self.db.flush()
        await self.db.refresh(row)
        return row

    async def previews(self) -> dict[str, dict[str, str]]:
        """The preview pictures of every theme, by theme key and kind: the hub's address of each."""
        rows = (
            await self.db.execute(
                select(UiAsset.theme_key, UiAsset.name, UiAsset.id).where(
                    UiAsset.theme_key.is_not(None), UiAsset.name.startswith(PREVIEW_PREFIX)
                )
            )
        ).all()
        out: dict[str, dict[str, str]] = {}
        for key, name, asset_id in rows:
            kind = str(name).removeprefix(PREVIEW_PREFIX)
            if kind in PREVIEW_KINDS:
                out.setdefault(str(key), {})[kind] = ASSET_PATH + asset_id.hex
        return out

    async def get(self, asset_id: uuid.UUID) -> UiAsset | None:
        return await self.db.get(UiAsset, asset_id)

    async def theme_problems(self, key: str, css: str) -> list[str]:
        """The images a theme's style sheet names that are not images of this theme."""
        ids = css_refs(css)
        if not ids:
            return []
        ids_of_theme = await self.db.scalars(select(UiAsset.id).where(UiAsset.theme_key == key))
        own = {u.hex for u in ids_of_theme}
        return [
            f"css: asset:{i} is not an image of this theme (add it under its images first)"
            for i in sorted(ids - own)
        ]
