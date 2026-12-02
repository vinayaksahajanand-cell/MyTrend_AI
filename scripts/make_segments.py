#!/usr/bin/env python
"""Cut short test segments from the Session 5 templates (CPU, ffmpeg) plus matching sliced face maps.
Why: Session 6 experiments only need the frames that show the issue under test (a few seconds), which keeps GPU time small.
Segments are frame-exact (trim by frame index), 30 fps, silent, H.264 CRF 12 (visually lossless; the pod re-encodes anyway).
Never overwrites existing files. Originals untouched.
usage: py -3.12 -I scripts/make_segments.py
"""
import json, os, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEGMENTS = [  # (template stem, first frame, end frame exclusive, short id, why)
    ("male02_1080", 150, 230, "m1", "hand across the mouth (about frames 165-205) + head tilt"),
    ("male02_1080", 40, 120, "m2", "frontal and close-up faces: glasses test with selfie28"),
    ("female02_1080", 30, 95, "f1", "side profile at the start, then frontal; veil and jewellery; expression leakage"),
]
for stem, a, b, sid, why in SEGMENTS:
    name = "%s_seg%03d-%03d" % (stem.split("_")[0], a, b)
    out_v = os.path.join(ROOT, "templates", name + "_1080.mp4")
    out_m = os.path.join(ROOT, "notes", "face_maps", name + "_1080.json")
    if os.path.exists(out_v) or os.path.exists(out_m):
        print("SKIP (exists):", name); continue
    src = os.path.join(ROOT, "templates", stem + ".mp4")
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-n", "-i", src, "-vf",
                        "trim=start_frame=%d:end_frame=%d,setpts=PTS-STARTPTS" % (a, b), "-an", "-r", "30",
                        "-c:v", "libx264", "-crf", "12", "-preset", "slow", "-pix_fmt", "yuv420p", out_v],
                       capture_output=True, text=True)
    if r.returncode:
        print("ffmpeg failed", r.stderr[-300:]); sys.exit(1)
    fm = json.load(open(os.path.join(ROOT, "notes", "face_maps", stem + ".json")))
    ff = [f - a for f in fm["face_frames"] if a <= f < b]
    bb = {str(int(k) - a): v for k, v in fm["bbox"].items() if a <= int(k) < b}
    json.dump({"template": name + "_1080.mp4", "frames": b - a, "face_frames": ff, "bbox": bb,
               "source": "sliced from " + stem + ".json frames %d-%d" % (a, b - 1), "why": why}, open(out_m, "w"))
    n = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                        "stream=nb_read_frames,width,height", "-of", "csv=p=0", out_v], capture_output=True, text=True).stdout.strip()
    print("%s: %s (w,h,frames) | face frames %d of %d | %s" % (name, n, len(ff), b - a, why))
