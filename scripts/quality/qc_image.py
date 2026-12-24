"""Runs INSIDE the worker image (FaceFusion interpreter). CPU only. Reads videos and photos, writes only JSON and PNG into its out folder. Written 2026-12-18.

  python qc_image.py scan  <job.json>     face scan of ONE video (template or output): boxes, detector scores, head-turn proxy per scanned frame
  python qc_image.py check <job.json>     the quality checks of one OUTPUT against its TEMPLATE and the photos -> result JSON + (for FAIL / NEEDS VISUAL REVIEW) a contact sheet

Mounts (set by batch_scan.py): /repo = the scripts folder (read only), /work = a writable folder, and the folders that hold the videos and photos (any path in the job file).
This is the generalised form of out/facefusion_quality_v9/confirm015_check.py: no template name, no frame number, no photo name is written into it. What the old K criteria became:
  K9 FACES, K8 ORIGINAL, K13 IDENTITY (+ WRONG_PERSON), K11 CONTAMINATION (corrected by what the customer's own photo looks like), K12 FLICKER, K10 CONTACT (contact sheet).

job.json for scan:  {"video", "out", "score": 0.15, "stride": 2, "persons": 2}
job.json for check: {"template", "output", "baseline": null, "photos": [p1, p2], "photo_person": [0, 1], "persons": 2, "category", "score": 0.15, "stride": 2, "offset": 0,
                     "template_scan": "<cache json>", "thresholds": {...}, "out_dir", "label", "sheet": "auto" | "always" | "never", "max_sheet": 12}
Pixel metrics run on EVERY frame; face detection and identity run on every `stride`-th frame (a scanned frame stands for `stride` frames in the counts)."""
import json
import math
import os
import sys
import time

import cv2
import numpy as np

sys.path.insert(0, "/repo")
sys.path.insert(0, "/repo/quality")
import quality_core as qc  # noqa: E402
from count_faces import init_facefusion  # noqa: E402


SCAN_VERSION = 2          # 2: rows carry the mouth point (contact = mouths close)


def jload(path):
    with open(path) as f:
        return json.load(f)


def jdump(obj, path):
    with open(path, "w") as f:
        json.dump(obj, f)


def mouth_point(face):
    """Centre of the two mouth corners (FaceFusion 5-point landmarks 3 and 4), or None."""
    try:
        lm = np.array(face.landmark_set["5"], float)
        return [float((lm[3][0] + lm[4][0]) / 2.0), float((lm[3][1] + lm[4][1]) / 2.0)]
    except Exception:  # noqa: BLE001
        return None


def yaw_proxy(face):
    """Nose offset from the eye midpoint over the eye distance from FaceFusion's 5 landmarks (0 = frontal, about 0.5 = three quarters, 0.8 or more = profile). None if missing."""
    try:
        lm = np.array(face.landmark_set["5"], float)
        le, re, nose = lm[0], lm[1], lm[2]
        return float((nose[0] - (le[0] + re[0]) / 2.0) / max(1e-6, abs(re[0] - le[0])))
    except Exception:  # noqa: BLE001
        return None


def scan_video(path, score, stride, gm, face_store, first=0, last=None):
    cap = cv2.VideoCapture(path)
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    rows, t0, n, scanned = [], time.time(), 0, 0
    while True:
        ok, F = cap.read()
        if not ok:
            break
        if n % stride == 0 and n >= first and (last is None or n <= last):
            face_store.clear_faces()
            fs = gm([F])
            scanned += 1
            rows.append({"frame": n, "faces": [{"box": [float(v) for v in f.bounding_box], "det": round(float(f.score_set["detector"]), 3), "yaw": yaw_proxy(f), "mouth": mouth_point(f)} for f in fs]})
        n += 1
    cap.release()
    return {"version": SCAN_VERSION, "video": path, "frames": n, "declared_frames": total, "width": w, "height": h, "stride": stride, "score": score, "first": first, "last": last, "rows": rows,
            "sec_per_scanned_frame": round((time.time() - t0) / max(1, scanned), 2)}


def cmd_scan(job):
    gm, face_store = init_facefusion(job.get("score", 0.15), "cpu")
    doc = scan_video(job["video"], job.get("score", 0.15), job.get("stride", 2), gm, face_store)
    doc["features"] = qc.summarize_scan(doc["rows"], doc["width"], doc["height"], job.get("persons", 1), job.get("stride", 2))
    os.makedirs(os.path.dirname(job["out"]), exist_ok=True)
    jdump(doc, job["out"])
    print("scan done: %d frames, %d scanned, %.2f s per scanned frame, features %s" % (doc["frames"], len(doc["rows"]), doc["sec_per_scanned_frame"], json.dumps(doc["features"])), flush=True)


# ------------------------------------------------------------------------------------------------ pixel metrics
def inner(box, shape, mx=0.15):
    x1, y1, x2, y2 = box
    w = x2 - x1
    return [max(0, int(x1 + mx * w)), max(0, int(y1)), min(shape[1], int(x2 - mx * w)), min(shape[0], int(y2))]


def changed_share(F, O, box):
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    a, b, c, d = int(y1 + .15 * h), int(y2 - .15 * h), int(x1 + .15 * w), int(x2 - .15 * w)
    if b <= a or d <= c:
        return 0.0
    return float((np.abs(F[a:b, c:d].astype(np.int16) - O[a:b, c:d].astype(np.int16)).max(axis=2) > 12).mean())


def lower(box, shape):
    x1, y1, x2, y2 = box
    h, w = y2 - y1, x2 - x1
    return max(0, int(y1 + .6 * h)), min(shape[0], int(y2)), max(0, int(x1 + .15 * w)), min(shape[1], int(x2 - .15 * w))


def gray(im, r):
    return cv2.cvtColor(im[r[0]:r[1], r[2]:r[3]], cv2.COLOR_BGR2GRAY).astype(np.int16)


def cosine(a, b):
    a, b = np.array(a, float), np.array(b, float)
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))


def box_at(tracks_by_frame, scanned, t):
    """tracked template boxes of the latest scanned frame at or before t."""
    k = None
    for f in scanned:
        if f <= t:
            k = f
        else:
            break
    return tracks_by_frame[k] if k is not None else None


def photo_face(path, gm, face_store):
    im = cv2.imread(path)
    if im is None:
        raise SystemExit("cannot read photo: " + path)
    face_store.clear_faces()
    fs = gm([im])
    if not fs:
        return None
    fs = sorted(fs, key=lambda f: -(f.bounding_box[2] - f.bounding_box[0]) * (f.bounding_box[3] - f.bounding_box[1]))
    f = fs[0]
    r = lower([float(v) for v in f.bounding_box], im.shape)
    g = gray(im, r)
    return {"emb": np.array(f.embedding_norm, float), "dark": float((g < 90).mean()) if g.size else 0.0}


def grade(status_list):
    if qc.FAIL in status_list:
        return qc.FAIL
    if qc.REVIEW in status_list:
        return qc.REVIEW
    return qc.PASS if status_list else qc.NA


def cmd_check(job):
    th = qc.merge_thresholds(qc.DEFAULT_THRESHOLDS, job.get("thresholds"))
    persons, stride, score, offset = job["persons"], job.get("stride", 2), job.get("score", 0.15), job.get("offset", 0)
    out_dir = job["out_dir"]
    os.makedirs(out_dir, exist_ok=True)
    gm, face_store = init_facefusion(score, "cpu")
    # photos
    photos = []
    for p in job.get("photos", []):
        photos.append(photo_face(p, gm, face_store))
    p2p = job.get("photo_person") or ([0] if persons == 1 else [0, 1])
    person_photo = {k: i for i, k in enumerate(p2p) if i < len(photos)}          # person -> photo index
    # template scan (cached by the caller)
    cache = job["template_scan"]
    cv = cv2.VideoCapture(job["output"])
    need_first, need_last = offset, offset + int(cv.get(cv2.CAP_PROP_FRAME_COUNT)) - 1          # the template frames the output covers (an excerpt needs only those)
    cv.release()
    ts = jload(cache) if os.path.exists(cache) else None
    if ts is None or ts.get("version") != SCAN_VERSION or ts.get("stride") != stride or ts.get("score") != score or (ts.get("first") or 0) > need_first or (ts.get("last") is not None and ts["last"] < need_last):
        ts = scan_video(job["template"], score, stride, gm, face_store, need_first, need_last)
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        jdump(ts, cache)
    rows = ts["rows"]
    tracks_all = qc.track_people(rows, persons)
    scanned_t = [r["frame"] for r in rows]
    by_frame = {r["frame"]: tracks_all[i] for i, r in enumerate(rows)}
    tpl_faces = {r["frame"]: sum(1 for f in r["faces"] if f["det"] >= score) for r in rows}
    tpl_rows = {r["frame"]: r["faces"] for r in rows}
    contact_by_frame = {r["frame"]: bool(persons == 2 and qc.row_contact(r)) for r in rows}
    # pixel + face metrics over the output
    capT, capO = cv2.VideoCapture(job["template"]), cv2.VideoCapture(job["output"])
    capT.set(cv2.CAP_PROP_POS_FRAMES, offset)
    capB = cv2.VideoCapture(job["baseline"]) if job.get("baseline") else None
    N = int(capO.get(cv2.CAP_PROP_FRAME_COUNT))
    series, prevres, prevb, t0, nscan = [], None, None, time.time(), 0
    t = 0
    while True:
        okT, T = capT.read()
        okO, F = capO.read()
        if not (okT and okO):
            break
        Tn = t + offset
        boxes = box_at(by_frame, scanned_t, Tn)
        rec = {"t": t, "T": Tn}
        res = F.astype(np.int16) - T.astype(np.int16)
        rec["flicker"] = None if prevres is None else round(float(np.abs(res - prevres).mean()), 3)
        prevres = res
        if capB is not None:
            okB, B = capB.read()
            if okB:
                rb = B.astype(np.int16) - T.astype(np.int16)
                rec["flicker_base"] = None if prevb is None else round(float(np.abs(rb - prevb).mean()), 3)
                prevb = rb
        if boxes:
            rec["orig_share"] = [round(changed_share(F, T, b), 3) for b in boxes]
            nd, od = [], []
            for b in boxes:
                r = lower(b, F.shape)
                gF, gT = gray(F, r), gray(T, r)
                nd.append(round(float(((gF < gT - 35) & (gF < 90)).mean()), 4) if gF.size else 0.0)
                od.append(round(float((gF < 90).mean()) if gF.size else 0.0, 4))
            rec["new_dark"], rec["out_dark"] = nd, od
            rec["contact"] = bool(box_at(contact_by_frame, scanned_t, Tn))
        if Tn % stride == 0 and boxes:
            face_store.clear_faces()
            fs = gm([F])
            nscan += 1
            rec["scanned"] = True
            rec["faces_out"] = len(fs)
            rec["faces_tpl"] = tpl_faces.get(Tn, 0)
            rec["visible"] = [any(qc.iou(f["box"], b) >= 0.3 for f in tpl_rows.get(Tn, [])) for b in boxes]
            own, oth, matched = [], [], []
            for k, b in enumerate(boxes):
                best, bi = None, 0.0
                for f in fs:
                    i = qc.iou([float(v) for v in f.bounding_box], b)
                    if i > bi:
                        best, bi = f, i
                if best is None or bi < 0.3 or k not in person_photo or photos[person_photo[k]] is None:
                    own.append(None), oth.append(None), matched.append(best is not None and bi >= 0.3)
                    continue
                e = best.embedding_norm
                own.append(round(cosine(e, photos[person_photo[k]]["emb"]), 3))
                other = [i for i in range(len(photos)) if i != person_photo[k] and photos[i] is not None]
                oth.append(round(cosine(e, photos[other[0]]["emb"]), 3) if other else None)
                matched.append(True)
            rec["cos_own"], rec["cos_other"], rec["matched"] = own, oth, matched
        series.append(rec)
        t += 1
    for c in (capT, capO) + ((capB,) if capB else ()):
        c.release()
    sec = (time.time() - t0) / max(1, nscan)

    # ------------------------------------------------------------------ checks
    total = len(series)
    sc = [r for r in series if r.get("scanned")]
    checks = {}
    # FACES
    miss = [r["T"] for r in sc if r["faces_out"] < min(persons, r["faces_tpl"])]
    tpl_any = sum(1 for r in sc if r["faces_tpl"] > 0)
    if not sc or tpl_any == 0:
        checks["FACES"] = {"status": qc.REVIEW, "value": "no face found in the template scan", "frames": [], "note": "cannot compare faces"}
    else:
        n_est = len(miss) * stride
        checks["FACES"] = {"status": qc.grade_frames(n_est, total, th["faces"]["pass"], th["faces"]["fail"]), "value": "%d frames with fewer faces than people (%d scanned)" % (n_est, len(sc)),
                           "frames": miss, "note": "output faces at detector %g against the faces of the template on the same frame" % score}
    # ORIGINAL
    orig_frames, carry = [], None
    for r in series:
        if "visible" in r:
            carry = r["visible"]                      # visibility is known on scanned frames only; an unscanned frame uses the last scanned one
        if "orig_share" not in r:
            continue
        vis = carry
        for k, v in enumerate(r["orig_share"]):
            if v < 0.20 and (vis is None or (k < len(vis) and vis[k])):
                orig_frames.append(r["T"])
                break
    orig_frames = sorted(set(orig_frames))
    checks["ORIGINAL"] = {"status": qc.grade_frames(len(orig_frames), total, th["original"]["pass"], th["original"]["fail"]), "value": "%d frames where a person keeps the original face" % len(orig_frames),
                          "frames": orig_frames, "note": "changed pixels inside the person's template face box under 20 %"}
    # IDENTITY and WRONG_PERSON
    if not photos or all(p is None for p in photos):
        checks["IDENTITY"] = {"status": qc.REVIEW, "value": "no usable photo", "frames": [], "note": "photos were not given or no face was found in them"}
        checks["WRONG_PERSON"] = {"status": qc.NA, "value": "", "frames": [], "note": ""}
    else:
        sts, detail, bad_frames, wrong_frames, wrong_contact, apart_measured = [], [], [], [], [], 0
        for k in range(persons):
            if k not in person_photo or photos[person_photo[k]] is None:
                continue
            free, con = [], []
            for r in sc:
                if r.get("cos_own") is None or k >= len(r["cos_own"]) or r["cos_own"][k] is None:
                    continue
                ok = r["cos_own"][k] >= th["own_cos"]
                (con if r.get("contact") else free).append((r["T"], ok))
                o = r["cos_other"][k]
                if not r.get("contact"):
                    apart_measured += 1
                if o is not None and o >= 0.20 and o - r["cos_own"][k] >= 0.15:
                    (wrong_contact if r.get("contact") else wrong_frames).append(r["T"])
                if not ok:
                    bad_frames.append(r["T"])
            for lab, lst, band in (("faces apart", free, th["identity_free"]), ("faces touching", con, th["identity_contact"])):
                if not lst:
                    continue
                if len(lst) < 8 and lab == "faces apart":
                    sts.append(qc.REVIEW)
                    detail.append("person %d %s: only %d measured frames" % (k + 1, lab, len(lst)))
                    continue
                share = sum(1 for _, ok in lst if ok) / float(len(lst))
                s = qc.grade_share(share, band["pass"], band["fail"])
                sts.append(s)
                detail.append("person %d %s: recognised on %d%% of %d measured frames -> %s" % (k + 1, lab, round(100 * share), len(lst), s))
        matched_frac = (sum(1 for r in sc if r.get("matched") and all(m for m in r["matched"])) / float(len(sc))) if sc else 0.0
        if matched_frac < 0.5:
            sts.append(qc.REVIEW)
            detail.append("both faces matched to the template on only %d%% of the scanned frames" % round(100 * matched_frac))
        checks["IDENTITY"] = {"status": grade(sts) if sts else qc.REVIEW, "value": "; ".join(detail) or "not measurable", "frames": sorted(set(bad_frames)),
                              "note": "ArcFace cosine of the face on each person's template box to that person's photo >= %.2f; the measure is noisy while faces overlap" % th["own_cos"]}
        n_w = len(set(wrong_frames)) * stride
        info = "; %d more frames while the faces touch (not scored: touching faces cross-match even on clean renders, measured 2026-12-18)" % (len(set(wrong_contact)) * stride)
        if apart_measured < 8 * persons:
            checks["WRONG_PERSON"] = {"status": qc.NA, "value": "not scorable: the faces touch on almost every frame" + info, "frames": [], "note": ""}
        else:
            checks["WRONG_PERSON"] = {"status": qc.grade_frames(n_w, total, th["wrong"]["pass"], th["wrong"]["fail"]),
                                      "value": "%d frames (faces apart) where a face looks more like the OTHER person's photo%s" % (n_w, info),
                                      "frames": sorted(set(wrong_frames)), "note": "cos to the other photo >= 0.20 and 0.15 above cos to its own photo, faces apart only"}
    # CONTAMINATION (dark patch on the lower face beyond what the customer's photo has)
    dk = th["dark"]
    flag, hard = [], []
    for r in series:
        if "new_dark" not in r:
            continue
        for k in range(persons):
            pd = photos[person_photo[k]]["dark"] if k in person_photo and person_photo[k] < len(photos) and photos[person_photo[k]] else None
            if pd is None:
                continue
            if r["new_dark"][k] > dk["limit"] and r["out_dark"][k] > pd + dk["photo_margin"]:
                flag.append(r["T"])
                if r["new_dark"][k] > dk["hard"]:
                    hard.append(r["T"])
    flag, hard = sorted(set(flag)), sorted(set(hard))
    if not photos or all(p is None for p in photos):
        checks["CONTAMINATION"] = {"status": qc.REVIEW, "value": "no usable photo to compare the lower face with", "frames": [], "note": ""}
    else:
        s = qc.grade_frames(len(flag), total, dk["pass"], dk["fail"])
        if s == qc.PASS and hard:
            s = qc.REVIEW
        checks["CONTAMINATION"] = {"status": s, "value": "%d frames with new dark pixels on a lower face (limit %.2f, %d over %.2f); photo darkness %s" % (len(flag), dk["limit"], len(hard), dk["hard"],
                                   ", ".join("%.2f" % p["dark"] for p in photos if p)), "frames": flag, "note": "dark pixels that the template does not have AND the customer's photo does not explain (stubble or moustache of the wrong person)"}
    # FLICKER
    fl = [r["flicker"] for r in series if r.get("flicker") is not None]
    if len(fl) < 5:
        checks["FLICKER"] = {"status": qc.REVIEW, "value": "too few frames", "frames": [], "note": ""}
    else:
        med = float(np.median(fl))
        thr = max(th["flicker_spike"]["min"], th["flicker_spike"]["ratio"] * med)
        spikes = [r["T"] for r in series if r.get("flicker") is not None and r["flicker"] > thr]
        mean = float(np.mean(fl))
        fb = [r["flicker_base"] for r in series if r.get("flicker_base") is not None]
        note = "median %.2f, spike limit %.2f" % (med, thr)
        st = qc.PASS if not spikes else qc.REVIEW
        if fb:
            ratio = mean / float(np.mean(fb))
            note += "; mean %.3f vs baseline %.3f (x%.3f, flagged over x%.2f)" % (mean, float(np.mean(fb)), ratio, th["flicker_vs_baseline"])
            if ratio > th["flicker_vs_baseline"]:
                st = qc.REVIEW
        checks["FLICKER"] = {"status": st, "value": "%d spike frames, mean change %.3f" % (len(spikes), mean), "frames": spikes, "note": note}
    # CONTACT (the by-eye criterion): contact frames are always measurable only if both people were matched on them
    cf = [r for r in sc if r.get("contact")]
    all_contact_frames = [r["T"] for r in series if r.get("contact")]
    if persons != 2 or not all_contact_frames:
        checks["CONTACT"] = {"status": qc.NA, "value": "no contact frames", "frames": [], "note": ""}
    else:
        blind = [r["T"] for r in cf if not (r.get("matched") and all(r["matched"]))]
        st = qc.REVIEW if (not cf or len(blind) * 2 > len(cf)) else qc.PASS
        checks["CONTACT"] = {"status": st, "value": "%d contact frames (runs: %s); both faces matched on %d of %d scanned contact frames" % (len(all_contact_frames), qc.fmt_runs(all_contact_frames), len(cf) - len(blind), len(cf)),
                             "frames": blind, "note": "faces touching or overlapping in the template; the contact sheet shows them"}
    ov = qc.overall(checks)

    # ------------------------------------------------------------------ contact sheet
    result = {"label": job.get("label", ""), "category": job.get("category"), "output": job["output"], "template": job["template"], "frames": total, "stride": stride, "score": score, "offset": offset,
              "scanned": len(sc), "sec_per_scanned_frame": round(sec, 2), "photos_dark": [round(p["dark"], 3) if p else None for p in photos], "checks": checks, "overall": ov,
              "contact_frames": all_contact_frames}
    sheet_mode = job.get("sheet", "auto")
    result["sheet"] = None
    old_sheet = os.path.join(out_dir, "sheet_%s.png" % (job.get("label") or "check"))
    if os.path.exists(old_sheet):
        os.remove(old_sheet)                       # a sheet left from an earlier run must not outlive a better result
    if sheet_mode == "always" or (sheet_mode == "auto" and ov in (qc.FAIL, qc.REVIEW)):
        pick = []
        for name, c in checks.items():
            if c["status"] in (qc.FAIL, qc.REVIEW) and c["frames"]:
                fr = c["frames"]
                step = max(1, len(fr) // 4)
                pick += [(f, name) for f in fr[::step][:4]]
        if not pick and all_contact_frames:
            fr = all_contact_frames
            step = max(1, len(fr) // 6)
            pick = [(f, "CONTACT") for f in fr[::step][:6]]
        seen, rows_img = set(), []
        for f, name in sorted(pick):
            if f in seen or len(rows_img) >= job.get("max_sheet", 12):
                continue
            seen.add(f)
            boxes = box_at(by_frame, scanned_t, f)
            if not boxes:
                continue
            capT.open(job["template"]), capO.open(job["output"])
            capT.set(cv2.CAP_PROP_POS_FRAMES, f), capO.set(cv2.CAP_PROP_POS_FRAMES, f - offset)
            okT, T = capT.read()
            okO, F = capO.read()
            if not (okT and okO):
                continue
            x1 = int(min(b[0] for b in boxes)); y1 = int(min(b[1] for b in boxes)); x2 = int(max(b[2] for b in boxes)); y2 = int(max(b[3] for b in boxes))
            pw, ph = int(0.6 * (x2 - x1)), int(0.4 * (y2 - y1))
            sx1, sy1, sx2, sy2 = max(0, x1 - pw), max(0, y1 - ph), min(F.shape[1], x2 + pw), min(F.shape[0], y2 + ph)
            cells = []
            for lab, im in (("template", T), ("output", F)):
                c = im[sy1:sy2, sx1:sx2]
                c = cv2.resize(c, (max(2, int(c.shape[1] * 320 / max(1, c.shape[0]))), 320), interpolation=cv2.INTER_AREA).copy()
                cv2.putText(c, "%s f%d" % (lab, f), (6, 22), cv2.FONT_HERSHEY_SIMPLEX, .6, (0, 255, 255), 2)
                cv2.putText(c, name, (6, 46), cv2.FONT_HERSHEY_SIMPLEX, .55, (80, 80, 255), 2)
                cells.append(c)
            rows_img.append(np.hstack(cells))
        if rows_img:
            wmax = max(r.shape[1] for r in rows_img)
            rows_img = [cv2.copyMakeBorder(r, 0, 0, 0, wmax - r.shape[1], cv2.BORDER_CONSTANT) for r in rows_img]
            cols = 2 if len(rows_img) > 4 else 1
            while len(rows_img) % cols:
                rows_img.append(np.zeros_like(rows_img[0]))
            grid = np.vstack([np.hstack(rows_img[i:i + cols]) for i in range(0, len(rows_img), cols)])
            sp = os.path.join(out_dir, "sheet_%s.png" % (job.get("label") or "check"))
            cv2.imwrite(sp, grid)
            result["sheet"] = sp
    result["series"] = series
    jdump(result, os.path.join(out_dir, "result_%s.json" % (job.get("label") or "check")))
    print("CHECK_DONE %s overall=%s %s" % (job.get("label", ""), ov, json.dumps({k: v["status"] for k, v in checks.items()})), flush=True)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("scan", "check"):
        raise SystemExit(__doc__)
    job = jload(sys.argv[2])
    (cmd_scan if sys.argv[1] == "scan" else cmd_check)(job)
