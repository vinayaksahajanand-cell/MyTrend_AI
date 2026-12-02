#!/usr/bin/env python
"""Build a per-frame "template has a detectable face" map from a FaceFusion detection-only (face_debugger) video.

Why: a frame whose template has no detectable face cannot be swapped, so it must not count against a render.
How: the debugger video is the template plus red boxes/landmarks on every face FaceFusion detected. The pixels that
differ between the two videos are exactly those drawings; a frame with no drawings = no detected face. ffmpeg
(CPU, no extra packages) thresholds the difference, erodes isolated noise and reports the bounding box per frame.

usage: py -3.12 -I scripts/build_face_map.py <template.mp4> <DIAG_detect.mp4> <out.json>
Output JSON: {"template": ..., "frames": N, "face_frames": [..], "bbox": {"<frame>": [x1,y1,x2,y2]}}
The bbox covers the detector box plus landmark dots, so it is the approximate face area (for crops and metrics).
Refuses to overwrite an existing output file.
"""
import json, os, re, shutil, subprocess, sys, tempfile

DIFF_THRESHOLD = 30   # luma difference; debugger lines are saturated red, re-encode noise is far below this
MIN_BOX_PIXELS = 24   # ignore boxes smaller than this (pixels) as noise


def main():
    if len(sys.argv) != 4:
        print(__doc__); sys.exit(2)
    template, diag, out = [os.path.abspath(p) for p in sys.argv[1:]]
    if os.path.exists(out):
        print("REFUSING: %s exists" % out); sys.exit(2)
    tmp = tempfile.mkdtemp()
    try:
        vf = ("[0:v][1:v]blend=all_mode=difference,extractplanes=y,lut=y='gt(val\\,%d)*255',erosion,"
              "bbox=min_val=128,metadata=print:file=bb.txt" % DIFF_THRESHOLD)
        r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", diag, "-i", template,
                            "-filter_complex", vf, "-f", "null", "-"], capture_output=True, text=True, cwd=tmp)
        if r.returncode != 0:
            print("ffmpeg failed:", r.stderr[:300]); sys.exit(2)
        boxes = {}; cur = None; vals = {}
        for line in open(os.path.join(tmp, "bb.txt")):
            m = re.match(r"frame:(\d+)", line)
            if m:
                cur = int(m.group(1)); vals = {}; continue
            m = re.match(r"lavfi\.bbox\.(x1|x2|y1|y2)=(\d+)", line)
            if m and cur is not None:
                vals[m.group(1)] = int(m.group(2))
                if len(vals) == 4:
                    if (vals["x2"] - vals["x1"]) >= MIN_BOX_PIXELS and (vals["y2"] - vals["y1"]) >= MIN_BOX_PIXELS:
                        boxes[cur] = [vals["x1"], vals["y1"], vals["x2"], vals["y2"]]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    p = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
                        "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", template], capture_output=True, text=True)
    n = int(p.stdout.strip())
    face = sorted(boxes)
    json.dump({"template": os.path.basename(template), "frames": n, "face_frames": face,
               "bbox": {str(k): v for k, v in boxes.items()},
               "source": os.path.basename(diag), "diff_threshold": DIFF_THRESHOLD}, open(out, "w"))
    print("%s: %d frames, %d with a detected face, %d without" % (os.path.basename(template), n, len(face), n - len(face)))
    gaps = []; start = None
    for i in range(n):
        if i in boxes:
            if start is not None: gaps.append((start, i - 1)); start = None
        elif start is None:
            start = i
    if start is not None: gaps.append((start, n - 1))
    print("no-face ranges:", ", ".join("%d-%d" % g for g in gaps) or "none")


if __name__ == "__main__":
    main()
