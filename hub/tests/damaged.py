"""Damaged pictures for the upload tests: each starts like a real one, and Pillow trips over it with
an error of its own code instead of one that says the file is unreadable."""

import io
import struct
import zlib

from PIL import Image


def _png(kind: bytes, data: bytes) -> bytes:
    """A PNG with one more chunk after its pixels."""
    out = io.BytesIO()
    Image.new("RGB", (8, 4), "red").save(out, "PNG")
    raw = out.getvalue()
    end = raw.rindex(b"IEND") - 4
    crc = struct.pack(">I", zlib.crc32(kind + data))
    return raw[:end] + struct.pack(">I", len(data)) + kind + data + crc + raw[end:]


def png_with_an_empty_profile() -> bytes:
    """IndexError when the pixels are read."""
    return _png(b"iCCP", b"")


def png_with_a_cut_exif() -> bytes:
    """struct.error when its orientation is looked up."""
    return _png(b"eXIf", b"MM\0*")


def png_without_its_palette() -> bytes:
    """AssertionError when its colours are looked up."""
    out = io.BytesIO()
    Image.new("P", (8, 4)).save(out, "PNG", transparency=0)
    raw = out.getvalue()
    start = raw.index(b"PLTE") - 4
    (size,) = struct.unpack(">I", raw[start : start + 4])
    return raw[:start] + raw[start + 12 + size :]


def gif_cut_in_its_second_frame() -> bytes:
    """IndexError when the frames are counted."""
    out = io.BytesIO()
    first, second = (Image.new("RGB", (6, 6), c) for c in ("red", "blue"))
    first.save(out, "GIF", save_all=True, append_images=[second], duration=80)
    raw = out.getvalue()
    return raw[: raw.rindex(b"\x21\xf9") + 4]
