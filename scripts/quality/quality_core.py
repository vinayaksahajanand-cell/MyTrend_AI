"""Batch quality system: the PURE logic (stdlib only, no cv2, no FaceFusion, so it is tested anywhere). Written 2026-12-18.

What is here
  geometry        iou, contact between two faces, tracking of the people of a template across scanned frames
  slots           which person (0 = left, 1 = right) each photo goes on, from a registry entry's face_slots
  features        a template scan summarised into numbers (faces found, contact share, face size, turned faces, motion)
  classification  solo / duo_apart / duo_hug / duo_kiss / group / unknown, with the reason and how sure it is (measured or name only)
  grading         the same PASS / FAIL / NEEDS VISUAL REVIEW rule for every check, thresholds per category
The image-side code (qc_image.py) and the batch orchestrator (batch_scan.py) import this module; profiles.py holds the setting profiles and the plan.

Statuses: PASS, FAIL, "NEEDS VISUAL REVIEW", "N/A" (the check does not apply), "NO RENDER" (there is no output video to check yet).
A render is never PASS because a check could not run: an unmeasurable check is NEEDS VISUAL REVIEW.
"""
from __future__ import annotations

import math
import re
from typing import Dict, List, Optional, Sequence, Tuple

PASS, FAIL, REVIEW, NA, NO_RENDER = "PASS", "FAIL", "NEEDS VISUAL REVIEW", "N/A", "NO RENDER"
STATUSES = (PASS, FAIL, REVIEW, NA, NO_RENDER)

# ---------------------------------------------------------------------------------------------- geometry


def box_w(b: Sequence[float]) -> float:
    return float(b[2] - b[0])


def box_h(b: Sequence[float]) -> float:
    return float(b[3] - b[1])


def iou(a: Sequence[float], b: Sequence[float]) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = box_w(a) * box_h(a) + box_w(b) * box_h(b) - inter
    return inter / union if union > 0 else 0.0


def in_contact(a: Sequence[float], b: Sequence[float], gap_ratio: float = 0.15, overlap_min: float = 0.02) -> bool:
    """Two face boxes touch or overlap: the overlap is at least overlap_min of the smaller box, or the gap between them is under gap_ratio of the narrower face."""
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)                    # horizontal gap (0 when the boxes overlap sideways)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    if dx == 0.0 and dy == 0.0:                                 # the boxes intersect
        ix = min(a[2], b[2]) - max(a[0], b[0])
        iy = min(a[3], b[3]) - max(a[1], b[1])
        small = min(box_w(a) * box_h(a), box_w(b) * box_h(b))
        return small > 0 and (ix * iy) / small >= overlap_min
    return math.hypot(dx, dy) < gap_ratio * min(box_w(a), box_w(b))


# Two faces "touch" (a kiss, faces pressed together) when the two MOUTH centres are closer than this many mean face widths.
# Measured on rk_sunset_hug (2026-12-18, 62 scanned frames): 0.36-0.49 before frame 128, 0.15-0.22 on frames 152-224 (the kiss), 0.29-0.31 at the end.
# Overlap of the face BOXES cannot be used: it was 20-50 % on every frame of that clip.
MOUTH_CONTACT_RATIO = 0.25


def mouths_close(fa: dict, fb: dict, ratio: float = MOUTH_CONTACT_RATIO) -> Optional[bool]:
    """True when the two faces' mouth centres are under `ratio` mean face widths apart; None when a mouth point is missing."""
    ma, mb = fa.get("mouth"), fb.get("mouth")
    if not ma or not mb:
        return None
    w = (box_w(fa["box"]) + box_w(fb["box"])) / 2.0
    return w > 0 and math.hypot(ma[0] - mb[0], ma[1] - mb[1]) / w < ratio


def row_contact(row: dict, min_det: float = 0.15) -> bool:
    """Are the two strongest faces of a scanned frame touching? Mouth distance when the scan has mouth points, else half of the smaller box overlapping."""
    fs = sorted([f for f in row["faces"] if f["det"] >= min_det], key=lambda f: -f["det"])[:2]
    if len(fs) < 2:
        return False
    m = mouths_close(fs[0], fs[1])
    return m if m is not None else in_contact(fs[0]["box"], fs[1]["box"], gap_ratio=0.0, overlap_min=0.5)


def centre_x(b: Sequence[float]) -> float:
    return (b[0] + b[2]) / 2.0


def track_people(rows: List[dict], persons: int, min_iou: float = 0.3, min_det: float = 0.15) -> List[Optional[List[List[float]]]]:
    """The boxes of `persons` people on every scanned frame of a TEMPLATE, person 0 = the left one at the start, person 1 = the right one.

    rows: [{"frame": n, "faces": [{"box": [x1, y1, x2, y2], "det": score}, ...]}, ...] in frame order. The people are picked on the first frame that shows `persons`
    faces at detector score >= min_det (the strongest ones, left to right) and followed by overlap with their previous box; a frame where a person is not found carries
    the previous box. Frames before the first full frame take the first full frame's boxes. Returns one entry per row ([[box, ...]] or None when nobody was ever found)."""
    if persons < 1 or persons > 2:
        return [None] * len(rows)
    start = None
    for i, r in enumerate(rows):
        fs = [f for f in r["faces"] if f["det"] >= min_det]
        if len(fs) >= persons:
            start = i
            break
    if start is None:
        return [None] * len(rows)
    top = sorted(sorted([f for f in rows[start]["faces"] if f["det"] >= min_det], key=lambda f: -f["det"])[:persons], key=lambda f: centre_x(f["box"]))
    init = [list(map(float, f["box"])) for f in top]
    out: List[Optional[List[List[float]]]] = [None] * len(rows)
    prev = init
    for i in range(start, len(rows)):
        fs = [f for f in rows[i]["faces"] if f["det"] >= min_det]
        cur = []
        for k in range(persons):
            other = prev[1 - k] if persons == 2 else None
            best = None
            best_s = -9.0
            for f in fs:
                s = iou(f["box"], prev[k]) - (0.5 * iou(f["box"], other) if other is not None else 0.0)
                if s > best_s:
                    best, best_s = f, s
            cur.append(list(map(float, best["box"])) if best is not None and iou(best["box"], prev[k]) >= min_iou else list(prev[k]))
        out[i] = cur
        prev = cur
    for i in range(start):
        out[i] = [list(b) for b in init]
    return out


# ---------------------------------------------------------------------------------------------- detection score distributions


def _quantile(vals: Sequence[float], q: float) -> float:
    s = sorted(vals)
    if not s:
        return 0.0
    k = (len(s) - 1) * q
    lo, hi = int(math.floor(k)), int(math.ceil(k))
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def detection_stats(rows: List[dict], persons: int, floor: float = 0.15) -> Optional[dict]:
    """The score distributions of GENUINE and FALSE face detections on a scanned template, for choosing a detector score (profiles.detector_decision).

    Genuine = the detection that sits on a tracked person (overlap >= 0.5 with that person's box, see track_people); false = a detection that overlaps no tracked
    person (< 0.3), for example a sleeve or a label. The classification follows the people through the clip, not the score rank, so a weak genuine face is not
    mistaken for a false one. Only detections at or above the scan's score `floor` exist in the data: a statement about a threshold below the floor cannot be made.
    Returns None when there is nothing to describe (no rows, not a two-person template, nobody found) or the rows are malformed: scan data is advisory, so a bad
    row must never raise out of a report."""
    try:
        if persons != 2 or not rows:
            return None
        tracks = track_people(rows, persons, min_det=floor)
        genuine: List[float] = []
        extras: List[dict] = []
        missed = frames = 0
        for r, tr in zip(rows, tracks):
            if not tr:
                continue
            frames += 1
            fs = [f for f in r["faces"] if f["det"] >= floor]
            for tb in tr:
                best = max(fs, key=lambda f: iou(f["box"], tb), default=None)
                if best is not None and iou(best["box"], tb) >= 0.5:
                    genuine.append(float(best["det"]))
                else:
                    missed += 1                   # the person's box was carried, the detector did not find the face at this floor
            for f in fs:
                if all(iou(f["box"], tb) < 0.3 for tb in tr):
                    extras.append({"frame": r.get("frame"), "det": float(f["det"]), "box": [int(round(v)) for v in f["box"]]})
        if frames == 0 or not genuine:
            return None
        fr = [r.get("frame") for r in rows if isinstance(r.get("frame"), int)]
        gaps = sorted(b - a for a, b in zip(fr, fr[1:]) if b > a)
        stride = gaps[len(gaps) // 2] if gaps else 1                  # frames between two scanned frames (the median gap)
        ex = sorted(e["det"] for e in extras)
        mean = sum(ex) / len(ex) if ex else 0.0
        sd = math.sqrt(sum((x - mean) ** 2 for x in ex) / len(ex)) if ex else 0.0
        return {"persons": persons, "floor": floor, "frames": frames, "stride": stride, "missed": missed,
                "genuine": {"n": len(genuine), "min": round(min(genuine), 3), "p05": round(_quantile(genuine, 0.05), 3), "median": round(_quantile(genuine, 0.5), 3)},
                "extras": {"n": len(ex), "frames": sorted({e["frame"] for e in extras if e["frame"] is not None}), "scores": [round(x, 3) for x in ex],
                           "max": round(max(ex), 3) if ex else None, "mean": round(mean, 4) if ex else None, "sd": round(sd, 4) if ex else None,   # 4 places: the rule decides on these, not on rounded values
                           "boxes": [e["box"] for e in extras][:6]}}
    except (KeyError, TypeError, ValueError, ZeroDivisionError, IndexError, AttributeError):
        return None


# ---------------------------------------------------------------------------------------------- slots


def photo_to_person(face_slots: Optional[List[dict]], persons: int) -> Tuple[List[int], bool]:
    """For photo 1, photo 2 (the slots of a registry entry) -> the person (0 = left, 1 = right) it goes on, plus True when this had to be assumed.
    Same rule as worker/templates.py: no slots on a two-person template = photo 1 on the left person, photo 2 on the right person. A slot is {order: left-right |
    right-left, position: n (default 0)}; position n of the order is the n-th person from that side."""
    if persons == 1:
        return [0], False
    if not face_slots or len(face_slots) != 2:
        return [0, 1], True
    out = []
    for s in face_slots:
        p = int(s.get("position", 0) or 0)
        order = s.get("order", "left-right")
        out.append(p if order == "left-right" else persons - 1 - p)
    if sorted(out) != [0, 1]:
        return [0, 1], True
    return out, False


# ---------------------------------------------------------------------------------------------- template features


def summarize_scan(rows: List[dict], width: int, height: int, persons: int, stride: int = 1) -> dict:
    """A template scan (rows as in track_people, each face may carry "yaw" = nose offset from the eye midpoint over the eye distance) -> numbers.
    found_frac     share of scanned frames with at least `persons` faces at detector 0.15
    contact_frac   share of scanned frames where the two people's mouths are close (MOUTH_CONTACT_RATIO; two-person templates)
    face_w_frac    median face width / frame width
    profile_frac   share of scanned frames with a face turned away (|yaw| >= 0.6)
    motion         median centre move of the tracked faces between scanned frames, in face widths per frame (stride-corrected)"""
    n = len(rows)
    if n == 0:
        return {"frames_scanned": 0, "stride": stride, "found_frac": 0.0, "contact_frac": 0.0, "face_w_frac": 0.0, "profile_frac": 0.0, "motion": 0.0, "max_faces": 0, "median_faces": 0}
    counts = [len([f for f in r["faces"] if f["det"] >= 0.15]) for r in rows]
    widths, turned, contact = [], 0, 0
    for r in rows:
        fs = [f for f in r["faces"] if f["det"] >= 0.15]
        widths += [box_w(f["box"]) for f in fs]
        if any(f.get("yaw") is not None and abs(f["yaw"]) >= 0.6 for f in fs):
            turned += 1
        if persons == 2 and row_contact(r):
            contact += 1
    tracks = track_people(rows, persons)
    moves = []
    for i in range(1, n):
        if tracks[i] and tracks[i - 1]:
            for a, b in zip(tracks[i], tracks[i - 1]):
                moves.append(math.hypot(centre_x(a) - centre_x(b), (a[1] + a[3]) / 2.0 - (b[1] + b[3]) / 2.0) / max(1.0, box_w(b)) / max(1, stride))
    med = lambda v: sorted(v)[len(v) // 2] if v else 0.0  # noqa: E731
    return {"frames_scanned": n, "stride": stride, "found_frac": round(sum(1 for c in counts if c >= persons) / n, 3), "contact_frac": round(contact / n, 3),
            "face_w_frac": round(med(widths) / float(width), 3) if width else 0.0, "profile_frac": round(turned / n, 3), "motion": round(med(moves), 3),
            "max_faces": max(counts), "median_faces": med(counts)}


# ---------------------------------------------------------------------------------------------- classification

KISS_WORDS = ("kiss", "romance", "romantic", "lip", "smooch", "love")
HUG_WORDS = ("hug", "embrace", "cuddle", "dance_duo", "slow_dance", "wedding")


def name_hints(entry: dict, catalog_entry: Optional[dict] = None) -> Tuple[bool, bool]:
    """(kiss hint, hug hint) from the id, the title and the catalogue category. A hint is only a hint: measured contact decides when a scan exists."""
    text = " ".join([str(entry.get("id", "")), str((catalog_entry or {}).get("title", "")), str((catalog_entry or {}).get("category", ""))]).lower()
    text = re.sub(r"[^a-z0-9]+", "_", text)
    return any(w in text for w in KISS_WORDS), any(w in text for w in HUG_WORDS)


def classify(entry: dict, features: Optional[dict] = None, catalog_entry: Optional[dict] = None) -> dict:
    """{"category", "confidence": "measured" | "name only", "reasons": [...], "flags": [...]} for one registry entry.
    Categories: solo, duo_apart, duo_hug, duo_kiss, group (3+), unknown (the entry does not say how many people).
    Flags (need a template scan, so they are empty without one): small_face, profile_heavy, fast_motion, long_contact, face_loss_risk, extra_faces."""
    persons = entry.get("faces")
    reasons: List[str] = []
    flags: List[str] = []
    if not isinstance(persons, int) or persons < 1:
        return {"category": "unknown", "confidence": "name only", "reasons": ["the registry entry has no usable 'faces' number"], "flags": []}
    kiss, hug = name_hints(entry, catalog_entry)
    measured = bool(features and features.get("frames_scanned"))
    if measured:
        f = features
        if f["face_w_frac"] and f["face_w_frac"] < 0.07:
            flags.append("small_face")
        if f["profile_frac"] >= 0.25:
            flags.append("profile_heavy")
        if f["motion"] >= 0.35:
            flags.append("fast_motion")
        if f["contact_frac"] >= 0.5:
            flags.append("long_contact")
        if f["found_frac"] < 0.9:
            flags.append("face_loss_risk")
        if f["max_faces"] > persons:
            flags.append("extra_faces")
    if persons == 1:
        return {"category": "solo", "confidence": "measured" if measured else "name only", "reasons": ["registry says one person"], "flags": flags}
    if persons >= 3:
        return {"category": "group", "confidence": "name only", "reasons": ["registry says %d people" % persons], "flags": flags}
    if measured:
        c = features["contact_frac"]
        reasons.append("faces touch or overlap on %d%% of the scanned frames" % round(100 * c))
        if (kiss and c >= 0.10) or c >= 0.60:
            cat = "duo_kiss"
        elif c >= 0.10 or hug:
            cat = "duo_hug"
        else:
            cat = "duo_apart"
        if kiss:
            reasons.append("name or category suggests a kiss")
        if hug:
            reasons.append("name suggests a hug or dance")
        return {"category": cat, "confidence": "measured", "reasons": reasons, "flags": flags}
    if kiss:
        return {"category": "duo_kiss", "confidence": "name only", "reasons": ["name or category suggests a kiss (no template scan on this PC)"], "flags": flags}
    if hug:
        return {"category": "duo_hug", "confidence": "name only", "reasons": ["name suggests a hug or dance (no template scan on this PC)"], "flags": flags}
    return {"category": "duo_apart", "confidence": "name only", "reasons": ["two people, no hint of contact in the name (no template scan on this PC)"], "flags": flags}


# ---------------------------------------------------------------------------------------------- grading

# Initial thresholds. They come from the rk_sunset_hug work (CPU renders and two real GPU renders, one pair of photos) and from out/facefusion_quality_v8..v10; they are
# NOT proven on other templates. Fractions are of the frames of the template, applied to frames (a scanned frame stands for `stride` frames).
DEFAULT_THRESHOLDS = {
    "frame_tolerance": 10,                                   # same as OUTPUT_FRAME_TOLERANCE of the worker
    "faces": {"pass": 0.01, "fail": 0.03},                   # frames with fewer faces than people (K9: at most 2 of 245)
    "original": {"pass": 0.015, "fail": 0.04},               # frames where a person keeps the ORIGINAL face (K8: at most 3 of 245)
    "own_cos": 0.10,                                         # ArcFace cosine to the person's own photo counts as "is the person" (K13)
    "identity_free": {"pass": 0.90, "fail": 0.60},           # share of frames with the person recognised, faces apart
    "identity_contact": {"pass": 0.80, "fail": 0.45},        # same, faces touching (the measure is noisy there, so the bands are wider)
    "wrong": {"pass": 0.015, "fail": 0.05},                  # frames where the face looks MORE like the other photo (cos_other >= 0.20 and 0.15 above cos_own)
    "dark": {"limit": 0.10, "hard": 0.15, "pass": 0.015, "fail": 0.04, "photo_margin": 0.10},   # new dark pixels on the lower face (K11) beyond what the photo itself has
    "flicker_spike": {"ratio": 4.0, "min": 2.0},             # a spike = a frame whose frame-to-frame change is over max(min, ratio x the median); any spike is NEEDS VISUAL REVIEW, never FAIL (a repaired frame is one)
    "flicker_vs_baseline": 1.25,                             # K12: was 1.05 for CPU renders; a render that went through the one-frame repair is re-encoded (+11 % measured 12-18), so only a clear regression is flagged
}


def grade_frames(n_frames: float, total: int, pass_frac: float, fail_frac: float, min_pass: int = 2, min_fail: int = 7) -> str:
    """PASS when n_frames <= max(min_pass, floor(pass_frac * total)); FAIL when n_frames >= max(min_fail, ceil(fail_frac * total)); else NEEDS VISUAL REVIEW."""
    lim_pass = max(min_pass, int(math.floor(pass_frac * total)))
    lim_fail = max(min_fail, int(math.ceil(fail_frac * total)))
    if n_frames <= lim_pass:
        return PASS
    if n_frames >= lim_fail:
        return FAIL
    return REVIEW


def grade_share(share: Optional[float], pass_at: float, fail_below: float) -> str:
    """A share of frames that should be HIGH (people recognised): PASS at pass_at or more, FAIL below fail_below, in between NEEDS VISUAL REVIEW, None = review."""
    if share is None:
        return REVIEW
    if share >= pass_at:
        return PASS
    if share < fail_below:
        return FAIL
    return REVIEW


def overall(checks: Dict[str, dict]) -> str:
    """FAIL if any check FAILs, else NEEDS VISUAL REVIEW if any needs it, else PASS (N/A checks do not count; no checks at all = NO RENDER)."""
    st = [c["status"] for c in checks.values() if c["status"] != NA]
    if not st:
        return NO_RENDER
    if FAIL in st:
        return FAIL
    if REVIEW in st:
        return REVIEW
    return PASS


def merge_thresholds(base: dict, over: Optional[dict]) -> dict:
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in base.items()}
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        else:
            out[k] = v
    return out


def runs(frames: Sequence[int], gap: int = 1) -> List[Tuple[int, int]]:
    """[3, 4, 5, 9] -> [(3, 5), (9, 9)] (frames closer than gap+1 join one run)."""
    out: List[Tuple[int, int]] = []
    for f in sorted(frames):
        if out and f - out[-1][1] <= gap:
            out[-1] = (out[-1][0], f)
        else:
            out.append((f, f))
    return out


def fmt_runs(frames: Sequence[int], limit: int = 8) -> str:
    rs = runs(frames)
    parts = ["%d" % a if a == b else "%d-%d" % (a, b) for a, b in rs[:limit]]
    return ", ".join(parts) + (" ..." if len(rs) > limit else "") if parts else "none"


def format_check(tpl: dict, out: dict, tolerance: int = 10) -> dict:
    """File-level check of an output against its template. tpl / out: {"frames", "w", "h", "fps", "tags": (space, primaries, trc, range), "audio": n}.
    FAIL: a different size or fps, or more than `tolerance` frames apart, or no readable video. NEEDS VISUAL REVIEW: 1..tolerance frames apart, or colour tags / audio differ."""
    if not out or not out.get("frames"):
        return {"status": FAIL, "value": "no readable video", "note": ""}
    bad, soft = [], []
    if (tpl["w"], tpl["h"]) != (out["w"], out["h"]):
        bad.append("size %dx%d vs template %dx%d" % (out["w"], out["h"], tpl["w"], tpl["h"]))
    if tpl["fps"] != out["fps"]:
        bad.append("fps %s vs template %s" % (out["fps"], tpl["fps"]))
    d = abs(int(out["frames"]) - int(tpl["frames"]))
    if d > tolerance:
        bad.append("%d frames vs template %d (more than %d apart)" % (out["frames"], tpl["frames"], tolerance))
    elif d:
        soft.append("%d frames vs template %d" % (out["frames"], tpl["frames"]))
    tt, ot = tuple(tpl.get("tags") or ()), tuple(out.get("tags") or ())
    if tt and ot and any(a != "unknown" and a != b for a, b in zip(tt, ot)):      # a template without colour tags is not a difference
        soft.append("colour tags %s vs template %s" % (out.get("tags"), tpl.get("tags")))
    if (tpl.get("audio") or 0) and not (out.get("audio") or 0):
        soft.append("the template has audio and the output has none")
    if bad:
        return {"status": FAIL, "value": "; ".join(bad + soft), "note": ""}
    if soft:
        return {"status": REVIEW, "value": "; ".join(soft), "note": ""}
    return {"status": PASS, "value": "%d frames, %dx%d, %s fps" % (out["frames"], out["w"], out["h"], out["fps"]), "note": ""}

# ---------------------------------------------------------------------------------------------- slot check (template only)
def slot_picks(faces: List[dict], orders: List[str], score: float) -> dict:
    """One frame. `faces` = detections at the low floor ({"box", "det"}). The two real people = the two best detections; left person = smaller box left edge.
    For every order the worker would use, the face FIRST in that order among the detections >= `score` is the pick. Returns the people and, per slot, which one was picked."""
    best = sorted(faces, key=lambda f: -f["det"])[:2]
    out = {"people": len(best), "slots": []}
    if len(best) < 2:
        out["slots"] = [None] * len(orders)
        return out
    left, right = sorted(best, key=lambda f: f["box"][0])
    usable = [f for f in faces if f["det"] >= score]
    for order in orders:
        if not usable:
            out["slots"].append("none")
            continue
        key = (lambda f: f["box"][0])
        first = sorted(usable, key=key, reverse=(order == "right-left"))[0] if order in ("left-right", "right-left") else None
        if first is None:
            out["slots"].append("unknown order")
        elif first is left:
            out["slots"].append("left")
        elif first is right:
            out["slots"].append("right")
        else:
            out["slots"].append("other")          # a face that is neither of the two people (a false detection) is first in the order
    return out


def slot_summary(rows: List[dict], orders: List[str], score: float, expected: Optional[List[str]] = None) -> dict:
    """Share of frames on which slot k picks the person it should (slot 1 = left, slot 2 = right unless `expected` says otherwise) and what it picks instead. Never raises: bad data = no verdict."""
    expected = expected or ["left", "right"]
    try:
        n = len(rows)
        if n == 0:
            return {"frames": 0, "verdict": "NO DATA"}
        picks = [slot_picks(r["faces"], orders, score) for r in rows]
        res = {"frames": n, "slots": []}
        for k, order in enumerate(orders):
            got = [p["slots"][k] for p in picks if p["slots"][k] is not None]
            tally: dict = {}
            for g in got:
                tally[g] = tally.get(g, 0) + 1
            right_n = tally.get(expected[k], 0)
            wrong = [r["frame"] for r, p in zip(rows, picks) if p["slots"][k] not in (None, expected[k])]
            res["slots"].append({"slot": k + 1, "order": order, "expected": expected[k], "correct_frames": right_n, "share": round(right_n / max(1, len(got)), 3), "picked": tally,
                                 "wrong_frames": wrong[:40], "wrong_total": len(wrong)})
        res["no_two_people_frames"] = sum(1 for p in picks if p["people"] < 2)
        res["verdict"] = "PASS" if all(s["share"] >= 0.98 for s in res["slots"]) else "FAIL"
        return res
    except (KeyError, TypeError, ValueError, IndexError, AttributeError):
        return {"frames": 0, "verdict": "NO DATA"}
