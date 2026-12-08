"""Local worker service: connects the localhost API to the REAL worker core without RunPod, a Pod, PostgreSQL or any account. Standard library only. NOT a deployment.

    API (web/, API_STORE=sqlite, WORKER_NOTIFIER=local-http) --> shared SQLite jobs file + shared storage folder <-- this service (worker/serverless.py Runtime: claim, validate,
    render, check, finalize, store the video, clean up, status updates)

How a job reaches it: (1) the API tells it "job <id> is queued" with the same tiny event the RunPod handler takes ({"input": {"job_id": ...}}), (2) a poll loop also picks up queued rows
by itself (a lost notification, a retry the core scheduled, jobs submitted while this service was down). The job id goes into ONE queue; a single thread runs the production handler
(`Runtime.handle`), so there is one active job at a time, exactly like a GPU worker. The HTTP side only accepts and answers at once (202): the app polls the job row, as in production.

Safety by construction: it binds ONLY to loopback (127.0.0.1, ::1, localhost; anything else is refused), accepts events of at most 10 kB, and never opens an outbound connection.
Rendering has three modes (the third, --pod, sends the render to an OWNER-STARTED Pod: docs/REMOTE_POD_RUNNER.md):
  --stand-in   (default) the production core with FaceFusion replaced by a stand-in runner that copies a sample clip (and reproduces the mock failure templates); no GPU, no cost. Everything else
               is the real code: the job store, claim and lease, photo validation (ffmpeg decode check when ffmpeg exists), template hash check, storage keys, output delivery, photo deletion.
  --real       the real FaceFusion runner, output checker, label finalizer and model preflight, configured by the same environment variables as the worker image (FF_DIR, FF_PYTHON, MODELS_DIR,
               MODEL_MANIFEST_*, VERIFY_SWAP_SCRIPT, ...). Only meaningful on a machine that has FaceFusion, its models and a GPU (a Pod); on this PC it refuses to start with a clear message.
  --pod        RemotePodRunner (worker/remote_pod.py): needs --pod-config (the owner's approval file); without a valid approval, jobs stay queued and nothing leaves this computer.
Configuration (environment, same names as the worker): STORE_BACKEND=sqlite, JOBS_DB_PATH, STORAGE_BACKEND=local, LOCAL_STORAGE_DIR, TEMPLATES_JSON, TEMPLATES_ROOT, WORK_DIR, COST_LOG.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import queue
import shutil
import sqlite3
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Dict, List, Mapping, Optional

from .errors import Code
from .fakes import FakeChecker, FakeDecoder, FakeFinalizer, FakeModelPreflight
from .runner import RunResult, Runner, RunnerFailure, RunnerTimeout, RunSpec
from .serverless import Runtime, build_components, config_from_env

log = logging.getLogger("worker.local_server")
LOOPBACK = ("127.0.0.1", "::1", "localhost")
MAX_BODY = 10_000
# the mock failure templates of web/data/dev (a stand-in reproduces them so the failed-job screens can be built against the real chain)
STAND_IN_FAILURES = {"mock_fail_no_face": Code.NO_FACE, "mock_fail_duo": Code.NO_FACE_2}


class StandInRunner(Runner):
    """Replaces FaceFusion in --stand-in mode: waits `delay_s`, then writes a copy of a sample clip as the output. A template whose file is named like a mock failure template ends in that
    failure (NO_FACE, NO_FACE_2, or a timeout for mock_fail_service). Records every call (a duo job must show a second photo)."""

    def __init__(self, sample_video: str, delay_s: float = 3.0) -> None:
        if not os.path.isfile(sample_video):
            raise ValueError("the sample video does not exist")
        self.sample_video, self.delay_s = sample_video, max(0.0, float(delay_s))
        self.calls: List[RunSpec] = []

    def run(self, spec: RunSpec) -> RunResult:
        self.calls.append(spec)
        name = os.path.splitext(os.path.basename(spec.template_path))[0]
        deadline = time.monotonic() + min(self.delay_s, spec.timeout_s)
        while time.monotonic() < deadline:
            if self.cancel is not None and self.cancel.is_set():
                raise RunnerFailure(Code.WORKER_LOST, "stand-in render cancelled")
            time.sleep(0.05)
        if name in STAND_IN_FAILURES:
            raise RunnerFailure(STAND_IN_FAILURES[name], "stand-in: mock failure template")
        if name == "mock_fail_service":
            raise RunnerTimeout("stand-in: mock timeout")
        shutil.copyfile(self.sample_video, spec.output_path)
        return RunResult(self.delay_s, "stand-in render")


def _ffmpeg_ok() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def build_runtime(environ: Mapping[str, str], mode: str, sample_video: Optional[str] = None, delay_s: float = 3.0, fake_decode: bool = False, pod_config: Optional[str] = None,
                  claude_md: Optional[str] = None, channel_factory=None, agent_files=None, ledger: Optional[str] = None, allow_no_gpu: bool = False, session_loader=None, finalizer=None,
                  lifecycle_policy: Optional[str] = None, control=None, prep=None, lifecycle_clock=None) -> Runtime:
    cfg = config_from_env(environ)
    if cfg["store_backend"] != "sqlite" or cfg["storage_backend"] != "local":
        raise ValueError("the local service needs STORE_BACKEND=sqlite and STORAGE_BACKEND=local (it is the no-account local chain)")
    override: Dict = {}
    if mode == "stand-in":
        if not sample_video:
            raise ValueError("--stand-in needs --sample-video")
        override.update(runner=StandInRunner(sample_video, delay_s), checker=FakeChecker(), finalizer=FakeFinalizer(), models=FakeModelPreflight())
        if fake_decode or not _ffmpeg_ok():
            log.warning("photo decode check replaced by a stand-in (ffmpeg missing or --no-decode-check); the image magic bytes and size are still validated")
            override["decoder"] = FakeDecoder()
    elif mode == "real":
        if not os.path.isdir(cfg["ff_dir"]) or not os.path.isfile(cfg["ff_python"]):
            raise ValueError("--real needs FaceFusion on this machine (FF_DIR and FF_PYTHON were not found); it is meant for a GPU machine")
    elif mode == "pod":                                      # the render runs on an OWNER-STARTED Pod; everything else stays local (docs/REMOTE_POD_RUNNER.md)
        if not pod_config and not lifecycle_policy:
            raise ValueError("--pod needs --pod-config (the owner's approval file) or --lifecycle-policy (docs/PERSISTENT_GPU.md)")
        from .remote_pod import PodReadiness, RemotePodRunner, RemoteVerifiedChecker, SessionGuard, SshChannel, allowlist_gate, load_session
        from .serverless import make_limits
        from .templates import TemplateRegistry
        registry = TemplateRegistry.load(cfg["templates_json"], cfg["templates_root"], make_limits(cfg))
        base_dir = os.path.dirname(os.path.abspath(pod_config or lifecycle_policy))
        guard = SessionGuard(ledger or os.path.join(base_dir, "ledger.jsonl"))
        factory = channel_factory or (lambda s: SshChannel(s))
        mgr = None
        if lifecycle_policy:                                 # automatic GPU lifecycle around the SAME runner (worker/pod_lifecycle.py); the approval file is not used
            from .pod_control import RunPodRestControl
            from .pod_lifecycle import LifecycleManager, SshPodPrep, load_policy
            policy = load_policy(lifecycle_policy)
            holder: Dict = {}
            mgr = LifecycleManager(policy, control or RunPodRestControl(), prep or SshPodPrep(), lambda: holder["inner"].check(), guard,
                                   lambda: (len(queued_job_ids(cfg["jobs_db_path"], 1000)), processing_count(cfg["jobs_db_path"])), lambda: holder["expected"](),
                                   **({"clock": lifecycle_clock} if lifecycle_clock else {}), ledger_path=os.path.join(base_dir, "lifecycle_ledger.jsonl"),
                                   status_path=os.path.join(base_dir, "lifecycle_status.json"), hold_path=os.path.join(base_dir, "lifecycle.hold"))
            loader = mgr.session
        else:
            loader = session_loader or (lambda: load_session(pod_config))
        declaration_mode = bool(cfg.get("consent_wording_versions"))                          # CONSENT_WORDING_VERSIONS set: photos are approved by each uploader's stored declaration (18+ AND own face / permission),
        if declaration_mode:                                                                    # checked by the ConsentGate BEFORE any GPU time (worker/core.py); the owner allowlist is then not used
            photo_gate = lambda _sha: True                                                      # noqa: E731  (safe only because the ConsentGate is required below; there is no path without it)
        else:
            photo_gate = allowlist_gate(claude_md or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "CLAUDE.md"))
        runner = RemotePodRunner(loader, factory, guard, registry, photo_gate)
        manifest = None
        if os.path.isfile(cfg["manifest_sha"]) and os.path.isfile(cfg["manifest_crc"]):
            from .models import parse_manifest
            manifest = parse_manifest(cfg["manifest_sha"], cfg["manifest_crc"])          # the verified CRCs: the Pod's .hash files must equal them
        readiness = PodReadiness(loader, factory, guard, registry, agent_files, allow_no_gpu=allow_no_gpu, manifest=manifest)
        if mgr is not None:
            from .models import required_for_registry
            from .pod_lifecycle import LifecycleReadiness, LifecycleRunner
            from .remote_pod import PodSessionError
            def expected():
                need = required_for_registry(registry)
                missing = [n for n in need if not manifest or n not in manifest]
                if missing:
                    raise PodSessionError("models are not in the verified manifest: " + ", ".join(missing))
                return {n: manifest[n][0] for n in need}
            holder["inner"], holder["expected"] = readiness, expected
            override.update(registry=registry, runner=LifecycleRunner(runner, mgr), checker=RemoteVerifiedChecker(runner), models=LifecycleReadiness(mgr, readiness))
        else:
            override.update(registry=registry, runner=runner, checker=RemoteVerifiedChecker(runner), models=readiness)
        if fake_decode:
            override["decoder"] = FakeDecoder()
        if finalizer is not None:
            override["finalizer"] = finalizer
    else:
        raise ValueError("mode must be stand-in, real or pod")
    os.makedirs(cfg["work_dir"], exist_ok=True)
    rt = Runtime(build_components(cfg, environ, **override), cfg)
    if mode == "pod" and cfg.get("consent_wording_versions") and getattr(rt.c.worker, "consent_gate", None) is None:
        raise ValueError("declaration mode (CONSENT_WORDING_VERSIONS) needs the consent gate, which was not built; refusing to start")      # fail closed: never a photo gate that approves everything without it
    rt.lifecycle = mgr if mode == "pod" else None
    return rt


def load_env_file(path: str, environ: Mapping[str, str]) -> Dict[str, str]:
    """A copy of `environ` plus the KEY=VALUE lines of a simple env file (comments and blank lines ignored; a variable already set in the real environment wins)."""
    out = dict(environ)
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            out.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    return out


def queued_job_ids(db_path: str, limit: int = 20) -> List[str]:
    """Oldest queued job ids, read-only (a separate read-only connection: it can neither claim nor change anything)."""
    if not os.path.isfile(db_path):
        return []
    uri = "file:%s?mode=ro" % db_path.replace("\\", "/").replace("?", "%3F").replace("#", "%23")
    try:
        con = sqlite3.connect(uri, uri=True, timeout=5)
    except sqlite3.Error:
        return []
    try:
        return [r[0] for r in con.execute("SELECT id FROM jobs WHERE state='queued' ORDER BY created_at, rowid LIMIT ?", (limit,)).fetchall()]
    except sqlite3.Error:
        return []
    finally:
        con.close()


def processing_count(db_path: str) -> int:
    """Jobs currently 'processing' (read-only). Unknown (no database or a read error) counts as 1: the lifecycle manager must never stop a Pod it cannot be sure is idle."""
    if not os.path.isfile(db_path):
        return 0
    uri = "file:%s?mode=ro" % db_path.replace("\\", "/").replace("?", "%3F").replace("#", "%23")
    try:
        con = sqlite3.connect(uri, uri=True, timeout=5)
    except sqlite3.Error:
        return 1
    try:
        return int(con.execute("SELECT COUNT(*) FROM jobs WHERE state='processing'").fetchone()[0])
    except sqlite3.Error:
        return 1
    finally:
        con.close()


class LocalWorkerService:
    """Queue + one processing thread + poll loop around a Runtime. `start()` returns at once; `stop()` is clean."""

    def __init__(self, rt: Runtime, db_path: str, poll_s: float = 2.0, queued_fn: Optional[Callable[[], List[str]]] = None) -> None:
        self.rt, self.db_path, self.poll_s = rt, db_path, poll_s
        self.queued_fn = queued_fn                  # hosted Pod worker: the PostgreSQL queue read; None = the local SQLite file
        self._q: "queue.Queue[str]" = queue.Queue()
        self._pending: set = set()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._threads: List[threading.Thread] = []
        self.results: Dict[str, Dict] = {}          # last handler answer per job id (internal; used by tests and /health counts, never served per job)
        self.on_result: Optional[Callable[[str, Dict], None]] = None
        self._busy = threading.Event()              # set while THIS service's processing thread is inside a job
        self._recover_lock = threading.Lock()       # one stale-job recovery at a time
        self._last_recover: Optional[float] = None
        self.recover_every_s = float(getattr(rt, "janitor_every", 60.0))   # the same throttle as the janitor that runs after each job
        self.unhealthy_cooldown_s = 10.0            # pod mode: while the Pod is not ready the handler claims nothing; wait before the poll loop asks again

    def enqueue(self, job_id: str) -> bool:
        with self._lock:
            if job_id in self._pending:
                return False
            self._pending.add(job_id)
        self._q.put(job_id)
        return True

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                job_id = self._q.get(timeout=0.2)
            except queue.Empty:
                continue
            self._busy.set()
            try:
                res = self.rt.handle({"input": {"job_id": job_id}})
            except BaseException as exc:                                    # the handler never raises; this is a last guard so the thread survives
                log.error("handler raised", extra={"event": "local_handler_error", "type": type(exc).__name__})
                res = {"error": "internal_error"}
            finally:
                with self._lock:
                    self._pending.discard(job_id)
                self._busy.clear()
            self.results[job_id] = res
            if self.on_result:
                self.on_result(job_id, res)
            if res.get("refresh_worker"):
                time.sleep(self.unhealthy_cooldown_s)
            elif res.get("retry") or res.get("error") == "worker_busy":
                time.sleep(0.5)                                              # the poll loop re-enqueues a job that is still queued

    def recover_stale(self) -> Optional[Dict[str, int]]:
        """Requeue (attempts left) or fail with WORKER_LOST the jobs whose worker died (expired lease), even when no new job arrives: without this a crashed 'processing' row would keep the
        GPU looking busy for ever. It is the store's own recover_stale() (same retry and WORKER_LOST rules as the janitor). Skipped while this service is itself inside a job (that job's
        heartbeat is alive and its own janitor runs afterwards), while another recovery runs, and inside the throttle window. Returns None when skipped."""
        if self._busy.is_set() or not self._recover_lock.acquire(blocking=False):
            return None
        try:
            now = time.monotonic()
            if self._last_recover is not None and now - self._last_recover < self.recover_every_s:
                return None
            self._last_recover = now
            if self._busy.is_set():
                return None
            out = self.rt.c.store.recover_stale()
            if out.get("requeued") or out.get("failed"):
                log.warning("stale jobs recovered", extra={"event": "local_stale_recovered", "requeued": out["requeued"], "failed": out["failed"]})
            return out
        except Exception:
            log.warning("stale recovery failed", extra={"event": "local_stale_recovery_error"})
            return None
        finally:
            self._recover_lock.release()

    def _poll(self) -> None:
        while not self._stop.wait(self.poll_s):
            self.recover_stale()
            try:
                ids = self.queued_fn() if self.queued_fn else queued_job_ids(self.db_path)
            except Exception:
                log.warning("queue read failed", extra={"event": "queue_read_error"})
                continue
            for jid in ids:
                self.enqueue(jid)

    def start(self) -> None:
        for fn in (self._run, self._poll):
            t = threading.Thread(target=fn, daemon=True); t.start(); self._threads.append(t)

    def stop(self) -> None:
        self._stop.set(); self.rt.request_shutdown()
        for t in self._threads:
            t.join(timeout=5)


def make_http_server(svc: LocalWorkerService, host: str, port: int) -> ThreadingHTTPServer:
    if host not in LOOPBACK:
        raise ValueError("the local worker service only binds to this computer (127.0.0.1, ::1 or localhost)")

    class H(BaseHTTPRequestHandler):
        server_version = "mytrend-local-worker"

        def log_message(self, *a):          # no request log lines (a job id is the only content, but nothing needs to be printed per request)
            return

        def _send(self, code: int, doc: Dict) -> None:
            body = json.dumps(doc).encode()
            self.send_response(code); self.send_header("content-type", "application/json"); self.send_header("content-length", str(len(body))); self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.split("?")[0] == "/health":
                self._send(200, svc.rt.health())
            else:
                self._send(404, {"error": "not_found"})

        def do_POST(self):
            try:
                n = int(self.headers.get("content-length", "0"))
            except ValueError:
                return self._send(400, {"error": "invalid_input"})
            if n <= 0 or n > MAX_BODY:
                return self._send(413 if n > MAX_BODY else 400, {"error": "invalid_input"})
            try:
                event = json.loads(self.rfile.read(n))
            except ValueError:
                return self._send(400, {"error": "invalid_input"})
            req = svc.rt._parse(event)                                       # the production parser: only {"job_id"} / {"action":"process"|"health"} (test_submit stays off)
            if req is None or req["action"] not in ("process", "health"):
                return self._send(400, {"error": "invalid_input"})
            if req["action"] == "health":
                return self._send(200, svc.rt.health())
            self._send(202, {"accepted": True, "queued_new": svc.enqueue(req["job_id"])})

    return ThreadingHTTPServer((host, port), H)


def main(argv: Optional[List[str]] = None, environ: Optional[Mapping[str, str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m worker.local_server")
    ap.add_argument("--host", default="127.0.0.1"); ap.add_argument("--port", type=int, default=8899)
    g = ap.add_mutually_exclusive_group(); g.add_argument("--stand-in", dest="mode", action="store_const", const="stand-in"); g.add_argument("--real", dest="mode", action="store_const", const="real"); g.add_argument("--pod", dest="mode", action="store_const", const="pod")
    ap.add_argument("--pod-config", default=None, help="the owner's Pod approval file (JSON, see docs/REMOTE_POD_RUNNER.md)"); ap.add_argument("--claude-md", default=None)
    ap.add_argument("--env-file", default=None, help="KEY=VALUE file with the worker settings (out/local_chain/worker.env)")
    ap.add_argument("--sample-video", default=None); ap.add_argument("--delay", type=float, default=3.0, help="stand-in render seconds")
    ap.add_argument("--no-decode-check", action="store_true", help="stand-in mode only: skip the ffmpeg photo decode check")
    ap.add_argument("--poll", type=float, default=2.0, help="seconds between polls for queued jobs")
    ap.add_argument("--lifecycle-policy", default=None, help="--pod only: automatic GPU start/stop policy (JSON, docs/PERSISTENT_GPU.md); replaces --pod-config. Auto-start stays off unless the owner confirmed the budget in the file")
    a = ap.parse_args(argv)
    mode = a.mode or "stand-in"
    env = os.environ if environ is None else environ
    try:
        if a.env_file:
            env = load_env_file(a.env_file, env)
        if mode == "stand-in" and not a.sample_video:
            a.sample_video = env.get("SAMPLE_VIDEO")
        rt = build_runtime(env, mode, a.sample_video, a.delay, a.no_decode_check, a.pod_config, a.claude_md, lifecycle_policy=a.lifecycle_policy)
        if mode == "real":
            pre = rt.warm_up()
            if not pre.ok:
                print(json.dumps({"error": "model_preflight_failed", "problems": len(pre.problems)})); return 3
        svc = LocalWorkerService(rt, rt.cfg["jobs_db_path"], a.poll)
        httpd = make_http_server(svc, a.host, a.port)
    except (ValueError, OSError) as exc:
        print(json.dumps({"error": "start_failed", "reason": str(exc)[:200]})); return 2
    svc.start()
    monitor = None
    if getattr(rt, "lifecycle", None) is not None:
        from .pod_lifecycle import LifecycleMonitor
        monitor = LifecycleMonitor(rt.lifecycle); monitor.start()
    print(json.dumps({"listening": "http://%s:%d/" % (a.host, httpd.server_address[1]), "mode": mode, "templates": rt.c.registry.ids()}), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if monitor:
            monitor.stop()
        svc.stop(); httpd.server_close()
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    sys.exit(main())
