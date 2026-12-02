#!/usr/bin/env python
"""Session 6 baseline-vs-variant comparison (CPU only, ffmpeg only). Evidence for YOUR judgement; no ratings are invented.

Pairs: E1 (occlusion mask) vs its baseline on male02 seg 150-230 with selfie2 and selfie28; E3 (pixel boost 512) vs its
baseline on female02 seg 030-095 with selfie6 and selfie17. For each pair it computes
  - timing from the Pod's metrics (cold first render flagged: its timing is not comparable);
  - objective proxies vs the template, same definitions as scripts/analyze_quality.py: face sharpness ratio, face flicker
    ratio, and control-region ratios (should stay near 1.0);
  - how much the variant differs from the baseline inside the face area, per frame (to find where the change happens);
  - review sheets in notes/session6_review/: compare_<variant>_s<n>.jpg (columns: template | baseline | variant) and
    blind_<variant>_s<n>.jpg (columns: template | X | Y, with X/Y shuffled per pair; the key is stored in the
    KEY_open_after_rating/ sub-folder: rate first, open the key afterwards).
Rows on the sheets are chosen in three declared ways, to avoid cherry-picking: 6 evenly spaced face frames ("even"),
the frames of the Session 5 weak spot for E1 ("hand": male02 segment frames 15, 25, 35, 45) and the 3 frames where the
variant differs most from the baseline ("max-diff").
Auto-checks printed at the end are only the objective part of the success measures; ratings and the blind A/B are yours.
Never overwrites: existing sheets and CSV are skipped / refused.

usage: py -3.12 -I scripts/session6_compare.py [--out-dir out/session6] [--logs-dir notes/session6_logs]
       [--review-dir notes/session6_review] [--csv results_session6_compare.csv] [--verify-csv results_session6_verify.csv]
"""
import argparse, csv, hashlib, json, math, os, random, re, shutil, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analyze_quality as aq

ROOT = aq.ROOT
MALE, FEMALE = "male02_seg150-230_1080", "female02_seg030-095_1080"
PAIRS = [("2", "E1", MALE), ("28", "E1", MALE), ("6", "E3", FEMALE), ("17", "E3", FEMALE)]
HAND = {MALE: [15, 25, 35, 45]}        # segment frames = original frames 165-205 (hand across the mouth)
TILE, WIN = 420, 640


def sh(cmd, cwd=None):
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
    if r.returncode:
        raise RuntimeError(r.stderr[-300:])


def parse_yavg(path):
    out, cur = {}, None
    for line in open(path):
        m = re.match(r"frame:(\d+)", line)
        if m: cur = int(m.group(1)); continue
        m = re.search(r"YAVG=([0-9.]+)", line)
        if m and cur is not None: out[cur] = float(m.group(1))
    return out


def pair_diff(base, var, crop, tmp):
    """Mean absolute luma difference (0-255) between baseline and variant inside the face crop, per frame."""
    cw, ch, cx, cy = crop
    c = "crop=%d:%d:%d:%d,format=gray" % (cw, ch, cx, cy)
    vf = "[0:v]%s[a];[1:v]%s[b];[a][b]blend=all_mode=difference,signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=pd.txt" % (c, c)
    sh(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", os.path.abspath(base), "-i", os.path.abspath(var),
        "-filter_complex", vf, "-an", "-f", "null", "-"], cwd=tmp)
    return parse_yavg(os.path.join(tmp, "pd.txt"))


def crop_xy(box, fw=1080, fh=1920):
    cx, cy = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
    return min(max(0, cx - WIN // 2), fw - WIN), min(max(0, cy - WIN // 2), fh - WIN)


def row_image(inputs, frame, x, y, dest):
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    fc, lab = [], ""
    for i, p in enumerate(inputs):
        args += ["-i", os.path.abspath(p)]
        fc.append("[%d:v]select=eq(n\\,%d),crop=%d:%d:%d:%d,scale=%d:%d:flags=lanczos[t%d]" % (i, frame, WIN, WIN, x, y, TILE, TILE, i))
        lab += "[t%d]" % i
    fc.append("%shstack=%d" % (lab, len(inputs)))
    sh(args + ["-filter_complex", ";".join(fc), "-frames:v", "1", dest])


def stack_rows(rows, dest):
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    for r in rows: cmd += ["-i", r]
    sh(cmd + ["-filter_complex", "".join("[%d:v]" % i for i in range(len(rows))) + "vstack=%d" % len(rows), "-frames:v", "1", dest])


def choose_frames(face, seg, diff):
    ff = sorted(face); fs = set(ff)
    even = sorted(set(ff[int(round(q * (len(ff) - 1)))] for q in (0.05, 0.22, 0.4, 0.58, 0.76, 0.95)))
    hand = [f for f in HAND.get(seg, []) if f in fs and f not in even]
    top = [f for f, _ in sorted(((f, diff.get(f, 0.0)) for f in ff), key=lambda t: -t[1]) if f not in even and f not in hand][:3]
    return [(f, "even") for f in even] + [(f, "hand") for f in hand] + [(f, "max-diff") for f in top]


def read_metrics(logs_dir):
    p = os.path.join(logs_dir, "metrics_s6_ALL.csv")
    if not os.path.exists(p): return {}, None
    rows = list(csv.DictReader(open(p, encoding="utf-8")))
    first = min(rows, key=lambda r: r["start_utc"]) if rows else None
    return {(r["variant"], r["selfie"], re.sub(r"\.mp4$", "", r["segment"])): r for r in rows}, first


def num(x):
    try: return float(x)
    except (TypeError, ValueError): return float("nan")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", default=os.path.join(ROOT, "out", "session6"))
    ap.add_argument("--logs-dir", default=os.path.join(ROOT, "notes", "session6_logs"))
    ap.add_argument("--review-dir", default=os.path.join(ROOT, "notes", "session6_review"))
    ap.add_argument("--csv", default=os.path.join(ROOT, "results_session6_compare.csv"))
    ap.add_argument("--verify-csv", default=os.path.join(ROOT, "results_session6_verify.csv"))
    a = ap.parse_args()
    if os.path.exists(a.csv):
        print("REFUSING: %s already exists (rename it to redo)" % a.csv); sys.exit(2)
    metrics, first = read_metrics(a.logs_dir)
    verify = {}
    if os.path.exists(a.verify_csv):
        for r in csv.DictReader(open(a.verify_csv, encoding="utf-8")):
            verify[(r["variant"], r["selfie"], r["segment"])] = r["checker_v2"]
    key_dir = os.path.join(a.review_dir, "KEY_open_after_rating")
    os.makedirs(key_dir, exist_ok=True)
    key_rows, note_lines, rows, tcache = [], ["Session 6 review sheets. Frame numbers are segment frames at 30 fps.\n"], [], {}
    tmp = tempfile.mkdtemp()
    try:
        for sel, var, seg in PAIRS:
            base = os.path.join(a.out_dir, "s%s_B_%s.mp4" % (sel, seg))
            vid = os.path.join(a.out_dir, "s%s_%s_%s.mp4" % (sel, var, seg))
            if not (os.path.exists(base) and os.path.exists(vid)):
                print("SKIP pair selfie%s %s: baseline or variant file missing" % (sel, var)); continue
            tmpl = os.path.join(ROOT, "templates", seg + ".mp4")
            fmap = json.load(open(os.path.join(ROOT, "notes", "face_maps", seg + ".json")))
            face = fmap["face_frames"]; fs = set(face)
            pairs_ = [f for f in face if (f - 1) in fs]
            crop = aq.face_crop(seg, 1080, 1920)
            body = (int(1080 * 0.5) // 2 * 2, int(1920 * 0.12) // 2 * 2, int(1080 * 0.25) // 2 * 2, int(1920 * 0.80) // 2 * 2)
            if seg not in tcache: tcache[seg] = aq.measure(tmpl, crop, body, tmp)
            t = tcache[seg]
            bm, vm = aq.measure(base, crop, body, tmp), aq.measure(vid, crop, body, tmp)
            ratio = lambda m, k, fr: aq.mean(m[k], fr) / aq.mean(t[k], fr)
            diff = pair_diff(base, vid, crop, tmp)
            dvals = [diff[f] for f in face if f in diff]
            mb, mv = metrics.get(("B", "selfie" + sel, seg)), metrics.get((var, "selfie" + sel, seg))
            cold = bool(first and ((mb and mb["start_utc"] == first["start_utc"]) or (mv and mv["start_utc"] == first["start_utc"])))
            pb, pv = (num(mb["seconds_processing_logged"]) if mb else float("nan")), (num(mv["seconds_processing_logged"]) if mv else float("nan"))
            tb, tv = (num(mb["seconds_total"]) if mb else float("nan")), (num(mv["seconds_total"]) if mv else float("nan"))
            rec = {"pair": "selfie%s_%s_vs_B_%s" % (sel, var, seg), "variant": var, "selfie": sel, "segment": seg,
                   "proc_s_baseline": pb, "proc_s_variant": pv,
                   "proc_delta_pct": (pv - pb) / pb * 100 if pb == pb and pv == pv and pb else float("nan"),
                   "total_s_baseline": tb, "total_s_variant": tv,
                   "cold_first_render_involved": cold,
                   "sharp_face_ratio_baseline": ratio(bm, "sharp_face", face), "sharp_face_ratio_variant": ratio(vm, "sharp_face", face),
                   "flicker_face_ratio_baseline": ratio(bm, "flick_face", pairs_), "flicker_face_ratio_variant": ratio(vm, "flick_face", pairs_),
                   "sharp_body_control_baseline": ratio(bm, "sharp_body", face), "sharp_body_control_variant": ratio(vm, "sharp_body", face),
                   "face_area_diff_mean_luma": sum(dvals) / len(dvals) if dvals else float("nan"),
                   "face_area_diff_max_luma": max(dvals) if dvals else float("nan"),
                   "checker_v2_baseline": verify.get(("B", sel, seg), "NOT_CHECKED"), "checker_v2_variant": verify.get((var, sel, seg), "NOT_CHECKED")}
            rows.append(rec)
            # ---- sheets (never overwrite)
            fr_list = choose_frames(face, seg, diff)
            comp = os.path.join(a.review_dir, "compare_%s_s%s.jpg" % (var, sel))
            blind = os.path.join(a.review_dir, "blind_%s_s%s.jpg" % (var, sel))
            rnd = random.Random(int(hashlib.sha256(("s6|%s|%s|%s" % (sel, var, seg)).encode()).hexdigest()[:8], 16))
            swap = rnd.random() < 0.5
            if os.path.exists(comp) or os.path.exists(blind):
                print("SKIP sheets (exist): selfie%s %s" % (sel, var))
            else:
                r1, r2 = [], []
                for f, _why in fr_list:
                    x, y = crop_xy(fmap["bbox"][str(f)])
                    d1, d2 = os.path.join(tmp, "c_%s_%s_%d.jpg" % (sel, var, f)), os.path.join(tmp, "b_%s_%s_%d.jpg" % (sel, var, f))
                    row_image([tmpl, base, vid], f, x, y, d1); r1.append(d1)
                    row_image([tmpl, vid, base] if swap else [tmpl, base, vid], f, x, y, d2); r2.append(d2)
                stack_rows(r1, comp); stack_rows(r2, blind)
                key_rows.append({"sheet": os.path.basename(blind), "X": "variant %s" % var if swap else "baseline B",
                                 "Y": "baseline B" if swap else "variant %s" % var})
                note_lines.append("compare_%s_s%s.jpg  columns: template | baseline B | variant %s\n" % (var, sel, var))
                note_lines.append("blind_%s_s%s.jpg    columns: template | X | Y   (which is the baseline: see KEY_open_after_rating after you rate)\n" % (var, sel))
                note_lines.append("   rows: " + ", ".join("frame %d (%s)" % (f, w) for f, w in fr_list) + "\n")
            print("selfie%s %s: sharp B/V %.3f/%.3f  flicker B/V %.3f/%.3f  proc_s B/V %.1f/%.1f%s"
                  % (sel, var, rec["sharp_face_ratio_baseline"], rec["sharp_face_ratio_variant"], rec["flicker_face_ratio_baseline"],
                     rec["flicker_face_ratio_variant"], pb, pv, "  (cold first render involved)" if cold else ""))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if not rows:
        print("no complete pair found; nothing written"); sys.exit(1)
    with open(a.csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys())); w.writeheader()
        for r in rows: w.writerow({k: ("%.4f" % v if isinstance(v, float) else v) for k, v in r.items()})
    if key_rows:
        kp = os.path.join(key_dir, "blind_key.csv")
        new = not os.path.exists(kp)
        with open(kp, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["sheet", "X", "Y"])
            if new: w.writeheader()
            w.writerows(key_rows)
        with open(os.path.join(a.review_dir, "frames_session6.txt"), "a", encoding="utf-8") as f:
            f.writelines(note_lines)
    print("\nOBJECTIVE AUTO-CHECKS (only part of the success measures; ratings and the blind A/B are yours):")
    for r in rows:
        if r["variant"] == "E1":
            if r["cold_first_render_involved"]:
                tm = "n/a (cold first render involved; use the other E1 pair)"
            else:
                tm = "%s (%.1f%%, limit 20%%)" % ("PASS" if r["proc_delta_pct"] < 20 else "FAIL", r["proc_delta_pct"])
            print("  E1 selfie%-3s run time rise: %s | checker v2 variant: %s" % (r["selfie"], tm, r["checker_v2_variant"]))
        else:
            sh_ok = r["sharp_face_ratio_variant"] <= 1.15
            fl_ok = r["flicker_face_ratio_variant"] <= r["flicker_face_ratio_baseline"] + 0.02
            print("  E3 selfie%-3s sharpness %.3f (<=1.15: %s) | flicker %.3f vs baseline %.3f (<= baseline+0.02: %s) | checker v2: %s"
                  % (r["selfie"], r["sharp_face_ratio_variant"], "PASS" if sh_ok else "FAIL", r["flicker_face_ratio_variant"],
                     r["flicker_face_ratio_baseline"], "PASS" if fl_ok else "FAIL", r["checker_v2_variant"]))
    print("\nWrote %s and sheets in %s" % (a.csv, a.review_dir))


if __name__ == "__main__":
    main()
