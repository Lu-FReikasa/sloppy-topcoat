"""The pictures of the handbook pages of the GUI (D107): checked, encoded again, kept, shown.

``npm run handbook-pictures`` (``web/scripts``) photographs the windows over a faked hub with
invented data and an admin's token sends them here, or the hub has the workshop browser run it
(``handbook_photos.py``). Which pictures a page has stands in its text
file (``handbook.Picture``); a picture nobody named there is refused.

The sender says which state of the window it photographed: :func:`fingerprint` of the view in the
GUI map of its checkout. When the hub's own map gives another one, the page says that the picture
is from an earlier version. It notices new, gone and renamed controls, not a change of looks."""

import base64
import binascii
import hashlib
import io
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from topcoat_hub.chat_images import DAMAGED as DAMAGED
from topcoat_hub.models import HandbookPicture

if TYPE_CHECKING:
    from PIL.Image import Image

MAX_UPLOAD_BYTES = 6 * 1024 * 1024  # one PNG as it is sent
MAX_UPLOAD_CHARS = (MAX_UPLOAD_BYTES + 2) // 3 * 4
MAX_SIDE = 4096
MAX_PIXELS = 8_000_000  # checked before it is decoded (a decompression bomb)
MAX_STORED_BYTES = 1024 * 1024
QUALITY = 90
CONTENT_TYPE = "image/webp"


class PictureError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def fingerprint(view: dict[str, Any], language: str) -> str:
    """The names of a view and its controls in one language, as a hash. ``fingerprint`` in
    ``web/scripts/lib/handbook-shots.mjs`` makes the same one; a test on each side holds it."""
    lines = [view[language]]
    lines += ["\t".join((c["kind"], c["key"], c[language])) for c in view.get("controls", ())]
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def encode(text: str) -> tuple[bytes, int, int]:
    """A new WebP of the pixels of a PNG sent as base64, and its size."""
    from PIL import Image  # Pillow loads its plug-ins on first use

    try:
        raw = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise PictureError(400, "bad_image", "the picture is not valid base64") from exc
    try:
        with Image.open(io.BytesIO(raw), formats=("PNG",)) as probe:
            width, height = probe.size
            if max(width, height) > MAX_SIDE or width * height > MAX_PIXELS:
                raise PictureError(413, "image_too_large", "the picture has too many pixels")
            pixels = probe.convert("RGB")
    except (*DAMAGED, Image.DecompressionBombError) as exc:
        raise PictureError(400, "bad_image", "the file is not a readable PNG") from exc
    return to_webp(pixels)


def to_webp(pixels: "Image") -> tuple[bytes, int, int]:
    """What is kept of a picture: a WebP of its pixels, and its size."""
    from PIL import Image

    width, height = pixels.size
    if width * height > MAX_PIXELS:
        raise PictureError(413, "image_too_large", "the picture has too many pixels")
    out = io.BytesIO()
    # a new image from the pixels alone: nothing of the file's own metadata comes along
    Image.frombytes("RGB", pixels.size, pixels.tobytes()).save(out, "WEBP", quality=QUALITY)
    if out.tell() > MAX_STORED_BYTES:
        raise PictureError(413, "image_too_large", "the picture is too large to keep")
    return out.getvalue(), width, height


class PictureStore:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def put(
        self, key: tuple[str, str, str], encoded: tuple[bytes, int, int], seen: str
    ) -> None:
        """Keep a picture in the place of the one before."""
        data, width, height = encoded
        view, name, language = key
        values = {
            "width": width,
            "height": height,
            "sha256": hashlib.sha256(data).hexdigest(),
            "fingerprint": seen,
            "data": data,
            "taken_at": datetime.now(UTC),
        }
        await self.db.execute(
            insert(HandbookPicture)
            .values(view=view, name=name, language=language, **values)
            .on_conflict_do_update(index_elements=["view", "name", "language"], set_=values)
        )

    async def get(self, view: str, name: str, language: str) -> HandbookPicture | None:
        return await self.db.get(HandbookPicture, (view, name, language))

    async def of(self, view: str, language: str, now: str) -> dict[str, dict[str, Any]]:
        """What a page says about its pictures, by their name; without the files."""
        p = HandbookPicture
        rows: Sequence[Any] = (
            await self.db.execute(
                select(p.name, p.width, p.height, p.sha256, p.fingerprint).where(
                    p.view == view, p.language == language
                )
            )
        ).all()
        return {
            r.name: {
                "name": r.name,
                "width": r.width,
                "height": r.height,
                "version": r.sha256[:16],
                "current": r.fingerprint == now,
            }
            for r in rows
        }
