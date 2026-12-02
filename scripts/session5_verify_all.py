#!/usr/bin/env python
"""Local, CPU-only: run verify_swap on every Session 5 output after download, append to a NEW results file.

Pairs files by name: out/session5/s<n>_B_<template stem>.mp4  <->  templates/<template stem>.mp4
usage: py -3.12 -I scripts/session5_verify_all.py
Writes results_session5_verify.csv (refuses to overwrite an existing one; delete or rename it yourself to redo).
Detects "no swap / partial swap" only. It does NOT detect distorted faces (Session 4 close-up case): that needs your eyes.
"""
import csv, glob, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verify_swap as v

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "results_session5_verify.csv")
if os.path.exists(OUT):
    print("REFUSING: %s already exists (rename or delete it first)" % OUT); sys.exit(2)

rows = []
for path in sorted(glob.glob(os.path.join(ROOT, "out", "session5", "s*_B_*.mp4"))):
    m = re.match(r"s(\d+)_B_(.+)\.mp4$", os.path.basename(path))
    if not m:
        continue
    selfie, stem = m.group(1), m.group(2)
    tmpl = os.path.join(ROOT, "templates", stem + ".mp4")
    if not os.path.exists(tmpl):
        print("no template for", path); continue
    t, o = v.probe(tmpl), v.probe(path)
    vals = v.changed_fractions(tmpl, path, t["w"], t["h"])
    sw = [x >= v.MIN_CHANGED for x in vals]
    n = len(vals); uns = n - sum(sw)
    run = best = 0
    for s in sw:
        run = 0 if s else run + 1
        best = max(best, run)
    problems = [k for k in ("w", "h", "frames") if t[k] != o[k]]
    status = "PASS" if (not problems and uns / max(n, 1) <= v.MAX_UNSWAPPED_SHARE and best <= v.MAX_UNSWAPPED_RUN) else "FAIL"
    rows.append([selfie, stem, status, n, uns, best, "%.4f" % (100 * sum(vals) / max(n, 1)), ";".join(problems)])
    print("selfie%s %-16s %s frames=%d unswapped=%d longest_run=%d" % (selfie, stem, status, n, uns, best))

with open(OUT, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["selfie", "template", "status", "frames", "unswapped_frames", "longest_unswapped_run", "mean_changed_pct", "structure_problems"])
    w.writerows(rows)
print("wrote", OUT)
