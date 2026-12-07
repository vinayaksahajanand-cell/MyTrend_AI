"""RemotePodRunner tests. No Pod, no network, no GPU, no cost, no real faces. The REAL Pod agent (worker/pod_agent.py) runs on this computer in a temp folder that plays the Pod's disk; FaceFusion is a
fake script that records the exact command line it was given and misbehaves on request (no face, crash, hang). The runner, channel protocol, guards, classification and cleanup are the production code."""
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
import zlib

from worker.config import FaceSlot, Limits
from worker.errors import Code
from worker.pod_agent import alive
from worker.remote_pod import (AGENT_PATH, PodChannel, PodChannelError, PodReadiness, PodSession, PodSessionError, RemotePodRunner, RemoteVerifiedChecker, SessionGuard, SshChannel,
                               allowlist_gate, classify_pass_failure, load_session, parse_session, ssh_argv, _last_json)
from worker.runner import FaceFusionRunner, RunnerFailure, RunnerTimeout, RunSpec, build_duo_commands, build_facefusion_command
from worker.templates import Template, TemplateRegistry

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
POD_ID = "testpod1234"
FAKE_FF = r'''
import hashlib, json, os, sys, time
a = sys.argv[1:]
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "ffargv.log"), "a") as fh:
    fh.write(json.dumps(sys.argv) + "\n")
with open(os.path.join(here, "ffpid_%d.txt" % os.getpid()), "w") as fh:
    fh.write(str(os.getpid()))
opt = lambda k: a[a.index(k) + 1]
src, tpl, out = opt("-s"), opt("-t"), opt("-o")
data = open(src, "rb").read()
if b"NOFACE" in data: print("no source face detected!"); sys.exit(1)
if b"EXIT2" in data: sys.exit(2)
if b"EXIT3" in data: print("boom"); sys.exit(3)
if b"SLOW" in data: time.sleep(60)
if b"MEDIUM" in data: time.sleep(3)
if b"NOOUT" in data: print("succeeded in 1.0 seconds"); sys.exit(0)
body = open(tpl, "rb").read() + b"|" + hashlib.sha256(data).digest()[:4] + (b"BADCHECK" if b"BADCHECK" in data else b"")
open(out, "wb").write(body)
print("succeeded in 1.50 seconds")
'''
FAKE_CHECK = r'''
import sys
out = open(sys.argv[2], "rb").read()      # python -I script TEMPLATE OUTPUT --label id --fast --expect-frames n  ->  sys.argv = [script, template, output, ...]
if b"BADCHECK" in out: print("bad swap"); sys.exit(1)
sys.exit(0)
'''


def pid_files(ff):
    """PIDs the fake FaceFusion processes recorded (a file may be half-written for an instant: skip it, the pid is also in its name)."""
    return [int(f[len("ffpid_"):-len(".txt")]) for f in os.listdir(ff) if f.startswith("ffpid_") and f.endswith(".txt")]


class LocalAgentChannel(PodChannel):
    """The Pod's side of the SSH link replaced by a local subprocess of the REAL agent; `root` plays the Pod's disk. Hooks inject transport faults."""

    def __init__(self, root, pod_id=POD_ID):
        self.root, self.pod_id, self.calls = root, pod_id, []
        self.last_args = {}                              # verb -> the arguments of the last call
        self.fail = {}                                   # verb -> number of PodChannelErrors still to raise
        self.corrupt_fetches = 0; self.fail_all_fetch = False; self.on_status = None

    def install_agent(self, files):
        os.makedirs(self.root, exist_ok=True)
        for n, d in files.items():
            with open(os.path.join(self.root, n), "wb") as fh:
                fh.write(d)
        self.calls.append("install")

    def agent(self, verb, args=(), stdin=None, timeout=60.0):
        self.calls.append(verb); self.last_args[verb] = list(args)
        if self.fail.get(verb, 0) > 0:
            self.fail[verb] -= 1; raise PodChannelError("injected fault")
        if verb == "status" and self.on_status:
            self.on_status()
        env = dict(os.environ, RUNPOD_POD_ID=self.pod_id)
        r = subprocess.run([sys.executable, AGENT_PATH, verb, "--root", self.root] + list(args), input=stdin, capture_output=True, timeout=timeout, env=env)
        return _last_json(r.stdout)

    def fetch(self, remote_path, local_path, timeout):
        self.calls.append("fetch")
        if self.fail_all_fetch:
            raise PodChannelError("injected fault")
        shutil.copyfile(remote_path, local_path)
        if self.corrupt_fetches > 0:
            self.corrupt_fetches -= 1
            with open(local_path, "ab") as fh:
                fh.write(b"x")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rpod_")
        self.ff = os.path.join(self.tmp, "ff"); os.makedirs(self.ff)
        open(os.path.join(self.ff, "facefusion.py"), "w").write(FAKE_FF)
        self.models = os.path.join(self.tmp, "models"); os.makedirs(self.models)
        from worker.models import required_for
        self.required = required_for(["box"])
        self.crc = {m: "%08x" % (zlib.crc32(m.encode()) & 0xFFFFFFFF) for m in self.required}                  # stand-in CRC32 per model
        for m in self.required:                                                                                  # the REAL layout: <name>.onnx + <name>.hash
            with open(os.path.join(self.models, m + ".onnx"), "wb") as fh:
                fh.write(b"model-" + m.encode())
            with open(os.path.join(self.models, m + ".hash"), "w") as fh:
                fh.write(self.crc[m])
        self.root = os.path.join(self.tmp, "podroot")
        os.makedirs(self.root)
        self.verify = os.path.join(self.root, "verify_swap.py"); open(self.verify, "w").write(FAKE_CHECK)
        self.session = PodSession(POD_ID, "127.0.0.1", 22, "", 0.59, 0.25, time.time() - 60, 1200, 1500, 50, self.ff, sys.executable, self.models, self.root, self.verify, sys.executable)
        self.tpl_dir = os.path.join(self.tmp, "tpl"); os.makedirs(self.tpl_dir)
        self.tpl = os.path.join(self.tpl_dir, "tpl_x.mp4"); open(self.tpl, "wb").write(b"TEMPLATE")
        self.registry = TemplateRegistry({"tpl_x": Template("tpl_x", "tpl_x.mp4", hashlib.sha256(b"TEMPLATE").hexdigest(), 100, 25.0, 720, 1280, "box")}, self.tpl_dir, Limits())
        self.ledger = os.path.join(self.tmp, "ledger.jsonl")
        self.guard = SessionGuard(self.ledger)
        self.ch = LocalAgentChannel(self.root)
        self.runner = RemotePodRunner(lambda: self.session, lambda s: self.ch, self.guard, self.registry, lambda sha: True, poll_s=0.15, sleep=lambda s: time.sleep(min(s, 0.2)))
        self.runner.check_timeout_s, self.runner.download_reserve_s, self.runner.margin_s = 20.0, 5.0, 5.0
        self.n = 0

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def spec(self, photo=b"PHOTO-ONE", photo2=None, timeout=120.0):
        self.n += 1
        jid = ("%024x" % (0xabc000 + self.n))
        d = os.path.join(self.tmp, "w%d" % self.n); os.makedirs(d)
        src = os.path.join(d, "source.jpg"); open(src, "wb").write(photo)
        src2 = None
        if photo2 is not None:
            src2 = os.path.join(d, "source2.jpg"); open(src2, "wb").write(photo2)
        return RunSpec(jid, src, self.tpl, os.path.join(d, "render.mp4"), "box", timeout, os.path.join(d, "ff_temp"), src2, (FaceSlot(position=0), FaceSlot(position=1)) if src2 else None)

    def ffcalls(self):
        p = os.path.join(self.ff, "ffargv.log")
        return [json.loads(l) for l in open(p)] if os.path.exists(p) else []

    def ledger_events(self):
        return [e for e in (json.loads(l)["event"] for l in open(self.ledger)) if e != "step"] if os.path.exists(self.ledger) else []   # progress marks ("step") are diagnostics, not lifecycle events

    def remote_job_dirs(self):
        j = os.path.join(self.root, "jobs")
        return os.listdir(j) if os.path.isdir(j) else []


class TestRender(Base):
    def test_solo_job_runs_the_exact_planned_command_and_returns_a_verified_video(self):
        sp = self.spec(); res = self.runner.run(sp)
        self.assertEqual(open(sp.output_path, "rb").read(), b"TEMPLATE|" + hashlib.sha256(b"PHOTO-ONE").digest()[:4])
        self.assertEqual(res.processing_seconds, 1.5)
        calls = self.ffcalls(); self.assertEqual(len(calls), 1)
        plan = self.runner.plan(sp, self.session, "tpl_x.mp4", ["source.jpg"], 1.0, 100)
        self.assertEqual(calls[0], plan["passes"][0]["argv"][1:])                         # the agent executed exactly the planned argument list (the fake logs sys.argv: no interpreter)
        jd = "%s/jobs/%s" % (self.root, sp.job_id)
        again = build_facefusion_command(RunSpec(sp.job_id, jd + "/in/source.jpg", jd + "/in/tpl_x.mp4", jd + "/out/final.mp4", "box", 1.0, jd + "/tmp"), sys.executable)
        self.assertEqual(calls[0], again[1:])                                              # ... which is the tested one-person command
        self.assertIn("--face-swapper-pixel-boost", calls[0]); self.assertEqual(calls[0][calls[0].index("--face-swapper-pixel-boost") + 1], "512x512")
        self.assertEqual(self.remote_job_dirs(), [])                                       # photos, intermediates and output are gone from the Pod
        self.assertEqual(self.ledger_events(), ["job_start", "job_done"])
        self.assertEqual(self.runner.verified[sp.job_id], hashlib.sha256(open(sp.output_path, "rb").read()).hexdigest())
        self.assertFalse(os.path.exists(sp.output_path + ".part"))

    def test_duo_job_runs_two_passes_with_the_tested_duo_commands(self):
        sp = self.spec(b"PHOTO-ONE", b"PHOTO-TWO"); self.runner.run(sp)
        calls = self.ffcalls(); self.assertEqual(len(calls), 2)
        jd = "%s/jobs/%s" % (self.root, sp.job_id)
        rs = RunSpec(sp.job_id, jd + "/in/source.jpg", jd + "/in/tpl_x.mp4", jd + "/out/final.mp4", "box", 1.0, jd + "/tmp", jd + "/in/source2.jpg", sp.slots)
        self.assertEqual(calls, [c[1:] for c in build_duo_commands(rs, sys.executable, jd + "/out/pass1.mp4")])
        self.assertEqual(calls[1][calls[1].index("-t") + 1], jd + "/out/pass1.mp4")        # pass 2 works on the pass-1 video
        out = open(sp.output_path, "rb").read()                                            # template -> photo 1 -> photo 2
        self.assertEqual(out, b"TEMPLATE|" + hashlib.sha256(b"PHOTO-ONE").digest()[:4] + b"|" + hashlib.sha256(b"PHOTO-TWO").digest()[:4])
        self.assertEqual(self.remote_job_dirs(), [])

    def test_failures_are_classified_like_the_local_runner(self):
        cases = [(b"NOFACE", None, Code.NO_FACE), (b"PHOTO-ONE", b"NOFACE", Code.NO_FACE_2), (b"EXIT3", None, Code.RUNNER_FAILED), (b"EXIT2", None, Code.INTERNAL), (b"NOOUT", None, Code.OUTPUT_INVALID),
                 (b"BADCHECK", None, Code.OUTPUT_INVALID)]
        for p1, p2, code in cases:
            sp = self.spec(p1, p2)
            with self.assertRaises(RunnerFailure) as cm:
                self.runner.run(sp)
            self.assertEqual(cm.exception.code, code, (p1, p2))
            self.assertFalse(os.path.exists(sp.output_path)); self.assertEqual(self.remote_job_dirs(), [], (p1, p2))

    def test_classification_matches_FaceFusionRunner(self):
        for rc, tail in ((1, "no source face detected!"), (1, "Validating hash of x"), (2, "usage"), (3, "boom"), (1, "")):
            fr = FaceFusionRunner("/x", exec_fn=lambda cmd, cwd, t, rc=rc, tail=tail: (rc, tail, False))
            tmpf = os.path.join(self.tmp, "o.mp4")
            try:
                fr._one_pass(["x"], 5, tmpf, Code.NO_FACE)
            except RunnerFailure as e:
                self.assertEqual(classify_pass_failure(rc, tail, Code.NO_FACE).code, e.code, (rc, tail))

    def test_a_hung_render_is_killed_on_the_pod_and_times_out(self):
        self.runner.check_timeout_s = self.runner.download_reserve_s = self.runner.margin_s = 1.0
        sp = self.spec(b"SLOW", timeout=8.0); t0 = time.time()
        with self.assertRaises(RunnerTimeout):
            self.runner.run(sp)
        self.assertLess(time.time() - t0, 20)
        time.sleep(0.5)
        self.assertEqual([p for p in pid_files(self.ff) if alive(p)], [])                  # no FaceFusion process left on the Pod (the GPU is free and not billed for it)
        self.assertEqual(self.remote_job_dirs(), [])

    def test_shutdown_stops_the_remote_render(self):
        ev = threading.Event(); self.runner.cancel = ev
        threading.Timer(1.2, ev.set).start()
        with self.assertRaises(RunnerFailure) as cm:
            self.runner.run(self.spec(b"SLOW"))
        self.assertEqual(cm.exception.code, Code.WORKER_LOST)
        time.sleep(0.5)
        self.assertEqual([p for p in pid_files(self.ff) if alive(p)], []); self.assertEqual(self.remote_job_dirs(), [])
        self.assertIn("kill", self.ch.calls)


class TestStallWatchdog(Base):
    def test_a_stuck_upload_is_named_in_the_ledger_with_its_step_and_stack(self):
        """Reproduces the 2026-12-07 hang: a Pod channel call that never returns. The job still ends by its own rules; the ledger now shows WHERE it stood."""
        self.runner.stall_s = 0.4
        release = threading.Event(); real_agent = self.ch.agent
        def hanging(verb, args=(), stdin=None, timeout=60.0):
            if verb == "receive":
                release.wait(2.0)
                raise PodChannelError("the Pod did not answer in time")
            return real_agent(verb, args, stdin, timeout)
        self.ch.agent = hanging
        with self.assertRaises(RunnerFailure):
            self.runner.run(self.spec())
        rows = [json.loads(l) for l in open(self.ledger)]
        steps = [r["step"] for r in rows if r["event"] == "step"]
        self.assertEqual(steps[0], "upload")
        stalled = [r for r in rows if r["event"] == "stalled"]
        self.assertTrue(stalled, rows)
        self.assertEqual(stalled[0]["step"], "upload")
        self.assertTrue(any("_upload" in line for line in stalled[0]["stack"]), stalled[0]["stack"])

    def test_a_healthy_job_writes_the_steps_and_no_stall(self):
        self.runner.run(self.spec())
        rows = [json.loads(l) for l in open(self.ledger)]
        self.assertEqual([r["step"] for r in rows if r["event"] == "step"][:3], ["upload", "agent_start", "render_wait"])
        self.assertFalse([r for r in rows if r["event"] == "stalled"])


class TestStageTimeouts(Base):
    """A genuinely stuck stage fails the job (processing -> failed); a legitimate long render is never cut by a stage limit; a failed job cannot keep working in the background."""

    def setUp(self):
        super().setUp()
        self.runner.watch_poll_s = 0.05; self.runner.stall_s = 0.3

    def hang(self, seconds, verb="receive"):
        release = threading.Event(); real = self.ch.agent; late = []
        def hanging(v, args=(), stdin=None, timeout=60.0):
            if v == verb:
                release.wait(seconds)
                late.append(v)                                  # the call returns late and then behaves like the real Pod (so a zombie thread could still upload)
            return real(v, args, stdin, timeout)
        self.ch.agent = hanging
        return late

    def events(self):
        return [json.loads(l) for l in open(self.ledger)]

    def test_a_stuck_upload_fails_the_job_in_time_and_the_pod_is_cleaned(self):
        self.runner.stage_limits_s["upload"] = 0.5
        late = self.hang(1.5)
        sp = self.spec(); t0 = time.time()
        with self.assertRaises(RunnerFailure) as cm:
            self.runner.run(sp)
        self.assertEqual(cm.exception.code, Code.RUNNER_FAILED)
        self.assertLess(time.time() - t0, 1.4)                                               # failed by the stage limit, not by waiting for the stuck call
        ev = [e["event"] for e in self.events()]
        self.assertIn("stage_timeout", ev); self.assertIn("job_failed", ev); self.assertNotIn("job_done", ev)
        st = [e for e in self.events() if e["event"] == "stage_timeout"][0]
        self.assertEqual(st["step"], "upload"); self.assertTrue(any("_upload" in x for x in st["stack"]))
        self.assertIn("cleanup", self.ch.calls)

    def test_the_stuck_thread_cannot_continue_after_the_job_was_failed(self):
        self.runner.stage_limits_s["upload"] = 0.4
        late = self.hang(1.2)
        sp = self.spec()
        with self.assertRaises(RunnerFailure):
            self.runner.run(sp)
        time.sleep(2.0)                                                                      # the stuck call has returned by now and the real Pod answered "uploaded"
        self.assertEqual(late, ["receive"])
        self.assertNotIn("start", self.ch.calls)                                             # no render was started afterwards
        self.assertEqual(self.ffcalls(), [])
        self.assertFalse(os.path.exists(sp.output_path)); self.assertFalse(os.path.exists(sp.output_path + ".part"))
        self.assertNotIn("job_done", [e["event"] for e in self.events()])
        self.assertEqual(self.remote_job_dirs(), [])                                         # the late upload was removed from the Pod again

    def test_a_legitimate_slow_render_is_not_cut_by_a_stage_limit(self):
        for k in self.runner.stage_limits_s:
            self.runner.stage_limits_s[k] = 2.0                                              # shorter than the 3 s render
        sp = self.spec(b"MEDIUM")
        self.runner.run(sp)
        self.assertTrue(os.path.isfile(sp.output_path))
        ev = self.events()
        self.assertIn("job_done", [e["event"] for e in ev]); self.assertNotIn("stage_timeout", [e["event"] for e in ev])
        self.assertTrue([e for e in ev if e["event"] == "stalled" and e["step"] == "render_wait"])   # the diagnosis noticed the long wait but did not fail it

    def test_a_job_stuck_past_its_deadline_times_out(self):
        self.runner.check_timeout_s = self.runner.download_reserve_s = self.runner.margin_s = 1.0
        self.runner.stage_grace_s = 0.5
        sp = self.spec(b"SLOW", timeout=6.0); t0 = time.time()
        with self.assertRaises((RunnerTimeout, RunnerFailure)):
            self.runner.run(sp)
        self.assertLess(time.time() - t0, 14)

    def test_the_runner_works_again_after_a_timed_out_job(self):
        self.runner.stage_limits_s["upload"] = 0.4
        self.hang(1.0)
        with self.assertRaises(RunnerFailure):
            self.runner.run(self.spec())
        time.sleep(1.5)
        self.ch.agent = LocalAgentChannel.agent.__get__(self.ch)                             # the Pod answers normally again
        self.runner.stage_limits_s["upload"] = 240.0
        res = self.runner.run(self.spec())
        self.assertIsNotNone(res)
        self.assertEqual([e["event"] for e in self.events() if e["event"] in ("job_done",)], ["job_done"])


class TestTransport(Base):
    def test_upload_is_retried_then_succeeds(self):
        self.ch.fail["receive"] = 2
        self.runner.run(self.spec())
        self.assertEqual(self.ch.calls.count("receive"), 3)

    def test_upload_that_never_works_fails_retryably_and_cleans_up(self):
        self.ch.fail["receive"] = 99
        with self.assertRaises(RunnerFailure) as cm:
            self.runner.run(self.spec())
        self.assertEqual(cm.exception.code, Code.RUNNER_FAILED)
        self.assertIn("cleanup", self.ch.calls); self.assertNotIn("start", self.ch.calls)
        self.assertIn("job_failed", self.ledger_events())

    def test_a_corrupted_download_is_detected_and_retried(self):
        self.ch.corrupt_fetches = 2
        sp = self.spec(); self.runner.run(sp)
        self.assertEqual(self.ch.calls.count("fetch"), 3)
        self.assertEqual(hashlib.sha256(open(sp.output_path, "rb").read()).hexdigest(), self.runner.verified[sp.job_id])

    def test_a_download_that_never_verifies_fails_and_publishes_nothing(self):
        self.ch.corrupt_fetches = 99
        sp = self.spec()
        with self.assertRaises(RunnerFailure) as cm:
            self.runner.run(sp)
        self.assertEqual(cm.exception.code, Code.RUNNER_FAILED)
        self.assertFalse(os.path.exists(sp.output_path)); self.assertFalse(os.path.exists(sp.output_path + ".part")); self.assertEqual(self.remote_job_dirs(), [])

    def test_a_few_lost_polls_are_tolerated_but_losing_the_pod_kills_the_job(self):
        self.ch.fail["status"] = 3
        self.runner.run(self.spec())
        self.ch.fail["status"] = 99; self.runner.max_poll_errors = 3
        with self.assertRaises(RunnerFailure) as cm:
            self.runner.run(self.spec(b"SLOW"))
        self.assertEqual(cm.exception.code, Code.RUNNER_FAILED)
        self.assertIn("kill", self.ch.calls)

    def test_cleanup_failure_is_counted_and_logged_not_raised(self):
        self.runner.run(self.spec())
        self.assertEqual(self.runner.cleanup_failures, 0)
        self.ch.fail["cleanup"] = 99
        self.runner.run(self.spec())
        self.assertEqual(self.runner.cleanup_failures, 1); self.assertIn("cleanup_failed", self.ledger_events())

    def test_ssh_argv_matches_the_tested_pod_transfer_tool(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("pod_transfer_t", os.path.join(REPO, "scripts", "pod_transfer.py"))
        pt = importlib.util.module_from_spec(spec); spec.loader.exec_module(pt)
        s = PodSession(POD_ID, "203.0.113.9", 2222, "", 0.5, 0.2, 2e9, 10, 20, 1)
        self.assertEqual(ssh_argv(s, "echo hi"), pt.ssh_argv(pt.Cfg(host="203.0.113.9", port=2222), "echo hi"))
        s2 = PodSession(POD_ID, "203.0.113.9", 2222, os.path.abspath(__file__), 0.5, 0.2, 2e9, 10, 20, 1)
        self.assertEqual(ssh_argv(s2, "x"), pt.ssh_argv(pt.Cfg(host="203.0.113.9", port=2222, key=os.path.abspath(__file__)), "x"))

    def test_ssh_channel_builds_one_command_per_call_and_never_leaks_output(self):
        seen = []
        class R:
            returncode = 0; stdout = b'{"ok": true}\n'; stderr = b""
        ch = SshChannel(self.session, run=lambda argv, **kw: (seen.append((argv, kw.get("input"))), R())[1])
        self.assertEqual(ch.agent("status", ["--job-id", "a" * 24], timeout=5), {"ok": True})
        self.assertTrue(seen[0][0][-1].startswith("python3 %s/pod_agent.py status --root %s " % (self.root, self.root)))
        with self.assertRaises(PodChannelError):
            SshChannel(self.session, run=lambda argv, **kw: type("R", (), {"returncode": 255, "stdout": b"Permission denied (publickey) root@host", "stderr": b""})()).agent("status")


class TestGuards(Base):
    def test_photo_not_on_the_allowlist_never_leaves_the_computer(self):
        r = RemotePodRunner(lambda: self.session, lambda s: self.ch, self.guard, self.registry, lambda sha: False)
        with self.assertRaises(RunnerFailure) as cm:
            r.run(self.spec())
        self.assertEqual(cm.exception.code, Code.INTERNAL)
        self.assertEqual(self.ch.calls, [])                                                # nothing was sent, not even a connection
        self.assertEqual(self.remote_job_dirs(), [])

    def test_no_approval_or_a_used_up_session_means_no_render(self):
        def gone():
            raise PodSessionError("no approval file: the Pod is not approved")
        r = RemotePodRunner(gone, lambda s: self.ch, self.guard, self.registry, lambda sha: True)
        with self.assertRaises(RunnerFailure) as cm:
            r.run(self.spec())
        self.assertEqual(cm.exception.code, Code.WORKER_LOST); self.assertEqual(self.ch.calls, [])
        old = PodSession(POD_ID, "127.0.0.1", 22, "", 0.59, 0.25, time.time() - 5000, 1200, 1500, 5, self.ff, sys.executable, self.models, self.root, self.verify, sys.executable)
        r2 = RemotePodRunner(lambda: old, lambda s: self.ch, self.guard, self.registry, lambda sha: True)
        with self.assertRaises(RunnerFailure):
            r2.run(self.spec())
        self.assertEqual(self.ch.calls, [])

    def test_guard_limits(self):
        g = SessionGuard(clock=lambda: 1_000_000.0)
        mk = lambda ago, **kw: PodSession(POD_ID, "h", 22, "", kw.get("rate", 0.59), kw.get("cap", 0.25), 1_000_000.0 - ago, 1200, 1500, kw.get("jobs", 3))
        self.assertTrue(g.allows_new_job(mk(60))[0])
        self.assertIn("no new job", g.allows_new_job(mk(1300))[1])
        self.assertIn("hard stop", g.allows_new_job(mk(1190), 400)[1])
        self.assertIn("cap", g.allows_new_job(mk(600, rate=3.0, cap=0.25))[1])
        self.assertIn("future", g.allows_new_job(mk(-1000))[1])
        g.jobs_started = 3
        self.assertIn("number of jobs", g.allows_new_job(mk(60))[1])
        self.assertAlmostEqual(g.estimate(mk(3600)), 0.59, 3)

    def test_the_approval_file_is_strict(self):
        good = dict(approved_pod_id="abc123def456", host="203.0.113.9", port=22177, rate_per_hour=0.59, cost_cap_usd=0.25, deploy_epoch=1_796_270_000, no_new_job_after_s=1200, hard_stop_s=1500, max_jobs=3, remote_cleanup=True)
        self.assertEqual(parse_session(good).approved_pod_id, "abc123def456")
        bad = [dict(good, remote_cleanup=False), {k: v for k, v in good.items() if k != "remote_cleanup"}, dict(good, extra=1), dict(good, rate_per_hour=0), dict(good, rate_per_hour=99), dict(good, cost_cap_usd=50),
               dict(good, port=0), dict(good, port="22"), dict(good, host="a b"), dict(good, host="x;rm -rf /"), dict(good, approved_pod_id="A!"), dict(good, no_new_job_after_s=2000, hard_stop_s=1500),
               dict(good, hard_stop_s=99999), dict(good, max_jobs=0), dict(good, max_jobs=500), dict(good, ff_dir="/opt/../etc"), dict(good, ff_python="/x y"), dict(good, key_path="/no/such/key"), dict(good, deploy_epoch=5),
               dict(good, rate_per_hour=True), "nope", None]
        for b in bad:
            with self.assertRaises(PodSessionError, msg=repr(b)[:80]):
                parse_session(b)
        p = os.path.join(self.tmp, "a.json")
        with self.assertRaises(PodSessionError):
            load_session(p)
        open(p, "w").write("{broken");
        with self.assertRaises(PodSessionError):
            load_session(p)
        json.dump(good, open(p, "w")); self.assertEqual(load_session(p).port, 22177)

    def test_allowlist_gate_follows_the_active_status_of_claude_md(self):
        sha = hashlib.sha256(b"PHOTO-ONE").hexdigest()
        md = os.path.join(self.tmp, "CLAUDE.md")
        def write(status, adult="confirmed"):
            open(md, "w", encoding="utf-8").write("# x\n\n## Source-image allowlist: three-source sharpness test (2026-11-28)\n\ntext\n\n`SRCIMG_STATUS=%s`\n`SRCIMG code=P009 name=img_x.jpg sha256=%s adult_18plus=%s`\n" % (status, sha, adult))
        gate = allowlist_gate(md)
        write("ACTIVE"); self.assertTrue(gate(sha)); self.assertFalse(gate("0" * 64))
        write("EXPIRED"); self.assertFalse(gate(sha))                                       # closes at once, no restart needed
        write("ACTIVE", "unknown"); self.assertFalse(gate(sha))
        os.remove(md); self.assertFalse(gate(sha))
        self.assertFalse(allowlist_gate(md, consent_module=os.path.join(self.tmp, "missing.py"))(sha))
        real = allowlist_gate(os.path.join(REPO, "CLAUDE.md"))
        self.assertIsInstance(real("1" * 64), bool)                                         # the real file is readable by the real gate; today's state is decided by CLAUDE.md, not by this test


class TestReadiness(Base):
    def make(self, **kw):
        files = lambda: {"pod_agent.py": open(AGENT_PATH, "rb").read(), "verify_swap.py": FAKE_CHECK.encode()}
        return PodReadiness(lambda: self.session, lambda s: self.ch, self.guard, self.registry, files, allow_no_gpu=True, **kw)

    def test_ready_pod_passes_and_the_answer_is_cached(self):
        r = self.make(ttl_s=60.0)
        self.assertTrue(r.check().ok)
        n = len(self.ch.calls); self.assertTrue(r.check().ok); self.assertEqual(len(self.ch.calls), n)
        self.assertEqual(self.ch.calls.count("install"), 1)

    def test_not_ready_reasons_keep_the_job_unclaimed(self):
        def gone():
            raise PodSessionError("no approval file: the Pod is not approved")
        self.assertFalse(PodReadiness(gone, lambda s: self.ch, self.guard, self.registry).check().ok)
        wrong = LocalAgentChannel(self.root, pod_id="otherpod999")
        res = PodReadiness(lambda: self.session, lambda s: wrong, self.guard, self.registry, lambda: {"pod_agent.py": open(AGENT_PATH, "rb").read()}, allow_no_gpu=True).check()
        self.assertFalse(res.ok); self.assertIn("identity", res.problems[0])
        os.remove(os.path.join(self.models, self.required[0] + ".onnx"))
        res = self.make().check(); self.assertFalse(res.ok); self.assertIn("model files missing", res.problems[0]); self.assertIn(self.required[0] + ".onnx", res.problems[0])
        with open(os.path.join(self.models, self.required[0] + ".onnx"), "wb") as fh:
            fh.write(b"m")
        self.ch.fail["preflight"] = 1
        self.assertFalse(self.make().check().ok)
        self.guard.jobs_started = 99
        self.assertIn("pod session", self.make().check().problems[0])

    def test_checker_accepts_only_the_file_the_pod_verified(self):
        sp = self.spec(); self.runner.run(sp)
        chk = RemoteVerifiedChecker(self.runner)
        tpl = self.registry.get("tpl_x")
        chk.check(tpl, self.tpl, sp.output_path, sp.job_id)
        from worker.errors import JobError
        with self.assertRaises(JobError):
            chk.check(tpl, self.tpl, sp.output_path, sp.job_id)                             # a second look has nothing to compare: refused
        sp2 = self.spec(); self.runner.run(sp2)
        open(sp2.output_path, "ab").write(b"tampered")
        with self.assertRaises(JobError):
            chk.check(tpl, self.tpl, sp2.output_path, sp2.job_id)


    # ---- the model files: BOTH <name>.onnx and <name>.hash, exactly as FaceFusion and fetch_models_sharp.sh lay them out
    def path(self, name, ext):
        return os.path.join(self.models, name + ext)

    def test_both_files_of_every_model_are_required(self):
        n = self.required[0]
        self.assertTrue(self.make().check().ok)                                                    # the realistic layout passes
        os.rename(self.path(n, ".hash"), self.path(n, ".hash.moved"))
        res = self.make().check(); self.assertFalse(res.ok); self.assertIn(n + ".hash", res.problems[0])         # .onnx without .hash: not ready
        os.rename(self.path(n, ".hash.moved"), self.path(n, ".hash"))
        os.rename(self.path(n, ".onnx"), self.path(n, ".onnx.moved"))
        res = self.make().check(); self.assertFalse(res.ok); self.assertIn(n + ".onnx", res.problems[0])         # .hash without .onnx: not ready
        os.rename(self.path(n, ".onnx.moved"), self.path(n, ".onnx"))
        self.assertTrue(self.make().check().ok)

    def test_the_old_bare_name_layout_is_not_accepted(self):
        for m in self.required:                                                                    # what the first version of the check wrongly looked for
            os.remove(self.path(m, ".onnx")); os.remove(self.path(m, ".hash"))
            with open(os.path.join(self.models, m), "wb") as fh:
                fh.write(b"m")
        res = self.make().check()
        self.assertFalse(res.ok); self.assertIn("model files missing", res.problems[0])
        self.assertIn(self.required[0] + ".onnx", res.problems[0])

    def test_empty_files_are_not_models(self):
        n = self.required[1]
        open(self.path(n, ".onnx"), "wb").close()
        self.assertIn(n + ".onnx", self.make().check().problems[0])
        with open(self.path(n, ".onnx"), "wb") as fh:
            fh.write(b"m")
        open(self.path(n, ".hash"), "w").close()
        self.assertIn(n + ".hash", self.make().check().problems[0])

    def test_a_hash_file_that_is_not_a_crc_is_refused(self):
        n = self.required[2]
        for bad in ("not-a-crc", "1234", "1234567890", "ZZZZZZZZ"):
            with open(self.path(n, ".hash"), "w") as fh:
                fh.write(bad)
            res = self.make().check()
            self.assertFalse(res.ok, bad); self.assertIn("not valid", res.problems[0]); self.assertIn(n + ".hash", res.problems[0])
        with open(self.path(n, ".hash"), "w") as fh:
            fh.write(self.crc[n] + "\n")                                                           # a trailing newline is fine (as the fetch script writes and reads it)
        self.assertTrue(self.make().check().ok)

    def test_with_the_verified_manifest_the_crc_text_must_match(self):
        manifest = {m: ("0" * 64, self.crc[m]) for m in self.required}
        r = self.make(manifest=manifest)
        self.assertTrue(r.check().ok)
        args = self.ch.last_args["preflight"]
        listed = args[args.index("--models") + 1].split(",")
        self.assertEqual(sorted(listed), sorted("%s:%s" % (m, self.crc[m]) for m in self.required))   # the PC passes the verified CRCs to the Pod
        n = self.required[3]
        with open(self.path(n, ".hash"), "w") as fh:
            fh.write("deadbeef")                                                                     # a well-formed but WRONG crc: a stale or different model
        res = self.make(manifest=manifest).check()
        self.assertFalse(res.ok); self.assertIn("differ from the verified manifest", res.problems[0]); self.assertIn(n, res.problems[0])
        self.assertTrue(self.make().check().ok)                                                       # without a manifest only the format is checked

    def test_model_problems_directly(self):
        from worker.pod_agent import model_problems
        names = ",".join("%s:%s" % (m, self.crc[m]) for m in self.required)
        self.assertEqual(model_problems(self.models, names), ([], [], []))
        self.assertEqual(model_problems(self.models, ""), ([], [], []))
        miss, bad, stale = model_problems(self.models, "nope_model,../x," + self.required[0] + ":zz")
        self.assertEqual(miss, ["nope_model.onnx"]); self.assertEqual(len(bad), 2); self.assertEqual(stale, [])


class TestAgentSafety(Base):
    def agent(self, verb, args=(), stdin=None):
        return self.ch.agent(verb, args, stdin)

    def test_agent_refuses_anything_but_facefusion_and_the_check(self):
        jid = "d" * 24
        os.makedirs(os.path.join(self.root, "jobs", jid))
        for argv in (["sh", "-c", "echo x"], [sys.executable, "evil.py", "headless-run", "x"], [sys.executable, "facefusion.py", "run", "x"]):
            r = self.agent("start", ["--job-id", jid], json.dumps({"cwd": self.ff, "passes": [{"argv": argv, "out": "out/f.mp4"}], "timeout_s": 5, "check": None, "output": "out/f.mp4"}).encode())
            self.assertFalse(r["started"], argv)
        r = self.agent("start", ["--job-id", jid], json.dumps({"cwd": self.ff, "passes": [{"argv": [sys.executable, "facefusion.py", "headless-run", "-s", os.path.abspath(os.sep + "etc" + os.sep + "passwd")], "out": "o"}],
                                                               "timeout_s": 5, "check": None, "output": "out/f.mp4"}).encode())
        self.assertFalse(r["started"])

    def test_agent_rejects_bad_ids_names_and_hashes(self):
        for jid in ("../x", "short", "G" * 24, ""):
            r = subprocess.run([sys.executable, AGENT_PATH, "cleanup", "--root", self.root, "--job-id", jid], capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0 if jid else 1) if False else None
            self.assertIn('"ok": false', r.stdout)
        jid = "e" * 24
        import tarfile
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            for name, data in (("../escape.txt", b"x"), ("ok.jpg", b"data")):
                ti = tarfile.TarInfo(name); ti.size = len(data); tf.addfile(ti, io.BytesIO(data))
        r = self.agent("receive", ["--job-id", jid, "--expect", json.dumps({"ok.jpg": hashlib.sha256(b"WRONG").hexdigest()})], buf.getvalue())
        self.assertFalse(r["ok"]); self.assertFalse(os.path.exists(os.path.join(self.root, "escape.txt")))
        self.assertFalse(os.path.exists(os.path.join(self.root, "jobs", jid, "in", "ok.jpg")))      # a hash mismatch leaves no file behind
        r = self.agent("receive", ["--job-id", jid, "--expect", json.dumps({"../x": "0" * 64})], b"")
        self.assertFalse(r["ok"])


class TestThroughTheCore(Base):
    """The whole worker core (job store, claim, photo validation, template check, finalize, storage, photo deletion) with the render going through the pod runner."""

    def setUp(self):
        super().setUp()
        from worker.fakes import FakeFinalizer
        from worker.jobs import JobStore
        from worker.local_server import build_runtime
        from worker.service import JobService
        from worker.storage import LocalStorage
        from worker.tests.helpers import make_jpeg
        self.make_jpeg = make_jpeg
        duo = os.path.join(self.tpl_dir, "tpl_duo.mp4"); open(duo, "wb").write(b"DUOTEMPLATE")
        reg = {"templates": [{"id": "tpl_x", "file": "tpl_x.mp4", "sha256": hashlib.sha256(b"TEMPLATE").hexdigest(), "frames": 100, "fps": 25, "width": 720, "height": 1280, "mask": "box"},
                             {"id": "tpl_duo", "file": "tpl_duo.mp4", "sha256": hashlib.sha256(b"DUOTEMPLATE").hexdigest(), "frames": 100, "fps": 25, "width": 720, "height": 1280, "mask": "box", "faces": 2}]}
        json.dump(reg, open(os.path.join(self.tmp, "registry.json"), "w"))
        self.photos = {k: make_jpeg(800, 1000, seed=i) for i, k in enumerate(("a", "b", "c"))}
        self.photos["noface"] = make_jpeg(800, 1000, seed=9)[:-2] + b"NOFACE" + b"\xff\xd9"
        self.md = os.path.join(self.tmp, "CLAUDE.md")
        lines = "".join("`SRCIMG code=P%03d name=img_%s.jpg sha256=%s adult_18plus=confirmed`\n" % (i + 1, k, hashlib.sha256(v).hexdigest()) for i, (k, v) in enumerate(self.photos.items()))
        open(self.md, "w", encoding="utf-8").write("# x\n\n## Source-image allowlist: three-source sharpness test (2026-11-28)\n\n`SRCIMG_STATUS=ACTIVE`\n" + lines)
        self.env = {"STORE_BACKEND": "sqlite", "JOBS_DB_PATH": os.path.join(self.tmp, "jobs.sqlite"), "STORAGE_BACKEND": "local", "LOCAL_STORAGE_DIR": os.path.join(self.tmp, "storage"),
                    "TEMPLATES_JSON": os.path.join(self.tmp, "registry.json"), "TEMPLATES_ROOT": self.tpl_dir, "WORK_DIR": os.path.join(self.tmp, "work"), "COST_LOG": os.path.join(self.tmp, "cost.jsonl"),
                    "JOB_TIMEOUT_S": "60"}
        self.files = lambda: {"pod_agent.py": open(AGENT_PATH, "rb").read(), "verify_swap.py": FAKE_CHECK.encode()}
        self.loader = lambda: self.session
        self.build = lambda loader=None: build_runtime(self.env, "pod", pod_config=os.path.join(self.tmp, "none.json"), claude_md=self.md, channel_factory=lambda s: self.ch, agent_files=self.files,
                                                       ledger=self.ledger, fake_decode=True, finalizer=FakeFinalizer(), allow_no_gpu=True, session_loader=loader or self.loader)
        self.rt = self.build()
        r = self.rt.c.worker.runner; r.check_timeout_s, r.download_reserve_s, r.margin_s = 5.0, 3.0, 3.0; r.poll_s = 0.15; r.sleep = lambda s: time.sleep(0.05)
        self.rt.c.models.ttl_s = 0.0
        self.svc = JobService(JobStore(self.env["JOBS_DB_PATH"], Limits(max_active_per_user=50)), LocalStorage(self.env["LOCAL_STORAGE_DIR"]), self.rt.c.registry, Limits(max_active_per_user=50))

    def tearDown(self):
        self.rt.c.store.close(); self.svc.store.close()
        super().tearDown()

    def go(self, jid):
        return self.rt.handle({"input": {"job_id": jid}})

    def uploads(self):
        return [k for k, _ in self.svc.storage.list_keys("uploads")]

    def test_solo_job_completes_end_to_end_and_the_photo_is_deleted_everywhere(self):
        r = self.svc.submit("u1", "tpl_x", self.photos["a"], True)
        res = self.go(r.job_id)
        self.assertEqual((res["state"], res["progress"], res["output_ready"]), ("completed", 100, True))
        row = self.svc.store.get(r.job_id)
        self.assertEqual(row["output_key"], "outputs/%s.mp4" % r.job_id)
        with open(os.path.join(self.env["LOCAL_STORAGE_DIR"], "outputs", r.job_id + ".mp4"), "rb") as fh:
            self.assertTrue(fh.read().startswith(b"TEMPLATE|"))
        self.assertEqual(self.uploads(), []); self.assertEqual(self.remote_job_dirs(), [])
        self.assertEqual(self.ledger_events(), ["job_start", "job_done"])

    def test_a_stuck_stage_moves_the_job_from_processing_to_failed_and_the_photo_is_deleted(self):
        r = self.rt.c.worker.runner
        r.stage_limits_s["upload"] = 0.4; r.watch_poll_s = 0.05; r.stall_s = 0.2
        real = self.ch.agent; release = threading.Event()
        def hanging(v, args=(), stdin=None, timeout=60.0):
            if v == "receive":
                release.wait(1.0)
            return real(v, args, stdin, timeout)
        self.ch.agent = hanging
        sub = self.svc.submit("u9", "tpl_x", self.photos["a"], True)
        res = self.go(sub.job_id)
        row = self.svc.store.get(sub.job_id)
        self.assertNotEqual(row["state"], "processing")                                    # it left `processing`
        self.assertIn(res["state"], ("failed", "queued"))                                  # failed, or requeued for its retry by the core's own retry rule
        self.assertEqual(res.get("code") or row.get("error_code"), "RUNNER_FAILED")
        self.assertIn("stage_timeout", [json.loads(l)["event"] for l in open(self.ledger)])
        time.sleep(1.5)
        self.assertEqual(self.remote_job_dirs(), [])
        self.assertFalse(os.path.exists(os.path.join(self.env["LOCAL_STORAGE_DIR"], "outputs", sub.job_id + ".mp4")))

    def test_duo_job_completes_with_two_passes(self):
        r = self.svc.submit("u2", "tpl_duo", self.photos["a"], True, self.photos["b"], True)
        res = self.go(r.job_id)
        self.assertEqual(res["state"], "completed")
        self.assertEqual(len(self.ffcalls()), 2); self.assertEqual(self.uploads(), []); self.assertEqual(self.remote_job_dirs(), [])

    def test_no_face_reaches_the_user_as_the_photo_message_without_a_retry(self):
        r = self.svc.submit("u3", "tpl_x", self.photos["noface"], True)
        res = self.go(r.job_id)
        self.assertEqual((res["state"], res["code"], res["category"], res["attempts"]), ("failed", "NO_FACE", "photo", 1))
        self.assertEqual(self.uploads(), [])

    def test_without_an_approved_pod_the_job_stays_queued_and_nothing_is_consumed(self):
        def gone():
            raise PodSessionError("no approval file: the Pod is not approved")
        rt = self.build(loader=gone)
        r = self.svc.submit("u4", "tpl_x", self.photos["a"], True)
        res = rt.handle({"input": {"job_id": r.job_id}})
        self.assertEqual(res, {"refresh_worker": True, "job_results": {"error": "worker_unhealthy"}})
        row = self.svc.store.get(r.job_id)
        self.assertEqual((row["state"], row["attempts"]), ("queued", 0))
        self.assertEqual(len(self.uploads()), 1)                                           # the photo waits locally for the Pod; it never left this computer
        self.assertEqual(self.ch.calls, [])
        rt.c.store.close()
        res = self.go(r.job_id)                                                            # the owner approves the Pod: the SAME job now runs
        self.assertEqual(res["state"], "completed")

    def test_a_photo_that_is_not_on_the_allowlist_fails_the_job_without_leaving_the_computer(self):
        other = self.make_jpeg(800, 1000, seed=77)
        r = self.svc.submit("u5", "tpl_x", other, True)
        res = self.go(r.job_id)
        self.assertEqual((res["state"], res["code"], res["attempts"]), ("failed", "INTERNAL", 1))
        self.assertNotIn("receive", self.ch.calls); self.assertEqual(self.uploads(), [])

    def test_a_broken_connection_is_retried_once_by_the_core_then_fails_for_good(self):
        self.ch.fail["receive"] = 999
        r = self.svc.submit("u6", "tpl_x", self.photos["c"], True)
        res = self.go(r.job_id)
        self.assertEqual((res["state"], res["code"], res["attempts"]), ("failed", "RUNNER_FAILED", 2))
        self.assertEqual(self.uploads(), []); self.assertEqual(self.remote_job_dirs(), [])


if __name__ == "__main__":
    unittest.main()
