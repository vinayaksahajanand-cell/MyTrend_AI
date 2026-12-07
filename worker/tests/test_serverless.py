"""Serverless handler tests through a MOCKED RunPod platform (no endpoint, no network, no GPU, no `runpod` package)."""
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

from worker import serverless
from worker.config import Limits
from worker.errors import Code
from worker.fakes import Crash, FakeModelPreflight, FakeRunner
from worker.runner import RunResult
from worker.service import JobService
from worker.serverless import Components, Runtime, config_from_env, handler, make_limits, set_runtime, validate_endpoint_settings
from worker.tests.helpers import Env, SMALL, wb
from worker.tests.mock_runpod import MockRunPod

FORBIDDEN = ("/", "\\", "uploads", "outputs", "work", "gpu-node", "secret", "Traceback", "sqlite", ".mp4", ".jpg", "facefusion")


def strings(o):
    if isinstance(o, dict):
        for v in o.values():
            yield from strings(v)
    elif isinstance(o, (list, tuple)):
        for v in o:
            yield from strings(v)
    elif isinstance(o, str):
        yield o


class RtCase(unittest.TestCase):
    def mk(self, runner=None, limits=SMALL, budget=100.0, exec_timeout=None, models=None, **kw):
        e = Env(limits=limits, runner=runner, **kw); self.addCleanup(e.close)
        if models is not None:
            e.worker.models = models
        comp = Components(e.store, e.storage, e.worker, e.janitor, e.registry, e.worker.models, e.limits)
        rt = Runtime(comp, {"execution_budget_s": budget, "janitor_every_s": 60.0}, clock=e.clock)
        mp = MockRunPod(rt.handle, exec_timeout); self.addCleanup(mp.join_threads)
        return e, rt, mp

    def safe(self, out):
        for s in strings(out):
            for bad in FORBIDDEN:
                self.assertNotIn(bad, s, "%r leaks %r" % (s, bad))


class TestSuccess(RtCase):
    def test_runsync_completes_the_job_and_cleans_up(self):
        e, rt, mp = self.mk(); jid = e.submit().job_id
        st = mp.runsync({"input": {"job_id": jid}}); out = st["output"]
        self.assertEqual(st["status"], "COMPLETED"); self.assertEqual((out["state"], out["progress"], out["attempts"], out["output_ready"]), ("completed", 100, 1, True))
        self.assertEqual(out["message"], "Your video is ready."); self.assertEqual(e.outputs(), ["outputs/%s.mp4" % jid]); self.assertEqual((e.uploads(), e.workdirs()), ([], []))
        self.assertLess(len(json.dumps(out)), 1000); self.safe(out)
        self.assertEqual(e.service.status(jid, "u1")["state"], "completed")

    def test_run_then_work_queue_matches_the_async_flow_and_writes_the_cost_log(self):
        e, rt, mp = self.mk(); jid = e.submit().job_id
        r = mp.run({"input": {"job_id": jid}}); self.assertEqual(r["status"], "IN_QUEUE"); mp.work_one(); st = mp.status(r["id"])
        self.assertEqual((st["status"], st["output"]["state"]), ("COMPLETED", "completed")); self.assertIn("executionTime", st)
        with open(e.costpath, encoding="utf-8") as fh: rec = [json.loads(l) for l in fh][-1]
        self.assertEqual((rec["job_id"], rec["outcome"]), (jid, "completed"))

    def test_explicit_process_action_is_accepted(self):
        e, rt, mp = self.mk(); jid = e.submit().job_id; self.assertEqual(mp.runsync({"input": {"action": "process", "job_id": jid}})["output"]["state"], "completed")


class TestDuplicatesAndBusy(RtCase):
    def test_duplicate_delivery_of_a_finished_job_does_not_render_again(self):
        e, rt, mp = self.mk(); jid = e.submit().job_id; first = mp.runsync({"input": {"job_id": jid}})
        again = mp.redeliver(first["id"]); self.assertEqual(again["output"]["state"], "completed"); self.assertTrue(again["output"]["duplicate"])
        self.assertEqual(len(e.runner.calls), 1); self.assertEqual(len(e.outputs()), 1)

    def test_duplicate_delivery_of_a_failed_job_reports_it(self):
        e, rt, mp = self.mk(runner=FakeRunner("no_face")); jid = e.submit().job_id; mp.runsync({"input": {"job_id": jid}})
        out = mp.runsync({"input": {"job_id": jid}})["output"]; self.assertEqual((out["state"], out["code"], out["duplicate"]), ("failed", "NO_FACE", True)); self.assertEqual(len(e.runner.calls), 1)

    def test_a_job_held_by_another_worker_is_not_touched(self):
        e, rt, mp = self.mk(); jid = e.submit().job_id; self.assertEqual(e.store.claim_job(jid, "other-worker")[0], "claimed")
        out = mp.runsync({"input": {"job_id": jid}})["output"]
        self.assertEqual((out["state"], out["retry"], out["duplicate"]), ("processing", True, True)); self.assertEqual(e.runner.calls, [])

    def test_worker_that_already_holds_a_lease_refuses_a_second_job(self):
        e, rt, mp = self.mk(); j1 = e.submit(seed=1).job_id; j2 = e.submit(seed=2).job_id; e.store.claim_job(j2, "wtest")
        st = mp.runsync({"input": {"job_id": j1}}); self.assertEqual((st["status"], st["error"]), ("FAILED", "worker_busy")); self.assertEqual(e.store.get(j1)["state"], "queued")

    def test_unknown_job_id(self):
        e, rt, mp = self.mk(); st = mp.runsync({"input": {"job_id": "a" * 24}}); self.assertEqual((st["status"], st["error"]), ("FAILED", "job_not_found"))


class TestInvalidInput(RtCase):
    def test_bad_events_are_rejected_without_touching_anything(self):
        e, rt, mp = self.mk(); jid = e.submit().job_id; before = e.store.counts()
        bad = [None, "x", 5, [], {}, {"input": None}, {"input": []}, {"input": {}}, {"input": {"job_id": 123}}, {"input": {"job_id": "xyz"}}, {"input": {"job_id": "A" * 24}},
               {"input": {"job_id": jid + "0"}}, {"input": {"job_id": jid[:-1]}}, {"input": {"job_id": jid + "\n"}}, {"input": {"job_id": jid, "path": "/etc/passwd"}},
               {"input": {"job_id": jid, "image": "data:..."}}, {"input": {"action": "delete", "job_id": jid}}, {"input": {"action": "health", "job_id": jid}},
               {"input": {"job_id": "a" * 24, "action": ["process"]}}, {"input": {"job_id": "b" * 5000}}]
        for ev in bad:
            self.assertEqual(rt.handle(ev), {"error": "invalid_input"}, repr(ev)[:60])
        self.assertEqual(e.store.counts(), before); self.assertEqual(e.runner.calls, [])

    def test_input_limit_of_the_platform_is_respected_by_the_mock_and_our_input_is_tiny(self):
        e, rt, mp = self.mk()
        with self.assertRaises(ValueError): mp.run({"input": {"blob": "x" * (10 * 1024 * 1024 + 1)}})
        self.assertLess(len(json.dumps({"input": {"job_id": "a" * 24}})), 100)


class TestFailures(RtCase):
    def test_no_face_is_a_completed_platform_job_with_a_failed_state_and_a_safe_message(self):
        e, rt, mp = self.mk(runner=FakeRunner("no_face")); jid = e.submit().job_id; st = mp.runsync({"input": {"job_id": jid}}); out = st["output"]
        self.assertEqual(st["status"], "COMPLETED"); self.assertEqual((out["state"], out["code"], out["category"], out["attempts"]), ("failed", "NO_FACE", "photo", 1))
        self.assertIn("clear face", out["message"]); self.safe(out); self.assertEqual((e.uploads(), e.workdirs(), e.outputs()), ([], [], []))

    def test_retry_inside_one_invocation_when_the_budget_allows(self):
        e, rt, mp = self.mk(runner=FakeRunner(["fail", "ok"]), budget=100.0); jid = e.submit().job_id; out = mp.runsync({"input": {"job_id": jid}})["output"]
        self.assertEqual((out["state"], out["attempts"]), ("completed", 2)); self.assertEqual(len(e.runner.calls), 2); self.assertEqual(e.uploads(), [])

    def test_retry_is_left_to_the_backend_when_the_budget_is_too_small(self):
        e, rt, mp = self.mk(runner=FakeRunner(["fail", "ok"]), budget=5.0); jid = e.submit().job_id; first = mp.runsync({"input": {"job_id": jid}})["output"]
        self.assertEqual((first["state"], first["retry"], first["attempts"]), ("queued", True, 1)); self.assertEqual(len(e.uploads()), 1)          # photo kept for the retry
        second = mp.runsync({"input": {"job_id": jid}})["output"]; self.assertEqual((second["state"], second["attempts"]), ("completed", 2)); self.assertEqual(e.uploads(), [])

    def test_two_failures_end_in_a_generic_failed_state_without_leaks(self):
        e, rt, mp = self.mk(runner=FakeRunner("fail")); jid = e.submit().job_id; out = mp.runsync({"input": {"job_id": jid}})["output"]
        self.assertEqual((out["state"], out["code"], out["category"], out["attempts"]), ("failed", "RUNNER_FAILED", "service", 2)); self.safe(out)
        self.assertIn("try again", out["message"]); self.assertEqual((e.uploads(), e.workdirs()), ([], []))

    def test_a_real_hung_render_is_stopped_by_the_job_timeout_before_the_platform_timeout(self):
        lim = Limits(job_timeout_s=1, lease_s=10, heartbeat_s=0.05, max_attempts=1)
        e, rt, mp = self.mk(runner=FakeRunner("hang"), limits=lim, exec_timeout=30.0); jid = e.submit().job_id
        st = mp.runsync({"input": {"job_id": jid}}); out = st["output"]
        self.assertEqual(st["status"], "COMPLETED"); self.assertEqual((out["state"], out["code"]), ("failed", "TIMEOUT")); self.assertLess(st["executionTime"], 10000)
        self.assertEqual((e.uploads(), e.workdirs(), e.outputs()), ([], [], []))

    def test_platform_execution_timeout_leaves_a_consistent_state_once_the_handler_finishes(self):
        e, rt, mp = self.mk(runner=FakeRunner(sleep_s=1.0), exec_timeout=0.3); jid = e.submit().job_id; st = mp.runsync({"input": {"job_id": jid}})
        self.assertEqual(st["status"], "TIMED_OUT"); mp.join_threads()
        self.assertEqual(e.store.get(jid)["state"], "completed"); self.assertEqual((e.uploads(), e.workdirs()), ([], []))
        self.assertEqual(mp.redeliver(st["id"])["output"]["duplicate"], True)                                    # a re-delivery after the timeout is harmless

    def test_exceptions_never_reach_the_platform(self):
        e, rt, mp = self.mk(); jid = e.submit().job_id
        with mock.patch.object(e.worker, "process_job", side_effect=RuntimeError("boom at /secret/host gpu-node-7")):
            st = mp.runsync({"input": {"job_id": jid}})
        self.assertEqual((st["status"], st["error"]), ("FAILED", "internal_error")); self.assertNotIn("boom", json.dumps(st)); self.assertNotIn("gpu-node", json.dumps(st))

    def test_storage_failure_in_the_job_is_reported_as_a_safe_failed_job(self):
        e, rt, mp = self.mk(); jid = e.submit().job_id; e.storage.get_file = mock.Mock(side_effect=RuntimeError("bucket secret-key-123 unreachable"))
        out = mp.runsync({"input": {"job_id": jid}})["output"]; self.assertEqual((out["state"], out["code"]), ("failed", "INTERNAL")); self.assertNotIn("secret-key", json.dumps(out))

    def test_unserializable_output_would_be_a_platform_failure_so_ours_never_is(self):
        e, rt, mp = self.mk(); jid = e.submit().job_id; out = rt.handle({"id": "x", "input": {"job_id": jid}}); json.dumps(out, allow_nan=False)


class TestCrashAndRecovery(RtCase):
    def test_worker_death_mid_job_is_recovered_on_the_next_delivery(self):
        e, rt, mp = self.mk(runner=FakeRunner(["crash", "ok"])); jid = e.submit().job_id; st = mp.runsync({"input": {"job_id": jid}})
        self.assertEqual(st["status"], "FAILED"); self.assertTrue(mp.jobs[st["id"]].get("worker_died")); self.assertEqual(e.store.get(jid)["state"], "processing")
        self.assertEqual(len(e.uploads()), 1); self.assertEqual(e.workdirs(), [])                                  # photo kept for the retry, work folder already cleaned
        e.clock.advance(120)                                                                                       # lease expired and the janitor throttle has passed
        out = mp.runsync({"input": {"job_id": jid}})["output"]; self.assertEqual((out["state"], out["attempts"]), ("completed", 2)); self.assertEqual(e.uploads(), [])

    def test_janitor_runs_at_most_once_per_interval(self):
        e, rt, mp = self.mk(); calls = []; real = e.janitor.run_once; e.janitor.run_once = lambda: calls.append(1) or real()
        j1 = e.submit(seed=1).job_id; j2 = e.submit(seed=2).job_id
        mp.runsync({"input": {"job_id": j1}}); mp.runsync({"input": {"job_id": j2}}); self.assertEqual(len(calls), 1)
        e.clock.advance(61); e.submit("u2", seed=3); mp.runsync({"input": {"job_id": e.store.get(j1)["id"]}}); self.assertEqual(len(calls), 2)

    def test_a_failing_janitor_does_not_stop_the_job(self):
        e, rt, mp = self.mk(); e.janitor.run_once = mock.Mock(side_effect=RuntimeError("db down")); jid = e.submit().job_id
        self.assertEqual(mp.runsync({"input": {"job_id": jid}})["output"]["state"], "completed")


class TestDuoThroughTheHandler(unittest.TestCase):
    """A two-person job through the Serverless handler (mock platform): two photos, two slots, both deleted, duplicate delivery safe, second-photo errors user-safe."""
    def mk(self, runner=None):
        from worker.tests.test_duo import duo_env
        from worker.tests.helpers import make_jpeg
        e = duo_env(runner=runner); self.addCleanup(e.close)
        comp = Components(e.store, e.storage, e.worker, e.janitor, e.registry, e.worker.models, e.limits)
        rt = Runtime(comp, {"execution_budget_s": 100.0, "janitor_every_s": 60.0}, clock=e.clock)
        mp = MockRunPod(rt.handle, None); self.addCleanup(mp.join_threads)
        jid = e.service.submit("u1", "t_duo", make_jpeg(800, 1000, seed=1), True, make_jpeg(800, 1000, seed=2), True).job_id
        return e, mp, jid

    def test_a_duo_job_completes_with_both_photos_and_both_slots_and_leaves_nothing(self):
        from worker.tests.test_duo import SLOTS
        e, mp, jid = self.mk(); out = mp.runsync({"input": {"job_id": jid}})["output"]
        self.assertEqual((out["state"], out["output_ready"]), ("completed", True))
        sp = e.runner.calls[0]; self.assertTrue(sp.source_path.endswith("source.jpg") and sp.source_path_2.endswith("source2.jpg")); self.assertEqual(sp.slots, SLOTS)
        self.assertEqual((e.uploads(), e.workdirs(), e.outputs()), ([], [], ["outputs/%s.mp4" % jid]))
        for s in strings(out):
            for bad in FORBIDDEN: self.assertNotIn(bad, s)

    def test_duplicate_delivery_of_a_finished_duo_does_not_render_or_touch_anything_again(self):
        e, mp, jid = self.mk(); first = mp.runsync({"input": {"job_id": jid}}); again = mp.redeliver(first["id"])["output"]
        self.assertEqual((again["state"], again["duplicate"]), ("completed", True)); self.assertEqual(len(e.runner.calls), 1)

    def test_a_missing_face_in_the_second_photo_reaches_the_platform_as_a_safe_failed_job(self):
        e, mp, jid = self.mk(runner=FakeRunner("ok"))
        from worker.runner import RunnerFailure
        e.runner.behaviors[:] = [lambda spec: (_ for _ in ()).throw(RunnerFailure(Code.NO_FACE_2, "no source face detected"))]
        st = mp.runsync({"input": {"job_id": jid}}); out = st["output"]
        self.assertEqual((st["status"], out["state"], out["code"], out["category"]), ("COMPLETED", "failed", "NO_FACE_2", "photo")); self.assertIn("second photo", out["message"])
        self.assertEqual((e.uploads(), e.workdirs()), ([], []))
        for s in strings(out):
            for bad in FORBIDDEN: self.assertNotIn(bad, s)

    def test_a_duo_event_cannot_carry_photos_or_confirmations_only_the_job_id_is_accepted(self):
        e, mp, jid = self.mk()
        for extra in ({"age_confirmed": True}, {"age_confirmed_2": True}, {"input_key_2": "uploads/x.jpg"}, {"photo_2": "x"}):
            st = mp.runsync({"input": dict({"job_id": jid}, **extra)}); self.assertEqual((st["status"], st.get("error")), ("FAILED", "invalid_input")); self.assertEqual(e.runner.calls, [])


class TestHealthAndModels(RtCase):
    def test_broken_model_set_restarts_the_worker_and_claims_nothing(self):
        pf = FakeModelPreflight(False, ["hyperswap_1a_256: SHA-256 differs from the verified manifest"]); e, rt, mp = self.mk(models=pf); jid = e.submit().job_id
        st = mp.runsync({"input": {"job_id": jid}})
        self.assertEqual((st["status"], st["output"]), ("COMPLETED", {"error": "worker_unhealthy"})); self.assertEqual(mp.refresh_count, 1)
        row = e.store.get(jid); self.assertEqual((row["state"], row["attempts"]), ("queued", 0)); self.assertEqual(e.runner.calls, [])

    def test_health_action(self):
        e, rt, mp = self.mk(); out = mp.runsync({"input": {"action": "health"}})["output"]
        self.assertEqual((out["ok"], out["templates"]), (True, 2)); self.assertIn("job_counts", out); self.safe({k: v for k, v in out.items() if k != "job_counts"})
        bad = FakeModelPreflight(False, ["nsfw_1: model or .hash file missing", "xseg_1: CRC32 / .hash file does not match"]); e2, rt2, mp2 = self.mk(models=bad)
        o2 = mp2.runsync({"input": {"action": "health"}})["output"]; self.assertEqual((o2["ok"], o2["problems"]), (False, ["nsfw_1", "xseg_1"]))


class TestStartAndConfig(unittest.TestCase):
    def test_start_requires_the_runpod_package(self):
        with mock.patch.dict(sys.modules, {"runpod": None}):
            with self.assertRaises(RuntimeError) as cm: serverless.start()
        self.assertIn("runpod", str(cm.exception))

    def test_start_warms_up_then_hands_the_handler_to_the_sdk(self):
        e = Env(); self.addCleanup(e.close); rt = Runtime(Components(e.store, e.storage, e.worker, e.janitor, e.registry, e.worker.models, e.limits), {}, clock=e.clock)
        calls = []; fake = types.ModuleType("runpod"); fake.serverless = types.SimpleNamespace(start=lambda cfg: calls.append((cfg, serverless._RUNTIME)), progress_update=lambda ev, t: None)
        set_runtime(rt); self.addCleanup(set_runtime, None)
        with mock.patch.dict(sys.modules, {"runpod": fake}):
            serverless.start()
        self.assertEqual(len(calls), 1); self.assertIs(calls[0][0]["handler"], handler); self.assertIs(calls[0][1], rt); self.assertIs(rt.progress_cb, fake.serverless.progress_update)

    def test_progress_callback_gets_only_fixed_texts(self):
        e = Env(runner=FakeRunner(["fail", "ok"])); self.addCleanup(e.close); rt = Runtime(Components(e.store, e.storage, e.worker, e.janitor, e.registry, e.worker.models, e.limits), {"execution_budget_s": 100.0}, clock=e.clock)
        seen = []; rt.progress_cb = lambda ev, t: seen.append(t); jid = e.submit().job_id; rt.handle({"id": "x", "input": {"job_id": jid}}); self.assertEqual(seen, ["started", "retrying"])
        rt.progress_cb = mock.Mock(side_effect=RuntimeError("sdk down")); jid2 = e.submit("u2", seed=2).job_id; self.assertEqual(rt.handle({"id": "y", "input": {"job_id": jid2}})["state"], "completed")

    def test_handler_with_an_unbuildable_runtime_returns_a_generic_error(self):
        d = tempfile.mkdtemp(prefix="wk_sl_"); self.addCleanup(shutil.rmtree, d, True); set_runtime(None); self.addCleanup(set_runtime, None)
        env = {"JOBS_DB_PATH": os.path.join(d, "j.sqlite"), "LOCAL_STORAGE_DIR": os.path.join(d, "s"), "WORK_DIR": os.path.join(d, "w"), "COST_LOG": os.path.join(d, "c.jsonl"),
               "TEMPLATES_JSON": os.path.join(d, "missing-secret-path.json")}
        with mock.patch.dict(os.environ, env):
            out = handler({"input": {"job_id": "a" * 24}})
        self.assertEqual(out, {"error": "internal_error"}); self.assertNotIn("missing-secret-path", json.dumps(out))

    def test_config_defaults_overrides_and_errors(self):
        c = config_from_env({}); self.assertEqual((c["storage_backend"], c["job_timeout_s"], c["execution_budget_s"], c["rate_per_hour"]), ("local", 240, 570.0, None))
        self.assertEqual(c["ff_python"], "/opt/ffenv/bin/python")
        c = config_from_env({"STORAGE_BACKEND": "s3", "JOB_TIMEOUT_S": "120", "RATE_PER_HOUR": "0.59", "EXECUTION_BUDGET_S": "300"}); self.assertEqual((c["storage_backend"], c["job_timeout_s"], c["rate_per_hour"], c["execution_budget_s"]), ("s3", 120, 0.59, 300.0))
        for bad in ({"STORAGE_BACKEND": "ftp"}, {"JOB_TIMEOUT_S": "abc-hunter2"}, {"JOB_TIMEOUT_S": "1"}, {"EXECUTION_BUDGET_S": "10"}):
            with self.assertRaises(ValueError) as cm: config_from_env(bad)
            self.assertNotIn("hunter2", str(cm.exception))
        secret = {"S3_SECRET_ACCESS_KEY": "TOPSECRET", "S3_ACCESS_KEY_ID": "AKID", "S3_ENDPOINT": "https://x", "S3_BUCKET": "bucket-a"}
        self.assertNotIn("TOPSECRET", json.dumps(config_from_env(secret), default=str))

    def test_limits_follow_the_job_timeout(self):
        l = make_limits({"job_timeout_s": 120}); self.assertEqual((l.job_timeout_s, l.lease_s), (120, 180))

    def test_endpoint_settings_check(self):
        cfg = {"execution_budget_s": 570.0, "job_timeout_s": 240}
        self.assertEqual(validate_endpoint_settings(600, cfg), [])
        self.assertTrue(any("30 s below" in p for p in validate_endpoint_settings(580, cfg)))
        self.assertTrue(any("cannot fit one job" in p for p in validate_endpoint_settings(600, {"execution_budget_s": 200.0, "job_timeout_s": 240})))
        self.assertTrue(validate_endpoint_settings(100, cfg))


class TestProductionConfigFailsClosed(unittest.TestCase):
    OK = {"MYTREND_ENV": "production", "STORE_BACKEND": "postgres", "DATABASE_URL": "postgresql://x", "GPU_CLAIM_GATE_ENABLED": "1", "STORAGE_BACKEND": "s3",
          "S3_ENDPOINT": "https://e", "S3_BUCKET": "b", "S3_ACCESS_KEY_ID": "k", "S3_SECRET_ACCESS_KEY": "s", "TEMPLATES_SOURCE": "storage",
          "CONSENT_WORDING_VERSIONS": "w1"}

    def test_a_complete_serverless_only_production_environment_is_accepted(self):
        cfg = config_from_env(dict(self.OK)); self.assertEqual((cfg["mytrend_env"], cfg["store_backend"], cfg["templates_source"]), ("production", "postgres", "storage"))

    def test_each_missing_or_wrong_production_setting_is_refused_before_anything_starts(self):
        for k, v in (("STORE_BACKEND", "sqlite"), ("DATABASE_URL", None), ("GPU_CLAIM_GATE_ENABLED", None), ("GPU_CLAIM_GATE_ENABLED", "0"), ("GPU_CLAIM_GATE_ENABLED", "true"), ("CONSENT_WORDING_VERSIONS", None), ("CONSENT_WORDING_VERSIONS", " , ")):
            env = dict(self.OK)
            if v is None: env.pop(k)
            else: env[k] = v
            with self.assertRaises(ValueError, msg="%s=%r" % (k, v)): config_from_env(env)

    def test_the_test_only_bootstrap_stays_off_unless_both_flags_are_set(self):
        cfg = config_from_env(dict(self.OK)); self.assertFalse(cfg.get("enable_test_submit")); self.assertEqual(list(cfg["test_submit_allowed_sha256"]), [])


class TestBuildComponents(unittest.TestCase):
    def test_assembly_with_local_storage_and_overrides(self):
        d = tempfile.mkdtemp(prefix="wk_bc_"); self.addCleanup(shutil.rmtree, d, True); e = Env(); self.addCleanup(e.close)
        cfg = config_from_env({"JOBS_DB_PATH": os.path.join(d, "j.sqlite"), "LOCAL_STORAGE_DIR": os.path.join(d, "s"), "WORK_DIR": os.path.join(d, "w"), "COST_LOG": os.path.join(d, "c.jsonl"), "RATE_PER_HOUR": "0.59"})
        comp = serverless.build_components(cfg, {"RUNPOD_POD_ID": "pod123"}, registry=e.registry, runner=FakeRunner("ok"), checker=e.checker, finalizer=e.finalizer, decoder=e.worker.decoder, models=FakeModelPreflight(True))
        self.assertEqual(comp.worker.worker_id, "rp-pod123"); rt = Runtime(comp, cfg)
        svc = JobService(comp.store, comp.storage, comp.registry, comp.limits)
        from worker.tests.helpers import make_jpeg
        jid = svc.submit("u1", "t_occ", make_jpeg(800, 800), True).job_id; self.assertEqual(rt.handle({"id": "i", "input": {"job_id": jid}})["state"], "completed")

    def test_s3_backend_needs_complete_settings_and_never_prints_them(self):
        e = Env(); self.addCleanup(e.close); cfg = config_from_env({"STORAGE_BACKEND": "s3", "JOBS_DB_PATH": os.path.join(e.root, "j.sqlite"), "WORK_DIR": os.path.join(e.root, "w"), "COST_LOG": os.path.join(e.root, "c.jsonl")})
        from worker.storage import StorageError
        with self.assertRaises(StorageError) as cm: serverless.build_components(cfg, {"S3_ENDPOINT": "https://x.example", "S3_BUCKET": "bucket-a"}, registry=e.registry, models=FakeModelPreflight(True))
        self.assertIn("S3_ACCESS_KEY_ID", str(cm.exception)); self.assertNotIn("x.example", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
