"""Face-crop contact sheet for visual comparison (docs/DIAG_EXPERIMENT_PLAN.md). CPU only, uses ffmpeg; the videos are only READ.
Rows = videos, columns = frame numbers; every cell is the same square crop around the template's tracked face box (from a face-map JSON).
usage: py -3.12 -I scripts/diag_sheet.py OUT.png MAP.json FRAMES(comma list) SIZE_PX PAD(float, e.g. 1.5) label=video.mp4 [label=video.mp4 ...]
Refuses to overwrite OUT. Frame numbers are 0-based. Rows keep the order given on the command line (the label is not drawn: drawtext is not
available in every ffmpeg build, so name the rows in your notes)."""
import json, os, subprocess, sys, tempfile


def main(argv):
    if len(argv) < 7:
        print(__doc__); return 2
    out, mp, frames, size, pad = argv[0], argv[1], [int(x) for x in argv[2].split(",")], int(argv[3]), float(argv[4])
    items = [a.split("=", 1) for a in argv[5:]]
    if os.path.exists(out):
        print("REFUSING: exists", out); return 2
    bb = {int(k): v for k, v in json.load(open(mp))["bbox"].items()}
    keys = sorted(bb)

    def box(n, W=1080, H=1920):
        k = max([x for x in keys if x <= n] or [keys[0]])
        x1, y1, x2, y2 = bb[k]
        s = min(int(max(x2 - x1, y2 - y1) * pad), W, H); cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
        return s, min(max(cx - s // 2, 0), W - s), min(max(cy - s // 2, 0), H - s)

    tmp = tempfile.mkdtemp(prefix="sheet_"); rows = []
    for lab, path in items:
        cells = []
        for n in frames:
            s, x, y = box(n)
            p = os.path.join(tmp, "%s_%d.png" % (lab, n))
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", path, "-vf", "select=eq(n\\,%d),crop=%d:%d:%d:%d,scale=%d:%d:flags=lanczos" % (n, s, s, x, y, size, size),
                            "-frames:v", "1", p], check=True)
            cells.append(p)
        r = os.path.join(tmp, "row_%s.png" % lab)
        cmd = ["ffmpeg", "-v", "error", "-y"]
        for c in cells: cmd += ["-i", c]
        subprocess.run(cmd + ["-filter_complex", "hstack=inputs=%d" % len(cells), r], check=True); rows.append(r)
    cmd = ["ffmpeg", "-v", "error", "-y"]
    for r in rows: cmd += ["-i", r]
    subprocess.run(cmd + ["-filter_complex", "vstack=inputs=%d" % len(rows), out], check=True)
    print("wrote", out); return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
