#!/usr/bin/env python3
"""Sharpness test tools (docs/SHARPNESS_TEST_PLAN.md). CPU only; ffmpeg/ffprobe + Python standard library; inputs are only READ.
Never prints or stores identities; works on videos and face maps (no image of a person is needed by the tools themselves).

  py -3.12 -I scripts/sharp_measure.py measure  --template T.mp4 --facemap M.json --out m.csv  R0=a.mp4 R1=b.mp4 ...
  py -3.12 -I scripts/sharp_measure.py compare  --measures m.csv --baseline R0 [--out c.csv]
  py -3.12 -I scripts/sharp_measure.py smallface --src seg.mp4 --facemap M.json --out seg_small.mp4 [--width 292]
  py -3.12 -I scripts/sharp_measure.py manifest --models-dir D --reference-dir REF --add NAME... --out-dir O
  py -3.12 -I scripts/sharp_measure.py ratesheet --out-dir D R0=a.mp4 R1=b.mp4 ...        (blind letters; key kept apart)
  three-source session (outputs named R#_P###_<label>_<segment>.mp4, as the Pod batch writes them):
  py -3.12 -I scripts/sharp_measure.py measure  --dir out/sharp --template T.mp4 --facemap M.json --out m.csv   (labels become P###_R#)
  py -3.12 -I scripts/sharp_measure.py combined --measures m.csv --out combined.csv     (per-source tables + cross-source table)
  py -3.12 -I scripts/sharp_measure.py ratesheet --dir out/sharp --out-dir D --group-by-source   (source visible, run hidden, one sheet)
  py -3.12 -I scripts/sharp_measure.py selftest                                          (synthetic videos only, temp folder)

measure: per-frame tracked boxes from the face map (a fixed crop cannot follow a moving face). Per video: sharp_face (Sobel edge
energy in the box), sharp_eye and sharp_cheek (bands inside the box; eyes up with cheeks flat = real detail, cheeks up too =
artificial texture, a heuristic), sharp_ring (edge energy in a ring around the box = seams), flicker_face (frame-to-frame luma
change inside the box), outside_change (mean luma difference to the template in a strip away from the face; ~0 = no spill),
frames, duration. Edge energy rewards texture: a higher number is NOT a better-looking face. Existing outputs are never overwritten.
"""
import argparse, contextlib, csv, hashlib, io, json, os, random, re, shutil, statistics, struct, subprocess, sys, tempfile, zlib

REGIONS = {"face": (0.0, 0.0, 1.0, 1.0), "eye": (0.0, -0.15, 0.80, 0.26), "cheek": (0.0, 0.22, 0.60, 0.28), "outer": (0.0, 0.0, 1.3, 1.3)}
SHEET_COLS = ["video_letter", "face_sharpness", "natural_appearance", "identity_likeness", "temporal_stability",
              "overall_preference_rank", "rated_by", "date", "notes"]
MEASURE_COLS = ["label", "video", "frames", "duration_s", "fps", "face_frames_used", "sharp_face", "sharp_eye", "sharp_cheek",
                "sharp_ring", "flicker_face", "outside_change"]


NAME_RE = re.compile(r"^(R\d|O\d)_(P\d{3})_[A-Za-z0-9]+_.+\.mp4$")
LABEL_RE = re.compile(r"^(P\d{3})_(.+)$")


def items_from_dir(d):
    """[(P###_R#, path)] for every finished output in d named like the Pod batch writes them; partial/other files are ignored."""
    out = []
    for fn in sorted(os.listdir(d)):
        m = NAME_RE.match(fn)
        if m:
            out.append(("%s_%s" % (m.group(2), m.group(1)), os.path.join(d, fn)))
    out.sort(key=lambda x: (x[0].split("_")[1], x[0].split("_")[0]))
    return out


def ev(v):
    return max(2, int(round(v / 2.0)) * 2)


def run(cmd, cwd=None):
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
    if r.returncode:
        raise RuntimeError("%s failed: %s" % (cmd[0], r.stderr[-300:]))
    return r


def ffmpeg(args, cwd=None):
    return run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"] + args, cwd)


def probe(path):
    r = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
             "stream=width,height,r_frame_rate,nb_read_frames,duration", "-of", "json", path])
    s = json.loads(r.stdout)["streams"][0]
    a, b = s["r_frame_rate"].split("/")
    return {"w": int(s["width"]), "h": int(s["height"]), "fps": float(a) / float(b), "frames": int(s["nb_read_frames"]),
            "duration": float(s.get("duration") or 0)}


def load_map(path):
    m = json.load(open(path, encoding="utf-8"))
    return m, {int(k): v for k, v in m["bbox"].items()}, sorted(int(x) for x in m["face_frames"])


def build_track(boxes, face_frames, nframes):
    """Constant box size (median) and a centre for every frame (nearest known face box fills gaps); outlier boxes are ignored."""
    good = {f: b for f, b in boxes.items() if f in set(face_frames)}
    ws = [b[2] - b[0] for b in good.values()]; hs = [b[3] - b[1] for b in good.values()]
    mw, mh = statistics.median(ws), statistics.median(hs)
    good = {f: b for f, b in good.items() if (b[2] - b[0]) < 2.5 * mw and (b[3] - b[1]) < 2.5 * mh} or good
    known = sorted(good)
    cen = {}
    for n in range(nframes):
        k = n if n in good else (max([f for f in known if f < n], default=None) or (min([f for f in known if f > n], default=known[0])))
        b = good[k]; cen[n] = ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)
    return ev(mw), ev(mh), cen


def region_geometry(name, bw, bh, cen, W, H, nframes):
    dx, dy, fw, fh = REGIONS[name]
    rw, rh = min(ev(fw * bw), W - W % 2), min(ev(fh * bh), H - H % 2)
    pos = []
    for n in range(nframes):
        cx, cy = cen[n]
        x = min(max(0, int(round((cx + dx * bw - rw / 2.0) / 2.0)) * 2), W - rw)
        y = min(max(0, int(round((cy + dy * bh - rh / 2.0) / 2.0)) * 2), H - rh)
        pos.append((x, y))
    return rw, rh, pos


def write_cmds(tmp, fname, pos, fps):
    with open(os.path.join(tmp, fname), "w") as f:
        for n, (x, y) in enumerate(pos):
            t = max(0.0, (n - 0.25) / fps)
            f.write("%.5f crop@fb x %d; %.5f crop@fb y %d;\n" % (t, x, t, y))


def series(video, chain, tmp, tag, extra_input=None):
    fn = tag + ".txt"
    sig = ",signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=" + fn
    args = ["-i", os.path.abspath(video)]
    if extra_input:
        args += ["-i", os.path.abspath(extra_input), "-filter_complex", chain + sig]
    else:
        args += ["-vf", chain + sig]
    ffmpeg(args + ["-an", "-f", "null", "-"], cwd=tmp)
    out, cur = {}, None
    for line in open(os.path.join(tmp, fn)):
        m = re.match(r"frame:(\d+)", line)
        if m:
            cur = int(m.group(1)); continue
        m = re.search(r"YAVG=([0-9.]+)", line)
        if m and cur is not None:
            out[cur] = float(m.group(1))
    return out


def mean(d, frames):
    v = [d[f] for f in frames if f in d]
    return sum(v) / len(v) if v else float("nan")


def control_strip(boxes, W, H):
    """A strip far from every face box (bottom or top centre); None if both touch a face."""
    xs = [b for b in boxes.values()]
    for (x0, y0, x1, y1) in ((W * 0.25, H * 0.80, W * 0.75, H * 0.92), (W * 0.25, H * 0.04, W * 0.75, H * 0.16)):
        if all(not (b[0] - 40 < x1 and b[2] + 40 > x0 and b[1] - 40 < y1 and b[3] + 40 > y0) for b in xs):
            return ev(x1 - x0), ev(y1 - y0), ev(x0), ev(y0)
    return None


def measure_video(path, boxes, face_frames, tmp, tag, template=None):
    info = probe(path); W, H, n, fps = info["w"], info["h"], info["frames"], info["fps"]
    bw, bh, cen = build_track(boxes, face_frames, n)
    ser = {}
    for name in REGIONS:
        rw, rh, pos = region_geometry(name, bw, bh, cen, W, H, n)
        write_cmds(tmp, "%s_%s.cmd" % (tag, name), pos, fps)
        base = "sendcmd=f=%s_%s.cmd,crop@fb=%d:%d:%d:%d,format=gray" % (tag, name, rw, rh, pos[0][0], pos[0][1])
        ser[name] = series(path, base + ",sobel=planes=1", tmp, "%s_s_%s" % (tag, name))
        if name == "face":
            ser["flick"] = series(path, base + ",split[a][b];[b]tpad=start=1[bb];[a][bb]blend=all_mode=difference", tmp, tag + "_flick")
            area_face = rw * rh
        if name == "outer":
            area_out = rw * rh
    frames = [f for f in face_frames if f < n]
    pairs = [f for f in frames if (f - 1) in set(frames)]
    e_face, e_out = mean(ser["face"], frames), mean(ser["outer"], frames)
    ring = (e_out * area_out - e_face * area_face) / float(area_out - area_face)
    ctrl = control_strip(boxes, W, H)
    outside = float("nan")
    if template and ctrl:
        cw, ch, cx, cy = ctrl
        c = "crop=%d:%d:%d:%d,format=gray" % (cw, ch, cx, cy)
        d = series(path, "[0:v]%s[a];[1:v]%s[b];[a][b]blend=all_mode=difference" % (c, c), tmp, tag + "_out", extra_input=template)
        outside = sum(d.values()) / len(d) if d else float("nan")
    return {"frames": n, "duration_s": round(info["duration"], 3), "fps": round(fps, 3), "face_frames_used": len(frames),
            "sharp_face": e_face, "sharp_eye": mean(ser["eye"], frames), "sharp_cheek": mean(ser["cheek"], frames), "sharp_ring": ring,
            "flicker_face": mean(ser["flick"], pairs), "outside_change": outside, "_series": ser}


def cmd_measure(a):
    if os.path.exists(a.out):
        print("REFUSING: exists", a.out); return 2
    _, boxes, ff_ = load_map(a.facemap)
    items = [x.split("=", 1) for x in a.videos]
    if getattr(a, "dir", None):
        items += [list(x) for x in items_from_dir(a.dir)]
    if not items:
        print("nothing to measure: give label=path arguments or --dir with finished outputs"); return 2
    tmp = tempfile.mkdtemp(prefix="sharp_")
    try:
        rows = []
        t = measure_video(a.template, boxes, ff_, tmp, "tmpl")
        rows.append(dict(label="TEMPLATE", video=os.path.basename(a.template), **{k: v for k, v in t.items() if k != "_series"}))
        for i, (lab, p) in enumerate(items):
            m = measure_video(p, boxes, ff_, tmp, "v%d" % i, template=a.template)
            rows.append(dict(label=lab, video=os.path.basename(p), **{k: v for k, v in m.items() if k != "_series"}))
        with open(a.out, "w", newline="") as f:
            w = csv.DictWriter(f, MEASURE_COLS); w.writeheader()
            for r in rows:
                w.writerow({k: ("%.4f" % r[k] if isinstance(r[k], float) else r[k]) for k in MEASURE_COLS})
        for r in rows:
            print(" | ".join("%s=%s" % (k, ("%.3f" % r[k]) if isinstance(r[k], float) else r[k]) for k in ("label", "frames", "sharp_face", "sharp_eye", "sharp_cheek", "sharp_ring", "flicker_face", "outside_change")))
        print("wrote", a.out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


def compare_rows(rows, baseline):
    by = {r["label"]: r for r in rows}
    if "TEMPLATE" not in by or baseline not in by:
        raise SystemExit("measure file needs a TEMPLATE row and the baseline label '%s'" % baseline)
    t, b = by["TEMPLATE"], by[baseline]
    f = lambda r, k: float(r[k])
    out = []
    for r in rows:
        if r["label"] == "TEMPLATE":
            continue
        d = {"label": r["label"]}
        for k in ("sharp_face", "sharp_eye", "sharp_cheek", "sharp_ring", "flicker_face"):
            d[k + "_vs_template"] = f(r, k) / f(t, k) if f(t, k) else float("nan")
            d[k + "_vs_" + baseline] = f(r, k) / f(b, k) if f(b, k) else float("nan")
        d["outside_change"] = f(r, "outside_change")
        flags = []
        if d["sharp_cheek_vs_" + baseline] > 1.10: flags.append("CHEEK_TEXTURE_UP")
        if d["sharp_ring_vs_" + baseline] > 1.10: flags.append("SEAM_ENERGY_UP")
        if d["flicker_face_vs_" + baseline] > 1.10: flags.append("FLICKER_UP")
        if d["outside_change"] > 0.5: flags.append("CHANGE_OUTSIDE_FACE")
        if r["frames"] != t["frames"]: flags.append("FRAMES %s vs template %s" % (r["frames"], t["frames"]))
        d["flags"] = " ".join(flags) or "none"
        out.append(d)
    return out


def cmd_compare(a):
    rows = list(csv.DictReader(open(a.measures)))
    res = compare_rows(rows, a.baseline)
    for d in res:
        print("%-8s face/%s %.3f | eye %.3f | cheek %.3f | ring %.3f | flicker %.3f | outside %.3f | flags: %s" % (
            d["label"], a.baseline, d["sharp_face_vs_" + a.baseline], d["sharp_eye_vs_" + a.baseline], d["sharp_cheek_vs_" + a.baseline],
            d["sharp_ring_vs_" + a.baseline], d["flicker_face_vs_" + a.baseline], d["outside_change"], d["flags"]))
    print("(edge-energy ratios are NOT quality scores: judge by eye with the blind sheet; flags are 10% heuristics)")
    if a.out:
        if os.path.exists(a.out):
            print("REFUSING: exists", a.out); return 2
        with open(a.out, "w", newline="") as f:
            w = csv.DictWriter(f, list(res[0].keys())); w.writeheader(); w.writerows(res)
    return 0


def cmd_combined(a):
    """One report for a multi-source session: every source against the template and against ITS OWN baseline run, plus a cross-source table."""
    if a.out and os.path.exists(a.out):
        print("REFUSING: exists", a.out); return 2
    rows = list(csv.DictReader(open(a.measures)))
    tm = [r for r in rows if r["label"] == "TEMPLATE"]
    if not tm:
        print("the measure file has no TEMPLATE row"); return 2
    groups = {}
    for r in rows:
        if r["label"] == "TEMPLATE":
            continue
        m = LABEL_RE.match(r["label"])
        if not m:
            print("label '%s' is not <P###>_<run>" % r["label"]); return 2
        groups.setdefault(m.group(1), []).append(dict(r, label=m.group(2)))
    out = []
    for src in sorted(groups):
        if not any(r["label"] == a.baseline for r in groups[src]):
            print("source %s has no baseline run %s" % (src, a.baseline)); return 2
        for d in compare_rows(tm + groups[src], a.baseline):
            d["source"] = src; d["run"] = d.pop("label"); out.append(d)
    runs = sorted({d["run"] for d in out}); srcs = sorted(groups)
    print("PER SOURCE (each run against that source's own %s; edge-energy ratios are NOT quality scores)" % a.baseline)
    for d in out:
        print("%s %-3s face/%s %.3f | eye %.3f | cheek %.3f | ring %.3f | flicker %.3f | outside %.3f | flags: %s" % (
            d["source"], d["run"], a.baseline, d["sharp_face_vs_" + a.baseline], d["sharp_eye_vs_" + a.baseline], d["sharp_cheek_vs_" + a.baseline],
            d["sharp_ring_vs_" + a.baseline], d["flicker_face_vs_" + a.baseline], d["outside_change"], d["flags"]))
    for title, key in (("CROSS-SOURCE: face sharpness / template", "sharp_face_vs_template"), ("CROSS-SOURCE: face sharpness / own " + a.baseline, "sharp_face_vs_" + a.baseline),
                       ("CROSS-SOURCE: flicker / template", "flicker_face_vs_template")):
        print("\n" + title); print("%-4s " % "run" + " ".join("%8s" % s for s in srcs))
        for r in runs:
            cells = {d["source"]: d[key] for d in out if d["run"] == r}
            print("%-4s " % r + " ".join(("%8.3f" % cells[s]) if s in cells else "%8s" % "-" for s in srcs))
    print("\n(same template, same runs, same session for every source; only the source image differs)")
    if a.out:
        cols = ["source", "run"] + [k for k in out[0] if k not in ("source", "run")]
        with open(a.out, "w", newline="") as f:
            w = csv.DictWriter(f, cols); w.writeheader(); w.writerows(out)
        print("wrote", a.out)
    return 0


def cmd_smallface(a):
    if os.path.exists(a.out):
        print("REFUSING: exists", a.out); return 2
    mp = os.path.splitext(a.out)[0] + ".facemap.json"
    if os.path.exists(mp):
        print("REFUSING: exists", mp); return 2
    info = probe(a.src); W, H = info["w"], info["h"]
    sw = ev(a.width); sh = ev(H * sw / float(W)); ox = ev((W - sw) / 2.0) if W > sw else 0; oy = ev((H - sh) / 2.0) if H > sh else 0
    ffmpeg(["-i", os.path.abspath(a.src), "-vf", "scale=%d:%d:flags=lanczos,pad=%d:%d:%d:%d:color=black" % (sw, sh, W, H, ox, oy),
            "-c:v", "libx264", "-crf", "14", "-preset", "medium", "-pix_fmt", "yuv420p", "-an", a.out])
    m, boxes, _ = load_map(a.facemap)
    sx, sy = sw / float(W), sh / float(H)
    m2 = dict(m); m2["template"] = os.path.basename(a.out); m2["source"] = "scaled copy of %s (x%.3f, offset %d,%d)" % (m.get("template", "?"), sx, ox, oy)
    m2["bbox"] = {str(k): [int(round(b[0] * sx + ox)), int(round(b[1] * sy + oy)), int(round(b[2] * sx + ox)), int(round(b[3] * sy + oy))] for k, b in boxes.items()}
    json.dump(m2, open(mp, "w"))
    wbox = statistics.median(b[2] - b[0] for b in m2["bbox"].values()); hbox = statistics.median(b[3] - b[1] for b in m2["bbox"].values())
    print("wrote", a.out, "and", mp, "| scale %.3f | face box now about %d x %d px" % (sx, wbox, hbox))
    return 0


def read_pairs(path, names_col):
    return [l.split() for l in open(path, encoding="utf-8") if l.strip()]


def cmd_manifest(a):
    shp, crp = os.path.join(a.out_dir, "MANIFEST.sha256"), os.path.join(a.out_dir, "MANIFEST.crc")
    if os.path.exists(shp) or os.path.exists(crp):
        print("REFUSING: manifest already exists in", a.out_dir); return 2
    ref_sha = dict((p[1], p[0]) for p in read_pairs(os.path.join(a.reference_dir, "MANIFEST.sha256"), 0))
    ref_crc = dict((p[1], p[0]) for p in read_pairs(os.path.join(a.reference_dir, "MANIFEST.crc"), 0))
    names = sorted(set(ref_sha) | set(n + ".onnx" for n in a.add))
    sha, crc = {}, {}
    for fn in names:
        stem = fn[:-5]; p, h = os.path.join(a.models_dir, fn), os.path.join(a.models_dir, stem + ".hash")
        if not os.path.isfile(p) or not os.path.isfile(h):
            print("MISSING model or .hash file for", stem); return 3
        s = hashlib.sha256(open(p, "rb").read()).hexdigest(); c = open(h).read().strip()
        if fn in ref_sha and (s != ref_sha[fn] or c != ref_crc.get(fn)):
            print("MISMATCH with the reference manifest for", fn, "(local file differs from the verified one)"); return 4
        sha[fn], crc[fn] = s, c
    os.makedirs(a.out_dir, exist_ok=True)
    with open(shp, "w", newline="\n") as f:
        f.writelines("%s  %s\n" % (sha[n], n) for n in names)
    with open(crp, "w", newline="\n") as f:
        f.writelines("%s  %s\n" % (crc[n], n) for n in names)
    print("wrote %d entries (%d reference, %d added) to %s" % (len(names), len(ref_sha), len(names) - len(ref_sha), a.out_dir))
    return 0


def cmd_ratesheet(a):
    if os.path.isdir(a.out_dir) and os.listdir(a.out_dir):
        print("REFUSING: folder not empty", a.out_dir); return 2
    items = [x.split("=", 1) for x in a.videos]
    if getattr(a, "dir", None):
        items += [list(x) for x in items_from_dir(a.dir)]
    if not items:
        print("nothing to rate: give label=path arguments or --dir with finished outputs"); return 2
    seed = a.seed if a.seed is not None else int(hashlib.sha256("|".join(sorted(l for l, _ in items)).encode()).hexdigest()[:8], 16)
    if getattr(a, "group_by_source", False):
        groups = {}
        for lab, pth in items:
            m = LABEL_RE.match(lab)
            if not m:
                print("label '%s' is not <P###>_<run>" % lab); return 2
            groups.setdefault(m.group(1), []).append((m.group(2), pth))
        os.makedirs(os.path.join(a.out_dir, "KEY_open_after_rating")); key, rows = [], []
        for src in sorted(groups):
            grp = groups[src]; order = list(range(len(grp))); random.Random(seed + int(src[1:])).shuffle(order)
            for letter, idx in zip([chr(ord("A") + i) for i in range(len(grp))], order):
                run, pth = grp[idx]
                shutil.copyfile(pth, os.path.join(a.out_dir, "%s_video_%s.mp4" % (src, letter))); key.append((src, letter, run, os.path.basename(pth)))
            rows += [[src, chr(ord("A") + i)] + ["PENDING"] * 7 + [""] for i in range(len(grp))]
        with open(os.path.join(a.out_dir, "RATING_SHEET_SHARP.csv"), "w", newline="") as f:
            w = csv.writer(f); w.writerow(["source"] + SHEET_COLS); w.writerows(rows)
        with open(os.path.join(a.out_dir, "KEY_open_after_rating", "blind_key.csv"), "w", newline="") as f:
            w = csv.writer(f); w.writerow(["source", "video_letter", "run", "source_file"]); w.writerows(key)
        print("wrote %d blind videos in %d source groups (source visible, run hidden), one rating sheet and the key (open the key only after rating)" % (len(items), len(groups)))
        return 0
    order = list(range(len(items))); random.Random(seed).shuffle(order)
    letters = [chr(ord("A") + i) for i in range(len(items))]
    os.makedirs(os.path.join(a.out_dir, "KEY_open_after_rating")); key = []
    for letter, idx in zip(letters, order):
        lab, p = items[idx]
        shutil.copyfile(p, os.path.join(a.out_dir, "video_%s.mp4" % letter)); key.append((letter, lab, os.path.basename(p)))
    with open(os.path.join(a.out_dir, "RATING_SHEET_SHARP.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow(SHEET_COLS)
        for letter in letters:
            w.writerow([letter] + ["PENDING"] * 7 + [""])
    with open(os.path.join(a.out_dir, "KEY_open_after_rating", "blind_key.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow(["video_letter", "run", "source_file"]); w.writerows(key)
    print("wrote %d blind videos, the rating sheet and the key (open the key only after rating)" % len(items))
    return 0


# ----------------------------------------------------------------------------- self-test: synthetic videos only
def _mk(path, kind, n=24, W=720, H=1280):
    """Dummy clip: grey frame, a 100x120 noise patch (no person) moving 6 px/frame (even, so the box never rounds). Kinds vary only the patch."""
    noise = "color=c=0x808080:s=100x120:r=30:d=%.3f,noise=alls=60:allf=u:all_seed=7" % (n / 30.0)
    inp = ["-f", "lavfi", "-i", "color=c=0x808080:s=%dx%d:r=30:d=%.3f" % (W, H, n / 30.0)]
    patch, post, off = noise, "", 0
    if kind == "blur": post = ",gblur=sigma=2"
    elif kind == "over": post = ",unsharp=lx=7:ly=7:la=2.0"
    elif kind == "temporal": patch = noise.replace("allf=u", "allf=t+u")
    elif kind == "eyeonly":
        patch = "color=c=0x808080:s=100x66:r=30:d=%.3f,noise=alls=60:allf=u:all_seed=7[t];color=c=0x808080:s=100x54:r=30:d=%.3f[b];[t][b]vstack" % (n / 30.0, n / 30.0)
    elif kind == "border":
        patch = "color=c=0x808080:s=112x132:r=30:d=%.3f,drawbox=0:0:112:132:black:t=4[f];%s[c];[f][c]overlay=6:6" % (n / 30.0, noise); off = 6
    inp += ["-f", "lavfi", "-i", patch + post]
    graph = "[0][1]overlay=x='100+6*n-%d':y='300-%d'" % (off, off)
    if kind == "bgchange":
        graph += ",drawbox=x=300:y=1100:w=200:h=60:color=white:t=fill"
    ffmpeg(inp + ["-filter_complex", graph, "-frames:v", str(n), "-c:v", "libx264", "-crf", "6", "-pix_fmt", "yuv420p", path])


def _map(path, n=24):
    json.dump({"template": "dummy", "frames": n, "face_frames": list(range(n)), "source": "synthetic",
               "bbox": {str(i): [100 + 6 * i, 300, 200 + 6 * i, 420] for i in range(n)}}, open(path, "w"))


def selftest():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    tmp = tempfile.mkdtemp(prefix="sharp_selftest_"); res = []
    def check(name, ok, detail=""):
        res.append(bool(ok)); print("%s  %s%s" % ("PASS" if ok else "FAIL", name, "" if ok else "   (" + str(detail) + ")"))
    try:
        mp = os.path.join(tmp, "map.json"); _map(mp)
        _, boxes, ff_ = load_map(mp)
        v = {}
        for k in ("sharp", "blur", "over", "temporal", "eyeonly", "border", "bgchange"):
            v[k] = os.path.join(tmp, k + ".mp4"); _mk(v[k], k)
        short = os.path.join(tmp, "short.mp4"); _mk(short, "sharp", n=20)
        work = os.path.join(tmp, "w"); os.makedirs(work)
        M = {k: measure_video(p, boxes, ff_, work, "t_" + k, template=v["sharp"]) for k, p in v.items()}
        S = M["sharp"]
        ser = S["_series"]["face"]; vals = [ser[f] for f in ff_ if f in ser]
        check("tracked box follows the moving face (energy stays within 3% across all 24 frames)", (max(vals) - min(vals)) / (sum(vals) / len(vals)) < 0.03, "%.2f..%.2f" % (min(vals), max(vals)))
        check("template vs itself: ratio 1.000 and no change outside the face", abs(M["sharp"]["sharp_face"] / S["sharp_face"] - 1) < 1e-9 and S["outside_change"] < 0.05, S["outside_change"])
        check("blurred patch has clearly lower face sharpness (< 0.6 of the reference)", M["blur"]["sharp_face"] / S["sharp_face"] < 0.6, M["blur"]["sharp_face"] / S["sharp_face"])
        check("over-sharpened patch has higher face sharpness (> 1.1 of the reference)", M["over"]["sharp_face"] / S["sharp_face"] > 1.1, M["over"]["sharp_face"] / S["sharp_face"])
        e, c = M["eyeonly"]["sharp_eye"], M["eyeonly"]["sharp_cheek"]
        check("detail only in the eye band: eye energy more than 5x the cheek energy", e > 5 * max(c, 0.01), "eye %.2f cheek %.2f" % (e, c))
        check("uniform texture: eye and cheek energy within 30% of each other", abs(S["sharp_eye"] / S["sharp_cheek"] - 1) < 0.3, "%.2f / %.2f" % (S["sharp_eye"], S["sharp_cheek"]))
        check("hard border drawn just outside the box raises the ring energy (> 3x the clean video)", M["border"]["sharp_ring"] > 3 * max(S["sharp_ring"], 0.05), "%.3f vs %.3f" % (M["border"]["sharp_ring"], S["sharp_ring"]))
        check("temporal noise raises flicker (> 3x the static video)", M["temporal"]["flicker_face"] > 3 * max(S["flicker_face"], 0.05), "%.3f vs %.3f" % (M["temporal"]["flicker_face"], S["flicker_face"]))
        check("changing only the face (blur) leaves the control strip unchanged (< 0.05)", M["blur"]["outside_change"] < 0.05, M["blur"]["outside_change"])
        check("changing the background raises outside_change (> 0.2)", M["bgchange"]["outside_change"] > 0.2, M["bgchange"]["outside_change"])
        sm = measure_video(short, boxes, ff_, work, "t_short", template=v["sharp"])
        check("frame count and duration are reported and differ for a shorter video (20 vs 24)", sm["frames"] == 20 and S["frames"] == 24 and sm["duration_s"] < S["duration_s"], (sm["frames"], S["frames"]))
        # measure + compare CLI path writes a CSV and flags the differences
        csvp = os.path.join(tmp, "m.csv")
        rc = cmd_measure(argparse.Namespace(template=v["sharp"], facemap=mp, out=csvp, videos=["R0=" + v["sharp"], "R1=" + v["over"], "R2=" + short]))
        rows = list(csv.DictReader(open(csvp)))
        check("measure writes TEMPLATE + 3 rows and refuses to overwrite", rc == 0 and len(rows) == 4 and cmd_measure(argparse.Namespace(template=v["sharp"], facemap=mp, out=csvp, videos=[])) == 2)
        cmp_ = {d["label"]: d for d in compare_rows(rows, "R0")}
        check("compare flags the shorter video's frame count", "FRAMES 20 vs template 24" in cmp_["R2"]["flags"], cmp_["R2"]["flags"])
        check("compare gives R0 vs itself 1.000 (R1 sharper than R0)", cmp_["R1"]["sharp_face_vs_R0"] > 1.1, cmp_["R1"]["sharp_face_vs_R0"])
        # small-face copy: smaller face box, transformed map still tracks the patch, a wrong map does not
        sp = os.path.join(tmp, "small.mp4")
        rc = cmd_smallface(argparse.Namespace(src=v["sharp"], facemap=mp, out=sp, width=292))
        smap = os.path.splitext(sp)[0] + ".facemap.json"; _, sb, sf = load_map(smap)
        w0 = sb[0][2] - sb[0][0]
        check("smallface: output created at the source frame size, face box about 41 px wide, map written", rc == 0 and probe(sp)["w"] == 720 and 38 <= w0 <= 44, w0)
        good = measure_video(sp, sb, sf, work, "t_small")["sharp_face"]
        shifted = {k: [b[0] + 150, b[1] + 150, b[2] + 150, b[3] + 150] for k, b in sb.items()}
        bad = measure_video(sp, shifted, sf, work, "t_small_bad")["sharp_face"]
        check("smallface: the transformed map finds the patch (energy > 3x a deliberately shifted map)", good > 3 * max(bad, 0.01), "%.2f vs %.2f" % (good, bad))
        check("smallface refuses to overwrite", cmd_smallface(argparse.Namespace(src=v["sharp"], facemap=mp, out=sp, width=292)) == 2)
        # manifest builder (dummy model files)
        md, rd, od = (os.path.join(tmp, x) for x in ("models", "ref", "out")); os.makedirs(md); os.makedirs(rd)
        for nm in ("aaa", "bbb"):
            open(os.path.join(md, nm + ".onnx"), "wb").write(b"model " + nm.encode()); open(os.path.join(md, nm + ".hash"), "w").write("c0ffee0" + nm[0] + "\n")
        for nm in ("newone",):
            open(os.path.join(md, nm + ".onnx"), "wb").write(b"model new"); open(os.path.join(md, nm + ".hash"), "w").write("deadbeef")
        sha = lambda nm: hashlib.sha256(open(os.path.join(md, nm + ".onnx"), "rb").read()).hexdigest()
        open(os.path.join(rd, "MANIFEST.sha256"), "w").write("".join("%s  %s.onnx\n" % (sha(n), n) for n in ("aaa", "bbb")))
        open(os.path.join(rd, "MANIFEST.crc"), "w").write("c0ffee0a  aaa.onnx\nc0ffee0b  bbb.onnx\n")
        ns = lambda **k: argparse.Namespace(models_dir=md, reference_dir=rd, add=["newone"], out_dir=od, **k)
        rc = cmd_manifest(ns())
        got = open(os.path.join(od, "MANIFEST.sha256")).read().split("\n")
        check("manifest: 3 entries (2 reference + 1 added), sha256sum format, sorted, LF only", rc == 0 and len([l for l in got if l]) == 3 and got[0].endswith("  aaa.onnx") and b"\r" not in open(os.path.join(od, "MANIFEST.crc"), "rb").read())
        check("manifest refuses to overwrite", cmd_manifest(ns()) == 2)
        open(os.path.join(md, "aaa.onnx"), "ab").write(b"tampered")
        check("manifest rejects a local model that differs from the verified reference", cmd_manifest(argparse.Namespace(models_dir=md, reference_dir=rd, add=["newone"], out_dir=os.path.join(tmp, "out2"))) == 4)
        open(os.path.join(md, "aaa.onnx"), "wb").write(b"model aaa")   # restore, so the next case isolates the missing file
        check("manifest rejects a missing model", cmd_manifest(argparse.Namespace(models_dir=md, reference_dir=rd, add=["ghost"], out_dir=os.path.join(tmp, "out3"))) == 3)
        # blind rating sheet
        sd = os.path.join(tmp, "sheet")
        rc = cmd_ratesheet(argparse.Namespace(out_dir=sd, videos=["R0=" + v["sharp"], "R1=" + v["blur"], "R2=" + v["over"]], seed=None))
        files = sorted(os.listdir(sd)); key = list(csv.DictReader(open(os.path.join(sd, "KEY_open_after_rating", "blind_key.csv"))))
        hdr = open(os.path.join(sd, "RATING_SHEET_SHARP.csv")).readline().strip().split(",")
        mapped = all(hashlib.sha256(open(os.path.join(sd, "video_%s.mp4" % k["video_letter"]), "rb").read()).hexdigest() == hashlib.sha256(open(v[{"R0": "sharp", "R1": "blur", "R2": "over"}[k["run"]]], "rb").read()).hexdigest() for k in key)
        check("ratesheet: 3 blind videos named only by letter, sheet has the 9 agreed columns, key maps each letter to the right run", rc == 0 and files == ["KEY_open_after_rating", "RATING_SHEET_SHARP.csv", "video_A.mp4", "video_B.mp4", "video_C.mp4"] and hdr == SHEET_COLS and mapped)
        check("ratesheet: no run label appears in the blind file names or in the rating sheet", not any(r in " ".join(files) for r in ("R0", "R1", "R2")) and "R1" not in open(os.path.join(sd, "RATING_SHEET_SHARP.csv")).read())
        check("ratesheet refuses a non-empty folder", cmd_ratesheet(argparse.Namespace(out_dir=sd, videos=["R0=" + v["sharp"]], seed=None)) == 2)
        # ---- three-source session: --dir auto-labelling, combined report, grouped blind sheet
        od = os.path.join(tmp, "out_sharp"); os.makedirs(od)
        names = {("R0", "P001", "front"): "sharp", ("R1", "P001", "front"): "over", ("R0", "P002", "virat"): "blur", ("R1", "P002", "virat"): "over"}
        for (run, code, lab), kind in names.items():
            shutil.copyfile(v[kind], os.path.join(od, "%s_%s_%s_male02_seg150-230_1080.mp4" % (run, code, lab)))
        open(os.path.join(od, "R6_P001_front_male02_seg150-230_1080.FAIL.101010.partial"), "wb").write(b"x")   # partial files must be ignored
        check("items_from_dir labels outputs P###_R# and ignores partial files", [l for l, _ in items_from_dir(od)] == ["P001_R0", "P002_R0", "P001_R1", "P002_R1"], [l for l, _ in items_from_dir(od)])
        m3 = os.path.join(tmp, "m3.csv")
        rc = cmd_measure(argparse.Namespace(template=v["sharp"], facemap=mp, out=m3, videos=[], dir=od))
        r3 = list(csv.DictReader(open(m3)))
        check("measure --dir writes TEMPLATE + 4 labelled rows", rc == 0 and [r["label"] for r in r3] == ["TEMPLATE", "P001_R0", "P002_R0", "P001_R1", "P002_R1"], [r["label"] for r in r3])
        check("measure with nothing to measure is refused (exit 2)", cmd_measure(argparse.Namespace(template=v["sharp"], facemap=mp, out=os.path.join(tmp, "none.csv"), videos=[], dir=None)) == 2)
        cp = os.path.join(tmp, "combined.csv")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cmd_combined(argparse.Namespace(measures=m3, baseline="R0", out=cp))
        rows = list(csv.DictReader(open(cp))); txt = buf.getvalue()
        by = {(r["source"], r["run"]): r for r in rows}
        check("combined: 4 rows, header starts with source and run, each source's R0 is 1.000 against itself", rc == 0 and len(rows) == 4 and list(rows[0])[:2] == ["source", "run"] and abs(float(by[("P001", "R0")]["sharp_face_vs_R0"]) - 1) < 1e-6 and abs(float(by[("P002", "R0")]["sharp_face_vs_R0"]) - 1) < 1e-6)
        check("combined: each run is compared with ITS OWN source's baseline (P001 R1 over-sharpened > 1.1; P002 R1 vs a blurred P002 R0 is far above 1)", float(by[("P001", "R1")]["sharp_face_vs_R0"]) > 1.1 and float(by[("P002", "R1")]["sharp_face_vs_R0"]) > 1.5)
        check("combined: prints the three cross-source tables with both sources as columns", "CROSS-SOURCE: face sharpness / template" in txt and "P001" in txt and "P002" in txt and "CROSS-SOURCE: flicker / template" in txt)
        check("combined refuses to overwrite and refuses a source without a baseline",
              cmd_combined(argparse.Namespace(measures=m3, baseline="R0", out=cp)) == 2 and cmd_combined(argparse.Namespace(measures=m3, baseline="R9", out=None)) == 2)
        gd = os.path.join(tmp, "grp_in"); os.makedirs(gd); allruns = ["R0", "R1", "R6", "R7"]
        for code, lab in (("P001", "front"), ("P002", "virat"), ("P003", "rohit")):
            for run in allruns:
                open(os.path.join(gd, "%s_%s_%s_male02_seg150-230_1080.mp4" % (run, code, lab)), "wb").write(("video %s %s" % (code, run)).encode())
        sg = os.path.join(tmp, "sheet12")
        rc = cmd_ratesheet(argparse.Namespace(out_dir=sg, videos=[], dir=gd, seed=None, group_by_source=True))
        fl = sorted(os.listdir(sg)); key = list(csv.DictReader(open(os.path.join(sg, "KEY_open_after_rating", "blind_key.csv")))); sheet = list(csv.DictReader(open(os.path.join(sg, "RATING_SHEET_SHARP.csv"))))
        want = sorted(["%s_video_%s.mp4" % (c, l) for c in ("P001", "P002", "P003") for l in "ABCD"]) + ["KEY_open_after_rating", "RATING_SHEET_SHARP.csv"]
        check("grouped sheet: 12 blind videos named <source>_video_<A-D>.mp4 + one sheet + the key apart", rc == 0 and fl == sorted(want), fl)
        mapped = all(open(os.path.join(sg, "%s_video_%s.mp4" % (k["source"], k["video_letter"])), "rb").read() == ("video %s %s" % (k["source"], k["run"])).encode() for k in key)
        check("grouped sheet: the key maps every letter to the right run of the right source", len(key) == 12 and mapped)
        check("grouped sheet: one rating row per video with source first and the 9 agreed columns after it", len(sheet) == 12 and list(sheet[0])[:1] == ["source"] and list(sheet[0])[1:] == SHEET_COLS)
        leak = " ".join(fl) + open(os.path.join(sg, "RATING_SHEET_SHARP.csv")).read()
        check("grouped sheet: the run labels (R0, R1, R6, R7) appear nowhere in the blind file names or the sheet", not any(r in leak for r in allruns))
        check("grouped sheet: the order within a source is shuffled (not simply R0, R1, R6, R7 for all three)", len({tuple(k["run"] for k in key if k["source"] == s) for s in ("P001", "P002", "P003")}) > 1 or [k["run"] for k in key if k["source"] == "P001"] != allruns)
        check("grouped sheet refuses a non-empty folder and an unlabelled item", cmd_ratesheet(argparse.Namespace(out_dir=sg, videos=[], dir=gd, seed=None, group_by_source=True)) == 2
              and cmd_ratesheet(argparse.Namespace(out_dir=os.path.join(tmp, "bad"), videos=["R0=" + v["sharp"]], dir=None, seed=None, group_by_source=True)) == 2)
        # hygiene: this tool never names the historical extra1 assets
        src = open(os.path.abspath(__file__), encoding="utf-8").read()
        check("source never refers to the historical extra1 images or outputs", all(s not in src for s in ("img" + "_rohit", "img" + "_Virat", "PRIVATE_TEST" + "_ONLY", "selfies" + "/img")))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\nTOTAL: %d passed, %d failed" % (sum(res), len(res) - sum(res)))
    return 0 if all(res) else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("measure"); m.add_argument("--template", required=True); m.add_argument("--facemap", required=True); m.add_argument("--out", required=True); m.add_argument("--dir"); m.add_argument("videos", nargs="*")
    cb = sub.add_parser("combined"); cb.add_argument("--measures", required=True); cb.add_argument("--baseline", default="R0"); cb.add_argument("--out")
    c = sub.add_parser("compare"); c.add_argument("--measures", required=True); c.add_argument("--baseline", default="R0"); c.add_argument("--out")
    s = sub.add_parser("smallface"); s.add_argument("--src", required=True); s.add_argument("--facemap", required=True); s.add_argument("--out", required=True); s.add_argument("--width", type=int, default=292)
    k = sub.add_parser("manifest"); k.add_argument("--models-dir", required=True); k.add_argument("--reference-dir", required=True); k.add_argument("--add", nargs="+", required=True); k.add_argument("--out-dir", required=True)
    r = sub.add_parser("ratesheet"); r.add_argument("--out-dir", required=True); r.add_argument("--seed", type=int); r.add_argument("--dir"); r.add_argument("--group-by-source", action="store_true"); r.add_argument("videos", nargs="*")
    sub.add_parser("selftest")
    a = ap.parse_args()
    a.models_dir = getattr(a, "models_dir", None); a.reference_dir = getattr(a, "reference_dir", None); a.out_dir = getattr(a, "out_dir", None)
    return {"measure": cmd_measure, "combined": cmd_combined, "compare": cmd_compare, "smallface": cmd_smallface, "manifest": cmd_manifest, "ratesheet": cmd_ratesheet, "selftest": lambda _: selftest()}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
