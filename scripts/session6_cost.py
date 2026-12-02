#!/usr/bin/env python
"""Session 6 cost and timing report (CPU only). Follows the GPU cost-tracking rules in CLAUDE.md.

Reads the Pod's metrics (logs6/metrics_s6_ALL.csv) and the user-supplied RunPod facts (hourly rate, Pod start and stop
times as shown in the RunPod Console; the API is not used). Never invents a missing number: anything not supplied is
printed as PENDING. Distinguishes:
  processing-only cost per render = (processing seconds / 3600) x hourly rate        (an estimate of pure GPU work)
  allocated Pod cost              = (Pod running minutes / 60) x hourly rate         (what the Pod actually bills, incl. idle/setup)
Writes the experiment CSV results_session6.csv (NEW file; refuses to overwrite; rating columns stay empty) and prints the
"GPU WORK COMPLETED - COST REMINDER" block.

usage: py -3.12 -I scripts/session6_cost.py --rate 0.60 [--pod-start "2026-11-27 10:15"] [--pod-stop "2026-11-27 10:40"]
        [--pod-status Unknown|Running|Stopped] [--saved yes|no] [--budget-usd 0.30] [--max-minutes 30]
        [--logs-dir notes/session6_logs] [--verify-csv results_session6_verify.csv] [--csv results_session6.csv]
Times may carry a Z or offset; naive times are taken as the same clock the console shows.
"""
import argparse, csv, datetime as dt, math, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return float("nan")


def fmt(x, nd=2, unit=""):
    return "PENDING" if (x is None or (isinstance(x, float) and math.isnan(x))) else ("%.*f%s" % (nd, x, unit))


def parse_t(s):
    if not s: return None
    return dt.datetime.fromisoformat(s.replace(" ", "T", 1) if "T" not in s else s)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rate", type=float, required=True, help="verified hourly rate in USD (read it in the RunPod Console)")
    ap.add_argument("--pod-start"); ap.add_argument("--pod-stop")
    ap.add_argument("--pod-status", default="Unknown"); ap.add_argument("--saved", default="no")
    ap.add_argument("--budget-usd", type=float, default=0.30); ap.add_argument("--max-minutes", type=float, default=30.0)
    ap.add_argument("--logs-dir", default=os.path.join(ROOT, "notes", "session6_logs"))
    ap.add_argument("--verify-csv", default=os.path.join(ROOT, "results_session6_verify.csv"))
    ap.add_argument("--csv", default=os.path.join(ROOT, "results_session6.csv"))
    a = ap.parse_args()
    if os.path.exists(a.csv):
        print("REFUSING: %s already exists (rename it to redo)" % a.csv); sys.exit(2)
    mpath = os.path.join(a.logs_dir, "metrics_s6_ALL.csv")
    if not os.path.exists(mpath):
        print("metrics file missing: %s" % mpath); sys.exit(2)
    metrics = list(csv.DictReader(open(mpath, encoding="utf-8")))
    verify = {}
    if os.path.exists(a.verify_csv):
        for r in csv.DictReader(open(a.verify_csv, encoding="utf-8")):
            verify[(r["variant"], "selfie" + r["selfie"], r["segment"])] = r
    rate = a.rate
    rows, ok_n, fail_n = [], 0, 0
    for i, m in enumerate(metrics):
        seg = m["segment"][:-4] if m["segment"].endswith(".mp4") else m["segment"]
        vr = verify.get((m["variant"], m["selfie"], seg))
        vstat = vr["checker_v2"] if vr else "NOT_CHECKED"
        success = m["status"] == "OK" and m["rc"] == "0" and (vstat in ("PASS", "NOT_CHECKED"))
        ok_n += success; fail_n += (not success)
        proc, tot = num(m["seconds_processing_logged"]), num(m["seconds_total"])
        rows.append({
            "date": (m["start_utc"] or "")[:10], "gpu": "A40 (RunPod Pod ps5kgq72hxzyo1)", "variant": m["variant"],
            "selfie": m["selfie"], "segment": seg, "run_order": i + 1, "start_utc": m["start_utc"], "end_utc": m["end_utc"],
            "seconds_total": m["seconds_total"], "seconds_processing_logged": m["seconds_processing_logged"],
            "gpu_mem_peak_mib": m["gpu_mem_peak_mib"], "gpu_util_peak_pct": m["gpu_util_peak_pct"],
            "output_bytes": m["output_bytes"], "rc": m["rc"], "pod_status": m["status"], "checker_v2": vstat,
            "hourly_rate_usd": rate,
            "processing_only_cost_usd": "" if math.isnan(proc) else "%.5f" % (proc / 3600 * rate),
            "render_wall_cost_usd": "" if math.isnan(tot) else "%.5f" % (tot / 3600 * rate),
            "rating_identity_1to5": "", "rating_artifacts_1to5": "",
            "notes": "cold first render (model load, possible downloads): timing not comparable" if i == 0 else ""})
    procs = [num(m["seconds_processing_logged"]) for m in metrics]
    tots = [num(m["seconds_total"]) for m in metrics]
    procs_ok = [p for p in procs if not math.isnan(p)]
    tot_proc = sum(procs_ok) if procs_ok else float("nan")
    tot_wall = sum(t for t in tots if not math.isnan(t)) if any(not math.isnan(t) for t in tots) else float("nan")
    proc_cost = tot_proc / 3600 * rate if not math.isnan(tot_proc) else float("nan")
    t0, t1 = parse_t(a.pod_start), parse_t(a.pod_stop)
    run_min = (t1 - t0).total_seconds() / 60 if (t0 and t1) else float("nan")
    alloc = run_min / 60 * rate if not math.isnan(run_min) else float("nan")
    avg_alloc = alloc / ok_n if (ok_n and not math.isnan(alloc)) else float("nan")
    avg_proc_s = tot_proc / len(procs_ok) if procs_ok else float("nan")
    avg_proc_cost = avg_proc_s / 3600 * rate if not math.isnan(avg_proc_s) else float("nan")
    with open(a.csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)

    flags = []
    if not math.isnan(alloc) and alloc > a.budget_usd: flags.append("OVER BUDGET: %.2f > %.2f USD" % (alloc, a.budget_usd))
    if not math.isnan(run_min) and run_min > a.max_minutes: flags.append("OVER TIME: %.1f > %.0f min" % (run_min, a.max_minutes))
    if rate > 0.60 + 1e-9: flags.append("RATE ABOVE THE APPROVED $0.60/hr: new approval was required before GPU work")
    done = ok_n
    print("\n**GPU WORK COMPLETED - COST REMINDER**")
    print("- GPU tasks completed: %d of 8 approved renders succeeded (E1 + E3 and their baselines)" % done)
    print("- GPU tasks remaining: %s" % ("None" if done == 8 else "%d render(s) not successful or not run" % (8 - done)))
    print("- Files safely saved locally: %s" % ("Yes (verify + backup passed)" if a.saved.lower() == "yes" else "No / not yet confirmed"))
    print("- Pod status: %s" % a.pod_status)
    print("- Pod running time: %s%s" % (fmt(run_min, 1, " min"), "" if not math.isnan(run_min) else " (needs the console start/stop times)"))
    print("- GPU hourly rate: $%.2f/hr (as supplied; check it in the console)" % rate)
    print("- Total estimated compute cost: allocated %s | processing-only %s (estimates; allocated includes idle and setup)"
          % (fmt(alloc, 3, " USD").replace("PENDING", "PENDING"), fmt(proc_cost, 3, " USD")))
    print("- Successful videos: %d" % ok_n)
    print("- Failed videos: %d" % fail_n)
    print("- Average processing time per video: %s" % fmt(avg_proc_s, 1, " s"))
    print("- Average processing-only cost per video: %s" % fmt(avg_proc_cost, 4, " USD"))
    print("- Average allocated compute cost per successful video: %s" % fmt(avg_alloc, 4, " USD"))
    for fl in flags: print("- WARNING: " + fl)
    print("- Recommendation: stop the Pod now in the RunPod Console unless more approved GPU work is queued (none is). "
          "Stop keeps the storage and ends GPU billing; Terminate deletes the Pod and possibly its storage: do NOT terminate.")
    print("\nRemember: a dedicated Pod keeps charging while running, even when idle.")
    print("\nTotals: render wall time %s | processing time %s | wrote %s" % (fmt(tot_wall, 1, " s"), fmt(tot_proc, 1, " s"), a.csv))


if __name__ == "__main__":
    main()
