"""Readiness of a started Pod for the hosted controller (Stages C2.4 and C2.5): pinned SSH host key, agent install, GPU/FaceFusion/model checks, model SHA-256, boot identity.
Design and limits: docs/GPU_LEDGER.md.

NOT RUN AGAINST A REAL POD. Everything is tested with a fake `run` (no network, no Pod); the process handling (`cancellable_run`) is also tested against real LOCAL child processes.

Rules:
  * No pin in the policy -> not ready. There is NO trust-on-first-use. Every SSH command runs through ONE function with StrictHostKeyChecking=yes, a known_hosts file written for that single call
    and holding ONLY the pinned key for [host]:port, no global known_hosts, ssh-ed25519 only, BatchMode, IdentitiesOnly, no ControlMaster. A different host key is FATAL (HostKeyMismatch).
  * The heavy checks run in ONE background thread (ReadinessRunner); the controller tick only reads the latest result and never blocks. A result is accepted only for the exact key
    (session, lease generation, Pod id, PROVIDER boot id, host, port) it was started for, and only while fresh. An in-Pod boot token (boot_id + start time of PID 1) is read first and last.
  * The evidence handed to the database (gpu_mark_ready) is built here from what was actually checked; the CONTROLLER then re-derives the manifest digest, the agent hash, the pin fingerprint and the
    model digests itself (GpuReadiness.verify) before it calls gpu_mark_ready. The database only checks the shape of the evidence; it cannot know whether it is genuine.
  * Problem texts never contain a key, a key path, an address or command output beyond file names and the words OK / FAILED.
"""
from __future__ import annotations

import hashlib
import os
import re
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from worker import ssh_pin
from worker.pod_control import PodControlError, PodInfo
from worker.pod_lifecycle import LifecyclePolicy, PodPrep, SshPodPrep
from worker.remote_pod import PodChannel, PodChannelError, PodSession, SshChannel

MISMATCH_MARKERS = ("Host key verification failed", "REMOTE HOST IDENTIFICATION HAS CHANGED", "host key for", "No ED25519 host key is known", "Offending")


class ReadinessFatal(Exception):
    """A readiness problem that must not be retried: the controller stops the Pod, pauses automatic start (durably) and alerts the owner."""


class HostKeyMismatch(ReadinessFatal):
    pass


class Cancelled(Exception):
    """cancellable_run: the cancel event was set; the local process was killed and reaped."""


class ReapError(Exception):
    """cancellable_run: the local process could not be reaped after a kill (it is kept and re-polled at the next call)."""


# ====================================================================== running a LOCAL process so that it can be cancelled
_ORPHANS: List[Any] = []                                                      # processes that did not die after a kill; polled again at the next call so they are reaped when they finally exit


def kill_tree(proc) -> None:
    """Kill the process AND everything it started. POSIX: the child was started as a session leader (start_new_session=True), so its pid is its process-group id and the whole group is killed
    with SIGKILL. Windows: `taskkill /T /F` kills the tree. Then the leader itself, idempotently. Never raises."""
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=10)
    except (ProcessLookupError, PermissionError, OSError, subprocess.TimeoutExpired):
        pass
    try:
        proc.kill()
    except OSError:
        pass


class _Sink:
    def __init__(self, cap: int) -> None:
        self.cap, self.buf, self.truncated = cap, bytearray(), False

    def add(self, b: bytes) -> None:
        room = self.cap - len(self.buf)
        if room > 0:
            self.buf += b[:room]
        if len(b) > max(room, 0):
            self.truncated = True                                              # the rest is read and discarded so the child never blocks on a full pipe

    def bytes(self) -> bytes:
        return bytes(self.buf)


def _pump(stream, sink: _Sink) -> None:
    try:
        while True:
            chunk = stream.read1(65536)
            if not chunk:
                break
            sink.add(chunk)
    except (OSError, ValueError):
        pass


def _feed(stream, data: bytes) -> None:
    """Writes the input ONCE, in chunks, then closes stdin. A child that exits early is fine (broken pipe)."""
    try:
        for i in range(0, len(data), 65536):
            stream.write(data[i:i + 65536])
        stream.flush()
    except (OSError, ValueError):
        pass
    finally:
        try:
            stream.close()
        except (OSError, ValueError):
            pass


def _reap_orphans() -> None:
    _ORPHANS[:] = [p for p in _ORPHANS if p.poll() is None]


def cancellable_run(argv: Sequence[str], input: Optional[bytes] = None, capture_output: bool = True, timeout: Optional[float] = None, shell: bool = False, *,
                    cancel: Optional[threading.Event] = None, spawn: Callable = subprocess.Popen, kill: Callable = kill_tree, poll_s: float = 0.2,
                    out_cap: int = 4 << 20, err_cap: int = 64 << 10, **extra) -> subprocess.CompletedProcess:
    """`subprocess.run`-compatible for what the readiness code needs, but cancellable from another thread and always reaped.
      * stdin: `input` is written ONCE by a writer thread and stdin is then closed (no communicate(), so nothing is ever resent); without input stdin is the null device.
      * stdout / stderr: two reader threads read in chunks into capped buffers (4 MiB / 64 KiB); the rest is discarded, so a chatty child cannot block.
      * the main thread polls proc.wait(0.2 s): within ~0.2 s of `cancel` being set, or when the deadline passes, the process (group) is killed and then waited for (5 s). If it still has not
        exited, ReapError is raised and the process is kept in a module list that is re-polled by the next call.
      * returns CompletedProcess; raises Cancelled, subprocess.TimeoutExpired (with the partial output) or ReapError.
    What is NOT guaranteed: that a REMOTE command started through ssh stops when the connection closes (the remote commands used here are read-only or idempotent)."""
    if shell or extra or not capture_output:
        raise ValueError("cancellable_run: shell, redirection and capture_output=False are not supported")
    _reap_orphans()
    kw: Dict[str, Any] = dict(stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, close_fds=True)
    if os.name == "posix":
        kw["start_new_session"] = True
    proc = spawn(list(argv), **kw)
    out, err = _Sink(out_cap), _Sink(err_cap)
    threads = [threading.Thread(target=_pump, args=(proc.stdout, out), daemon=True), threading.Thread(target=_pump, args=(proc.stderr, err), daemon=True)]
    if input is not None:
        threads.append(threading.Thread(target=_feed, args=(proc.stdin, bytes(input)), daemon=True))
    for t in threads:
        t.start()
    deadline = None if timeout is None else time.monotonic() + float(timeout)
    outcome: Optional[str] = None
    reaped = True
    try:
        while True:
            try:
                proc.wait(timeout=poll_s)
                break
            except subprocess.TimeoutExpired:
                pass
            if cancel is not None and cancel.is_set():
                outcome = "cancelled"; break
            if deadline is not None and time.monotonic() >= deadline:
                outcome = "deadline"; break
    finally:
        if proc.poll() is None:
            try:
                kill(proc)
            except Exception:
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                reaped = False; _ORPHANS.append(proc)
        end = time.monotonic() + 5.0
        for t in threads:                                                        # the pipes reach EOF when the process (group) is gone
            t.join(max(0.0, end - time.monotonic()))
        for f in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if f is not None:
                    f.close()
            except (OSError, ValueError):
                pass
    if not reaped:
        raise ReapError("the local ssh process could not be reaped")
    if outcome == "cancelled":
        raise Cancelled()
    if outcome == "deadline":
        raise subprocess.TimeoutExpired(list(argv), timeout, output=out.bytes(), stderr=err.bytes())
    return subprocess.CompletedProcess(list(argv), proc.returncode, out.bytes(), err.bytes())


# ====================================================================== the pinned SSH transport
def pinned_ssh_argv(session: PodSession, remote_cmd: str, known_hosts_path: str, ssh: Sequence[str] = ("ssh",)) -> List[str]:
    a = list(ssh) + ["-p", str(session.port)]
    if session.key_path:
        a += ["-i", session.key_path]
    a += ["-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=yes", "-o", "UserKnownHostsFile=" + known_hosts_path, "-o", "GlobalKnownHostsFile=" + os.devnull,
          "-o", "HostKeyAlgorithms=" + ssh_pin.KEY_TYPE, "-o", "CheckHostIP=no", "-o", "VerifyHostKeyDNS=no", "-o", "UpdateHostKeys=no", "-o", "ControlMaster=no", "-o", "ControlPath=none",
          "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=3", "-o", "ConnectTimeout=20", "root@" + session.host, remote_cmd]
    return a


def pinned_call(run: Callable, session: PodSession, public_b64: str, cmd: str, *, ssh: Sequence[str] = ("ssh",), stdin: Optional[bytes] = None,
                timeout: Optional[float] = None) -> subprocess.CompletedProcess:
    """The ONE place that runs ssh against the Pod. Raises HostKeyMismatch (fatal), or PodControlError when the Pod cannot be reached; otherwise returns the finished process."""
    line = ssh_pin.known_hosts_line(session.host, session.port, public_b64)
    with tempfile.TemporaryDirectory(prefix="mytrend_kh_") as d:
        kh = os.path.join(d, "known_hosts")
        fd = os.open(kh, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as fh:
            fh.write(line)
        try:
            r = run(pinned_ssh_argv(session, cmd, kh, ssh), input=stdin, capture_output=True, timeout=timeout, shell=False)
        except (OSError, subprocess.TimeoutExpired):
            raise PodControlError("the Pod could not be reached over SSH") from None
    if r.returncode == 255:                                                      # ssh's own connection failure code
        err = (r.stderr or b"").decode("utf-8", "replace")
        if any(m in err for m in MISMATCH_MARKERS):
            raise HostKeyMismatch("the Pod's SSH host key does not match the pinned key")
        raise PodControlError("the Pod could not be reached over SSH")
    return r


class PinnedSshPodPrep(SshPodPrep):
    """SshPodPrep whose ONLY transport is the pinned one above."""

    def __init__(self, public_b64: str, run: Callable = subprocess.run, ssh: Sequence[str] = ("ssh",), timeout_s: float = 300.0) -> None:
        super().__init__(run=run, ssh=ssh, timeout_s=timeout_s)
        ssh_pin.blob(public_b64)
        self._public = public_b64

    def _exec(self, s: PodSession, cmd: str, stdin: Optional[bytes] = None, timeout: Optional[float] = None) -> Tuple[int, str]:
        r = pinned_call(self._run, s, self._public, cmd, ssh=self._ssh, stdin=stdin, timeout=timeout or self.timeout_s)
        return r.returncode, (r.stdout or b"").decode("utf-8", "replace")


class PinnedSshChannel(SshChannel):
    """The agent channel (install_agent / agent verbs of worker/remote_pod.py) over the pinned transport. SshChannel builds its command with the unpinned `ssh_argv`
    (StrictHostKeyChecking=accept-new); this class intercepts every call and runs the SAME remote command (always the last argument) through `pinned_call`. fetch() is not supported."""

    def __init__(self, session: PodSession, public_b64: str, run: Callable = subprocess.run, ssh: Sequence[str] = ("ssh",)) -> None:
        ssh_pin.blob(public_b64)
        self._inner, self._public, self._session = run, public_b64, session
        super().__init__(session, ssh, self._intercept)

    def _intercept(self, argv, input=None, capture_output=True, timeout=None, **kw):
        if kw.get("stdout") is not None or kw.get("shell"):
            raise PodChannelError("this channel cannot stream or use a shell")
        return pinned_call(self._inner, self._session, self._public, argv[-1], ssh=self.ssh, stdin=input, timeout=timeout)

    def fetch(self, remote_path: str, local_path: str, timeout: float) -> None:
        raise PodChannelError("fetch is not available on the readiness channel")


# ====================================================================== results and keys
@dataclass(frozen=True)
class ReadyKey:
    """What a readiness result is valid for. A result for another key is never accepted."""
    session_id: int
    fencing: int
    pod_id: str
    provider_boot: Optional[str]
    host: Optional[str]
    port: Optional[int]


@dataclass(frozen=True)
class Result:
    status: str                                       # pending | ready | transient | persistent | fatal
    problems: Tuple[str, ...] = ()
    evidence: Optional[Dict[str, Any]] = None
    model_digests: Optional[Dict[str, str]] = None   # name -> SHA-256 that `sha256sum -c` confirmed on the Pod
    key: Optional[ReadyKey] = None
    boot_token: Optional[str] = None                 # in-Pod boot token read at the start and at the end of the check
    confirmed_at: float = 0.0                        # runner clock (monotonic)
    finished_at: float = 0.0


def pending(*problems: str) -> Result:
    return Result("pending", tuple(problems))


TRANSIENT_MARKERS = ("not mounted", "could not be read", "no GPU visible", "another FaceFusion process", "could not be reached", "no SSH address", "did not answer", "gave no answer", "upload failed")


def classify(problems: Sequence[str]) -> str:
    """transient (worth retrying until the init timeout) unless a problem is something a restart cannot fix."""
    return "transient" if problems and all(any(m in p for m in TRANSIENT_MARKERS) for p in problems) else "persistent"


def sha256_hex(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def manifest_digest_of_files(sha_path: str, crc_path: str) -> Optional[str]:
    """SHA-256 of the two manifest files as they are on THIS machine (None when unreadable)."""
    try:
        with open(sha_path, "rb") as a, open(crc_path, "rb") as b:
            return sha256_hex(a.read() + b"\n--\n" + b.read())
    except OSError:
        return None


# ====================================================================== the readiness check
class GpuReadiness:
    """The readiness port of the controller: start_problems() (offline), poll(key, info) (non-blocking), verify(result, key) (independent), cancel(), shutdown().
    run_check() is the synchronous body (also what the tests call directly)."""

    def __init__(self, policy: LifecyclePolicy, *, manifest: Callable[[], Dict[str, Tuple[str, str]]], manifest_digest: Callable[[], Optional[str]], required: Callable[[], List[str]],
                 agent_files: Callable[[], Dict[str, bytes]], run_factory: Optional[Callable[[threading.Event], Callable]] = None, clock: Callable[[], float] = time.monotonic,
                 fresh_s: float = 30.0, retry_gap_s: float = 5.0, stuck_after_s: float = 10.0) -> None:
        self.policy, self.manifest, self.manifest_digest, self.required, self.agent_files, self.clock = policy, manifest, manifest_digest, required, agent_files, clock
        self.run_factory = run_factory or (lambda cancel: (lambda argv, **kw: cancellable_run(argv, cancel=cancel, **kw)))
        self.runner = ReadinessRunner(self.run_check, clock=clock, fresh_s=fresh_s, retry_gap_s=retry_gap_s, stuck_after_s=stuck_after_s)

    # -- offline: can a started Pod ever become ready? (the controller will not start a Pod that cannot)
    def start_problems(self) -> List[str]:
        p, out = self.policy, []
        if not (p.ssh_host_key_type and p.ssh_host_key_public and p.ssh_host_key_fingerprint):
            out.append("the SSH host key is not pinned in the policy (ssh_host_key_*)")
        if p.require_provider_boot_id and not p.provider_boot_id_verified:
            out.append("the provider boot identity is UNVERIFIED: look at a real Pod record, then set provider_boot_id_verified (or require_provider_boot_id=false) in the policy")
        try:
            man, req = self.manifest(), self.required()
        except Exception:
            man, req = {}, []
        if not man:
            out.append("the verified model manifest is empty or unreadable")
        elif not req:
            out.append("the list of required models is empty or unavailable")
        elif any(n not in man for n in req):
            out.append("a required model is not in the verified manifest")
        digest = self.manifest_digest()
        if not digest:
            out.append("the model manifest files cannot be read")
        elif p.model_manifest_sha256 and digest != p.model_manifest_sha256:
            out.append("the local model manifest differs from model_manifest_sha256 in the policy")
        try:
            files = self.agent_files()
            if "pod_agent.py" not in files:
                out.append("the Pod agent file is missing")
        except Exception:
            out.append("the Pod agent file cannot be read")
        return out

    def _session(self, key: ReadyKey) -> PodSession:
        p = self.policy
        return PodSession(p.approved_pod_id, key.host, int(key.port), p.key_path, 1.0, float(p.session_cap_usd), float(time.time()), 1.0, 2.0, 1,
                          ff_dir=p.ff_dir, ff_python=p.ff_python, models_dir=p.models_dir, remote_root=p.remote_root, verify_swap_remote=p.verify_swap_remote, checker_python=p.checker_python)

    @staticmethod
    def _token(prep: PinnedSshPodPrep, s: PodSession) -> str:
        rc, out = prep._exec(s, "cat /proc/sys/kernel/random/boot_id; awk '{print $22}' /proc/1/stat", timeout=20)
        lines = [x.strip() for x in out.strip().splitlines() if x.strip()]
        if rc != 0 or len(lines) < 2 or not re.fullmatch(r"[0-9a-f-]{36}", lines[-2]) or not re.fullmatch(r"[0-9]{1,20}", lines[-1]):
            raise PodControlError("the Pod's boot identity could not be read")
        return sha256_hex(("%s:%s" % (lines[-2], lines[-1])).encode())

    def run_check(self, key: ReadyKey, info: PodInfo, cancel: Optional[threading.Event] = None, cache: Optional[Dict[str, Any]] = None) -> Result:
        cancel = cancel or threading.Event()
        cache = {} if cache is None else cache
        p = self.policy

        def fin(status: str, problems: Sequence[str] = (), **kw) -> Result:
            now = self.clock()
            return Result(status, tuple(list(problems)[:5]), key=key, finished_at=now, **kw)

        def chk() -> None:
            if cancel.is_set():
                raise Cancelled()
        static = self.start_problems()
        if static:
            return fin("persistent", static)
        if p.require_provider_boot_id and not key.provider_boot:
            return fin("persistent", ["the provider boot identity is not present in the Pod record"])
        if not (key.host and key.port):
            return fin("transient", ["the Pod has no SSH address yet"])
        s = self._session(key)
        run = self.run_factory(cancel)
        prep = PinnedSshPodPrep(p.ssh_host_key_public, run=run, timeout_s=float(p.readiness_step_timeout_s))
        channel: PodChannel = PinnedSshChannel(s, p.ssh_host_key_public, run=run)
        try:
            t0 = self._token(prep, s); chk()
            if cache.get("token") != t0:
                cache.clear(); cache["token"] = t0                                  # a different boot: nothing verified before counts
            if not cache.get("volume"):
                probs = list(prep.volume_problems(s, info, p)); chk()
                if not probs:
                    probs += prep.link_models(s, p); chk()
                if probs:
                    return fin(classify(probs), probs)
                cache["volume"] = True
            files = self.agent_files()
            agent_sha = sha256_hex(files["pod_agent.py"])
            if cache.get("agent") != agent_sha:
                channel.install_agent(files); chk()                                 # hash-verified on the Pod by SshChannel.install_agent
                cache["agent"] = agent_sha
            man, req = self.manifest(), self.required()
            models = ",".join("%s:%s" % (n, man[n][1]) for n in req)
            args = ["--pod-id", p.approved_pod_id, "--ff-dir", p.ff_dir, "--ff-python", p.ff_python, "--models-dir", p.models_dir, "--models", models]
            r = channel.agent("preflight", args, timeout=float(p.readiness_step_timeout_s)); chk()
            if not r.get("ok"):
                probs = [str(x)[:120] for x in (r.get("problems") or ["the Pod agent reported not ready"])][:5]
                return fin(classify(probs), probs)
            verified: Dict[str, str] = cache.setdefault("verified", {})
            for n in sorted(man):                                                    # EVERY manifest model, one SSH call each: bounded steps, cancellable between them
                if n in verified:
                    continue
                probs = prep.model_problems(s, p, {n: man[n][0]}); chk()
                if probs:
                    return fin(classify(probs), probs)
                verified[n] = man[n][0]
            tf = self._token(prep, s); chk()
            if tf != t0:
                cache.clear()
                return fin("transient", ["the Pod restarted during the readiness check"])
        except Cancelled:
            raise
        except HostKeyMismatch as e:
            return fin("fatal", [str(e)])
        except PodControlError as e:
            return fin("transient", [str(e)[:160]])
        except PodChannelError as e:
            msg = str(e)[:160]
            return fin("persistent" if "does not match" in msg else "transient", [msg])
        now = self.clock()
        evidence = {"manifest_sha256": self.manifest_digest(), "agent_sha256": agent_sha, "host_key_fingerprint": ssh_pin.fingerprint(p.ssh_host_key_public),
                    "pod_boot": sha256_hex(("%s:%s" % (key.provider_boot or "none", t0)).encode()), "models_checked": len(verified)}
        return Result("ready", (), evidence, dict(verified), key, t0, confirmed_at=now, finished_at=now)

    # -- the controller's independent check of a "ready" result (everything is re-derived HERE, not taken from the result)
    def verify(self, res: Result, key: ReadyKey) -> List[str]:
        bad, p = [], self.policy
        if res.status != "ready" or res.key != key or not res.evidence:
            return ["the readiness result is not for this session and Pod boot"]
        ev = res.evidence
        digest = self.manifest_digest()
        if not digest or ev.get("manifest_sha256") != digest:
            bad.append("the manifest digest in the evidence is not the one of the local manifest")
        if p.model_manifest_sha256 and digest != p.model_manifest_sha256:
            bad.append("the local manifest differs from the policy's model_manifest_sha256")
        try:
            files = self.agent_files()
            if ev.get("agent_sha256") != sha256_hex(files["pod_agent.py"]):
                bad.append("the agent hash in the evidence is not the one of the local agent file")
        except Exception:
            bad.append("the agent file cannot be read")
        try:
            if ev.get("host_key_fingerprint") != ssh_pin.fingerprint(p.ssh_host_key_public or ""):
                bad.append("the host key fingerprint in the evidence is not the pinned one")
        except ssh_pin.PinError:
            bad.append("the pinned host key is malformed")
        try:
            man, req = self.manifest(), self.required()
        except Exception:
            man, req = {}, []
        expected = {n: v[0] for n, v in man.items()}
        if not expected or not req or any(n not in expected for n in req):
            bad.append("the manifest or the required model list is unusable")
        elif (res.model_digests or {}) != expected or ev.get("models_checked") != len(expected):
            bad.append("not every manifest model was verified against the manifest")
        if p.require_provider_boot_id and not (key.provider_boot and p.provider_boot_id_verified):
            bad.append("the provider boot identity is missing or unverified")
        if not res.boot_token or ev.get("pod_boot") != sha256_hex(("%s:%s" % (key.provider_boot or "none", res.boot_token)).encode()):
            bad.append("the boot identity in the evidence does not match")
        return bad

    # -- port methods
    def poll(self, key: ReadyKey, info: PodInfo) -> Result:
        return self.runner.poll(key, info)

    def cancel(self) -> None:
        self.runner.cancel()

    def shutdown(self, join_s: float = 5.0) -> bool:
        return self.runner.shutdown(join_s)

    @property
    def stuck(self) -> bool:
        return self.runner.stuck


# ====================================================================== the background runner
class ReadinessRunner:
    """ONE worker thread at a time, owned here. poll() never blocks. A result is returned only for the key it was started for; a new key cancels the running check (cooperatively: the
    cancel event is looked at between steps and inside cancellable_run every ~0.2 s, which kills and reaps the local ssh process); the thread's result is then discarded.
    If a thread does not stop within stuck_after_s of being cancelled, the runner reports `stuck` and refuses to start a second thread (readiness stays pending = NOT READY)."""

    def __init__(self, check: Callable[..., Result], *, clock: Callable[[], float] = time.monotonic, fresh_s: float = 30.0, retry_gap_s: float = 5.0, stuck_after_s: float = 10.0) -> None:
        self._check, self.clock, self.fresh_s, self.retry_gap_s, self.stuck_after_s = check, clock, fresh_s, retry_gap_s, stuck_after_s
        self._lock = threading.Lock()
        self._key: Optional[ReadyKey] = None
        self._result: Optional[Result] = None
        self._thread: Optional[threading.Thread] = None
        self._cancel = threading.Event()
        self._cancel_at: Optional[float] = None
        self._cache: Dict[str, Any] = {}
        self.stuck = False

    def _alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _body(self, key: ReadyKey, info: PodInfo, cancel: threading.Event, cache: Dict[str, Any]) -> None:
        try:
            r = self._check(key, info, cancel, cache)
        except Cancelled:
            r = None
        except HostKeyMismatch as e:
            r = Result("fatal", (str(e),), key=key, finished_at=self.clock())
        except Exception as e:                                                      # a bug in a check is a "not ready" problem, never a crash
            r = Result("transient", ("the readiness check failed (%s)" % type(e).__name__,), key=key, finished_at=self.clock())
        with self._lock:
            if r is not None and not cancel.is_set() and self._key == key:
                self._result = r

    def poll(self, key: ReadyKey, info: PodInfo) -> Result:
        with self._lock:
            now = self.clock()
            if self.stuck:
                return pending("a readiness check thread did not stop")
            if self._key != key:                                                    # another session, lease generation, Pod boot, host or port
                if self._alive():
                    if not self._cancel.is_set():
                        self._cancel.set(); self._cancel_at = now
                    elif self._cancel_at is not None and now - self._cancel_at > self.stuck_after_s:
                        self.stuck = True
                    return pending("waiting for the previous readiness check to stop")
                self._key, self._result, self._cache = key, None, {}
            elif self._alive():
                return pending()
            r = self._result
            if r is not None and r.key == key:
                if r.status in ("persistent", "fatal"):
                    return r                                                        # sticky for this key
                if r.status == "ready" and now - r.confirmed_at <= self.fresh_s:
                    return r
                if r.status == "transient" and now - r.finished_at < self.retry_gap_s:
                    return r
            self._cancel = threading.Event(); self._cancel_at = None
            self._result = None if (r is None or r.status != "transient") else r
            t = threading.Thread(target=self._body, args=(key, info, self._cancel, self._cache), name="gpu-readiness", daemon=True)
            self._thread = t
            t.start()
            return pending()

    def cancel(self) -> None:
        with self._lock:
            self._cancel.set(); self._cancel_at = self.clock(); self._key = None; self._result = None

    def shutdown(self, join_s: float = 5.0) -> bool:
        """True when no thread is left running. A thread that does not stop is reported as stuck, never claimed to be cancelled."""
        self.cancel()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(join_s)
            if t.is_alive():
                self.stuck = True
                return False
        return True
