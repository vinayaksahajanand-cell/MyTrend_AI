#!/usr/bin/env python
"""Generates web/test/fixtures/parity.json by running the REAL worker code (worker/errors.py, worker/validation.py, worker/jobs.py public_view, worker/service.py idempotency
formulas) on many inputs. The TypeScript API (web/lib) must reproduce every answer exactly (web/test/parity.test.ts); worker/tests/test_web_parity_fixtures.py fails if this
file is stale, so changing a rule on EITHER side without the other is caught. Synthetic bytes only (no face data).
usage: py -3.12 -I scripts/gen_web_parity_fixtures.py          (rewrites the fixture file)"""
import base64
import hashlib
import json
import os
import struct
import sys
import zlib

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, REPO)
OUT = os.path.join(REPO, "web", "test", "fixtures", "parity.json")

from worker import errors  # noqa: E402
from worker.config import Limits  # noqa: E402
from worker.errors import Code, JobError  # noqa: E402
from worker.jobs import public_view  # noqa: E402
from worker.validation import extension_for, validate_image  # noqa: E402


def jpeg(w, h, trailer=b"", eoi=True, thumb_eoi_before_sof=False, app_pad=0):
    app = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    if thumb_eoi_before_sof:
        app += b"\xff\xe1" + struct.pack(">H", 6) + b"\xff\xd9\x00\x00"        # an embedded thumbnail's own end marker BEFORE the main frame header
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, h, w, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + app + sof + b"\x00" * app_pad + (b"\xff\xd9" if eoi else b"") + trailer


def png(w, h, iend=True, ihdr_len=13, sig=b"\x89PNG\r\n\x1a\n"):
    def chunk(t, d, ln=None):
        c = struct.pack(">I", len(d) if ln is None else ln) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes(((x + y) % 256) for x in range(w * 3)) for y in range(h))
    return sig + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0), ihdr_len) + chunk(b"IDAT", zlib.compress(raw)) + (chunk(b"IEND", b"") if iend else b"")


def vectors():
    L = Limits()
    cases = [
        ("jpeg 400x500", jpeg(400, 500)),
        ("jpeg with a trailer after the end marker (real phone photos)", jpeg(640, 480, trailer=b"MAKERNOTE" * 100)),
        ("jpeg 256x256 (minimum)", jpeg(256, 256)),
        ("jpeg 4096x4096 (maximum)", jpeg(4096, 4096)),
        ("jpeg 255x400 (too small)", jpeg(255, 400)),
        ("jpeg 400x4097 (too large)", jpeg(400, 4097)),
        ("jpeg 100x100", jpeg(100, 100)),
        ("jpeg without an end marker (truncated)", jpeg(400, 400, eoi=False)),
        ("jpeg whose only end marker is an embedded thumbnail's", jpeg(400, 400, eoi=False, thumb_eoi_before_sof=True)),
        ("jpeg with a thumbnail end marker AND a real one", jpeg(400, 400, thumb_eoi_before_sof=True)),
        ("jpeg start marker only", b"\xff\xd8"),
        ("jpeg with garbage after the start marker", b"\xff\xd8garbage-bytes-here"),
        ("jpeg with a zero-length segment", b"\xff\xd8\xff\xe0\x00\x01" + b"\x00" * 20),
        ("png 300x300", png(300, 300)),
        ("png 256x256", png(256, 256)),
        ("png 300x4097 header (dimension check)", png(300, 4097)[:60] + b"IEND" + b"\x00" * 40),
        ("png without IEND (truncated)", png(300, 300, iend=False)),
        ("png with a wrong IHDR length", png(300, 300, ihdr_len=12)),
        ("png with only 4 signature bytes then jpeg magic", b"\x89PNG" + b"\xff\xd8" + b"\x00" * 50),
        ("empty upload", b""),
        ("gif", b"GIF89a" + b"\x00" * 100),
        ("plain text", b"hello, this is not an image" * 10),
        ("single byte", b"\xff"),
        ("webp-like", b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 40),
    ]
    out = []
    for name, data in cases:
        try:
            kind, w, h = validate_image(data, L)
            exp = {"ok": [kind, w, h], "ext": extension_for(kind)}
        except JobError as e:
            exp = {"error": e.code.value}
        out.append({"name": name, "b64": base64.b64encode(data).decode(), "expect": exp})
    return out


def idem_keys():
    rows = []
    for user, tpl, a, b in [("user_1", "tpl_solo", "a" * 64, None), ("u-2_X", "tpl_duo", "b" * 64, "c" * 64), ("u-2_X", "tpl_duo", "c" * 64, "b" * 64), ("user_1", "tpl_solo", "0" * 64, None)]:
        if b is None:
            key = hashlib.sha256(("%s|%s|%s" % (user, tpl, a)).encode()).hexdigest()      # worker/service.py, one person
        else:
            key = hashlib.sha256(("%s|%s|%s|%s" % (user, tpl, a, b)).encode()).hexdigest()  # worker/service.py, two people (both hashes in order)
        rows.append({"user": user, "template": tpl, "sha": a, "sha2": b, "key": key})
    return rows


def views():
    base = {"id": "a" * 24, "template_id": "tpl", "progress": 0, "created_at": 1796130000.25, "finished_at": None, "error_code": None}
    rows = [
        dict(base, state="queued"),
        dict(base, state="processing", progress=40),
        dict(base, state="completed", progress=100, finished_at=1796130052.9),
    ] + [dict(base, state="failed", progress=30, finished_at=1796130020.1, error_code=c.value) for c in Code] + [
        dict(base, state="failed", error_code="NOT_A_REAL_CODE", finished_at=1.5), dict(base, state="failed", error_code=None, finished_at=1.5)]
    return [{"row": r, "view": public_view(r)} for r in rows]


def build():
    L = Limits()
    return {
        "errors": {c.value: [errors.user_message(c), errors.is_retryable(c), errors.category(c)] for c in Code},
        "limits": {"max_image_bytes": L.max_image_bytes, "min_side_px": L.min_side_px, "max_side_px": L.max_side_px, "max_active_per_user": L.max_active_per_user},
        "validation": vectors(),
        "idem_keys": idem_keys(),
        "views": views(),
    }


def render():
    return json.dumps(build(), indent=1, sort_keys=True) + "\n"


if __name__ == "__main__":
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render())
    d = build()
    print("wrote %s: %d error codes, %d validation vectors, %d idempotency keys, %d views" % (OUT, len(d["errors"]), len(d["validation"]), len(d["idem_keys"]), len(d["views"])))
