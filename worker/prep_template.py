"""Template preparation tool (CPU, run once per template on the PC, not per job): bakes the AI label into a template for Option B.
One H.264 encode of the template (like the earlier cuts: libx264 CRF 12, preset slow), the label scaled to width_fraction of the frame width and placed
bottom-right with a margin of margin_fraction of the width. It prints the label region (x, y, w, h) that goes into the template registry, the new file's
SHA-256 and the frame counts. It never overwrites an existing file and never touches the input.
usage: py -3.12 -I worker/prep_template.py bake --input T.mp4 --output T_labelled.mp4 --label-png worker/assets/ai_label.png [--width-fraction 0.35] [--margin-fraction 0.03]"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import subprocess
import sys
from typing import Tuple


def png_size(path: str) -> Tuple[int, int]:
    with open(path, "rb") as fh:
        head = fh.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        raise ValueError("not a PNG file")
    return struct.unpack(">II", head[16:24])


def plan_label(width: int, height: int, png_w: int, png_h: int, fraction: float = 0.35, margin_fraction: float = 0.03) -> Tuple[int, int, int, int]:
    """(x, y, w, h) of the label in the frame: bottom-right, label width = fraction of the frame width (rounded to even), inside the frame."""
    w = max(96, int(round(width * fraction / 2.0)) * 2)          # never smaller than 96 px: below that the text is not legible
    if w > 0.6 * width:
        raise ValueError("frame too small for a legible label (%d px wide)" % width)
    h = int(round(w * png_h / png_w / 2.0)) * 2
    m = int(round(width * margin_fraction))
    x, y = width - w - m, height - h - m
    if x < 0 or y < 0 or h < 8:
        raise ValueError("label does not fit in a %dx%d frame" % (width, height))
    return x, y, w, h


def probe(path: str) -> Tuple[int, int, int]:
    r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries", "stream=width,height,nb_read_frames", "-of", "csv=p=0", path],
                       capture_output=True, text=True)
    w, h, n = r.stdout.strip().split("\n")[0].split(",")[:3]
    return int(w), int(h), int(n)


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def bake(src: str, dst: str, label_png: str, fraction: float, margin_fraction: float) -> dict:
    if os.path.exists(dst):
        raise FileExistsError("refusing to overwrite " + dst)
    w, h, n = probe(src)
    x, y, lw, lh = plan_label(w, h, *png_size(label_png), fraction, margin_fraction)
    graph = "[1:v]scale=%d:%d:flags=lanczos[l];[0:v][l]overlay=%d:%d:format=auto[v]" % (lw, lh, x, y)
    cmd = ["ffmpeg", "-v", "error", "-i", src, "-i", label_png, "-filter_complex", graph, "-map", "[v]", "-map", "0:a?", "-c:v", "libx264", "-crf", "12", "-preset", "slow",
           "-pix_fmt", "yuv420p", "-c:a", "copy", dst]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not os.path.isfile(dst):
        raise RuntimeError("ffmpeg failed: " + r.stderr[-300:])
    w2, h2, n2 = probe(dst)
    if (w2, h2, n2) != (w, h, n):
        raise RuntimeError("output differs from input: %s vs %s" % ((w2, h2, n2), (w, h, n)))
    return {"input": os.path.basename(src), "output": os.path.basename(dst), "width": w, "height": h, "frames": n, "label_region": [x, y, lw, lh], "sha256": sha256(dst)}


def main(argv) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); sp = ap.add_subparsers(dest="cmd", required=True)
    b = sp.add_parser("bake"); b.add_argument("--input", required=True); b.add_argument("--output", required=True); b.add_argument("--label-png", required=True)
    b.add_argument("--width-fraction", type=float, default=0.35); b.add_argument("--margin-fraction", type=float, default=0.03)
    a = ap.parse_args(argv)
    print(json.dumps(bake(a.input, a.output, a.label_png, a.width_fraction, a.margin_fraction), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
