"""Real subprocess tests of FaceFusionRunner + Worker against a STAND-IN for facefusion.py (no GPU, no FaceFusion, no models). The stand-in accepts the
same command line, writes its temp files below --temp-path/facefusion/<target name>/ like FaceFusion does, and behaves according to FAKE_FF_MODE:
ok | noface | model | args | hang (starts a child process and sleeps) | fail. What this proves: the runner and worker handle real processes, real exit codes,
timeouts with process-tree kill, and per-job temp isolation. What it does NOT prove: FaceFusion's real messages (confirmed only in the approved Pod test)."""
import os
import shutil
import sys
import tempfile
import time
import unittest

from worker.errors import Code
from worker.fakes import FakeChecker, FakeDecoder, FakeFinalizer, FakeModelPreflight
from worker.core import Worker
from worker.runner import FaceFusionRunner, RunSpec, RunnerFailure, RunnerTimeout
from worker.tests.helpers import Env, SMALL, wb
from worker.config import Limits

STANDIN = r'''
import os, subprocess, sys, time
a = sys.argv[2:]
def opt(name):
    return a[a.index(name) + 1] if name in a else None
mode = os.environ.get("FAKE_FF_MODE", "ok")
target, out, temp = opt("-t"), opt("-o"), opt("--temp-path")
leave = os.environ.get("FAKE_FF_LEFTOVER")
if temp:
    d = os.path.join(temp, "facefusion", os.path.basename(target)); os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "temp.mp4"), "wb").write(b"intermediate video with a swapped face")
if leave:
    open(leave, "w").write(os.getcwd())
if mode == "noface":
    print("[FACEFUSION.CORE] no source face detected!"); sys.exit(1)
if mode == "model":
    print("[FACEFUSION.CORE] validating hash for hyperswap_1a_256.hash failed"); sys.exit(1)
if mode == "args":
    print("facefusion.py: error: unrecognized arguments"); sys.exit(2)
if mode == "fail":
    print("Traceback (most recent call last): boom"); sys.exit(1)
if mode == "hang":
    pidfile = os.environ.get("FAKE_FF_PIDFILE")
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    if pidfile: open(pidfile, "w").write(str(child.pid))
    time.sleep(120)
print("[FACEFUSION.CORE] processing step 1 of 1")
open(out, "wb").write(b"FAKE VIDEO " + os.path.basename(target).encode())
print("[FACEFUSION.TO_VIDEO] processing to video succeeded in 1.23 seconds")
'''


class TestRunnerWithStandIn(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="wk_ff_"); self.addCleanup(shutil.rmtree, self.d, True)
        self.ff = os.path.join(self.d, "facefusion"); os.makedirs(self.ff); wb(os.path.join(self.ff, "facefusion.py"), STANDIN.encode())
        self.work = os.path.join(self.d, "job"); os.makedirs(self.work)
        wb(os.path.join(self.work, "source.jpg"), b"x"); wb(os.path.join(self.work, "tpl.mp4"), b"x")
        self.old = {k: os.environ.get(k) for k in ("FAKE_FF_MODE", "FAKE_FF_PIDFILE", "FAKE_FF_LEFTOVER")}
        self.addCleanup(self.restore)

    def restore(self):
        for k, v in self.old.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v

    def spec(self, timeout=20.0):
        return RunSpec("j" * 24, os.path.join(self.work, "source.jpg"), os.path.join(self.work, "tpl.mp4"), os.path.join(self.work, "out.mp4"), "box", timeout, os.path.join(self.work, "ff_temp"))

    def runner(self):
        return FaceFusionRunner(self.ff, sys.executable, sampler_factory=lambda: __import__("worker.gpu", fromlist=["GpuSampler"]).GpuSampler(lambda: None, 0.05))

    def test_success_parses_the_real_time_line_and_cleans_the_temp_folder(self):
        os.environ["FAKE_FF_MODE"] = "ok"; r = self.runner().run(self.spec())
        self.assertEqual(r.processing_seconds, 1.23); self.assertTrue(os.path.isfile(os.path.join(self.work, "out.mp4"))); self.assertFalse(os.path.exists(os.path.join(self.work, "ff_temp")))

    def test_it_runs_from_the_facefusion_folder(self):
        os.environ["FAKE_FF_MODE"] = "ok"; marker = os.path.join(self.d, "cwd.txt"); os.environ["FAKE_FF_LEFTOVER"] = marker; self.runner().run(self.spec())
        with open(marker) as fh: self.assertEqual(os.path.realpath(fh.read()), os.path.realpath(self.ff))

    def test_failures_are_classified_and_leave_nothing_behind(self):
        for mode, code in (("noface", Code.NO_FACE), ("model", Code.MODEL_INVALID), ("args", Code.INTERNAL), ("fail", Code.RUNNER_FAILED)):
            os.environ["FAKE_FF_MODE"] = mode
            with self.assertRaises(RunnerFailure, msg=mode) as cm: self.runner().run(self.spec())
            self.assertEqual(cm.exception.code, code, mode); self.assertFalse(os.path.exists(os.path.join(self.work, "ff_temp")), mode)
            self.assertFalse(os.path.exists(os.path.join(self.work, "out.mp4")), mode)

    def test_forced_termination_kills_the_process_and_removes_temp_files(self):
        os.environ["FAKE_FF_MODE"] = "hang"; t0 = time.time()
        with self.assertRaises(RunnerTimeout): self.runner().run(self.spec(timeout=2.0))
        self.assertLess(time.time() - t0, 25); self.assertFalse(os.path.exists(os.path.join(self.work, "ff_temp")))

    @unittest.skipUnless(os.name == "posix", "process-group kill of children is verified on Linux (Windows uses taskkill /T)")
    def test_forced_termination_also_kills_children(self):
        os.environ["FAKE_FF_MODE"] = "hang"; pidfile = os.path.join(self.d, "child.pid"); os.environ["FAKE_FF_PIDFILE"] = pidfile
        with self.assertRaises(RunnerTimeout): self.runner().run(self.spec(timeout=2.0))
        time.sleep(0.5); pid = int(open(pidfile).read())
        with self.assertRaises(ProcessLookupError): os.kill(pid, 0)


class TestWorkerWithStandIn(unittest.TestCase):
    def make_env(self, limits=SMALL):
        e = Env(limits=limits); self.addCleanup(e.close)
        self.ff = os.path.join(e.root, "ff"); os.makedirs(self.ff); wb(os.path.join(self.ff, "facefusion.py"), STANDIN.encode())
        e.worker.runner = FaceFusionRunner(self.ff, sys.executable, sampler_factory=lambda: __import__("worker.gpu", fromlist=["GpuSampler"]).GpuSampler(lambda: None, 0.05))
        self.old = os.environ.get("FAKE_FF_MODE"); self.addCleanup(lambda: os.environ.pop("FAKE_FF_MODE", None) if self.old is None else os.environ.__setitem__("FAKE_FF_MODE", self.old))
        return e

    def test_full_job_with_real_subprocess(self):
        e = self.make_env(); os.environ["FAKE_FF_MODE"] = "ok"; r = e.submit(); o = e.worker.process_one()
        self.assertEqual(o.state, "completed"); self.assertEqual((e.uploads(), e.workdirs()), ([], [])); self.assertEqual(len(e.outputs()), 1)
        self.assertFalse(os.path.exists(os.path.join(tempfile.gettempdir(), "facefusion", "t_occ.mp4")))               # nothing went to the shared default temp location

    def test_no_face_through_the_whole_stack(self):
        e = self.make_env(); os.environ["FAKE_FF_MODE"] = "noface"; r = e.submit(); o = e.worker.process_one()
        self.assertEqual((o.state, o.code), ("failed", Code.NO_FACE)); v = e.service.status(r.job_id, "u1"); self.assertEqual(v["category"], "photo"); self.assertEqual((e.uploads(), e.workdirs()), ([], []))

    def test_model_failure_is_fatal_and_not_retried(self):
        e = self.make_env(); os.environ["FAKE_FF_MODE"] = "model"; r = e.submit(); o = e.worker.process_one()
        self.assertEqual((o.state, o.code), ("failed", Code.MODEL_INVALID)); self.assertEqual(e.store.get(r.job_id)["attempts"], 1)

    def test_forced_timeout_through_the_whole_stack(self):
        e = self.make_env(Limits(job_timeout_s=2, lease_s=10, heartbeat_s=0.05, max_attempts=1)); os.environ["FAKE_FF_MODE"] = "hang"; r = e.submit()
        t0 = time.time(); o = e.worker.process_one()
        self.assertEqual((o.state, o.code), ("failed", Code.TIMEOUT)); self.assertLess(time.time() - t0, 30)
        self.assertEqual((e.uploads(), e.workdirs(), e.outputs()), ([], [], []))

    def test_two_jobs_on_the_same_template_never_share_a_temp_folder(self):
        e = self.make_env(); os.environ["FAKE_FF_MODE"] = "ok"; seen = []
        real = e.worker.runner.run
        def spy(spec): seen.append(spec.temp_path); return real(spec)
        e.worker.runner.run = spy; e.submit(seed=1); e.submit(seed=2); e.worker.process_one(); e.worker.process_one()
        self.assertEqual(len(seen), 2); self.assertNotEqual(seen[0], seen[1])


if __name__ == "__main__":
    unittest.main()
