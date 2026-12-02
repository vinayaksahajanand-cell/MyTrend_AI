"""Generates the original Mytrend_AI "AI GENERATED" label as ai_label.svg and ai_label.png from the SAME geometry, so they cannot disagree and no SVG
renderer is needed. Original artwork: a dark rounded plate with a 5x7 pixel-letter wordmark (line 1 white "AI GENERATED", line 2 teal "MYTREND AI").
usage: py -3.12 -I worker/assets/make_label.py [--out-dir worker/assets] [--force]   (refuses to overwrite existing files without --force)
Standard library only (zlib/struct write the PNG)."""
from __future__ import annotations

import argparse
import os
import struct
import sys
import zlib
from typing import List, Tuple

GLYPHS = {
    "A": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "I": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "#####"],
    "G": [".###.", "#...#", "#....", "#.###", "#...#", "#...#", ".###."],
    "E": ["#####", "#....", "#....", "####.", "#....", "#....", "#####"],
    "N": ["#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"],
    "R": ["####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"],
    "T": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."],
    "D": ["####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."],
    "M": ["#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"],
    "Y": ["#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."],
}
LINES = [("AI GENERATED", (255, 255, 255)), ("MYTREND AI", (79, 209, 197))]
PAD, GAP, RADIUS = 4, 3, 3          # in cells
CELL = 8                            # master pixels per cell
PLATE = (15, 15, 20, 184)           # RGBA (about 72% opaque)

Rect = Tuple[int, int, int, int, Tuple[int, int, int]]   # x, y, w, h (cells), colour


def layout() -> Tuple[int, int, List[Rect]]:
    widths = [len(t) * 6 - 1 for t, _ in LINES]
    cols = max(widths) + 2 * PAD
    rows = PAD * 2 + 7 * len(LINES) + GAP * (len(LINES) - 1)
    rects: List[Rect] = []
    y0 = PAD
    for text, colour in LINES:
        x0 = PAD
        for ch in text:
            if ch != " ":
                for r, row in enumerate(GLYPHS[ch]):
                    c = 0
                    while c < 5:
                        if row[c] == "#":
                            start = c
                            while c < 5 and row[c] == "#":
                                c += 1
                            rects.append((x0 + start, y0 + r, c - start, 1, colour))
                        else:
                            c += 1
            x0 += 6
        y0 += 7 + GAP
    return cols, rows, rects


def svg_text() -> str:
    cols, rows, rects = layout()
    w, h = cols * CELL, rows * CELL
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" role="img" aria-label="AI Generated, Mytrend AI">' % (w, h, w, h),
           '  <title>AI Generated - Mytrend_AI</title>',
           '  <rect width="%d" height="%d" rx="%d" ry="%d" fill="rgb(%d,%d,%d)" fill-opacity="%.2f"/>' % (w, h, RADIUS * CELL, RADIUS * CELL, PLATE[0], PLATE[1], PLATE[2], PLATE[3] / 255)]
    for colour in sorted({c for *_, c in rects}):
        out.append('  <g fill="rgb(%d,%d,%d)">' % colour)
        for x, y, rw, rh, c in rects:
            if c == colour:
                out.append('    <rect x="%d" y="%d" width="%d" height="%d"/>' % (x * CELL, y * CELL, rw * CELL, rh * CELL))
        out.append("  </g>")
    out.append("</svg>")
    return "\n".join(out) + "\n"


def png_bytes() -> bytes:
    cols, rows, rects = layout()
    w, h = cols * CELL, rows * CELL
    rad = RADIUS * CELL
    buf = [[(0, 0, 0, 0)] * w for _ in range(h)]
    ss = 4
    for y in range(h):
        for x in range(w):
            inside = 0
            if rad <= x < w - rad or rad <= y < h - rad:
                inside = ss * ss
            else:                                    # corner: 4x4 supersampling against the quarter circle
                cx = rad if x < rad else w - rad; cy = rad if y < rad else h - rad
                for i in range(ss):
                    for j in range(ss):
                        px, py = x + (i + 0.5) / ss, y + (j + 0.5) / ss
                        if (px - cx) ** 2 + (py - cy) ** 2 <= rad * rad:
                            inside += 1
            if inside:
                buf[y][x] = (PLATE[0], PLATE[1], PLATE[2], round(PLATE[3] * inside / (ss * ss)))
    for x0, y0, rw, rh, colour in rects:
        for y in range(y0 * CELL, (y0 + rh) * CELL):
            for x in range(x0 * CELL, (x0 + rw) * CELL):
                buf[y][x] = (colour[0], colour[1], colour[2], 255)
    raw = b"".join(b"\x00" + b"".join(bytes(p) for p in row) for row in buf)
    def chunk(t: bytes, d: bytes) -> bytes:
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def main(argv) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out-dir", default=os.path.dirname(os.path.abspath(__file__))); ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    targets = {"ai_label.svg": svg_text().encode("utf-8"), "ai_label.png": png_bytes()}
    for name in targets:
        p = os.path.join(a.out_dir, name)
        if os.path.exists(p) and not a.force:
            print("REFUSING to overwrite", p, "(use --force)"); return 2
    os.makedirs(a.out_dir, exist_ok=True)
    for name, data in targets.items():
        with open(os.path.join(a.out_dir, name), "wb") as fh:
            fh.write(data)
        print("wrote", os.path.join(a.out_dir, name), len(data), "bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
