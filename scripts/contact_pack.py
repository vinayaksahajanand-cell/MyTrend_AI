#!/usr/bin/env python3
"""Contact pack generator (OFFLINE, run once per template, inside the worker image so it uses the same FaceFusion models as production).

A "contact pack" is what lets a two-person template survive the moment two faces touch, overlap and separate (a kiss, a hug): for each person it holds a
matte video (white = "use the swapped pixel here", black = "keep the original pixel"), plus a JSON file with the face tracks and the settings that made the
mattes. The worker renders both people from the ORIGINAL clip (two independent passes) and merges them with the mattes (see worker/contact.py); the pack is
made once at admin time and reused by every customer render of the same published template.

Commands (all run with the FaceFusion interpreter, cwd = the FaceFusion folder):
  analyze  <video> --out <dir> [--start N --end N] [--anchor N]      detect + track both people through every frame, write tracks.json and a contact timeline
  mattes   <video> --tracks <tracks.json> --out <dir> --start N --end N [--photo1 A|B] [--no-lips] [--no-boundary] [--foreground] ...
           write matte_a.mp4 / matte_b.mp4 (+ pack.json) with ONLY the frames of the part [start, end): per person, white = the swapped pixel may be used

How the identity survives a face that is hidden for a while: the two people are TRACKS. A track is created once, at the anchor frame (the left face = person A, the
right face = person B, owner can swap), and from then on a detection is given to the track it overlaps and looks like (face embedding), never re-identified from scratch.
When a person's face is not detected (hidden by the other face, a hand, a turn), the track COASTS: its box and landmarks move with the last measured motion for up to
`--max-coast` frames, so the assignment is still there when the face comes back.
Standard library + numpy + cv2 only (both are in the FaceFusion environment)."""
from __future__ import annotations

import argparse
import itertools
import json
import os
import sys
import time

import cv2
import numpy as np

FF_DIR = os.environ.get("FACEFUSION_DIR", "/opt/facefusion")
PERSONS = ("A", "B")
MOUTH = slice(48, 68)
VERSION = 1


# ------------------------------------------------------------------ FaceFusion access (imported lazily: the unit tests of the pure functions need no FaceFusion)
def init_facefusion(detector_score: float = 0.4, providers: str = "cpu"):
    sys.path.insert(0, FF_DIR)
    os.chdir(FF_DIR)
    from facefusion import state_manager
    from facefusion.args import apply_args
    from facefusion.program import create_program
    argv = ["headless-run", "-s", "/dev/null", "-t", "/dev/null", "-o", "/dev/null", "--execution-providers", providers, "--face-detector-score", "%g" % detector_score]
    apply_args(vars(create_program().parse_args(argv)), state_manager.init_item)
    from facefusion import face_classifier, face_detector, face_landmarker, face_recognizer
    for m in (face_detector, face_landmarker, face_recognizer, face_classifier):
        if not m.pre_check():
            raise SystemExit("a FaceFusion model is missing (the worker image has them)")
    from facefusion.face_creator import get_many_faces
    return get_many_faces


# ------------------------------------------------------------------ pure geometry and tracking (tested without FaceFusion)
def iou(a, b) -> float:
    ix1, iy1, ix2, iy2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def emb_distance(a, b) -> float:
    """0 = the same face, 1 = very different (FaceFusion's own distance 1 - cos, halved)."""
    return float(1.0 - float(np.dot(a, b))) / 2.0


class Track:
    """One person followed through the clip. Created at the anchor frame; a detection is only ever GIVEN to it, a track never re-identifies itself."""

    def __init__(self, name: str, bbox, lm68, emb) -> None:
        self.name = name
        self.bbox = np.array(bbox, float)
        self.lm68 = np.array(lm68, float)
        self.vel = np.zeros(2)
        self.gallery = np.array(emb, float)
        self.coast = 0

    def predict(self):
        d = self.vel * 0.6
        return self.bbox + np.array([d[0], d[1], d[0], d[1]]), self.lm68 + d

    def update(self, bbox, lm68, emb, learn: bool) -> None:
        c_old, c_new = (self.bbox[:2] + self.bbox[2:]) / 2, (np.array(bbox[:2]) + np.array(bbox[2:])) / 2
        self.vel = 0.5 * self.vel + 0.5 * (c_new - c_old) / (self.coast + 1)
        self.bbox, self.lm68, self.coast = np.array(bbox, float), np.array(lm68, float), 0
        if learn:
            g = 0.9 * self.gallery + 0.1 * np.array(emb, float)
            self.gallery = g / (np.linalg.norm(g) + 1e-9)

    def hold(self) -> None:
        self.bbox, self.lm68 = self.predict()
        self.vel *= 0.8
        self.coast += 1


def assign(tracks, dets, gate: float = 0.75, w_iou: float = 0.6):
    """Best assignment of detections to the two tracks (all combinations; at most a few faces per frame). A detection that fits no track well is ignored
    (a false face), a track with no fitting detection is not updated (it will coast). Returns {track name: detection index}."""
    preds = {t.name: t.predict()[0] for t in tracks}
    cost = {}
    for t in tracks:
        for j, d in enumerate(dets):
            ci = 1.0 - iou(preds[t.name], d["bbox"])
            ce = emb_distance(t.gallery, d["emb"])
            cost[(t.name, j)] = w_iou * ci + (1.0 - w_iou) * ce
    best, best_total = {}, None
    options = [None] + list(range(len(dets)))
    for combo in itertools.product(options, repeat=len(tracks)):
        used = [c for c in combo if c is not None]
        if len(used) != len(set(used)):
            continue
        total = 0.0
        for t, c in zip(tracks, combo):
            total += gate if c is None else (cost[(t.name, c)] if cost[(t.name, c)] < gate else gate + 0.01)
        if best_total is None or total < best_total - 1e-9:
            best_total, best = total, {t.name: c for t, c in zip(tracks, combo) if c is not None and cost[(t.name, c)] < gate}
    return best


def track_range(frames_dets, anchor: int, order: str, swap: bool, max_coast: int, start: int, end: int):
    """frames_dets[i] = list of detections of frame i (bbox, lm68, emb). Returns {name: {frame: {bbox, lm68, state}}}; state = seen | coast. Frames outside the range are not touched.
    The anchor frame must show two faces; the left one becomes A (B if `swap`)."""
    dets = frames_dets[anchor]
    if len(dets) < 2:
        raise SystemExit("the anchor frame %d shows %d face(s); pick a frame where both people are visible" % (anchor, len(dets)))
    ds = sorted(dets, key=lambda d: (d["bbox"][0] + d["bbox"][2]), reverse=False)
    left, right = ds[0], ds[-1]
    if swap:
        left, right = right, left
    tracks = [Track("A", left["bbox"], left["lm68"], left["emb"]), Track("B", right["bbox"], right["lm68"], right["emb"])]
    out = {t.name: {} for t in tracks}
    for t in tracks:
        out[t.name][anchor] = {"bbox": t.bbox.tolist(), "lm68": t.lm68.tolist(), "state": "seen"}
    for direction in (1, -1):
        for t, o in zip(tracks, (left, right)):                      # each direction restarts from the anchor state
            t.bbox, t.lm68, t.vel, t.coast = np.array(o["bbox"], float), np.array(o["lm68"], float), np.zeros(2), 0
        f = anchor + direction
        while start <= f < end:
            m = assign(tracks, frames_dets[f])
            for t in tracks:
                if t.name in m:
                    d = frames_dets[f][m[t.name]]
                    other = [x for x in tracks if x is not t][0]
                    learn = iou(t.bbox, other.bbox) < 0.15
                    t.update(d["bbox"], d["lm68"], d["emb"], learn)
                    state = "seen"
                else:
                    t.hold()
                    state = "coast" if t.coast <= max_coast else "lost"
                out[t.name][f] = {"bbox": t.bbox.tolist(), "lm68": t.lm68.tolist(), "state": state}
            f += direction
    return out


def mouth_center(lm68):
    return np.array(lm68)[MOUTH].mean(axis=0)


def contact_metrics(tr_a: dict, tr_b: dict):
    """Per frame: gap between the two mouth centres in face widths, and the overlap of the two face boxes."""
    rows = {}
    for f in sorted(set(tr_a) & set(tr_b)):
        a, b = tr_a[f], tr_b[f]
        wa, wb = a["bbox"][2] - a["bbox"][0], b["bbox"][2] - b["bbox"][0]
        gap = float(np.linalg.norm(mouth_center(a["lm68"]) - mouth_center(b["lm68"])) / max(1.0, (wa + wb) / 2))
        rows[f] = {"gap": round(gap, 3), "iou": round(iou(a["bbox"], b["bbox"]), 3), "state_a": a["state"], "state_b": b["state"]}
    return rows


# ------------------------------------------------------------------ commands
def read_frames(path: str, start: int, end: int):
    cap = cv2.VideoCapture(path)
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    end = min(end, total) if end > 0 else total
    frames = []
    for i in range(end):
        ok, fr = cap.read()
        if not ok:
            break
        if i >= start:
            frames.append(fr)
    cap.release()
    return frames, end


def detect_all(get_many_faces, frames, start: int, cache_path: str = ""):
    if cache_path and os.path.isfile(cache_path):
        z = np.load(cache_path, allow_pickle=True)
        return list(z["dets"])
    out = []
    t0 = time.time()
    for i, fr in enumerate(frames):
        ds = []
        for f in get_many_faces([fr]):
            ds.append({"bbox": np.array(f.bounding_box, float).tolist(), "lm68": np.array(f.landmark_set["68"], float).tolist(), "emb": np.array(f.embedding_norm, float), "score": float(f.score_set["detector"])})
        out.append(ds)
        if i % 20 == 0:
            print("detect frame %d/%d  %.1fs" % (start + i, start + len(frames), time.time() - t0), flush=True)
    if cache_path:
        arr = np.empty(len(out), dtype=object)
        for i, v in enumerate(out):
            arr[i] = v
        np.savez(cache_path, dets=arr)
    return out


def cmd_analyze(a) -> int:
    get_many_faces = init_facefusion(a.detector_score)
    os.makedirs(a.out, exist_ok=True)
    frames, end = read_frames(a.video, a.start, a.end)
    n = a.start + len(frames)
    dets_local = detect_all(get_many_faces, frames, a.start, os.path.join(a.out, "detections.npz"))
    dets = [[] for _ in range(a.start)] + dets_local                     # index = frame number of the whole clip
    anchor = a.anchor
    if not a.start <= anchor < n:
        raise SystemExit("the anchor frame is outside the analysed range")
    tracks = track_range(dets, anchor, "left-right", a.swap_ab, a.max_coast, a.start, n)
    metrics = contact_metrics(tracks["A"], tracks["B"])
    doc = {"version": VERSION, "video": os.path.basename(a.video), "start": a.start, "end": n, "anchor": anchor, "swap_ab": a.swap_ab, "max_coast": a.max_coast,
           "tracks": {p: {str(f): v for f, v in tr.items()} for p, tr in tracks.items()}, "metrics": {str(f): v for f, v in metrics.items()}}
    with open(os.path.join(a.out, "tracks.json"), "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
    print("frame  gap   iou   A      B")
    for f in sorted(metrics):
        m = metrics[f]
        print("%4d  %.2f  %.2f  %-6s %-6s" % (f, m["gap"], m["iou"], m["state_a"], m["state_b"]))
    if a.debug:
        os.makedirs(os.path.join(a.out, "debug"), exist_ok=True)
        for f in range(a.start, n):
            img = frames[f - a.start].copy()
            for p, col in (("A", (0, 200, 255)), ("B", (255, 120, 0))):
                t = tracks[p].get(f)
                if t:
                    x1, y1, x2, y2 = [int(v) for v in t["bbox"]]
                    cv2.rectangle(img, (x1, y1), (x2, y2), col, 3 if t["state"] == "seen" else 1)
                    cv2.putText(img, "%s %s" % (p, t["state"]), (x1, max(20, y1 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.9, col, 2)
            cv2.imwrite(os.path.join(a.out, "debug", "f%03d.jpg" % f), img)
    return 0


# ------------------------------------------------------------------ mattes
def convex_hull(points):
    pts = np.array(points, np.float32).reshape(-1, 2)
    return cv2.convexHull(pts).reshape(-1, 2)


def poly_mask(shape, points, value=1.0):
    m = np.zeros(shape, np.float32)
    cv2.fillConvexPoly(m, np.round(np.array(points)).astype(np.int32), value)
    return m


def ellipse_mask(shape, bbox, scale):
    cx, cy = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    ax, ay = (bbox[2] - bbox[0]) / 2 * scale, (bbox[3] - bbox[1]) / 2 * scale
    m = np.zeros(shape, np.uint8)
    cv2.ellipse(m, (int(round(cx)), int(round(cy))), (max(1, int(round(ax))), max(1, int(round(ay)))), 0, 0, 360, 255, -1)
    return m.astype(np.float32) / 255.0


def dilate(mask, radius: float):
    r = int(round(radius))
    if r <= 0:
        return mask
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    return cv2.dilate(mask, k)


def erode(mask, radius: float):
    r = int(round(radius))
    if r <= 0:
        return mask
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    return cv2.erode(mask, k)


MOUTH_ZONE_DEFAULTS = {"strength": 0.75, "reach": 0.55, "up": 0.08, "down": 0.08, "gap_on": 0.6, "gap_full": 0.3, "feather": 0.07}


def mouth_zone_gain(gap, gap_on: float, gap_full: float) -> float:
    """0..1: how much of the mouth-zone softening applies in a frame. `gap` is the distance of the two mouth centres in face widths (the contact timeline's number).
    Not in contact (gap >= gap_on, or no number) -> 0; closer than gap_full -> 1; in between it ramps up smoothly, so the softening fades in as the faces approach."""
    if gap is None or gap >= gap_on:
        return 0.0
    if gap <= gap_full or gap_on <= gap_full:
        return 1.0
    t = (gap_on - gap) / (gap_on - gap_full)
    return float(t * t * (3 - 2 * t))


def mouth_zone_mask(shape, lm68, reach: float, up: float, down: float, face_w: float):
    """The band around ONE person's mouth where the swap is softened (a moustache band plus the lips and the stubble around them): an ellipse centred on the mouth that reaches
    `reach` to each side and spans from `up` above the nose base to `down` below the lower lip. All sizes are in FACE WIDTHS, not mouth widths: in a profile kiss the mouth
    landmarks are squeezed to a few pixels, but the swapped moustache is drawn at the full face scale. Returns (hard 0/1 mask, face width)."""
    lm = np.asarray(lm68, np.float32)
    fw = float(face_w)
    c = lm[MOUTH].mean(0)
    top = float(lm[31:36, 1].mean()) - up * fw
    bot = float(lm[MOUTH][:, 1].max()) + down * fw
    m = np.zeros(shape, np.float32)
    cv2.ellipse(m, (int(round(float(c[0]))), int(round((top + bot) / 2))), (max(1, int(round(reach * fw))), max(1, int(round(0.6 * (bot - top))))), 0, 0, 360, 1.0, -1)
    return m, fw


MOUTH_ALIGNED_DEFAULTS = {"u0": -0.19, "v0": 0.10, "a_front": 0.26, "a_back": 0.26, "b": 0.21, "turn_on": 0.15, "turn_full": 0.30}


def head_axes(lm68):
    """Face-aligned axes that do not collapse when the head turns (the mouth landmarks do: in profile the mouth is a few pixels wide).
    up = chin -> nose bridge, forward = the perpendicular that points towards the nose tip. Returns (up, forward, face_height, turn) or None for a degenerate face.
    face_height = |nose bridge - chin| in pixels; turn = how far the nose tip sits in front of the middle of the jaw line, in face heights (about 0.1 frontal, 0.4 in profile)."""
    lm = np.asarray(lm68, np.float32)
    up = lm[27] - lm[8]
    hf = float(np.linalg.norm(up))
    if hf < 1.0:
        return None
    up = up / hf
    fwd = np.array([up[1], -up[0]], np.float32)
    turn = float(np.dot(lm[30] - lm[0:17].mean(0), fwd)) / hf
    if turn < 0:
        fwd, turn = -fwd, -turn
    return up, fwd, hf, turn


def turn_weight(turn: float, turn_on: float, turn_full: float) -> float:
    """0 for a frontal face (turn <= turn_on), 1 for a head turned to profile (turn >= turn_full), smooth in between: the aligned moustache zone only applies to a turned head."""
    if turn_full <= turn_on:
        return 1.0 if turn >= turn_full else 0.0
    t = min(1.0, max(0.0, (turn - turn_on) / (turn_full - turn_on)))
    return float(t * t * (3 - 2 * t))


def mouth_zone_mask_aligned(shape, lm68, u0: float, v0: float, a_front: float, a_back: float, b: float):
    """ROTATION-AWARE band for a turned head: an ellipse in face-aligned coordinates (origin = mouth centre, v = up the face, u = towards the nose tip, unit = FACE HEIGHT).
    It is centred u0 / v0 from the mouth (u0 < 0 = BEHIND the mouth, towards the cheek, where a swapped moustache is wrongly painted in profile), reaches a_front towards the nose
    tip, a_back away from it and b up and down. It turns with the head and flips with it, and it stops above the chin, so the swapped beard below the mouth is not softened.
    Returns (hard 0/1 mask, face height in pixels); an empty mask for a degenerate face."""
    lm = np.asarray(lm68, np.float32)
    ax = head_axes(lm)
    if ax is None:
        return np.zeros(shape, np.float32), 0.0
    up, fwd, hf, _ = ax
    c = lm[MOUTH].mean(0)
    yy, xx = np.mgrid[0:shape[0], 0:shape[1]].astype(np.float32)
    dx, dy = xx - c[0], yy - c[1]
    u = (dx * fwd[0] + dy * fwd[1]) / hf - u0
    v = (dx * up[0] + dy * up[1]) / hf - v0
    a = np.where(u >= 0, a_front, a_back)
    return (((u / a) ** 2 + (v / b) ** 2) <= 1.0).astype(np.float32), hf


def contact_flags(metrics: dict, start: int, end: int, gap_on: float) -> dict:
    """Frame -> True while the two faces are in contact: the mouths are closer than gap_on face widths (with a 25 % hysteresis so a frame does not flip in and out)."""
    on, out = False, {}
    for f in range(start, end):
        g = metrics.get(f, {}).get("gap", 9.9)
        on = (g < gap_on * 1.25) if on else (g < gap_on)
        out[f] = on
    return out


def front_person(tracks: dict, start: int, end: int, win: int = 3) -> dict:
    """Frame -> "A" or "B": the person whose face is nearer the camera (the larger face box), smoothed over +-win frames; it only changes when the other face is clearly larger (10 %)."""
    area = {}
    for f in range(start, end):
        for p in PERSONS:
            b = tracks[p][f]["bbox"]
            area[(p, f)] = (b[2] - b[0]) * (b[3] - b[1])
    out, cur = {}, None
    for f in range(start, end):
        fr = range(max(start, f - win), min(end, f + win + 1))
        a = float(np.median([area[("A", g)] for g in fr]))
        b = float(np.median([area[("B", g)] for g in fr]))
        if cur is None:
            cur = "A" if a >= b else "B"
        elif cur == "A" and b > a * 1.10:
            cur = "B"
        elif cur == "B" and a > b * 1.10:
            cur = "A"
        out[f] = cur
    return out


class Occluder:
    """FaceFusion's occlusion model (xseg), asked for ONE person's face crop and mapped back to the frame: 1 where something other than the face covers it (a hand, hair, an object, the other face)."""

    def __init__(self) -> None:
        from facefusion import face_masker
        from facefusion.face_helper import convert_to_face_landmark_5, warp_face_by_face_landmark_5
        if not face_masker.pre_check():
            raise SystemExit("the occlusion model is missing")
        self.mask_fn, self.lm5_fn, self.warp_fn = face_masker.create_occlusion_mask, convert_to_face_landmark_5, warp_face_by_face_landmark_5

    def covered(self, frame, lm68):
        h, w = frame.shape[:2]
        lm5 = self.lm5_fn(np.array(lm68, np.float32))
        crop, m = self.warp_fn(frame, lm5, "arcface_128", (512, 512))
        visible = self.mask_fn(crop)
        covered = 1.0 - visible
        back = cv2.warpAffine(covered.astype(np.float32), m, (w, h), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderValue=0)
        valid = cv2.warpAffine(np.ones((512, 512), np.float32), m, (w, h), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderValue=0)
        return back * (valid > 0.99)


# ------------------------------------------------------------------ keyframe corrections: "keep the ORIGINAL pixel here" shapes (a hand over a face), followed between the frames you marked
def _step_polygon(g0, g1, poly):
    """Move a polygon from image g0 to the next image g1: corners of the picture are found INSIDE the (slightly shrunk) polygon, followed with Lucas-Kanade optical flow (checked by following
    them back), and one rotation + scale + shift that fits most of them (RANSAC) is applied to the polygon. The points are inside the shape, not on its edge, because an edge point is half
    background and would follow the background. Too few good points: the polygon stays where it is."""
    m = np.zeros(g0.shape[:2], np.uint8)
    cv2.fillPoly(m, [np.round(poly).astype(np.int32)], 255)
    r = max(2, int(0.08 * np.sqrt(abs(cv2.contourArea(poly.astype(np.float32))) + 1.0)))
    m = cv2.erode(m, np.ones((2 * r + 1, 2 * r + 1), np.uint8))
    pts = cv2.goodFeaturesToTrack(g0, maxCorners=250, qualityLevel=0.01, minDistance=4, mask=m)
    if pts is None or len(pts) < 6:
        return poly
    crit = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01)
    nxt, st, _ = cv2.calcOpticalFlowPyrLK(g0, g1, pts, None, winSize=(21, 21), maxLevel=3, criteria=crit)
    back, st2, _ = cv2.calcOpticalFlowPyrLK(g1, g0, nxt, None, winSize=(21, 21), maxLevel=3, criteria=crit)
    ok = (st.ravel() == 1) & (st2.ravel() == 1) & (np.linalg.norm((back - pts).reshape(-1, 2), axis=1) < 1.0)
    if int(ok.sum()) < 6:
        return poly
    mat, _ = cv2.estimateAffinePartial2D(pts[ok], nxt[ok], method=cv2.RANSAC, ransacReprojThreshold=2.0)
    if mat is None:
        return poly
    return cv2.transform(poly.reshape(-1, 1, 2).astype(np.float32), mat).reshape(-1, 2)


def lk_path(gray, a: int, b: int, pts):
    """Follow the polygon `pts` (N x 2) from frame a to frame b (either direction), one frame step at a time (see _step_polygon). Returns {frame: N x 2} for every frame from a to b inclusive.
    `gray` = {frame: uint8 image}."""
    step = 1 if b >= a else -1
    cur = np.array(pts, np.float32).reshape(-1, 2)
    path = {a: cur.copy()}
    f = a
    while f != b:
        cur = _step_polygon(gray[f], gray[f + step], cur)
        f += step
        path[f] = cur.copy()
    return path


def parse_keep_items(doc) -> list:
    """The keyframe file: {"keep": [{"label": "hand", "applies_to": "A"|"B"|"both", "keys": {"200": [[x, y], ...], "215": [[x, y], ...], "230": []}, "span": [first, last_exclusive]}]}.
    A key is a polygon (3 or more points, the same number in every key of one item, drawn on THAT frame); an empty list ends the item (the hand left). `span` is optional
    (default: first key up to and including the last key). Returns [{"label", "applies_to", "keys": {int: ndarray | None}, "span": (s, e)}]."""
    if not isinstance(doc, dict) or set(doc) - {"keep"} or not isinstance(doc.get("keep"), list):
        raise ValueError('the keyframe file must be {"keep": [ ... ]}')
    out = []
    for i, it in enumerate(doc["keep"]):
        if not isinstance(it, dict) or set(it) - {"label", "applies_to", "keys", "span"} or not isinstance(it.get("keys"), dict) or not it["keys"]:
            raise ValueError("keep item %d needs: keys (and optionally label, applies_to, span)" % (i + 1))
        who = it.get("applies_to", "both")
        if who not in ("A", "B", "both"):
            raise ValueError("keep item %d: applies_to must be A, B or both" % (i + 1))
        keys, n = {}, None
        for k, poly in it["keys"].items():
            if not isinstance(poly, list) or (poly and len(poly) < 3):
                raise ValueError("keep item %d, frame %s: a polygon needs at least 3 points (or [] to end the item)" % (i + 1, k))
            if poly:
                n = len(poly) if n is None else n
                if len(poly) != n:
                    raise ValueError("keep item %d: every polygon of one item needs the same number of points (%d vs %d)" % (i + 1, n, len(poly)))
                keys[int(k)] = np.array(poly, np.float32).reshape(-1, 2)
            else:
                keys[int(k)] = None
        ks = sorted(keys)
        span = tuple(it.get("span") or (ks[0], ks[-1] + 1))
        if len(span) != 2 or span[0] >= span[1]:
            raise ValueError("keep item %d: span must be [first, last_exclusive]" % (i + 1))
        out.append({"label": str(it.get("label", "keep%d" % (i + 1))), "applies_to": who, "keys": keys, "span": (int(span[0]), int(span[1]))})
    return out


def propagate_item(gray, item: dict) -> dict:
    """The polygon of one keep item on every frame of its span: {frame: N x 2 or None (= not present)}. Between two marked frames the polygon is followed FORWARD from the first
    and BACKWARD from the second and the two are blended (the nearer key counts more), so a drift of the tracker does not pile up; after the last key / before the first it
    follows one-sided; a key followed by an empty key (the hand left) is followed only up to that key. `gray` must hold every frame of the span."""
    s, e = item["span"]
    ks = sorted(k for k in item["keys"] if s <= k < e)
    out = {f: None for f in range(s, e)}
    if not ks:
        return out
    for f in range(s, e):                                                       # exact on a marked frame
        if f in item["keys"] and item["keys"][f] is not None:
            out[f] = item["keys"][f]
    for k1, k2 in zip(ks, ks[1:]):
        p1, p2 = item["keys"][k1], item["keys"][k2]
        if p1 is None:
            if p2 is not None and k2 - 1 > k1:                                  # the hand appears at k2: follow it backward
                bwd = lk_path(gray, k2, k1 + 1, p2)
                for f in range(k1 + 1, k2):
                    out[f] = bwd[f]
            continue
        fwd = lk_path(gray, k1, k2 - 1 if p2 is None else k2, p1)
        if p2 is None:
            for f in range(k1 + 1, k2):
                out[f] = fwd[f]
            continue
        bwd = lk_path(gray, k2, k1, p2)
        for f in range(k1 + 1, k2):
            t = (f - k1) / float(k2 - k1)
            out[f] = (1.0 - t) * fwd[f] + t * bwd[f]
    first, last = ks[0], ks[-1]
    if item["keys"][first] is not None and first > s:                            # before the first key: follow backward
        path = lk_path(gray, first, s, item["keys"][first])
        for f in range(s, first):
            out[f] = path[f]
    if item["keys"][last] is not None and last < e - 1:                          # after the last key: follow forward
        path = lk_path(gray, last, e - 1, item["keys"][last])
        for f in range(last + 1, e):
            out[f] = path[f]
    return out


def keep_masks(shape, polys_by_item: list, f: int, margin_px: float = 3.0):
    """{"A": mask | None, "B": mask | None} of the shapes to keep original on frame f (float 0..1, grown by margin_px so the edge of a hand is not cut)."""
    out = {"A": None, "B": None}
    for item, polys in polys_by_item:
        poly = polys.get(f)
        if poly is None:
            continue
        m = np.zeros(shape, np.float32)
        cv2.fillPoly(m, [np.round(poly).astype(np.int32)], 1.0)
        m = dilate(m, margin_px)
        for p in PERSONS:
            if item["applies_to"] in (p, "both"):
                out[p] = m if out[p] is None else np.maximum(out[p], m)
    return out


def build_frame_mattes(frame, tr: dict, f: int, in_contact: bool, front: str, opt: dict, occluder=None, keep=None, gap=None):
    """The two mattes of one frame (float 0..1) and the debug layers. tr = tracks. opt: protect_lips, protect_boundary, keep_foreground, lip_margin, boundary_margin, face_scale, feather,
    and optionally mouth_zone (None = off): {persons, strength, reach, up, down, gap_on, gap_full, feather} (+ "geometry": "aligned" with "aligned": {u0, v0, a_front, a_back, b, turn_on, turn_full}: the rotation-aware band for a turned head). `gap` = the mouth-centre distance of this frame (face widths), used only by mouth_zone."""
    h, w = frame.shape[:2]
    shape = (h, w)
    pts = {p: tr[p][f] for p in PERSONS}
    fw = {p: pts[p]["bbox"][2] - pts[p]["bbox"][0] for p in PERSONS}
    face_w = (fw["A"] + fw["B"]) / 2
    hull = {p: poly_mask(shape, convex_hull(np.array(pts[p]["lm68"])[:27])) for p in PERSONS}
    allow = {p: ellipse_mask(shape, pts[p]["bbox"], opt["face_scale"]) for p in PERSONS}
    protect = np.zeros(shape, np.float32)
    if in_contact:
        if opt["protect_lips"]:
            both = np.vstack([np.array(pts[p]["lm68"])[MOUTH] for p in PERSONS])
            mouth_w = np.mean([np.linalg.norm(np.array(pts[p]["lm68"])[54] - np.array(pts[p]["lm68"])[48]) for p in PERSONS])
            protect = np.maximum(protect, dilate(poly_mask(shape, convex_hull(both)), opt["lip_margin"] * mouth_w))
        if opt["protect_boundary"]:
            d = opt["boundary_margin"] * face_w
            protect = np.maximum(protect, dilate(hull["A"], d) * dilate(hull["B"], d))
    out, layers = {}, {"protect": protect}
    for p in PERSONS:
        q = "B" if p == "A" else "A"
        m = allow[p] * (1.0 - protect)
        if in_contact and front == q:
            m = m * (1.0 - dilate(hull[q], 0.02 * face_w))          # the other face is nearer the camera: it is drawn over this one, so this person's swap must not cover it
        fg = np.zeros(shape, np.float32)
        if opt["keep_foreground"] and occluder is not None:
            cov = occluder.covered(frame, pts[p]["lm68"])
            other_core = erode(hull[q], 0.04 * face_w) if in_contact else np.zeros(shape, np.float32)
            fg = (cov > 0.5).astype(np.float32) * (1.0 - other_core) * dilate(hull[p], 0.1 * face_w)
            fg = erode(dilate(fg, 2), 2)                                   # closes pin holes
            m = m * (1.0 - fg)
        if keep and keep.get(p) is not None:
            m = m * (1.0 - keep[p])                                        # a marked shape (a hand): the original pixel stays
        mz = opt.get("mouth_zone")
        if mz and p in mz["persons"]:
            g = mouth_zone_gain(gap, mz["gap_on"], mz["gap_full"])
            if g > 0:
                zone, _ = mouth_zone_mask(shape, pts[p]["lm68"], mz["reach"], mz["up"], mz["down"], fw[p])
                if mz.get("geometry") == "aligned":
                    al, ax = mz["aligned"], head_axes(pts[p]["lm68"])
                    wt = 0.0 if ax is None else turn_weight(ax[3], al["turn_on"], al["turn_full"])
                    if wt > 0:                                              # a turned head: the rotation-aware moustache zone; a frontal one keeps the plain band (no jump while it turns)
                        za, _ = mouth_zone_mask_aligned(shape, pts[p]["lm68"], al["u0"], al["v0"], al["a_front"], al["a_back"], al["b"])
                        zone = wt * za + (1.0 - wt) * zone
                zone = cv2.GaussianBlur(zone * hull[p], (0, 0), max(1.0, mz["feather"] * fw[p]))
                m = m * (1.0 - mz["strength"] * g * zone)                  # only THIS person's swap is softened, only inside the band; the original shows through by that share
                layers["mouth_zone_" + p] = zone * g
        sigma = max(1.0, opt["feather"] * face_w)
        out[p] = np.clip(cv2.GaussianBlur(m, (0, 0), sigma), 0, 1)
        layers["fg_" + p] = fg
    return out, layers


def open_gray_writer(path: str, w: int, h: int, fps: float):
    import subprocess
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "%dx%d" % (w, h), "-r", "%g" % fps, "-i", "-", "-c:v", "libx264", "-crf", "8", "-preset", "veryfast",
           "-pix_fmt", "yuv420p", "-movflags", "+faststart", path]
    return subprocess.Popen(cmd, stdin=subprocess.PIPE)


def cmd_mattes(a) -> int:
    doc = json.load(open(a.tracks, encoding="utf-8"))
    tracks = {p: {int(f): v for f, v in doc["tracks"][p].items()} for p in PERSONS}
    metrics = {int(f): v for f, v in doc["metrics"].items()}
    cap = cv2.VideoCapture(a.video)
    w, h, fps, total = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)), cap.get(cv2.CAP_PROP_FPS), int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    start, end = a.start, min(a.end or total, total)
    opt = {"protect_lips": not a.no_lips, "protect_boundary": not a.no_boundary, "keep_foreground": a.foreground, "lip_margin": a.lip_margin,
           "boundary_margin": a.boundary_margin, "face_scale": a.face_scale, "feather": a.feather}
    opt["mouth_zone"] = None
    if a.mouth_zone:
        opt["mouth_zone"] = {"persons": list(PERSONS) if a.mouth_zone == "both" else [a.mouth_zone], "strength": a.mouth_strength, "reach": a.mouth_reach, "up": a.mouth_up,
                             "down": a.mouth_down, "gap_on": a.mouth_gap_on, "gap_full": a.mouth_gap_full, "feather": a.mouth_feather}
        if not 0.0 <= a.mouth_strength <= 1.0:
            raise SystemExit("--mouth-strength must be between 0 and 1")
        if a.mouth_geometry == "aligned":
            if min(a.mouth_a_front, a.mouth_a_back, a.mouth_b) <= 0:
                raise SystemExit("--mouth-a-front, --mouth-a-back and --mouth-b must be above 0")
            opt["mouth_zone"]["geometry"] = "aligned"
            opt["mouth_zone"]["aligned"] = {"u0": a.mouth_u0, "v0": a.mouth_v0, "a_front": a.mouth_a_front, "a_back": a.mouth_a_back, "b": a.mouth_b,
                                            "turn_on": a.mouth_turn_on, "turn_full": a.mouth_turn_full}
    init_facefusion(a.detector_score)
    occluder = Occluder() if opt["keep_foreground"] else None
    keep_doc, keep_items = None, []
    if a.keyframes:
        keep_doc = json.load(open(a.keyframes, encoding="utf-8"))
        keep_items = parse_keep_items(keep_doc)
        for it in keep_items:
            it["span"] = (max(it["span"][0], start), min(it["span"][1], end))        # the mattes hold only the frames of the part
            if it["span"][0] >= it["span"][1]:
                raise SystemExit("keep item %r lies outside the part [%d, %d)" % (it["label"], start, end))
        gcap, gray = cv2.VideoCapture(a.video), {}
        for g in range(end):
            ok, fr = gcap.read()
            if not ok:
                break
            if g >= start:
                gray[g] = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
        gcap.release()
    keep_polys = [(it, propagate_item(gray, it)) for it in keep_items]
    flags = contact_flags(metrics, start, end, a.contact_gap)
    front = front_person(tracks, start, end)
    os.makedirs(a.out, exist_ok=True)
    writers = {p: open_gray_writer(os.path.join(a.out, "matte_%s.mp4" % p.lower()), w, h, fps) for p in PERSONS}
    dbg = set(int(x) for x in a.debug_frames.split(",")) if a.debug_frames else set()
    os.makedirs(os.path.join(a.out, "debug"), exist_ok=True)
    stats = {"frames": end - start, "contact_frames": sum(flags.values()), "front_changes": sum(1 for f in range(start + 1, end) if front[f] != front[f - 1])}
    t0 = time.time()
    for f in range(total):
        ok, frame = cap.read()
        if not ok:
            break
        if not start <= f < end:
            if f >= end:
                break
            continue                                                           # the mattes hold ONLY the frames of the part [start, end)
        m, layers = build_frame_mattes(frame, tracks, f, flags[f], front[f], opt, occluder, keep_masks((h, w), keep_polys, f) if keep_polys else None,
                                       gap=(metrics.get(f) or {}).get("gap"))
        for p in PERSONS:
            writers[p].stdin.write((m[p] * 255 + 0.5).astype(np.uint8).tobytes())
        if f in dbg:
            img = frame.copy()
            prot = (layers["protect"] > 0.5).astype(np.uint8)
            red = img.copy()
            red[prot > 0] = (0, 0, 255)
            img = cv2.addWeighted(img, 0.55, red, 0.45, 0)
            for name, col in (("A", (0, 220, 0)), ("B", (255, 80, 0))):
                cs, _ = cv2.findContours((m[name] > 0.5).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                cv2.drawContours(img, cs, -1, col, 2)
            cs, _ = cv2.findContours(((np.maximum(layers["fg_A"], layers["fg_B"])) > 0.5).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            cv2.drawContours(img, cs, -1, (0, 255, 255), 2)
            cv2.putText(img, "f%d front=%s" % (f, front[f]), (10, 40), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2)
            cv2.imwrite(os.path.join(a.out, "debug", "m%03d.jpg" % f), img)
        if (f - start) % 10 == 0:
            print("matte frame %d/%d %.1fs" % (f, end, time.time() - t0), flush=True)
    for p in PERSONS:
        writers[p].stdin.close()
        writers[p].wait()
    pack = {"version": VERSION, "range": [start, end], "photo1": a.photo1, "options": opt, "contact_gap": a.contact_gap, "stats": stats, "anchor": doc["anchor"], "swap_ab": doc["swap_ab"],
            "keyframes": keep_doc}
    json.dump(pack, open(os.path.join(a.out, "pack.json"), "w"), indent=1)
    part = {"range": [start, end], "tracks": {p: {str(f): tracks[p][f] for f in range(start, end)} for p in PERSONS}, "metrics": {str(f): metrics.get(f) for f in range(start, end)},
            "contact": {str(f): flags[f] for f in range(start, end)}, "front": {str(f): front[f] for f in range(start, end)}}
    json.dump(part, open(os.path.join(a.out, "tracks_part.json"), "w"))               # the tracking data of THIS part, saved with the mattes so a later correction does not re-detect
    print(json.dumps(stats))
    return 0



def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    an = sub.add_parser("analyze")
    an.add_argument("video")
    an.add_argument("--out", required=True)
    an.add_argument("--start", type=int, default=0)
    an.add_argument("--end", type=int, default=0)
    an.add_argument("--anchor", type=int, default=4, help="a frame where both faces are clearly visible; the LEFT face there is person A")
    an.add_argument("--swap-ab", action="store_true", help="make the RIGHT face at the anchor person A")
    an.add_argument("--max-coast", type=int, default=30)
    an.add_argument("--detector-score", type=float, default=0.4)
    an.add_argument("--debug", action="store_true")
    an.set_defaults(fn=cmd_analyze)
    mt = sub.add_parser("mattes")
    mt.add_argument("video")
    mt.add_argument("--tracks", required=True)
    mt.add_argument("--out", required=True)
    mt.add_argument("--start", type=int, required=True)
    mt.add_argument("--end", type=int, default=0)
    mt.add_argument("--photo1", choices=PERSONS, default="A", help="which tracked person gets photo 1")
    mt.add_argument("--contact-gap", type=float, default=0.6, help="the faces are in contact when the mouth centres are closer than this many face widths")
    mt.add_argument("--no-lips", action="store_true")
    mt.add_argument("--no-boundary", action="store_true")
    mt.add_argument("--foreground", action="store_true", help="ALSO keep what the occlusion model calls covered (hands, hair). OFF by default: on profile faces (a kiss) the model marks most of the face as covered; use keyframe corrections for hands instead")
    mt.add_argument("--lip-margin", type=float, default=0.6, help="protect this many mouth widths around the lips")
    mt.add_argument("--boundary-margin", type=float, default=0.04, help="grow each face outline by this many face widths before intersecting them")
    mt.add_argument("--face-scale", type=float, default=1.3, help="how much larger than the face box a person's swap may reach")
    mt.add_argument("--feather", type=float, default=0.012, help="edge softness in face widths")
    mt.add_argument("--detector-score", type=float, default=0.4)
    mt.add_argument("--mouth-zone", choices=("A", "B", "both"), default="",
                    help="soften ONE person's swap in a band around their mouth while the faces are in contact (A = the LEFT face at the anchor frame). OFF by default; leave it out to go back to the plain pack")
    d = MOUTH_ZONE_DEFAULTS
    mt.add_argument("--mouth-strength", type=float, default=d["strength"], help="0..1: the share of the ORIGINAL pixel shown in the band at full contact (0 = no change)")
    mt.add_argument("--mouth-reach", type=float, default=d["reach"], help="how many FACE widths the band reaches to each side of the mouth centre")
    mt.add_argument("--mouth-up", type=float, default=d["up"], help="the band starts this many face widths above the nose base")
    mt.add_argument("--mouth-down", type=float, default=d["down"], help="the band ends this many face widths below the lower lip")
    mt.add_argument("--mouth-gap-on", type=float, default=d["gap_on"], help="the band starts to fade in when the mouth centres are closer than this many face widths")
    mt.add_argument("--mouth-gap-full", type=float, default=d["gap_full"], help="the band is at full strength when the mouth centres are closer than this many face widths")
    mt.add_argument("--mouth-feather", type=float, default=d["feather"], help="edge softness of the band in face widths")
    mt.add_argument("--mouth-geometry", choices=("image", "aligned"), default="image",
                    help="image = the plain band above (default). aligned = OPTIONAL rotation-aware moustache band for a TURNED head (profile), placed behind the mouth and above the chin so the swapped beard is kept; "
                         "a frontal face keeps the plain band. Per template, off unless chosen. Recommended: --mouth-strength 0.75; 0.90 is not recommended as a general setting "
                         "(it lowered identity similarity on a clean-shaven reference)")
    ad = MOUTH_ALIGNED_DEFAULTS
    mt.add_argument("--mouth-u0", type=float, default=ad["u0"], help="aligned band centre, in FACE HEIGHTS from the mouth centre along the face (negative = behind the mouth, towards the cheek)")
    mt.add_argument("--mouth-v0", type=float, default=ad["v0"], help="aligned band centre, in face heights UP the face from the mouth centre")
    mt.add_argument("--mouth-a-front", type=float, default=ad["a_front"], help="aligned band half-reach towards the nose tip, in face heights")
    mt.add_argument("--mouth-a-back", type=float, default=ad["a_back"], help="aligned band half-reach away from the nose tip, in face heights")
    mt.add_argument("--mouth-b", type=float, default=ad["b"], help="aligned band half-height (up and down), in face heights")
    mt.add_argument("--mouth-turn-on", type=float, default=ad["turn_on"], help="head turn (nose tip in front of the jaw line, face heights) below which a face keeps the plain band")
    mt.add_argument("--mouth-turn-full", type=float, default=ad["turn_full"], help="head turn at which the aligned band is fully used")
    mt.add_argument("--keyframes", default="", help="JSON file of shapes to keep ORIGINAL (a hand over a face), marked on a few frames and followed between them: {\"keep\": [{\"label\", \"applies_to\": A|B|both, \"keys\": {\"200\": [[x, y], ...]}}]}")
    mt.add_argument("--debug-frames", default="")
    mt.set_defaults(fn=cmd_mattes)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
