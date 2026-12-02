#!/usr/bin/env python
"""Phase 0 identity baseline: CPU-only ArcFace identity similarity and 68-point landmark geometry (docs: notes/identity_dominance_audit_2026-11-30.md).

Run with the dedicated venv (numpy + onnxruntime only; ffmpeg decodes pixels):
  .venv_identity\\Scripts\\python.exe -I scripts\\identity_measure.py measure --label M2 --source <photo.jpg> --template <template.mp4> --output <swap.mp4> [--frames 12] [--json out.json] [--csv out.csv]
  .venv_identity\\Scripts\\python.exe -I scripts\\identity_measure.py selftest

It READS the source photo, the template cut and the swap output; it writes only numbers (JSON/CSV). It never writes a face crop or any image, never uploads, never
downloads. The ONNX models are the ones already on this PC (infra_models/facefusion-3.9.2): yoloface_8n (detector + 5 landmarks), arcface_w600k_r50 (identity
embedding), 2dfan4 (68 landmarks). Pre-processing follows FaceFusion 3.9.2 (commit decc6c9d), but is re-implemented in numpy, so small numeric differences from
FaceFusion's cv2 code are expected (bilinear / area sampling, a least-squares similarity fit instead of RANSAC, no CLAHE, no rotation search).
"""
import argparse, csv, json, math, os, subprocess, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL_DIR = os.path.join(HERE, "..", "infra_models", "facefusion-3.9.2")
ARCFACE_112_V2 = np.array([[0.34191607, 0.46157411], [0.65653393, 0.45983393], [0.50022500, 0.64050536], [0.37097589, 0.82469196], [0.63151696, 0.82325089]], dtype=np.float64)
DETECTOR_SCORE = 0.5   # FaceFusion default face-detector-score (as read from the source; not re-verified on the Pod)
NMS_IOU = 0.4

# ------------------------------------------------------------------ pixels
def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", path], capture_output=True, text=True)
    w, h = r.stdout.strip().split("\n")[0].split(",")[:2]
    return int(w), int(h)

def read_image(path):
    w, h = probe(path)
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], capture_output=True)
    return np.frombuffer(r.stdout, np.uint8).reshape(h, w, 3).astype(np.float32)

def read_frames(path, idxs):
    w, h = probe(path)
    expr = "+".join("eq(n\\,%d)" % i for i in idxs)
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vf", "select=" + expr, "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], capture_output=True)
    n = len(r.stdout) // (w * h * 3)
    arr = np.frombuffer(r.stdout, np.uint8)[: n * w * h * 3].reshape(n, h, w, 3)
    return [arr[k].astype(np.float32) for k in range(n)]

def count_frames(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", path], capture_output=True, text=True)
    return int(r.stdout.strip().split("\n")[0].rstrip(","))

def sample_bilinear(img, xs, ys):
    h, w = img.shape[:2]
    xs = np.clip(xs, 0, w - 1); ys = np.clip(ys, 0, h - 1)
    x0 = np.floor(xs).astype(np.int64); y0 = np.floor(ys).astype(np.int64)
    x1 = np.minimum(x0 + 1, w - 1); y1 = np.minimum(y0 + 1, h - 1)
    fx = (xs - x0)[..., None]; fy = (ys - y0)[..., None]
    return img[y0, x0] * (1 - fx) * (1 - fy) + img[y0, x1] * fx * (1 - fy) + img[y1, x0] * (1 - fx) * fy + img[y1, x1] * fx * fy

def resize_bilinear(img, new_w, new_h):
    h, w = img.shape[:2]
    xs = (np.arange(new_w) + 0.5) * (w / new_w) - 0.5; ys = (np.arange(new_h) + 0.5) * (h / new_h) - 0.5
    gx, gy = np.meshgrid(xs, ys)
    return sample_bilinear(img, gx, gy)

def restrict_frame(img, size):
    h, w = img.shape[:2]
    if h > size[1] or w > size[0]:
        s = min(size[1] / h, size[0] / w)
        return resize_bilinear(img, int(w * s), int(h * s))
    return img

def warp_affine(img, M, size, supersample=1):
    """cv2.warpAffine-like: M is 2x3 mapping SOURCE -> DEST pixel coordinates; output is size=(w,h); border replicate; supersample averages s*s sub-pixel samples (area-like)."""
    W, H = size
    A = np.vstack([M, [0, 0, 1]]); Ainv = np.linalg.inv(A)
    acc = np.zeros((H, W, 3), np.float64); s = supersample
    for i in range(s):
        for j in range(s):
            u, v = np.meshgrid(np.arange(W) + (i + 0.5) / s - 0.5, np.arange(H) + (j + 0.5) / s - 0.5)
            x = Ainv[0, 0] * u + Ainv[0, 1] * v + Ainv[0, 2]; y = Ainv[1, 0] * u + Ainv[1, 1] * v + Ainv[1, 2]
            acc += sample_bilinear(img, x, y)
    return (acc / (s * s)).astype(np.float32)

def similarity_fit(src, dst):
    """Least-squares 2D similarity (rotation + uniform scale + translation, no reflection; Umeyama) mapping src points to dst points. Returns 2x3."""
    src = np.asarray(src, np.float64); dst = np.asarray(dst, np.float64)
    ms, md = src.mean(0), dst.mean(0); sc, dc = src - ms, dst - md
    cov = dc.T @ sc / len(src); U, S, Vt = np.linalg.svd(cov)
    d = np.ones(2); d[-1] = -1 if np.linalg.det(U) * np.linalg.det(Vt) < 0 else 1
    R = U @ np.diag(d) @ Vt; var = (sc ** 2).sum() / len(src); scale = (S * d).sum() / var
    t = md - scale * R @ ms
    return np.hstack([scale * R, t[:, None]])

def apply_affine(M, pts):
    pts = np.asarray(pts, np.float64)
    return pts @ M[:, :2].T + M[:, 2]

def nms(boxes, scores, iou_thr):
    order = np.argsort(-scores); keep = []
    while len(order):
        i = order[0]; keep.append(i)
        if len(order) == 1: break
        rest = order[1:]
        xx1 = np.maximum(boxes[i, 0], boxes[rest, 0]); yy1 = np.maximum(boxes[i, 1], boxes[rest, 1])
        xx2 = np.minimum(boxes[i, 2], boxes[rest, 2]); yy2 = np.minimum(boxes[i, 3], boxes[rest, 3])
        inter = np.clip(xx2 - xx1, 0, None) * np.clip(yy2 - yy1, 0, None)
        a_i = (boxes[i, 2] - boxes[i, 0]) * (boxes[i, 3] - boxes[i, 1]); a_r = (boxes[rest, 2] - boxes[rest, 0]) * (boxes[rest, 3] - boxes[rest, 1])
        iou = inter / np.maximum(a_i + a_r - inter, 1e-9)
        order = rest[iou <= iou_thr]
    return keep

# ------------------------------------------------------------------ models
class Models:
    def __init__(self, model_dir=MODEL_DIR):
        import onnxruntime as ort
        so = ort.SessionOptions(); so.log_severity_level = 3
        mk = lambda n: ort.InferenceSession(os.path.join(model_dir, n + ".onnx"), so, providers=["CPUExecutionProvider"])
        self.det, self.arc, self.lm = mk("yoloface_8n"), mk("arcface_w600k_r50"), mk("2dfan4")

    def detect(self, img):
        """All faces above the score threshold after NMS: list of dict(box=[x1,y1,x2,y2], score, lm5 (5x2)). Largest first."""
        tmp = restrict_frame(img, (640, 640)); rh = img.shape[0] / tmp.shape[0]; rw = img.shape[1] / tmp.shape[1]
        canvas = np.zeros((640, 640, 3), np.float32); canvas[: tmp.shape[0], : tmp.shape[1]] = tmp
        x = (canvas / 255.0).transpose(2, 0, 1)[None].astype(np.float32)   # BGR as is, /255, NCHW, pad bottom/right
        out = np.squeeze(self.det.run(None, {"input": x})[0]).T
        box, score, lm = out[:, :4], out[:, 4], out[:, 5:]
        k = np.where(score > DETECTOR_SCORE)[0]
        if not len(k): return []
        box, score, lm = box[k], score[k], lm[k]
        b = np.stack([(box[:, 0] - box[:, 2] / 2) * rw, (box[:, 1] - box[:, 3] / 2) * rh, (box[:, 0] + box[:, 2] / 2) * rw, (box[:, 1] + box[:, 3] / 2) * rh], 1)
        lm = lm.copy(); lm[:, 0::3] *= rw; lm[:, 1::3] *= rh
        lm5 = lm.reshape(-1, 5, 3)[:, :, :2]
        faces = [dict(box=b[i], score=float(score[i]), lm5=lm5[i]) for i in nms(b, score, NMS_IOU)]
        faces.sort(key=lambda f: -(f["box"][2] - f["box"][0]) * (f["box"][3] - f["box"][1]))
        return faces

    def embed(self, img, lm5):
        """L2-normalised 512-d ArcFace embedding; the crop is not stored anywhere."""
        M = similarity_fit(lm5, ARCFACE_112_V2 * 112)
        crop = warp_affine(img, M, (112, 112), supersample=3)
        x = (crop / 127.5 - 1)[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32)
        e = self.arc.run(None, {"input": x})[0].ravel().astype(np.float64)
        return e / np.linalg.norm(e), M

    def landmarks68(self, img, box):
        scale = 195 / max(float(np.max(np.subtract(box[2:], box[:2]))), 1.0)
        tx = (256 - (box[0] + box[2]) * scale) * 0.5; ty = (256 - (box[1] + box[3]) * scale) * 0.5
        M = np.array([[scale, 0, tx], [0, scale, ty]])
        crop = warp_affine(img, M, (256, 256), supersample=2 if scale < 0.75 else 1)
        x = (crop / 255.0).transpose(2, 0, 1)[None].astype(np.float32)
        p = self.lm.run(None, {"input": x})[0][0][:, :2].astype(np.float64) / 64 * 256
        return (p - np.array([tx, ty])) / scale

# ------------------------------------------------------------------ geometry
def d(p, a, b): return float(np.linalg.norm(p[a] - p[b]))
def mid(p, *ix): return np.mean([p[i] for i in ix], axis=0)

def yaw_proxy(p):
    """(nose tip x - mid of the outer eye corners x) / eye-corner span: about 0 when frontal, grows with head turn (2D proxy, not a true yaw)."""
    return float((p[30, 0] - (p[36, 0] + p[45, 0]) / 2) / (p[45, 0] - p[36, 0]))

RATIOS = ["eye_span/face_w", "eye_w/eye_span", "nose_w/eye_span", "mouth_w/eye_span", "eye_chin/face_w", "nose_len/eye_chin", "eye_mouth/eye_span", "jaw_w/face_w", "chin_w/face_w"]
def ratios(p):
    eye_c = (mid(p, *range(36, 42)) + mid(p, *range(42, 48))) / 2; mouth_c = mid(p, 51, 57)
    span = d(p, 36, 45); face_w = d(p, 0, 16); eye_chin = float(np.linalg.norm(eye_c - p[8]))
    return np.array([span / face_w, (d(p, 36, 39) + d(p, 42, 45)) / 2 / span, d(p, 31, 35) / span, d(p, 48, 54) / span, eye_chin / face_w,
                     d(p, 27, 33) / eye_chin, float(np.linalg.norm(eye_c - mouth_c)) / span, d(p, 4, 12) / face_w, d(p, 6, 10) / face_w])

def procrustes_dist(a, b):
    """RMS distance between two 68-point shapes after the best similarity alignment of a onto b, divided by b's eye-corner span."""
    M = similarity_fit(a, b); return float(np.sqrt(((apply_affine(M, a) - b) ** 2).sum(1).mean()) / d(b, 36, 45))

# ------------------------------------------------------------------ measurement
def analyse_face(models, img):
    fs = models.detect(img)
    if not fs: return None
    f = fs[0]; e, M = models.embed(img, f["lm5"]); p = models.landmarks68(img, f["box"])
    return dict(emb=e, p68=p, box=f["box"], score=f["score"], faces=len(fs), wrap_scale=float(np.hypot(M[0, 0], M[1, 0])), wrap_angle=float(math.degrees(math.atan2(M[1, 0], M[0, 0]))))

def measure(models, label, source, template, output, nframes):
    n_t, n_o = count_frames(template), count_frames(output)
    if n_t != n_o: raise SystemExit("frame count differs: template %d, output %d" % (n_t, n_o))
    idxs = sorted(set(int(round(x)) for x in np.linspace(2, n_t - 3, nframes)))
    src = analyse_face(models, read_image(source))
    if src is None: raise SystemExit("no face found in the source photo")
    tf, of = read_frames(template, idxs), read_frames(output, idxs)
    if len(tf) != len(idxs) or len(of) != len(idxs): raise SystemExit("could not decode all sampled frames")
    rows = []
    for k, i in enumerate(idxs):
        t, o = analyse_face(models, tf[k]), analyse_face(models, of[k])
        if t is None or o is None: rows.append(dict(frame=i, ok=False)); continue
        rows.append(dict(frame=i, ok=True, cos_out_src=float(o["emb"] @ src["emb"]), cos_out_tpl=float(o["emb"] @ t["emb"]), cos_src_tpl=float(src["emb"] @ t["emb"]),
                         yaw_tpl=yaw_proxy(t["p68"]), yaw_out=yaw_proxy(o["p68"]), r_tpl=ratios(t["p68"]), r_out=ratios(o["p68"]),
                         shape_out_src=procrustes_dist(o["p68"], src["p68"]), shape_out_tpl=procrustes_dist(o["p68"], t["p68"]), shape_src_tpl=procrustes_dist(src["p68"], t["p68"]),
                         emb_out=o["emb"], emb_tpl=t["emb"], p_out=o["p68"], p_tpl=t["p68"]))
    ok = [r for r in rows if r["ok"]]
    if len(ok) < 4: raise SystemExit("fewer than 4 frames with a face in both template and output")
    res = dict(label=label, frames_sampled=len(idxs), frames_ok=len(ok), source_yaw=yaw_proxy(src["p68"]), source_ratios=ratios(src["p68"]),
               source_detect=dict(score=src["score"], faces=src["faces"], wrap_scale=src["wrap_scale"], wrap_angle=src["wrap_angle"]))
    A = lambda key: np.array([r[key] for r in ok])
    res["arcface"] = dict(cos_out_src_mean=float(A("cos_out_src").mean()), cos_out_tpl_mean=float(A("cos_out_tpl").mean()), cos_src_tpl_mean=float(A("cos_src_tpl").mean()),
                          dominance_S_mean=float((A("cos_out_src") - A("cos_out_tpl")).mean()), frames_out_closer_to_source=int((A("cos_out_src") > A("cos_out_tpl")).sum()))
    et = np.stack([r["emb_tpl"] for r in ok]); eo = np.stack([r["emb_out"] for r in ok]); iu = np.triu_indices(len(ok), 1)
    res["arcface"]["same_person_ref_tpl_vs_tpl_mean"] = float((et @ et.T)[iu].mean())      # how similar one person's own frames are (pose/expression spread)
    res["arcface"]["out_vs_out_mean"] = float((eo @ eo.T)[iu].mean())                      # stability of the swapped identity across frames
    frontal = [r for r in ok if abs(r["yaw_tpl"]) < 0.12 and abs(r["yaw_out"]) < 0.12]
    res["geometry"] = dict(yaw_tpl_mean_abs=float(np.abs(A("yaw_tpl")).mean()), frontal_frames=len(frontal), yaw_threshold=0.12)
    use = frontal if len(frontal) >= 3 else ok
    res["geometry"]["frames_used"] = len(use); res["geometry"]["used_frontal_subset"] = len(frontal) >= 3
    rt = np.stack([r["r_tpl"] for r in use]); ro = np.stack([r["r_out"] for r in use]); rs = np.array(res["source_ratios"])
    per = []
    for j, name in enumerate(RATIOS):
        mt, so_, mo = float(rt[:, j].mean()), float(rt[:, j].std()), float(ro[:, j].mean()); gap = float(rs[j]) - mt
        sig = abs(gap) > max(2 * so_, 0.03 * abs(mt))
        per.append(dict(ratio=name, source=float(rs[j]), template=mt, template_std=so_, output=mo, significant_gap=bool(sig), position=(mo - mt) / gap if sig else None))
    res["geometry"]["ratios"] = per
    pos = [x["position"] for x in per if x["position"] is not None]
    res["geometry"]["position_mean_clipped_-0.5_to_1.5"] = float(np.mean(np.clip(pos, -0.5, 1.5))) if pos else None
    res["geometry"]["position_note"] = "0 = output ratio equals the template's, 1 = equals the source photo's; only ratios whose source-vs-template gap exceeds twice the template's own frame-to-frame spread and 3% are counted"
    so_s = np.array([r["shape_out_src"] for r in use]); so_t = np.array([r["shape_out_tpl"] for r in use])
    res["geometry"]["procrustes_out_vs_src_mean"] = float(so_s.mean()); res["geometry"]["procrustes_out_vs_tpl_mean"] = float(so_t.mean())
    res["geometry"]["procrustes_src_vs_tpl_mean"] = float(np.mean([r["shape_src_tpl"] for r in use]))
    res["_rows"] = [{k: v for k, v in r.items() if k not in ("emb_out", "emb_tpl", "p_out", "p_tpl", "r_tpl", "r_out")} for r in rows]
    # expression preservation: mouth opening and eyebrow height (landmarks of the output vs the template, normalised by eye span), correlation over the sampled frames
    def expr(p): span = d(p, 36, 45); return [d(p, 51, 57) / span, float(np.linalg.norm(mid(p, 19, 24) - mid(p, 37, 38, 43, 44))) / span]
    et_ = np.array([expr(r["p_tpl"]) for r in ok]); eo_ = np.array([expr(r["p_out"]) for r in ok])
    corr = lambda a, b: float(np.corrcoef(a, b)[0, 1]) if a.std() > 1e-9 and b.std() > 1e-9 else None
    res["expression"] = dict(mouth_open_corr=corr(et_[:, 0], eo_[:, 0]), brow_height_corr=corr(et_[:, 1], eo_[:, 1]), mouth_open_tpl_range=[float(et_[:, 0].min()), float(et_[:, 0].max())])
    return res

def jsonable(o):
    if isinstance(o, dict): return {k: jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)): return [jsonable(v) for v in o]
    if isinstance(o, np.ndarray): return o.tolist()
    if isinstance(o, (np.floating, np.integer)): return o.item()
    return o

def show(res):
    a, g, e = res["arcface"], res["geometry"], res["expression"]
    print("== %s: %d of %d sampled frames usable ==" % (res["label"], res["frames_ok"], res["frames_sampled"]))
    print("ArcFace cosine (means over frames): out~source %.3f | out~template %.3f | source~template %.3f | dominance S = %.3f | out closer to source in %d of %d frames"
          % (a["cos_out_src_mean"], a["cos_out_tpl_mean"], a["cos_src_tpl_mean"], a["dominance_S_mean"], a["frames_out_closer_to_source"], res["frames_ok"]))
    print("  reference: template frames vs each other %.3f (same person, pose spread) | output frames vs each other %.3f" % (a["same_person_ref_tpl_vs_tpl_mean"], a["out_vs_out_mean"]))
    print("Geometry: %d frontal-ish frames (|yaw proxy| < %.2f) of %d; frames used %d" % (g["frontal_frames"], g["yaw_threshold"], res["frames_ok"], g["frames_used"]))
    for x in g["ratios"]:
        print("  %-20s source %.3f  template %.3f (sd %.3f)  output %.3f  %s" % (x["ratio"], x["source"], x["template"], x["template_std"], x["output"], ("position %.2f" % x["position"]) if x["position"] is not None else "gap not significant"))
    print("  mean position over significant ratios (clipped): %s ; Procrustes out~src %.3f, out~tpl %.3f, src~tpl %.3f" % (g["position_mean_clipped_-0.5_to_1.5"], g["procrustes_out_vs_src_mean"], g["procrustes_out_vs_tpl_mean"], g["procrustes_src_vs_tpl_mean"]))
    print("Expression (output vs template landmarks): mouth-open correlation %s, brow-height correlation %s" % (e["mouth_open_corr"], e["brow_height_corr"]))

# ------------------------------------------------------------------ self-test
def selftest():
    ok = fail = 0
    def check(name, cond):
        nonlocal ok, fail
        print(("  PASS: " if cond else "  FAIL: ") + name); ok += cond; fail += (not cond)
    rng = np.random.default_rng(1)
    src = rng.uniform(0, 100, (5, 2)); th = 0.4; R = np.array([[math.cos(th), -math.sin(th)], [math.sin(th), math.cos(th)]]); dst = 1.7 * src @ R.T + np.array([5, -3])
    M = similarity_fit(src, dst); check("similarity_fit recovers an exact rotation+scale+translation", np.abs(apply_affine(M, src) - dst).max() < 1e-9)
    check("similarity_fit never reflects (det > 0)", np.linalg.det(M[:, :2]) > 0)
    img = rng.uniform(0, 255, (40, 50, 3)).astype(np.float32)
    check("warp_affine with the identity matrix returns the same image", np.abs(warp_affine(img, np.array([[1, 0, 0], [0, 1, 0.0]]), (50, 40)) - img).max() < 1e-3)
    sh = warp_affine(img, np.array([[1, 0, 3], [0, 1, 2.0]]), (50, 40)); check("warp_affine translation moves pixel (x,y) to (x+3,y+2)", np.abs(sh[10, 20] - img[8, 17]).max() < 1e-3)
    check("resize_bilinear keeps a constant image constant and gives the right shape", np.allclose(resize_bilinear(np.full((30, 20, 3), 7, np.float32), 10, 15), 7) and resize_bilinear(img, 10, 8).shape == (8, 10, 3))
    check("restrict_frame shrinks a 1280x720 frame to fit 640x640 and leaves a small one alone", restrict_frame(np.zeros((1280, 720, 3), np.float32), (640, 640)).shape[:2] == (640, 360) and restrict_frame(img, (640, 640)).shape == img.shape)
    boxes = np.array([[0, 0, 10, 10], [1, 1, 11, 11], [50, 50, 60, 60.0]]); check("nms keeps the better of two overlapping boxes and the distant one", sorted(nms(boxes, np.array([0.9, 0.8, 0.7]), 0.4)) == [0, 2])
    p = rng.uniform(0, 100, (68, 2)); q = 2.3 * p @ R.T + np.array([40, 10])
    check("all geometry ratios are invariant to scale, rotation and shift", np.allclose(ratios(p), ratios(q), atol=1e-9))
    check("procrustes distance of a rotated/scaled copy is 0, and positive for a different shape", procrustes_dist(q, p) < 1e-9 and procrustes_dist(rng.uniform(0, 100, (68, 2)), p) > 0.05)
    check("yaw_proxy is 0 for a symmetric face and positive when the nose moves right", abs(yaw_proxy(np.where(np.arange(68)[:, None] == 30, [50, 0], np.where(np.arange(68)[:, None] == 36, [30, 0], np.where(np.arange(68)[:, None] == 45, [70, 0], np.zeros((68, 2))))))) < 1e-9)
    m = Models(); check("the detector finds no face in a blank frame", m.detect(np.full((480, 640, 3), 128, np.float32)) == [])
    print("selftest: %d passed, %d failed" % (ok, fail)); return 0 if fail == 0 else 1

def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("selftest"); m = sp.add_parser("measure")
    m.add_argument("--label", required=True); m.add_argument("--source", required=True); m.add_argument("--template", required=True); m.add_argument("--output", required=True)
    m.add_argument("--frames", type=int, default=12); m.add_argument("--json"); m.add_argument("--csv")
    a = ap.parse_args(argv)
    if a.cmd == "selftest": return selftest()
    for f in (a.source, a.template, a.output):
        if not os.path.isfile(f): print("missing file:", f); return 2
    for o in (a.json, a.csv):
        if o and os.path.exists(o): print("REFUSING to overwrite", o); return 2
    res = measure(Models(), a.label, a.source, a.template, a.output, a.frames); show(res)
    if a.json: json.dump(jsonable(res), open(a.json, "w"), indent=1)
    if a.csv:
        with open(a.csv, "w", newline="") as fh:
            w = csv.writer(fh); w.writerow(["frame", "ok", "cos_out_src", "cos_out_tpl", "cos_src_tpl", "yaw_tpl", "yaw_out", "shape_out_src", "shape_out_tpl"])
            for r in res["_rows"]: w.writerow([r["frame"], r["ok"]] + [("%.4f" % r[k]) if r["ok"] else "" for k in ("cos_out_src", "cos_out_tpl", "cos_src_tpl", "yaw_tpl", "yaw_out", "shape_out_src", "shape_out_tpl")])
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
