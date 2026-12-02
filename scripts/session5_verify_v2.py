#!/usr/bin/env python
"""Session 5 re-verification with the v2 checker (face-map aware). CPU-only.

Reads out/session5/s<n>_B_<template stem>.mp4, pairs each with templates/<stem>.mp4 and the face map
notes/face_maps/<map stem>.json (720p templates reuse the 1080p map: same content, same frame indexes; this was
confirmed on the Session 5 outputs, where the 720p and 1080p runs left exactly the same frames unchanged).
Writes NEW file results_session5_verify_v2.csv. The original results_session5_verify.csv is never touched.
usage: py -3.12 -I scripts/session5_verify_v2.py
"""
import csv, glob, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verify_swap as v

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "results_session5_verify_v2.csv")
if os.path.exists(OUT):
    print("REFUSING: %s already exists" % OUT); sys.exit(2)

rows = []
for path in sorted(glob.glob(os.path.join(ROOT, "out", "session5", "s*_B_*.mp4"))):
    m = re.match(r"s(\d+)_B_(.+)\.mp4$", os.path.basename(path))
    if not m:
        continue
    selfie, stem = m.group(1), m.group(2)
    tmpl = os.path.join(ROOT, "templates", stem + ".mp4")
    map_stem = re.sub(r"_720$", "_1080", stem)
    mp = os.path.join(ROOT, "notes", "face_maps", map_stem + ".json")
    t, o = v.probe(tmpl), v.probe(path)
    face, fm = v.load_face_map(mp)
    problems = [k for k in ("w", "h", "frames") if t[k] != o[k]]
    if fm["frames"] != t["frames"]:
        problems.append("map_frames")
    vals = v.changed_fractions(tmpl, path, t["w"], t["h"])
    r = v.evaluate(vals, face, o["fps"])
    status = "FAIL" if (problems or r["status"] == "FAIL") else "PASS"
    rows.append([selfie, stem, status, r["frames"], r["counted"], r["excluded_no_face"], r["unswapped_face_frames"],
                 r["longest_run"], r["excluded_but_changed"], "%.4f" % (100 * r["mean_changed"]), ";".join(problems)])
    print("selfie%-3s %-16s %s face_frames=%d excluded_no_face=%d unswapped_face_frames=%d longest_run=%d"
          % (selfie, stem, status, r["counted"], r["excluded_no_face"], r["unswapped_face_frames"], r["longest_run"]))

with open(OUT, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["selfie", "template", "status_v2", "frames", "face_frames_counted", "excluded_no_face_frames",
                "unswapped_face_frames", "longest_unswapped_face_run", "excluded_frames_that_changed",
                "mean_changed_pct", "structure_problems"])
    w.writerows(rows)
print("wrote", OUT)
