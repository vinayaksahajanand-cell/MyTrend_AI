"""Hosted Pod worker (MVP): the production worker for the PERSISTENT RunPod Pod. One process that joins pieces that already exist and are tested separately:

  PostgreSQL public.jobs (mytrend_worker role)  ->  queue read + claim (PostgresJobStore, claim gate + migration-014 ready guard)
  private S3/R2 bucket                          ->  uploads in, generated MP4 out (S3Storage)
  RemotePodRunner over pinned SSH               ->  FaceFusion on the persistent Pod and its model volume (the same runner, checker and consent gate as the local Pod mode)
  HostedGpuController (ledger + RunPod API)     ->  starts the Pod for queued jobs (only with BOTH the policy flag and --allow-auto-start), verifies readiness, drains and stops it when idle

The controller and the worker share this ONE process on purpose: the controller already reads the Pod record (host, SSH port) from RunPod, so the RunPod key stays in a single process and the
worker needs no key of its own. The worker never claims a job unless the ledger session is `active` (the controller's readiness evidence is committed) AND the database guard allows it.
Nothing here creates, terminates or deletes a Pod, and nothing here relaxes the photo consent gate (`allowlist_gate`, unchanged: a photo that is not on the owner's consent allowlist is refused).

  py -3.12 -m worker.hosted_pod_worker --policy <policy.json> --check
  py -3.12 -m worker.hosted_pod_worker --policy <policy.json> --run [--interval 5] [--allow-auto-start]

Environment (names only; values are never printed): MYTREND_ENV=production, STORE_BACKEND=postgres, DATABASE_URL (role mytrend_worker), GPU_CLAIM_GATE_ENABLED=1, STORAGE_BACKEND=s3 and S3_*,
GPU_LEDGER_DATABASE_URL (role mytrend_controller), RUNPOD_API_KEY, TEMPLATES_JSON + TEMPLATES_ROOT, MODEL_MANIFEST_SHA/CRC (default: the repository's), WORK_DIR.
NOT RUN AGAINST A REAL POD, DATABASE OR BUCKET: see docs/HOSTED_POD_WORKER.md.
"""
from __future__ import annotations

import argparse
import logging
import os
import secrets
import socket
import sys
import threading
import time
from typing import Callable, Dict, List, Mapping, Optional

from .gpu_controller import HostedGpuController
from .gpu_ledger import GpuLedger, GpuLedgerError, PostgresGpuLedger, postgres_demand
from .models import ModelCheck
from .pod_control import PodControl, PodInfo, RunPodRestControl
from .pod_lifecycle import LifecyclePolicy, PolicyError, load_policy
from .remote_pod import PodReadiness, PodSession, PodSessionError, RemotePodRunner, RemoteVerifiedChecker, SessionGuard, SshChannel, allowlist_gate
from .serverless import Runtime, build_components, config_from_env, make_limits

log = logging.getLogger("worker.hosted_pod_worker")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
INFO_MAX_AGE_S = 60.0                                  # the Pod record the controller read last must be this fresh for a job to be sent


class PodInfoRecorder(PodControl):
    """Wraps the controller's PodControl to remember the last Pod record it read (read-only side effect). start and stop pass straight through, unchanged."""
    def __init__(self, inner: PodControl, clock: Callable[[], float] = time.monotonic) -> None:
        self.inner, self.clock, self._lock = inner, clock, threading.Lock()
        self._last: Optional[PodInfo] = None; self._at = 0.0

    def get(self, pod_id: str) -> PodInfo:
        info = self.inner.get(pod_id)
        with self._lock:
            self._last, self._at = info, self.clock()
        return info

    def start(self, pod_id: str) -> None:
        self.inner.start(pod_id)

    def stop(self, pod_id: str) -> None:
        self.inner.stop(pod_id)

    def latest(self):
        with self._lock:
            return self._last, self.clock() - self._at


class HostedPodBridge:
    """The seam between the hosted controller and the worker: what the local LifecycleManager gives the runner (a session and a readiness answer), derived from the LEDGER session and the
    Pod record. Usable only while the ledger session is `active` (migration 014: the only route to `active` is the controller's verified readiness evidence)."""
    def __init__(self, policy: LifecyclePolicy, ledger: GpuLedger, recorder: PodInfoRecorder, guard: SessionGuard, max_info_age_s: float = INFO_MAX_AGE_S) -> None:
        self.policy, self.ledger, self.recorder, self.guard, self.max_age = policy, ledger, recorder, guard, max_info_age_s
        self._sid: Optional[int] = None

    def _state(self):
        sess = self.ledger.budget_status().get("open_session")
        info, age = self.recorder.latest()
        return sess, info, age

    def readiness_problems(self) -> List[str]:
        try:
            sess, info, age = self._state()
        except GpuLedgerError:
            return ["the GPU status is unavailable"]
        if sess is None:
            return ["the GPU is stopped and starts when work is waiting"]
        if sess.get("state") != "active":
            return ["the GPU is not ready yet (%s)" % sess.get("state")]
        if info is None or age > self.max_age or not info.running or not info.host or not info.ssh_port:
            return ["the GPU address is not confirmed yet"]
        return []

    def session(self) -> PodSession:
        probs = self.readiness_problems()
        if probs:
            raise PodSessionError("GPU: " + probs[0])
        sess, info, _ = self._state()
        sid = int(sess["id"])
        if sid != self._sid:                                   # a new Pod session: the per-session job counter starts again
            self._sid = sid; self.guard.jobs_started = 0
        rate = float(sess["rate"]); reserved = float(sess["reserved_usd"])
        hard = min(3 * 3600.0, reserved / rate * 3600.0) if rate > 0 else 0.0
        if hard < 240:
            raise PodSessionError("GPU: the budget for this session is used up")
        p = self.policy
        return PodSession(approved_pod_id=p.approved_pod_id, host=str(info.host), port=int(info.ssh_port), key_path=p.key_path, rate_per_hour=rate, cost_cap_usd=min(reserved, 5.0),
                          deploy_epoch=float(sess["started_at"]), no_new_job_after_s=max(1.0, hard - 180.0), hard_stop_s=hard, max_jobs=p.max_jobs_per_session, ff_dir=p.ff_dir,
                          ff_python=p.ff_python, models_dir=p.models_dir, remote_root=p.remote_root, verify_swap_remote=p.verify_swap_remote, checker_python=p.checker_python)


class HostedReadiness:
    """The worker's `models` hook (same role as LifecycleReadiness): no job is claimed unless the bridge says the GPU is ready; then the runner's own model check runs."""
    def __init__(self, bridge: HostedPodBridge, inner) -> None:
        self.bridge, self.inner = bridge, inner
        self.last_problems: List[str] = []

    def check(self) -> ModelCheck:
        probs = self.bridge.readiness_problems()
        if probs:
            self.last_problems = probs
            return ModelCheck(False, probs, 0, 0)
        r = self.inner.check()
        self.last_problems = list(r.problems)
        return r


def build_hosted_runtime(environ: Mapping[str, str], policy: LifecyclePolicy, bridge_factory: Callable[[SessionGuard], HostedPodBridge], channel_factory=None, agent_files=None,
                         claude_md: Optional[str] = None, readiness_inner=None, guard_clock: Callable[[], float] = time.time, **override):
    """The worker Runtime on PostgreSQL + S3 + the persistent Pod. `override` (tests only): store, storage, runner, checker, finalizer, decoder, registry ...;
    `readiness_inner` replaces the SSH model check that runs after the bridge says the GPU is ready."""
    cfg = config_from_env(environ)
    if cfg["store_backend"] != "postgres" or cfg["storage_backend"] != "s3":
        raise ValueError("the hosted Pod worker needs STORE_BACKEND=postgres and STORAGE_BACKEND=s3")
    from .models import parse_manifest
    from .templates import TemplateRegistry
    registry = TemplateRegistry.load(cfg["templates_json"], cfg["templates_root"], make_limits(cfg))
    work = cfg["work_dir"]; os.makedirs(work, exist_ok=True)
    guard = SessionGuard(os.path.join(work, "hosted_pod_ledger.jsonl"), guard_clock)
    bridge = bridge_factory(guard)
    factory = channel_factory or (lambda s: SshChannel(s))
    runner = RemotePodRunner(bridge.session, factory, guard, registry, allowlist_gate(claude_md or os.path.join(REPO, "CLAUDE.md")))
    manifest = parse_manifest(cfg["manifest_sha"], cfg["manifest_crc"]) if os.path.isfile(cfg["manifest_sha"]) and os.path.isfile(cfg["manifest_crc"]) else None
    readiness = PodReadiness(bridge.session, factory, guard, registry, agent_files, manifest=manifest)
    parts = dict(registry=registry, runner=runner, checker=RemoteVerifiedChecker(runner), models=HostedReadiness(bridge, readiness_inner or readiness))
    parts.update(override)
    components = build_components(cfg, environ, **parts)
    rt = Runtime(components, cfg)
    rt.bridge = bridge
    return rt


def holder_id() -> str:
    host = "".join(c for c in socket.gethostname() if c.isalnum())[:12] or "host"
    return ("hpw-%s-%d-%s" % (host, os.getpid(), secrets.token_hex(3)))[:64]


class HostedPodWorker:
    """Runs the controller tick loop and the worker poll/process loops until stop()."""
    def __init__(self, controller: HostedGpuController, rt: Runtime, interval_s: float = 5.0, poll_s: float = 2.0) -> None:
        from .local_server import LocalWorkerService
        self.ctl, self.rt, self.interval_s = controller, rt, interval_s
        store = rt.c.store
        self.svc = LocalWorkerService(rt, "", poll_s=poll_s, queued_fn=lambda: store.queued_ids(20))
        self._stop = threading.Event(); self._thread: Optional[threading.Thread] = None

    def _tick_loop(self) -> None:
        while not self._stop.is_set():
            self.ctl.tick()
            self._stop.wait(self.interval_s)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._tick_loop, daemon=True, name="gpu-controller"); self._thread.start()
        self.svc.start()

    def stop(self) -> None:
        self._stop.set(); self.svc.stop()
        if self._thread:
            self._thread.join(timeout=10)
        self.ctl.close(); self.ctl.lease.release()


def required_env_names(environ: Mapping[str, str]) -> List[str]:
    need = ["DATABASE_URL", "GPU_LEDGER_DATABASE_URL", "RUNPOD_API_KEY", "S3_ENDPOINT", "S3_BUCKET", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY", "TEMPLATES_JSON", "TEMPLATES_ROOT"]
    return [n for n in need if not environ.get(n)]


def main(argv=None, environ=None, out=None) -> int:
    environ = os.environ if environ is None else environ
    out = out or sys.stdout
    ap = argparse.ArgumentParser(description="Hosted Pod worker (PostgreSQL + S3 + the persistent Pod).")
    ap.add_argument("--policy", required=True)
    ap.add_argument("--check", action="store_true"); ap.add_argument("--run", action="store_true")
    ap.add_argument("--interval", type=float, default=5.0)
    ap.add_argument("--allow-auto-start", action="store_true", help="let the controller start the approved Pod for queued jobs; ALSO needs auto_start_enabled and the owner's budget confirmation in the policy")
    try:
        a = ap.parse_args(argv)
    except SystemExit:
        return 2
    if a.check == a.run:
        print("choose exactly one of --check or --run", file=out); return 2
    if not 2.0 <= a.interval <= 15.0:
        print("--interval must be between 2 and 15 seconds", file=out); return 2
    try:
        policy = load_policy(a.policy)
    except PolicyError as e:
        print("policy refused: %s" % str(e)[:200], file=out); return 1
    try:
        cfg = config_from_env(environ)
    except ValueError as e:
        print("worker configuration refused: %s" % str(e)[:200], file=out); return 1
    if cfg["mytrend_env"] != "production":
        print("MYTREND_ENV=production is required (PostgreSQL, the claim gate and the ready guard are mandatory)", file=out); return 1
    if cfg["storage_backend"] != "s3":
        print("STORAGE_BACKEND=s3 is required", file=out); return 1
    missing = required_env_names(environ)
    if missing:
        print("missing settings (names only): " + ", ".join(missing), file=out); return 1
    if a.check:
        print("OK: policy valid (pod %s, auto_start %s, auto_stop %s, %s). All required settings are present. Nothing was contacted." %
              (policy.approved_pod_id, "ON" if policy.auto_start_enabled and a.allow_auto_start else "off", "ON" if policy.auto_stop_enabled else "off",
               "start allowed by flag" if a.allow_auto_start else "start NOT allowed by flag"), file=out)
        return 0
    if a.allow_auto_start and not (policy.auto_start_enabled and policy.budget_confirmed_by_owner):
        print("refused: --allow-auto-start needs auto_start_enabled and budget_confirmed_by_owner in the policy", file=out); return 2
    from .gpu_readiness import GpuReadiness, manifest_digest_of_files
    from .remote_pod import default_agent_files
    ledger = PostgresGpuLedger(environ["GPU_LEDGER_DATABASE_URL"])
    recorder = PodInfoRecorder(RunPodRestControl(key_env="RUNPOD_API_KEY", timeout_s=20.0))
    try:
        rt = build_hosted_runtime(environ, policy, lambda guard: HostedPodBridge(policy, ledger, recorder, guard))
    except Exception as e:
        print("could not set up: %s" % type(e).__name__, file=out); return 1
    sha, crc = (environ.get("MODEL_MANIFEST_SHA") or os.path.join(REPO, "infra_models", "facefusion-3.9.2", "MANIFEST.sha256"), environ.get("MODEL_MANIFEST_CRC") or os.path.join(REPO, "infra_models", "facefusion-3.9.2", "MANIFEST.crc"))
    from .models import parse_manifest, required_for_registry
    from .templates import TemplateRegistry
    registry = rt.c.registry
    ready = GpuReadiness(policy, manifest=lambda: dict(parse_manifest(sha, crc)), manifest_digest=lambda: manifest_digest_of_files(sha, crc),
                         required=lambda: list(required_for_registry(registry)), agent_files=default_agent_files)
    ctl = HostedGpuController(policy, ledger, recorder, postgres_demand(ledger), ready, holder=holder_id(), allow_auto_start=bool(a.allow_auto_start))
    app = HostedPodWorker(ctl, rt, a.interval)
    last = None
    app.start()
    try:
        while True:
            s = ctl.snapshot(); key = (s["phase"], s["needs_attention"])
            if key != last:
                print("phase=%s%s" % (s["phase"], (" ATTENTION: " + s["needs_attention"]) if s["needs_attention"] else ""), file=out); last = key
            time.sleep(a.interval)
    except KeyboardInterrupt:
        pass
    finally:
        app.stop()
        close = getattr(ledger, "close", None)
        if close:
            close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
