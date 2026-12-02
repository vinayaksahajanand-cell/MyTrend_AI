#!/usr/bin/env python
"""CPU-only delivery encodes (H.264, 2-pass target bitrate) with quality metrics against the master.

Masters are never modified or overwritten. Delivery copies get new names in a separate folder.
Metrics (ffmpeg libvmaf, built-in model): VMAF, PSNR (Y) and SSIM, on the whole frame AND on a face-area crop
(fixed crop from the template's face map: spans of the detected boxes, padded). VMAF ~95+ is generally treated as
visually near-identical; it is a proxy, the final judgement is yours (see the review sheets).

usage:
  py -3.12 -I scripts/make_delivery.py test  <out_csv>                    # 2 masters x several bitrates, to a temp folder
  py -3.12 -I scripts/make_delivery.py final <out_dir> <mbps_1080> <mbps_720> <out_csv>   # all 8 masters -> out_dir
Refuses to overwrite existing CSV files or delivery files.
"""
import csv, glob, json, os, re, shutil, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MASTERS = sorted(glob.glob(os.path.join(ROOT, "out", "session5", "s*_B_*.mp4")))


def sh(cmd, cwd=None):
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd)
    if r.returncode != 0:
        raise RuntimeError("cmd failed: %s\n%s" % (" ".join(cmd[:6]), r.stderr[-400:]))
    return r


def face_crop(stem, w, h):
    """Fixed crop (w,h,x,y) covering where the face appears, from the 1080p face map (scaled to this video)."""
    mp = os.path.join(ROOT, "notes", "face_maps", re.sub(r"_720$", "_1080", stem) + ".json")
    boxes = list(json.load(open(mp))["bbox"].values())
    def pct(vals, p):
        s = sorted(vals); return s[int(p * (len(s) - 1))]
    x1 = pct([b[0] for b in boxes], 0.05) - 40; x2 = pct([b[2] for b in boxes], 0.95) + 40
    y1 = pct([b[1] for b in boxes], 0.05) - 40; y2 = pct([b[3] for b in boxes], 0.95) + 40
    x1, y1 = max(0, x1), max(0, y1); x2, y2 = min(1080, x2), min(1920, y2)
    k = w / 1080.0
    cw, ch, cx, cy = [int(round(v * k / 2.0)) * 2 for v in (x2 - x1, y2 - y1, x1, y1)]
    return cw, ch, cx, cy


def encode(master, out, mbps):
    tmp = tempfile.mkdtemp()
    try:
        common = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", master, "-an", "-c:v", "libx264",
                  "-preset", "slow", "-profile:v", "high", "-b:v", "%dk" % int(mbps * 1000),
                  "-maxrate", "%dk" % int(mbps * 1500), "-bufsize", "%dk" % int(mbps * 2000), "-pix_fmt", "yuv420p"]
        sh(common + ["-pass", "1", "-f", "null", os.devnull], cwd=tmp)
        sh(common + ["-pass", "2", "-movflags", "+faststart", os.path.abspath(out)], cwd=tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def metrics(delivery, master, crop=None):
    tmp = tempfile.mkdtemp()
    try:
        pre = ""
        if crop:
            cw, ch, cx, cy = crop
            pre = "[0:v]crop=%d:%d:%d:%d[a];[1:v]crop=%d:%d:%d:%d[b];[a][b]" % (cw, ch, cx, cy, cw, ch, cx, cy)
        else:
            pre = "[0:v][1:v]"
        vf = pre + "libvmaf=log_fmt=json:log_path=m.json:n_threads=8:feature='name=psnr|name=float_ssim'"
        sh(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", os.path.abspath(delivery), "-i", os.path.abspath(master),
            "-lavfi", vf, "-f", "null", "-"], cwd=tmp)
        j = json.load(open(os.path.join(tmp, "m.json")))["pooled_metrics"]
        return j["vmaf"]["mean"], j["psnr_y"]["mean"], j["float_ssim"]["mean"], j["vmaf"]["min"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run(items, out_dir, out_csv, tag):
    if os.path.exists(out_csv):
        print("REFUSING: %s exists" % out_csv); sys.exit(2)
    os.makedirs(out_dir, exist_ok=True)
    rows = []
    for master, mbps in items:
        base = os.path.basename(master)[:-4]
        out = os.path.join(out_dir, "%s_%s_%gM.mp4" % (base, tag, mbps)) if tag == "test" else os.path.join(out_dir, base + "_delivery.mp4")
        if os.path.exists(out):
            print("SKIP (exists):", out); continue
        stem = re.match(r"s\d+_B_(.+)", base).group(1)
        probe = json.loads(sh(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                               "-of", "json", master]).stdout)["streams"][0]
        w, h = probe["width"], probe["height"]
        t0 = time.time(); encode(master, out, mbps); enc_s = time.time() - t0
        wv, wp, ws, wmin = metrics(out, master)
        fv, fp, fs, fmin = metrics(out, master, face_crop(stem, w, h))
        ms, ds = os.path.getsize(master), os.path.getsize(out)
        dur = float(sh(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", out]).stdout)
        row = [base, "%dx%d" % (w, h), mbps, ms, ds, "%.1f" % (ms / ds), "%.2f" % (ds * 8 / dur / 1e6), "%.1f" % enc_s,
               "%.2f" % wv, "%.2f" % wmin, "%.2f" % wp, "%.4f" % ws, "%.2f" % fv, "%.2f" % fmin, "%.2f" % fp, "%.4f" % fs]
        rows.append(row)
        print(" | ".join(str(x) for x in row), flush=True)
    new = not os.path.exists(out_csv)
    with open(out_csv, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["master", "size", "target_mbps", "master_bytes", "delivery_bytes", "size_ratio", "actual_mbps",
                    "encode_seconds", "vmaf_whole_mean", "vmaf_whole_min_frame", "psnr_y_whole", "ssim_whole",
                    "vmaf_face_mean", "vmaf_face_min_frame", "psnr_y_face", "ssim_face"])
        w.writerows(rows)
    print("wrote", out_csv)


def main():
    if len(sys.argv) < 3:
        print(__doc__); sys.exit(2)
    mode = sys.argv[1]
    if mode == "test":
        pick = [m for m in MASTERS if os.path.basename(m) in ("s6_B_female02_1080.mp4", "s2_B_male02_1080.mp4", "s6_B_female02_720.mp4")]
        items = []
        for m in pick:
            rates = (4, 6) if m.endswith("720.mp4") else (6, 8, 10)
            items += [(m, r) for r in rates]
        d = os.path.join(tempfile.gettempdir(), "mytrend_delivery_test")
        run(items, d, sys.argv[2], "test")
        print("test encodes in", d)
    elif mode == "final":
        out_dir, m1080, m720, out_csv = sys.argv[2], float(sys.argv[3]), float(sys.argv[4]), sys.argv[5]
        items = [(m, m720 if m.endswith("_720.mp4") else m1080) for m in MASTERS]
        run(items, out_dir, out_csv, "final")
    else:
        print(__doc__); sys.exit(2)


if __name__ == "__main__":
    main()
