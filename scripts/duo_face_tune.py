#!/usr/bin/env python
"""Duo template face tuning, measured on CPU (read-only: reads the template videos you name, writes nothing unless --json-out; never touches a source photo; no GPU, no Pod).

Why: a two-person job is two FaceFusion passes with reference-face tracking (worker/runner.py build_duo_commands). Pass k takes the faces of ONE reference frame, orders them, makes the face at
`position` the reference, and then swaps every face of every frame whose ArcFace distance to that reference is below `distance` AND that the detector found (score above --face-detector-score).
FaceFusion 3.9.2 (read from its source: face_selector.py, program.py; the face tracker is off by default) compares (1 - cosine)/2 of the ArcFace embeddings.
On turned (side) faces the embedding drifts and the detector confidence drops, so with the defaults (reference frame 0, distance 0.3, detector score 0.5) a dancer's face can be skipped (the
original face flashes back) or, with a loose distance, the OTHER person's face can be swapped by the wrong pass.

This tool replays that selection with the same detector and recogniser FaceFusion uses (yoloface_8n, arcface_w600k_r50, re-implemented in numpy by scripts/identity_measure.py, so small numeric
differences from FaceFusion are possible) and reports, per template and per person:
  kept   share of the sampled frames where the pass would pick the right face (the face is detected and within the distance)
  leak   share of the sampled frames where the pass would ALSO pick the other person's face (a wrong swap)
for (A) the registry defaults, (B) the defaults with a lower detector score (diagnostic: the worker keeps 0.5), (C) the best reference frame and distance found, and (D) selecting each person by
POSITION (left / right) with no embedding at all (registry slot `"mode": "position"`). It then RECOMMENDS one of: keep the defaults, tuned reference slots, or position slots, with the `face_slots`
JSON to paste into the template's registry entry. The score is min over both passes of (kept - 3 x wrong swaps): a wrong face on the wrong person is judged worse than a missed frame.
"Who is who" in every frame comes from tracking (box position plus embedding continuity) starting at the reference frame: a proxy for the truth, not ground truth. It assumes both people are
in view in every frame. It measures selection only; how the swapped face LOOKS is judged by eye on a real render.

  .venv_identity\\Scripts\\python.exe -I scripts/duo_face_tune.py [--frames 60] [--json-out F] NAME=video.mp4 [NAME=video.mp4 ...]
"""
import argparse
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import catalogue_probe as P  # noqa: E402  (pose helpers)
import identity_measure as im  # noqa: E402  (detector + recogniser, CPU)

DEFAULT_SCORE = 0.5         # FaceFusion's --face-detector-score default
LOW_SCORE = 0.3             # DIAGNOSTIC ONLY (line B): what a lower --face-detector-score would change. The worker keeps FaceFusion's default 0.5, so lines A, C and D use 0.5
TOLERANCE = 0.02            # a change must beat the registry defaults by more than this (objective points) to be recommended
DEFAULT_DIST = 0.3          # FaceFusion's --reference-face-distance default
GRID = [round(0.15 + 0.05 * i, 2) for i in range(8)]      # 0.15 .. 0.50 (FaceFusion's flag only accepts multiples of 0.05)
LEAK_WEIGHT = 3.0           # a wrong swap costs three times a missed one
MAX_FACES = 4               # per frame, the largest ones


def dist(a, b):
    """FaceFusion 3.9.2's reference-face distance (facefusion/face_selector.py compare_faces): (1 - cosine similarity of the two L2-normalised ArcFace embeddings) rescaled from 0..2 to 0..1,
    i.e. (1 - cos) / 2. A face is selected when this is BELOW --reference-face-distance."""
    return float(np.interp(1.0 - float(np.dot(a, b)), [0, 2], [0, 1]))


def center(box):
    return ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)


def track(frames, r):
    """Who is who in every frame, starting from reference frame r (index into `frames`). The two faces of the reference frame ordered left to right are person 0 and person 1; every other frame is
    matched to the previous one (box distance in face heights + embedding distance). Returns, per frame, (face index of person 0 or None, face index of person 1 or None)."""
    ref = sorted(frames[r]["faces"], key=lambda f: center(f["box"])[0])
    state0 = [(center(f["box"]), f["box"][3] - f["box"][1], f["emb"]) for f in ref[:2]]
    out = [None] * len(frames)
    out[r] = tuple(next(i for i, g in enumerate(frames[r]["faces"]) if g is f) for f in ref[:2])      # identity, not ==: the faces hold numpy arrays
    for rng in (range(r + 1, len(frames)), range(r - 1, -1, -1)):
        state = list(state0)
        for fi in rng:
            faces = frames[fi]["faces"]
            m = len(faces)

            def cost(p, j):
                (c, h, e) = state[p]
                cj = center(faces[j]["box"])
                return (((cj[0] - c[0]) ** 2 + (cj[1] - c[1]) ** 2) ** 0.5) / max(h, 1.0) + dist(e, faces[j]["emb"])
            best, pick = None, (None, None)
            for a in [None] + list(range(m)):
                for b in [None] + list(range(m)):
                    if a is not None and a == b:
                        continue
                    tot = (2.0 if a is None else cost(0, a)) + (2.0 if b is None else cost(1, b))
                    if best is None or tot < best:
                        best, pick = tot, (a, b)
            out[fi] = pick
            for p, j in enumerate(pick):
                if j is not None and cost(p, j) <= 2.0:
                    f = faces[j]
                    state[p] = (center(f["box"]), f["box"][3] - f["box"][1], f["emb"])
    return out


def slot_stats(frames, assign, r, k, d, score):
    """(kept, leak) for pass k (reference = person k of frame r) with distance d and detector score threshold, as shares of ALL sampled frames."""
    refemb = frames[r]["faces"][assign[r][k]]["emb"]
    kept = leak = 0
    for fi, fr in enumerate(frames):
        own, oth = assign[fi][k], assign[fi][1 - k]
        if own is not None:
            f = fr["faces"][own]
            kept += int(f["score"] > score and dist(refemb, f["emb"]) < d)
        if oth is not None:
            f = fr["faces"][oth]
            leak += int(f["score"] > score and dist(refemb, f["emb"]) < d)
    n = max(1, len(frames))
    return kept / n, leak / n


def evaluate(frames, r, d, score, assign=None):
    assign = assign or track(frames, r)
    per = [slot_stats(frames, assign, r, k, d, score) for k in (0, 1)]
    return {"reference_frame": frames[r]["idx"], "distance": d, "detector_score": score,
            "kept": [round(p[0], 3) for p in per], "leak": [round(p[1], 3) for p in per],
            "objective": round(min(p[0] - LEAK_WEIGHT * p[1] for p in per), 4)}


def positional_stats(frames, assign, k, score):
    """(kept, leak) when pass k picks its face by POSITION instead of by embedding: FaceFusion `--face-selector-mode one --face-selector-order <o>` swaps the FIRST face of the order in every frame
    (k = 0: left-right, the leftmost face; k = 1: right-left, the rightmost). No reference frame and no distance, so a face that turns away is still the same left or right face. The price: with
    only one face detected in a frame it picks that one, which can be the wrong person for that frame (counted as a wrong swap here)."""
    kept = leak = 0
    for fi, fr in enumerate(frames):
        vis = sorted((j for j, f in enumerate(fr["faces"]) if f["score"] > score), key=lambda j: center(fr["faces"][j]["box"])[0], reverse=(k == 1))
        if vis:
            kept += int(vis[0] == assign[fi][k])
            leak += int(vis[0] == assign[fi][1 - k])
    n = max(1, len(frames))
    return kept / n, leak / n


def evaluate_positional(frames, assign, score):
    per = [positional_stats(frames, assign, k, score) for k in (0, 1)]
    return {"detector_score": score, "kept": [round(p[0], 3) for p in per], "leak": [round(p[1], 3) for p in per], "objective": round(min(p[0] - LEAK_WEIGHT * p[1] for p in per), 4)}


def two_face_frames(frames):
    """Indexes (into frames) with exactly two faces the DEFAULT detector sees: the only frames FaceFusion can take a two-person reference from."""
    return [i for i, fr in enumerate(frames) if sum(1 for f in fr["faces"] if f["score"] > DEFAULT_SCORE) == 2 and len(fr["faces"]) == 2]


def choose(frames):
    """Best (reference frame, distance) at the worker's detector score (0.5) by the objective: min over both passes of (kept - 3 x leak). Ties: smaller distance, earlier frame."""
    best = None
    for r in two_face_frames(frames):
        assign = track(frames, r)
        for d in GRID:
            e = evaluate(frames, r, d, DEFAULT_SCORE, assign)
            key = (e["objective"], -d, -frames[r]["idx"])
            if best is None or key > best[0]:
                best = (key, e)
    return best[1] if best else None


def separation(frames, r, assign):
    """Distances to the reference for each person's OWN face (95th percentile) and the OTHER person's face (minimum): the room a distance threshold has."""
    out = []
    for k in (0, 1):
        refemb = frames[r]["faces"][assign[r][k]]["emb"]
        own = [dist(refemb, frames[i]["faces"][a[k]]["emb"]) for i, a in enumerate(assign) if a[k] is not None]
        oth = [dist(refemb, frames[i]["faces"][a[1 - k]]["emb"]) for i, a in enumerate(assign) if a[1 - k] is not None]
        out.append({"own_p95": round(float(np.percentile(own, 95)), 3) if own else None, "other_min": round(float(min(oth)), 3) if oth else None})
    return out


def analyse(frames):
    """The report dict for one template from its measured frames (pure given `frames`)."""
    n = len(frames)
    yaws = [P.face_yaw(f["lm5"]) for fr in frames for f in fr["faces"] if f["score"] > DEFAULT_SCORE]
    both_default = sum(1 for fr in frames if sum(1 for f in fr["faces"] if f["score"] > DEFAULT_SCORE) >= 2)
    both_low = sum(1 for fr in frames if len(fr["faces"]) >= 2)
    rep = {"frames": n, "frames_with_two_faces_at_0.5": both_default, "frames_with_two_faces_at_0.3": both_low,
           "turned_face_share": round(sum(1 for y in yaws if y >= P.FRONTAL_YAW) / max(1, len(yaws)), 3), "median_yaw_proxy": round(float(np.median(yaws)), 3) if yaws else None}
    cands = two_face_frames(frames)
    if not cands:
        rep["error"] = "no sampled frame shows exactly two faces at detector score 0.5: no reference frame exists"
        return rep
    r0 = next((i for i in cands if frames[i]["idx"] == 0), None)
    if r0 is not None:
        a0 = track(frames, r0)
        rep["A_defaults"] = evaluate(frames, r0, DEFAULT_DIST, DEFAULT_SCORE, a0)
        rep["B_lower_detector_score"] = evaluate(frames, r0, DEFAULT_DIST, LOW_SCORE, a0)
    else:
        rep["A_defaults"] = {"error": "frame 0 does not show exactly two faces: the registry default (reference frame 0) has no usable reference"}
    c = choose(frames)
    rep["C_tuned"] = c
    if c:
        rc = next(i for i in cands if frames[i]["idx"] == c["reference_frame"])
        assign_c = track(frames, rc)
        rep["separation_at_C_reference"] = separation(frames, rc, assign_c)
        rep["D_positional"] = evaluate_positional(frames, assign_c, DEFAULT_SCORE)
        rep["face_slots"] = [{"order": "left-right", "position": 0, "reference_frame": c["reference_frame"], "distance": c["distance"]},
                             {"order": "left-right", "position": 1, "reference_frame": c["reference_frame"], "distance": c["distance"]}]
        rep["recommended"] = recommend(rep)
    return rep


POSITION_SLOTS = [{"mode": "position", "order": "left-right"}, {"mode": "position", "order": "right-left"}]


def recommend(rep):
    """Keep the registry defaults when they are already (nearly) as good as anything else; otherwise the better of tuned reference slots and position slots (ties go to reference: the GPU-proven mode)."""
    a = rep.get("A_defaults", {}).get("objective")
    c, d = rep["C_tuned"]["objective"], rep["D_positional"]["objective"]
    mode, score = ("reference", c) if c >= d else ("position", d)
    if a is not None and a >= score - TOLERANCE:
        return {"mode": "defaults", "face_slots": None, "objective": {"defaults": a, "reference": c, "position": d},
                "why": "the registry defaults already score %.2f (best alternative %.2f): change nothing" % (a, score)}
    return {"mode": mode, "face_slots": rep["face_slots"] if mode == "reference" else POSITION_SLOTS, "objective": {"defaults": a, "reference": c, "position": d},
            "why": "%s selection scores %.2f against %s for the defaults" % (mode, score, "%.2f" % a if a is not None else "n/a (frame 0 has no usable reference)")}


def measure(models, path, nframes):
    w, h = im.probe(path)
    total = im.count_frames(path)
    idxs = sorted({0} | {int(round(i * (total - 1) / max(1, nframes - 1))) for i in range(nframes)})
    imgs = im.read_frames(path, idxs)
    frames = []
    for idx, img in zip(idxs, imgs):
        faces = []
        for f in models.detect(img)[:MAX_FACES]:
            emb, _ = models.embed(img, f["lm5"])
            faces.append({"box": [float(v) for v in f["box"]], "score": float(f["score"]), "lm5": f["lm5"], "emb": emb})
        frames.append({"idx": idx, "faces": faces})
    return frames


def fmt(e):
    if not e:
        return "-"
    if "error" in e:
        return e["error"]
    if "reference_frame" not in e:
        return "no reference frame, no distance          score>%.1f | kept person0 %3.0f%% person1 %3.0f%% | wrong swaps person0 %3.0f%% person1 %3.0f%%" % (
            e["detector_score"], 100 * e["kept"][0], 100 * e["kept"][1], 100 * e["leak"][0], 100 * e["leak"][1])
    return "frame %-4d dist %.2f score>%.1f | kept person0 %3.0f%% person1 %3.0f%% | wrong swaps person0 %3.0f%% person1 %3.0f%%" % (
        e["reference_frame"], e["distance"], e["detector_score"], 100 * e["kept"][0], 100 * e["kept"][1], 100 * e["leak"][0], 100 * e["leak"][1])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--frames", type=int, default=60, help="evenly spaced frames to analyse (frame 0 is always included)")
    ap.add_argument("--json-out")
    ap.add_argument("items", nargs="+", metavar="NAME=video.mp4")
    a = ap.parse_args(argv)
    jobs = []
    for it in a.items:                         # check EVERY input before loading any model
        name, _, path = it.partition("=")
        if not path or not os.path.isfile(path):
            print("REFUSED: %r needs NAME=existing_video.mp4" % it)
            return 2
        why = P.refuse_reason(path)            # the same guard as the catalogue validator: only .mp4 videos, never a personal-photo folder or file
        if why:
            print("REFUSED %s: %s" % (path, why))
            return 2
        jobs.append((name, path))
    im.DETECTOR_SCORE = LOW_SCORE            # detect everything above 0.3 once; the 0.5 view is a filter on the score
    models = im.Models()
    result = {}
    for name, path in jobs:
        rep = analyse(measure(models, path, a.frames))
        result[name] = rep
        print("== %s: %d frames | two faces at score>0.5: %d, at >0.3: %d | turned faces (yaw proxy >= %.2f): %.0f%% (median %s)" % (
            name, rep["frames"], rep["frames_with_two_faces_at_0.5"], rep["frames_with_two_faces_at_0.3"], P.FRONTAL_YAW, 100 * rep["turned_face_share"], rep["median_yaw_proxy"]))
        if "error" in rep:
            print("   " + rep["error"])
            continue
        print("   A registry defaults      :", fmt(rep["A_defaults"]))
        print("   B + lower detector score :", fmt(rep.get("B_lower_detector_score")))
        print("   C tuned                  :", fmt(rep["C_tuned"]))
        print("   D by position (no embed.):", fmt(rep.get("D_positional")))
        if rep.get("separation_at_C_reference"):
            s = rep["separation_at_C_reference"]
            print("   separation at C reference: own face p95 %s / %s, other person min %s / %s (the distance must sit between them)" % (s[0]["own_p95"], s[1]["own_p95"], s[0]["other_min"], s[1]["other_min"]))
            r = rep["recommended"]
            print("   RECOMMENDED              : %s (%s)" % (r["mode"], r["why"]))
            if r["face_slots"]:
                print("   face_slots to paste      :", json.dumps(r["face_slots"]))
    if a.json_out:
        with open(a.json_out, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
