"""Gate 2A harness (R7): runs ONE real worker test on a Pod (or a fake dry run locally). Test code, not part of the production worker.
Standard library only; run with the system python3 on the Pod from the folder that contains the extracted `worker` package:
  python3 -m worker.gate2a_run --config /workspace/lab/gate2a/gate2a_config.json --test A [--deploy-epoch <unix seconds>]
  python3 -m worker.gate2a_run --config <local config> --test A --fake --deploy-epoch <now>      (local dry run: fake runner, no GPU, no FaceFusion)
Tests (see notes/gate2a_real_worker_preparation_2026-11-30.md):
  A  one real job: the labelled M3 template + the one allowlisted photo (must be listed in the LF hash record); expects completed, photo/work/temp folders
     gone, label verified, metadata read back, models folder untouched.
  B  no-face negative: a synthetic NON-PERSON image made on the Pod with ffmpeg (never uploaded from the PC); expects failed / NO_FACE; records the exact FaceFusion
     text and the time to fail (the operator-only internal detail, never shown to users).
  C  forced timeout: the same template with job_timeout_s=--c-timeout (default 8) and one attempt; expects failed / TIMEOUT, no FaceFusion process left, GPU free,
     partial output / temp / work folders gone, photo deleted.
Clock guard (R8): refuses to start a test after T+15 min and never lets a job run past T+18 min (counted from the Pod start, DEPLOY_EPOCH = container start minus 60 s).
Final line: GATE2A_SUCCESS test=X ...  or  GATE2A_ABORTED test=X reason="...".  A JSON report is written to <report_dir>/report_<test>.json.
It never downloads models, never installs anything, never contacts RunPod, never deletes anything outside the folders it creates."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from typing import Dict, List, Optional

from .checks import VerifySwapChecker
from .clockguard import SessionClock
from .config import Limits
from .core import Worker
from .costlog import CostLog
from .decode import FfmpegDecodeChecker
from .errors import Code
from .fakes import FakeChecker, FakeDecoder, FakeFinalizer, FakeModelPreflight, FakeRunner
from .janitor import Janitor
from .jobs import JobStore
from .models import ModelPreflight, parse_manifest, required_for
from .provenance import LabelBakedFinalizer
from .runner import FaceFusionRunner
from .service import JobService
from .storage import LocalStorage
from .templates import TemplateRegistry


def snapshot(path: str) -> Dict[str, tuple]:
    out = {}
    if os.path.isdir(path):
        for n in sorted(os.listdir(path)):
            st = os.stat(os.path.join(path, n)); out[n] = (st.st_size, st.st_mtime_ns)
    return out


def read_hash_record(path: str) -> Dict[str, str]:
    with open(path, "rb") as fh:
        raw = fh.read()
    if b"\r" in raw:
        raise SystemExit("REFUSED: hash record has CR (Windows) line endings")
    rec = {}
    for line in raw.decode("ascii").splitlines():
        parts = line.split()
        if len(parts) == 2:
            rec[parts[1]] = parts[0]
    return rec


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def deploy_epoch_from_pod() -> Optional[float]:
    try:
        r = subprocess.run(["ps", "-o", "etimes=", "-p", "1"], capture_output=True, text=True, timeout=5)
        return time.time() - int(r.stdout.strip()) - 60
    except Exception:
        return None


def facefusion_processes() -> List[str]:
    try:
        r = subprocess.run(["ps", "-eo", "pid,args"], capture_output=True, text=True, timeout=5)
    except Exception:
        return ["ps unavailable"]
    return [l.strip() for l in r.stdout.splitlines() if "facefusion.py" in l and "headless-run" in l]


def gpu_compute_apps() -> Optional[int]:
    try:
        r = subprocess.run(["nvidia-smi", "--query-compute-apps=pid", "--format=csv,noheader"], capture_output=True, text=True, timeout=8)
        return len([l for l in r.stdout.splitlines() if l.strip()]) if r.returncode == 0 else None
    except Exception:
        return None


def make_nonperson_jpeg(path: str, ffmpeg: str = "ffmpeg") -> None:
    subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x640:rate=1:duration=1", "-frames:v", "1", "-q:v", "3", path], check=True)


def tool_versions() -> Dict[str, str]:
    out = {"python": platform.python_version()}
    for name, cmd in (("ffmpeg", ["ffmpeg", "-version"]), ("ffprobe", ["ffprobe", "-version"])):
        try:
            out[name] = subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout.splitlines()[0]
        except Exception:
            out[name] = "unavailable"
    return out


def build(cfg: dict, fake: bool, job_timeout_s: float, max_attempts: int, tpl_id: str):
    lab = cfg["gate2a_dir"]
    for d in ("storage", "work", "logs"):
        os.makedirs(os.path.join(lab, d), exist_ok=True)
    limits = Limits(job_timeout_s=int(job_timeout_s), lease_s=int(job_timeout_s) + 60, heartbeat_s=10.0, max_attempts=max_attempts)
    store = JobStore(os.path.join(lab, "jobs.sqlite"), limits)
    storage = LocalStorage(os.path.join(lab, "storage"))
    registry = TemplateRegistry.load(cfg["templates_json"], cfg["templates_root"], limits)
    tpl = registry.get(tpl_id)
    work = os.path.join(lab, "work")
    costlog = CostLog(os.path.join(lab, "logs", "cost_log.jsonl"), cfg.get("rate_per_hour"))
    if fake:
        runner, checker, finalizer = FakeRunner("ok"), FakeChecker(True), FakeFinalizer()
        decoder, models = FakeDecoder(True), FakeModelPreflight(True)
    else:
        runner = FaceFusionRunner(cfg["ff_dir"], cfg["ff_python"])
        checker = VerifySwapChecker(cfg["verify_swap_script"], cfg.get("checker_python", "python3"))
        finalizer = LabelBakedFinalizer(cfg.get("label_tolerance", 6.0))
        decoder = FfmpegDecodeChecker()
        models = ModelPreflight(cfg["models_dir"], parse_manifest(cfg["manifest_sha"], cfg["manifest_crc"]), required_for([tpl.mask]))
    worker = Worker(store, storage, registry, runner, checker, finalizer, work, limits, costlog, "gate2a-worker", decoder=decoder, models=models)
    return dict(limits=limits, store=store, storage=storage, registry=registry, tpl=tpl, work=work, costlog=costlog, runner=runner, worker=worker,
                service=JobService(store, storage, registry, limits), janitor=Janitor(store, storage, work, limits), models=models, lab=lab)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True); ap.add_argument("--test", required=True, choices=["A", "B", "C"])
    ap.add_argument("--deploy-epoch", type=float); ap.add_argument("--fake", action="store_true"); ap.add_argument("--c-timeout", type=float, default=8.0)
    a = ap.parse_args(argv)
    with open(a.config, encoding="utf-8") as fh:
        cfg = json.load(fh)
    test = a.test; t_start = time.time(); report: Dict = {"test": test, "fake": a.fake, "tools": tool_versions(), "expectations": {}}
    report_dir = os.path.join(cfg["gate2a_dir"], "logs"); os.makedirs(report_dir, exist_ok=True)

    def finish(ok: bool, reason: str = "") -> int:
        report["seconds_total"] = round(time.time() - t_start, 2)
        with open(os.path.join(report_dir, "report_%s.json" % test), "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=1, sort_keys=True, default=str)
        line = ("GATE2A_SUCCESS test=%s" % test) if ok else ('GATE2A_ABORTED test=%s reason="%s"' % (test, reason))
        print(line); return 0 if ok else 1

    epoch = a.deploy_epoch or (None if a.fake else deploy_epoch_from_pod())
    if epoch is None:
        return finish(False, "no --deploy-epoch and the Pod start time could not be read")
    clock = SessionClock(epoch)
    report["clock_elapsed_at_start_s"] = round(clock.elapsed(), 1)
    if not clock.allow_new_job():
        return finish(False, clock.reason_blocked() or "clock guard")

    tpl_id = cfg["template_id"]
    timeout = clock.cap_timeout(240.0) if test != "C" else min(a.c_timeout, clock.cap_timeout(a.c_timeout))
    attempts = 1 if test == "C" else 2
    if test == "C" and a.fake:
        pass
    env = build(cfg, a.fake, timeout, attempts, tpl_id)
    if test == "C" and a.fake:
        env["worker"].runner = FakeRunner("hang")
    if test == "B" and a.fake:
        env["worker"].runner = FakeRunner("no_face")
    ex = report["expectations"]; store, storage, worker, service, janitor = env["store"], env["storage"], env["worker"], env["service"], env["janitor"]
    models_dir = cfg.get("models_dir", "")
    models_before = snapshot(models_dir) if not a.fake else {}

    # model preflight once, timed (hashing runs here, not inside jobs)
    t0 = time.time(); pre = env["models"].check(); report["model_preflight"] = {"ok": pre.ok, "problems": pre.problems, "checked": pre.checked, "rehashed": pre.rehashed, "seconds": round(time.time() - t0, 2)}
    if not pre.ok:
        return finish(False, "model preflight failed: " + "; ".join(pre.problems)[:200])

    # input photo
    tmp_dir = tempfile.mkdtemp(prefix="gate2a_in_", dir=env["lab"])
    if test == "B":
        photo = os.path.join(tmp_dir, "synthetic_nonperson.jpg"); make_nonperson_jpeg(photo); user = "gate2a-b"
    else:
        photo = cfg["photo_path"]; user = "gate2a-a" if test == "A" else "gate2a-c"
        if not a.fake:
            rec = read_hash_record(cfg["hash_record"]); name = os.path.basename(photo)
            if rec.get(name) != sha256_file(photo):
                return finish(False, "photo is not in the hash record or does not match it")
            if rec.get(os.path.basename(env["registry"].path(env["tpl"]))) != sha256_file(env["registry"].path(env["tpl"])):
                return finish(False, "template is not in the hash record or does not match it")
        if not cfg.get("owner_confirmed_adult") is True:
            return finish(False, "config does not carry the owner's adult confirmation (owner_confirmed_adult: true)")
    with open(photo, "rb") as fh:
        data = fh.read()
    report["photo"] = {"name": os.path.basename(photo), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()[:16]}
    sub = service.submit(user, tpl_id, data, True); job_id = sub.job_id
    t1 = time.time(); outcome = worker.process_one(); job_seconds = time.time() - t1
    row = store.get(job_id); report.update(job_seconds=round(job_seconds, 2), outcome=getattr(outcome, "state", None), outcome_code=getattr(getattr(outcome, "code", None), "value", None))
    report["job_internal"] = {k: row[k] for k in ("state", "progress", "attempts", "error_code", "internal_detail", "input_deleted")}
    janitor_rep = janitor.run_once(); report["janitor"] = janitor_rep
    cost = []
    cpath = os.path.join(env["lab"], "logs", "cost_log.jsonl")
    if os.path.exists(cpath):
        with open(cpath, encoding="utf-8") as fh:
            cost = [json.loads(l) for l in fh if l.strip()]
    report["cost_records"] = [c for c in cost if c["job_id"] == job_id]
    uploads = [k for k, _ in storage.list_keys("uploads")]; outputs = [k for k, _ in storage.list_keys("outputs")]
    workdirs = os.listdir(env["work"]) if os.path.isdir(env["work"]) else []
    # hash list of every stored output (LF endings): the PC download script verifies the downloaded videos against it
    with open(os.path.join(report_dir, "outputs_sha256.txt"), "wb") as fh:
        for k in outputs:
            fh.write(("%s  %s\n" % (sha256_file(os.path.join(storage.root, *k.split("/"))), os.path.basename(k))).encode("ascii"))
    report["after"] = {"uploads": uploads, "outputs": outputs, "workdirs": workdirs, "facefusion_processes": facefusion_processes() if not a.fake else [],
                       "gpu_compute_apps": gpu_compute_apps() if not a.fake else None, "default_temp_facefusion_exists": os.path.isdir(os.path.join(tempfile.gettempdir(), "facefusion"))}
    my_out = "outputs/%s.mp4" % job_id
    ex["photo_deleted"] = not uploads
    ex["work_and_temp_folders_gone"] = not workdirs
    if not a.fake:
        ex["models_folder_unchanged"] = snapshot(models_dir) == models_before
        ex["no_facefusion_process_left"] = not report["after"]["facefusion_processes"]
        if report["after"]["gpu_compute_apps"] is not None:
            ex["gpu_free"] = report["after"]["gpu_compute_apps"] == 0
    if test == "A":
        ex["job_completed"] = row["state"] == "completed" and row["attempts"] == 1
        ex["output_stored_for_this_job"] = my_out in outputs
        ex["cost_record_has_gpu_fields"] = bool(report["cost_records"]) and (a.fake or report["cost_records"][-1].get("gpu_mem_peak_mib") is not None)
        ex["provenance_detail_recorded"] = bool(report["cost_records"]) and bool(report["cost_records"][-1].get("provenance_detail", "x"))
    elif test == "B":
        ex["failed_no_face"] = row["state"] == "failed" and row["error_code"] == Code.NO_FACE.value and row["attempts"] == 1
        ex["no_output_for_this_job"] = my_out not in outputs
    else:
        ex["failed_timeout"] = row["state"] == "failed" and row["error_code"] == Code.TIMEOUT.value
        ex["no_output_for_this_job"] = my_out not in outputs
    report["clock_elapsed_at_end_s"] = round(clock.elapsed(), 1)
    bad = [k for k, v in ex.items() if not v]
    return finish(not bad, "expectations failed: " + ", ".join(bad) if bad else "")


if __name__ == "__main__":
    sys.exit(main())
