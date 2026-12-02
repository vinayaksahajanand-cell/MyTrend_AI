#!/usr/bin/env python
"""Per-stage timing and cost summary from the worker's cost log (JSONL written by worker/costlog.py). CPU only, stdlib only, reads one file, changes nothing.

usage: py -3.12 -I scripts/perf_stage_report.py cost_log.jsonl [--rate 0.59] [--json]

MEASURED (read from the log): attempts, successes, failures, seconds per stage, GPU memory and utilisation peaks, wall seconds.
ESTIMATED (computed here, labelled as such): cost = seconds / 3600 x the hourly rate you pass with --rate. The rate is YOUR input (for example the console rate of the
GPU); the log's own rate_per_hour is used only when --rate is not given. This is the worker's busy time, NOT the provider's bill: idle time, cold starts, failed
starts and the provider's rounding are not in it. A missing number is reported as None and is never filled in.
"""
import argparse
import json
import sys
from statistics import mean

STAGE_ORDER = ["template_verify", "photo_download", "photo_validate", "render", "facefusion_processing", "render_overhead", "output_check", "finalize", "output_upload"]


def load(path):
    recs = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                recs.append(json.loads(line))
    return recs


def summarize(recs, rate=None):
    ok = [r for r in recs if r.get("outcome") == "completed"]
    failed = [r for r in recs if r.get("outcome") != "completed"]
    with_stages = [r for r in ok if isinstance(r.get("stage_seconds"), dict)]
    if rate is None:
        rates = [r["rate_per_hour"] for r in recs if r.get("rate_per_hour") is not None]
        rate = rates[-1] if rates else None
    stages = {}
    for name in STAGE_ORDER + sorted({k for r in with_stages for k in r["stage_seconds"]} - set(STAGE_ORDER)):
        vals = [r["stage_seconds"][name] for r in with_stages if name in r["stage_seconds"]]
        if vals:
            stages[name] = {"n": len(vals), "mean": round(mean(vals), 3), "min": min(vals), "max": max(vals)}
    wall = [r["wall_seconds"] for r in ok if r.get("wall_seconds") is not None]
    proc = [r["processing_seconds"] for r in ok if r.get("processing_seconds") is not None]
    cost = lambda s: None if (rate is None or not s) else round(mean(s) / 3600 * rate, 6)  # noqa: E731
    mem = [r["gpu_mem_peak_mib"] for r in ok if r.get("gpu_mem_peak_mib") is not None]
    util = [r["gpu_util_peak_pct"] for r in ok if r.get("gpu_util_peak_pct") is not None]
    return {
        "measured": {"attempts": len(recs), "successful": len(ok), "failed_or_retried": len(failed), "successful_with_stage_data": len(with_stages),
                     "mean_wall_seconds": round(mean(wall), 3) if wall else None, "mean_facefusion_processing_seconds": round(mean(proc), 3) if proc else None,
                     "gpu_mem_peak_mib_max": max(mem) if mem else None, "gpu_util_peak_pct_max": max(util) if util else None, "stage_seconds": stages},
        "estimated": {"label": "ESTIMATE: seconds / 3600 x rate; worker busy time only, not the provider's bill", "rate_per_hour": rate,
                      "processing_only_cost_per_successful_video": cost(proc), "worker_time_cost_per_successful_video": cost(wall)},
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("--rate", type=float, default=None, help="GPU price per hour (default: the rate stored in the log, if any)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        s = summarize(load(a.log), a.rate)
    except (OSError, ValueError) as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(s, indent=2, sort_keys=True))
        return 0
    m, e = s["measured"], s["estimated"]
    print("MEASURED  attempts=%d successful=%d failed_or_retried=%d (with stage data: %d)" % (m["attempts"], m["successful"], m["failed_or_retried"], m["successful_with_stage_data"]))
    print("          mean wall %s s | mean FaceFusion processing %s s | GPU mem peak max %s MiB | GPU util peak max %s %%"
          % (m["mean_wall_seconds"], m["mean_facefusion_processing_seconds"], m["gpu_mem_peak_mib_max"], m["gpu_util_peak_pct_max"]))
    if not m["stage_seconds"]:
        print("          no stage data in this log (written before stage timing existed, or no successful job yet)")
    for name, v in m["stage_seconds"].items():
        print("          %-22s mean %8.3f s   min %8.3f   max %8.3f   (n=%d)" % (name, v["mean"], v["min"], v["max"], v["n"]))
    print("ESTIMATED %s" % e["label"])
    print("          rate %s per hour | processing-only cost/video %s | worker-time cost/video %s"
          % (e["rate_per_hour"], e["processing_only_cost_per_successful_video"], e["worker_time_cost_per_successful_video"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
