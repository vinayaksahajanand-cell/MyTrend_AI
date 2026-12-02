"""Upload validation without any imaging library: magic bytes, size, and dimensions read straight from the JPEG/PNG headers.
Also detects truncated files (JPEG without end marker, PNG without IEND). Face presence is NOT checked here (needs the GPU-side detector; the runner
reports NO_FACE)."""
from __future__ import annotations

import struct
from typing import Tuple

from .config import Limits
from .errors import Code, JobError

PNG_SIG = b"\x89PNG\r\n\x1a\n"
_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


def _jpeg_size(data: bytes) -> Tuple[int, int, int]:
    """(width, height, position of the main frame header). Embedded thumbnails (EXIF) have their own end markers BEFORE this position."""
    if data[:2] != b"\xff\xd8":
        raise JobError(Code.BAD_IMAGE, "no JPEG start marker")
    i, n = 2, len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            raise JobError(Code.BAD_IMAGE, "bad JPEG marker structure")
        while i < n and data[i] == 0xFF:      # fill bytes
            i += 1
        if i >= n:
            break
        marker = data[i]; i += 1
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            continue
        if marker == 0xD9:
            break
        if i + 2 > n:
            break
        seg = struct.unpack(">H", data[i:i + 2])[0]
        if seg < 2:
            raise JobError(Code.BAD_IMAGE, "bad JPEG segment length")
        if marker in _SOF:
            if i + 7 > n:
                break
            h, w = struct.unpack(">HH", data[i + 3:i + 7])
            return w, h, i
        if marker == 0xDA:                    # start of scan before any frame header
            break
        i += seg
    raise JobError(Code.BAD_IMAGE, "no JPEG frame header")


def _png_size(data: bytes) -> Tuple[int, int]:
    if len(data) < 33 or data[:8] != PNG_SIG or data[12:16] != b"IHDR" or struct.unpack(">I", data[8:12])[0] != 13:
        raise JobError(Code.BAD_IMAGE, "bad PNG header")
    w, h = struct.unpack(">II", data[16:24])
    return w, h


def sniff_image(data: bytes) -> Tuple[str, int, int]:
    """Return (kind 'jpeg'|'png', width, height) or raise JobError. The file type is decided from the BYTES, never from a file name."""
    if data[:2] == b"\xff\xd8":
        w, h, sof = _jpeg_size(data)
        # a properly terminated JPEG has an end-of-image marker AFTER its main frame header. Data after that marker is allowed: real phone and web photos often
        # carry a trailer (maker notes, 1.4 KB in the P002 photo; found in the Gate 2A run). Entropy-coded data never contains FF D9 by accident, and the
        # ffmpeg decode check still refuses damaged pixels.
        if data.rfind(b"\xff\xd9") <= sof:
            raise JobError(Code.BAD_IMAGE, "JPEG is truncated")
        return "jpeg", w, h
    if data[:8] == PNG_SIG:
        w, h = _png_size(data)
        if data.rfind(b"IEND") <= 24:
            raise JobError(Code.BAD_IMAGE, "PNG is truncated")
        return "png", w, h
    raise JobError(Code.UNSUPPORTED_TYPE, "not JPEG or PNG")


def validate_image(data: bytes, limits: Limits) -> Tuple[str, int, int]:
    if not isinstance(data, (bytes, bytearray)) or len(data) == 0:
        raise JobError(Code.BAD_IMAGE, "empty upload")
    if len(data) > limits.max_image_bytes:
        raise JobError(Code.IMAGE_TOO_LARGE, "%d bytes" % len(data))
    kind, w, h = sniff_image(bytes(data))
    if not (limits.min_side_px <= w <= limits.max_side_px and limits.min_side_px <= h <= limits.max_side_px):
        raise JobError(Code.IMAGE_DIMENSIONS, "%dx%d" % (w, h))
    return kind, w, h


def extension_for(kind: str) -> str:
    return {"jpeg": "jpg", "png": "png"}[kind]
