"""Per-frame sharpness-matched enhancer blend (CPU only; ffmpeg + the project's face tracker; NO GPU, NO Pod, NO new render).
Finding it addresses (docs/DIAG2_EXPERIMENT_PLAN.md, notes/diag2_logs/SESSION_REPORT_diag2.md): the enhancer makes the face crisp even where the
template is soft or motion-blurred (frame 44), yet helps where the template is sharp (frame 30), so no single --face-enhancer-blend fits both.
Idea: take two EXISTING renders of the same template and source, PLAIN (swapper only) and ENHANCED (swapper + enhancer), and mix them frame by frame
so the face's sharpness follows the template's:   out(N) = (1 - w(N)) * PLAIN(N) + w(N) * ENHANCED(N).
w(N) is solved from the measured Sobel edge energy of the tracked face box:  w = clamp((k * S_template - S_plain) / (S_enhanced - S_plain), 0, 1),
then median(5) and mean(5) smoothed in time; frames where the two renders barely differ (no swap) take their neighbours' weight.
Edge energy is a proxy and rewards texture: the decision is made by looking at frames (diag_sheet.py), not by this number.
  py -3.12 -I scripts/adaptive_blend.py auto     --template T.mp4 --facemap M.json --plain P.mp4 --enhanced E.mp4 --out-dir NEWDIR [--target 1.0]
  py -3.12 -I scripts/adaptive_blend.py analyze  --template T --facemap M --plain P --enhanced E --out-csv a.csv
  py -3.12 -I scripts/adaptive_blend.py weights  --analysis a.csv --facemap M --out-csv w.csv [--target 1.0]
  py -3.12 -I scripts/adaptive_blend.py blend    --plain P --enhanced E --weights w.csv --out out.mp4
  py -3.12 -I scripts/adaptive_blend.py evaluate --template T --facemap M --plain P --enhanced E --blended B.mp4 --weights w.csv [--out-csv e.csv]
  py -3.12 -I scripts/adaptive_blend.py selftest
Never overwrites an existing output; the inputs are only read. Exit codes: 0 ok, 1 failed check, 2 refused (bad or mismatched input, existing output)."""
import argparse, csv, math, os, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import sharp_measure as sm   # per-frame face tracking and Sobel edge energy (the same code that produced every earlier measurement)


def clamp(v, lo=0.0, hi=1.0):
    return lo if v < lo else hi if v > hi else v


def median5(x):
    n = len(x); out = []
    for i in range(n):
        win = sorted(x[max(0, i - 2):min(n, i + 3)]); out.append(win[len(win) // 2])
    return out


def mean5(x):
    n = len(x); out = []
    for i in range(n):
        win = x[max(0, i - 2):min(n, i + 3)]; out.append(sum(win) / len(win))
    return out


def solve_weights(st, sp, se, face_set, k=1.0, eps_rel=0.03, default=0.5, smooth=True):
    """st, sp, se: per-frame template / plain / enhanced face edge energy (lists, same length). Returns w(N) in [0, 1] per frame."""
    n = len(st); w = [None] * n
    for i in range(n):
        if i not in face_set: continue
        d = se[i] - sp[i]
        if abs(d) < eps_rel * max(st[i], 1e-9): continue            # the renders barely differ here (nothing swapped or nothing enhanced): unknown
        w[i] = clamp((k * st[i] - sp[i]) / d)
    known = [i for i in range(n) if w[i] is not None]
    for i in range(n):                                               # unknown frames take the nearest known neighbour (previous first)
        if w[i] is None:
            prev = [j for j in known if j < i]; nxt = [j for j in known if j > i]
            w[i] = w[prev[-1]] if prev else (w[nxt[0]] if nxt else default)
    return mean5(median5(w)) if smooth else w


def mask_expr(w, fps=30.0, q=0.02):
    """ffmpeg geq expression giving the mask value 255*weight for the current frame. Weights are quantised to q and run-length grouped by frame index.
    The frame index is taken from the timestamp (floor(T*fps+0.5)), NOT from ffmpeg's N: in ffmpeg 9.1 N starts at 1 inside blend (found by the
    self-test), and that can differ between versions. The mask is a tiny 16x16 video that is scaled up and applied with maskedmerge, so this formula is
    evaluated 256 times per frame instead of once per pixel (the first version, a per-pixel blend expression, took over ten minutes on 1080p)."""
    runs = []
    for i, v in enumerate(w):
        qv = round(clamp(v) / q) * q
        if runs and abs(runs[-1][2] - qv) < 1e-9 and runs[-1][1] == i - 1: runs[-1][1] = i
        else: runs.append([i, i, qv])
    # a balanced decision tree over the runs (depth about log2(runs)); a long sum of terms made ffmpeg fail with "Cannot allocate memory" on real weights
    def tree(lo, hi):
        if hi - lo == 1: return "%.2f" % runs[lo][2]
        mid = (lo + hi) // 2
        return "if(lt(ld(1),%d),%s,%s)" % (runs[mid][0], tree(lo, mid), tree(mid, hi))
    return "st(1,floor(T*%.6f+0.5));255*%s" % (fps, tree(0, len(runs)))


def blend_graph(w, W, H, fps):
    """Plain is the base (alpha 0), enhanced the overlay (alpha 255): out = plain*(1-m/255) + enhanced*m/255 on every plane.
    Built with alphamerge + overlay because it is BIT-EXACT at weights 0 and 1 (checked frame by frame on real renders); ffmpeg's maskedmerge was
    not (it changed pixels by about one level even with a constant mask, which skewed the edge-energy measurements). The mask is a gray video so no
    colour-range conversion touches it."""
    e = mask_expr(w, fps)
    return ("color=c=black:s=16x16:r=%.6f,format=gray,geq=lum='%s',scale=%d:%d:flags=neighbor,format=gray[mk];"
            "[1:v]format=yuv420p[b0];[b0][mk]alphamerge[b];[0:v]format=yuv420p[a];[a][b]overlay=format=yuv420,format=yuv420p[v]") % (fps, e, W, H)


def read_csv_col(path, col):
    with open(path, newline="") as f:
        return [float(r[col]) for r in csv.DictReader(f)]


def n_frames(path):
    return sm.probe(path)["frames"]


def refuse(msg):
    print("REFUSED:", msg); return 2


REGIONS = ("face", "eye", "cheek")


def all_series(video, boxes, face_frames, tmp, tag):
    """Per-frame Sobel edge energy for the face, eye and cheek bands (one measurement pass; the same code as every earlier measurement)."""
    return sm.measure_video(video, boxes, face_frames, tmp, tag)["_series"]


def cmd_analyze(a):
    if os.path.exists(a.out_csv): return refuse("%s exists" % a.out_csv)
    counts = {p: n_frames(p) for p in (a.template, a.plain, a.enhanced)}
    if len(set(counts.values())) != 1: return refuse("frame counts differ: %s" % counts)
    _, boxes, ff = sm.load_map(a.facemap); n = counts[a.template]; tmp = tempfile.mkdtemp(prefix="ablend_")
    if a.region not in REGIONS: return refuse("--region must be one of %s" % (REGIONS,))
    S = {k: all_series(p, boxes, ff, tmp, k)[a.region] for k, p in (("template", a.template), ("plain", a.plain), ("enhanced", a.enhanced))}
    with open(a.out_csv, "w", newline="") as f:
        w = csv.writer(f); w.writerow(["frame", "template_edge", "plain_edge", "enhanced_edge", "template_has_face", "region"])
        for i in range(n): w.writerow([i, "%.4f" % S["template"].get(i, float("nan")), "%.4f" % S["plain"].get(i, float("nan")), "%.4f" % S["enhanced"].get(i, float("nan")), int(i in set(ff)), a.region])
    print("wrote", a.out_csv, "(%d frames)" % n); return 0


def cmd_weights(a):
    if os.path.exists(a.out_csv): return refuse("%s exists" % a.out_csv)
    st, sp, se = (read_csv_col(a.analysis, c) for c in ("template_edge", "plain_edge", "enhanced_edge"))
    _, _, ff = sm.load_map(a.facemap)
    if not (len(st) == len(sp) == len(se)): return refuse("analysis columns differ in length")
    if any(math.isnan(v) for v in st + sp + se): return refuse("the analysis has missing values")
    w = solve_weights(st, sp, se, set(ff), k=a.target)
    with open(a.out_csv, "w", newline="") as f:
        wr = csv.writer(f); wr.writerow(["frame", "weight_enhanced"])
        for i, v in enumerate(w): wr.writerow([i, "%.4f" % v])
    print("wrote %s: mean weight %.3f, min %.3f, max %.3f, max change between frames %.3f" % (a.out_csv, sum(w) / len(w), min(w), max(w), max(abs(w[i] - w[i - 1]) for i in range(1, len(w)))))
    return 0


def cmd_blend(a):
    if os.path.exists(a.out): return refuse("%s exists" % a.out)
    w = read_csv_col(a.weights, "weight_enhanced"); np_, ne = n_frames(a.plain), n_frames(a.enhanced)
    if not (np_ == ne == len(w)): return refuse("frame counts differ: plain %d, enhanced %d, weights %d" % (np_, ne, len(w)))
    if any(v < 0 or v > 1 or math.isnan(v) for v in w): return refuse("weights must be numbers in [0, 1]")
    tmp = tempfile.mkdtemp(prefix="ablend_"); script = os.path.join(tmp, "graph.txt")
    info = sm.probe(a.plain)
    with open(script, "w") as f:
        f.write(blend_graph(w, info["w"], info["h"], info["fps"]))
    base = ["-i", os.path.abspath(a.plain), "-i", os.path.abspath(a.enhanced)]
    tail = ["-map", "[v]", "-frames:v", str(len(w)), "-an", "-c:v", "libx264", "-crf", str(a.crf), "-preset", "medium", os.path.abspath(a.out)]
    try:
        sm.ffmpeg(base + ["-/filter_complex", script] + tail)               # ffmpeg 7 and newer
    except RuntimeError as e:
        if "Unrecognized option" not in str(e) and "Option not found" not in str(e): raise
        sm.ffmpeg(base + ["-filter_complex_script", script] + tail)         # older ffmpeg
    print("wrote", a.out); return 0


def cmd_evaluate(a):
    _, boxes, ff = sm.load_map(a.facemap); tmp = tempfile.mkdtemp(prefix="ablend_")
    S = {k: all_series(p, boxes, ff, tmp, k) for k, p in (("template", a.template), ("plain", a.plain), ("enhanced", a.enhanced), ("blended", a.blended))}
    rows = []
    for band in REGIONS:
        print("%s band: edge energy relative to the template (1.00 = same sharpness; a PROXY, look at frames)" % band)
        print("  %-10s %8s %14s %10s %10s" % ("render", "mean", "mean|ln ratio|", "ratio f30", "ratio f44"))
        tb = S["template"][band]; frames = [i for i in ff if i in tb and tb[i] > 0]
        for k in ("plain", "enhanced", "blended"):
            sb = S[k][band]; r = [sb[i] / tb[i] for i in frames if i in sb]
            m = sum(r) / len(r); dev = sum(abs(math.log(max(x, 1e-9))) for x in r) / len(r)
            f = lambda i: sb[i] / tb[i] if i in sb and tb.get(i) else float("nan")
            print("  %-10s %8.3f %14.3f %10.3f %10.3f" % (k, m, dev, f(30), f(44))); rows.append([band, k, m, dev, f(30), f(44)])
    if a.weights:
        w = read_csv_col(a.weights, "weight_enhanced"); print("weights: mean %.3f, min %.3f, max %.3f; frame 30 = %.2f, frame 44 = %.2f" % (sum(w) / len(w), min(w), max(w), w[30] if len(w) > 30 else float("nan"), w[44] if len(w) > 44 else float("nan")))
    if a.out_csv:
        if os.path.exists(a.out_csv): return refuse("%s exists" % a.out_csv)
        with open(a.out_csv, "w", newline="") as f:
            wr = csv.writer(f); wr.writerow(["band", "render", "mean_ratio", "mean_abs_ln_ratio", "ratio_frame30", "ratio_frame44"]); wr.writerows(rows)
    return 0

def cmd_auto(a):
    if os.path.exists(a.out_dir) and os.listdir(a.out_dir): return refuse("%s already has files" % a.out_dir)
    os.makedirs(a.out_dir, exist_ok=True)
    ns = argparse.Namespace
    p = lambda n: os.path.join(a.out_dir, n)
    for step in (lambda: cmd_analyze(ns(template=a.template, facemap=a.facemap, plain=a.plain, enhanced=a.enhanced, out_csv=p("analysis.csv"), region=a.region)),
                 lambda: cmd_weights(ns(analysis=p("analysis.csv"), facemap=a.facemap, out_csv=p("weights.csv"), target=a.target)),
                 lambda: cmd_blend(ns(plain=a.plain, enhanced=a.enhanced, weights=p("weights.csv"), out=p("blended.mp4"), crf=a.crf)),
                 lambda: cmd_evaluate(ns(template=a.template, facemap=a.facemap, plain=a.plain, enhanced=a.enhanced, blended=p("blended.mp4"), weights=p("weights.csv"), out_csv=p("evaluation.csv")))):
        rc = step()
        if rc: return rc
    return 0


# ------------------------------------------------------------------------------------------- self-test (synthetic videos only)
def _mk2(path, first, second, n=24, W=720, H=1280):
    """Dummy clip with a moving noise patch (like sharp_measure's): frames 0..n/2-1 use treatment `first`, the rest `second` (None, 'blur' or 'over')."""
    half = n // 2; tr = {None: "", "blur": ",gblur=sigma=2", "over": ",unsharp=lx=7:ly=7:la=2.0"}
    noise = "color=c=0x808080:s=100x120:r=30:d=%.3f,noise=alls=60:allf=u:all_seed=7" % (n / 30.0)
    patch = "%s,split[a][b];[a]trim=end_frame=%d%s,setpts=PTS-STARTPTS[a1];[b]trim=start_frame=%d%s,setpts=PTS-STARTPTS[b1];[a1][b1]concat" % (noise, half, tr[first], half, tr[second])
    sm.ffmpeg(["-f", "lavfi", "-i", "color=c=0x808080:s=%dx%d:r=30:d=%.3f" % (W, H, n / 30.0), "-f", "lavfi", "-i", patch,
               "-filter_complex", "[0][1]overlay=x='100+6*n':y='300'", "-frames:v", str(n), "-c:v", "libx264", "-crf", "6", "-pix_fmt", "yuv420p", path])


def selftest():
    res = []
    def check(name, ok, detail=""):
        res.append(bool(ok)); print("%s  %s%s" % ("PASS" if ok else "FAIL", name, "" if ok else "   (" + str(detail) + ")"))
    ff = set(range(24))
    # ---- pure weight maths
    st = [10.0] * 12 + [4.0] * 12; sp = [3.0] * 24; se = [15.0] * 24
    w = solve_weights(st, sp, se, ff, k=1.0, smooth=False)
    check("sharp template frames get a high weight and soft ones a low weight (raw)", min(w[:12]) > 0.5 and max(w[12:]) < 0.2, (w[0], w[-1]))
    check("weights stay inside [0, 1] even for impossible targets", all(0 <= v <= 1 for v in solve_weights([100.0] * 24, [3.0] * 24, [15.0] * 24, ff, smooth=False)) and all(0 <= v <= 1 for v in solve_weights([0.1] * 24, [3.0] * 24, [15.0] * 24, ff, smooth=False)))
    check("a template sharper than the enhanced render gets weight 1, a softer one than the plain render weight 0", solve_weights([100.0] * 24, sp, se, ff, smooth=False)[5] == 1.0 and solve_weights([0.1] * 24, sp, se, ff, smooth=False)[5] == 0.0)
    w2 = solve_weights(st, sp, [3.0] * 24, ff, smooth=False)
    check("frames where plain and enhanced are identical fall back (default 0.5 when nothing is known)", all(abs(v - 0.5) < 1e-9 for v in w2), w2[:3])
    w2b = solve_weights([10.0] * 24, sp, [v + 0.01 for v in sp], ff, smooth=False)
    check("frames where plain and enhanced differ by far less than 3% of the template energy are NOT solved (a tiny difference would give a wild weight)", all(abs(v - 0.5) < 1e-9 for v in w2b), w2b[:3])
    jumpy = [10.0, 4.0] * 12; raw = solve_weights(jumpy, sp, se, ff, smooth=False); smo = solve_weights(jumpy, sp, se, ff)
    check("the default output is smoothed in time (largest frame-to-frame change smaller than the raw weights')", max(abs(smo[i] - smo[i - 1]) for i in range(1, 24)) < max(abs(raw[i] - raw[i - 1]) for i in range(1, 24)) - 0.2)
    se2 = list(se); sp2 = list(sp)
    for i in (5, 6, 7): se2[i] = sp2[i]
    w3 = solve_weights([10.0] * 24, sp2, se2, ff, smooth=False)
    check("an unknown run of frames takes the previous known weight", abs(w3[6] - w3[4]) < 1e-9 and abs(w3[7] - w3[4]) < 1e-9)
    st4 = list(st); st4[3] = st4[4] = 99.0   # if these two frames were solved they would get weight 1; they have no template face, so they must copy frame 2
    w4 = solve_weights(st4, sp, se, ff - {3, 4}, smooth=False)
    check("frames without a template face are filled from their neighbour, not solved", abs(w4[3] - w4[2]) < 1e-9 and abs(w4[4] - w4[2]) < 1e-9 and w4[2] < 0.9, (w4[2], w4[3]))
    jump = [0.0] * 12 + [1.0] * 12; sm_ = mean5(median5(jump))
    check("a higher --target (more sharpness than the template) raises the weights, a lower one lowers them", solve_weights(st, sp, se, ff, k=1.5, smooth=False)[3] > solve_weights(st, sp, se, ff, k=1.0, smooth=False)[3] > solve_weights(st, sp, se, ff, k=0.7, smooth=False)[3])
    check("smoothing makes the largest frame-to-frame weight change smaller than the raw jump", max(abs(sm_[i] - sm_[i - 1]) for i in range(1, 24)) < 0.5, max(abs(sm_[i] - sm_[i - 1]) for i in range(1, 24)))
    check("the mask expression is a decision tree with one leaf per run of equal weight, and the graph uses alphamerge", mask_expr([0.0, 0.0, 0.5, 0.5, 1.0]).count("if(lt(") == 2 and mask_expr([0.0, 0.0]) == "st(1,floor(T*30.000000+0.5));255*0.00" and "alphamerge" in blend_graph([0.5], 64, 64, 30.0) and "maskedmerge" not in blend_graph([0.5], 64, 64, 30.0))
    # ---- blending plumbing: black plain, white enhanced, ramp of weights; luma must follow the weight
    tmp = tempfile.mkdtemp(prefix="ablend_selftest_")
    try:
        blk, wht = os.path.join(tmp, "blk.mp4"), os.path.join(tmp, "wht.mp4")
        for p, c in ((blk, "black"), (wht, "white")):
            sm.ffmpeg(["-f", "lavfi", "-i", "color=c=%s:s=64x64:r=30:d=0.4" % c, "-frames:v", "12", "-c:v", "libx264", "-crf", "0", "-pix_fmt", "yuv420p", p])
        wf = os.path.join(tmp, "w.csv"); ramp = [i / 11.0 for i in range(12)]
        with open(wf, "w", newline="") as f:
            wr = csv.writer(f); wr.writerow(["frame", "weight_enhanced"]); [wr.writerow([i, "%.4f" % v]) for i, v in enumerate(ramp)]
        out = os.path.join(tmp, "out.mp4"); ns = argparse.Namespace
        rc = cmd_blend(ns(plain=blk, enhanced=wht, weights=wf, out=out, crf=0))
        y = sm.series(out, "format=yuv420p", tmp, "ramp"); got = [y[i] for i in range(12)]; want = [16 + 219 * v for v in ramp]
        check("blend plumbing: output frame i has the luma of weight i (black Y16 to white Y235 ramp, every frame within 3 levels, so no off-by-one)", rc == 0 and max(abs(g - x) for g, x in zip(got, want)) < 3.0, [round(g) for g in got])
        # ---- exactness: all-0 weights must reproduce PLAIN and all-1 weights ENHANCED frame for frame (identical MD5s), on noisy video, not just flat colours
        n1, n2 = os.path.join(tmp, "noise1.mp4"), os.path.join(tmp, "noise2.mp4"); _mk2(n1, None, "blur", n=12); _mk2(n2, "over", "over", n=12)
        def md5s(p):
            r = subprocess.run(["ffmpeg", "-v", "error", "-i", p, "-f", "framemd5", "-"], capture_output=True, text=True)
            return [l.split(",")[-1].strip() for l in r.stdout.splitlines() if l and not l.startswith("#")]
        for val, ref, label in ((0.0, n1, "all-0 weights reproduce PLAIN exactly"), (1.0, n2, "all-1 weights reproduce ENHANCED exactly")):
            wz = os.path.join(tmp, "z%s.csv" % val)
            with open(wz, "w", newline="") as f:
                wr = csv.writer(f); wr.writerow(["frame", "weight_enhanced"]); [wr.writerow([i, val]) for i in range(12)]
            oz = os.path.join(tmp, "z%s.mp4" % val); cmd_blend(argparse.Namespace(plain=n1, enhanced=n2, weights=wz, out=oz, crf=0))
            check("blend exactness: %s (12 frames of noisy video, identical frame MD5s)" % label, md5s(oz) == md5s(ref) and len(md5s(oz)) == 12)
        # ---- regression: weights that differ on every one of 300 frames (a long sum-of-terms formula made ffmpeg fail with "Cannot allocate memory")
        b3, w3v = os.path.join(tmp, "b300.mp4"), os.path.join(tmp, "w300.mp4")
        for p, c in ((b3, "black"), (w3v, "white")):
            sm.ffmpeg(["-f", "lavfi", "-i", "color=c=%s:s=64x64:r=30:d=10.1" % c, "-frames:v", "300", "-c:v", "libx264", "-crf", "0", "-pix_fmt", "yuv420p", p])
        w300 = [((i * 7) % 51) / 50.0 for i in range(300)]   # 300 frames, a different weight on almost every frame (quantised to 0.02: 51 levels, no long runs)
        wf3 = os.path.join(tmp, "w300.csv")
        with open(wf3, "w", newline="") as f:
            wr = csv.writer(f); wr.writerow(["frame", "weight_enhanced"]); [wr.writerow([i, "%.4f" % v]) for i, v in enumerate(w300)]
        o3 = os.path.join(tmp, "o300.mp4"); rc3 = cmd_blend(ns(plain=b3, enhanced=w3v, weights=wf3, out=o3, crf=0))
        y3 = sm.series(o3, "format=yuv420p", tmp, "r300"); bad3 = [i for i in range(300) if abs(y3[i] - (16 + 219 * w300[i])) > 3.0]
        check("300 frames with a different weight nearly every frame: the graph is accepted and every frame's luma follows its weight", rc3 == 0 and not bad3, bad3[:5])
        check("an existing output is never overwritten (exit 2)", cmd_blend(ns(plain=blk, enhanced=wht, weights=wf, out=out, crf=0)) == 2)
        short = os.path.join(tmp, "short.mp4"); sm.ffmpeg(["-f", "lavfi", "-i", "color=c=white:s=64x64:r=30:d=0.3", "-frames:v", "9", "-c:v", "libx264", "-pix_fmt", "yuv420p", short])
        check("inputs with different frame counts are refused (exit 2)", cmd_blend(ns(plain=blk, enhanced=short, weights=wf, out=os.path.join(tmp, "o2.mp4"), crf=0)) == 2)
        bad = os.path.join(tmp, "bad.csv")
        with open(bad, "w") as f:
            f.write("frame,weight_enhanced\n0,1.5\n" + "".join("%d,0.5\n" % i for i in range(1, 12)))
        check("a weight outside [0, 1] is refused (exit 2)", cmd_blend(ns(plain=blk, enhanced=wht, weights=bad, out=os.path.join(tmp, "o3.mp4"), crf=0)) == 2)
        # ---- end to end on synthetic faces: template sharp then soft; plain always soft; enhanced always over-sharp
        mp = os.path.join(tmp, "map.json"); sm._map(mp)
        T, P, E = (os.path.join(tmp, n + ".mp4") for n in ("T", "P", "E"))
        _mk2(T, None, "blur"); _mk2(P, "blur", "blur"); _mk2(E, "over", "over")
        od = os.path.join(tmp, "auto")
        rc = cmd_auto(ns(template=T, facemap=mp, plain=P, enhanced=E, out_dir=od, target=1.0, crf=8, region="face"))
        w = read_csv_col(os.path.join(od, "weights.csv"), "weight_enhanced")
        check("end to end: weights are high while the template is sharp and low while it is soft (first half mean > second half mean + 0.25)", rc == 0 and sum(w[:10]) / 10 > sum(w[14:]) / 10 + 0.25, (sum(w[:10]) / 10, sum(w[14:]) / 10))
        with open(os.path.join(od, "evaluation.csv"), newline="") as f:
            ev = {r["render"]: float(r["mean_abs_ln_ratio"]) for r in csv.DictReader(f) if r["band"] == "face"}
        check("end to end: the blend matches the template's sharpness better than either input alone (mean |ln ratio| smaller than both)", ev["blended"] < ev["plain"] and ev["blended"] < ev["enhanced"], ev)
        with open(os.path.join(od, "analysis.csv"), newline="") as f:
            check("the analysis records which band it matched (region column = face)", {r["region"] for r in csv.DictReader(f)} == {"face"})
        EO = os.path.join(tmp, "eyeonly.mp4"); sm._mk(EO, "eyeonly")   # detail ONLY in the eye band: --region must really select the band
        vals = {}
        for reg in ("eye", "cheek"):
            oc = os.path.join(tmp, "reg_%s.csv" % reg); cmd_analyze(ns(template=EO, facemap=mp, plain=EO, enhanced=EO, out_csv=oc, region=reg))
            vals[reg] = sum(read_csv_col(oc, "template_edge")) / 24.0
        check("--region selects the band: on a clip with detail only in the eye band the eye energy is more than 5x the cheek energy", vals["eye"] > 5 * max(vals["cheek"], 0.01), vals)
        check("an unknown --region is refused (exit 2) and writes nothing", cmd_analyze(ns(template=T, facemap=mp, plain=P, enhanced=E, out_csv=os.path.join(tmp, "bogus.csv"), region="nose")) == 2 and not os.path.exists(os.path.join(tmp, "bogus.csv")))
        check("end to end: a second auto run into the same non-empty folder is refused (exit 2)", cmd_auto(ns(template=T, facemap=mp, plain=P, enhanced=E, out_dir=od, target=1.0, crf=8, region="face")) == 2)
        check("the input videos were not modified (still 24 frames, same size)", all(n_frames(p) == 24 for p in (T, P, E)))
    finally:
        import shutil; shutil.rmtree(tmp, ignore_errors=True)
    print("=== TOTAL: %d passed, %d failed" % (sum(res), len(res) - sum(res))); return 0 if all(res) else 1


def main(argv):
    ap = argparse.ArgumentParser(prog="adaptive_blend.py"); sub = ap.add_subparsers(dest="cmd", required=True)
    def common(p, *names):
        for n in names: p.add_argument("--" + n.replace("_", "-"), required=True)
    s = sub.add_parser("analyze"); common(s, "template", "facemap", "plain", "enhanced", "out_csv"); s.add_argument("--region", default="face", choices=REGIONS)
    s = sub.add_parser("weights"); common(s, "analysis", "facemap", "out_csv"); s.add_argument("--target", type=float, default=1.0)
    s = sub.add_parser("blend"); common(s, "plain", "enhanced", "weights", "out"); s.add_argument("--crf", type=int, default=14)
    s = sub.add_parser("evaluate"); common(s, "template", "facemap", "plain", "enhanced", "blended"); s.add_argument("--weights"); s.add_argument("--out-csv")
    s = sub.add_parser("auto"); common(s, "template", "facemap", "plain", "enhanced", "out_dir"); s.add_argument("--target", type=float, default=1.0); s.add_argument("--crf", type=int, default=14); s.add_argument("--region", default="face", choices=REGIONS)
    sub.add_parser("selftest")
    a = ap.parse_args(argv)
    if a.cmd == "selftest": return selftest()
    if hasattr(a, "target") and not (0.2 <= a.target <= 3.0): return refuse("--target must be between 0.2 and 3.0")
    for n in ("template", "plain", "enhanced", "blended", "facemap", "analysis", "weights"):
        p = getattr(a, n, None)
        if p and not os.path.isfile(p): return refuse("input missing: %s" % p)
    return {"analyze": cmd_analyze, "weights": cmd_weights, "blend": cmd_blend, "evaluate": cmd_evaluate, "auto": cmd_auto}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
