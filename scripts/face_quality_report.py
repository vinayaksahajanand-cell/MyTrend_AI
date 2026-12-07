#!/usr/bin/env python
"""Face detail of swap OUTPUTS compared with their TEMPLATE, as numbers only (CPU; numpy + onnxruntime + ffmpeg). Built for the solo enhancer variant test (docs/ENHANCER_VARIANT_TEST.md).
Run with the dedicated venv (the same one as scripts/identity_measure.py):
  .venv_identity\\Scripts\\python.exe -I scripts\\face_quality_report.py --template T.mp4 [--frames 12] [--csv out.csv] NAME=output.mp4 [NAME=output.mp4 ...]
For N evenly spaced frames the largest face of the TEMPLATE is found (yoloface_8n from infra_models/); inside that box, and inside a same-sized background strip, the output is compared with the template:
  edge ratio       mean gradient (Sobel-like) energy of the output / of the template        1.00 = same overall sharpness
  detail ratio     variance of the Laplacian (fine texture: pores, hair) output / template   1.00 = same fine detail; below about 0.92 the face looks softer than the footage, above about 1.15 it is over-sharpened
  background       edge ratio of a strip away from the face: about 1.0 means the video encoding itself did not soften anything
  face size        the template face in pixels (the swapper works at 256 px; a face much larger than that loses detail)
It reads ONLY the template and the outputs (no source photo), prints numbers, and writes nothing except the optional CSV. Edge energy rewards texture: it is not a quality score and does not
replace looking at the video. Verdict words: SOFT (detail < 0.92), OVER-SHARP (detail > 1.15 or edge > 1.10), CLOSE (otherwise)."""
import argparse, csv, os, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)                      # -I does not add the script folder
import identity_measure as im                 # noqa: E402  (detector, frame reader)

SOFT, OVER_DETAIL, OVER_EDGE = 0.92, 1.15, 1.10


def gray(img):
    return img[:, :, 0] * 0.114 + img[:, :, 1] * 0.587 + img[:, :, 2] * 0.299


def edge_energy(g):
    gx = np.abs(np.diff(g, axis=1))[:-1, :]; gy = np.abs(np.diff(g, axis=0))[:, :-1]
    return float(np.mean(np.sqrt(gx ** 2 + gy ** 2)))


def lap_var(g):
    lap = -4 * g[1:-1, 1:-1] + g[:-2, 1:-1] + g[2:, 1:-1] + g[1:-1, :-2] + g[1:-1, 2:]
    return float(np.var(lap))


def verdict(edge, detail):
    if detail < SOFT:
        return "SOFT"
    if detail > OVER_DETAIL or edge > OVER_EDGE:
        return "OVER-SHARP"
    return "CLOSE"


def boxes_for(models, template, idx):
    """(frame list, template frames, boxes) for the frames in which the template has a detectable face of at least 16 px."""
    T = im.read_frames(template, idx)
    out = []
    for k, t in enumerate(T):
        faces = models.detect(t)
        if faces:
            h, w = t.shape[:2]
            x1, y1, x2, y2 = [int(round(v)) for v in faces[0]["box"]]
            x1, y1, x2, y2 = max(0, x1), max(0, y1), min(w, x2), min(h, y2)
            if x2 - x1 >= 16 and y2 - y1 >= 16:
                out.append((k, (x1, y1, x2, y2)))
    return T, out


def measure(models, template, output, nframes):
    n = min(im.count_frames(template), im.count_frames(output))
    idx = [int(round(i * (n - 1) / max(nframes - 1, 1))) for i in range(nframes)]
    T, found = boxes_for(models, template, idx)
    O = im.read_frames(output, idx)
    rows = []
    for k, (x1, y1, x2, y2) in found:
        t, o = T[k], O[k]
        h, w = t.shape[:2]
        gt, go = gray(t[y1:y2, x1:x2]), gray(o[y1:y2, x1:x2])
        bx = 0 if x1 > w // 2 else w - (x2 - x1)
        by = max(0, min(h - (y2 - y1), y1))
        bt, bo = gray(t[by:by + (y2 - y1), bx:bx + (x2 - x1)]), gray(o[by:by + (y2 - y1), bx:bx + (x2 - x1)])
        rows.append(dict(frame=idx[k], face_w=x2 - x1, face_h=y2 - y1, edge=edge_energy(go) / max(edge_energy(gt), 1e-9), detail=lap_var(go) / max(lap_var(gt), 1e-9),
                         background=edge_energy(bo) / max(edge_energy(bt), 1e-9)))
    return rows


def summarise(name, rows):
    if not rows:
        return dict(name=name, frames=0, face_w=0, face_h=0, edge=0, detail=0, detail_min=0, detail_max=0, background=0, verdict="NO FACE FOUND")
    m = lambda key: float(np.mean([r[key] for r in rows]))
    d = [r["detail"] for r in rows]
    return dict(name=name, frames=len(rows), face_w=m("face_w"), face_h=m("face_h"), edge=m("edge"), detail=m("detail"), detail_min=min(d), detail_max=max(d), background=m("background"), verdict=verdict(m("edge"), m("detail")))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="face_quality_report.py")
    ap.add_argument("--template", required=True); ap.add_argument("--frames", type=int, default=12); ap.add_argument("--csv")
    ap.add_argument("videos", nargs="+", help="NAME=output.mp4")
    a = ap.parse_args(argv)
    if not os.path.isfile(a.template) or not 3 <= a.frames <= 60:
        print("template missing or --frames not in 3..60"); return 2
    pairs = []
    for v in a.videos:
        name, _, path = v.partition("=")
        if not name or not os.path.isfile(path):
            print("bad or missing video: %s (use NAME=file.mp4)" % v); return 2
        pairs.append((name, path))
    models = im.Models()
    summ = [summarise(n, measure(models, a.template, p, a.frames)) for n, p in pairs]
    print("%-22s %6s %12s %10s %10s %13s %11s  %s" % ("video", "frames", "face px", "edge", "detail", "detail min-max", "background", "verdict"))
    for s in summ:
        print("%-22s %6d %5.0f x %-5.0f %10.2f %10.2f %6.2f-%-6.2f %11.2f  %s" % (s["name"], s["frames"], s["face_w"], s["face_h"], s["edge"], s["detail"], s["detail_min"], s["detail_max"], s["background"], s["verdict"]))
    print("(ratios are output / template inside the template's face box; target: detail about 1.00 and edge not above 1.10; the background column should stay near 1.0)")
    if a.csv:
        if os.path.exists(a.csv):
            print("refusing to overwrite " + a.csv); return 2
        with open(a.csv, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(summ[0])); w.writeheader(); w.writerows(summ)
    return 0


if __name__ == "__main__":
    sys.exit(main())
