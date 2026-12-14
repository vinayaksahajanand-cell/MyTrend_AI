#!/usr/bin/env python
"""Local, CPU-only check that a face swap really happened wherever the template has a face (v2, 2026-11-27).

Why: FaceFusion fails silently (Session 4: only 10 of 300 frames were swapped and the log said nothing).
v1 (kept as scripts/verify_swap_v1.py) counted every frame, so template frames with no detectable face
(dancer faces away, face hidden behind a hand) were wrongly reported as failed swaps. v2 fixes that.

Method (stdlib + ffmpeg only, no face images are written):
  1. Structural checks: output has same width/height/fps/frame count/duration as the template.
  2. Per-frame "changed fraction": ffmpeg takes |output - template| per pixel, marks pixels that differ by more
     than DIFF_THRESHOLD (ignores normal re-encode noise), and reports the share of changed pixels per frame.
  3. With --face-map (made by scripts/build_face_map.py from a detection-only run): only frames where the template
     has a detectable face count. A face frame whose changed fraction is below MIN_CHANGED is a FAILED frame.
     Frames with no template face are EXCLUDED from the success calculation (reported separately; a large change in
     such a frame is only a warning). Without --face-map v1 behaviour is used (all frames count) and a NOTE is printed.
  4. FAIL when: structure differs, more than MAX_UNSWAPPED_SHARE of the face frames are unchanged, or a run of
     MAX_UNSWAPPED_RUN consecutive face frames is unchanged (about 0.5 s at 30 fps). --max-unswapped-share and
     --max-unswapped-run replace those two limits for one run: the worker uses 15% and 48 frames, because without a face
     map a frame where a person turns their back or a face is hidden cannot be swapped and would otherwise fail a good render.

usage: py -3.12 -I scripts/verify_swap.py <template.mp4> <output.mp4> [--face-map map.json] [--csv out.csv] [--label name]
exit code: 0 = PASS, 1 = FAIL, 2 = error
What it can NOT see: a distorted or wrong-looking face (the Session 4 close-up case). That needs human review.
"""
import argparse, csv, json, os, re, shutil, subprocess, sys, tempfile

# Calibrated 2026-11-27 on known cases (docs/SESSION5.md): re-encode-only control max 0.022% changed pixels,
# known-good swaps min 0.053-0.069%, Session 4 failed run 290/300 frames below 0.05%.
DIFF_THRESHOLD = 12      # 0-255 luma difference that counts as "pixel changed"
MIN_CHANGED = 0.0004     # frame counts as swapped if >= 0.04% of pixels changed
MAX_UNSWAPPED_SHARE = 0.05   # FAIL if more than 5% of (face) frames look unswapped
MAX_UNSWAPPED_RUN = 15       # FAIL if a run of unswapped (face) frames lasts more than 0.5 s at 30 fps
MIN_FACE_COVERAGE = 0.30     # WARN when the template has a detectable face in fewer than 30% of frames


def probe(path, count_frames=True):
    """count_frames=True (the default, unchanged): ffprobe DECODES the whole stream and counts the frames.
    count_frames=False (--fast): only the container header is read (no decode) and the frame count is the header's nb_frames; if the header has none, it falls back
    to the counted probe. In fast mode the number of frames that REALLY decode in the output is checked by the comparison pass instead (see changed_fractions
    with shortest=True, and main)."""
    entries = "width,height,r_frame_rate,nb_read_frames" if count_frames else "width,height,r_frame_rate,nb_frames"
    cmd = ["ffprobe", "-v", "error"] + (["-count_frames"] if count_frames else []) + ["-select_streams", "v:0",
                                                                                      "-show_entries", "stream=%s:format=duration" % entries, "-of", "json", path]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("ffprobe failed on %s: %s" % (path, r.stderr.strip()[:200]))
    j = json.loads(r.stdout)
    s = j["streams"][0]
    if not count_frames and not str(s.get("nb_frames", "")).isdigit():
        return probe(path, True)                      # no frame count in the header: count by decoding, the old way
    num, den = s["r_frame_rate"].split("/")
    return {"w": int(s["width"]), "h": int(s["height"]), "fps": float(num) / float(den),
            "frames": int(s["nb_read_frames"] if count_frames else s["nb_frames"]), "dur": float(j["format"]["duration"])}


def changed_fractions(template, output, w, h, thr=None, shortest=False):
    """Return list of per-frame changed-pixel fractions (0..1). shortest=True ends the comparison with the shorter input instead of repeating its last frame, so the
    number of values is the number of frames that REALLY decoded in both files: a truncated output gives fewer values, never padded ones."""
    thr = DIFF_THRESHOLD if thr is None else thr
    # The metadata file gets a bare relative name inside a temp dir (cwd), so the ffmpeg filter parser
    # never sees a Windows drive-letter colon.
    tmpdir = tempfile.mkdtemp()
    try:
        # Both inputs are rebased to start at time 0 first: a clip whose video starts late (for example at 0.083 s, which many edited clips do) would otherwise be padded
        # with held frames by the graph and "measure" 2 frames more than the file really has.
        vf = ("[0:v]setpts=PTS-STARTPTS[o];[1:v]setpts=PTS-STARTPTS[t];[o][t]blend=all_mode=difference%s,extractplanes=y,"
              "lut=y='if(gt(val\\,%d)\\,255\\,0)',"
              "signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=meta.txt" % (":shortest=1" if shortest else "", thr))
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


def evaluate(vals, face_frames=None, fps=30.0, max_share=None, max_run=None):
    """Score per-frame changed fractions. face_frames = set of frame indexes with a detectable template face,
    or None (v1 behaviour: every frame counts). max_share / max_run override MAX_UNSWAPPED_SHARE / MAX_UNSWAPPED_RUN
    (None = the module defaults). Returns a dict."""
    max_share = MAX_UNSWAPPED_SHARE if max_share is None else max_share
    max_run = MAX_UNSWAPPED_RUN if max_run is None else max_run
    n = len(vals)
    if face_frames is None:
        counted = list(range(n))
    else:
        counted = [i for i in range(n) if i in face_frames]
    cset = set(counted)
    swapped = {i: vals[i] >= MIN_CHANGED for i in counted}
    unswapped = [i for i in counted if not swapped[i]]
    # longest run of consecutive counted frames that are unchanged
    run = best = best_at = 0
    for i in range(n):
        if i in cset and not swapped[i]:
            run += 1
            if run > best:
                best, best_at = run, i - run + 1
        else:
            run = 0
    excluded = [i for i in range(n) if i not in cset]
    excluded_changed = [i for i in excluded if vals[i] >= MIN_CHANGED]
    per_sec = []
    for sec in range(int(n // fps) + (1 if n % fps else 0)):
        seg = [i for i in range(int(sec * fps), min(n, int((sec + 1) * fps))) if i in cset]
        per_sec.append("n/a" if not seg else "%d%%" % round(100.0 * sum(1 for i in seg if swapped[i]) / len(seg)))
    share = len(unswapped) / len(counted) if counted else 1.0
    fail = share > max_share or best > max_run or not counted
    return {"frames": n, "counted": len(counted), "excluded_no_face": len(excluded) if face_frames is not None else 0,
            "unswapped_face_frames": len(unswapped), "unswapped_share": share, "longest_run": best,
            "longest_run_at": best_at, "excluded_but_changed": len(excluded_changed) if face_frames is not None else 0,
            "per_second": per_sec, "status": "FAIL" if fail else "PASS",
            "mean_changed": sum(vals) / n if n else 0.0, "swapped_flags": swapped}


def load_face_map(path):
    j = json.load(open(path))
    return set(j["face_frames"]), j


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("template"); ap.add_argument("output")
    ap.add_argument("--face-map", help="JSON from build_face_map.py (frames where the template has a detectable face)")
    ap.add_argument("--csv", help="write per-frame values to this CSV")
    ap.add_argument("--label", default="")
    ap.add_argument("--fast", action="store_true",
                    help="skip the two decoding frame-count probes: read frame counts from the container headers and take the REAL decoded frame count of the output "
                         "from the comparison pass (which then stops at the shorter input). Same verdicts, about half the CPU time. Default off.")
    ap.add_argument("--expect-frames", type=int, default=None,
                    help="the frame count the template must have (the worker passes its hash-verified registry value); a different header count is a PROBLEM")
    ap.add_argument("--allow-extra-frames", type=int, default=0,
                    help="accept an output that has up to this many frames MORE than the template (a re-encode of a 24 fps clip can add one or two). Fewer frames are never accepted. Default 0 = exact.")
    ap.add_argument("--frame-tolerance", type=int, default=0,
                    help="accept an output whose frame count differs from the template's by up to this many frames, MORE or FEWER (a re-encode or a two-pass render can add or drop a few), "
                         "and allow the same number of frames in the length check. The size (width and height) must still match exactly. Default 0 = exact.")
    ap.add_argument("--max-unswapped-share", type=float, default=None,
                    help="FAIL when more than this share (0 to 1) of the counted frames are unchanged. Default %s. Without a face map, a template whose people turn their back or hide "
                         "a face has frames that cannot be swapped, so the worker passes a looser value." % MAX_UNSWAPPED_SHARE)
    ap.add_argument("--max-unswapped-run", type=int, default=None,
                    help="FAIL when more than this many counted frames in a row are unchanged. Default %d." % MAX_UNSWAPPED_RUN)
    a = ap.parse_args()
    if a.max_unswapped_share is not None and not 0.0 <= a.max_unswapped_share <= 1.0:
        ap.error("--max-unswapped-share must be between 0 and 1")
    if a.max_unswapped_run is not None and a.max_unswapped_run < 0:
        ap.error("--max-unswapped-run must be 0 or more")
    max_share = MAX_UNSWAPPED_SHARE if a.max_unswapped_share is None else a.max_unswapped_share
    max_run = MAX_UNSWAPPED_RUN if a.max_unswapped_run is None else a.max_unswapped_run
    extra = max(0, a.allow_extra_frames)
    tol = max(0, a.frame_tolerance)
    more, fewer = max(extra, tol), tol                    # frames the output may have MORE / FEWER than the template
    try:
        t, o = probe(a.template, not a.fast), probe(a.output, not a.fast)
        problems = []
        if a.expect_frames is not None and abs(t["frames"] - a.expect_frames) > tol:
            problems.append("template has %d frames but %d were expected" % (t["frames"], a.expect_frames))
        for k in ("w", "h", "frames"):
            if t[k] != o[k] and not (k == "frames" and -fewer <= o[k] - t[k] <= more):
                problems.append("%s differs: template %s vs output %s" % (k, t[k], o[k]))
        if abs(t["fps"] - o["fps"]) > 0.01:
            problems.append("fps differs: %.3f vs %.3f" % (t["fps"], o["fps"]))
        if abs(t["dur"] - o["dur"]) > 0.1 + max(more, fewer) / (o["fps"] or t["fps"] or 30.0):      # the same few frames are allowed in the length
            problems.append("duration differs: %.2f vs %.2f" % (t["dur"], o["dur"]))
        face = None
        if a.face_map:
            face, fm = load_face_map(a.face_map)
            if fm["frames"] != t["frames"]:
                problems.append("face map has %d frames but template has %d" % (fm["frames"], t["frames"]))
        vals = changed_fractions(a.template, a.output, t["w"], t["h"], shortest=a.fast)
    except Exception as e:  # noqa
        print("ERROR: %s" % e); sys.exit(2)

    if len(vals) != o["frames"] and not (abs(o["frames"] - len(vals)) <= max(more, fewer) and len(vals) >= t["frames"] - fewer):
        problems.append("measured %d frames but output has %d" % (len(vals), o["frames"]))
    r = evaluate(vals, face, o["fps"] or 30.0, max_share, max_run)
    status = "FAIL" if (problems or r["status"] == "FAIL") else "PASS"
    mode = "face-map" if face is not None else "all-frames (no face map)"
    print("label=%s status=%s mode=%s frames=%d counted=%d excluded_no_face=%d unswapped_face_frames=%d (%.1f%%) "
          "longest_unswapped_run=%d (starts frame %d) mean_changed=%.4f%% limits=share<=%.1f%%,run<=%d"
          % (a.label, status, mode, r["frames"], r["counted"], r["excluded_no_face"], r["unswapped_face_frames"],
             100 * r["unswapped_share"], r["longest_run"], r["longest_run_at"], 100 * r["mean_changed"], 100 * max_share, max_run))
    print("swapped coverage per second (face frames only): " + " ".join(r["per_second"]))
    if face is None:
        print("NOTE: no --face-map given, so template frames without a face count as failures (v1 behaviour).")
    elif r["counted"] < MIN_FACE_COVERAGE * r["frames"]:
        print("WARN: the template has a detectable face in only %d of %d frames." % (r["counted"], r["frames"]))
    if r["excluded_but_changed"]:
        print("WARN: %d no-face frames changed noticeably (unexpected; look at them)." % r["excluded_but_changed"])
    for p in problems:
        print("PROBLEM: " + p)
    if a.csv:
        with open(a.csv, "w", newline="") as f:
            w = csv.writer(f); w.writerow(["frame", "changed_fraction", "template_has_face", "swapped"])
            for i, v in enumerate(vals):
                hf = "" if face is None else int(i in face)
                w.writerow([i, "%.6f" % v, hf, int(r["swapped_flags"].get(i, False)) if (face is None or i in face) else ""])
    sys.exit(0 if status == "PASS" else 1)


if __name__ == "__main__":
    main()
