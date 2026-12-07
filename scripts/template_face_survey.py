#!/usr/bin/env python
"""Face suitability survey of existing TEMPLATE videos, as numbers only (CPU; numpy + onnxruntime + ffmpeg). Read-only: it reads the videos you name, prints a table and writes nothing
(optional --csv). It never touches a source photo. Built to choose the solo template for the next real GPU test (docs/REAL_SOLO_READINESS.md section 5).
  .venv_identity\\Scripts\\python.exe -I scripts\\template_face_survey.py [--frames 24] [--csv out.csv] NAME=video.mp4 [NAME=video.mp4 ...]
Per template, over N evenly spaced frames (yoloface_8n from infra_models/, the detector FaceFusion uses; 5 landmarks per face):
  faces            how many frames have exactly one face / none / several (the swap needs exactly the intended face in every frame)
  face h px        height of the largest face box (median, min); the swapper works at 256 px: a face far above that loses detail, a face below about 150 px has too little to work with
  face % height    face height as a share of the frame height
  frontal          share of frames where the head is near frontal: |nose offset from the eye midpoint| / eye span < 0.22 and the eye line within 12 degrees of horizontal (a 2D proxy, not a true pose)
  score            detector confidence (median, min): low values mean blur, occlusion or an odd angle
  light            median luma inside the face box (target 70..190), the share of face pixels clipped (>=250) or crushed (<=8), and the left/right luma difference (flat light is near 0)
  border           frames where the face box touches the frame edge or the baked-label corner (a face cut by the frame is the hardest case)
  steady           min/max face height across the sampled frames (1.00 = constant size; low = the face moves toward or away from the camera)
  detail@256       variance of the Laplacian of the face resized to the swapper's 256 px height: how much fine texture the FOOTAGE itself offers at that size (a soft, low-bitrate source stays soft)
A 'fit' score (0..100) combines them for ranking only; it does not replace looking at the video."""
import argparse, csv, os, subprocess, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import identity_measure as im   # noqa: E402  (detector and frame reader)


def info(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,width,height,r_frame_rate,nb_frames,duration", "-of", "csv=p=0", path], capture_output=True, text=True)
    v = [l.split(",") for l in r.stdout.strip().splitlines() if l]
    video = next((x for x in v if x[0] == "video"), None); has_audio = any(x[0] == "audio" for x in v)
    return video, has_audio


def survey(models, path, nframes, label_region=None):
    w, h = im.probe(path)
    total = im.count_frames(path)
    idxs = sorted({int(round(i * (total - 1) / max(1, nframes - 1))) for i in range(nframes)})
    frames = im.read_frames(path, idxs)
    rows = []
    for img in frames:
        fs = models.detect(img)
        rec = dict(n=len(fs))
        if fs:
            f = fs[0]; x1, y1, x2, y2 = [float(v) for v in f["box"]]
            fh = y2 - y1; lm = f["lm5"]                         # order: left eye, right eye, nose, left mouth, right mouth
            eye_mid = (lm[0] + lm[1]) / 2; span = max(1e-6, float(np.linalg.norm(lm[1] - lm[0])))
            yaw = abs(float(lm[2][0] - eye_mid[0])) / span; roll = abs(float(np.degrees(np.arctan2(lm[1][1] - lm[0][1], lm[1][0] - lm[0][0]))))
            xa, ya, xb, yb = max(0, int(x1)), max(0, int(y1)), min(w, int(x2)), min(h, int(y2))
            g = img[ya:yb, xa:xb, :] @ np.array([0.114, 0.587, 0.299], np.float32) if yb > ya and xb > xa else np.zeros((1, 1))
            mid_x = g.shape[1] // 2
            crop = img[ya:yb, xa:xb, :]
            sz = im.resize_bilinear(crop, max(8, int(round(crop.shape[1] * 256.0 / max(1, crop.shape[0])))), 256) if crop.shape[0] > 8 and crop.shape[1] > 8 else crop     # the face at the swapper's 256 px height
            gg = sz @ np.array([0.114, 0.587, 0.299], np.float32)
            lap = gg[1:-1, 1:-1] * 4 - gg[:-2, 1:-1] - gg[2:, 1:-1] - gg[1:-1, :-2] - gg[1:-1, 2:]
            border = x1 <= 2 or y1 <= 2 or x2 >= w - 2 or y2 >= h - 2
            if label_region:
                lx, ly, lw, lh = label_region; border = border or not (x2 < lx or x1 > lx + lw or y2 < ly or y1 > ly + lh)
            rec.update(fh=fh, score=f["score"], frontal=bool(yaw < 0.22 and roll < 12.0), luma=float(np.median(g)), clip=float((g >= 250).mean()), crush=float((g <= 8).mean()),
                       lr=abs(float(g[:, :mid_x].mean() - g[:, mid_x:].mean())) if g.shape[1] > 3 else 0.0, border=bool(border), lapvar=float(lap.var()) if lap.size else 0.0)
        rows.append(rec)
    one = [r for r in rows if r["n"] == 1]; got = [r for r in rows if r["n"] >= 1 and "fh" in r]
    fhs = np.array([r["fh"] for r in got]) if got else np.array([0.0])
    out = dict(frames=total, sampled=len(rows), one=len(one), none=sum(r["n"] == 0 for r in rows), multi=sum(r["n"] > 1 for r in rows), w=w, h=h,
               fh_med=float(np.median(fhs)), fh_min=float(fhs.min()), fh_pct=float(np.median(fhs)) / h * 100,
               frontal=sum(r.get("frontal", False) for r in got) / max(1, len(rows)), score_med=float(np.median([r["score"] for r in got])) if got else 0.0, score_min=float(min([r["score"] for r in got])) if got else 0.0,
               luma=float(np.median([r["luma"] for r in got])) if got else 0.0, clip=float(np.mean([r["clip"] for r in got])) if got else 0.0, crush=float(np.mean([r["crush"] for r in got])) if got else 0.0,
               lr=float(np.median([r["lr"] for r in got])) if got else 0.0, border=sum(r.get("border", False) for r in got), steady=float(fhs.min() / fhs.max()) if got and fhs.max() > 0 else 0.0, detail256=float(np.median([r["lapvar"] for r in got])) if got else 0.0)
    f = 0.0                                                    # ranking score, weights chosen for the stated goal: one clear, large, frontal, well-lit, unoccluded face in EVERY frame
    f += 30 * out["one"] / len(rows)
    f += 20 * min(1.0, out["fh_min"] / 300.0)                  # at least ~300 px tall in the worst frame
    f += 15 * out["frontal"]
    f += 10 * min(1.0, out["score_min"] / 0.8)
    f += 10 * (1.0 if 70 <= out["luma"] <= 190 else 0.5 if 50 <= out["luma"] <= 210 else 0.0) * (1.0 - min(1.0, (out["clip"] + out["crush"]) * 5))
    f += 10 * (1.0 - min(1.0, out["border"] / max(1, len(got))))
    f += 5 * out["steady"]
    out["fit"] = round(f, 1)
    return out


def main(argv):
    ap = argparse.ArgumentParser(); ap.add_argument("--frames", type=int, default=24); ap.add_argument("--csv"); ap.add_argument("--label", default="670,1768,378,120", help="label region x,y,w,h of 1080x1920 templates ('' = none)")
    ap.add_argument("items", nargs="+"); a = ap.parse_args(argv)
    models = im.Models(); res = []
    hdr = "%-34s %6s %9s %-11s %6s %5s %6s %7s %5s %6s %5s %5s %6s %6s %8s" % ("template", "frames", "WxH", "faces 1/0/2+", "h med", "h min", "% hgt", "frontal", "score", "light", "clip%", "L-R", "border", "steady", "detail@256")
    print(hdr + "  fit")
    for it in a.items:
        name, _, path = it.partition("=")
        lab = tuple(int(v) for v in a.label.split(",")) if a.label else None
        w, h = im.probe(path); r = survey(models, path, a.frames, lab if (w, h) == (1080, 1920) else None); r["name"] = name; res.append(r)
        print("%-34s %6d %4dx%-4d %3d/%d/%-3d %6.0f %5.0f %5.1f%% %6.0f%% %5.2f %6.0f %5.1f %5.1f %6d %6.2f %8.0f  %5.1f" % (name, r["frames"], r["w"], r["h"], r["one"], r["none"], r["multi"], r["fh_med"], r["fh_min"], r["fh_pct"], r["frontal"] * 100,
              r["score_med"], r["luma"], (r["clip"] + r["crush"]) * 100, r["lr"], r["border"], r["steady"], r["detail256"], r["fit"]))
    if a.csv:
        with open(a.csv, "w", newline="") as fh:
            wr = csv.DictWriter(fh, fieldnames=list(res[0].keys())); wr.writeheader(); wr.writerows(res)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
