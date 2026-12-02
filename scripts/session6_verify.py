#!/usr/bin/env python
"""Session 6 output verification (CPU only). Checks the 8 approved renders, nothing else.

For every expected output (E1 + E3 and their baselines) it checks:
  1. the file exists;
  2. structure matches its segment template (width, height, frame count, fps, duration);
  3. checker v2 (scripts/verify_swap.py, face-map aware): every frame where the template has a face is swapped;
  4. SHA-256 of the local file equals the SHA-256 the Pod wrote itself (logs6/outputs_sha256.txt), i.e. the download is intact;
  5. the Pod-side metrics row (rc and status) if metrics_s6_ALL.csv is present.
Writes a NEW CSV (refuses to overwrite). Prints a verdict. Exit code 0 only if all 8 are present, PASS and hash-matched.
It cannot see distorted faces or holes punched by the occlusion mask: that needs the review sheets and your eyes.

usage: py -3.12 -I scripts/session6_verify.py [--out-dir out/session6] [--logs-dir notes/session6_logs] [--csv results_session6_verify.csv]
"""
import argparse, csv, hashlib, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verify_swap as v

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MALE, FEMALE = "male02_seg150-230_1080", "female02_seg030-095_1080"
EXPECTED = [("2", "B", MALE), ("2", "E1", MALE), ("28", "B", MALE), ("28", "E1", MALE),
            ("6", "B", FEMALE), ("6", "E3", FEMALE), ("17", "B", FEMALE), ("17", "E3", FEMALE)]


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_sha_list(path):
    out = {}
    if not os.path.exists(path):
        return None
    for line in open(path, encoding="utf-8", errors="replace"):
        m = re.match(r"^([0-9a-f]{64})\s+\*?(.+?)\s*$", line)
        if m:
            out[m.group(2)] = m.group(1)
    return out


def read_metrics(path):
    rows = {}
    if not os.path.exists(path):
        return None
    for r in csv.DictReader(open(path, encoding="utf-8")):
        rows[(r["variant"], r["selfie"], re.sub(r"\.mp4$", "", r["segment"]))] = r
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", default=os.path.join(ROOT, "out", "session6"))
    ap.add_argument("--logs-dir", default=os.path.join(ROOT, "notes", "session6_logs"))
    ap.add_argument("--csv", default=os.path.join(ROOT, "results_session6_verify.csv"))
    a = ap.parse_args()
    if os.path.exists(a.csv):
        print("REFUSING: %s already exists (rename it to redo)" % a.csv); sys.exit(2)
    pod_hashes = read_sha_list(os.path.join(a.logs_dir, "outputs_sha256.txt"))
    metrics = read_metrics(os.path.join(a.logs_dir, "metrics_s6_ALL.csv"))
    rows, all_ok = [], True
    for sel, var, seg in EXPECTED:
        name = "s%s_%s_%s.mp4" % (sel, var, seg)
        path = os.path.join(a.out_dir, name)
        tmpl = os.path.join(ROOT, "templates", seg + ".mp4")
        fmap = os.path.join(ROOT, "notes", "face_maps", seg + ".json")
        rec = {"file": name, "selfie": sel, "variant": var, "segment": seg, "present": os.path.exists(path),
               "structure": "", "checker_v2": "", "frames": "", "face_frames": "", "excluded_no_face": "",
               "unswapped_face_frames": "", "longest_unswapped_run": "", "no_face_frames_changed": "",
               "mean_changed_pct": "", "sha256_local": "", "hash_vs_pod": "NO_LIST", "pod_rc": "", "pod_status": "", "notes": ""}
        if not rec["present"]:
            rec["checker_v2"] = "MISSING"; all_ok = False; rows.append(rec); print("%-48s MISSING" % name); continue
        try:
            t, o = v.probe(tmpl), v.probe(path)
            face, fm = v.load_face_map(fmap)
            problems = [k for k in ("w", "h", "frames") if t[k] != o[k]]
            if abs(t["fps"] - o["fps"]) > 0.01: problems.append("fps")
            if abs(t["dur"] - o["dur"]) > 0.1: problems.append("duration")
            if fm["frames"] != t["frames"]: problems.append("face_map_frames")
            vals = v.changed_fractions(tmpl, path, t["w"], t["h"])
            r = v.evaluate(vals, face, o["fps"])
        except Exception as e:  # noqa
            rec["checker_v2"] = "ERROR"; rec["notes"] = str(e)[:120]; all_ok = False; rows.append(rec); print("%-48s ERROR %s" % (name, e)); continue
        status = "FAIL" if (problems or r["status"] == "FAIL") else "PASS"
        rec.update({"structure": "OK" if not problems else ";".join(problems), "checker_v2": status, "frames": r["frames"],
                    "face_frames": r["counted"], "excluded_no_face": r["excluded_no_face"],
                    "unswapped_face_frames": r["unswapped_face_frames"], "longest_unswapped_run": r["longest_run"],
                    "no_face_frames_changed": r["excluded_but_changed"], "mean_changed_pct": "%.4f" % (100 * r["mean_changed"])})
        rec["sha256_local"] = sha256_file(path)
        if pod_hashes is not None:
            rec["hash_vs_pod"] = "MATCH" if pod_hashes.get(name) == rec["sha256_local"] else "MISMATCH"
        if metrics is not None:
            m = metrics.get((var, "selfie" + sel, seg))
            if m: rec["pod_rc"], rec["pod_status"] = m["rc"], m["status"]
            else: rec["notes"] = "no metrics row"
        ok = status == "PASS" and rec["structure"] == "OK" and rec["hash_vs_pod"] == "MATCH"
        all_ok = all_ok and ok
        rows.append(rec)
        print("%-48s %s structure=%s face_frames=%s unswapped=%s longest_run=%s hash=%s pod_rc=%s"
              % (name, status, rec["structure"], rec["face_frames"], rec["unswapped_face_frames"],
                 rec["longest_unswapped_run"], rec["hash_vs_pod"], rec["pod_rc"] or "-"))
    cols = list(rows[0].keys())
    with open(a.csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols); w.writeheader(); w.writerows(rows)
    present = sum(1 for r in rows if r["present"])
    verdict = "ALL 8 VERIFIED" if (all_ok and present == 8) else "NOT FULLY VERIFIED"
    if pod_hashes is None: verdict += " (Pod hash list missing: download integrity NOT checked)"
    print("\nVERDICT: %s (present %d/8). Wrote %s" % (verdict, present, a.csv))
    sys.exit(0 if (all_ok and present == 8) else 1)


if __name__ == "__main__":
    main()
