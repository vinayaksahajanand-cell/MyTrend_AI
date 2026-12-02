"""Gate 2B-local: the TEST-ONLY bootstrap action (disabled by default) and the GPU / ONNX Runtime information in `health`.
CPU only, no network, no RunPod, no GPU. The ONNX Runtime probe is run for real in a subprocess against a stand-in `onnxruntime` module."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from worker import serverless
from worker.core import Worker
from worker.errors import Code
from worker.fakes import FakeChecker, FakeDecoder, FakeFinalizer, FakeModelPreflight, FakeRunner
from worker.jobs import JobStore
from worker.serverless import Components, Runtime, config_from_env
from worker.sysinfo import collect_sysinfo, gpu_info, onnx_info
from worker.tests.helpers import Env, make_jpeg, make_png
from worker.tests.mock_runpod import MockRunPod

JID = "ab" * 12
PHOTO = make_jpeg(800, 1000, seed=7)
SHA = hashlib.sha256(PHOTO).hexdigest()
OTHER = make_jpeg(800, 1000, seed=8)


def event(**kw):
    inp = {"action": "test_submit", "job_id": JID, "template_id": "t_occ", "input_key": "uploads/%s.jpg" % JID, "age_confirmed": True}
    inp.update(kw)
    return {"id": "x", "input": inp}


def runtime(e, enabled=True, allowed=(SHA,), budget=100.0, **cfg):
    comp = Components(e.store, e.storage, e.worker, e.janitor, e.registry, e.worker.models, e.limits)
    c = {"execution_budget_s": budget, "enable_test_submit": enabled, "test_submit_allowed_sha256": tuple(allowed)}
    c.update(cfg)
    rt = Runtime(comp, c, clock=e.clock)
    rt.sysinfo_fn = lambda: {"gpu": None, "onnxruntime": None}              # never spawn real processes in these tests
    return rt


class BootCase(unittest.TestCase):
    def mk(self, runner=None, photo=PHOTO, key=None, **kw):
        e = Env(runner=runner)
        self.addCleanup(e.close)
        if photo is not None:
            e.storage.put_bytes(key or "uploads/%s.jpg" % JID, photo)
        return e, runtime(e, **kw)


class TestDisabledByDefault(BootCase):
    def test_flag_off_the_action_does_not_exist_and_nothing_is_created(self):
        e, rt = self.mk(enabled=False)
        self.assertEqual(rt.handle(event()), {"error": "invalid_input"})        # identical to any unknown action
        self.assertEqual(rt.handle({"input": {"action": "no_such_action", "job_id": JID}}), {"error": "invalid_input"})
        self.assertEqual(e.store.counts(), {"queued": 0, "processing": 0, "completed": 0, "failed": 0})
        self.assertEqual((e.runner.calls, e.uploads()), ([], ["uploads/%s.jpg" % JID]))

    def test_default_runtime_and_default_config_have_it_off(self):
        e = Env()
        self.addCleanup(e.close)
        rt = Runtime(Components(e.store, e.storage, e.worker, e.janitor, e.registry, e.worker.models, e.limits), {}, clock=e.clock)
        self.assertFalse(rt.test_submit)
        c = config_from_env({})
        self.assertEqual((c["enable_test_submit"], c["test_submit_allowed_sha256"]), (False, ()))
        self.assertEqual(rt.handle(event()), {"error": "invalid_input"})

    def test_extra_keys_on_normal_actions_are_still_rejected_even_when_the_flag_is_on(self):
        e, rt = self.mk()
        for inp in ({"job_id": JID, "template_id": "t_occ"}, {"action": "process", "job_id": JID, "input_key": "uploads/x.jpg"}, {"action": "health", "age_confirmed": True}):
            with self.subTest(inp=inp):
                self.assertEqual(rt.handle({"input": inp}), {"error": "invalid_input"})
        self.assertEqual(e.store.counts()["queued"], 0)

    def test_config_flag_values_and_the_fail_closed_allowlist(self):
        ok = {"ENABLE_TEST_SUBMIT": "1", "TEST_SUBMIT_ALLOWED_SHA256": SHA}
        c = config_from_env(ok)
        self.assertEqual((c["enable_test_submit"], c["test_submit_allowed_sha256"]), (True, (SHA,)))
        self.assertFalse(config_from_env({"ENABLE_TEST_SUBMIT": "0"})["enable_test_submit"])
        self.assertFalse(config_from_env({"ENABLE_TEST_SUBMIT": ""})["enable_test_submit"])
        for bad in ({"ENABLE_TEST_SUBMIT": "true"}, {"ENABLE_TEST_SUBMIT": "yes"}, {"ENABLE_TEST_SUBMIT": "1"},                          # flag on but no allowlist
                    {"ENABLE_TEST_SUBMIT": "1", "TEST_SUBMIT_ALLOWED_SHA256": "abc"}, {"ENABLE_TEST_SUBMIT": "1", "TEST_SUBMIT_ALLOWED_SHA256": SHA.upper()},
                    {"TEST_SUBMIT_ALLOWED_SHA256": "nothex"}, {"ENABLE_TEST_SUBMIT": "1", "TEST_SUBMIT_ALLOWED_SHA256": ",".join([SHA] * 6)}):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as cm:
                config_from_env(bad)
            self.assertNotIn(SHA, str(cm.exception))

    def test_enabled_runtime_with_an_empty_allowlist_refuses_everything(self):
        e, rt = self.mk(allowed=())
        self.assertEqual(rt.handle(event()), {"error": "test_submit_refused"})
        self.assertEqual((e.store.counts()["queued"], e.runner.calls), (0, []))


class TestGuards(BootCase):
    def refused(self, e, rt, ev, reason_in_store=False):
        self.assertEqual(rt.handle(ev), {"error": "test_submit_refused"})
        self.assertEqual((e.store.counts(), e.runner.calls), ({"queued": 0, "processing": 0, "completed": 0, "failed": 0}, []))

    def test_age_confirmation_must_be_literally_true(self):
        e, rt = self.mk()
        for v in (False, None, "true", 1, "yes", [], "1"):
            with self.subTest(v=v):
                self.refused(e, rt, event(age_confirmed=v))
        self.assertEqual(rt.handle({"input": {k: v for k, v in event()["input"].items() if k != "age_confirmed"}}), {"error": "invalid_input"})   # a missing key is a malformed event

    def test_photo_must_be_one_of_the_allowlisted_exact_hashes(self):
        e, rt = self.mk(photo=OTHER)
        self.refused(e, rt, event())
        self.assertEqual(e.uploads(), ["uploads/%s.jpg" % JID])                    # not deleted by us: the janitor's orphan sweep is the backstop

    def test_input_key_must_be_exactly_this_jobs_upload_key(self):
        e, rt = self.mk()
        other_job = "cd" * 12
        for key in ("uploads/%s.jpg" % other_job, "uploads/../x.jpg", "outputs/%s.mp4" % JID, "templates/registry.json", "uploads/%s.jpeg" % JID, "/uploads/%s.jpg" % JID,
                    "uploads/%s.jpg\n" % JID, "", None, 5):
            with self.subTest(key=key):
                self.assertEqual(rt.handle(event(input_key=key)), {"error": "invalid_input"})
        self.assertEqual(e.store.counts()["queued"], 0)

    def test_malformed_ids_and_templates(self):
        e, rt = self.mk()
        for kw in ({"job_id": "short"}, {"job_id": "AB" * 12}, {"job_id": 5}, {"template_id": "../x"}, {"template_id": ""}, {"template_id": None}, {"template_id": "A" * 50}):
            with self.subTest(kw=kw):
                self.assertEqual(rt.handle(event(**kw)), {"error": "invalid_input"})

    def test_unknown_template_missing_photo_bad_image_and_extension_mismatch(self):
        e, rt = self.mk()
        self.refused(e, rt, event(template_id="no_such_tpl"))
        e2, rt2 = self.mk(photo=None)
        self.refused(e2, rt2, event())                                              # photo not in storage
        for bad in (b"not an image at all", make_jpeg(100, 100, seed=7)):           # garbage; too small (256 px minimum)
            e3, rt3 = self.mk(photo=bad, allowed=(hashlib.sha256(bad).hexdigest(),))
            with self.subTest(bad=bad[:6]):
                self.refused(e3, rt3, event())
        png = make_png(800, 1000)
        e4, rt4 = self.mk(photo=png, allowed=(hashlib.sha256(png).hexdigest(),))    # PNG bytes stored under a .jpg key
        self.refused(e4, rt4, event())

    def test_refusals_say_only_a_fixed_word(self):
        e, rt = self.mk(photo=OTHER)
        out = rt.handle(event())
        self.assertEqual(out, {"error": "test_submit_refused"})
        self.assertNotIn(SHA, json.dumps(out))


class TestHappyPathAndIdempotence(BootCase):
    def test_enabled_allowlisted_photo_runs_one_complete_job_and_deletes_the_photo(self):
        e, rt = self.mk()
        out = rt.handle(event())
        self.assertEqual((out["state"], out["output_ready"], out["bootstrapped"], out["attempts"]), ("completed", True, True, 1))
        self.assertEqual((e.uploads(), e.workdirs(), e.outputs()), ([], [], ["outputs/%s.mp4" % JID]))
        row = e.store.get(JID)
        self.assertEqual((row["user_id"], row["template_id"], row["input_key"]), ("test-bootstrap", "t_occ", "uploads/%s.jpg" % JID))

    def test_the_same_event_again_is_a_duplicate_and_does_not_render_again(self):
        e, rt = self.mk()
        rt.handle(event())
        out = rt.handle(event())
        self.assertEqual((out["state"], out["duplicate"]), ("completed", True))
        self.assertNotIn("bootstrapped", out)
        self.assertEqual(len(e.runner.calls), 1)

    def test_models_that_fail_the_preflight_stop_everything_and_restart_the_worker(self):
        e, rt = self.mk()
        e.worker.models = rt.c.models = FakeModelPreflight(False, ["xseg_1: model or .hash file missing"])
        out = rt.handle(event())
        self.assertEqual(out, {"refresh_worker": True, "job_results": {"error": "worker_unhealthy"}})
        self.assertEqual(e.runner.calls, [])

    def test_shutdown_blocks_the_bootstrap_too(self):
        e, rt = self.mk()
        rt.request_shutdown()
        self.assertEqual(rt.handle(event()), {"error": "worker_shutting_down", "retry": True})
        self.assertEqual(e.store.get(JID), None)

    def test_through_the_mocked_platform(self):
        e, rt = self.mk()
        mp = MockRunPod(rt.handle)
        self.addCleanup(mp.join_threads)
        st = mp.runsync({"input": event()["input"]})
        self.assertEqual((st["status"], st["output"]["state"], st["output"]["bootstrapped"]), ("COMPLETED", "completed", True))
        st2 = mp.runsync({"input": dict(event()["input"], age_confirmed=False, job_id="ef" * 12, input_key="uploads/%s.jpg" % ("ef" * 12))})
        self.assertEqual((st2["status"], st2["error"]), ("FAILED", "test_submit_refused"))

    def test_the_bootstrap_does_not_solve_shared_state_a_second_worker_starts_again_at_attempt_1(self):
        """LOCK-IN of the documented limitation: job state is local to a worker. After worker A fails a job retryably (photo kept), a DIFFERENT worker B given the
        same event creates a NEW row with attempts reset to 0, so max_attempts is NOT enforced across workers."""
        e, rtA = self.mk(runner=FakeRunner("fail"), budget=5.0)                    # budget too small to retry inside the invocation
        outA = rtA.handle(event())
        self.assertEqual((outA["state"], outA["retry"], outA["attempts"]), ("queued", True, 1))
        self.assertEqual(e.uploads(), ["uploads/%s.jpg" % JID])
        storeB = JobStore(":memory:", e.limits, e.clock)
        self.addCleanup(storeB.close)
        workerB = Worker(storeB, e.storage, e.registry, FakeRunner("ok"), FakeChecker(True), FakeFinalizer(), e.work, e.limits, None, "wB", e.clock,
                         decoder=FakeDecoder(), models=FakeModelPreflight())
        rtB = Runtime(Components(storeB, e.storage, workerB, e.janitor, e.registry, workerB.models, e.limits),
                      {"execution_budget_s": 100.0, "enable_test_submit": True, "test_submit_allowed_sha256": (SHA,)}, clock=e.clock)
        rtB.sysinfo_fn = lambda: {"gpu": None, "onnxruntime": None}
        outB = rtB.handle(event())
        self.assertEqual((outB["state"], outB["bootstrapped"], outB["attempts"]), ("completed", True, 1))     # attempts back at 1, not 2
        self.assertEqual(e.store.get(JID)["attempts"], 1)                           # worker A's own row is untouched and unaware


class TestSysinfoParsing(unittest.TestCase):
    class R:
        def __init__(self, rc=0, out="", err=""):
            self.returncode, self.stdout, self.stderr = rc, out, err

    def test_gpu_info_parses_one_and_two_gpus(self):
        out = gpu_info(lambda *a, **k: self.R(0, "NVIDIA A40, 595.112.07, 46068\nNVIDIA A40, 595.112.07, 46068\n"))
        self.assertEqual(out, [{"name": "NVIDIA A40", "driver": "595.112.07", "memory_mib": 46068}] * 2)

    def test_gpu_info_is_none_on_every_failure_and_never_raises(self):
        for run in (lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError()), lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("x", 1)),
                    lambda *a, **k: self.R(9, "boom"), lambda *a, **k: self.R(0, ""), lambda *a, **k: self.R(0, "garbage line"), lambda *a, **k: self.R(0, "A, B, notanumber")):
            self.assertIsNone(gpu_info(run))

    def test_gpu_info_cleans_odd_characters_and_limits_length(self):
        out = gpu_info(lambda *a, **k: self.R(0, "NVIDIA\x07 A40" + "x" * 200 + ", 5.1, 100\n"))
        self.assertLessEqual(len(out[0]["name"]), 80)
        self.assertNotIn("\x07", out[0]["name"])

    def doc(self, **kw):
        d = {"version": "1.31.0", "available_providers": ["CUDAExecutionProvider", "CPUExecutionProvider"], "active_providers": ["CUDAExecutionProvider", "CPUExecutionProvider"]}
        d.update(kw)
        return json.dumps(d)

    def test_onnx_info_cuda_active_cpu_fallback_and_warnings_before_the_json(self):
        ok = onnx_info("py", None, lambda *a, **k: self.R(0, "some warning\n" + self.doc() + "\n"))
        self.assertEqual((ok["version"], ok["cuda_active"], ok["active_providers"][0]), ("1.31.0", True, "CUDAExecutionProvider"))
        cpu = onnx_info("py", None, lambda *a, **k: self.R(0, self.doc(active_providers=["CPUExecutionProvider"])))
        self.assertFalse(cpu["cuda_active"])                                         # available but NOT active = silent CPU fallback is visible
        self.assertIn("CUDAExecutionProvider", cpu["available_providers"])
        none = onnx_info("py", None, lambda *a, **k: self.R(0, self.doc(active_providers=None)))
        self.assertEqual((none["active_providers"], none["cuda_active"]), (None, False))

    def test_onnx_info_is_none_on_every_failure_and_never_raises(self):
        self.assertIsNone(onnx_info(None))
        self.assertIsNone(onnx_info("", None))
        for run in (lambda *a, **k: (_ for _ in ()).throw(OSError("no such python")), lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("x", 1)),
                    lambda *a, **k: self.R(1, self.doc()), lambda *a, **k: self.R(0, "{not json"), lambda *a, **k: self.R(0, '{"error": "import_failed"}'),
                    lambda *a, **k: self.R(0, "no json at all"), lambda *a, **k: self.R(0, '{"version": "1"}')):
            self.assertIsNone(onnx_info("py", None, run))

    def test_the_command_passes_the_model_only_when_the_file_exists(self):
        seen = []
        d = tempfile.mkdtemp(prefix="wk_si_")
        self.addCleanup(shutil.rmtree, d, True)
        model = os.path.join(d, "m.onnx")
        open(model, "wb").close()
        onnx_info("py", model, lambda cmd, **k: (seen.append(cmd), self.R(0, self.doc()))[1])
        onnx_info("py", os.path.join(d, "missing.onnx"), lambda cmd, **k: (seen.append(cmd), self.R(0, self.doc()))[1])
        self.assertEqual((len(seen[0]), len(seen[1])), (4, 3))

    def test_collect_sysinfo_shape(self):
        out = collect_sysinfo(None, None, lambda *a, **k: self.R(1))
        self.assertEqual(out, {"gpu": None, "onnxruntime": None})


FAKE_ORT = '''
import os
__version__ = "9.9.9"
def get_available_providers():
    return ["CUDAExecutionProvider", "CPUExecutionProvider"]
class SessionOptions:
    log_severity_level = 0
class InferenceSession:
    def __init__(self, path, sess_options=None, providers=None):
        if not os.path.isfile(path):
            raise RuntimeError("missing")
        self._p = list(providers) if os.environ.get("FAKE_ORT_MODE") == "gpu" else ["CPUExecutionProvider"]
    def get_providers(self):
        return self._p
'''


class TestRealProbeSubprocess(unittest.TestCase):
    """Runs the REAL probe code in a real subprocess against a stand-in onnxruntime module (the dev PC has none)."""
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="wk_ort_")
        self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(os.path.join(self.d, "pkg"))
        with open(os.path.join(self.d, "pkg", "onnxruntime.py"), "w") as fh:
            fh.write(FAKE_ORT)
        self.model = os.path.join(self.d, "m.onnx")
        open(self.model, "wb").close()

    def run_with(self, mode, pkg="pkg", model=True):
        def run(cmd, **kw):
            env = dict(os.environ, PYTHONPATH=os.path.join(self.d, pkg), FAKE_ORT_MODE=mode)
            return subprocess.run(cmd, env=env, **kw)
        return onnx_info(sys.executable, self.model if model else None, run, timeout_s=60)

    def test_gpu_mode_cpu_fallback_and_no_model(self):
        g = self.run_with("gpu")
        self.assertEqual((g["version"], g["cuda_active"], g["active_providers"]), ("9.9.9", True, ["CUDAExecutionProvider", "CPUExecutionProvider"]))
        c = self.run_with("cpu")
        self.assertEqual((c["cuda_active"], c["active_providers"], c["available_providers"][0]), (False, ["CPUExecutionProvider"], "CUDAExecutionProvider"))
        n = self.run_with("gpu", model=False)
        self.assertEqual((n["active_providers"], n["cuda_active"]), (None, False))

    def test_library_that_cannot_be_imported_gives_none(self):
        os.makedirs(os.path.join(self.d, "broken"))
        with open(os.path.join(self.d, "broken", "onnxruntime.py"), "w") as fh:
            fh.write("raise ImportError('libcudart missing')\n")
        self.assertIsNone(self.run_with("gpu", pkg="broken"))


class TestHealthShowsIt(BootCase):
    def test_health_includes_gpu_and_onnxruntime_measured_once_and_cached(self):
        e, rt = self.mk(enabled=False)
        calls = []
        info = {"gpu": [{"name": "NVIDIA A40", "driver": "595.1", "memory_mib": 46068}], "onnxruntime": {"version": "1.31.0", "available_providers": ["CPUExecutionProvider"],
                "active_providers": ["CPUExecutionProvider"], "cuda_active": False}}
        rt.sysinfo_fn = lambda: (calls.append(1), info)[1]
        h1, h2 = rt.health(), rt.health()
        self.assertEqual((h1["gpu"], h1["onnxruntime"]["cuda_active"], h1["ok"]), (info["gpu"], False, True))
        self.assertEqual(h1, h2)
        self.assertEqual(len(calls), 1)
        json.dumps(h1)

    def test_a_failing_probe_never_breaks_health(self):
        e, rt = self.mk(enabled=False)
        rt.sysinfo_fn = lambda: (_ for _ in ()).throw(RuntimeError("boom /secret/path"))
        h = rt.health()
        self.assertEqual((h["ok"], h["gpu"], h["onnxruntime"]), (True, None, None))
        self.assertNotIn("secret", json.dumps(h))

    def test_health_through_the_handler_and_normal_job_behaviour_is_unchanged(self):
        e, rt = self.mk(enabled=False)
        out = rt.handle({"input": {"action": "health"}})
        self.assertTrue(out["ok"])
        self.assertIn("gpu", out)
        jid = e.submit().job_id
        res = rt.handle({"id": "x", "input": {"job_id": jid}})
        self.assertEqual((res["state"], res["output_ready"]), ("completed", True))
        self.assertNotIn("bootstrapped", res)

    def test_start_logs_the_environment_once(self):
        import types
        from unittest import mock
        e, rt = self.mk(enabled=False)
        rt.sysinfo_fn = lambda: {"gpu": [{"name": "NVIDIA A40", "driver": "595.1", "memory_mib": 1}], "onnxruntime": {"version": "1", "available_providers": [], "active_providers": [], "cuda_active": False}}
        serverless.set_runtime(rt)
        self.addCleanup(serverless.set_runtime, None)
        fake = types.ModuleType("runpod")
        fake.serverless = types.SimpleNamespace(start=lambda cfg: None, progress_update=lambda a, b: None)
        with mock.patch.dict(sys.modules, {"runpod": fake}), mock.patch.object(serverless, "install_signal_handlers"), self.assertLogs("worker.serverless", level="INFO") as cm:
            serverless.start()
        self.assertTrue(any(r.__dict__.get("event") == "environment" and r.__dict__.get("cuda_active") is False for r in cm.records))


if __name__ == "__main__":
    unittest.main()
