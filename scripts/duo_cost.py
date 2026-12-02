#!/usr/bin/env python
"""Cost and timing report for the D1 two-person Pod test (CPU only). Follows the GPU cost-tracking rules in CLAUDE.md. NOT RUN yet.

Reads the Pod's metrics row (metrics_D1_*.csv, 13 columns) and the facts YOU supply from the RunPod Console (hourly rate, Pod start and stop times, Pod status). The RunPod API is not used.
Never invents a number: anything not supplied prints as PENDING. Distinguishes
  processing-only cost = (processing seconds / 3600) x hourly rate        (pure GPU work: an estimate)
  allocated Pod cost   = (Pod running minutes / 60) x hourly rate         (what the Pod actually bills, incl. setup and idle)
and checks the allocated cost against the cap. Prints the mandatory "GPU WORK COMPLETED - COST REMINDER" block.
Writes a NEW CSV row file (refuses to overwrite).

usage: py -3.12 -I scripts/duo_cost.py --metrics notes/duo_logs/metrics_D1_P00X_a.csv --rate 0.60 [--pod-start "2026-12-02 10:15"] [--pod-stop "2026-12-02 10:31"]
        [--pod-status Unknown|Running|Stopped] [--saved yes|no] [--cap-usd 0.25] [--csv results_duo.csv]
Exit code 0 = report written, 2 = bad input (missing file, bad row, bad number).
"""
import argparse, csv, datetime as dt, os, sys

COLS = ["run", "selfie", "segment", "start_utc", "end_utc", "seconds_total", "seconds_processing_logged", "output_bytes", "gpu_mem_peak_mib", "gpu_util_peak_pct", "rc", "status", "sha256"]


def parse_time(s):
    s = s.strip().replace("Z", "+00:00")
    d = dt.datetime.fromisoformat(s.replace(" ", "T"))
    return d.replace(tzinfo=None) if d.tzinfo is None else d.astimezone(dt.timezone.utc).replace(tzinfo=None)


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def money(x):
    return "PENDING" if x is None else "$%.4f" % x


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--metrics", required=True); ap.add_argument("--rate", type=float, required=True)
    ap.add_argument("--pod-start"); ap.add_argument("--pod-stop")
    ap.add_argument("--pod-status", default="Unknown", choices=["Unknown", "Running", "Stopped"])
    ap.add_argument("--saved", default="no", choices=["yes", "no"]); ap.add_argument("--cap-usd", type=float, default=0.25)
    ap.add_argument("--csv", default="results_duo.csv")
    a = ap.parse_args(argv)
    if not (0 < a.rate <= 20) or not (0 < a.cap_usd <= 100):
        print("bad --rate or --cap-usd"); return 2
    if not os.path.isfile(a.metrics):
        print("missing metrics file: %s" % a.metrics); return 2
    rows = [r for r in csv.reader(open(a.metrics, encoding="utf-8")) if r]
    if len(rows) != 1 or len(rows[0]) != 13:
        print("expected exactly one metrics row with 13 columns in %s" % a.metrics); return 2
    m = dict(zip(COLS, rows[0]))
    if m["run"] != "D1":
        print("this report is for run D1, the row says '%s'" % m["run"]); return 2
    if os.path.exists(a.csv):
        print("REFUSING: %s already exists" % a.csv); return 2
    ok = m["status"] == "OK" and m["rc"] == "0"
    proc, total = num(m["seconds_processing_logged"]), num(m["seconds_total"])
    running_min = None
    if a.pod_start and a.pod_stop:
        try:
            running_min = (parse_time(a.pod_stop) - parse_time(a.pod_start)).total_seconds() / 60.0
        except ValueError:
            print("cannot read --pod-start / --pod-stop (use 'YYYY-MM-DD HH:MM')"); return 2
        if running_min < 0:
            print("--pod-stop is before --pod-start"); return 2
    proc_cost = None if proc is None else proc / 3600.0 * a.rate
    alloc = None if running_min is None else running_min / 60.0 * a.rate
    per_ok = alloc if ok else None
    cap_line = "PENDING (Pod start and stop times not supplied)" if alloc is None else ("WITHIN the $%.2f cap (%s)" % (a.cap_usd, money(alloc)) if alloc <= a.cap_usd else "OVER the $%.2f cap (%s): tell the owner" % (a.cap_usd, money(alloc)))
    with open(a.csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["run", "sources", "template", "status", "seconds_total", "seconds_processing_both_passes", "gpu_mem_peak_mib", "output_bytes", "hourly_rate_usd", "processing_only_cost_usd", "pod_running_minutes", "allocated_cost_usd", "cap_usd", "rating_left_face", "rating_right_face", "notes"])
        w.writerow([m["run"], m["selfie"], m["segment"], m["status"], m["seconds_total"], m["seconds_processing_logged"], m["gpu_mem_peak_mib"], m["output_bytes"], a.rate,
                    "" if proc_cost is None else "%.5f" % proc_cost, "" if running_min is None else "%.1f" % running_min, "" if alloc is None else "%.5f" % alloc, a.cap_usd, "", "", ""])
    print("GPU WORK COMPLETED - COST REMINDER")
    print("- GPU tasks completed: %s" % ("D1 two-person render (2 passes)" if ok else "D1 attempted, status %s (rc %s)" % (m["status"], m["rc"])))
    print("- GPU tasks remaining: none approved (any further run needs a new approval)")
    print("- Files safely saved locally: %s (as stated by the operator; check out\\duo, out\\duo_pass1, notes\\duo_logs)" % ("Yes" if a.saved == "yes" else "No / not confirmed"))
    print("- Pod status: %s" % a.pod_status)
    print("- Pod running time: %s" % ("PENDING" if running_min is None else "%.1f min" % running_min))
    print("- GPU hourly rate: $%.4f (as supplied from the console)" % a.rate)
    print("- Total estimated compute cost: %s [allocated Pod cost; cap check: %s]" % (money(alloc), cap_line))
    print("- Successful videos: %d" % (1 if ok else 0))
    print("- Failed videos: %d" % (0 if ok else 1))
    print("- Average processing time per video: %s (sum of both passes, as logged by FaceFusion; wall time %s s)" % ("PENDING" if proc is None else "%.2f s" % proc, "PENDING" if total is None else "%.1f" % total))
    print("- Average processing-only cost per video: %s (estimate)" % money(proc_cost))
    print("- Average allocated compute cost per successful video: %s" % ("n/a (no successful video)" if not ok else money(per_ok)))
    print("- GPU memory peak: %s MiB; output size: %s bytes" % (m["gpu_mem_peak_mib"], m["output_bytes"]))
    print("- Recommendation: %s" % ("Stop the Pod now if it is still running; a dedicated Pod keeps charging while idle." if a.pod_status != "Stopped" else "Pod is stopped; verify in the console that it shows STOPPED, never terminate it unless you choose to."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
