#!/usr/bin/env python3
"""Pod-side agent of the RemotePodRunner. Standard library only (Python 3.8+). It is uploaded (hash-verified) to the Pod by worker/remote_pod.py and runs THERE; it is also run locally by the tests.
NOT RUN ON A POD YET: tested here against a fake FaceFusion script only.

Everything it does lives under ONE root folder (default /workspace/mytrend_pod): jobs/<job_id>/{in,out,tmp,spec.json,state.json}. It never touches anything outside it, never installs or downloads
anything, never starts or stops the Pod, and executes only argument LISTS (no shell). Verbs (each prints ONE JSON line on stdout):
  preflight  --pod-id --ff-dir --ff-python --models-dir --models a[:crc],b   identity (RUNPOD_POD_ID of the container), GPU, FaceFusion files, other FaceFusion processes, and for every model name
             BOTH <name>.onnx and <name>.hash (the layout FaceFusion and fetch_models_sharp.sh use; neither may be missing or empty; the .hash text must be 8 hex digits and, when :crc is given,
             equal to that CRC from the verified manifest). Existence and the CRC text only: the SHA-256 of the models was verified when they were fetched.
  receive    --job-id --expect '{"name":"sha256"}'   reads a TAR stream on stdin; only the listed file names, regular files, size-capped, SHA-256 verified; extracted to jobs/<id>/in
  start      --job-id                                 reads the job spec (JSON) on stdin and starts the render DETACHED; returns at once
  status     --job-id                                 the job's state file
  kill       --job-id                                 kills the job's process tree, reports what is left
  cleanup    --job-id                                 removes jobs/<id> (the photos, intermediates, logs and output)
  version                                             SHA-256 of this file
  hash       --file NAME                              SHA-256 of a file directly in the agent root (the uploaded verify_swap.py)
The spec: {"cwd", "passes": [{"argv": [...], "out": "out/pass1.mp4"}], "timeout_s", "check": {"argv": [...], "timeout_s"} | null, "output": "out/final.mp4"}. Allowed programs: every pass argv must be
[<python>, "facefusion.py", "headless-run", ...] and the check argv [<python>, "-I", <script>, ...]; every path inside an argv must be relative to the job folder or the FaceFusion folder.
"""
import argparse
import hashlib
import io
import json
import os
import re
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time

VERSION = 1
DEFAULT_ROOT = "/workspace/mytrend_pod"
JOB_RE = re.compile(r"^[0-9a-f]{24}$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
MAX_FILE = 200 * 1024 * 1024
TAIL = 4000


def out(doc):
    sys.stdout.write(json.dumps(doc, sort_keys=True) + "\n"); sys.stdout.flush()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def job_dir(root, job_id):
    if not JOB_RE.fullmatch(job_id or ""):
        raise ValueError("bad job id")
    return os.path.join(os.path.abspath(root), "jobs", job_id)


def write_json(path, doc):
    """Atomic write (temp file + rename). The rename is retried: on Windows it fails while another process has the target open (a status poll); on Linux it never does."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
    for i in range(40):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if i == 39:
                raise
            time.sleep(0.025)


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def pod_identity():
    v = os.environ.get("RUNPOD_POD_ID")
    if v:
        return v
    try:                                                    # the SSH session does not carry the container's variables; PID 1 does
        with open("/proc/1/environ", "rb") as fh:
            for item in fh.read().split(b"\0"):
                if item.startswith(b"RUNPOD_POD_ID="):
                    return item.split(b"=", 1)[1].decode()
    except OSError:
        pass
    return None


def kill_tree(pid, grace=5.0):
    """Terminate a process and its children. Returns True when it is gone."""
    if pid is None:
        return True
    if os.name == "posix":
        try:
            pgid = os.getpgid(pid)
        except OSError:
            return True
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pgid, sig)
            except OSError:
                pass
            end = time.time() + grace
            while time.time() < end:
                try:
                    os.killpg(pgid, 0)
                except OSError:
                    return True
                time.sleep(0.1)
        return False
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
    time.sleep(0.2)
    return True


def alive(pid):
    """Is the process running? (On Windows os.kill(pid, 0) would TERMINATE the process, so the Win32 API is used there; the Pod is Linux.)"""
    if pid is None:
        return False
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, int(pid))                    # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code)); k.CloseHandle(h)
        return bool(ok) and code.value == 259                         # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def facefusion_processes():
    """Number of running processes whose command line contains facefusion.py (Linux /proc; none elsewhere)."""
    n, me = 0, os.getpid()
    if not os.path.isdir("/proc"):
        return 0
    for d in os.listdir("/proc"):
        if d.isdigit() and int(d) != me:
            try:
                with open("/proc/%s/cmdline" % d, "rb") as fh:
                    if b"facefusion.py" in fh.read():
                        n += 1
            except OSError:
                pass
    return n


def gpu_info():
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.used,memory.total", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=20)
        if r.returncode == 0 and r.stdout.strip():
            return [l.strip() for l in r.stdout.strip().splitlines()]
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def model_problems(models_dir, models):
    """(missing, malformed, stale) for a comma list of `name` or `name:crc`. A model needs BOTH `<name>.onnx` and `<name>.hash`, each present and non-empty; the .hash text must be 8 hex digits and,
    when a CRC is given, equal to it. (FaceFusion itself deletes a model whose .hash does not match, so a bad pair would cost a job.)"""
    missing, malformed, stale = [], [], []
    for item in [x for x in (models or "").split(",") if x]:
        name, _, crc = item.partition(":")
        if not NAME_RE.fullmatch(name) or (crc and not re.fullmatch(r"[0-9a-f]{8}", crc)):
            malformed.append(item[:40]); continue
        onnx, hfile = os.path.join(models_dir, name + ".onnx"), os.path.join(models_dir, name + ".hash")
        for f in (onnx, hfile):
            if not os.path.isfile(f) or os.path.getsize(f) == 0:
                missing.append(os.path.basename(f)); break
        else:
            try:
                with open(hfile, "r", encoding="utf-8", errors="replace") as fh:
                    text = fh.read().strip().lower()
            except OSError:
                missing.append(os.path.basename(hfile)); continue
            if not re.fullmatch(r"[0-9a-f]{8}", text):
                malformed.append(name + ".hash")
            elif crc and text != crc:
                stale.append(name)
    return missing, malformed, stale


# ---------------------------------------------------------------------------------------------- verbs
def cmd_preflight(a):
    problems = []
    ident = pod_identity()
    if ident != a.pod_id:
        problems.append("pod identity does not match the approved Pod")
    gpu = gpu_info()
    if gpu is None and not a.allow_no_gpu:
        problems.append("no GPU visible (nvidia-smi)")
    if not os.path.isfile(os.path.join(a.ff_dir, "facefusion.py")):
        problems.append("FaceFusion not found in the FaceFusion folder")
    if not os.path.isfile(a.ff_python):
        problems.append("FaceFusion python not found")
    missing, malformed, stale = model_problems(a.models_dir, a.models)
    if missing:
        problems.append("model files missing: " + ",".join(missing)[:200])
    if malformed:
        problems.append("model .hash files are not valid: " + ",".join(malformed)[:200])
    if stale:
        problems.append("model .hash files differ from the verified manifest: " + ",".join(stale)[:200])
    busy = facefusion_processes()
    running = 0
    jobs = os.path.join(os.path.abspath(a.root), "jobs")
    if os.path.isdir(jobs):
        for j in os.listdir(jobs):
            st = read_json(os.path.join(jobs, j, "state.json"), {})
            if st and not st.get("done") and alive(st.get("runner_pid")):
                running += 1
    if busy > running:                                      # FaceFusion processes that are not ours: another job is using the GPU
        problems.append("another FaceFusion process is running on this Pod")
    out({"ok": not problems, "problems": problems, "gpu": gpu, "facefusion_processes": busy, "our_running_jobs": running, "version": VERSION})


def cmd_receive(a):
    jd = job_dir(a.root, a.job_id); dest = os.path.join(jd, "in")
    expect = json.loads(a.expect)
    if not isinstance(expect, dict) or not expect or any(not NAME_RE.fullmatch(k) or not re.fullmatch(r"[0-9a-f]{64}", str(v)) for k, v in expect.items()):
        out({"ok": False, "error": "bad expectation"}); return
    os.makedirs(dest, exist_ok=True)
    data = sys.stdin.buffer.read()
    got, bad = {}, []
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tf:
            for m in tf:
                if not m.isreg() or m.name not in expect or m.size > MAX_FILE or m.name in got:
                    bad.append("rejected tar member"); continue
                tmp = os.path.join(dest, m.name + ".part")
                src = tf.extractfile(m)
                with open(tmp, "wb") as fh:
                    fh.write(src.read())
                if sha256_file(tmp) != expect[m.name]:
                    os.remove(tmp); bad.append("hash mismatch: " + m.name); continue
                os.replace(tmp, os.path.join(dest, m.name)); got[m.name] = True
    except (tarfile.TarError, OSError, EOFError) as exc:
        bad.append("bad stream: " + type(exc).__name__)
    missing = sorted(set(expect) - set(got))
    out({"ok": not bad and not missing, "received": sorted(got), "missing": missing, "problems": bad})


def _validate_spec(spec, root, jd):
    """Fail closed: only FaceFusion headless runs and the verify_swap check, paths confined to the job folder or the FaceFusion folder."""
    cwd = os.path.abspath(spec["cwd"])
    if not spec.get("passes") or len(spec["passes"]) > 2:
        raise ValueError("passes")
    for p in spec["passes"]:
        argv = p["argv"]
        if len(argv) < 4 or argv[1] != "facefusion.py" or argv[2] != "headless-run" or not all(isinstance(x, str) for x in argv):
            raise ValueError("pass argv is not a FaceFusion headless run")
    chk = spec.get("check")
    if chk and (len(chk["argv"]) < 4 or chk["argv"][1] != "-I" or not all(isinstance(x, str) for x in chk["argv"])):
        raise ValueError("check argv")
    allowed = (os.path.abspath(jd), cwd, os.path.abspath(root))
    for argv in [p["argv"] for p in spec["passes"]] + ([chk["argv"]] if chk else []):
        for x in argv[1:]:
            if os.path.isabs(x):                              # an absolute path must lie inside the job folder, the FaceFusion folder or the agent root
                ax = os.path.abspath(x)
                if not any(ax == r or ax.startswith(r + os.sep) for r in allowed):
                    raise ValueError("path outside the job folder")
    for k in ("output",):
        if os.path.isabs(spec[k]) or ".." in spec[k].replace("\\", "/").split("/"):
            raise ValueError("output path")
    return cwd


def cmd_start(a):
    jd = job_dir(a.root, a.job_id)
    spec = json.loads(sys.stdin.read())
    try:
        _validate_spec(spec, a.root, jd)
    except (ValueError, KeyError, TypeError) as exc:
        out({"started": False, "error": "invalid spec: %s" % exc}); return
    os.makedirs(os.path.join(jd, "out"), exist_ok=True); os.makedirs(os.path.join(jd, "tmp"), exist_ok=True)
    write_json(os.path.join(jd, "spec.json"), spec)
    write_json(os.path.join(jd, "state.json"), {"phase": "starting", "done": False, "runner_pid": None})
    kw = {"stdin": subprocess.DEVNULL, "stdout": open(os.path.join(jd, "agent.log"), "ab"), "stderr": subprocess.STDOUT}
    if os.name == "posix":
        kw["start_new_session"] = True
    else:
        kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "DETACHED_PROCESS", 0)
    p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "run", "--root", a.root, "--job-id", a.job_id], **kw)
    out({"started": True, "runner_pid": p.pid})


class GpuSampler(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True); self.stop_evt = threading.Event(); self.mem = None; self.util = None

    def run(self):
        while not self.stop_evt.wait(1.0):
            try:
                r = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,utilization.gpu", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5)
                for line in r.stdout.strip().splitlines():
                    m, u = [float(x) for x in line.split(",")]
                    self.mem = m if self.mem is None else max(self.mem, m); self.util = u if self.util is None else max(self.util, u)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                return


def _run_one(argv, cwd, timeout, state, jd, log_name):
    """Run argv (no shell) with a hard timeout; the whole process tree is killed on timeout. Returns (rc, tail, timed_out)."""
    logp = os.path.join(jd, log_name)
    with open(logp, "wb") as log:
        kw = {"cwd": cwd, "stdout": log, "stderr": subprocess.STDOUT, "stdin": subprocess.DEVNULL}
        if os.name == "posix":
            kw["start_new_session"] = True
        else:
            kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        proc = subprocess.Popen(argv, **kw)
        state["child_pid"] = proc.pid; write_json(os.path.join(jd, "state.json"), state)
        timed_out = False
        try:
            proc.wait(timeout=max(0.0, timeout))
        except subprocess.TimeoutExpired:
            timed_out = True; kill_tree(proc.pid); proc.wait()
    with open(logp, "rb") as fh:
        data = fh.read()
    return proc.returncode, data[-TAIL:].decode("utf-8", "replace").replace("\r", "\n"), timed_out


def cmd_run(a):
    jd = job_dir(a.root, a.job_id); sp = os.path.join(jd, "state.json")
    spec = read_json(os.path.join(jd, "spec.json")); st = {"phase": "starting", "done": False, "runner_pid": os.getpid(), "child_pid": None, "passes": []}
    write_json(sp, st)
    sampler = GpuSampler(); sampler.start()
    try:
        cwd = os.path.abspath(spec["cwd"]); end = time.monotonic() + float(spec["timeout_s"])
        for n, p in enumerate(spec["passes"], 1):
            st["phase"] = "pass%d" % n; write_json(sp, st)
            left = end - time.monotonic()
            if left <= 0:
                st["passes"].append({"rc": None, "tail": "", "timed_out": True}); break
            rc, tail, to = _run_one(p["argv"], cwd, left, st, jd, "pass%d.log" % n)
            outp = os.path.join(jd, p["out"])
            st["passes"].append({"rc": rc, "tail": tail, "timed_out": to, "out_ok": os.path.isfile(outp) and os.path.getsize(outp) > 0})
            if to or rc != 0 or not st["passes"][-1]["out_ok"]:
                break
        ok = len(st["passes"]) == len(spec["passes"]) and all((not x["timed_out"]) and x["rc"] == 0 and x["out_ok"] for x in st["passes"])
        st["render_ok"] = ok
        if ok and spec.get("check"):
            st["phase"] = "check"; write_json(sp, st)
            rc, tail, to = _run_one(spec["check"]["argv"], cwd, float(spec["check"].get("timeout_s", 120)), st, jd, "check.log")
            st["check"] = {"rc": rc, "tail": tail[-600:], "timed_out": to}
            ok = rc == 0 and not to
        st["ok"] = bool(ok)
        outp = os.path.join(jd, spec["output"])
        if ok:
            st["phase"] = "hashing"; write_json(sp, st)
            st["output_sha256"] = sha256_file(outp); st["output_size"] = os.path.getsize(outp)
    except BaseException as exc:                              # never die silently: the PC must see a final state
        st["ok"] = False; st["internal_error"] = type(exc).__name__
    finally:
        sampler.stop_evt.set()
        st["gpu_mem_peak_mib"], st["gpu_util_peak_pct"] = sampler.mem, sampler.util
        st["phase"] = "done"; st["done"] = True; st["child_pid"] = None
        write_json(sp, st)


def cmd_status(a):
    jd = job_dir(a.root, a.job_id)
    st = read_json(os.path.join(jd, "state.json"))
    if st is None:
        out({"phase": "none", "done": False}); return
    if not st.get("done") and not alive(st.get("runner_pid")) and st.get("runner_pid") is not None:
        st = dict(st, done=True, ok=False, internal_error="runner_died", phase="done")
    out(st)


def cmd_kill(a):
    jd = job_dir(a.root, a.job_id)
    st = read_json(os.path.join(jd, "state.json"), {}) or {}
    for key in ("child_pid", "runner_pid"):
        kill_tree(st.get(key))
    left = [k for k in ("child_pid", "runner_pid") if alive(st.get(k))]
    out({"killed": not left, "remaining": left})


def cmd_cleanup(a):
    jd = job_dir(a.root, a.job_id)
    import shutil
    existed = os.path.isdir(jd)
    shutil.rmtree(jd, ignore_errors=True)
    out({"removed": existed and not os.path.exists(jd), "exists": os.path.exists(jd)})


def cmd_hash(a):
    if not NAME_RE.fullmatch(a.file or "") or not os.path.isfile(os.path.join(os.path.abspath(a.root), a.file)):
        out({"ok": False, "error": "no such file in the agent root"}); return
    out({"ok": True, "sha256": sha256_file(os.path.join(os.path.abspath(a.root), a.file))})


def cmd_version(a):
    out({"version": VERSION, "sha256": sha256_file(os.path.abspath(__file__))})


def main(argv=None):
    ap = argparse.ArgumentParser(prog="pod_agent")
    ap.add_argument("verb", choices=["preflight", "receive", "start", "run", "status", "kill", "cleanup", "version", "hash"])
    ap.add_argument("--root", default=DEFAULT_ROOT); ap.add_argument("--job-id", default=None)
    ap.add_argument("--expect", default="{}"); ap.add_argument("--pod-id", default=""); ap.add_argument("--ff-dir", default=""); ap.add_argument("--ff-python", default="")
    ap.add_argument("--models-dir", default=""); ap.add_argument("--models", default=""); ap.add_argument("--allow-no-gpu", action="store_true"); ap.add_argument("--file", default="")
    a = ap.parse_args(argv)
    try:
        {"preflight": cmd_preflight, "receive": cmd_receive, "start": cmd_start, "run": cmd_run, "status": cmd_status, "kill": cmd_kill, "cleanup": cmd_cleanup, "version": cmd_version, "hash": cmd_hash}[a.verb](a)
    except ValueError as exc:
        out({"ok": False, "error": str(exc)[:120]}); return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
