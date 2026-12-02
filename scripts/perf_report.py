#!/usr/bin/env python
"""GPU performance validation: turns the downloaded logs into one report (CPU only, reads files, writes nothing unless --out is given; --out is never overwritten).
usage: py -3.12 -I scripts/perf_report.py --logs notes/perf_logs [--billed 0.28] [--rate 0.59] [--out notes/perf_report.md]
Reads: metrics_ALL.csv (18 columns, see run_perf.sh), verify_perf.csv, checker_timing.csv, psnr.csv, cost_estimate.txt, hardware.txt, jobs/perf_jobs_report.json.
MEASURED (from the Pod's own logs) and ESTIMATED (computed) values are printed separately; a missing value is written UNKNOWN, never invented. The decision rules are the ones
written down BEFORE the run in docs/GPU_BENCHMARK_PLAN.md section 2:
  Pixel Boost 512 stays unless processing rises by more than 10 % or the GPU memory peak exceeds 12 GiB (12288 MiB), compared with the in-session control A;
  16 threads are an adoption CANDIDATE only if processing is at least 5 % faster on BOTH tiers and every compared pair has PSNR above 40 dB (or identical);
  the fast checker is CONFIRMED if it is at least 30 % faster on the Pod CPU with identical verdict lines.
The warm-up run W is listed but excluded from every statistic."""
import argparse, csv, json, os, statistics, sys

# earlier real-GPU baselines (MEASURED, other Pods): results_session5.csv (Config B = swapper + gfpgan enhancer, so SLOWER than the worker pipeline) and the swapper-only runs
BASELINES = [
    ("Session 5, 1080p, Config B (WITH enhancer), 300 frames", 44.8, 47.4, 52.0, 59.1, 8023, 8903),
    ("Session 5, 720p, Config B (WITH enhancer), 300 frames", 37.3, 37.8, 44.2, 45.1, 8111, 8587),
    ("Quick Q1, 1080p, worker pipeline (swapper only, box), 280 frames", 32.6, 32.6, 37.1, 37.1, 7601, 7601),
    ("Gate 2A, 496x496, worker pipeline, 138 frames", 16.4, 16.4, 20.8, 23.1, 7012, 7012),
]


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def mean(xs):
    xs = [x for x in xs if x is not None]
    return statistics.mean(xs) if xs else None


def fmt(x, nd=1, unit=""):
    return "UNKNOWN" if x is None else ("%.*f%s" % (nd, x, unit))


def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--logs", required=True); ap.add_argument("--billed", type=float); ap.add_argument("--rate", type=float); ap.add_argument("--out")
    a = ap.parse_args(argv)
    if a.out and os.path.exists(a.out):
        print("REFUSED: %s exists (never overwritten)" % a.out); return 2
    L = lambda n: os.path.join(a.logs, n)
    rows = read_csv(L("metrics_ALL.csv"))
    if not rows:
        print("no metrics_ALL.csv rows in %s" % a.logs); return 1
    out = []; p = out.append
    p("# GPU performance validation report\n")
    ok = [r for r in rows if r["status"] == "OK" and r["rc"] == "0"]
    p("Runs: %d listed, %d OK, %d not OK (%s)\n" % (len(rows), len(ok), len(rows) - len(ok), ", ".join("%s=%s" % (r["run"], r["status"]) for r in rows if r["status"] != "OK") or "none"))
    groups = {}
    for r in ok:
        if r["run"] == "W":
            continue
        groups.setdefault((r["tier"], r["pixel_boost"], r["threads"], r["mask"]), []).append(r)
    p("## MEASURED: renders (worker command, 10 s clip, 300 frames; warm-up excluded)\n")
    p("| tier | pixel boost | threads | mask | n | processing s (mean, min-max) | total s (mean) | GPU mem peak MiB (max) | GPU mem avg MiB | GPU util peak % |")
    p("|---|---|---|---|---|---|---|---|---|---|")
    stat = {}
    for k in sorted(groups):
        g = groups[k]; pr = [num(r["seconds_processing_logged"]) for r in g]; tt = [num(r["seconds_total"]) for r in g]
        mp = [num(r["gpu_mem_peak_mib"]) for r in g]; ma = [num(r["gpu_mem_avg_mib"]) for r in g]; up = [num(r["gpu_util_peak_pct"]) for r in g]
        stat[k] = dict(proc=mean(pr), total=mean(tt), mem=max([x for x in mp if x is not None], default=None))
        prs = [x for x in pr if x is not None]
        p("| %s | %s | %s | %s | %d | %s (%s-%s) | %s | %s | %s | %s |" % (k[0], k[1], k[2], k[3], len(g), fmt(stat[k]["proc"]), fmt(min(prs) if prs else None), fmt(max(prs) if prs else None),
          fmt(stat[k]["total"]), fmt(stat[k]["mem"], 0), fmt(mean(ma), 0), fmt(max([x for x in up if x is not None], default=None), 0)))
    w = [r for r in rows if r["run"] == "W"]
    if w:
        p("\nWarm-up W (discarded): processing %s s, total %s s." % (w[0]["seconds_processing_logged"], w[0]["seconds_total"]))

    p("\n## Comparison with the earlier baselines (MEASURED on other Pods; the Pod and the pipeline differ, read with care)\n")
    p("| baseline | processing s | total s | GPU mem peak MiB |"); p("|---|---|---|---|")
    for n, p1, p2, t1, t2, m1, m2 in BASELINES:
        p("| %s | %s | %s | %s |" % (n, ("%.1f" % p1) if p1 == p2 else ("%.1f-%.1f" % (p1, p2)), ("%.1f" % t1) if t1 == t2 else ("%.1f-%.1f" % (t1, t2)), ("%d" % m1) if m1 == m2 else ("%d-%d" % (m1, m2))))

    p("\n## Decisions by the pre-agreed rules\n")
    A = stat.get(("1080", "off", "8", "box")); B = stat.get(("1080", "on", "8", "box")); C = stat.get(("1080", "on", "16", "box"))
    D = stat.get(("720", "on", "8", "box")); E = stat.get(("720", "on", "16", "box"))
    if A and B and A["proc"] and B["proc"]:
        rise = (B["proc"] / A["proc"] - 1) * 100; dm = (B["mem"] - A["mem"]) if (A["mem"] and B["mem"]) else None
        keep = rise <= 10 and (B["mem"] is not None and B["mem"] <= 12288)
        p("* **Pixel Boost 512** (B vs in-session control A, 1080p): processing %+.1f %% (%s -> %s s), GPU memory peak %s MiB (%s MiB vs control) -> **%s**" % (rise, fmt(A["proc"]), fmt(B["proc"]), fmt(B["mem"], 0), fmt(dm, 0), "KEEP" if keep else "REVIEW (rule exceeded)"))
    else:
        p("* **Pixel Boost 512**: UNKNOWN (runs A and B are not both OK)")
    psnr = read_csv(L("psnr.csv"))
    thr = [r for r in psnr if r["pair"].startswith("threads16_vs_8")]
    def psnr_ok(r):
        v = r["psnr_average_db"]
        return v == "inf" or (num(v) is not None and num(v) > 40)
    gains = []
    for fast, slow in ((C, B), (E, D)):
        gains.append(None if not (fast and slow and fast["proc"] and slow["proc"]) else (1 - fast["proc"] / slow["proc"]) * 100)
    if all(g is not None for g in gains) and thr:
        cand = all(g >= 5 for g in gains) and all(psnr_ok(r) for r in thr)
        p("* **16 threads** vs 8: 1080p %+.1f %%, 720p %+.1f %% faster; PSNR of the pairs: %s -> **%s**" % (gains[0], gains[1], ", ".join("%s %s dB" % (r["pair"], r["psnr_average_db"]) for r in thr), "ADOPTION CANDIDATE (needs its own code change and tests)" if cand else "KEEP 8"))
    else:
        p("* **16 threads**: UNKNOWN (needs OK runs B, C, D, E and the PSNR file)")
    ct = read_csv(L("checker_timing.csv"))
    d = [num(r["seconds"]) for r in ct if r["mode"] == "default"]; f = [num(r["seconds"]) for r in ct if r["mode"] == "fast"]
    vd = {r["verdict_line"] for r in ct if r["mode"] == "default"}; vf = {r["verdict_line"] for r in ct if r["mode"] == "fast"}
    if d and f and mean(d) and mean(f):
        gain = (1 - mean(f) / mean(d)) * 100; same = len(vd) == 1 and vd == vf
        p("* **Fast checker** on the Pod CPU: default %s s, --fast %s s (%.1f %% faster); verdict lines identical: %s -> **%s**" % (fmt(mean(d)), fmt(mean(f)), gain, "yes" if same else "NO", "CONFIRMED" if (gain >= 30 and same) else "NOT CONFIRMED"))
    else:
        p("* **Fast checker**: UNKNOWN (no checker_timing.csv)")
    hw = os.path.join(a.logs, "hardware.txt")
    if os.path.exists(hw):
        p("\nPod hardware (MEASURED): " + " | ".join(l.strip() for l in open(hw, encoding="utf-8") if l.strip()))
    ver = read_csv(L("verify_perf.csv"))
    if ver:
        p("\n## Output verification (the production checker, --fast, per output)\n"); p("| run | output | seconds | exit | verdict |"); p("|---|---|---|---|---|")
        for r in ver:
            p("| %s | %s | %s | %s | %s |" % (r["run"], r["output"], r["seconds"], r["exit_code"], r["verdict_line"][:110]))
    jr = L(os.path.join("jobs", "perf_jobs_report.json"))
    if os.path.exists(jr):
        j = json.load(open(jr, encoding="utf-8"))
        p("\n## MEASURED: real worker jobs (production Worker, checker %s, Pixel Boost %s)\n" % (j.get("checker"), j.get("pixel_boost")))
        p("Job wall mean: %s s. Stage means (s): %s" % (fmt(j.get("job_wall_mean_seconds")), json.dumps(j.get("stage_mean_seconds", {}), sort_keys=True)))
        p("Expectations: %s" % json.dumps(j.get("expectations", {}), sort_keys=True))
    else:
        p("\nWorker jobs: UNKNOWN (no perf_jobs_report.json)")
    p("\n## Cost\n")
    ce = L("cost_estimate.txt")
    p("ESTIMATE (not the bill): %s" % (open(ce, encoding="utf-8").read().strip() if os.path.exists(ce) else "UNKNOWN (no cost_estimate.txt)"))
    if a.billed is not None:
        p("CONFIRMED BILLED amount (owner-supplied from the RunPod billing page): $%.4f" % a.billed)
    else:
        p("Confirmed billed amount: UNKNOWN (pass --billed after reading the billing page)")
    if a.rate and ok:
        p("Per-render processing-only cost at $%.2f/h (ESTIMATE): %s" % (a.rate, "; ".join("%s/%s/%s: $%.4f" % (k[0], "PB" + k[1], "T" + k[2], v["proc"] / 3600 * a.rate) for k, v in sorted(stat.items()) if v["proc"])))
    text = "\n".join(out) + "\n"
    if a.out:
        with open(a.out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    print(text); return 0


if __name__ == "__main__":
    sys.exit(main())
