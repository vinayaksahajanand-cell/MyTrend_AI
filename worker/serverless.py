"""RunPod Serverless integration (Gate 2B, local only: nothing is deployed, no endpoint exists, the `runpod` package is not installed here).

Contract (from RunPod's public docs, read 2026-11-30; second-hand): the platform calls handler(event) with event = {"id": <platform job id>, "input": {...}}; whatever
dict the handler returns becomes the job output; an exception that escapes is turned into a FAILED job WITH exception details, so this handler never lets one escape
(it returns generic results instead); a returned dict {"refresh_worker": True, "job_results": {...}} makes the platform restart the worker and strips the flag.
There is no exactly-once delivery guarantee, so the handler is idempotent by our own job id. Input is tiny: {"job_id": "<24 hex>"}; the photo lives in object storage
(`uploads/<job_id>.<ext>`), the result video is written to `outputs/<job_id>.mp4`, and job state lives in the jobs table; nothing large travels through the platform.

Input actions:  {"job_id": "..."}  or {"action": "process", "job_id": "..."}  -> process that job;   {"action": "health"} -> readiness (no job touched).
Output for a job (always a dict, platform status COMPLETED when the handler returns normally):
  {"job_id", "state": completed|failed|queued|processing|lost, "progress", "message" (user-safe text), "attempts", ["category", "code"] on failure, "output_ready" on
   completion, "retry": true when the job was left queued for another delivery}.  The backend (not the end user) reads "code"; users only ever see "message".
OBSERVED with the real SDK 2.2.1 (local test mode, 2026-11-30): a returned dict with an "error" key makes the platform job FAILED with that string and drops the other keys, so the
backend must decide on resubmission from the error string (for example worker_shutting_down, worker_busy), not from "retry". Job outcomes (including state "failed") have no "error" key and stay COMPLETED.
Failures that are not about the job: {"error": "invalid_input" | "job_not_found" | "worker_busy" | "internal_error"} and, for a broken model set,
{"refresh_worker": True, "job_results": {"error": "worker_unhealthy"}} (nothing was claimed; the worker is restarted).
Retries: when the job core schedules a retry (infrastructure fault, attempts left) the handler retries INSIDE the same invocation if the execution budget has room for
another full job timeout; otherwise it returns state "queued" + retry true and the backend must re-submit (the platform does not retry a job that returned normally).
TEST-ONLY bootstrap (Gate 2B-local, DISABLED unless ENABLE_TEST_SUBMIT=1): {"action": "test_submit", "job_id", "template_id", "input_key": "uploads/<job_id>.<jpg|png>", "age_confirmed": true}
creates the job row from a photo that is already in storage and then processes it. It exists ONLY because job state is a SQLite file on the worker's own disk, so a fresh
Serverless worker knows no job. It does NOT solve shared job state or cross-worker retries: another worker (or this one after a restart) has no row, so every
(re)delivery of the same event creates a NEW row with attempts back at 0, and max_attempts protects nothing across workers; whoever re-sends the event must cap the
number of tries. Fail-closed guards (all must hold, otherwise {"error": "test_submit_refused"} and nothing is created or rendered): the flag AND a non-empty
TEST_SUBMIT_ALLOWED_SHA256 list (the exact SHA-256 of each photo that may be used, the same exact-hash principle as the CLAUDE.md allowlist), age_confirmed is literally
true (the 18+ gate of JobService.submit), input_key is exactly uploads/<job_id>.<ext>, the template is active, the stored bytes pass validate_image and match the
extension. With the flag off the action does not exist: such an event gets {"error": "invalid_input"} like any unknown action. Normal "process" jobs are unchanged.
Operations notes: set the endpoint's max concurrency per worker to 1 (a worker holds one lease); the endpoint execution timeout must exceed EXECUTION_BUDGET_S by at
least 30 s (validate_endpoint_settings checks this); idle timeout and workers are endpoint settings, not code."""
from __future__ import annotations

import logging
import os
import re
import json
import hashlib
import secrets
import signal
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Mapping, Optional

from .checks import VerifySwapChecker
from .repair import FrameRepairer, RepairConfig, SubprocessFaceCounter
from .config import Limits
from .core import Outcome, Skipped, Worker
from .errors import JobError
from .costlog import CostLog
from .decode import FfmpegDecodeChecker
from .janitor import Janitor
from .jobs import JobStore, public_view
from .models import ModelCheckFailed, ModelPreflight, parse_manifest, required_for, required_for_registry
from .provenance import LabelBakedFinalizer
from .runner import FaceFusionRunner
from .storage import LocalStorage, StorageError, StorageNotFound
from .storage_s3 import S3Storage
from .store_api import JobStoreBase, JobStoreError
from .sysinfo import collect_sysinfo
from .validation import extension_for, validate_image
from .template_sync import TemplateFetcher, TemplateSyncError, sync_templates
from .templates import ID_RE, TemplateRegistry

log = logging.getLogger("worker.serverless")
_IMPORTED_AT = time.perf_counter()          # for the start-up timing report: seconds from importing this module to the end of warm-up
JOB_ID_RE = re.compile(r"[0-9a-f]{24}")
ALLOWED_INPUT_KEYS = {"job_id", "action"}
TEST_SUBMIT_KEYS = {"action", "job_id", "template_id", "input_key", "age_confirmed"}
TEST_USER_ID = "test-bootstrap"
SHA_RE = re.compile(r"[0-9a-f]{64}")
MAX_EVENT_BYTES = 10_000


# ---------------------------------------------------------------------- configuration
def _num(environ: Mapping[str, str], name: str, default: float, lo: float, hi: float) -> float:
    raw = environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        v = float(raw)
    except ValueError:
        raise ValueError("%s must be a number" % name)                      # name only, never the value
    if not (lo <= v <= hi):
        raise ValueError("%s is out of range" % name)
    return v


def _flag(environ: Mapping[str, str], name: str) -> bool:
    raw = environ.get(name, "")
    if raw in ("", "0"):
        return False
    if raw == "1":
        return True
    raise ValueError("%s must be 0 or 1" % name)                            # name only; anything else is a typo, not a silent default


def _choice(environ: Mapping[str, str], name: str, default: str, allowed: tuple) -> str:
    raw = environ.get(name)
    if raw is None or raw == "":
        return default
    if raw not in allowed:
        raise ValueError("%s must be one of: %s" % (name, ", ".join(allowed)))              # the allowed words only, never the value
    return raw


def _sha_list(raw: Optional[str]) -> tuple:
    items = [x.strip() for x in (raw or "").split(",") if x.strip()]
    if len(items) > 5 or any(not SHA_RE.fullmatch(x) for x in items):
        raise ValueError("TEST_SUBMIT_ALLOWED_SHA256 must be at most 5 comma-separated lowercase SHA-256 values")
    return tuple(items)


def config_from_env(environ: Mapping[str, str]) -> Dict:
    """Typed configuration from environment variables (defaults are the paths of the worker image). Secrets (S3_*) are read later by S3Storage.from_env only."""
    b = environ.get("STORAGE_BACKEND", "local")
    if b not in ("local", "s3"):
        raise ValueError("STORAGE_BACKEND must be local or s3")
    env_name = environ.get("MYTREND_ENV", "development")
    if env_name not in ("development", "production"):
        raise ValueError("MYTREND_ENV must be development or production")
    if env_name == "production" and "STORE_BACKEND" not in environ:                  # no silent default store in production: the operator must name it
        raise ValueError("MYTREND_ENV=production needs STORE_BACKEND to be set explicitly (postgres); no default job store is chosen")
    cfg = {
        "storage_backend": b,
        "local_storage_dir": environ.get("LOCAL_STORAGE_DIR", "/tmp/mytrend/storage"),
        "store_backend": environ.get("STORE_BACKEND", "sqlite"),
        "jobs_db_path": environ.get("JOBS_DB_PATH", "/tmp/mytrend/jobs.sqlite"),
        "work_dir": environ.get("WORK_DIR", "/tmp/mytrend/work"),
        "cost_log": environ.get("COST_LOG", "/tmp/mytrend/cost_log.jsonl"),
        "ff_dir": environ.get("FF_DIR", "/opt/facefusion"),
        "ff_python": environ.get("FF_PYTHON", "/opt/ffenv/bin/python"),
        "models_dir": environ.get("MODELS_DIR", "/opt/facefusion/.assets/models"),
        "manifest_sha": environ.get("MODEL_MANIFEST_SHA", "/opt/mytrend/models/MANIFEST.sha256"),
        "manifest_crc": environ.get("MODEL_MANIFEST_CRC", "/opt/mytrend/models/MANIFEST.crc"),
        "templates_json": environ.get("TEMPLATES_JSON", "/opt/mytrend/templates.json"),
        "templates_root": environ.get("TEMPLATES_ROOT", "/opt/mytrend/templates"),
        "templates_source": environ.get("TEMPLATES_SOURCE", "local"),
        "templates_fetch": environ.get("TEMPLATES_FETCH") or "eager",                       # eager (default): every active template at start-up; lazy: only the registry at start-up, the files per job
        "templates_cache_dir": environ.get("TEMPLATES_CACHE_DIR", "/tmp/mytrend/templates"),
        "templates_registry_sha256": environ.get("TEMPLATES_REGISTRY_SHA256") or None,
        "verify_swap_script": environ.get("VERIFY_SWAP_SCRIPT", "/opt/mytrend/verify_swap.py"),
        "checker_python": environ.get("CHECKER_PYTHON", "python3"),
        "label_tolerance": _num(environ, "LABEL_TOLERANCE", 6.0, 0.5, 30.0),
        "max_unswapped_pct": _num(environ, "OUTPUT_MAX_UNSWAPPED_PCT", 15.0, 1.0, 50.0),      # % of frames that may be unchanged (people turned away, a hidden face) before the output counts as unswapped
        "max_unswapped_run": int(_num(environ, "OUTPUT_MAX_UNSWAPPED_RUN", 48, 1, 120)),      # unchanged frames in a row that are still accepted (48 = 2 s at 24 fps)
        "frame_tolerance": int(_num(environ, "OUTPUT_FRAME_TOLERANCE", 10, 0, 30)),      # frames the output may have more or fewer than the template (output check and label check)
        "output_repair": _flag(environ, "OUTPUT_REPAIR_FRAMES"),                         # OFF unless exactly 1: replace an isolated frame that lost a face by the middle of its neighbours (worker/repair.py, docs/FRAME_REPAIR.md)
        "output_repair_max_frames": int(_num(environ, "OUTPUT_REPAIR_MAX_FRAMES", 3, 1, 5)),   # at most this many frames repaired in one output
        "output_repair_pad_after": _flag(environ, "OUTPUT_REPAIR_PAD_AFTER") if _flag(environ, "OUTPUT_REPAIR_FRAMES") else False,   # read only when the repair is on; OFF unless exactly 1: also replace the frame after a repaired one, built as a pair
        "count_faces_script": environ.get("COUNT_FACES_SCRIPT", "/opt/mytrend/count_faces.py"),
        "count_faces_providers": _choice(environ, "COUNT_FACES_PROVIDERS", "cuda", ("cpu", "cuda")),   # the face counter runs on the same provider as the render
        "rate_per_hour": _num(environ, "RATE_PER_HOUR", -1.0, -1.0, 100.0),
        "execution_budget_s": _num(environ, "EXECUTION_BUDGET_S", 570.0, 30.0, 86400.0),
        "janitor_every_s": _num(environ, "JANITOR_EVERY_S", 60.0, 1.0, 3600.0),
        "job_timeout_s": int(_num(environ, "JOB_TIMEOUT_S", 240, 5, 3600)),
        # database connection settings (used by the Postgres backend only; the defaults are the values that were hard-coded before)
        "db_connect_timeout_s": int(_num(environ, "DB_CONNECT_TIMEOUT_S", 10, 1, 120)),
        "db_statement_timeout_ms": int(_num(environ, "DB_STATEMENT_TIMEOUT_MS", 15000, 500, 600000)),
        "db_lock_timeout_ms": int(_num(environ, "DB_LOCK_TIMEOUT_MS", 10000, 100, 600000)),
        "gpu_claim_gate": _flag(environ, "GPU_CLAIM_GATE_ENABLED"),            # off until migration 012 is applied; then claims pause while the hosted controller drains or stops the Pod
    }
    if cfg["rate_per_hour"] < 0:
        cfg["rate_per_hour"] = None
    cfg["enable_test_submit"] = _flag(environ, "ENABLE_TEST_SUBMIT")
    cfg["test_submit_allowed_sha256"] = _sha_list(environ.get("TEST_SUBMIT_ALLOWED_SHA256"))
    if cfg["enable_test_submit"] and not cfg["test_submit_allowed_sha256"]:
        raise ValueError("TEST_SUBMIT_ALLOWED_SHA256 is required when ENABLE_TEST_SUBMIT=1")      # fail closed: a half-configured test flag never starts
    if cfg["store_backend"] not in ("sqlite", "postgres"):
        raise ValueError("STORE_BACKEND must be sqlite or postgres")        # DATABASE_URL (a secret) is read in build_components only, never kept in cfg
    if cfg["store_backend"] == "sqlite" and environ.get("DATABASE_URL"):    # a database URL next to the SQLite backend: never guess which one was meant (only the variable names are shown)
        raise ValueError("DATABASE_URL is set but STORE_BACKEND is sqlite (explicitly or by default): set STORE_BACKEND=postgres, or remove DATABASE_URL")
    cfg["mytrend_env"] = env_name
    wv = [w.strip() for w in environ.get("CONSENT_WORDING_VERSIONS", "").split(",") if w.strip()]
    if any(not re.fullmatch(r"[A-Za-z0-9._-]{1,32}", w) for w in wv):
        raise ValueError("CONSENT_WORDING_VERSIONS must be a comma-separated list of ids (1-32 characters of A-Z a-z 0-9 . _ -)")
    cfg["consent_wording_versions"] = wv                                     # ids of the owner/legal-approved wordings this worker accepts (the legal text itself is never stored here)
    if env_name == "production":                                            # every production worker is a GPU worker: PostgreSQL and the claim gate are mandatory (fail closed, before any store exists)
        if cfg["store_backend"] != "postgres":
            raise ValueError("MYTREND_ENV=production requires STORE_BACKEND=postgres (SQLite is not accepted for production GPU workers)")
        if not environ.get("DATABASE_URL"):
            raise ValueError("MYTREND_ENV=production requires DATABASE_URL to be set")
        if not wv:
            raise ValueError("MYTREND_ENV=production requires CONSENT_WORDING_VERSIONS (the approved consent wording id(s)); no photo is rendered without a stored declaration")
        if environ.get("GPU_CLAIM_GATE_ENABLED") != "1":                    # exactly "1": missing, empty, 0, true, yes, anything else is refused
            raise ValueError("MYTREND_ENV=production requires GPU_CLAIM_GATE_ENABLED=1 (exactly)")
    if cfg["templates_source"] not in ("local", "storage"):
        raise ValueError("TEMPLATES_SOURCE must be local or storage")
    if cfg["templates_fetch"] not in ("eager", "lazy"):
        raise ValueError("TEMPLATES_FETCH must be eager or lazy")
    if cfg["templates_fetch"] == "lazy" and cfg["templates_source"] != "storage":
        raise ValueError("TEMPLATES_FETCH=lazy needs TEMPLATES_SOURCE=storage")
    if cfg["templates_registry_sha256"] is not None and not re.fullmatch(r"[0-9a-f]{64}", cfg["templates_registry_sha256"]):
        raise ValueError("TEMPLATES_REGISTRY_SHA256 must be 64 lowercase hex digits")
    return cfg


def make_limits(cfg: Mapping) -> Limits:
    t = int(cfg.get("job_timeout_s", 240))
    return Limits(job_timeout_s=t, lease_s=t + 60, heartbeat_s=min(30.0, float(t)))


def validate_endpoint_settings(execution_timeout_s: float, cfg: Mapping, limits: Optional[Limits] = None) -> List[str]:
    """Problems with the endpoint's execution timeout (an endpoint setting) versus this code's own budgets. The worker's own job timeout must fire first,
    so a timed-out job is cleaned up by us instead of the platform stopping the worker mid-job."""
    limits = limits or make_limits(cfg); budget = float(cfg.get("execution_budget_s", 570.0)); problems = []
    if budget > execution_timeout_s - 30:
        problems.append("execution_budget_s (%.0f) must be at least 30 s below the endpoint execution timeout (%.0f)" % (budget, execution_timeout_s))
    if limits.job_timeout_s + 30 > budget:
        problems.append("execution_budget_s (%.0f) cannot fit one job of %d s plus 30 s of overhead" % (budget, limits.job_timeout_s))
    if execution_timeout_s < limits.job_timeout_s + 60:
        problems.append("the endpoint execution timeout (%.0f) is shorter than one job plus overhead" % execution_timeout_s)
    return problems


# ---------------------------------------------------------------------- runtime
@dataclass
class Components:
    """Everything the handler needs; tests inject fakes, production builds the real ones from the configuration."""
    store: JobStoreBase
    storage: object
    worker: Worker
    janitor: Janitor
    registry: TemplateRegistry
    models: object
    limits: Limits
    template_sync: Optional[Dict] = None        # summary of the start-up template fetch (None when the templates come from a local folder)
    startup: Dict = field(default_factory=dict)  # seconds spent on the build steps at cold start (template_sync, build_components); warm-up adds the rest
    template_fetcher: Optional[object] = None   # TEMPLATES_FETCH=lazy: the per-job fetcher (health shows its counters); None otherwise


def build_components(cfg: Mapping, environ: Optional[Mapping[str, str]] = None, clock: Callable[[], float] = time.time, **override) -> Components:
    """Real components from the configuration; any of storage/store/runner/checker/finalizer/decoder/models/registry can be overridden (tests)."""
    environ = os.environ if environ is None else environ
    t_build, timings = time.perf_counter(), {}
    limits = override.get("limits") or make_limits(cfg)
    production = cfg.get("mytrend_env") == "production" or environ.get("MYTREND_ENV") == "production"      # a hand-made cfg cannot switch the production rules off
    if override.get("store"):
        store = override["store"]
    elif cfg.get("store_backend") == "postgres":                                  # shared job state for Serverless workers (see docs/SUPABASE_SETUP.md)
        dsn = environ.get("DATABASE_URL")
        if not dsn:
            raise JobStoreError("database configuration incomplete: DATABASE_URL")   # the name only, never a value
        from .store_pg import PostgresJobStore                                     # lazy: psycopg is needed only for this backend
        gate_kw = {"claim_gate": True} if (production or cfg.get("gpu_claim_gate")) else {}     # production: the claim gate is always on
        store = PostgresJobStore(dsn, limits, connect_timeout_s=cfg.get("db_connect_timeout_s", 10), statement_timeout_ms=cfg.get("db_statement_timeout_ms", 15000),
                                 lock_timeout_ms=cfg.get("db_lock_timeout_ms", 10000), **gate_kw)          # the values come from configuration; the URL is never kept in cfg and never shown
    else:                                                                          # default: the local SQLite file (one worker, tests, local runs)
        if production:
            raise JobStoreError("production requires STORE_BACKEND=postgres (SQLite is not accepted for production GPU workers)")
        os.makedirs(os.path.dirname(os.path.abspath(cfg["jobs_db_path"])), exist_ok=True)
        store = JobStore(cfg["jobs_db_path"], limits, clock)
    storage = override.get("storage") or (S3Storage.from_env(environ) if cfg["storage_backend"] == "s3" else LocalStorage(cfg["local_storage_dir"]))
    sync_info, template_fetcher = None, None
    if override.get("registry"):
        registry = override["registry"]
    elif cfg.get("templates_source") == "storage":                              # templates stay out of the image: fetched and hash-verified now (eager) or per job (lazy)
        t_sync = time.perf_counter()
        lazy = cfg.get("templates_fetch") == "lazy"                             # lazy: only registry.json now (the cold start no longer grows with every published template)
        res = sync_templates(storage, cfg["templates_cache_dir"], limits, registry_sha256=cfg.get("templates_registry_sha256"), lazy=lazy)
        timings["template_sync"] = round(time.perf_counter() - t_sync, 3)
        registry, sync_info = res.registry, res.summary()
        if lazy:
            template_fetcher = TemplateFetcher(storage, cfg["templates_cache_dir"], registry)
    else:
        registry = TemplateRegistry.load(cfg["templates_json"], cfg["templates_root"], limits)
    if override.get("models") is not None:
        models = override["models"]
    else:
        models = ModelPreflight(cfg["models_dir"], parse_manifest(cfg["manifest_sha"], cfg["manifest_crc"]), required_for_registry(registry))      # the masks and enhancers of the template parts too: a part with "region" or "occlusion_many" needs its models
    runner = override.get("runner") or FaceFusionRunner(cfg["ff_dir"], cfg["ff_python"])
    checker = override.get("checker") or VerifySwapChecker(cfg["verify_swap_script"], cfg.get("checker_python", "python3"), fast=True, frame_tolerance=cfg.get("frame_tolerance", 10),
                                                                                      max_unswapped_share=cfg.get("max_unswapped_pct", 15.0) / 100.0, max_unswapped_run=cfg.get("max_unswapped_run", 48))   # no duplicate decoding (see checks.py)
    finalizer = override.get("finalizer") or LabelBakedFinalizer(cfg.get("label_tolerance", 6.0), max_extra_frames=cfg.get("frame_tolerance", 10), max_fewer_frames=cfg.get("frame_tolerance", 10))
    decoder = override.get("decoder") or FfmpegDecodeChecker()
    costlog = CostLog(cfg["cost_log"], cfg.get("rate_per_hour"))
    worker_id = "rp-" + (environ.get("RUNPOD_POD_ID") or secrets.token_hex(4))
    consent_gate = override.get("consent_gate")
    if consent_gate is None and (production or cfg.get("consent_wording_versions")):          # production: always on, cannot be configured away
        if not hasattr(store, "consents"):
            raise JobStoreError("the job store cannot read photo declarations (production needs the PostgreSQL store with migration 015)")
        from .consent import ConsentGate
        consent_gate = ConsentGate(store.consents, cfg.get("consent_wording_versions") or [])
    repairer = override.get("repairer")
    if repairer is None and cfg.get("output_repair"):                                      # off by default: nothing changes unless OUTPUT_REPAIR_FRAMES=1
        repairer = FrameRepairer(SubprocessFaceCounter(cfg["ff_python"], cfg.get("count_faces_script", "/opt/mytrend/count_faces.py"), cfg["ff_dir"], cfg.get("count_faces_providers", "cuda")),
                                 RepairConfig(max_frames=cfg.get("output_repair_max_frames", 3), pad_after=1 if cfg.get("output_repair_pad_after") else 0))
    worker = Worker(store, storage, registry, runner, checker, finalizer, cfg["work_dir"], limits, costlog, worker_id, clock, decoder=decoder, models=models, consent_gate=consent_gate, repairer=repairer, template_fetcher=template_fetcher)
    timings["build_components"] = round(time.perf_counter() - t_build, 3)
    return Components(store, storage, worker, Janitor(store, storage, cfg["work_dir"], limits, clock), registry, models, limits, sync_info, timings, template_fetcher)


class Runtime:
    def __init__(self, comp: Components, cfg: Mapping, clock: Callable[[], float] = time.time) -> None:
        self.c, self.cfg, self.clock = comp, cfg, clock
        self.budget = float(cfg.get("execution_budget_s", 570.0)); self.janitor_every = float(cfg.get("janitor_every_s", 60.0))
        self._last_janitor: Optional[float] = None
        self.progress_cb: Optional[Callable[[dict, str], None]] = None      # set by start() to runpod.serverless.progress_update
        self.shutdown = threading.Event()                                   # set on SIGTERM/SIGINT: no new job, no retry, the running render is killed
        if hasattr(comp.worker, "runner"):
            comp.worker.runner.cancel = self.shutdown
        self.test_submit = bool(cfg.get("enable_test_submit", False))               # TEST-ONLY bootstrap, off by default (see the module docstring for its limits)
        self.test_allowed = frozenset(cfg.get("test_submit_allowed_sha256") or ())
        probe_model = os.path.join(str(cfg.get("models_dir", "")), "fan_68_5.onnx")   # smallest baked model: only used to open a session
        self.sysinfo_fn: Callable[[], Dict] = lambda: collect_sysinfo(cfg.get("ff_python"), probe_model)
        self._sysinfo: Optional[Dict] = None
        self.startup: Dict[str, float] = dict(getattr(comp, "startup", None) or {})   # cold-start seconds per step, filled by the build and by warm_up()

    def warm_up(self):
        """All cold-start work that must never be repeated per job, done once before the first job is accepted: verify the models (the one expensive hashing pass; later
        checks only re-stat the files) and measure the GPU/ONNX facts (cached). Records the seconds of each step in `startup` (also shown by `health`). Returns the model check.
        NOT included: FaceFusion loads its models into the GPU inside each render process (the worker never holds a loaded model), so that cost is per job and shows up as
        `render_overhead` in the cost log, not here."""
        t = time.perf_counter()
        pre = self.c.models.check()
        self.startup["model_preflight"] = round(time.perf_counter() - t, 3)
        t = time.perf_counter()
        self.sysinfo()
        self.startup["sysinfo"] = round(time.perf_counter() - t, 3)
        self.startup["since_module_import"] = round(time.perf_counter() - _IMPORTED_AT, 3)
        return pre

    def sysinfo(self) -> Dict:
        """GPU/driver and ONNX Runtime facts, measured once (start-up or the first health call) and cached; never raises."""
        if self._sysinfo is None:
            try:
                self._sysinfo = dict(self.sysinfo_fn())
            except Exception:
                self._sysinfo = {"gpu": None, "onnxruntime": None}
        return self._sysinfo

    def request_shutdown(self) -> None:
        """Worker shutdown. The running render (if any) is killed, its job goes back to the queue (WORKER_LOST, retryable; its photo is kept for the retry),
        the work folder is removed by the normal cleanup, and no further job is accepted. Safe to call from a signal handler and more than once."""
        self.shutdown.set()

    # ------------------------------------------------------------------
    def health(self) -> Dict:
        pre = self.c.models.check()
        store_ok, counts = bool(self.c.store.ping()), None
        if store_ok:
            try:
                counts = self.c.store.counts()
            except Exception:                                                  # the database went away between the two calls: report it, never raise from health
                store_ok = False
        out = {"ok": bool(pre.ok) and store_ok, "job_store": {"backend": getattr(self.c.store, "backend", "local"), "ok": store_ok}, "templates": len(self.c.registry.ids()), "models_checked": pre.checked, "job_counts": counts}
        if not pre.ok:
            out["problems"] = [p.split(":")[0] for p in pre.problems][:20]       # model names only
        if self.c.template_sync is not None:
            out["template_sync"] = self.c.template_sync
            if getattr(self.c, "template_fetcher", None) is not None:            # lazy mode: what the jobs of this worker fetched so far (ids and fixed words only)
                out["template_sync"] = {**self.c.template_sync, **self.c.template_fetcher.summary()}
        out.update(self.sysinfo())                                             # "gpu" and "onnxruntime" (null when not measurable)
        if self.startup:
            out["startup_seconds"] = dict(self.startup)                        # measured once at cold start (only present after the build / warm-up recorded something)
        return out

    def _janitor(self) -> None:
        now = self.clock()
        if self._last_janitor is not None and now - self._last_janitor < self.janitor_every:
            return
        self._last_janitor = now
        try:
            self.c.janitor.run_once()
        except Exception:
            log.warning("janitor failed", extra={"event": "janitor_error"})

    def _progress(self, event: dict, text: str) -> None:
        if self.progress_cb:
            try:
                self.progress_cb(event, text)
            except Exception:
                pass

    @staticmethod
    def _result(row: dict, **extra) -> Dict:
        v = public_view(row)
        out = {"job_id": row["id"], "state": v["state"], "progress": v["progress"], "message": v["message"], "attempts": row["attempts"]}
        if v["state"] == "failed":
            out["category"] = v.get("category", "service"); out["code"] = row["error_code"]
        if v["state"] == "completed":
            out["output_ready"] = True
        out.update(extra)
        return out

    def _parse(self, event) -> Optional[Dict]:
        if not isinstance(event, dict) or not isinstance(event.get("input"), dict):
            return None
        inp = event["input"]
        if set(inp) - (ALLOWED_INPUT_KEYS | (TEST_SUBMIT_KEYS if self.test_submit else set())) or len(repr(inp)) > MAX_EVENT_BYTES:
            return None
        action = inp.get("action", "process")
        if action == "health":
            return {"action": "health"} if set(inp) <= {"action"} else None
        if action == "test_submit" and self.test_submit:                       # with the flag off this action does not exist
            jid, tpl, key = inp.get("job_id"), inp.get("template_id"), inp.get("input_key")
            if set(inp) != TEST_SUBMIT_KEYS or not isinstance(jid, str) or not JOB_ID_RE.fullmatch(jid) or not isinstance(tpl, str) or not ID_RE.fullmatch(tpl):
                return None
            if not isinstance(key, str) or key not in ("uploads/%s.jpg" % jid, "uploads/%s.png" % jid):
                return None
            return {"action": "test_submit", "job_id": jid, "template_id": tpl, "input_key": key, "age_confirmed": inp.get("age_confirmed")}
        if action != "process" or not set(inp) <= ALLOWED_INPUT_KEYS or not isinstance(inp.get("job_id"), str) or not JOB_ID_RE.fullmatch(inp["job_id"]):
            return None
        return {"action": "process", "job_id": inp["job_id"]}

    # ------------------------------------------------------------------
    def handle(self, event) -> Dict:
        try:
            req = self._parse(event)
            if req is None:
                return {"error": "invalid_input"}
            if req["action"] == "health":
                return self.health()
            if self.shutdown.is_set():                                        # nothing claimed: the backend re-submits to another worker
                return {"error": "worker_shutting_down", "retry": True}
            if req["action"] == "test_submit":
                refused, created = self._bootstrap(req)
                if refused is not None:
                    return refused
                res = self._process(event, req["job_id"])
                if created and isinstance(res, dict) and "state" in res:
                    res["bootstrapped"] = True                                  # this worker created the row (test-only; see the module docstring)
                return res
            return self._process(event, req["job_id"])
        except ModelCheckFailed as exc:
            log.error("model set rejected, restarting the worker", extra={"event": "worker_unhealthy", "problems": len(exc.problems)})
            return {"refresh_worker": True, "job_results": {"error": "worker_unhealthy"}}
        except StorageError:
            log.error("storage error in handler", extra={"event": "storage_error"})
            return {"error": "internal_error"}
        except Exception as exc:                                              # never let an exception reach the platform: it would carry details
            log.error("handler error", extra={"event": "handler_error", "type": type(exc).__name__})
            return {"error": "internal_error"}

    def _bootstrap(self, req: Dict):
        """TEST-ONLY. Returns (refusal dict or None, created). Every guard fails closed; a refusal reveals nothing but a fixed word (the reason goes to the log as a code)."""
        jid = req["job_id"]

        def refuse(reason: str):
            log.warning("test_submit refused", extra={"event": "test_submit_refused", "reason": reason})
            return {"error": "test_submit_refused"}, False
        if self.c.store.get(jid) is not None:                                  # this worker already knows the job: normal duplicate / retry handling
            return None, False
        if req["age_confirmed"] is not True:                                   # same strict rule as JobService.submit
            return refuse("age_not_confirmed")
        if not self.test_allowed:
            return refuse("no_allowlist")
        if not self.c.registry.is_available(req["template_id"]):
            return refuse("unknown_template")
        if self.c.registry.get(req["template_id"]).faces != 1:                  # the test-only bootstrap carries ONE photo
            return refuse("two_person_template")
        fd, tmp = tempfile.mkstemp(prefix="bootstrap_photo_")
        os.close(fd)
        try:
            try:
                self.c.storage.get_file(req["input_key"], tmp)
            except StorageNotFound:
                return refuse("photo_missing")
            except StorageError:
                return refuse("storage_error")
            if os.path.getsize(tmp) > self.c.limits.max_image_bytes:
                return refuse("photo_too_large")
            with open(tmp, "rb") as fh:
                data = fh.read()
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        if hashlib.sha256(data).hexdigest() not in self.test_allowed:         # only the exact photos the owner allowlisted
            return refuse("photo_not_allowlisted")
        try:
            kind, _w, _h = validate_image(data, self.c.limits)
        except JobError:
            return refuse("bad_image")
        if not req["input_key"].endswith("." + extension_for(kind)):
            return refuse("extension_mismatch")
        try:
            self.c.store.create(jid, TEST_USER_ID, req["template_id"], "test-bootstrap:" + jid, req["input_key"])
        except JobError:
            return refuse("create_failed")
        log.info("test_submit created the job row", extra={"event": "test_submit_created", "job_id": jid})
        return None, True

    def _process(self, event: dict, job_id: str) -> Dict:
        t0 = self.clock()
        self._janitor()
        self._progress(event, "started")
        while True:
            res = self.c.worker.process_job(job_id)
            if isinstance(res, Skipped):
                return self._skipped(res)
            row = self.c.store.get(job_id)
            if res.state == "queued":                                          # the job core scheduled a retry
                if self.shutdown.is_set():
                    return self._result(row, retry=True)
                remaining = self.budget - (self.clock() - t0)
                if remaining >= self.c.limits.job_timeout_s + 10:
                    self._progress(event, "retrying")
                    continue
                return self._result(row, retry=True)
            if res.state == "lost":
                return self._result(row, retry=True) if row["state"] in ("queued", "processing") else self._result(row)
            return self._result(row)

    def _skipped(self, s: Skipped) -> Dict:
        if s.reason == "missing":
            return {"error": "job_not_found"}
        if s.reason in ("completed", "failed"):
            return self._result(s.row, duplicate=True)                       # duplicate delivery of a finished job: report it, do not render again
        if s.reason == "worker_busy":
            return {"error": "worker_busy"}
        return self._result(s.row, retry=True, duplicate=True)             # in_progress elsewhere / attempts exhausted: report state, no work done


# ---------------------------------------------------------------------- module-level handler used by the platform
_RUNTIME: Optional[Runtime] = None


def get_runtime() -> Runtime:
    global _RUNTIME
    if _RUNTIME is None:
        cfg = config_from_env(os.environ)
        _RUNTIME = Runtime(build_components(cfg), cfg)
    return _RUNTIME


def set_runtime(rt: Optional[Runtime]) -> None:
    global _RUNTIME
    _RUNTIME = rt


def handler(event) -> Dict:
    try:
        rt = get_runtime()
    except Exception as exc:                                                  # configuration or construction problem: generic, details only in our own log
        log.error("runtime could not be built", extra={"event": "runtime_error", "type": type(exc).__name__})
        return {"error": "internal_error"}
    return rt.handle(event)


def install_signal_handlers(rt: Runtime) -> None:
    """SIGTERM (what a platform sends before stopping a worker) and SIGINT request a clean shutdown. Only possible from the main thread."""
    def _h(signum, frame):
        log.warning("shutdown requested", extra={"event": "shutdown_signal", "signal": int(signum)})
        rt.request_shutdown()
    for name in ("SIGTERM", "SIGINT"):
        sig = getattr(signal, name, None)
        if sig is not None:
            signal.signal(sig, _h)


def start() -> None:
    """Warm up (build the runtime, which verifies the models once) and hand the handler to the RunPod SDK. Needs the `runpod` package, which must be installed in
    the worker image (it is NOT installed on the development PC)."""
    try:
        import runpod                                                          # noqa: WPS433 (deliberately lazy)
    except ImportError:
        raise RuntimeError("the 'runpod' package is not installed in this environment; install it in the worker image")
    try:
        rt = get_runtime()                                                     # cold-start work happens before the first job is accepted
    except Exception as exc:                                                   # bad configuration or missing files: one clean line (type only), no traceback
        log.error("runtime could not be built at start-up: %s code=%s" % (type(exc).__name__, getattr(exc, "code", None)),      # type and code in the message itself: the platform log view shows only the message
                  extra={"event": "startup_error", "type": type(exc).__name__, "code": getattr(exc, "code", None)})
        raise RuntimeError("start_failed")
    pre = rt.warm_up()                                                         # model hashing + GPU/ONNX facts, once, timed
    if not pre.ok:
        log.error("model preflight failed at start-up", extra={"event": "startup_model_check_failed", "problems": len(pre.problems)})
    si = rt.sysinfo()                                                          # already measured by warm_up(); shown in `health` and in the worker log
    gpus, ort = si.get("gpu"), si.get("onnxruntime")
    log.info("environment", extra={"event": "environment", "gpu": [(g["name"], g["driver"]) for g in gpus] if gpus else None,
                                   "onnxruntime": ort["version"] if ort else None, "cuda_active": bool(ort and ort["cuda_active"])})
    log.info("start-up timings", extra={"event": "startup_timings", "seconds": dict(rt.startup)})
    rt.progress_cb = getattr(getattr(runpod, "serverless", None), "progress_update", None)
    install_signal_handlers(rt)
    runpod.serverless.start({"handler": handler})


def main(argv: Optional[List[str]] = None) -> int:
    """Worker-mode entrypoint. No arguments: serve through the RunPod SDK (needs the `runpod` package, i.e. inside the worker image).
    --health: print the readiness report.  --event-file FILE: run ONE event ({"input": {...}} JSON) through the same handler and print the result; works
    without the `runpod` package and without any network, for local runs. Exit codes: 0 ok (the printed result may still describe a failed job), 2 usage/bad
    file, 3 the handler returned an error object or the models are not healthy, 4 serving could not start (for example the runpod package is missing)."""
    import argparse
    ap = argparse.ArgumentParser(prog="python -m worker.serverless")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--health", action="store_true"); g.add_argument("--event-file", metavar="FILE")
    try:
        a = ap.parse_args(argv)
    except SystemExit:
        return 2
    if not a.health and not a.event_file:
        try:
            start()
        except RuntimeError as exc:                                          # the runpod package is missing: a clear line instead of a traceback
            print(json.dumps({"error": "runpod_package_missing" if "runpod" in str(exc) else "start_failed"})); return 4
        return 0
    if a.health:
        event = {"input": {"action": "health"}}
    else:
        try:
            with open(a.event_file, "r", encoding="utf-8") as fh:
                event = json.load(fh)
        except (OSError, ValueError):
            print(json.dumps({"error": "invalid_input"})); return 2
    try:
        rt = get_runtime()
    except Exception as exc:
        log.error("runtime could not be built", extra={"event": "runtime_error", "type": type(exc).__name__})
        print(json.dumps({"error": "internal_error"})); return 3
    install_signal_handlers(rt)
    out = rt.handle(event)
    print(json.dumps(out, sort_keys=True))
    return 3 if ("error" in out or out.get("ok") is False) else 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    sys.exit(main())
