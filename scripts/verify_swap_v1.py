#!/usr/bin/env python
"""Local, CPU-only check that a face swap really happened in every part of a video.

Why: FaceFusion fails silently (Session 4: only 10 of 300 frames were swapped and the log said nothing).

Method (stdlib + ffmpeg only, no face images are written):
  1. Structural checks: output has same width/height/fps/frame count/duration as the template.
  2. Per-frame "changed fraction": ffmpeg takes |output - template| per pixel, marks pixels that differ by more
     than DIFF_THRESHOLD (ignores normal re-encode noise), and reports the share of changed pixels per frame.
     A swapped face changes a blob of pixels; an unswapped frame changes almost none.
  3. Frames with changed fraction below MIN_CHANGED are "unswapped". Reports the share of unswapped frames, the
     longest run, and per-second coverage.

usage: py -3.12 -I scripts/verify_swap.py <template.mp4> <output.mp4> [--csv out.csv] [--label name]
exit code: 0 = PASS, 1 = FAIL (structure wrong, too many unswapped frames, or long unswapped run), 2 = error
Thresholds are provisional; they were calibrated on Session 3/4 outputs (see docs/SESSION5.md).
"""
import argparse, csv, json, os, re, shutil, subprocess, sys, tempfile

# Calibrated 2026-11-27 on known cases (docs/SESSION5.md): re-encode-only control max 0.022% changed pixels,
# known-good swaps min 0.053-0.069%, Session 4 failed run 290/300 frames below 0.05%.
DIFF_THRESHOLD = 12      # 0-255 luma difference that counts as "pixel changed"
MIN_CHANGED = 0.0004     # frame counts as swapped if >= 0.04% of pixels changed
MAX_UNSWAPPED_SHARE = 0.05   # FAIL if more than 5% of frames look unswapped
MAX_UNSWAPPED_RUN = 15       # FAIL if a run of unswapped frames lasts more than 0.5 s at 30 fps


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
                        "-show_entries", "stream=width,height,r_frame_rate,nb_read_frames:format=duration",
                        "-of", "json", path], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("ffprobe failed on %s: %s" % (path, r.stderr.strip()[:200]))
    j = json.loads(r.stdout)
    s = j["streams"][0]
    num, den = s["r_frame_rate"].split("/")
    return {"w": int(s["width"]), "h": int(s["height"]), "fps": float(num) / float(den),
            "frames": int(s["nb_read_frames"]), "dur": float(j["format"]["duration"])}


def changed_fractions(template, output, w, h, thr=None):
    thr = DIFF_THRESHOLD if thr is None else thr
    """Return list of per-frame changed-pixel fractions (0..1)."""
    # The metadata file gets a bare relative name inside a temp dir (cwd), so the ffmpeg filter parser
    # never sees a Windows drive-letter colon.
    tmpdir = tempfile.mkdtemp()
    try:
        vf = ("[0:v][1:v]blend=all_mode=difference,extractplanes=y,"
              "lut=y='if(gt(val\\,%d)\\,255\\,0)',"
              "signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=meta.txt" % thr)
        r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error",
                            "-i", os.path.abspath(output), "-i", os.path.abspath(template),
                            "-filter_complex", vf, "-an", "-f", "null", "-"],
                           capture_output=True, text=True, cwd=tmpdir)
        if r.returncode != 0:
            raise RuntimeError("ffmpeg failed: %s" % r.stderr.strip()[:300])
        vals = []
        with open(os.path.join(tmpdir, "meta.txt")) as f:
            for line in f:
                m = re.search(r"YAVG=([0-9.]+)", line)
                if m:
                    vals.append(float(m.group(1)) / 255.0)
        return vals
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("template"); ap.add_argument("output")
    ap.add_argument("--csv", help="write per-frame values to this CSV")
    ap.add_argument("--label", default="")
    a = ap.parse_args()
    try:
        t, o = probe(a.template), probe(a.output)
        problems = []
        for k in ("w", "h", "frames"):
            if t[k] != o[k]:
                problems.append("%s differs: template %s vs output %s" % (k, t[k], o[k]))
        if abs(t["fps"] - o["fps"]) > 0.01:
            problems.append("fps differs: %.3f vs %.3f" % (t["fps"], o["fps"]))
        if abs(t["dur"] - o["dur"]) > 0.1:
            problems.append("duration differs: %.2f vs %.2f" % (t["dur"], o["dur"]))
        vals = changed_fractions(a.template, a.output, t["w"], t["h"])
    except Exception as e:  # noqa
        print("ERROR: %s" % e); sys.exit(2)

    n = len(vals)
    if n != o["frames"]:
        problems.append("measured %d frames but output has %d" % (n, o["frames"]))
    swapped = [v >= MIN_CHANGED for v in vals]
    unswapped = n - sum(swapped)
    run = best = 0; best_at = 0
    for i, s in enumerate(swapped):
        run = 0 if s else run + 1
        if run > best:
            best, best_at = run, i - run + 1
    fps = o["fps"] or 30.0
    per_sec = []
    for sec in range(int(n // fps) + (1 if n % fps else 0)):
        seg = swapped[int(sec * fps): int((sec + 1) * fps)]
        per_sec.append("%d%%" % round(100.0 * sum(seg) / max(1, len(seg))))
    share = unswapped / n if n else 1.0
    status = "PASS"
    if problems or share > MAX_UNSWAPPED_SHARE or best > MAX_UNSWAPPED_RUN:
        status = "FAIL"
    mean_changed = sum(vals) / n if n else 0.0

    print("label=%s status=%s frames=%d unswapped=%d (%.1f%%) longest_unswapped_run=%d (starts frame %d) "
          "mean_changed=%.4f%%" % (a.label, status, n, unswapped, 100 * share, best, best_at, 100 * mean_changed))
    print("swapped-frame coverage per second: " + " ".join(per_sec))
    for p in problems:
        print("PROBLEM: " + p)
    if a.csv:
        with open(a.csv, "w", newline="") as f:
            w = csv.writer(f); w.writerow(["frame", "changed_fraction", "swapped"])
            for i, v in enumerate(vals):
                w.writerow([i, "%.6f" % v, int(swapped[i])])
    sys.exit(0 if status == "PASS" else 1)


if __name__ == "__main__":
    main()
