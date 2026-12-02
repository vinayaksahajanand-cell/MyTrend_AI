#!/usr/bin/env python
"""Casual & Trending evaluation: VIDEO-EDIT compatibility checker (CPU only; stdlib + ffmpeg/ffprobe).

Compares a swapped OUTPUT against its TEMPLATE and answers: did the edit survive? (The face-swap side is judged separately:
scripts/verify_swap.py v2, scripts/analyze_quality.py and human ratings.)

Hard checks (PASS/FAIL):
  VE1 cuts      cut frames detected in the output equal those detected in the template (scene detector, default threshold 0.15;
                same-location jump cuts score only about 0.2, so the usual 0.3-0.4 would miss them)
  VE3 timing    same frame count, fps, duration (+-1 frame) and per-frame timestamps (+-1 ms)
  VE2o luma     brightness curve (mean luma per frame) correlation template/output >= 0.995 (flash and zoom timing preserved)
  VE4o overlay  (needs --truth) the caption-bar rectangle is unchanged (<= 0.5% changed pixels); the sticker rectangle that
                overlaps the face edge is reported for information only (a face swap may legitimately repaint part of it)
  VE5 audio     stream present; duration within 40 ms of the video and of the template; loudness within 1 LU; clicks (2.5 kHz marks
                at every cut, see ct_make_template.py) shifted by at most 20 ms and landing within 1 frame of a video cut;
                waveform correlation >= 0.98 after alignment. FAIL = FaceFusion's audio path is not safe: use an FFmpeg mux instead.
Informational: with --truth the template itself is validated (constructed cuts found by the detector, clicks at the cuts).
Writes nothing unless --csv is given (a NEW file; refuses to overwrite). Exit code 0 = all hard checks PASS, 1 = a FAIL, 2 = error.

usage: py -3.12 -I scripts/ct_edit_check.py <template.mp4> <output.mp4> [--truth notes/ct_eval/ct3_ground_truth.json]
                                         [--cut-threshold 0.15] [--csv out.csv] [--label name]
"""
import argparse, array, csv, json, math, os, re, shutil, subprocess, sys, tempfile

FRAME_TOL_MS = 1.0
LOUDNESS_TOL_LU = 1.0
AUDIO_DUR_TOL_S = 0.040
CLICK_SHIFT_TOL_S = 0.020
WAVE_CORR_MIN = 0.98
LUMA_CORR_MIN = 0.995
BAR_CHANGED_MAX = 0.005
SR = 16000


def run(cmd, cwd=None, text=True):
    return subprocess.run(cmd, capture_output=True, text=text, cwd=cwd)


def probe(path):
    r = run(["ffprobe", "-v", "error", "-count_frames", "-show_entries",
             "stream=index,codec_type,codec_name,width,height,r_frame_rate,nb_read_frames,duration,start_time,sample_rate,channels:format=duration",
             "-of", "json", path])
    if r.returncode:
        raise RuntimeError("ffprobe failed: " + r.stderr.strip()[:200])
    j = json.loads(r.stdout); v = a = None
    for s in j["streams"]:
        if s["codec_type"] == "video" and v is None: v = s
        if s["codec_type"] == "audio" and a is None: a = s
    if v is None:
        raise RuntimeError("no video stream in " + path)
    num, den = v["r_frame_rate"].split("/")
    out = {"w": int(v["width"]), "h": int(v["height"]), "fps": float(num) / float(den), "frames": int(v["nb_read_frames"]),
           "vdur": float(v.get("duration") or j["format"]["duration"]), "vstart": float(v.get("start_time") or 0), "audio": None}
    if a is not None:
        out["audio"] = {"codec": a["codec_name"], "sr": int(a["sample_rate"]), "ch": int(a["channels"]),
                        "dur": float(a.get("duration") or j["format"]["duration"]), "start": float(a.get("start_time") or 0)}
    return out


def pts_list(path):
    r = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=pts_time", "-of", "csv=p=0", path])
    return [float(x.split(",")[0]) for x in r.stdout.split() if x.strip()]


def cut_frames(path, fps, thr):
    r = run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-vf", "select='gt(scene\\,%s)',showinfo" % thr, "-an", "-f", "null", "-"])
    return sorted({int(round(float(m) * fps)) for m in re.findall(r"pts_time:([0-9.]+)", r.stderr)})


def per_frame(path, vf):
    """Run vf (ending before signalstats) and return the YAVG of every frame, in order."""
    tmp = tempfile.mkdtemp()
    try:
        r = run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", os.path.abspath(path), "-vf",
                 vf + ",signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=m.txt", "-an", "-f", "null", "-"], cwd=tmp)
        if r.returncode:
            raise RuntimeError(r.stderr[-300:])
        return [float(m) for m in re.findall(r"YAVG=([0-9.]+)", open(os.path.join(tmp, "m.txt")).read())]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def rect_changed(template, output, rect, frames):
    """Mean share (0-1) of pixels inside rect that differ by > 12 luma levels between template and output, over the frame range."""
    x, y, w, h = rect
    tmp = tempfile.mkdtemp()
    try:
        vf = ("[0:v][1:v]blend=all_mode=difference,crop=%d:%d:%d:%d,extractplanes=y,lut=y='if(gt(val\\,12)\\,255\\,0)',"
              "signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=m.txt" % (w, h, x, y))
        r = run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", os.path.abspath(output), "-i", os.path.abspath(template),
                 "-filter_complex", vf, "-an", "-f", "null", "-"], cwd=tmp)
        if r.returncode:
            raise RuntimeError(r.stderr[-300:])
        vals = [float(m) / 255.0 for m in re.findall(r"YAVG=([0-9.]+)", open(os.path.join(tmp, "m.txt")).read())]
        sel = vals[frames[0]:frames[1] + 1]
        return sum(sel) / len(sel) if sel else float("nan")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def pearson(a, b):
    n = min(len(a), len(b))
    if n < 3: return float("nan")
    a, b = a[:n], b[:n]
    ma, mb = sum(a) / n, sum(b) / n
    sab = sum((x - ma) * (y - mb) for x, y in zip(a, b)); saa = sum((x - ma) ** 2 for x in a); sbb = sum((y - mb) ** 2 for y in b)
    return sab / math.sqrt(saa * sbb) if saa > 0 and sbb > 0 else float("nan")


def pcm(path):
    r = run(["ffmpeg", "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"], text=False)
    s = array.array("h"); s.frombytes(r.stdout[: len(r.stdout) // 2 * 2])
    return s


def clicks(samples, hz=2500, win=128, hop=32):
    """Start times (s) of 2.5 kHz click marks: Goertzel energy per window, clusters of windows above 25% of the maximum."""
    k = round(win * hz / SR); w = 2 * math.pi * k / win; coeff = 2 * math.cos(w)
    g = []
    for i in range(0, len(samples) - win, hop):
        s1 = s2 = 0.0
        for x in samples[i:i + win]:
            s0 = x + coeff * s1 - s2; s2 = s1; s1 = s0
        g.append(s1 * s1 + s2 * s2 - coeff * s1 * s2)
    if not g or max(g) <= 0: return []
    thr = 0.25 * max(g); out, cur = [], []
    for i, v in enumerate(g):
        if v > thr: cur.append(i)
        elif cur: out.append(cur); cur = []
    if cur: out.append(cur)
    res = []
    for c in out:
        centre = (sum(c) / len(c)) * hop + win / 2
        res.append(centre / SR - 0.012)            # centre of a 24 ms click -> start of the click
    merged = []
    for t in res:
        if not merged or t - merged[-1] > 0.1: merged.append(t)
    return merged


def loudness(path):
    r = run(["ffmpeg", "-nostats", "-hide_banner", "-i", path, "-filter_complex", "ebur128", "-vn", "-f", "null", "-"])
    m = re.search(r"Summary:.*?I:\s+(-?[0-9.]+) LUFS", r.stderr, re.S)
    return float(m.group(1)) if m else float("nan")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("template"); ap.add_argument("output")
    ap.add_argument("--truth"); ap.add_argument("--cut-threshold", type=float, default=0.15)
    ap.add_argument("--csv"); ap.add_argument("--label", default="")
    a = ap.parse_args()
    if a.csv and os.path.exists(a.csv):
        print("REFUSING: %s already exists" % a.csv); sys.exit(2)
    try:
        T, O = probe(a.template), probe(a.output)
        truth = json.load(open(a.truth)) if a.truth else None
        res = []        # (id, check, status, detail)
        add = lambda i, c, ok, d: res.append((i, c, "PASS" if ok else "FAIL", d))
        info = []

        # ---- VE3 timing
        pt, po = pts_list(a.template), pts_list(a.output)
        maxd = max((abs(x - y) for x, y in zip(pt, po)), default=0.0) * 1000
        timing_ok = (T["frames"] == O["frames"] and abs(T["fps"] - O["fps"]) < 1e-3 and abs(T["vdur"] - O["vdur"]) <= 1.0 / T["fps"]
                     and len(pt) == len(po) and maxd <= FRAME_TOL_MS and (T["w"], T["h"]) == (O["w"], O["h"]))
        add("VE3", "timing", timing_ok, "frames %d/%d, fps %.3f/%.3f, duration %.3f/%.3f s, size %dx%d/%dx%d, max timestamp diff %.2f ms"
            % (T["frames"], O["frames"], T["fps"], O["fps"], T["vdur"], O["vdur"], T["w"], T["h"], O["w"], O["h"], maxd))

        # ---- VE1 cuts
        ct, co = cut_frames(a.template, T["fps"], a.cut_threshold), cut_frames(a.output, O["fps"], a.cut_threshold)
        add("VE1", "cuts", ct == co, "template %s | output %s" % (ct, co))

        # ---- VE2o brightness curve
        lt, lo = per_frame(a.template, "null"), per_frame(a.output, "null")
        r_l = pearson(lt, lo)
        add("VE2o", "brightness curve", r_l == r_l and r_l >= LUMA_CORR_MIN and len(lt) == len(lo), "correlation %.5f over %d/%d frames (min %.3f)" % (r_l, len(lt), len(lo), LUMA_CORR_MIN))

        # ---- VE4o overlays
        if truth and truth.get("overlays"):
            bar = truth["overlays"]["caption_bar"]; st = truth["overlays"]["sticker"]
            if (T["w"], T["h"]) == (O["w"], O["h"]) and T["frames"] == O["frames"]:
                cb = rect_changed(a.template, a.output, bar["rect_xywh"], bar["frames"])
                add("VE4o", "caption bar unchanged", cb <= BAR_CHANGED_MAX, "%.3f%% of pixels changed in frames %d-%d (max %.1f%%)" % (100 * cb, bar["frames"][0], bar["frames"][1], 100 * BAR_CHANGED_MAX))
                info.append("sticker over the face edge: %.1f%% of its pixels changed in frames %d-%d (information only)" % (100 * rect_changed(a.template, a.output, st["rect_xywh"], st["frames"]), st["frames"][0], st["frames"][1]))
            else:
                add("VE4o", "caption bar unchanged", False, "cannot compare: frame count or size differs")

        # ---- VE5 audio
        TA, OA = T["audio"], O["audio"]
        if OA is None:
            add("VE5", "audio stream present", False, "the output has NO audio stream (template has %s)" % ("one" if TA else "none either"))
        elif TA is None:
            add("VE5", "audio stream present", True, "output has audio, template has none (nothing to compare)")
        else:
            add("VE5", "audio stream present", True, "%s %d Hz %d ch (template: %s %d Hz %d ch)" % (OA["codec"], OA["sr"], OA["ch"], TA["codec"], TA["sr"], TA["ch"]))
            d1, d2 = abs(OA["dur"] - O["vdur"]), abs(OA["dur"] - TA["dur"])
            add("VE5", "audio duration", d1 <= AUDIO_DUR_TOL_S and d2 <= AUDIO_DUR_TOL_S, "audio %.3f s | output video %.3f s | template audio %.3f s (tolerance %.0f ms)" % (OA["dur"], O["vdur"], TA["dur"], 1000 * AUDIO_DUR_TOL_S))
            lt_, lo_ = loudness(a.template), loudness(a.output)
            add("VE5", "loudness", lt_ == lt_ and lo_ == lo_ and abs(lt_ - lo_) <= LOUDNESS_TOL_LU, "template %.1f LUFS | output %.1f LUFS (tolerance %.1f LU)" % (lt_, lo_, LOUDNESS_TOL_LU))
            st_, so_ = pcm(a.template), pcm(a.output)
            ck_t, ck_o = clicks(st_), clicks(so_)
            if ck_t and len(ck_t) == len(ck_o):
                shifts = sorted(o - t for t, o in zip(ck_t, ck_o)); med = shifts[len(shifts) // 2]
                add("VE5", "audio timing (click marks)", abs(med) <= CLICK_SHIFT_TOL_S and max(abs(s - med) for s in shifts) <= CLICK_SHIFT_TOL_S,
                    "%d clicks; median shift %+.1f ms; spread %.1f ms (tolerance %.0f ms)" % (len(ck_t), 1000 * med, 1000 * (max(shifts) - min(shifts)), 1000 * CLICK_SHIFT_TOL_S))
                lag = int(round(med * SR))
                x = st_[:len(st_) - max(lag, 0)] if lag >= 0 else st_[-lag:]
                y = so_[lag:] if lag >= 0 else so_[:len(so_) + lag]
                r_w = pearson(list(x), list(y))
                add("VE5", "waveform match", r_w == r_w and r_w >= WAVE_CORR_MIN, "correlation %.4f after aligning %+.1f ms (min %.2f)" % (r_w, 1000 * med, WAVE_CORR_MIN))
                fr = 1.0 / O["fps"]; cuts_t = [c / O["fps"] for c in co]
                if cuts_t:     # single-shot templates have no cuts: their audio offset is already covered by the click shift above
                    far = [round(1000 * min(abs(c - k) for k in cuts_t), 1) for c in ck_o]
                    add("VE5", "audio/video sync (clicks vs output cuts)", max(far) <= 1000 * fr + 1, "largest click-to-nearest-cut distance %s ms (tolerance one frame = %.0f ms; a flash transition can move a detected cut by one frame)" % (max(far), 1000 * fr))
                else:
                    info.append("no video cuts: click-vs-cut sync not applicable (audio offset is covered by the click shift check)")
            elif ck_t:
                add("VE5", "audio timing (click marks)", False, "template has %d clicks but the output has %d" % (len(ck_t), len(ck_o)))
            else:
                info.append("the template has no click marks: audio timing and waveform checks skipped (use ct3 for them)")

        # ---- template self-check against the construction (information)
        if truth and truth.get("cut_frames"):
            miss = [c for c in truth["cut_frames"] if not any(abs(c - d) <= 1 for d in ct)]
            info.append("template self-check: constructed cuts %s %s by the detector (+-1 frame)" % (truth["cut_frames"], "all found" if not miss else "NOT found: %s" % miss))
    except Exception as e:  # noqa
        print("ERROR: %s" % e); sys.exit(2)

    print("label=%s template=%s output=%s" % (a.label, os.path.basename(a.template), os.path.basename(a.output)))
    for i, c, s, d in res:
        print("  %-5s %-40s %s  %s" % (i, c, s, d))
    for t in info:
        print("  info  " + t)
    ok = all(s == "PASS" for _, _, s, _ in res)
    print("EDIT COMPATIBILITY (objective part): %s" % ("PASS" if ok else "FAIL"))
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f); w.writerow(["label", "id", "check", "status", "detail"])
            for i, c, s, d in res: w.writerow([a.label, i, c, s, d])
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
