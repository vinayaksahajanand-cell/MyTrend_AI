#!/usr/bin/env python
"""Build review sheets (CPU, ffmpeg only) so a human can rate the Session 5 outputs. Never overwrites existing files.

Per template (female02, male02) in notes/session5_review/:
  faces_<template>.jpg        rows = moments; columns = template | the 3 selfie outputs (1080p). Top row = the selfies.
  res_<template>.jpg          rows = moments; columns = template | 1080p output | 720p output (scaled up to 1080p size)
  overview_<video>.jpg        10 evenly spaced full frames of each of the 8 output videos
  frames_<template>.txt       which frame numbers / seconds each row is, and the column order
Face crops are centred on the detector box from notes/face_maps/ (fixed 640 px window at 1080p, shown at 420 px).
Moments = 6 evenly spaced frames among the frames where the template has a detectable face, plus any `extra` frames.
These sheets are evidence for YOUR rating. They contain no ratings.
usage: py -3.12 -I scripts/make_review_sheets.py
"""
import glob, json, os, re, shutil, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "notes", "session5_review")
os.makedirs(OUT, exist_ok=True)
TILE, WIN = 420, 640

SETS = {
    "female02": {"selfies": ["6", "17", "8"], "extra": []},
    "male02": {"selfies": ["2", "4", "28"], "extra": [190]},   # 190 = hand across the mouth (Session 5 weak spot)
}


def sh(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-300:])


def crop_xy(box, frame_w=1080, frame_h=1920):
    cx, cy = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
    x = min(max(0, cx - WIN // 2), frame_w - WIN); y = min(max(0, cy - WIN // 2), frame_h - WIN)
    return x, y


def pick_frames(fmap, extra):
    ff = fmap["face_frames"]
    base = [ff[int(round(q * (len(ff) - 1)))] for q in (0.05, 0.22, 0.4, 0.58, 0.76, 0.95)]
    out = sorted(set(base + [e for e in extra if e in set(ff)]))
    return out


def row(inputs, frame, x, y, scale_from, dest):
    """One image row: same frame/crop from each input. scale_from[i] = width of input i (to scale crop for 720p)."""
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    fc = []; lab = ""
    for i, (p, w) in enumerate(zip(inputs, scale_from)):
        args += ["-i", p]
        k = w / 1080.0
        # 720p inputs: crop the equivalent window, then scale to TILE like the others
        fc.append("[%d:v]select=eq(n\\,%d),crop=%d:%d:%d:%d,scale=%d:%d:flags=lanczos[t%d]"
                  % (i, frame, round(WIN * k), round(WIN * k), round(x * k), round(y * k), TILE, TILE, i))
        lab += "[t%d]" % i
    fc.append("%shstack=%d" % (lab, len(inputs)))
    sh(args + ["-filter_complex", ";".join(fc), "-frames:v", "1", dest])


def main():
    tmp = tempfile.mkdtemp()
    made = []
    try:
        for tname, cfg in SETS.items():
            fmap = json.load(open(os.path.join(ROOT, "notes", "face_maps", tname + "_1080.json")))
            frames = pick_frames(fmap, cfg["extra"])
            t1080 = os.path.join(ROOT, "templates", tname + "_1080.mp4")
            outs = [os.path.join(ROOT, "out", "session5", "s%s_B_%s_1080.mp4" % (s, tname)) for s in cfg["selfies"]]
            sheet1 = os.path.join(OUT, "faces_%s.jpg" % tname)
            sheet2 = os.path.join(OUT, "res_%s.jpg" % tname)
            note = os.path.join(OUT, "frames_%s.txt" % tname)
            if os.path.exists(sheet1) or os.path.exists(sheet2) or os.path.exists(note):
                print("SKIP (exists):", tname); continue
            # --- faces sheet
            rows = []
            hdr = os.path.join(tmp, "hdr_%s.jpg" % tname)
            args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=%dx%d" % (TILE, TILE)]
            fc = ["[0:v]format=yuv420p[b]"]; lab = "[b]"
            for i, s in enumerate(cfg["selfies"]):
                args += ["-i", os.path.join(ROOT, "selfies", "selfie%s.jpg" % s)]
                fc.append("[%d:v]scale=%d:%d:force_original_aspect_ratio=decrease,pad=%d:%d:(ow-iw)/2:(oh-ih)/2:black[s%d]"
                          % (i + 1, TILE, TILE, TILE, TILE, i))
                lab += "[s%d]" % i
            fc.append("%shstack=%d" % (lab, 1 + len(cfg["selfies"])))
            sh(args + ["-filter_complex", ";".join(fc), "-frames:v", "1", hdr])
            rows.append(hdr)
            for fr in frames:
                x, y = crop_xy(fmap["bbox"][str(fr)])
                d = os.path.join(tmp, "f_%s_%d.jpg" % (tname, fr))
                row([t1080] + outs, fr, x, y, [1080] * 4, d); rows.append(d)
            cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
            for r_ in rows: cmd += ["-i", r_]
            sh(cmd + ["-filter_complex", "".join("[%d:v]" % i for i in range(len(rows))) + "vstack=%d" % len(rows), "-frames:v", "1", sheet1])
            # --- 720 vs 1080 sheet (selfie index 0 of each template has the 720 run: selfie6 / selfie2)
            s0 = cfg["selfies"][0]
            o1080 = os.path.join(ROOT, "out", "session5", "s%s_B_%s_1080.mp4" % (s0, tname))
            o720 = os.path.join(ROOT, "out", "session5", "s%s_B_%s_720.mp4" % (s0, tname))
            rows2 = []
            for fr in frames:
                x, y = crop_xy(fmap["bbox"][str(fr)])
                d = os.path.join(tmp, "r_%s_%d.jpg" % (tname, fr))
                row([t1080, o1080, o720], fr, x, y, [1080, 1080, 720], d); rows2.append(d)
            cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
            for r_ in rows2: cmd += ["-i", r_]
            sh(cmd + ["-filter_complex", "".join("[%d:v]" % i for i in range(len(rows2))) + "vstack=%d" % len(rows2), "-frames:v", "1", sheet2])
            with open(note, "w") as f:
                f.write("%s review sheets (frame numbers at 30 fps)\n" % tname)
                f.write("faces_%s.jpg columns: template | selfie%s output | selfie%s output | selfie%s output (all 1080p); top row = the 3 selfies in the same order\n" % ((tname,) + tuple(cfg["selfies"])))
                f.write("res_%s.jpg columns: template | 1080p output (selfie%s) | 720p output (selfie%s) shown at 1080p scale\n" % (tname, s0, s0))
                f.write("rows (top to bottom, after the selfie row on faces sheet): " + ", ".join("frame %d (%.2f s)" % (fr, fr / 30.0) for fr in frames) + "\n")
                if cfg["extra"]:
                    f.write("frame(s) %s were added on purpose (Session 5 weak spot: hand across the mouth)\n" % cfg["extra"])
            made += [sheet1, sheet2, note]
        # --- overviews of all 8 videos
        for p in sorted(glob.glob(os.path.join(ROOT, "out", "session5", "s*_B_*.mp4"))):
            name = os.path.basename(p)[:-4]
            dest = os.path.join(OUT, "overview_%s.jpg" % name)
            if os.path.exists(dest):
                continue
            sh(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", p, "-vf",
                "select='not(mod(n\\,30))',scale=180:-1,tile=10x1", "-frames:v", "1", dest])
            made.append(dest)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("wrote %d files into %s" % (len(made), OUT))


if __name__ == "__main__":
    main()
