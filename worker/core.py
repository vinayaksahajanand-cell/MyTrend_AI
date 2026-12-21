"""The worker loop body. One job at a time per worker (the store refuses a second lease).

process_one(): model preflight (before claiming) -> claim -> work folder -> template check -> fetch photo -> re-validate -> decode check -> run (hard
timeout, per-job FaceFusion temp folder inside the work folder) -> [optional one-frame repair, worker/repair.py, off by default] -> output check -> provenance/label -> store output -> complete.
Failures become a JobError with a fixed user-safe message; retryable infrastructure faults are requeued by the store up to max_attempts; everything else
fails at once.
Cleanup guarantees (finally block): the heartbeat stops, the work folder (it holds a copy of the photo and FaceFusion's temp files) is removed, and when
the job reached a final state (completed or failed) the stored photo is deleted. If the worker process dies before the finally block runs (kill -9, power
loss), the janitor recovers the job after the lease expires and deletes the work folder; the stored photo stays until the job is finished (it is needed
for the retry), and is deleted when the job finishes, fails with WORKER_LOST, or hits the 24 h backstop."""
from __future__ import annotations

import logging
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Dict, Optional

from .checks import OutputChecker
from .config import Limits
from .costlog import CostLog
from .decode import DecodeChecker
from .errors import Code, JobError, is_retryable
from .store_api import JobStoreBase
from .models import ModelCheckFailed
from .provenance import Finalizer, ProvenanceSpec
from .runner import RunnerFailure, RunnerTimeout, RunSpec, Runner
from .storage import Storage, StorageError, StorageNotFound
from .templates import TemplateRegistry
from .validation import validate_image

log = logging.getLogger("worker")


@contextmanager
def _timed(stages: Dict[str, float], name: str, clock: Callable[[], float]):
    """Add the seconds spent in the block to stages[name], also when the block raises: a failed attempt still records the stage it died in."""
    t0 = clock()
    try:
        yield
    finally:
        stages[name] = round(stages.get(name, 0.0) + (clock() - t0), 3)


@dataclass
class Skipped:
    """process_job() did not run the job: it was not claimable (reason = the claim status from JobStore.claim_job)."""
    job_id: str
    reason: str
    row: Optional[dict] = None


@dataclass
class Outcome:
    job_id: str
    state: str                 # completed | failed | queued (retry scheduled) | lost (this worker no longer owns the job)
    code: Optional[Code] = None


class _Heartbeat(threading.Thread):
    def __init__(self, store: JobStoreBase, job_id: str, worker_id: str, interval_s: float) -> None:
        super().__init__(daemon=True)
        self.store, self.job_id, self.worker_id, self.interval = store, job_id, worker_id, interval_s
        self.stop_event, self.lost = threading.Event(), threading.Event()

    def run(self) -> None:
        while not self.stop_event.wait(self.interval):
            try:
                if not self.store.heartbeat(self.job_id, self.worker_id):
                    self.lost.set(); return
            except Exception:                   # a transient store error must not kill the job; the lease still has slack
                log.warning("heartbeat error", extra={"event": "heartbeat_error"})

    def stop(self) -> None:
        self.stop_event.set()
        if self.is_alive():
            self.join(timeout=5)


class Worker:
    def __init__(self, store: JobStoreBase, storage: Storage, registry: TemplateRegistry, runner: Runner, checker: OutputChecker, finalizer: Finalizer,
                 work_root: str, limits: Optional[Limits] = None, costlog: Optional[CostLog] = None, worker_id: Optional[str] = None,
                 clock: Callable[[], float] = time.time, *, decoder: DecodeChecker, models, consent_gate=None, repairer=None, template_fetcher=None) -> None:
        # decoder and models are REQUIRED (keyword-only): a worker cannot be built without the photo decode check and the model preflight
        self.store, self.storage, self.registry, self.runner, self.checker, self.finalizer = store, storage, registry, runner, checker, finalizer
        self.decoder, self.models = decoder, models
        self.repairer = repairer                                         # optional one-frame repair (worker/repair.py), None = off: the render goes straight to the output check
        self.consent_gate = consent_gate                                 # production declaration check (worker/consent.py); None only in development/test wiring
        self.template_fetcher = template_fetcher                         # TEMPLATES_FETCH=lazy (worker/template_sync.py): fetches the one template a job needs; None = the files are already in place
        self.limits = limits or store.limits
        self.work_root, self.costlog, self.clock = work_root, costlog, clock
        self.worker_id = worker_id or ("w-" + secrets.token_hex(6))      # unique per process start: a restarted worker never inherits a dead worker's lease
        os.makedirs(work_root, exist_ok=True)

    # ------------------------------------------------------------------
    def _preflight(self) -> None:
        pre = self.models.check()                                        # BEFORE claiming: a bad model set must not consume a job attempt
        if not pre.ok:
            log.error("model preflight failed", extra={"event": "model_preflight_failed", "problems": len(pre.problems)})
            raise ModelCheckFailed(pre.problems)

    def process_one(self) -> Optional[Outcome]:
        self._preflight()
        job = self.store.claim(self.worker_id)
        if job is None:
            return None
        return self._process_claimed(job)

    def process_job(self, job_id: str):
        """Serverless entry: process exactly this job. Returns an Outcome, or Skipped(reason) when the job is not claimable (missing, already finished,
        held by someone else, this worker busy). Raises ModelCheckFailed (nothing claimed) when the model preflight fails."""
        self._preflight()
        status, row = self.store.claim_job(job_id, self.worker_id)
        if status != "claimed":
            return Skipped(job_id, status, row)
        return self._process_claimed(row)

    def _process_claimed(self, job: dict) -> Outcome:
        jid, wid = job["id"], self.worker_id
        t0 = self.clock(); proc_s: Optional[float] = None
        outcome: Optional[Outcome] = None; workdir: Optional[str] = None
        extra: Dict = {}
        stages: Dict[str, float] = {}                                   # seconds per stage, recorded in the cost log (also for failed attempts, up to the failing stage)
        extra["stage_seconds"] = stages
        hb = _Heartbeat(self.store, jid, wid, self.limits.heartbeat_s); hb.start()
        log.info("job claimed", extra={"event": "claim", "job_id": jid, "attempt": job["attempts"]})
        try:
            workdir = tempfile.mkdtemp(prefix="job_%s_" % jid, dir=self.work_root)
            tpl = self.registry.get(job["template_id"])
            if self.template_fetcher is not None:
                with _timed(stages, "template_fetch", self.clock):       # lazy mode: this template's files (video + matte files) are fetched and hash-checked now, once per worker
                    why = self.template_fetcher.ensure(tpl)
                if why:                                                  # a fixed word only; storage trouble is retryable, a missing or wrong file is not
                    raise JobError(Code.STORAGE_ERROR if why == "storage_unavailable" else Code.TEMPLATE_INVALID, "template files unavailable (%s): %s" % (why, tpl.id))
            with _timed(stages, "template_verify", self.clock):
                tpl_path = self.registry.verify(tpl)
                contact_paths = self.registry.verify_contact(tpl) if tpl.contact_files() else None
            extra.update(width=tpl.width, height=tpl.height, frames=tpl.frames, template_id=tpl.id)
            self.store.set_progress(jid, wid, 10)
            keys = [job["input_key"]] + ([job["input_key_2"]] if job.get("input_key_2") else [])
            if (tpl.faces == 2) != (len(keys) == 2):                     # a duo needs exactly two photos, a one-person template exactly one
                raise JobError(Code.INVALID_REQUEST, "the number of photos does not match the template")
            srcs = []
            for n, key in enumerate(keys):
                ext = os.path.splitext(key or "")[1] or ".jpg"
                path = os.path.join(workdir, ("source" if n == 0 else "source2") + ext)
                try:
                    with _timed(stages, "photo_download", self.clock):
                        self.storage.get_file(key, path)
                except StorageNotFound:
                    raise JobError(Code.INPUT_MISSING, "photo not in storage")
                except StorageError:
                    raise JobError(Code.STORAGE_ERROR, "could not read photo")
                with _timed(stages, "photo_validate", self.clock):
                    with open(path, "rb") as fh:
                        kind, pw, ph = validate_image(fh.read(), self.limits)    # defence in depth: the stored bytes are checked again
                    self.decoder.check(path, kind, pw, ph)                       # the pixels must really decode before any GPU time is spent
                srcs.append(path)
            if self.consent_gate is not None:
                with _timed(stages, "consent_check", self.clock):
                    self.consent_gate.check(jid, srcs)                   # BEFORE any GPU time: every photo needs a matching stored declaration
            src = srcs[0]
            extra["photos"] = len(srcs)
            self.store.set_progress(jid, wid, 20)

            remaining = self.limits.job_timeout_s - (self.clock() - t0)
            if remaining <= 0:
                raise JobError(Code.TIMEOUT, "no time left before rendering")
            out = os.path.join(workdir, "render.mp4")
            r0 = self.clock()
            try:
                res = self.runner.run(RunSpec(jid, src, tpl_path, out, tpl.mask, remaining, os.path.join(workdir, "ff_temp"), srcs[1] if len(srcs) == 2 else None,
                                              tpl.face_slots if len(srcs) == 2 else None, tpl.enhancer, tpl.mask_blur, tpl.mask_padding, tpl.detector_score, tpl.segments, contact_paths))
            except RunnerTimeout as exc:
                raise JobError(Code.TIMEOUT, str(exc))
            except RunnerFailure as exc:
                raise JobError(exc.code, exc.detail, "no output file" if exc.code == Code.OUTPUT_INVALID else "")
            finally:
                extra["runner_seconds"] = round(self.clock() - r0, 3)
                stages["render"] = extra["runner_seconds"]                # the whole runner call: FaceFusion process start, model/provider set-up, processing, encode
            proc_s = res.processing_seconds
            if proc_s is not None:                                        # FaceFusion's own "succeeded in X seconds"; Pixel Boost is inside it and cannot be split out
                stages["facefusion_processing"] = round(proc_s, 3)
                stages["render_overhead"] = round(max(0.0, stages["render"] - proc_s), 3)   # runner wall minus FaceFusion's reported time (start-up and set-up outside its timer)
            extra.update(gpu_mem_peak_mib=getattr(res, "gpu_mem_peak_mib", None), gpu_util_peak_pct=getattr(res, "gpu_util_peak_pct", None))
            self.store.set_progress(jid, wid, 90)
            if not os.path.isfile(out) or os.path.getsize(out) == 0:
                raise JobError(Code.OUTPUT_INVALID, "render produced no file", "render produced no file")
            if self.repairer is not None:                                 # isolated bad frames are replaced BEFORE the check, so the check judges the file that is delivered
                try:
                    with _timed(stages, "frame_repair", self.clock):
                        rep = self.repairer.repair(out, tpl_path, len(srcs), tpl.detector_score, self.limits.job_timeout_s - (self.clock() - t0))
                    extra["frame_repair"] = rep.summary()
                    if rep.status in ("repaired", "reverted", "error"):
                        log.info("frame repair status=%s frames=%s%s%s" % (rep.status, list(rep.repaired), (" padded=%s" % list(rep.padded)) if getattr(rep, "padded", ()) else "",
                                                                          (" reason=" + rep.reason) if rep.reason else ""),
                                 extra={"event": "frame_repair", "job_id": jid})
                except Exception as exc:                                   # the repair is an extra: whatever goes wrong, the original render continues to the check
                    extra["frame_repair"] = {"status": "error", "reason": "unexpected " + type(exc).__name__}
            with _timed(stages, "output_check", self.clock):
                self.checker.check(tpl, tpl_path, out, jid)
            self.store.set_progress(jid, wid, 95)

            final = os.path.join(workdir, "final.mp4")
            created = datetime.fromtimestamp(self.clock(), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            f0 = self.clock()
            with _timed(stages, "finalize", self.clock):
                prov = self.finalizer.finalize(out, final, ProvenanceSpec(jid, tpl.id, created, template_path=tpl_path, label_region=tpl.label_region, frames=tpl.frames, fps=tpl.fps))
            extra["finalizer_seconds"] = round(self.clock() - f0, 3); extra["provenance_detail"] = prov.detail[:200]
            if not (prov.ai_label_applied and prov.metadata_applied) or not os.path.isfile(final) or os.path.getsize(final) == 0:
                raise JobError(Code.PROVENANCE_FAILED, "AI label or metadata not applied: " + prov.detail)
            extra["output_bytes"] = os.path.getsize(final)

            if hb.lost.is_set() or not self.store.heartbeat(jid, wid):   # fence before publishing: someone else may own this job now
                outcome = Outcome(jid, "lost", Code.WORKER_LOST)
                return outcome
            out_key = "outputs/%s.mp4" % jid
            try:
                with _timed(stages, "output_upload", self.clock):
                    self.storage.put_file(out_key, final)
            except StorageError:
                raise JobError(Code.STORAGE_ERROR, "could not store output")
            if self.store.complete(jid, wid, out_key):
                outcome = Outcome(jid, "completed")
            else:
                row = self.store.get(jid)
                if not row or row["state"] != "completed":
                    self._safe_delete(out_key)
                outcome = Outcome(jid, "lost", Code.WORKER_LOST)
            return outcome
        except JobError as exc:
            outcome = self._fail(jid, wid, exc.code, exc.detail, getattr(exc, "reason", ""))
            return outcome
        except Exception as exc:                                       # unknown fault: generic message, not retried (a bug would repeat and cost GPU time)
            outcome = self._fail(jid, wid, Code.INTERNAL, "%s: %s" % (type(exc).__name__, exc))
            return outcome
        finally:
            hb.stop()
            if workdir:
                shutil.rmtree(workdir, ignore_errors=True)
            if outcome is not None and outcome.state in ("completed", "failed"):
                self._delete_photo(job)
            if self.costlog is not None and outcome is not None:
                try:
                    self.costlog.record(jid, job["attempts"], wid, outcome.state if outcome.code is None else "%s:%s" % (outcome.state, outcome.code.value),
                                        self.clock() - t0, proc_s, self.clock(), extra)
                except OSError:
                    log.warning("cost log write failed", extra={"event": "costlog_error"})

    # ------------------------------------------------------------------
    def _fail(self, jid: str, wid: str, code: Code, detail: str, reason: str = "") -> Outcome:
        state = self.store.fail(jid, wid, code, detail, retryable=is_retryable(code))
        # The platform log shows only the message text, so the failure CODE (a fixed list of names, no paths, hosts, ids or photo data) goes INTO the message; the hidden `extra` fields are not displayed there.
        # The free-text detail stays out of the log on purpose (tests/test_core: logs carry no paths or hosts) and is kept in the job row.
        # `reason` (optional) is a short text made only of fixed words and numbers (see worker.checks.check_reason), so the platform log can say WHY an output was refused without any path or host.
        safe = re.sub(r"[^A-Za-z0-9 .,;()%]", "", reason or "")[:240]
        log.info("job failed code=%s result=%s%s" % (code.value, state, (" reason=" + safe) if safe else ""), extra={"event": "fail", "job_id": jid, "code": code.value, "result": state})
        return Outcome(jid, state if state else "lost", code)

    def _delete_photo(self, job: dict) -> None:
        try:
            for k in (job["input_key"], job.get("input_key_2")):          # both photos of a duo go together
                if k:
                    self.storage.delete(k)
            self.store.mark_input_deleted(job["id"])
        except Exception:
            log.warning("photo delete failed (janitor will retry)", extra={"event": "photo_delete_error", "job_id": job["id"]})

    def _safe_delete(self, key: str) -> None:
        try:
            self.storage.delete(key)
        except StorageError:
            pass

    # ------------------------------------------------------------------
    def run_forever(self, poll_s: float = 2.0, idle_exit_after_s: Optional[float] = None, stop: Optional[threading.Event] = None,
                    sleep: Callable[[float], None] = time.sleep, janitor=None, janitor_every_s: float = 60.0) -> str:
        """Process jobs until `stop` is set. If idle_exit_after_s is given and the queue stays empty that long, return 'idle_exit' so the surrounding
        platform (a Serverless endpoint's idle timeout, or a supervisor) can release the GPU; this process never stops a Pod itself. Returns
        'model_check_failed' (without claiming anything) if the model preflight fails."""
        idle_since = self.clock(); last_jan = self.clock() - janitor_every_s
        while not (stop and stop.is_set()):
            if janitor is not None and self.clock() - last_jan >= janitor_every_s:
                janitor.run_once(); last_jan = self.clock()
            try:
                if self.process_one() is not None:
                    idle_since = self.clock(); continue
            except ModelCheckFailed:
                return "model_check_failed"
            if idle_exit_after_s is not None and self.clock() - idle_since >= idle_exit_after_s:
                return "idle_exit"
            sleep(poll_s)
        return "stopped"
