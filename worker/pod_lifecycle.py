"""Automatic GPU lifecycle around the EXISTING SSH RemotePodRunner (worker/remote_pod.py). Nothing here replaces the runner, pod_agent.py, SessionGuard or the job core; it only decides WHEN the one approved
Pod is running, and hands the runner the Pod's current address and a bounded session.

  jobs queued ──► LifecycleManager.tick() ──► (STOPPED) start the SAME approved Pod via PodControl ──► STARTING ──► INITIALIZING (volume check, models link, SHA-256 of every required model on the Pod, the
  runner's own readiness check) ──► READY. The worker's `models` hook is `LifecycleReadiness`: while the Pod is not READY the check fails, so the job stays QUEUED and no attempt is consumed (existing behaviour).
  The runner is wrapped by `LifecycleRunner` only to count active jobs. After `idle_grace_s` (default 600) with no queued job, no processing job and no active runner call, the Pod is STOPPED (never terminated).

Safety (all tested against the fake RunPod):
  * one Pod only (the id in the policy), no create/terminate/delete exists in PodControl; a Pod that is not that id or not an A40 is refused;
  * `auto_start_enabled` needs `budget_confirmed_by_owner: true` (the owner's explicit written confirmation of the standing budget), otherwise the policy file is refused. Adopting a Pod the owner already started is allowed;
  * start only after the price (costPerHr) is read and is <= rate ceiling, the daily cap still has room, the daily start count and the restart gap allow it; startup failures use bounded backoff and stop after
    `max_start_attempts` consecutive failures in state ERROR until `reset()` (no restart loop); an authentication failure never issues a start;
  * single flight: STARTING is set under a lock BEFORE the start call, so concurrent ticks or jobs cannot start the Pod twice;
  * stop only when idle (queue, DB 'processing', active runner calls all zero) and the state flips to STOPPING under the same lock that `begin_job` uses, so a job cannot race a stop: a job queued after the
    decision just waits until the Pod is STOPPED and is then started again;
  * a stop is verified (status EXITED) and re-sent a bounded number of times; if it cannot be confirmed the manager says so loudly (needs_attention) and gives manual instructions;
  * the session handed to SessionGuard has hard stop = min(session cap, what is left of the daily cap) / rate: the runner refuses new jobs and kills renders beyond it. ESTIMATES ONLY: RunPod bills.
NOT RUN AGAINST REAL RUNPOD (the API key answered 401; nothing here contacts RunPod unless the owner starts the worker with a policy file)."""
from __future__ import annotations

import json
import logging
import os
import re
import shlex
import subprocess
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from .models import ModelCheck
from .pod_control import PodCapacityError, PodControl, PodControlAuthError, PodControlError, PodInfo
from .remote_pod import PodSession, PodSessionError, SessionGuard, ssh_argv
from .runner import Runner, RunnerFailure, RunResult, RunSpec
from .errors import Code

log = logging.getLogger("worker.pod_lifecycle")

SAFE_PATH = re.compile(r"^/[A-Za-z0-9_./-]{1,150}$")
POD_ID_RE = re.compile(r"^[a-z0-9]{6,32}$")
MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9_.]{1,60}$")
HOURLY_CEILING_MAX = 1.0
# RunPod public VOLUME DISK prices (second-hand, $/GB/month while running / stopped). There is deliberately NO Network Volume price here: that rate is owner-configured in the policy
# (network_volume_rate_per_gb_month) because it is not a verified billing fact.
STORAGE_PRICES = {"volume_disk_running": 0.10, "volume_disk_stopped": 0.20}
NETWORK_VOLUME_ID_RE = re.compile(r"^[A-Za-z0-9]{6,40}$")


class State(str, Enum):
    STOPPED = "STOPPED"; STARTING = "STARTING"; INITIALIZING = "INITIALIZING"; READY = "READY"; BUSY = "BUSY"; IDLE = "IDLE"; STOPPING = "STOPPING"; ERROR = "ERROR"


USABLE = (State.READY, State.BUSY, State.IDLE)
# What a user may be told while a job waits (the existing API job `message` is written by the job core and is NOT changed here; the manager publishes the same wording in its status file).
USER_MESSAGE = {State.STOPPED: "Waiting for GPU", State.STARTING: "Starting GPU", State.INITIALIZING: "Preparing worker", State.READY: "Processing video", State.BUSY: "Processing video",
                State.IDLE: "Processing video", State.STOPPING: "Waiting for GPU", State.ERROR: "Waiting for GPU"}


class PolicyError(ValueError):
    pass


@dataclass(frozen=True)
class LifecyclePolicy:
    approved_pod_id: str
    key_path: str
    rate_ceiling_per_hour: float = 0.60
    session_cap_usd: float = 0.60
    daily_cap_usd: float = 1.20
    idle_grace_s: float = 600.0
    max_active_pods: int = 1
    auto_start_enabled: bool = False
    auto_stop_enabled: bool = False
    budget_confirmed_by_owner: bool = False
    budget_confirmed_on: Optional[str] = None
    expected_gpu: str = "NVIDIA A40"                          # EXACT (case-insensitive) match with the Pod record's GPU name or id; never a substring
    expected_datacenter: Optional[str] = None                # e.g. CA-MTL-1; when set the Pod record must show exactly it
    expected_cloud: Optional[str] = None                     # SECURE or COMMUNITY
    expected_image_digest: Optional[str] = None              # sha256:<64 hex> of the approved image
    expected_image: Optional[str] = None                     # optional exact repository path and tag (no @sha256 part)
    strict_identity: bool = True                             # with auto_start_enabled the owner must configure datacenter, cloud, image digest and network volume
    models_dir: str = "/workspace/mytrend_models"
    volume_mount_path: str = "/workspace"
    ff_dir: str = "/workspace/facefusion"                    # the same Pod-image paths the approval file defaults to (worker/remote_pod.py PodSession)
    ff_python: str = "/workspace/ffenv/bin/python"
    remote_root: str = "/workspace/mytrend_pod"
    verify_swap_remote: str = "/workspace/mytrend_pod/verify_swap.py"
    checker_python: str = "python3"
    min_free_gb: float = 2.0
    network_volume_id: Optional[str] = None                  # when set: the Pod must have EXACTLY this one Network Volume mounted at volume_mount_path, or it is not started / not READY
    network_volume_gb: Optional[int] = None                  # for cost reporting only (the Pod record does not show a Network Volume's size)
    network_volume_rate_per_gb_month: Optional[float] = None  # owner-configured USD rate for the report; unset = cost reported as UNKNOWN
    start_timeout_s: float = 600.0
    init_timeout_s: float = 300.0
    stop_verify_timeout_s: float = 120.0
    max_stop_attempts: int = 3
    max_start_attempts: int = 3
    base_backoff_s: float = 30.0
    max_backoff_s: float = 600.0
    min_restart_gap_s: float = 120.0
    max_starts_per_day: int = 6
    status_poll_s: float = 5.0
    auth_retry_s: float = 300.0
    max_jobs_per_session: int = 50
    expected_job_s: float = 120.0
    ssh_host_key_type: Optional[str] = None                   # the Pod's pinned SSH host key (all three or none): ssh-ed25519, its public key (base64) and its SHA256 fingerprint. Used by the hosted
    ssh_host_key_public: Optional[str] = None                 # controller's readiness check with StrictHostKeyChecking=yes (worker/gpu_readiness.py). Public material only.
    ssh_host_key_fingerprint: Optional[str] = None
    # C2.5 readiness. A Pod result from an earlier boot must never be accepted after a reboot: the cache key includes a PROVIDER boot identity (PodInfo.boot_id). Whether the RunPod record has such a
    # field, and under which name, is UNVERIFIED. So with require_provider_boot_id (the default, keep it) readiness is NOT READY and the controller will not even start, until the OWNER has looked
    # at a real Pod record and attests with provider_boot_id_verified=true that PodInfo.boot_id is read from a field that really changes on every start.
    require_provider_boot_id: bool = True
    provider_boot_id_verified: bool = False
    model_manifest_sha256: Optional[str] = None               # optional: SHA-256 (hex) of the model manifests (worker.gpu_readiness.manifest_digest); a different local manifest is NOT READY
    readiness_step_timeout_s: float = 120.0                   # one SSH call of the readiness check (one model hash, the agent upload ...)


_KEYS =set(LifecyclePolicy.__dataclass_fields__)


def parse_policy(doc: dict) -> LifecyclePolicy:
    """Strict, like the approval file: unknown fields, wrong types or out-of-range numbers refuse the whole policy."""
    if not isinstance(doc, dict) or set(doc) - _KEYS - {"note"}:
        raise PolicyError("the lifecycle policy has unknown fields")
    d = {k: v for k, v in doc.items() if k != "note"}
    if not isinstance(d.get("approved_pod_id"), str) or not POD_ID_RE.fullmatch(d["approved_pod_id"]):
        raise PolicyError("approved_pod_id is missing or malformed")
    if not isinstance(d.get("key_path", ""), str) or not d.get("key_path"):
        raise PolicyError("key_path (the SSH private key FILE on this PC) is required")
    for k, lo, hi in (("rate_ceiling_per_hour", 0, HOURLY_CEILING_MAX), ("session_cap_usd", 0, 5), ("daily_cap_usd", 0, 20), ("idle_grace_s", 0, 7200), ("min_free_gb", 0, 500),
                      ("start_timeout_s", 0, 3600), ("init_timeout_s", 0, 3600), ("stop_verify_timeout_s", 0, 1800), ("base_backoff_s", 0, 3600), ("max_backoff_s", 0, 7200),
                      ("min_restart_gap_s", -1, 7200), ("status_poll_s", -1, 600), ("auth_retry_s", 0, 7200), ("expected_job_s", 0, 3600)):
        if k in d and (isinstance(d[k], bool) or not isinstance(d[k], (int, float)) or not lo < float(d[k]) <= hi):
            raise PolicyError("policy field %s is out of range" % k)
    for k, lo, hi in (("max_active_pods", 1, 1), ("max_stop_attempts", 1, 10), ("max_start_attempts", 1, 10), ("max_starts_per_day", 1, 50), ("max_jobs_per_session", 1, 50)):
        if k in d and (isinstance(d[k], bool) or not isinstance(d[k], int) or not lo <= d[k] <= hi):
            raise PolicyError("policy field %s is out of range" % k)
    if d.get("network_volume_id") is not None and (not isinstance(d["network_volume_id"], str) or not NETWORK_VOLUME_ID_RE.fullmatch(d["network_volume_id"])):
        raise PolicyError("network_volume_id is malformed")
    if d.get("network_volume_gb") is not None and (isinstance(d["network_volume_gb"], bool) or not isinstance(d["network_volume_gb"], int) or not 1 <= d["network_volume_gb"] <= 4096):
        raise PolicyError("network_volume_gb is out of range")
    if d.get("network_volume_rate_per_gb_month") is not None and (isinstance(d["network_volume_rate_per_gb_month"], bool) or not isinstance(d["network_volume_rate_per_gb_month"], (int, float))
                                                                  or not 0 < float(d["network_volume_rate_per_gb_month"]) <= 1.0):
        raise PolicyError("network_volume_rate_per_gb_month is out of range")
    if not d.get("network_volume_id") and (d.get("network_volume_gb") is not None or d.get("network_volume_rate_per_gb_month") is not None):
        raise PolicyError("network_volume_gb and network_volume_rate_per_gb_month need network_volume_id")
    for k, rx in (("expected_gpu", GPU_NAME_RE), ("expected_datacenter", DATACENTER_RE), ("expected_image_digest", DIGEST_POLICY_RE), ("expected_image", IMAGE_NAME_RE)):
        if k in d and (d[k] is not None or k == "expected_gpu") and (not isinstance(d[k], str) or not rx.fullmatch(d[k])):
            raise PolicyError("policy field %s is missing or malformed" % k)
    if d.get("expected_cloud") is not None and d["expected_cloud"] not in CLOUDS:
        raise PolicyError("expected_cloud must be SECURE or COMMUNITY")
    for k in ("auto_start_enabled", "auto_stop_enabled", "budget_confirmed_by_owner", "strict_identity", "require_provider_boot_id", "provider_boot_id_verified"):
        if k in d and not isinstance(d[k], bool):
            raise PolicyError("policy field %s must be true or false" % k)
    if d.get("model_manifest_sha256") is not None and (not isinstance(d["model_manifest_sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", d["model_manifest_sha256"])):
        raise PolicyError("model_manifest_sha256 must be 64 lower-case hex digits")
    if "readiness_step_timeout_s" in d and (isinstance(d["readiness_step_timeout_s"], bool) or not isinstance(d["readiness_step_timeout_s"], (int, float)) or not 5 <= float(d["readiness_step_timeout_s"]) <= 900):
        raise PolicyError("readiness_step_timeout_s is out of range")
    for k in ("models_dir", "volume_mount_path", "ff_dir", "ff_python", "remote_root", "verify_swap_remote"):
        if k in d and (not isinstance(d[k], str) or not SAFE_PATH.fullmatch(d[k]) or ".." in d[k]):
            raise PolicyError("policy field %s is not a safe absolute path" % k)
    if d.get("auto_start_enabled") and not (d.get("budget_confirmed_by_owner") is True and isinstance(d.get("budget_confirmed_on"), str) and d["budget_confirmed_on"].strip()):
        raise PolicyError("auto_start_enabled needs budget_confirmed_by_owner=true and budget_confirmed_on (the owner's explicit confirmation of the standing budget)")
    if d.get("auto_start_enabled") and d.get("strict_identity", True):
        missing = [k for k in ("expected_datacenter", "expected_cloud", "expected_image_digest", "network_volume_id") if not d.get(k)]
        if missing:
            raise PolicyError("auto_start_enabled needs these identity settings (or strict_identity=false, not recommended): " + ", ".join(missing))
    pin = [d.get(k) for k in ("ssh_host_key_type", "ssh_host_key_public", "ssh_host_key_fingerprint")]
    if any(v is not None for v in pin):
        from . import ssh_pin
        try:
            ssh_pin.validate(*pin)
        except ssh_pin.PinError as e:
            raise PolicyError("SSH host key pin refused: %s" % e)
    p = LifecyclePolicy(**d)
    if p.session_cap_usd > p.daily_cap_usd:
        raise PolicyError("session_cap_usd must not exceed daily_cap_usd")
    if not p.models_dir.startswith(p.volume_mount_path.rstrip("/") + "/"):
        raise PolicyError("models_dir must be inside volume_mount_path (the persistent volume)")
    return p


DATACENTER_RE = re.compile(r"^[A-Z]{2,4}-[A-Z0-9]{2,8}-[0-9]{1,2}$")          # e.g. CA-MTL-1, EU-RO-1, US-KS-2
DIGEST_POLICY_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
IMAGE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._/:-]{2,200}$")                  # repository path and tag, WITHOUT the @sha256 part (that is expected_image_digest)
GPU_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,59}$")
CLOUDS = ("SECURE", "COMMUNITY")
BLOCKING = ("FAIL", "UNREADABLE")                                              # check statuses that stop a start, an adoption and READY (PASS, NOT_CONFIGURED and NOT_CHECKED do not)


def _norm(s) -> str:
    return (s or "").strip().upper()


def identity_checks(p: "LifecyclePolicy", info: PodInfo) -> List[Tuple[str, str, str]]:
    """Strict identity of a Pod record against the owner's policy. Returns (check, status, detail); status is PASS, FAIL, UNREADABLE (the Pod record does not show the fact: FAILS CLOSED),
    NOT_CONFIGURED (the owner left it out) or NOT_CHECKED. Matching is EXACT (case-insensitive, never a substring). Details never contain a secret. One function feeds the manager
    (start, adoption, READY) and the read-only `python -m worker.pod_policy_check`, so what the command reports is exactly what the manager enforces."""
    out: List[Tuple[str, str, str]] = []

    def add(name: str, status: str, detail: str = "") -> None:
        out.append((name, status, detail))
    add("pod_id", "PASS") if info.pod_id == p.approved_pod_id else add("pod_id", "FAIL", "the Pod record is for a different Pod id than the approved one")
    have = {_norm(info.gpu_name), _norm(info.gpu_id)} - {""}
    if not have:
        add("gpu", "UNREADABLE", "the Pod's GPU name could not be read from the Pod record")
    elif _norm(p.expected_gpu) in have:
        add("gpu", "PASS")
    else:
        add("gpu", "FAIL", "the Pod does not have the approved GPU (exact name required)")
    if info.gpu_count is None:
        add("gpu_count", "UNREADABLE", "the Pod's GPU count could not be read from the Pod record")
    elif info.gpu_count == 1:
        add("gpu_count", "PASS")
    else:
        add("gpu_count", "FAIL", "the Pod does not have exactly one GPU")
    for name, want, got, label in (("datacenter", _norm(p.expected_datacenter), _norm(info.datacenter), "datacenter"), ("cloud", _norm(p.expected_cloud), _norm(info.cloud), "cloud type"),
                                   ("image_digest", (p.expected_image_digest or "").lower(), (info.image_digest or "").lower(), "image digest")):
        if not want:
            add(name, "NOT_CONFIGURED")
        elif not got:
            add(name, "UNREADABLE", "the Pod's %s could not be read from the Pod record" % label)
        elif got == want:
            add(name, "PASS")
        else:
            add(name, "FAIL", "the Pod's %s is not the approved one" % label)
    if not p.expected_image:
        add("image", "NOT_CONFIGURED")
    elif not info.image:
        add("image", "UNREADABLE", "the Pod's image could not be read from the Pod record")
    elif (info.image.split("@")[0]).lower() == p.expected_image.lower():
        add("image", "PASS")
    else:
        add("image", "FAIL", "the Pod's image is not the approved one")
    if not p.network_volume_id:
        add("network_volume", "NOT_CONFIGURED"); add("mount_path", "NOT_CONFIGURED")
        return out
    if not info.network_mounts:
        add("network_volume", "FAIL", "the Pod has no network volume attached (the approved network volume is required)"); add("mount_path", "NOT_CHECKED")
    elif len(info.network_mounts) != 1:
        add("network_volume", "FAIL", "the Pod has more than one network volume attached"); add("mount_path", "NOT_CHECKED")
    elif info.network_mounts[0][0] != p.network_volume_id:
        add("network_volume", "FAIL", "the Pod has a different network volume attached than the approved one"); add("mount_path", "NOT_CHECKED")
    else:
        add("network_volume", "PASS")
        add("mount_path", "PASS") if info.network_mounts[0][1].rstrip("/") == p.volume_mount_path.rstrip("/") else add("mount_path", "FAIL", "the network volume is mounted at the wrong path")
    return out



def load_policy(path: str) -> LifecyclePolicy:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return parse_policy(json.load(fh))
    except OSError:
        raise PolicyError("no lifecycle policy file")
    except ValueError as e:
        if isinstance(e, PolicyError):
            raise
        raise PolicyError("the lifecycle policy is not valid JSON")


# ---------------------------------------------------------------------------------------------- what runs ON the Pod (SSH), kept apart so the manager is testable
class PodPrep:
    """Fixed, whitelisted preparation steps over SSH. Each returns a list of PROBLEMS (empty = fine). No download, no delete, nothing outside the policy's folders."""
    def volume_problems(self, s: PodSession, info: PodInfo, policy: LifecyclePolicy) -> List[str]: raise NotImplementedError
    def link_models(self, s: PodSession, policy: LifecyclePolicy) -> List[str]: raise NotImplementedError
    def model_problems(self, s: PodSession, policy: LifecyclePolicy, expected_sha: Dict[str, str]) -> List[str]: raise NotImplementedError


class SshPodPrep(PodPrep):
    """The real implementation. NOT RUN AGAINST A POD: the command text and the output parsing are unit-tested with a fake `run`."""
    def __init__(self, run: Callable = subprocess.run, ssh: Sequence[str] = ("ssh",), timeout_s: float = 300.0) -> None:
        self._run, self._ssh, self.timeout_s = run, tuple(ssh), timeout_s

    def _exec(self, s: PodSession, cmd: str, stdin: Optional[bytes] = None, timeout: Optional[float] = None) -> Tuple[int, str]:
        try:
            r = self._run(ssh_argv(s, cmd, self._ssh), input=stdin, capture_output=True, timeout=timeout or self.timeout_s, shell=False)
        except (OSError, subprocess.TimeoutExpired):
            raise PodControlError("the Pod could not be reached over SSH")
        return r.returncode, (r.stdout or b"").decode("utf-8", "replace")

    @staticmethod
    def volume_cmd(policy: LifecyclePolicy) -> str:
        m = shlex.quote(policy.volume_mount_path)
        return "df -Pk %s | tail -n 1; if mountpoint -q %s; then echo MOUNTED; else echo NOT_MOUNTED; fi" % (m, m)

    @staticmethod
    def link_cmd(policy: LifecyclePolicy, ff_dir: str) -> str:
        """Makes FaceFusion's models folder a link to the persistent folder WITHOUT ever overwriting, deleting or hiding data. Prints exactly one of LINK_OK (already the right link, or an EMPTY
        folder / nothing there was replaced by it), LINK_WRONG (a link to somewhere else: left alone), LINK_BLOCKED (a non-empty folder or a file: left alone). Only `mkdir -p`, `rmdir` (fails on a non-empty
        folder) and `ln -s` (never -f) are used."""
        m, a, t = shlex.quote(policy.models_dir), shlex.quote(ff_dir.rstrip("/") + "/.assets"), shlex.quote(ff_dir.rstrip("/") + "/.assets/models")
        return ("mkdir -p %s && mkdir -p %s && { if [ -L %s ]; then if [ \"$(readlink %s)\" = %s ]; then echo LINK_OK; else echo LINK_WRONG; fi; "
                "elif rmdir %s 2>/dev/null || [ ! -e %s ]; then ln -s %s %s && echo LINK_OK; else echo LINK_BLOCKED; fi; }" % (m, a, t, t, m, t, t, m, t))

    def volume_problems(self, s, info, policy):
        rc, out = self._exec(s, self.volume_cmd(policy), timeout=30)
        lines = [x for x in out.strip().splitlines() if x.strip()]
        if not lines or lines[-1].strip() != "MOUNTED":
            return ["the persistent volume is not mounted at %s" % policy.volume_mount_path]
        try:
            avail_gb = int(lines[-2].split()[3]) / 1048576.0
        except (IndexError, ValueError):
            return ["the volume's free space could not be read"]
        return ["the volume has only %.1f GB free (need %.1f)" % (avail_gb, policy.min_free_gb)] if avail_gb < policy.min_free_gb else []

    def link_models(self, s, policy):
        rc, out = self._exec(s, self.link_cmd(policy, s.ff_dir), timeout=30)
        words = out.split()
        if rc == 0 and "LINK_OK" in words:
            return []
        if "LINK_WRONG" in words:
            return ["FaceFusion's models folder is already a link to somewhere else; it was not changed (could not be linked to the persistent volume)"]
        return ["FaceFusion's models folder could not be linked to the persistent volume (it is not empty or not writable; nothing was changed)"]

    def model_problems(self, s, policy, expected_sha):
        bad = [n for n in expected_sha if not MODEL_NAME_RE.fullmatch(n) or not re.fullmatch(r"[0-9a-f]{64}", expected_sha[n])]
        if bad:
            return ["a model name or hash in the manifest is malformed"]
        stdin = "".join("%s  %s.onnx\n" % (expected_sha[n], n) for n in sorted(expected_sha)).encode()
        rc, out = self._exec(s, "cd %s && sha256sum -c -" % shlex.quote(policy.models_dir), stdin=stdin, timeout=self.timeout_s)
        status: Dict[str, str] = {}
        for line in out.splitlines():
            m = re.match(r"^([A-Za-z0-9_.]+)\.onnx: (.*)$", line.strip())
            if m:
                status[m.group(1)] = m.group(2).strip()
        problems = []
        for n in sorted(expected_sha):
            st = status.get(n)
            if st == "OK":
                continue
            problems.append("%s: %s" % (n, "SHA-256 differs from the verified manifest" if st == "FAILED" else "missing or unreadable on the volume"))
        return problems


# ---------------------------------------------------------------------------------------------- the manager
class LifecycleManager:
    def __init__(self, policy: LifecyclePolicy, control: PodControl, prep: PodPrep, verify: Callable[[], ModelCheck], guard: SessionGuard,
                 probe: Callable[[], Tuple[int, int]], expected_sha: Callable[[], Dict[str, str]], clock: Callable[[], float] = time.time,
                 ledger_path: Optional[str] = None, status_path: Optional[str] = None, hold_path: Optional[str] = None) -> None:
        self.hold_path = hold_path               # MANUAL OVERRIDE: while this file exists nothing starts or idle-stops automatically (an owner who runs the Pod by hand creates it; delete it to resume)
        self.policy, self.control, self.prep, self.verify, self.guard, self.probe, self.expected_sha, self.clock = policy, control, prep, verify, guard, probe, expected_sha, clock
        self.ledger_path, self.status_path = ledger_path, status_path
        self._lock = threading.RLock()            # state / counters; held briefly, never during network or SSH calls
        self._tick_lock = threading.Lock()        # one tick at a time
        self.state = State.STOPPED; self.state_since = clock()
        self.info: Optional[PodInfo] = None
        self.active = 0; self.last_activity = clock()
        self.session_start: Optional[float] = None; self.session_rate = 0.0; self.session_budget = 0.0
        self.failures = 0; self.backoff_until = 0.0; self.sticky_error = False
        self.last_error: Optional[str] = None; self.last_error_kind: Optional[str] = None; self.needs_attention: Optional[str] = None
        self._last_poll = -1e9; self._last_start_at = -1e9; self._stop_attempts = 0; self._stop_sent_at = 0.0; self.jobs_this_session = 0
        self._after_stop_state = State.STOPPED; self._spent_at_start = 0.0
        self._events: List[Dict] = []           # ledger mirror, used when no ledger_path is configured (tests)

    # ---------------------------------------------------------------- ledger / budget
    def _record(self, event: str, **kw) -> None:
        doc = dict(ts=round(self.clock(), 1), event=event, state=self.state.value, **kw)
        self._events.append(doc)
        if self.ledger_path:
            try:
                os.makedirs(os.path.dirname(os.path.abspath(self.ledger_path)), exist_ok=True)
                with open(self.ledger_path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(doc, sort_keys=True) + "\n")
            except OSError:
                log.warning("lifecycle ledger write failed", extra={"event": "lifecycle_ledger_error"})

    def _all_events(self) -> List[Dict]:
        if self.ledger_path and os.path.isfile(self.ledger_path):
            out = []
            try:
                with open(self.ledger_path, "r", encoding="utf-8") as fh:
                    for line in fh:
                        try: out.append(json.loads(line))
                        except ValueError: pass
            except OSError:
                pass
            return out
        return list(self._events)

    @staticmethod
    def _day(ts: float) -> str:
        return time.strftime("%Y-%m-%d", time.gmtime(ts))

    def daily_spent(self, now: Optional[float] = None) -> float:
        """ESTIMATED GPU spend of the current UTC day: every session start/end in the ledger x its rate; an open session counts up to now."""
        now = self.clock() if now is None else now; today = self._day(now); total = 0.0; open_start = None; open_rate = 0.0
        for e in self._all_events():
            if e.get("event") == "session_start":
                open_start, open_rate = e["ts"], float(e.get("rate", 0))
            elif e.get("event") == "session_end" and open_start is not None:
                total += self._overlap(open_start, e["ts"], today) / 3600.0 * open_rate; open_start = None
        if open_start is not None:
            total += self._overlap(open_start, now, today) / 3600.0 * open_rate
        return total

    def _overlap(self, a: float, b: float, day: str) -> float:
        lo = self._day_start(day); hi = lo + 86400
        return max(0.0, min(b, hi) - max(a, lo))

    @staticmethod
    def _day_start(day: str) -> float:
        import calendar
        return float(calendar.timegm(time.strptime(day, "%Y-%m-%d")))

    def starts_today(self, now: Optional[float] = None) -> int:
        today = self._day(self.clock() if now is None else now)
        return sum(1 for e in self._all_events() if e.get("event") == "session_start" and self._day(e["ts"]) == today)

    def session_estimate(self) -> float:
        return 0.0 if self.session_start is None else max(0.0, self.clock() - self.session_start) / 3600.0 * self.session_rate

    # ---------------------------------------------------------------- state helpers (call with the lock held)
    def _set(self, st: State, why: str = "") -> None:
        if st != self.state:
            self._record("state", **{"from": self.state.value, "to": st.value, "why": why})
            self.state, self.state_since = st, self.clock()

    def _fail(self, kind: str, reason: str, sticky: bool = False, count: bool = True) -> None:
        self.last_error, self.last_error_kind = reason, kind
        if count:
            self.failures += 1
        delay = min(self.policy.max_backoff_s, self.policy.base_backoff_s * (2 ** max(0, self.failures - 1)))
        if kind == "auth":
            delay = self.policy.auth_retry_s
        self.backoff_until = self.clock() + delay
        if sticky or (count and self.failures >= self.policy.max_start_attempts):
            self.sticky_error = True
            self.needs_attention = "Automatic start is paused after repeated failures (%s). Fix the cause and call reset()." % reason
        self._record("failure", kind=kind, reason=reason[:200], failures=self.failures)

    def reset(self) -> None:
        """Owner action after fixing the cause (key, models, Pod): clears the failure counter and the paused state."""
        with self._lock:
            self.failures = 0; self.sticky_error = False; self.needs_attention = None; self.backoff_until = 0.0; self.last_error = self.last_error_kind = None
            if self.state == State.ERROR:
                self._set(State.STOPPED, "owner reset")

    # ---------------------------------------------------------------- public hooks
    @property
    def usable(self) -> bool:
        return self.state in USABLE

    def user_message(self) -> str:
        return USER_MESSAGE[self.state]

    def session(self) -> PodSession:
        """The bounded session SessionGuard and RemotePodRunner use. Raises PodSessionError (the job then stays queued) when there is no running, verified-address Pod."""
        with self._lock:
            if self.state not in (State.INITIALIZING,) + USABLE or not self.info or not self.info.host or not self.info.ssh_port or self.session_start is None:
                raise PodSessionError("GPU lifecycle: %s" % self.user_message())
            rate = self.session_rate
            budget = max(0.0, min(self.session_budget, self.policy.daily_cap_usd - self._spent_before_session()))
            hard = budget / rate * 3600.0 if rate > 0 else 0.0
            if hard < 240:
                raise PodSessionError("GPU lifecycle: the budget for this session is used up")
            hard = min(hard, 3 * 3600.0)
            return PodSession(approved_pod_id=self.policy.approved_pod_id, host=self.info.host, port=int(self.info.ssh_port), key_path=self.policy.key_path, rate_per_hour=rate,
                              cost_cap_usd=min(budget, 5.0), deploy_epoch=self.session_start, no_new_job_after_s=max(1.0, hard - 180.0), hard_stop_s=hard,
                              max_jobs=self.policy.max_jobs_per_session, ff_dir=self.policy.ff_dir, ff_python=self.policy.ff_python, models_dir=self.policy.models_dir,
                              remote_root=self.policy.remote_root, verify_swap_remote=self.policy.verify_swap_remote, checker_python=self.policy.checker_python)

    def _spent_before_session(self) -> float:
        return self._spent_at_start

    def begin_job(self) -> None:
        with self._lock:
            if self.state not in USABLE:
                raise RunnerFailure(Code.RUNNER_FAILED, "the GPU is not ready")
            self.active += 1; self._set(State.BUSY, "job started"); self.last_activity = self.clock()
            self.jobs_this_session += 1

    def end_job(self, processing_s: Optional[float] = None, ok: bool = True) -> None:
        with self._lock:
            self.active = max(0, self.active - 1); self.last_activity = self.clock()
            if processing_s is not None:
                self._record("job_done" if ok else "job_failed", processing_s=round(processing_s, 1), est_cost_usd_processing=round(processing_s / 3600.0 * self.session_rate, 4))
            if self.active == 0 and self.state == State.BUSY:
                self._set(State.IDLE, "no active job")

    def readiness_problems(self) -> List[str]:
        with self._lock:
            if self.state in USABLE:
                return []
            msg = USER_MESSAGE[self.state]
            if self.state == State.STOPPED and not self.policy.auto_start_enabled:
                msg += " (automatic start is not enabled)"
            if self.state == State.ERROR and self.last_error:
                msg += " (%s)" % self.last_error[:120]
            return [msg]

    # ---------------------------------------------------------------- the engine
    def tick(self) -> State:
        """One step. Safe to call from a monitor thread every few seconds; idempotent; never raises."""
        with self._tick_lock:
            try:
                self._tick()
            except Exception as e:                                  # a bug must not kill the monitor; fail closed (jobs stay queued)
                with self._lock:
                    self._fail("internal", "internal error: %s" % type(e).__name__, count=False)
                log.exception("lifecycle tick failed")
            self._write_status()
            return self.state

    def _poll(self, force: bool = False) -> Optional[PodInfo]:
        now = self.clock()
        if not force and self.info is not None and now - self._last_poll < self.policy.status_poll_s:
            return self.info
        self._last_poll = now
        info = self.control.get(self.policy.approved_pod_id)       # may raise PodControlError
        with self._lock:
            self.info = info
        return info

    def _tick(self) -> None:
        now = self.clock(); p = self.policy
        try:
            info = self._poll()
        except PodControlAuthError as e:
            with self._lock:
                if self.state in (State.STOPPED, State.ERROR):
                    if self.last_error_kind != "auth" or now >= self.backoff_until:
                        self._fail("auth", str(e), count=False)
                    self._set(State.ERROR, "API authentication failed")
                else:
                    self._record("control_unreachable", kind="auth")        # a running or starting session is not abandoned; the stop will be retried
            return
        except PodControlError as e:
            with self._lock:
                self._record("control_unreachable", kind=e.kind)
                if self.state in (State.STOPPED, State.ERROR):
                    self._fail("control", str(e), count=False)
            return
        st = self.state
        if st == State.ERROR and self.last_error_kind == "auth":        # the key works again
            with self._lock:
                self.last_error = self.last_error_kind = None; self.backoff_until = 0.0
                self._set(State.STOPPED, "API reachable again")
            st = self.state
        if st in USABLE or st in (State.INITIALIZING, State.STARTING):
            if not info.running and st != State.STARTING:
                with self._lock:
                    self._end_session("the Pod stopped outside the manager")
                    self._set(State.STOPPED, "pod not running"); self._fail("external_stop", "the Pod is no longer running", count=False)
                return
        if st == State.STOPPED: return self._on_stopped(info, now)
        if st == State.STARTING: return self._on_starting(info, now)
        if st == State.INITIALIZING: return self._on_initializing(info, now)
        if st in USABLE: return self._on_usable(info, now)
        if st == State.STOPPING: return self._on_stopping(info, now)
        if st == State.ERROR: return self._on_error(info, now)

    # ---- STOPPED
    def _begin_session(self, rate: float, now: float) -> None:
        self.session_start, self.session_rate = now, rate
        self._spent_at_start = self.daily_spent(now)
        self.session_budget = min(self.policy.session_cap_usd, max(0.0, self.policy.daily_cap_usd - self._spent_at_start))
        self.jobs_this_session = 0; self.guard.jobs_started = 0
        self._record("session_start", rate=rate, budget=round(self.session_budget, 4), pod_id=self.policy.approved_pod_id)

    def _end_session(self, why: str) -> None:
        if self.session_start is not None:
            self._record("session_end", why=why, est_cost_usd=round(self.session_estimate(), 4), jobs=self.jobs_this_session)
            self.session_start = None

    def _on_stopped(self, info: PodInfo, now: float) -> None:
        p = self.policy
        if info.running:                                            # the owner (or an earlier run) already started the approved Pod: adopt it, no start call, no new spend decision
            return self._adopt(info, now)
        queued, _ = self.probe()
        if queued <= 0:
            return
        refuse = self._start_refusal(info, now)
        if refuse:
            with self._lock:
                self.last_error, self.last_error_kind = refuse, "refused"
            return
        with self._lock:                                            # single flight: the state flips BEFORE the call, under the lock
            if self.state != State.STOPPED:
                return
            self.last_error = self.last_error_kind = None
            self._begin_session(float(info.cost_per_hr), now); self._last_start_at = now
            self._set(State.STARTING, "queued work and an approved budget")
        try:
            self.control.start(p.approved_pod_id)
        except PodCapacityError as e:
            with self._lock:
                self._end_session("start refused: capacity"); self._set(State.STOPPED, "capacity"); self._fail("capacity", str(e))
        except PodControlAuthError as e:
            with self._lock:
                self._end_session("start refused: authentication"); self._set(State.ERROR, "authentication"); self._fail("auth", str(e), count=False)
        except PodControlError as e:
            with self._lock:
                self._end_session("start failed"); self._set(State.STOPPED, "start failed"); self._fail("start", str(e))

    def held(self) -> bool:
        return bool(self.hold_path) and os.path.exists(self.hold_path)

    def _start_refusal(self, info: PodInfo, now: float) -> Optional[str]:
        p = self.policy
        if self.held():
            return "manual hold: the owner runs the Pod by hand (delete the hold file to resume automatic start)"
        if not p.auto_start_enabled:
            return "automatic start is not enabled"
        if info.status not in ("EXITED", "STOPPED"):
            return "the Pod is not in a stopped state (status %s); it is not started" % info.status[:20]
        idp = self._identity_problems(info)
        if idp:                                                     # exact GPU, datacenter, cloud, image digest, network volume and mount: any failure (or unreadable fact) refuses the start
            return "; ".join(idp)[:240]
        if info.volume_gb == 0 and not self.policy.network_volume_id:
            return "the Pod has no persistent volume disk (its mounts are empty): models would be erased on every stop, so it is not started"
        if self.sticky_error:
            return "automatic start is paused after repeated failures"
        if now < self.backoff_until:
            return "waiting before the next start attempt"
        if info.cost_per_hr is None:
            return "the Pod's hourly price could not be read"
        if info.cost_per_hr > p.rate_ceiling_per_hour + 1e-9:
            return "the Pod's hourly price (%.2f) is above the approved ceiling (%.2f)" % (info.cost_per_hr, p.rate_ceiling_per_hour)
        if now - self._last_start_at < p.min_restart_gap_s:
            return "restart gap not over"
        if self.starts_today(now) >= p.max_starts_per_day:
            return "the daily start limit is used"
        spent = self.daily_spent(now)
        if spent + p.expected_job_s / 3600.0 * info.cost_per_hr + 0.05 > p.daily_cap_usd:       # room for startup plus at least one job
            return "the daily budget is used (estimated %.2f of %.2f)" % (spent, p.daily_cap_usd)
        return None

    def _identity_problems(self, info: PodInfo) -> List[str]:
        """Blocking identity facts (see identity_checks). Used at start, adoption and before READY: the manager never starts, adopts or uses a Pod that is not exactly the approved one."""
        return ["identity check failed (%s): %s" % (n, d) for n, s, d in identity_checks(self.policy, info) if s in BLOCKING]

    def _adopt(self, info: PodInfo, now: float) -> None:
        with self._lock:
            if self.state != State.STOPPED:
                return
            idp = self._identity_problems(info)
            if idp:                                                 # a running Pod that is not exactly the approved one is never adopted
                self.last_error, self.last_error_kind = "; ".join(idp)[:240], "refused"
                return
            rate = info.cost_per_hr if info.cost_per_hr is not None else self.policy.rate_ceiling_per_hour
            if rate > self.policy.rate_ceiling_per_hour + 1e-9:
                self.last_error, self.last_error_kind = "the running Pod's price is above the approved ceiling", "refused"
                return
            self._begin_session(rate, now); self._set(State.INITIALIZING, "adopted a running Pod")

    # ---- STARTING / INITIALIZING
    def _on_starting(self, info: PodInfo, now: float) -> None:
        if info.running and info.host and info.ssh_port:
            with self._lock:
                self._record("pod_running", startup_s=round(now - self.state_since, 1)); self._set(State.INITIALIZING, "pod running")
            return
        if now - self.state_since > self.policy.start_timeout_s:
            self._abort_session("the Pod did not become reachable in time", "start_timeout")

    def _on_initializing(self, info: PodInfo, now: float) -> None:
        if not (info.host and info.ssh_port):
            if now - self.state_since > self.policy.init_timeout_s:
                self._abort_session("the Pod has no SSH address", "no_ssh")
            return
        problems: List[str] = []
        problems += self._identity_problems(info)
        try:
            s = self.session() if not problems else None
            problems += self.prep.volume_problems(s, info, self.policy) if not problems else []
            if not problems:
                problems += self.prep.link_models(s, self.policy)
            if not problems:
                exp = self.expected_sha()
                if not exp:
                    problems.append("the verified model manifest is empty")
                else:
                    problems += self.prep.model_problems(s, self.policy, exp)
            if not problems:
                chk = self.verify()                                  # the runner's own readiness: agent install, GPU, Pod id, .hash CRCs
                if not chk.ok:
                    problems += list(chk.problems)[:3]
        except (PodSessionError, PodControlError) as e:
            problems.append(str(e)[:160])
        if not problems:
            with self._lock:
                if self.state != State.INITIALIZING:
                    return
                self.failures = 0; self.last_error = self.last_error_kind = None; self.last_activity = now
                self._record("ready", prepare_s=round(now - self.state_since, 1)); self._set(State.READY, "verified")
            return
        with self._lock:
            self.last_error, self.last_error_kind = "; ".join(problems)[:240], "init"
        model_problem = any(k in x for x in problems for k in ("SHA-256", "missing or unreadable", "manifest", "persistent volume", "GB free", "could not be linked", "network volume", "identity check failed"))     # will not heal by itself
        if model_problem or now - self.state_since > self.policy.init_timeout_s:
            self._abort_session("; ".join(problems)[:200], "models" if model_problem else "init_timeout", sticky=model_problem)

    def _abort_session(self, reason: str, kind: str, sticky: bool = False) -> None:
        """A started Pod that cannot become READY must not keep billing: stop it (when auto-stop is on), then back off. A models failure pauses automatic start (it will not heal by itself)."""
        with self._lock:
            self._set(State.STOPPING if self.policy.auto_stop_enabled else State.ERROR, "abort: " + kind)
            self._fail(kind, reason, sticky=sticky)
            if not self.policy.auto_stop_enabled:
                self.needs_attention = "The Pod is running but not usable (%s). Stop it in the RunPod console: it is billing." % reason[:120]
            else:
                self._stop_attempts = 0; self._stop_sent_at = 0.0; self._after_stop_state = State.ERROR if sticky else State.STOPPED
        if self.policy.auto_stop_enabled:
            self._issue_stop()

    # ---- READY / BUSY / IDLE
    def _on_usable(self, info: PodInfo, now: float) -> None:
        p = self.policy
        queued, processing = self.probe()
        with self._lock:
            if self.state not in USABLE:
                return
            if self.active == 0 and self.state == State.BUSY:
                self._set(State.IDLE, "no active job")
            if queued > 0 or processing > 0:                        # work is waiting or running: the idle countdown is cancelled and restarts from zero once the queue is empty
                self.last_activity = now
            if not p.auto_stop_enabled or self.held():
                return
            budget_gone = self.session_estimate() >= self.session_budget or self.daily_spent(now) >= p.daily_cap_usd
            idle_for = now - self.last_activity
            can_stop = self.active == 0 and processing == 0 and (budget_gone or (queued == 0 and idle_for >= p.idle_grace_s))
            if not can_stop:
                return
            self._set(State.STOPPING, "budget used" if budget_gone else "idle for %ds" % int(idle_for))     # begin_job refuses from here on
            self._stop_attempts = 0; self._stop_sent_at = 0.0; self._after_stop_state = State.STOPPED
        self._issue_stop()

    # ---- STOPPING
    def _issue_stop(self) -> None:
        with self._lock:
            if self.state != State.STOPPING:
                return
            self._stop_attempts += 1; self._stop_sent_at = self.clock()
        try:
            self.control.stop(self.policy.approved_pod_id)
            with self._lock:
                self._record("stop_sent", attempt=self._stop_attempts)
        except PodControlError as e:
            with self._lock:
                self._record("stop_failed", kind=e.kind, attempt=self._stop_attempts)

    def _on_stopping(self, info: PodInfo, now: float) -> None:
        if info.stopped or (not info.running and info.status in ("EXITED", "STOPPED")):
            with self._lock:
                self._end_session("stopped"); self.info = None; self.active = 0
                self._set(self._after_stop_state, "stop confirmed")
                if self.state == State.STOPPED:
                    self.last_activity = now
            return
        if now - self._stop_sent_at >= self.policy.stop_verify_timeout_s:
            if self._stop_attempts < self.policy.max_stop_attempts:
                self._issue_stop()
            else:
                with self._lock:
                    self._set(State.ERROR, "stop not confirmed"); self._fail("stop_failed", "stop not confirmed", sticky=True, count=False)
                    self.needs_attention = ("The Pod could NOT be confirmed stopped after %d attempts. It may still be billing: stop it in the RunPod console (Pod %s)." %
                                            (self._stop_attempts, self.policy.approved_pod_id))

    # ---- ERROR
    def _on_error(self, info: PodInfo, now: float) -> None:
        if self.sticky_error:
            return
        if now >= self.backoff_until:
            with self._lock:
                self._set(State.STOPPED, "backoff over")

    # ---------------------------------------------------------------- status file (read by the API/ops later; no secrets)
    def snapshot(self) -> Dict:
        with self._lock:
            now = self.clock()
            return {"state": self.state.value, "message": self.user_message(), "since": round(self.state_since, 1), "active_jobs": self.active, "pod_id": self.policy.approved_pod_id,
                    "auto_start_enabled": self.policy.auto_start_enabled, "auto_stop_enabled": self.policy.auto_stop_enabled, "manual_hold": self.held(), "last_error": self.last_error, "failures": self.failures,
                    "paused": self.sticky_error, "strict_identity": self.policy.strict_identity, "identity": None if self.info is None else {n: s for n, s, _ in identity_checks(self.policy, self.info)}, "needs_attention": self.needs_attention, "session_estimated_cost_usd": round(self.session_estimate(), 4),
                    "daily_estimated_cost_usd": round(self.daily_spent(now), 4), "daily_cap_usd": self.policy.daily_cap_usd, "session_cap_usd": self.policy.session_cap_usd,
                    "starts_today": self.starts_today(now), "idle_stop_in_s": None if self.state not in USABLE else max(0, int(self.policy.idle_grace_s - (now - self.last_activity))),
                    "estimate_note": "estimates only (elapsed time x the Pod's hourly price); RunPod's bill is the truth"}

    def storage_report(self) -> Dict:
        """Storage cost REPORTED SEPARATELY from GPU time (volume disk size from the Pod's own record when known; prices are RunPod's public list, second-hand)."""
        p = self.policy
        if p.network_volume_id:                                       # the configured Network Volume: a fixed monthly cost, billed whether or not the GPU runs
            gb, rate = p.network_volume_gb, p.network_volume_rate_per_gb_month
            rep = {"storage_kind": "network_volume", "network_volume_gb": gb, "rate_usd_per_gb_month": rate,
                   "attached_to_pod": bool(self.info and self.info.network_mounts and self.info.network_mounts[0][0] == p.network_volume_id)}
            if gb and rate is not None:
                rep["network_volume_usd_per_month"] = round(gb * rate, 2); rep["note"] = "estimate from the owner-configured rate; RunPod's bill is the truth"
            else:
                rep["note"] = "network volume cost UNKNOWN: set network_volume_gb and network_volume_rate_per_gb_month (read the rate in the RunPod console)"
            return rep
        gb = self.info.volume_gb if self.info and self.info.volume_gb else None
        if gb is None:
            return {"volume_gb": None, "note": "volume size unknown until the Pod is read"}
        return {"volume_gb": gb, "volume_disk_running_usd_per_month": round(gb * STORAGE_PRICES["volume_disk_running"], 2), "volume_disk_stopped_usd_per_month": round(gb * STORAGE_PRICES["volume_disk_stopped"], 2),
                "prices_source": "docs.runpod.io/pods/pricing, read 2026-12-04 (second-hand)"}

    def _write_status(self) -> None:
        if not self.status_path:
            return
        try:
            os.makedirs(os.path.dirname(os.path.abspath(self.status_path)), exist_ok=True)
            tmp = self.status_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(dict(self.snapshot(), storage=self.storage_report()), fh, indent=2)
            os.replace(tmp, self.status_path)
        except OSError:
            pass


class LifecycleReadiness:
    """The worker's `models` hook. Jobs are claimed only when the Pod is READY (verified models, address, budget); otherwise the answer is a user-safe waiting message and the job stays queued."""
    def __init__(self, manager: LifecycleManager, inner) -> None:
        self.m, self.inner = manager, inner
        self.last_problems: List[str] = []

    def check(self) -> ModelCheck:
        probs = self.m.readiness_problems()
        if probs:
            self.last_problems = probs
            return ModelCheck(False, probs, 0, 0)
        r = self.inner.check()                                       # the runner's own guard + model check before every claim (cached 20 s)
        self.last_problems = list(r.problems)
        return r


class LifecycleRunner(Runner):
    """Wraps the RemotePodRunner only to count active jobs and refuse a job while the Pod is STOPPING (the job core then retries it as for any transport fault; the idle check makes this a corner case)."""
    def __init__(self, inner: Runner, manager: LifecycleManager) -> None:
        object.__setattr__(self, "_inner", inner); object.__setattr__(self, "_m", manager)

    @property
    def cancel(self):
        return self._inner.cancel

    @cancel.setter
    def cancel(self, ev):
        self._inner.cancel = ev

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def run(self, spec: RunSpec) -> RunResult:
        self._m.begin_job()
        t0 = time.monotonic(); ok = False
        try:
            r = self._inner.run(spec); ok = True
            return r
        finally:
            self._m.end_job(time.monotonic() - t0, ok)


class LifecycleMonitor(threading.Thread):
    def __init__(self, manager: LifecycleManager, interval_s: float = 5.0) -> None:
        super().__init__(daemon=True, name="pod-lifecycle")
        self.m, self.interval_s, self._stop_evt = manager, interval_s, threading.Event()

    def run(self) -> None:
        while not self._stop_evt.is_set():
            self.m.tick(); self._stop_evt.wait(self.interval_s)

    def stop(self) -> None:
        self._stop_evt.set()
