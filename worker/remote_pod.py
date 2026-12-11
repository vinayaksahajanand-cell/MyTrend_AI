"""RemotePodRunner: renders a job on an OWNER-STARTED RunPod GPU Pod while the API, the job database, the storage and the worker core stay on this computer.
NOT RUN AGAINST A POD YET (nothing here starts, stops or pays for a Pod): tested against a fake Pod agent run locally with a fake FaceFusion script.

Where it plugs in: `worker.serverless.build_components(..., runner=RemotePodRunner, models=PodReadiness, checker=RemoteVerifiedChecker)` (see `worker/local_server.py --pod`). The core still claims the
job, validates and downloads the photo(s) locally, calls `runner.run(RunSpec)`, then finalizes (AI label, metadata), stores the video and deletes the photos locally. This module replaces ONLY the render:

  1. guards      the owner's approval file (Pod id, rate, cost cap, time limits) and the session ledger; every photo must be on the ACTIVE source-image allowlist of CLAUDE.md (exact SHA-256)
  2. upload      photo(s) + template as ONE tar stream over SSH to the Pod agent (worker/pod_agent.py), SHA-256 verified on the Pod; nothing is stored outside the agent's root folder
  3. render      the SAME FaceFusion commands as the local runner (worker.runner.build_facefusion_command / build_duo_commands: Pixel Boost 512, hyperswap_1a_256, two passes for two people)
                 as argument lists, started detached on the Pod; polled; hard timeout; killed on timeout, shutdown or a lost connection
  4. check       the existing verify_swap.py (standard library + ffmpeg only) runs ON the Pod, next to the render; the PC then re-verifies the downloaded file's SHA-256 against the Pod's
  5. download    the output over SSH, SHA-256 verified before it gets its final name
  6. cleanup     the job folder on the Pod (photos, intermediate, logs, output) is removed in every case
It never stops, terminates or deletes the Pod (the owner does that in the console) and never installs or downloads anything on it. Job state, retries (at most the core's 2 attempts), error codes
and user messages are the core's own: a render that cannot start now is NOT claimed (PodReadiness fails the model preflight, the job stays queued), a transport fault is RUNNER_FAILED (retryable).
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from .checks import OutputChecker, VerifySwapChecker
from .errors import Code, JobError
from .models import ModelCheck, required_for_registry
from .runner import (DEFAULT_NO_FACE_MARKERS, MODEL_FAILURE_MARKERS, RunResult, Runner, RunnerFailure, RunnerTimeout, RunSpec, _PROC_RE, build_duo_commands,
                     build_facefusion_command)
from .templates import Template, TemplateRegistry

log = logging.getLogger("worker.remote_pod")
HERE = os.path.dirname(os.path.abspath(__file__))
AGENT_PATH = os.path.join(HERE, "pod_agent.py")
SAFE_PATH = re.compile(r"^[A-Za-z0-9_./-]{1,200}$")
POD_ID_RE = re.compile(r"^[a-z0-9]{6,32}$")
HOST_RE = re.compile(r"^[A-Za-z0-9.\-]{1,100}$")
MAX_SESSION_S = 3 * 3600
CHECK_TIMEOUT_S = 90.0
DOWNLOAD_RESERVE_S = 30.0


class PodChannelError(Exception):
    """The Pod could not be reached or answered badly (generic text only: no host, key path or output)."""


class PodSessionError(Exception):
    """No valid owner approval for a Pod session (missing, malformed, expired, over its cap). The text names the rule, never a secret."""


# ---------------------------------------------------------------------------------------------- the owner's approval
SESSION_KEYS = {"approved_pod_id", "host", "port", "key_path", "rate_per_hour", "cost_cap_usd", "deploy_epoch", "no_new_job_after_s", "hard_stop_s", "max_jobs", "remote_cleanup",
                "ff_dir", "ff_python", "models_dir", "remote_root", "verify_swap_remote", "checker_python", "note"}


@dataclass(frozen=True)
class PodSession:
    approved_pod_id: str
    host: str
    port: int
    key_path: str
    rate_per_hour: float
    cost_cap_usd: float
    deploy_epoch: float
    no_new_job_after_s: float
    hard_stop_s: float
    max_jobs: int
    ff_dir: str = "/workspace/facefusion"                         # the paths of the Pod runtime image used in the tested sessions (scripts/duo_upload.ps1), NOT the worker image's /opt paths
    ff_python: str = "/workspace/ffenv/bin/python"
    models_dir: str = "/workspace/facefusion/.assets/models"
    remote_root: str = "/workspace/mytrend_pod"
    verify_swap_remote: str = "/workspace/mytrend_pod/verify_swap.py"
    checker_python: str = "python3"


def parse_session(doc: dict) -> PodSession:
    """Strict: unknown keys, wrong types, unsafe paths, a rate or cap outside sane bounds, or a missing explicit `remote_cleanup: true` all refuse the approval."""
    if not isinstance(doc, dict) or set(doc) - SESSION_KEYS:
        raise PodSessionError("the approval file has unknown fields")
    def num(k, lo, hi):
        v = doc.get(k)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo < float(v) <= hi:
            raise PodSessionError("approval field %s is missing or out of range" % k)
        return float(v)
    pid = doc.get("approved_pod_id")
    if not isinstance(pid, str) or not POD_ID_RE.fullmatch(pid):
        raise PodSessionError("approved_pod_id is missing or malformed")
    host = doc.get("host")
    if not isinstance(host, str) or not HOST_RE.fullmatch(host):
        raise PodSessionError("host is missing or malformed")
    port = doc.get("port")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise PodSessionError("port is missing or malformed")
    if doc.get("remote_cleanup") is not True:
        raise PodSessionError("remote_cleanup must be true (the photos on the Pod are deleted after every job)")
    key = doc.get("key_path", "")
    if not isinstance(key, str) or (key and not os.path.isfile(key)):
        raise PodSessionError("key_path does not exist")
    rate, cap = num("rate_per_hour", 0, 5.0), num("cost_cap_usd", 0, 5.0)
    nna, hard = num("no_new_job_after_s", 0, MAX_SESSION_S), num("hard_stop_s", 0, MAX_SESSION_S)
    if nna > hard:
        raise PodSessionError("no_new_job_after_s must not exceed hard_stop_s")
    mj = doc.get("max_jobs")
    if isinstance(mj, bool) or not isinstance(mj, int) or not 1 <= mj <= 50:
        raise PodSessionError("max_jobs must be 1 to 50")
    kw = {}
    for k in ("ff_dir", "ff_python", "models_dir", "remote_root", "verify_swap_remote", "checker_python"):
        if k in doc:
            if not isinstance(doc[k], str) or not SAFE_PATH.fullmatch(doc[k]) or ".." in doc[k]:
                raise PodSessionError("approval field %s is not a safe path" % k)
            kw[k] = doc[k]
    return PodSession(pid, host, port, key, rate, cap, num("deploy_epoch", 1e9, 1e11), nna, hard, mj, **kw)


def load_session(path: str) -> PodSession:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return parse_session(json.load(fh))
    except OSError:
        raise PodSessionError("no approval file: the Pod is not approved")
    except ValueError:
        raise PodSessionError("the approval file is not valid JSON")


class SessionGuard:
    """Cost and time limits of the approved session, checked before a job is claimed AND before it is sent. Estimates only (elapsed time x the approved rate): the bill comes from RunPod."""

    def __init__(self, ledger_path: Optional[str] = None, clock: Callable[[], float] = time.time) -> None:
        self.ledger_path, self.clock, self.jobs_started = ledger_path, clock, 0
        self._lock = threading.Lock()

    def elapsed(self, s: PodSession) -> float:
        return self.clock() - s.deploy_epoch

    def estimate(self, s: PodSession, extra_s: float = 0.0) -> float:
        return max(0.0, self.elapsed(s) + extra_s) / 3600.0 * s.rate_per_hour

    def allows_new_job(self, s: PodSession, expected_job_s: float = 120.0) -> Tuple[bool, str]:
        e = self.elapsed(s)
        if e < -300:
            return False, "the Pod's deploy time is in the future"
        if e >= s.no_new_job_after_s:
            return False, "no new job after %d s of Pod time" % s.no_new_job_after_s
        if e + expected_job_s >= s.hard_stop_s:
            return False, "not enough time before the hard stop"
        if self.estimate(s, expected_job_s) > s.cost_cap_usd:
            return False, "the estimated cost would pass the cap"
        if self.jobs_started >= s.max_jobs:
            return False, "the approved number of jobs is used"
        return True, "ok"

    def record(self, event: str, job_id: str, s: PodSession, **extra) -> None:
        if not self.ledger_path:
            return
        doc = dict(ts=round(self.clock(), 1), event=event, job_id=job_id, pod_elapsed_s=round(self.elapsed(s), 1), est_cost_usd=round(self.estimate(s), 4), **extra)
        with self._lock:
            try:
                os.makedirs(os.path.dirname(os.path.abspath(self.ledger_path)), exist_ok=True)
                with open(self.ledger_path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(doc, sort_keys=True) + "\n")
            except OSError:
                log.warning("pod ledger write failed", extra={"event": "pod_ledger_error"})


# ---------------------------------------------------------------------------------------------- the photo gate
def allowlist_gate(claude_md: str, consent_module: Optional[str] = None) -> Callable[[str], bool]:
    """sha256 -> True only when CLAUDE.md's source-image allowlist is ACTIVE and lists exactly this hash with the 18+ confirmation. Read on EVERY call, so an EXPIRED status closes it at once.
    Uses scripts/consent_validate.py (the same parser as the upload gate); if that file or CLAUDE.md is missing the gate refuses everything."""
    import importlib.util
    path = consent_module or os.path.join(os.path.dirname(HERE), "scripts", "consent_validate.py")

    def gate(sha: str) -> bool:
        try:
            spec = importlib.util.spec_from_file_location("consent_validate_for_pod", path)
            mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
            entries, _why = mod.source_allowlist_state(claude_md)
        except Exception:
            return False
        return any(e["sha"] == sha and e["adult"] == "confirmed" for e in entries)
    return gate


# ---------------------------------------------------------------------------------------------- the channel to the Pod agent
class PodChannel(ABC):
    @abstractmethod
    def install_agent(self, files: Dict[str, bytes]) -> None: ...                       # agent + verify_swap.py into the agent's root; hash-verified
    @abstractmethod
    def agent(self, verb: str, args: Sequence[str] = (), stdin: Optional[bytes] = None, timeout: float = 60.0) -> dict: ...
    @abstractmethod
    def fetch(self, remote_path: str, local_path: str, timeout: float) -> None: ...      # streams one file into local_path (no verification: the caller hashes)


def ssh_argv(session: PodSession, remote_cmd: str, ssh: Sequence[str] = ("ssh",)) -> List[str]:
    """Same options as scripts/pod_transfer.py ssh_argv (tested there; a parity test keeps them equal)."""
    a = list(ssh) + ["-p", str(session.port)]
    if session.key_path:
        a += ["-i", session.key_path]
    a += ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new", "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=3", "-o", "ConnectTimeout=20", "root@" + session.host, remote_cmd]
    return a


def _last_json(raw: bytes) -> dict:
    for line in reversed(raw.decode("utf-8", "replace").strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                break
    raise PodChannelError("the Pod agent gave no answer")


class SshChannel(PodChannel):
    def __init__(self, session: PodSession, ssh: Sequence[str] = ("ssh",), run: Callable = subprocess.run) -> None:
        self.s, self.ssh, self._run = session, tuple(ssh), run

    def _agent_cmd(self, verb: str, args: Sequence[str]) -> str:
        r = self.s.remote_root
        return "python3 %s/pod_agent.py %s --root %s %s" % (r, verb, r, " ".join(shlex.quote(x) for x in args))

    def install_agent(self, files: Dict[str, bytes]) -> None:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            for name, data in files.items():
                ti = tarfile.TarInfo(name); ti.size = len(data); ti.mode = 0o600; tf.addfile(ti, io.BytesIO(data))
        try:
            r = self._run(ssh_argv(self.s, "mkdir -p %s && tar -xf - -C %s" % (self.s.remote_root, self.s.remote_root), self.ssh), input=buf.getvalue(), capture_output=True, timeout=90)
        except (subprocess.TimeoutExpired, OSError):
            raise PodChannelError("agent upload failed")
        if r.returncode != 0:
            raise PodChannelError("agent upload failed")
        v = self.agent("version", timeout=30)
        if v.get("sha256") != hashlib.sha256(files["pod_agent.py"]).hexdigest():
            raise PodChannelError("the uploaded agent does not match")
        if "verify_swap.py" in files:
            h = self.agent("hash", ["--file", "verify_swap.py"], timeout=30)
            if h.get("sha256") != hashlib.sha256(files["verify_swap.py"]).hexdigest():
                raise PodChannelError("the uploaded checker does not match")

    def agent(self, verb: str, args: Sequence[str] = (), stdin: Optional[bytes] = None, timeout: float = 60.0) -> dict:
        try:
            r = self._run(ssh_argv(self.s, self._agent_cmd(verb, args), self.ssh), input=stdin, capture_output=True, timeout=timeout)
        except (subprocess.TimeoutExpired, OSError):
            raise PodChannelError("the Pod did not answer in time")
        return _last_json(r.stdout)

    def fetch(self, remote_path: str, local_path: str, timeout: float) -> None:
        if not SAFE_PATH.fullmatch(remote_path):
            raise PodChannelError("unsafe remote path")
        try:
            with open(local_path, "wb") as fh:
                r = self._run(ssh_argv(self.s, "cat %s" % shlex.quote(remote_path), self.ssh), stdout=fh, stderr=subprocess.DEVNULL, timeout=timeout)
        except (subprocess.TimeoutExpired, OSError):
            raise PodChannelError("download failed")
        if r.returncode != 0:
            raise PodChannelError("download failed")


# ---------------------------------------------------------------------------------------------- readiness (nothing is claimed unless the Pod is ready)
class PodReadiness:
    """Used as the worker's `models` hook: Worker._preflight() calls check() BEFORE claiming a job, so while there is no valid approval, no reachable approved Pod, or the session's limits are used up,
    jobs simply stay queued (the handler answers worker_unhealthy and nothing is consumed). A good answer is cached for `ttl_s` seconds."""

    def __init__(self, session_loader: Callable[[], PodSession], channel_factory: Callable[[PodSession], PodChannel], guard: SessionGuard, registry: TemplateRegistry,
                 agent_files: Optional[Callable[[], Dict[str, bytes]]] = None, ttl_s: float = 20.0, clock: Callable[[], float] = time.monotonic, allow_no_gpu: bool = False,
                 manifest: Optional[Dict[str, Tuple[str, str]]] = None) -> None:
        self.load, self.make_channel, self.guard, self.registry = session_loader, channel_factory, guard, registry
        self.agent_files, self.ttl_s, self.clock, self.allow_no_gpu = agent_files or default_agent_files, ttl_s, clock, allow_no_gpu
        self.manifest = dict(manifest or {})                    # name -> (sha256, crc32) from the verified manifests (worker.models.parse_manifest); None = names only, no CRC comparison
        self._ok_until = 0.0; self._installed_for: Optional[Tuple] = None; self.last_problems: List[str] = []

    def check(self) -> ModelCheck:
        try:
            s = self.load()
        except PodSessionError as exc:
            return self._bad(str(exc))
        ok, why = self.guard.allows_new_job(s)
        if not ok:
            return self._bad("pod session: " + why)
        if self.clock() < self._ok_until:
            return ModelCheck(True, [], 0, 0)
        try:
            ch = self.make_channel(s)
            ident = (s.host, s.port, s.approved_pod_id)
            if self._installed_for != ident:
                ch.install_agent(self.agent_files())
                self._installed_for = ident
            names = required_for_registry(self.registry)
            models = ",".join("%s:%s" % (n, self.manifest[n][1]) if n in self.manifest else n for n in names)       # the Pod checks <name>.onnx and <name>.hash (and the CRC text when known)
            args = ["--pod-id", s.approved_pod_id, "--ff-dir", s.ff_dir, "--ff-python", s.ff_python, "--models-dir", s.models_dir, "--models", models]
            if self.allow_no_gpu:
                args.append("--allow-no-gpu")
            r = ch.agent("preflight", args, timeout=60)
        except PodChannelError as exc:
            self._installed_for = None
            return self._bad(str(exc))
        if not r.get("ok"):
            return self._bad("; ".join(str(p) for p in r.get("problems", ["pod not ready"]))[:300])
        self._ok_until = self.clock() + self.ttl_s; self.last_problems = []
        return ModelCheck(True, [], len(names), 0)

    def _bad(self, why: str) -> ModelCheck:
        self._ok_until = 0.0; self.last_problems = [why]
        return ModelCheck(False, [why], 0, 0)


def default_agent_files() -> Dict[str, bytes]:
    files = {}
    with open(AGENT_PATH, "rb") as fh:
        files["pod_agent.py"] = fh.read()
    vs = os.path.join(os.path.dirname(HERE), "scripts", "verify_swap.py")
    if os.path.isfile(vs):
        with open(vs, "rb") as fh:
            files["verify_swap.py"] = fh.read()
    return files


# ---------------------------------------------------------------------------------------------- the runner
def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_path(p: str) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def classify_pass_failure(rc, tail: str, no_face_code: Code, markers: Sequence[str] = DEFAULT_NO_FACE_MARKERS) -> RunnerFailure:
    """The SAME classification as FaceFusionRunner._one_pass (a parity test keeps them equal): model-validation text -> MODEL_INVALID; no-face marker -> NO_FACE / NO_FACE_2; exit code 2 -> INTERNAL."""
    low = (tail or "").lower()
    if any(m in low for m in MODEL_FAILURE_MARKERS):
        return RunnerFailure(Code.MODEL_INVALID, "FaceFusion rejected a model file: " + tail[-300:])
    if any(m.lower() in low for m in markers):
        return RunnerFailure(no_face_code, tail[-300:])
    if rc == 2:
        return RunnerFailure(Code.INTERNAL, "FaceFusion argument or pre-check failure (exit 2): " + tail[-300:])
    return RunnerFailure(Code.RUNNER_FAILED, "exit code %s: %s" % (rc, tail[-300:]))


class _Aborted(Exception):
    """Raised inside a job thread that the supervising watchdog has already failed: the thread ends without recording or publishing anything."""


class _JobCtl:
    """Per-job state shared by the job thread and its supervisor. One object per run, so a late thread of an old job can never act on a newer job."""

    def __init__(self, now: float) -> None:
        self.abort = threading.Event(); self.step = ("prepare", now)
        self.s: Optional[PodSession] = None; self.ch: Optional[PodChannel] = None
        self.part: Optional[str] = None; self.started = False; self.finished = False
        self.cleanup_lock = threading.Lock(); self.cleaned = False


class RemotePodRunner(Runner):
    def __init__(self, session_loader: Callable[[], PodSession], channel_factory: Callable[[PodSession], PodChannel], guard: SessionGuard, registry: TemplateRegistry,
                 photo_gate: Callable[[str], bool], poll_s: float = 2.0, transfer_attempts: int = 3, max_poll_errors: int = 5, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.load, self.make_channel, self.guard, self.registry, self.photo_gate = session_loader, channel_factory, guard, registry, photo_gate
        self.poll_s, self.transfer_attempts, self.max_poll_errors, self.clock, self.sleep = poll_s, transfer_attempts, max_poll_errors, clock, sleep
        self.check_timeout_s, self.download_reserve_s, self.margin_s = CHECK_TIMEOUT_S, DOWNLOAD_RESERVE_S, 15.0       # time kept back for the Pod-side check, the download and slack (tests shrink them)
        self.verified: Dict[str, str] = {}                 # job id -> output SHA-256 the Pod verified (read by RemoteVerifiedChecker)
        self.cleanup_failures = 0
        self.stall_s = 60.0                                # a stage with no progress for this long is written to the ledger with the stack of the stuck thread (diagnosis only, the job keeps running)
        # Stage limits (seconds) after which a genuinely stuck job is FAILED. Only stages that are short by nature are limited; the render wait and the download have no fixed stage limit (a real
        # render may take minutes): they are bounded by the job's own deadline plus `stage_grace_s`. Every stage is also bounded by that deadline.
        self.stage_limits_s = {"prepare": 60.0, "job_start": 60.0, "upload": 240.0, "agent_start": 90.0, "cleanup": 150.0}
        self.stage_grace_s = 30.0; self.watch_poll_s = 1.0

    # -- planning (pure: used by the parity tests) --------------------------------------------------------------
    def plan(self, spec: RunSpec, s: PodSession, tpl_name: str, src_names: Sequence[str], render_timeout_s: float, frames: Optional[int]) -> dict:
        jd = "%s/jobs/%s" % (s.remote_root, spec.job_id)
        rspec = RunSpec(spec.job_id, "%s/in/%s" % (jd, src_names[0]), "%s/in/%s" % (jd, tpl_name), "%s/out/final.mp4" % jd, spec.mask, render_timeout_s, "%s/tmp" % jd,
                        "%s/in/%s" % (jd, src_names[1]) if len(src_names) == 2 else None, spec.slots if len(src_names) == 2 else None, spec.enhancer, spec.mask_blur, spec.mask_padding, spec.detector_score)
        if len(src_names) == 2:
            cmds = build_duo_commands(rspec, s.ff_python, "%s/out/pass1.mp4" % jd)
            passes = [{"argv": cmds[0], "out": "out/pass1.mp4"}, {"argv": cmds[1], "out": "out/final.mp4"}]
        else:
            passes = [{"argv": build_facefusion_command(rspec, s.ff_python), "out": "out/final.mp4"}]
        check = VerifySwapChecker(s.verify_swap_remote, s.checker_python, fast=True).command(rspec.template_path, rspec.output_path, spec.job_id, None, frames)
        return {"cwd": s.ff_dir, "passes": passes, "timeout_s": render_timeout_s, "check": {"argv": check, "timeout_s": self.check_timeout_s}, "output": "out/final.mp4"}

    def _frames_for(self, template_path: str) -> Optional[int]:
        for t in self.registry.active_templates():
            if os.path.abspath(self.registry.path(t)) == os.path.abspath(template_path):
                return t.frames
        return None

    # -- progress marks, stall diagnosis and stage timeouts -------------------------------------------------------
    def _mark(self, name: str, spec: RunSpec, s: PodSession, ctl: "_JobCtl") -> None:
        if ctl.abort.is_set():
            raise _Aborted()                                  # a job that was failed by the watchdog never does another step (no further upload, render or result)
        ctl.step = (name, self.clock())
        self.guard.record("step", spec.job_id, s, step=name)

    @staticmethod
    def _stack_of(tid: Optional[int]) -> List[str]:
        import traceback
        frame = sys._current_frames().get(tid) if tid is not None else None
        return [("%s:%d %s" % (os.path.basename(f.filename), f.lineno, f.name)) for f in (traceback.extract_stack(frame) if frame else [])][-6:]

    def _overdue(self, ctl: "_JobCtl", deadline: float) -> Optional[str]:
        """The reason to fail the job now, or None. Stage-specific; the render wait and the download are only bounded by the job deadline."""
        name, since = ctl.step; now = self.clock()
        if now > deadline + self.stage_grace_s:
            return "the job exceeded its time (stage %s)" % name
        lim = self.stage_limits_s.get(name)
        if lim is not None and now - since > lim:
            return "stage %s made no progress for %.0f s" % (name, now - since)
        return None

    def _fail_stuck(self, spec: RunSpec, ctl: "_JobCtl", why: str, th: threading.Thread) -> None:
        """Called by the supervising thread when the job thread is stuck: stop it from doing anything more, free the Pod, remove the partial output, record the failure."""
        ctl.abort.set()
        name, since = ctl.step
        s, ch = ctl.s, ctl.ch
        extra = dict(step=name, seconds=round(self.clock() - since, 1), stack=self._stack_of(th.ident))
        if s is not None:
            self.guard.record("stage_timeout", spec.job_id, s, **extra)
        log.error("pod job stage timed out", extra={"event": "pod_stage_timeout", "job_id": spec.job_id})
        if ch is not None and s is not None:
            self._cleanup_once(ctl, spec.job_id)
            self.guard.record("job_failed", spec.job_id, s, kind="stage_timeout", step=name)
        if ctl.part:
            try:
                os.remove(ctl.part)
            except OSError:
                pass

    def _late_cleanup(self, ch: PodChannel, job_id: str, s: PodSession, ctl: "_JobCtl") -> None:
        try:
            self._stop_and_clean(ch, job_id, s, ctl.started and not ctl.finished)
        except Exception:                                     # best effort: never raised from an already failed job
            log.error("late pod cleanup failed", extra={"event": "pod_late_cleanup_failed", "job_id": job_id})

    def _cleanup_once(self, ctl: "_JobCtl", job_id: str) -> None:
        with ctl.cleanup_lock:
            if ctl.cleaned or ctl.ch is None or ctl.s is None:
                return
            ctl.cleaned = True
        self._stop_and_clean(ctl.ch, job_id, ctl.s, ctl.started and not ctl.finished)

    # -- the render ----------------------------------------------------------------------------------------------
    def run(self, spec: RunSpec) -> RunResult:
        """Runs the job in its own thread and supervises it. A stuck stage is failed (see stage_limits_s): the job thread is told to stop, the render on the Pod is killed, the job folder
        is cleaned and the failure is raised to the caller, so the job leaves `processing`. A legitimate long render is never cut at a stage limit (it is bounded by the job deadline)."""
        ctl = _JobCtl(self.clock()); box: Dict[str, object] = {}; done = threading.Event()
        t0 = self.clock(); deadline = t0 + spec.timeout_s

        def body() -> None:
            try:
                box["r"] = self._run_job(spec, ctl)
            except BaseException as exc:                      # handed to the caller below
                box["e"] = exc
            finally:
                done.set()
        th = threading.Thread(target=body, name="pod-job", daemon=True); th.start()
        reported = None
        while not done.wait(max(0.02, min(self.watch_poll_s, self.stall_s / 4.0))):
            name, since = ctl.step
            if ctl.s is not None and self.clock() - since >= self.stall_s and reported != (name, since):
                reported = (name, since)                      # diagnosis only
                log.error("pod job step stalled", extra={"event": "pod_step_stalled", "job_id": spec.job_id})
                self.guard.record("stalled", spec.job_id, ctl.s, step=name, seconds=round(self.clock() - since, 1), stack=self._stack_of(th.ident))
            why = self._overdue(ctl, deadline)
            if why:
                self._fail_stuck(spec, ctl, why, th)
                if self.clock() > deadline + self.stage_grace_s:
                    raise RunnerTimeout(why)
                raise RunnerFailure(Code.RUNNER_FAILED, "pod job stuck: " + why)
        if "e" in box:
            e = box["e"]
            if isinstance(e, _Aborted):                       # only after the supervisor already failed the job
                raise RunnerFailure(Code.RUNNER_FAILED, "pod job stopped by the watchdog")
            raise e                                           # type: ignore[misc]
        return box["r"]                                       # type: ignore[return-value]

    def _run_job(self, spec: RunSpec, ctl: "_JobCtl") -> RunResult:
        duo = spec.source_path_2 is not None
        srcs = [spec.source_path] + ([spec.source_path_2] if duo else [])
        for p in srcs + [spec.template_path]:
            if not os.path.isfile(p):
                raise RunnerFailure(Code.INPUT_MISSING, "missing input file")
        if os.path.exists(spec.output_path):
            raise RunnerFailure(Code.INTERNAL, "output path already exists")
        t0 = self.clock(); deadline = t0 + spec.timeout_s
        try:
            s = self.load()
        except PodSessionError as exc:
            raise RunnerFailure(Code.WORKER_LOST, "pod session closed: %s" % exc)             # retryable: the job is requeued
        ok, why = self.guard.allows_new_job(s, expected_job_s=min(spec.timeout_s, 180.0))
        if not ok:
            raise RunnerFailure(Code.WORKER_LOST, "pod session limit: " + why)
        hashes = [sha256_path(p) for p in srcs]
        for h in hashes:
            if not self.photo_gate(h):                                                         # fail closed: a photo that is not on the ACTIVE allowlist never leaves this computer
                raise RunnerFailure(Code.INTERNAL, "photo is not on the active source-image allowlist")
        names = ["source.jpg" if os.path.splitext(srcs[0])[1].lower() != ".png" else "source.png"] + (["source2.jpg" if os.path.splitext(srcs[1])[1].lower() != ".png" else "source2.png"] if duo else [])
        tpl_name = re.sub(r"[^A-Za-z0-9_.-]", "_", os.path.basename(spec.template_path))
        render_timeout = deadline - self.clock() - self.check_timeout_s - self.download_reserve_s - self.margin_s
        if render_timeout < min(20.0, self.margin_s + 1):
            raise RunnerTimeout("not enough time left to render on the Pod")
        plan = self.plan(spec, s, tpl_name, names, render_timeout, self._frames_for(spec.template_path))
        ch = self.make_channel(s)
        ctl.s, ctl.ch = s, ch
        started = False; finished = False
        self.guard.jobs_started += 1
        self.guard.record("job_start", spec.job_id, s, duo=duo)
        part = spec.output_path + ".part"; ctl.part = part
        ctl.step = ("job_start", self.clock())
        try:
            self._mark("upload", spec, s, ctl)
            self._upload(ch, spec, dict(zip(names, srcs), **{tpl_name: spec.template_path}), dict(zip(names, hashes), **{tpl_name: sha256_path(spec.template_path)}), ctl)
            self._mark("agent_start", spec, s, ctl)
            st = ch.agent("start", ["--job-id", spec.job_id], stdin=json.dumps(plan).encode(), timeout=60)
            if not st.get("started"):
                raise RunnerFailure(Code.INTERNAL, "the Pod agent refused the job: %s" % str(st.get("error"))[:100])
            started = True; ctl.started = True
            self._mark("render_wait", spec, s, ctl)
            state = self._wait(ch, spec, deadline - self.download_reserve_s, ctl)
            finished = True; ctl.finished = True
            self._raise_for_failure(state, duo)
            sha = state.get("output_sha256")
            self._mark("download", spec, s, ctl)
            self._download(ch, "%s/jobs/%s/out/final.mp4" % (s.remote_root, spec.job_id), part, sha, max(10.0, deadline - self.clock()))
            if ctl.abort.is_set():
                raise _Aborted()                              # the watchdog already failed this job: no result may appear after that
            os.replace(part, spec.output_path)
            self.verified[spec.job_id] = sha
            tails = [p.get("tail", "") for p in state.get("passes", [])]
            secs = [float(m[-1]) for m in (_PROC_RE.findall(t) for t in tails) if m]
            if ctl.abort.is_set():
                raise _Aborted()
            self.guard.record("job_done", spec.job_id, s, processing_seconds=round(sum(secs), 2))
            return RunResult(processing_seconds=sum(secs) if secs else None, log_tail=(tails[-1] if tails else "")[-500:], gpu_mem_peak_mib=state.get("gpu_mem_peak_mib"), gpu_util_peak_pct=state.get("gpu_util_peak_pct"))
        except _Aborted:
            self._late_cleanup(ch, spec.job_id, s, ctl)       # a call that returned after the supervisor gave up may have left files on the Pod: remove them again
            raise
        except (RunnerFailure, RunnerTimeout) as exc:
            if not ctl.abort.is_set():
                self.guard.record("job_failed", spec.job_id, s, kind=type(exc).__name__, code=getattr(getattr(exc, "code", None), "value", None))
            raise
        except PodChannelError as exc:
            if not ctl.abort.is_set():
                self.guard.record("job_failed", spec.job_id, s, kind="transport")
            raise RunnerFailure(Code.RUNNER_FAILED, "pod transport: %s" % exc)
        finally:
            if not ctl.abort.is_set():                        # after an abort the supervisor does the cleanup (once) and removes the partial file
                try:
                    os.remove(part)
                except OSError:
                    pass
                ctl.step = ("cleanup", self.clock())
                self.guard.record("step", spec.job_id, s, step="cleanup")
                self._cleanup_once(ctl, spec.job_id)

    def _upload(self, ch: PodChannel, spec: RunSpec, files: Dict[str, str], hashes: Dict[str, str], ctl: Optional["_JobCtl"] = None) -> None:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            for name, path in files.items():
                tf.add(path, arcname=name, recursive=False)
        data = buf.getvalue()
        last = "upload failed"
        for attempt in range(self.transfer_attempts):
            if self.cancel is not None and self.cancel.is_set():
                raise RunnerFailure(Code.WORKER_LOST, "worker shutting down")
            if ctl is not None and ctl.abort.is_set():
                raise _Aborted()
            try:
                r = ch.agent("receive", ["--job-id", spec.job_id, "--expect", json.dumps(hashes, sort_keys=True)], stdin=data, timeout=180)
                if ctl is not None and ctl.abort.is_set():
                    raise _Aborted()                          # the call returned late, after the watchdog failed the job
                if r.get("ok"):
                    return
                last = "pod rejected the upload: %s" % str(r.get("problems") or r.get("missing"))[:100]
            except PodChannelError as exc:
                last = str(exc)
            self.sleep(min(2.0 * (attempt + 1), 6.0))
        raise PodChannelError(last)

    def _wait(self, ch: PodChannel, spec: RunSpec, until: float, ctl: Optional["_JobCtl"] = None) -> dict:
        errors = 0
        while True:
            if self.cancel is not None and self.cancel.is_set():
                raise RunnerFailure(Code.WORKER_LOST, "worker shutting down, render stopped")
            if ctl is not None and ctl.abort.is_set():
                raise _Aborted()
            if self.clock() >= until:
                raise RunnerTimeout("render exceeded its time on the Pod")
            try:
                st = ch.agent("status", ["--job-id", spec.job_id], timeout=30); errors = 0
            except PodChannelError:
                errors += 1
                if errors >= self.max_poll_errors:
                    raise PodChannelError("lost contact with the Pod")
                self.sleep(self.poll_s); continue
            if st.get("done"):
                return st
            self.sleep(self.poll_s)

    @staticmethod
    def _raise_for_failure(st: dict, duo: bool) -> None:
        if st.get("ok"):
            return
        if st.get("internal_error"):
            raise RunnerFailure(Code.RUNNER_FAILED, "pod agent error: %s" % st["internal_error"])
        passes = st.get("passes", [])
        for n, p in enumerate(passes):
            if p.get("timed_out"):
                raise RunnerTimeout("render exceeded its time on the Pod")
            if p.get("rc") != 0:
                raise classify_pass_failure(p.get("rc"), p.get("tail", ""), Code.NO_FACE_2 if n == 1 else Code.NO_FACE)
            if not p.get("out_ok"):
                raise RunnerFailure(Code.OUTPUT_INVALID, "no output file on the Pod")
        if st.get("check") is not None:
            raise RunnerFailure(Code.OUTPUT_INVALID, "verify_swap on the Pod: exit %s: %s" % (st["check"].get("rc"), st["check"].get("tail", "")[-300:]))
        raise RunnerFailure(Code.RUNNER_FAILED, "the render did not finish")

    def _download(self, ch: PodChannel, remote_path: str, local_part: str, sha: Optional[str], timeout: float) -> None:
        if not sha:
            raise RunnerFailure(Code.OUTPUT_INVALID, "the Pod gave no output hash")
        end = self.clock() + timeout
        for attempt in range(self.transfer_attempts):
            try:
                ch.fetch(remote_path, local_part, max(5.0, end - self.clock()))
                if os.path.isfile(local_part) and sha256_path(local_part) == sha:
                    return
            except PodChannelError:
                pass
            if self.clock() >= end:
                break
            self.sleep(1.0)
        raise PodChannelError("output download not verified")

    def _stop_and_clean(self, ch: PodChannel, job_id: str, s: PodSession, kill: bool) -> None:
        """Always: kill a render that is still running (it would keep the GPU busy and billed), then delete the job folder on the Pod. Failures are logged and counted, never raised."""
        try:
            if kill:
                k = ch.agent("kill", ["--job-id", job_id], timeout=40)
                if not k.get("killed"):
                    log.error("remote render could not be killed", extra={"event": "pod_kill_failed", "job_id": job_id})
                    self.guard.record("kill_failed", job_id, s)
        except PodChannelError:
            log.error("remote kill failed", extra={"event": "pod_kill_failed", "job_id": job_id}); self.guard.record("kill_failed", job_id, s)
        for _ in range(2):
            try:
                c = ch.agent("cleanup", ["--job-id", job_id], timeout=40)
                if not c.get("exists"):
                    return
            except PodChannelError:
                pass
        self.cleanup_failures += 1
        log.error("remote cleanup failed", extra={"event": "pod_cleanup_failed", "job_id": job_id}); self.guard.record("cleanup_failed", job_id, s)


class RemoteVerifiedChecker(OutputChecker):
    """The output check already ran ON the Pod (verify_swap.py is standard library + ffmpeg, so it could also run here; it runs on the Pod to keep it next to the render). Here the PC only proves that the file it is about to publish is byte-identical to the one the Pod verified."""

    def __init__(self, runner: RemotePodRunner) -> None:
        self.runner = runner

    def check(self, template: Template, template_path: str, output_path: str, job_id: str) -> None:
        want = self.runner.verified.pop(job_id, None)
        if want is None or not os.path.isfile(output_path) or sha256_path(output_path) != want:
            raise JobError(Code.OUTPUT_INVALID, "the output is not the file the Pod verified")
