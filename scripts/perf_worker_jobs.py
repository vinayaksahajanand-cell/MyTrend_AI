#!/usr/bin/env python
"""GPU performance validation: N real jobs through the PRODUCTION worker core on a Pod (docs/GPU_BENCHMARK_PLAN.md run group G). Test code, NOT part of the worker image.
Standard library plus the extracted worker package (out/perf_pkg/worker.zip). On the Pod, from any folder:
  python3 /workspace/lab/perf_worker_jobs.py --config /workspace/lab/perf/perf_config.json --jobs 2 --deploy-epoch <unix seconds> [--pkg-dir /workspace/lab/perf/pkg]
Local dry run (fake runner, no GPU, no FaceFusion):  python scripts/perf_worker_jobs.py --config <config> --jobs 2 --fake --deploy-epoch <now>
What it does: the same Worker as production (real FaceFusionRunner with the Pixel Boost 512 command, VerifySwapChecker with fast=True exactly like worker/serverless.py
unless --checker slow, LabelBakedFinalizer, ffmpeg decode check, model preflight), jobs submitted through JobService with the 18+ confirmation, processed one after another;
every attempt's cost-log record carries stage_seconds (template_verify, photo_download, photo_validate, render, facefusion_processing, render_overhead, output_check,
finalize, output_upload) plus GPU memory/utilisation peaks. It adds nothing to the job path. Requirements checked first: the owner's adult confirmation in the config, the photo
and the template in the LF hash record with matching SHA-256, a clock guard counted from Deploy (no new job after --no-new-after, nothing past --hard-stop; defaults 1920/2400 s).
Output: <perf_dir>/logs/perf_jobs_report.json and a final line  PERF_JOBS_SUCCESS jobs=N  or  PERF_JOBS_ABORTED reason="...".
Never downloads or installs anything, never contacts RunPod or the network, deletes nothing outside the folders it creates."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import sys
import time
from typing import Dict, List


def load_worker(pkg_dir):
    if pkg_dir:
        sys.path.insert(0, pkg_dir)
    else:
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))      # repo checkout (local dry run / tests)
    import worker  # noqa: F401  (fails with a clear ImportError if the package is not there)
    return worker


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True); ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--deploy-epoch", type=float); ap.add_argument("--fake", action="store_true")
    ap.add_argument("--checker", choices=["fast", "slow"], default="fast"); ap.add_argument("--pkg-dir", default=None)
    ap.add_argument("--no-new-after", type=float, default=1920.0); ap.add_argument("--hard-stop", type=float, default=2400.0)
    a = ap.parse_args(argv)
    if not 1 <= a.jobs <= 5:
        print('PERF_JOBS_ABORTED reason="--jobs must be 1 to 5"'); return 2
    load_worker(a.pkg_dir)
    from worker.checks import VerifySwapChecker
    from worker.clockguard import SessionClock
    from worker.config import Limits
    from worker.core import Worker
    from worker.costlog import CostLog
    from worker.decode import FfmpegDecodeChecker
    from worker.fakes import FakeChecker, FakeDecoder, FakeFinalizer, FakeModelPreflight, FakeRunner
    from worker.gate2a_run import (deploy_epoch_from_pod, facefusion_processes, gpu_compute_apps, read_hash_record, sha256_file, snapshot, tool_versions)
    from worker.janitor import Janitor
    from worker.jobs import JobStore
    from worker.models import ModelPreflight, parse_manifest, required_for
    from worker.provenance import LabelBakedFinalizer
    from worker.runner import FaceFusionRunner, PIXEL_BOOST
    from worker.service import JobService
    from worker.storage import LocalStorage
    from worker.templates import TemplateRegistry

    with open(a.config, encoding="utf-8") as fh:
        cfg = json.load(fh)
    lab = cfg["perf_dir"]; report: Dict = {"fake": a.fake, "checker": a.checker, "pixel_boost": PIXEL_BOOST, "tools": tool_versions(), "jobs": []}
    for d in ("storage", "work", "logs"):
        os.makedirs(os.path.join(lab, d), exist_ok=True)
    rep_path = os.path.join(lab, "logs", "perf_jobs_report.json")

    def finish(ok: bool, reason: str = "") -> int:
        with open(rep_path, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=1, sort_keys=True, default=str)
        print(("PERF_JOBS_SUCCESS jobs=%d" % len(report["jobs"])) if ok else ('PERF_JOBS_ABORTED reason="%s"' % reason))
        return 0 if ok else 1

    epoch = a.deploy_epoch or (None if a.fake else deploy_epoch_from_pod())
    if epoch is None:
        return finish(False, "no --deploy-epoch and the Pod start time could not be read")
    clock = SessionClock(epoch, no_new_job_after_s=a.no_new_after, hard_stop_s=a.hard_stop)
    if not clock.allow_new_job():
        return finish(False, clock.reason_blocked() or "clock guard")
    if cfg.get("owner_confirmed_adult") is not True:
        return finish(False, "config does not carry the owner's adult confirmation (owner_confirmed_adult: true)")

    tpl_id = cfg["template_id"]
    # job timeout 240 s capped to the time left; with the default no-new-job limit (T+32) and hard stop (T+40) a job started in time always ends before the hard stop
    limits = Limits(job_timeout_s=int(clock.cap_timeout(240.0)), lease_s=int(clock.cap_timeout(240.0)) + 60, heartbeat_s=10.0, max_attempts=1)
    store = JobStore(os.path.join(lab, "jobs.sqlite"), limits); storage = LocalStorage(os.path.join(lab, "storage"))
    registry = TemplateRegistry.load(cfg["templates_json"], cfg["templates_root"], limits); tpl = registry.get(tpl_id)
    costlog_path = os.path.join(lab, "logs", "cost_log.jsonl"); costlog = CostLog(costlog_path, cfg.get("rate_per_hour"))
    if a.fake:
        runner, checker, finalizer, decoder, models = FakeRunner("ok"), FakeChecker(True), FakeFinalizer(), FakeDecoder(True), FakeModelPreflight(True)
    else:
        runner = FaceFusionRunner(cfg["ff_dir"], cfg["ff_python"])
        checker = VerifySwapChecker(cfg["verify_swap_script"], cfg.get("checker_python", "python3"), fast=(a.checker == "fast"))
        finalizer = LabelBakedFinalizer(cfg.get("label_tolerance", 6.0)); decoder = FfmpegDecodeChecker()
        models = ModelPreflight(cfg["models_dir"], parse_manifest(cfg["manifest_sha"], cfg["manifest_crc"]), required_for([tpl.mask]))
    work = os.path.join(lab, "work")
    worker = Worker(store, storage, registry, runner, checker, finalizer, work, limits, costlog, "perf-worker", decoder=decoder, models=models)
    service = JobService(store, storage, registry, limits); janitor = Janitor(store, storage, work, limits)
    models_dir = cfg.get("models_dir", ""); models_before = snapshot(models_dir) if not a.fake else {}

    t0 = time.time(); pre = models.check()
    report["model_preflight"] = {"ok": pre.ok, "problems": pre.problems, "checked": pre.checked, "rehashed": pre.rehashed, "seconds": round(time.time() - t0, 2)}
    if not pre.ok:
        return finish(False, "model preflight failed: " + "; ".join(pre.problems)[:200])
    photo = cfg["photo_path"]
    if not a.fake:
        rec = read_hash_record(cfg["hash_record"])
        if rec.get(os.path.basename(photo)) != sha256_file(photo):
            return finish(False, "photo is not in the hash record or does not match it")
        tp = registry.path(tpl)
        if rec.get(os.path.basename(tp)) != sha256_file(tp):
            return finish(False, "template is not in the hash record or does not match it")
    with open(photo, "rb") as fh:
        data = fh.read()
    report["photo"] = {"name": os.path.basename(photo), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()[:16]}
    report["template"] = {"id": tpl.id, "frames": tpl.frames, "width": tpl.width, "height": tpl.height, "mask": tpl.mask}

    for i in range(1, a.jobs + 1):
        if not clock.allow_new_job():
            return finish(False, "job %d not started: %s" % (i, clock.reason_blocked()))
        sub = service.submit("perf-%d" % i, tpl_id, data, True)        # a different user per job: no idempotent reuse
        t1 = time.time(); outcome = worker.process_one(); secs = time.time() - t1
        row = store.get(sub.job_id)
        recs = []
        if os.path.exists(costlog_path):
            with open(costlog_path, encoding="utf-8") as fh:
                recs = [json.loads(l) for l in fh if l.strip()]
        mine = [r for r in recs if r["job_id"] == sub.job_id]
        report["jobs"].append({"n": i, "job_id": sub.job_id, "state": row["state"], "attempts": row["attempts"], "error_code": row["error_code"], "seconds": round(secs, 2),
                               "outcome": getattr(outcome, "state", None), "cost_record": mine[-1] if mine else None})
        print("job %d: %s in %.1f s%s" % (i, row["state"], secs, "" if not mine else ", stages %s" % json.dumps(mine[-1].get("stage_seconds"), sort_keys=True)))
        if row["state"] != "completed":
            return finish(False, "job %d ended %s (%s)" % (i, row["state"], row["error_code"]))
    janitor_rep = janitor.run_once()
    uploads = [k for k, _ in storage.list_keys("uploads")]; outputs = [k for k, _ in storage.list_keys("outputs")]
    workdirs = os.listdir(work) if os.path.isdir(work) else []
    with open(os.path.join(lab, "logs", "outputs_sha256.txt"), "wb") as fh:
        for k in outputs:
            fh.write(("%s  %s\n" % (sha256_file(os.path.join(storage.root, *k.split("/"))), os.path.basename(k))).encode("ascii"))
    ex = {"all_jobs_completed": all(j["state"] == "completed" for j in report["jobs"]), "photos_deleted": not uploads, "work_and_temp_folders_gone": not workdirs,
          "one_output_per_job": len(outputs) == a.jobs,
          "every_record_has_stage_seconds": all(j["cost_record"] and j["cost_record"].get("stage_seconds") for j in report["jobs"])}
    if not a.fake:
        ex["models_folder_unchanged"] = snapshot(models_dir) == models_before
        ex["no_facefusion_process_left"] = not facefusion_processes()
        apps = gpu_compute_apps()
        if apps is not None:
            ex["gpu_free"] = apps == 0
    report["janitor"] = janitor_rep; report["expectations"] = ex
    stages: Dict[str, List[float]] = {}
    for j in report["jobs"]:
        for k, v in ((j["cost_record"] or {}).get("stage_seconds") or {}).items():
            stages.setdefault(k, []).append(v)
    report["stage_mean_seconds"] = {k: round(statistics.mean(v), 3) for k, v in sorted(stages.items())}
    report["job_wall_mean_seconds"] = round(statistics.mean(j["seconds"] for j in report["jobs"]), 2)
    report["clock_elapsed_at_end_s"] = round(clock.elapsed(), 1)
    bad = [k for k, v in ex.items() if not v]
    return finish(not bad, "expectations failed: " + ", ".join(bad) if bad else "")


if __name__ == "__main__":
    sys.exit(main())
