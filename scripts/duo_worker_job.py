#!/usr/bin/env python
"""First TWO-PERSON GPU test: real jobs through the PRODUCTION worker core on a Pod (docs/DUO_GPU_TEST_RUNSHEET.md). Test code, NOT part of the worker image.
Standard library plus the extracted worker package (out/perf_pkg/worker.zip). On the Pod:
  python3 /workspace/lab/duo_worker_job.py --config /workspace/lab/duo/duo_config.json --runs production,diagnostic --deploy-epoch <unix s> --rate 0.59 --pkg-dir /workspace/lab/duo/pkg
Local dry run: `--fake` replaces ONLY the checker, finalizer, decoder and model preflight by fakes; the runner stays the real FaceFusionRunner, so a stand-in `facefusion.py`
in config["ff_dir"] can be used (see scripts/tests/test_duo_job_py.py). Never use --fake on a Pod.
Runs (comma separated, in this order, one job each, a different user id per job so nothing is reused):
  production  the worker exactly as it is: JobService.submit with TWO photos and both 18+ confirmations -> claim -> validate -> pass 1 (photo 1 on slot 1) -> pass 2 (photo 2 on
              slot 2, on the pass-1 video) -> fast output check -> label check -> stored output. Its cost record carries stage_seconds, GPU peaks, render_overhead.
  diagnostic  the SAME code with ONE difference: the pass-1 intermediate video is moved to <duo_dir>/keep/ instead of deleted, so scripts/duo_verify.py can check, per face region,
              that pass 1 changed only the left person and pass 2 only the right one. (The worker itself always deletes the intermediate.)
Requirements checked first (any failure aborts before a job starts): the owner's adult confirmation for BOTH people in the config, the two photos and the template in the LF hash
record with matching SHA-256, two DIFFERENT photos, a two-person template whose registry entry is ACTIVE (the upload script writes an activated private copy), and a clock guard
counted from Deploy (no new job after --no-new-after, default 1200 s = T+20 min; nothing past --hard-stop, default 1500 s = T+25 min).
Output: <duo_dir>/logs/duo_jobs_report.json, outputs_sha256.txt (stored finals), <duo_dir>/keep/pass1_sha256.txt, and a final line  DUO_JOBS_SUCCESS jobs=N  or
DUO_JOBS_ABORTED reason="...". Never downloads or installs anything, never contacts RunPod or the network, deletes nothing outside the folders it creates."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import statistics
import sys
import time
from typing import Dict, List


def load_worker(pkg_dir):
    sys.path.insert(0, pkg_dir if pkg_dir else os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    import worker  # noqa: F401
    return worker


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True); ap.add_argument("--runs", default="production,diagnostic")
    ap.add_argument("--deploy-epoch", type=float); ap.add_argument("--fake", action="store_true"); ap.add_argument("--pkg-dir", default=None)
    ap.add_argument("--rate", type=float, default=None); ap.add_argument("--no-new-after", type=float, default=1200.0); ap.add_argument("--hard-stop", type=float, default=1500.0)
    a = ap.parse_args(argv)
    runs = [r.strip() for r in a.runs.split(",") if r.strip()]
    if not runs or len(runs) > 3 or any(r not in ("production", "diagnostic") for r in runs):
        print('DUO_JOBS_ABORTED reason="--runs must be a list of production/diagnostic, at most 3"'); return 2
    load_worker(a.pkg_dir)
    from worker.checks import VerifySwapChecker
    from worker.clockguard import SessionClock
    from worker.config import Limits
    from worker.core import Worker
    from worker.costlog import CostLog
    from worker.decode import FfmpegDecodeChecker
    from worker.fakes import FakeChecker, FakeDecoder, FakeFinalizer, FakeModelPreflight
    from worker.gate2a_run import (deploy_epoch_from_pod, facefusion_processes, gpu_compute_apps, read_hash_record, sha256_file, snapshot, tool_versions)
    from worker.janitor import Janitor
    from worker.jobs import JobStore
    from worker.models import ModelPreflight, parse_manifest, required_for
    from worker.provenance import LabelBakedFinalizer
    from worker.runner import FaceFusionRunner, PIXEL_BOOST
    from worker.service import JobService
    from worker.storage import LocalStorage
    from worker.templates import TemplateRegistry

    class KeepPass1Runner(FaceFusionRunner):
        """The production runner, except that the pass-1 intermediate is MOVED to keep_dir instead of deleted (diagnosis only; every command and every other step is unchanged)."""
        def __init__(self, *args, keep_dir: str, **kw):
            super().__init__(*args, **kw)
            self.keep_dir, self.kept = keep_dir, []

        def _discard_partial(self, path: str) -> None:
            if os.path.basename(path) == "pass1.mp4" and os.path.isfile(path) and os.path.getsize(path) > 0:
                os.makedirs(self.keep_dir, exist_ok=True)
                dst = os.path.join(self.keep_dir, "pass1_%d.mp4" % (len(self.kept) + 1))
                shutil.move(path, dst); self.kept.append(dst)
            else:
                FaceFusionRunner._discard_partial(path)

    with open(a.config, encoding="utf-8") as fh:
        cfg = json.load(fh)
    lab = cfg["duo_dir"]
    report: Dict = {"fake": a.fake, "pixel_boost": PIXEL_BOOST, "tools": tool_versions(), "jobs": []}
    for d in ("storage", "work", "logs", "keep"):
        os.makedirs(os.path.join(lab, d), exist_ok=True)

    def finish(ok: bool, reason: str = "") -> int:
        with open(os.path.join(lab, "logs", "duo_jobs_report.json"), "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=1, sort_keys=True, default=str)
        print(("DUO_JOBS_SUCCESS jobs=%d" % len(report["jobs"])) if ok else ('DUO_JOBS_ABORTED reason="%s"' % reason))
        return 0 if ok else 1

    epoch = a.deploy_epoch or (None if a.fake else deploy_epoch_from_pod())
    if epoch is None:
        return finish(False, "no --deploy-epoch and the Pod start time could not be read")
    clock = SessionClock(epoch, no_new_job_after_s=a.no_new_after, hard_stop_s=a.hard_stop)
    if not clock.allow_new_job():
        return finish(False, clock.reason_blocked() or "clock guard")
    if cfg.get("owner_confirmed_adult_1") is not True or cfg.get("owner_confirmed_adult_2") is not True:
        return finish(False, "the config does not carry the owner's adult confirmation for BOTH people (owner_confirmed_adult_1 and _2)")

    tpl_id = cfg["template_id"]
    limits = Limits(job_timeout_s=int(clock.cap_timeout(240.0)), lease_s=int(clock.cap_timeout(240.0)) + 60, heartbeat_s=10.0, max_attempts=1)
    store = JobStore(os.path.join(lab, "jobs.sqlite"), limits); storage = LocalStorage(os.path.join(lab, "storage"))
    registry = TemplateRegistry.load(cfg["templates_json"], cfg["templates_root"], limits)
    if not registry.is_available(tpl_id):
        return finish(False, "the template is not ACTIVE in the registry file given (the upload script writes an activated private copy; the draft stays inactive)")
    tpl = registry.get(tpl_id)
    if tpl.faces != 2 or tpl.face_slots is None or len(tpl.face_slots) != 2:
        return finish(False, "the template is not a two-person template with two face slots")
    costlog_path = os.path.join(lab, "logs", "cost_log.jsonl"); costlog = CostLog(costlog_path, a.rate if a.rate is not None else cfg.get("rate_per_hour"))
    if a.fake:
        checker, finalizer, decoder, models = FakeChecker(True), FakeFinalizer(), FakeDecoder(True), FakeModelPreflight(True)
    else:
        checker = VerifySwapChecker(cfg["verify_swap_script"], cfg.get("checker_python", "python3"), fast=True)       # as production (worker/serverless.py)
        finalizer = LabelBakedFinalizer(cfg.get("label_tolerance", 6.0)); decoder = FfmpegDecodeChecker()
        models = ModelPreflight(cfg["models_dir"], parse_manifest(cfg["manifest_sha"], cfg["manifest_crc"]), required_for([tpl.mask]))
    ff_dir, ff_py = cfg["ff_dir"], cfg["ff_python"]
    plain = FaceFusionRunner(ff_dir, ff_py)
    keeper = KeepPass1Runner(ff_dir, ff_py, keep_dir=os.path.join(lab, "keep"))
    work = os.path.join(lab, "work")
    worker = Worker(store, storage, registry, plain, checker, finalizer, work, limits, costlog, "duo-worker", decoder=decoder, models=models)
    service = JobService(store, storage, registry, limits); janitor = Janitor(store, storage, work, limits)
    models_dir = cfg.get("models_dir", ""); models_before = snapshot(models_dir) if not a.fake else {}

    t0 = time.time(); pre = models.check()
    report["model_preflight"] = {"ok": pre.ok, "problems": pre.problems, "checked": pre.checked, "rehashed": pre.rehashed, "seconds": round(time.time() - t0, 2)}
    if not pre.ok:
        return finish(False, "model preflight failed: " + "; ".join(pre.problems)[:200])

    p1, p2 = cfg["photo1_path"], cfg["photo2_path"]
    rec = read_hash_record(cfg["hash_record"])
    for label, path in (("photo 1", p1), ("photo 2", p2), ("template", registry.path(tpl))):
        if rec.get(os.path.basename(path)) != sha256_file(path):
            return finish(False, "%s is not in the hash record or does not match it" % label)
    d1, d2 = open(p1, "rb").read(), open(p2, "rb").read()
    if hashlib.sha256(d1).digest() == hashlib.sha256(d2).digest():
        return finish(False, "photo 1 and photo 2 are identical: a two-person job needs two different photos")
    report["photos"] = {"photo1": {"name": os.path.basename(p1), "bytes": len(d1), "sha256": hashlib.sha256(d1).hexdigest()[:16]},
                        "photo2": {"name": os.path.basename(p2), "bytes": len(d2), "sha256": hashlib.sha256(d2).hexdigest()[:16]}}
    report["template"] = {"id": tpl.id, "frames": tpl.frames, "width": tpl.width, "height": tpl.height, "mask": tpl.mask, "faces": tpl.faces,
                          "slots": [dict(order=s.order, position=s.position, reference_frame=s.reference_frame, distance=s.distance, mode=s.mode) for s in tpl.face_slots]}

    kept_for: Dict[str, str] = {}
    for n, kind in enumerate(runs, 1):
        if not clock.allow_new_job():
            return finish(False, "run %d (%s) not started: %s" % (n, kind, clock.reason_blocked()))
        worker.runner = keeper if kind == "diagnostic" else plain
        sub = service.submit("duo-%d" % n, tpl_id, d1, True, d2, True)         # photo 1 = slot 1 (left), photo 2 = slot 2 (right); both 18+ confirmations literally True
        t1 = time.time(); outcome = worker.process_one(); secs = time.time() - t1
        row = store.get(sub.job_id)
        recs = []
        if os.path.exists(costlog_path):
            with open(costlog_path, encoding="utf-8") as fh:
                recs = [json.loads(l) for l in fh if l.strip()]
        mine = [r for r in recs if r["job_id"] == sub.job_id]
        entry = {"n": n, "kind": kind, "job_id": sub.job_id, "state": row["state"], "attempts": row["attempts"], "error_code": row["error_code"], "seconds": round(secs, 2),
                 "outcome": getattr(outcome, "state", None), "cost_record": mine[-1] if mine else None}
        if kind == "diagnostic" and keeper.kept:
            kept_for[sub.job_id] = keeper.kept[-1]; entry["pass1_kept"] = keeper.kept[-1]
        report["jobs"].append(entry)
        print("run %d (%s): %s in %.1f s%s" % (n, kind, row["state"], secs, "" if not mine else ", stages %s" % json.dumps(mine[-1].get("stage_seconds"), sort_keys=True)))
        if row["state"] != "completed":
            return finish(False, "run %d (%s) ended %s (%s)" % (n, kind, row["state"], row["error_code"]))

    janitor_rep = janitor.run_once()
    uploads = [k for k, _ in storage.list_keys("uploads")]; outputs = [k for k, _ in storage.list_keys("outputs")]
    workdirs = os.listdir(work) if os.path.isdir(work) else []
    out_paths = {k: os.path.join(storage.root, *k.split("/")) for k in outputs}
    with open(os.path.join(lab, "logs", "outputs_sha256.txt"), "wb") as fh:
        for k in outputs:
            fh.write(("%s  %s\n" % (sha256_file(out_paths[k]), os.path.basename(k))).encode("ascii"))
    with open(os.path.join(lab, "keep", "pass1_sha256.txt"), "wb") as fh:
        for jid, path in kept_for.items():
            fh.write(("%s  %s\n" % (sha256_file(path), os.path.basename(path))).encode("ascii"))
    hashes = {k: sha256_file(p) for k, p in out_paths.items()}
    report["outputs"] = {"keys": outputs, "sha256": hashes, "all_identical": len(set(hashes.values())) == 1 and len(hashes) > 1,
                         "note": "the same two photos and template should give byte-identical finals (FaceFusion was deterministic in the benchmark); a difference is reported, not an error"}
    ex = {"all_jobs_completed": all(j["state"] == "completed" for j in report["jobs"]), "photos_deleted": not uploads, "work_and_temp_folders_gone": not workdirs,
          "one_output_per_run": len(outputs) == len(runs),
          "every_record_has_stage_seconds": all(j["cost_record"] and j["cost_record"].get("stage_seconds") for j in report["jobs"]),
          "pass1_kept_for_every_diagnostic_run": all(("pass1_kept" in j) == (j["kind"] == "diagnostic") for j in report["jobs"]),
          "kept_files_exist": all(os.path.isfile(p) for p in kept_for.values())}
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
    report["clock_elapsed_at_end_s"] = round(clock.elapsed(), 1)
    bad = [k for k, v in ex.items() if not v]
    return finish(not bad, "expectations failed: " + ", ".join(bad) if bad else "")


if __name__ == "__main__":
    sys.exit(main())
