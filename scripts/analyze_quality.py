#!/usr/bin/env python
"""CPU-only objective quality proxies for swapped videos (ffmpeg only). Evidence for review, NOT a quality rating.

For each output vs its template, over frames where the template has a detectable face (face map):
  sharp_face   mean Sobel edge energy inside the face-area crop (output / template ratio; <1 = smoother than the template)
  sharp_body   same for a face-free control region (bottom of frame): ~1.0 means the encode itself did not change sharpness
  flicker_face mean absolute frame-to-frame luma change inside the face-area crop (output / template ratio; >1 = extra flicker)
  flicker_body same for the control region (should stay near 1.0)
  face_change  mean share of face-crop pixels the swap changed (identity of the change, not quality)
Ratios compare against the same template frames, so template motion/blur cancels out. Identity similarity to the selfie
cannot be measured here (no face-recognition model locally); that stays a human judgement.
usage: py -3.12 -I scripts/analyze_quality.py <out_csv>
"""
import csv, json, os, re, shutil, subprocess, sys, tempfile, glob
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_delivery import face_crop   # same fixed face-area crop used for the delivery metrics

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def per_frame(video, vf, tmp, name):
    """Run an ffmpeg filter chain ending in signalstats and return {frame: YAVG}."""
    fn = name + ".txt"
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", os.path.abspath(video), "-vf",
                        vf + ",signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=" + fn, "-an", "-f", "null", "-"],
                       capture_output=True, text=True, cwd=tmp)
    if r.returncode:
        raise RuntimeError(r.stderr[-300:])
    out = {}; cur = None
    for line in open(os.path.join(tmp, fn)):
        m = re.match(r"frame:(\d+)", line)
        if m: cur = int(m.group(1)); continue
        m = re.search(r"YAVG=([0-9.]+)", line)
        if m and cur is not None: out[cur] = float(m.group(1))
    return out


def measure(video, crop, body, tmp):
    cw, ch, cx, cy = crop; bw, bh, bx, by = body
    cf = "crop=%d:%d:%d:%d" % (cw, ch, cx, cy); cb = "crop=%d:%d:%d:%d" % (bw, bh, bx, by)
    return {
        "sharp_face": per_frame(video, cf + ",format=gray,sobel=planes=1", tmp, "sf"),
        "sharp_body": per_frame(video, cb + ",format=gray,sobel=planes=1", tmp, "sb"),
        "flick_face": per_frame(video, cf + ",format=gray,split[a][b];[b]tpad=start=1,select=1[bb];[a][bb]blend=all_mode=difference", tmp, "ff"),
        "flick_body": per_frame(video, cb + ",format=gray,split[a][b];[b]tpad=start=1,select=1[bb];[a][bb]blend=all_mode=difference", tmp, "fb"),
    }


def mean(d, frames):
    v = [d[f] for f in frames if f in d]
    return sum(v) / len(v) if v else float("nan")


def main():
    out_csv = sys.argv[1]
    if os.path.exists(out_csv):
        print("REFUSING: exists", out_csv); sys.exit(2)
    rows = []; cache = {}
    tmp = tempfile.mkdtemp()
    try:
        for p in sorted(glob.glob(os.path.join(ROOT, "out", "session5", "s*_B_*.mp4"))):
            base = os.path.basename(p)[:-4]
            m = re.match(r"s(\d+)_B_(.+)", base); selfie, stem = m.group(1), m.group(2)
            tier = 720 if stem.endswith("_720") else 1080
            w, h = (720, 1280) if tier == 720 else (1080, 1920)
            fmap = json.load(open(os.path.join(ROOT, "notes", "face_maps", re.sub(r"_720$", "_1080", stem) + ".json")))
            face = fmap["face_frames"]
            # face frames whose previous frame is also a face frame (for the flicker measure)
            face_pairs = [f for f in face if (f - 1) in set(face)]
            crop = face_crop(stem, w, h)
            body = (int(w * 0.5) // 2 * 2, int(h * 0.12) // 2 * 2, int(w * 0.25) // 2 * 2, int(h * 0.80) // 2 * 2)
            if stem not in cache:
                cache[stem] = measure(os.path.join(ROOT, "templates", stem + ".mp4"), crop, body, tmp)
            t = cache[stem]
            o = measure(p, crop, body, tmp)
            face_set = set(face)
            r = lambda k, fr: mean(o[k], fr) / mean(t[k], fr)
            rows.append([base, "%.3f" % r("sharp_face", face), "%.3f" % r("sharp_body", face), "%.3f" % r("flick_face", face_pairs),
                         "%.3f" % r("flick_body", face_pairs), len(face)])
            print(" | ".join(str(x) for x in rows[-1]), flush=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    with open(out_csv, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["video", "sharp_face_ratio_vs_template", "sharp_body_ratio_control", "flicker_face_ratio_vs_template",
                    "flicker_body_ratio_control", "face_frames_used"])
        w.writerows(rows)
    print("wrote", out_csv)


if __name__ == "__main__":
    main()
