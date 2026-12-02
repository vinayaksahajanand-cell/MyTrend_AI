"""Gate 2B-local: worker shutdown, the database interface and the worker-mode entrypoint (CPU only, no network, no runpod package, no GPU)."""
import inspect
import io
import json
import os
import shutil
import signal
import sys
import tempfile
import threading
import time
import types
import unittest
from contextlib import redirect_stdout
from unittest import mock

from worker import serverless
from worker.config import Limits
from worker.errors import Code
from worker.fakes import FakeModelPreflight, FakeRunner
from worker.jobs import JobStore
from worker.runner import FaceFusionRunner, RunnerCancelled, RunnerFailure, run_command_with_timeout
from worker.serverless import Components, Runtime, set_runtime
from worker.store_api import JobStoreBase
from worker.tests.helpers import Env
from worker.tests.mock_runpod import MockRunPod

LONG = Limits(job_timeout_s=60, lease_s=120, heartbeat_s=0.05, max_attempts=2, max_active_per_user=2, orphan_upload_age_s=100, max_job_age_s=1000, workdir_grace_s=5)
SLEEP = [sys.executable, "-c", "import time; time.sleep(60)"]


class NoGpu:
    """Stand-in for the nvidia-smi sampler (this PC has no NVIDIA GPU)."""
    def start(self):
        return self

    def stop(self):
        return None, None


class SleepingFaceFusion(FaceFusionRunner):
    """The REAL runner and the REAL process kill, with a harmless sleeping command instead of FaceFusion."""
    def command(self, spec):
        return SLEEP


def runtime(e, **cfg):
    return Runtime(Components(e.store, e.storage, e.worker, e.janitor, e.registry, e.worker.models, e.limits), dict({"execution_budget_s": 200.0}, **cfg), clock=e.clock)


class TestStoreInterface(unittest.TestCase):
    def test_sqlite_store_implements_every_method_of_the_interface_with_the_same_signature(self):
        self.assertTrue(issubclass(JobStore, JobStoreBase))
        self.assertEqual(JobStore.__abstractmethods__, frozenset())
        for name in JobStoreBase.__abstractmethods__:
            self.assertEqual(list(inspect.signature(getattr(JobStore, name)).parameters), list(inspect.signature(getattr(JobStoreBase, name)).parameters), name)

    def test_the_interface_cannot_be_instantiated_and_an_incomplete_replacement_is_refused(self):
        with self.assertRaises(TypeError):
            JobStoreBase()

        class Partial(JobStoreBase):
            def close(self):
                pass
        with self.assertRaises(TypeError):
            Partial()

    def test_core_modules_do_not_depend_on_the_sqlite_store(self):
        for mod in ("core", "janitor", "service"):
            with open(os.path.join(os.path.dirname(serverless.__file__), mod + ".py"), encoding="utf-8") as fh:
                src = fh.read()
            self.assertNotIn("import JobStore\n", src)
            self.assertNotIn("store: JobStore,", src)


class TestKillOnCancel(unittest.TestCase):
    def test_cancel_event_kills_the_process_quickly(self):
        cancel = threading.Event()
        threading.Timer(0.6, cancel.set).start()
        t0 = time.monotonic()
        with self.assertRaises(RunnerCancelled):
            run_command_with_timeout(SLEEP, None, 60, grace_s=2, cancel=cancel)
        self.assertLess(time.monotonic() - t0, 15)

    def test_without_cancel_the_timeout_still_works_and_a_quick_command_returns(self):
        rc, tail, timed_out = run_command_with_timeout(SLEEP, None, 1, grace_s=2)
        self.assertTrue(timed_out)
        rc, tail, timed_out = run_command_with_timeout([sys.executable, "-c", "print('hi')"], None, 20, cancel=threading.Event())
        self.assertEqual((rc, timed_out, tail.strip()), (0, False, "hi"))


class TestShutdown(unittest.TestCase):
    def test_shutdown_during_a_real_render_requeues_the_job_and_cleans_up(self):
        e = Env(limits=LONG, runner=SleepingFaceFusion(tempfile.gettempdir(), sys.executable, sampler_factory=NoGpu))
        self.addCleanup(e.close)
        rt = runtime(e)
        jid = e.submit().job_id
        threading.Timer(1.0, rt.request_shutdown).start()
        t0 = time.monotonic()
        out = rt.handle({"id": "x", "input": {"job_id": jid}})
        self.assertLess(time.monotonic() - t0, 25)
        self.assertEqual((out["state"], out["retry"]), ("queued", True))
        self.assertEqual(e.store.get(jid)["error_code"], Code.WORKER_LOST.value)
        self.assertEqual(len(e.uploads()), 1)                                  # photo kept: the job will be retried
        self.assertEqual((e.workdirs(), e.outputs()), ([], []))

    def test_after_shutdown_no_job_is_claimed_and_health_still_answers(self):
        e = Env()
        self.addCleanup(e.close)
        rt = runtime(e)
        jid = e.submit().job_id
        rt.request_shutdown()
        rt.request_shutdown()                                                  # twice is fine
        self.assertEqual(rt.handle({"input": {"job_id": jid}}), {"error": "worker_shutting_down", "retry": True})
        row = e.store.get(jid)
        self.assertEqual((row["state"], row["attempts"], e.runner.calls), ("queued", 0, []))
        self.assertTrue(rt.handle({"input": {"action": "health"}})["ok"])

    def test_shutdown_stops_the_in_invocation_retry_loop(self):
        e = Env(runner=FakeRunner(["fail", "ok"]))
        self.addCleanup(e.close)
        rt = runtime(e)

        def fail_and_shutdown(spec):
            rt.request_shutdown()
            raise RunnerFailure(Code.RUNNER_FAILED, "x")
        e.runner.behaviors[0] = fail_and_shutdown
        jid = e.submit().job_id
        out = rt.handle({"input": {"job_id": jid}})
        self.assertEqual((out["state"], out["retry"], len(e.runner.calls)), ("queued", True, 1))

    def test_runtime_hands_the_cancel_event_to_the_runner(self):
        e = Env()
        self.addCleanup(e.close)
        rt = runtime(e)
        self.assertIs(e.runner.cancel, rt.shutdown)

    def test_signal_handlers_request_shutdown(self):
        e = Env()
        self.addCleanup(e.close)
        rt = runtime(e)
        for s in (signal.SIGINT, signal.SIGTERM):
            self.addCleanup(signal.signal, s, signal.getsignal(s))
        serverless.install_signal_handlers(rt)
        self.assertFalse(rt.shutdown.is_set())
        signal.getsignal(signal.SIGINT)(signal.SIGINT, None)
        self.assertTrue(rt.shutdown.is_set())

    def test_start_installs_the_signal_handlers(self):
        e = Env()
        self.addCleanup(e.close)
        rt = runtime(e)
        set_runtime(rt)
        self.addCleanup(set_runtime, None)
        fake = types.ModuleType("runpod")
        fake.serverless = types.SimpleNamespace(start=lambda cfg: None, progress_update=lambda a, b: None)
        with mock.patch.dict(sys.modules, {"runpod": fake}), mock.patch.object(serverless, "install_signal_handlers") as ih:
            serverless.start()
        ih.assert_called_once_with(rt)

    def test_mocked_platform_redelivery_after_shutdown_completes_on_a_fresh_worker(self):
        e = Env(runner=FakeRunner("ok"))
        self.addCleanup(e.close)
        jid = e.submit().job_id
        rt1 = runtime(e)
        rt1.request_shutdown()
        mp1 = MockRunPod(rt1.handle)
        self.addCleanup(mp1.join_threads)
        st1 = mp1.runsync({"input": {"job_id": jid}}); self.assertEqual((st1["status"], st1["error"]), ("FAILED", "worker_shutting_down"))
        mp2 = MockRunPod(runtime(e).handle)
        self.addCleanup(mp2.join_threads)
        out = mp2.runsync({"input": {"job_id": jid}})["output"]
        self.assertEqual((out["state"], out["attempts"]), ("completed", 1))


class TestMainEntrypoint(unittest.TestCase):
    def setUp(self):
        self.e = Env()
        self.addCleanup(self.e.close)
        self.rt = runtime(self.e)
        set_runtime(self.rt)
        self.addCleanup(set_runtime, None)
        self.d = tempfile.mkdtemp(prefix="wk_ev_")
        self.addCleanup(shutil.rmtree, self.d, True)
        for s in (signal.SIGINT, signal.SIGTERM):
            self.addCleanup(signal.signal, s, signal.getsignal(s))

    def call(self, argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = serverless.main(argv)
        return code, buf.getvalue()

    def ev(self, obj):
        p = os.path.join(self.d, "ev.json")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(obj if isinstance(obj, str) else json.dumps(obj))
        return p

    def test_event_file_runs_one_job_without_the_runpod_package(self):
        jid = self.e.submit().job_id
        with mock.patch.dict(sys.modules, {"runpod": None}):
            code, out = self.call(["--event-file", self.ev({"input": {"job_id": jid}})])
        r = json.loads(out)
        self.assertEqual((code, r["state"], r["job_id"]), (0, "completed", jid))

    def test_failed_job_is_exit_0_but_error_objects_are_exit_3(self):
        jid = self.e.submit().job_id
        self.e.runner.behaviors[:] = ["no_face"]
        code, out = self.call(["--event-file", self.ev({"input": {"job_id": jid}})])
        self.assertEqual((code, json.loads(out)["state"]), (0, "failed"))
        code, out = self.call(["--event-file", self.ev({"input": {"job_id": "b" * 24}})])
        self.assertEqual((code, json.loads(out)), (3, {"error": "job_not_found"}))

    def test_bad_event_file_and_usage(self):
        self.assertEqual(self.call(["--event-file", os.path.join(self.d, "missing.json")]), (2, '{"error": "invalid_input"}\n'))
        self.assertEqual(self.call(["--event-file", self.ev("not json")])[0], 2)
        self.assertEqual(self.call(["--event-file", self.ev({"input": {"job_id": "zz"}})])[0], 3)
        with mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(self.call(["--bogus"])[0], 2)

    def test_health_flag(self):
        code, out = self.call(["--health"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["ok"])
        self.rt.c.models = FakeModelPreflight(ok=False, problems=["model_x: secret-detail"])
        code, out = self.call(["--health"])
        self.assertEqual((code, json.loads(out)["ok"]), (3, False))
        self.assertNotIn("secret-detail", out)

    def test_startup_failure_is_one_clean_line_and_exit_4(self):
        set_runtime(None)
        fake = types.ModuleType("runpod")
        fake.serverless = types.SimpleNamespace(start=lambda cfg: self.fail("must not start"), progress_update=lambda a, b: None)
        env = {"TEMPLATES_JSON": os.path.join(self.d, "secret-missing.json"), "JOBS_DB_PATH": os.path.join(self.d, "j.sqlite"),
               "LOCAL_STORAGE_DIR": os.path.join(self.d, "s"), "WORK_DIR": os.path.join(self.d, "w"), "COST_LOG": os.path.join(self.d, "c")}
        with mock.patch.dict(sys.modules, {"runpod": fake}), mock.patch.dict(os.environ, env):
            code, out = self.call([])
        self.assertEqual((code, json.loads(out)), (4, {"error": "start_failed"}))
        self.assertNotIn("secret", out)

    def test_no_arguments_serves_through_the_sdk_and_unbuildable_runtime_is_exit_3(self):
        with mock.patch.object(serverless, "start") as st:
            self.assertEqual(serverless.main([]), 0)
        st.assert_called_once()
        with mock.patch.dict(sys.modules, {"runpod": None}):
            self.assertEqual(self.call([]), (4, '{"error": "runpod_package_missing"}' + chr(10)))
        set_runtime(None)
        env = {"TEMPLATES_JSON": os.path.join(self.d, "nope.json"), "JOBS_DB_PATH": os.path.join(self.d, "j.sqlite"),
               "LOCAL_STORAGE_DIR": os.path.join(self.d, "s"), "WORK_DIR": os.path.join(self.d, "w"), "COST_LOG": os.path.join(self.d, "c")}
        with mock.patch.dict(os.environ, env):
            code, out = self.call(["--health"])
        self.assertEqual((code, json.loads(out)), (3, {"error": "internal_error"}))
        self.assertNotIn(self.d, out)


if __name__ == "__main__":
    unittest.main()
