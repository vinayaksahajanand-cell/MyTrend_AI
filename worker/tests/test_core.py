import json
import logging
import os
import threading
import time
import unittest

from worker.config import Limits
from worker.errors import Code, JobError, user_message
from worker.fakes import Crash, FakeChecker, FakeFinalizer, FakeRunner
from worker.runner import RunResult
from worker.storage import StorageError
from worker.tests.helpers import wb, Env, EnvTestCase, SMALL, make_jpeg


def costlines(env):
    if not os.path.exists(env.costpath):
        return []
    with open(env.costpath, encoding="utf-8") as fh:
        return [json.loads(l) for l in fh if l.strip()]


def run_env(runner, **kw):
    e = Env(runner=runner, **kw)
    return e


class TestHappyPath(EnvTestCase):
    def test_complete_flow_cleans_up_and_logs_cost(self):
        r = self.env.submit(); o = self.env.worker.process_one()
        self.assertEqual((o.job_id, o.state, o.code), (r.job_id, "completed", None))
        row = self.env.store.get(r.job_id)
        self.assertEqual((row["state"], row["progress"], row["attempts"], row["input_deleted"]), ("completed", 100, 1, 1))
        self.assertEqual(self.env.outputs(), ["outputs/%s.mp4" % r.job_id]); self.assertEqual(self.env.uploads(), []); self.assertEqual(self.env.workdirs(), [])
        self.assertEqual(self.env.runner.source_existed, [True])
        c = costlines(self.env); self.assertEqual(len(c), 1)
        self.assertEqual((c[0]["outcome"], c[0]["processing_seconds"], c[0]["estimate"]), ("completed", 1.5, True)); self.assertAlmostEqual(c[0]["processing_cost"], 1.5 / 3600 * 0.59, 6)
        self.assertEqual(self.env.service.status(r.job_id, "u1")["state"], "completed")

    def test_empty_queue_returns_none(self):
        self.assertIsNone(self.env.worker.process_one())

    def test_mask_comes_from_the_template_and_timeout_is_the_job_limit(self):
        seen = []
        def grab(spec):
            seen.append((spec.mask, spec.timeout_s)); wb(spec.output_path, b"v"); return RunResult(1.0)
        self.env.worker.runner = FakeRunner(grab)
        self.env.submit(tpl="t_occ", seed=1); self.env.submit(tpl="t_box", seed=2); self.env.worker.process_one(); self.env.worker.process_one()
        self.assertEqual(seen, [("occlusion", 2), ("box", 2)])

    def test_provenance_spec_is_passed_to_the_finalizer(self):
        r = self.env.submit(); self.env.worker.process_one(); s = self.env.finalizer.specs[0]
        self.assertEqual((s.job_id, s.template_id, s.generator), (r.job_id, "t_occ", "Mytrend_AI")); self.assertRegex(s.created_utc, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_jobs_are_processed_one_at_a_time_in_order(self):
        a = self.env.submit(seed=1); self.env.clock.advance(1); b = self.env.submit(seed=2)
        self.assertEqual(self.env.worker.process_one().job_id, a.job_id); self.assertEqual(self.env.worker.process_one().job_id, b.job_id); self.assertIsNone(self.env.worker.process_one())

    def test_default_worker_ids_are_unique(self):
        from worker.core import Worker
        e = self.env; from worker.fakes import FakeDecoder, FakeModelPreflight
        kw = dict(decoder=FakeDecoder(), models=FakeModelPreflight())
        a = Worker(e.store, e.storage, e.registry, e.runner, e.checker, e.finalizer, e.work, **kw); b = Worker(e.store, e.storage, e.registry, e.runner, e.checker, e.finalizer, e.work, **kw)
        self.assertNotEqual(a.worker_id, b.worker_id)


class TestFailuresAndRetries(EnvTestCase):
    def test_retryable_failure_is_requeued_then_fails_at_the_cap_and_the_photo_is_deleted_only_at_the_end(self):
        self.env.worker.runner = FakeRunner("fail"); r = self.env.submit()
        o1 = self.env.worker.process_one(); self.assertEqual((o1.state, o1.code), ("queued", Code.RUNNER_FAILED))
        self.assertEqual(len(self.env.uploads()), 1); self.assertEqual(self.env.workdirs(), [])                      # photo kept for the retry, work folder gone
        o2 = self.env.worker.process_one(); self.assertEqual((o2.state, o2.code), ("failed", Code.RUNNER_FAILED))
        row = self.env.store.get(r.job_id); self.assertEqual((row["attempts"], row["state"], row["input_deleted"]), (2, "failed", 1))
        self.assertEqual(self.env.uploads(), []); self.assertEqual(self.env.outputs(), []); self.assertEqual(len(costlines(self.env)), 2)

    def test_second_attempt_can_succeed(self):
        self.env.worker.runner = FakeRunner(["fail", "ok"]); r = self.env.submit()
        self.assertEqual(self.env.worker.process_one().state, "queued"); self.assertEqual(self.env.worker.process_one().state, "completed")
        self.assertEqual(self.env.store.get(r.job_id)["attempts"], 2); self.assertEqual(self.env.uploads(), [])

    def test_no_face_fails_at_once_with_a_photo_message(self):
        self.env.worker.runner = FakeRunner("no_face"); r = self.env.submit(); o = self.env.worker.process_one()
        self.assertEqual((o.state, o.code), ("failed", Code.NO_FACE)); self.assertEqual(self.env.store.get(r.job_id)["attempts"], 1)
        v = self.env.service.status(r.job_id, "u1"); self.assertEqual(v["message"], user_message(Code.NO_FACE)); self.assertEqual(v["category"], "photo"); self.assertEqual(self.env.uploads(), [])

    def test_runner_timeout_is_retryable(self):
        self.env.worker.runner = FakeRunner("timeout"); self.env.submit()
        self.assertEqual(self.env.worker.process_one().code, Code.TIMEOUT); self.assertEqual(self.env.store.counts()["queued"], 1)

    def test_a_really_hung_runner_is_stopped_at_the_job_timeout(self):
        e = Env(limits=Limits(job_timeout_s=1, lease_s=5, heartbeat_s=0.05), runner=FakeRunner("hang")); self.addCleanup(e.close); e.submit()
        t0 = time.time(); o = e.worker.process_one(); self.assertEqual((o.state, o.code), ("queued", Code.TIMEOUT)); self.assertLess(time.time() - t0, 10)

    def test_time_already_used_up_is_a_timeout_without_starting_the_render(self):
        calls = []
        def slow_get(key, dest):                                   # copying the photo "takes" the whole budget
            self.env.clock.advance(SMALL.job_timeout_s + 1); wb(dest, make_jpeg(800, 800))
        self.env.storage.get_file = slow_get; self.env.worker.runner = FakeRunner(lambda s: calls.append(s)); self.env.submit()
        self.assertEqual(self.env.worker.process_one().code, Code.TIMEOUT); self.assertEqual(calls, [])

    def test_output_check_failure_is_final_and_nothing_is_published(self):
        self.env.worker.checker = FakeChecker(False); r = self.env.submit(); o = self.env.worker.process_one()
        self.assertEqual((o.state, o.code), ("failed", Code.OUTPUT_INVALID)); self.assertEqual(self.env.store.get(r.job_id)["attempts"], 1); self.assertEqual(self.env.outputs(), [])

    def test_render_without_a_file_is_output_invalid(self):
        self.env.worker.runner = FakeRunner("no_output"); self.env.submit(); self.assertEqual(self.env.worker.process_one().code, Code.OUTPUT_INVALID)

    def test_provenance_failures_block_completion(self):
        for fin in (FakeFinalizer(label=False), FakeFinalizer(meta=False), FakeFinalizer(write=False)):
            e = Env(finalizer=fin); self.addCleanup(e.close); r = e.submit(); o = e.worker.process_one()
            self.assertEqual((o.state, o.code), ("failed", Code.PROVENANCE_FAILED)); self.assertEqual(e.outputs(), [])
            self.assertEqual(e.store.get(r.job_id)["state"], "failed")

    def test_unknown_exceptions_are_generic_internal_and_not_retried_and_leak_nothing(self):
        self.env.worker.runner = FakeRunner("exception"); r = self.env.submit(); o = self.env.worker.process_one()
        self.assertEqual((o.state, o.code), ("failed", Code.INTERNAL)); row = self.env.store.get(r.job_id)
        self.assertIn("/internal/path", row["internal_detail"]); self.assertEqual(row["attempts"], 1)                    # operators see it
        v = repr(self.env.service.status(r.job_id, "u1")); self.assertNotIn("/internal", v); self.assertNotIn("boom", v); self.assertNotIn("RuntimeError", v)
        self.assertEqual(self.env.uploads(), []); self.assertEqual(self.env.workdirs(), [])

    def test_runner_failure_detail_never_reaches_the_user(self):
        self.env.worker.runner = FakeRunner("fail"); r = self.env.submit(); self.env.worker.process_one(); self.env.worker.process_one()
        v = repr(self.env.service.status(r.job_id, "u1")); self.assertNotIn("/secret", v); self.assertNotIn("gpu-node", v)

    def test_template_tampering_fails_the_job_before_rendering(self):
        calls = []; self.env.worker.runner = FakeRunner(lambda s: calls.append(s)); r = self.env.submit()
        with open(os.path.join(self.env.files, "t_occ.mp4"), "ab") as fh: fh.write(b"tamper")
        o = self.env.worker.process_one(); self.assertEqual((o.state, o.code), ("failed", Code.TEMPLATE_INVALID)); self.assertEqual(calls, []); self.assertEqual(self.env.uploads(), [])

    def test_missing_photo_in_storage(self):
        r = self.env.submit(); self.env.storage.delete(self.env.uploads()[0]); o = self.env.worker.process_one()
        self.assertEqual((o.state, o.code), ("failed", Code.INPUT_MISSING)); self.assertEqual(self.env.runner.calls, [])

    def test_stored_photo_is_revalidated(self):
        self.env.submit(); self.env.storage.put_bytes(self.env.uploads()[0], b"junk" * 10); o = self.env.worker.process_one()
        self.assertEqual((o.state, o.code), ("failed", Code.UNSUPPORTED_TYPE)); self.assertEqual(self.env.runner.calls, [])

    def test_storage_read_error_is_retryable_and_generic(self):
        def boom(k, d): raise StorageError("disk")
        self.env.storage.get_file = boom; self.env.submit(); o = self.env.worker.process_one(); self.assertEqual((o.state, o.code), ("queued", Code.STORAGE_ERROR))

    def test_output_storage_error_does_not_complete_the_job(self):
        def boom(k, p): raise StorageError("disk full")
        self.env.storage.put_file = boom; r = self.env.submit(); o = self.env.worker.process_one()
        self.assertEqual((o.state, o.code), ("queued", Code.STORAGE_ERROR)); self.assertEqual(self.env.store.get(r.job_id)["state"], "queued"); self.assertEqual(self.env.outputs(), [])


class TestCrashAndRecovery(EnvTestCase):
    def test_a_worker_crash_cleans_its_folder_keeps_the_photo_and_the_job_is_recovered(self):
        self.env.worker.runner = FakeRunner("crash"); r = self.env.submit()
        with self.assertRaises(Crash): self.env.worker.process_one()
        row = self.env.store.get(r.job_id)
        self.assertEqual(row["state"], "processing"); self.assertEqual(self.env.workdirs(), []); self.assertEqual(len(self.env.uploads()), 1)       # photo needed for the retry
        self.assertEqual(self.env.janitor.run_once()["requeued"], 0)                                                                                   # lease still valid
        self.env.clock.advance(SMALL.lease_s + 1); rep = self.env.janitor.run_once(); self.assertEqual(rep["requeued"], 1)
        o = self.env.other_worker(runner=FakeRunner("ok")).process_one(); self.assertEqual(o.state, "completed")
        self.assertEqual(self.env.store.get(r.job_id)["attempts"], 2); self.assertEqual(self.env.uploads(), []); self.assertEqual(len(self.env.outputs()), 1)

    def test_repeated_crashes_fail_the_job_with_a_generic_message_and_delete_the_photo(self):
        r = self.env.submit(); w = self.env.worker; w.runner = FakeRunner("crash")
        with self.assertRaises(Crash): w.process_one()
        self.env.clock.advance(SMALL.lease_s + 1); self.env.janitor.run_once()
        w2 = self.env.other_worker(runner=FakeRunner("crash"))
        with self.assertRaises(Crash): w2.process_one()
        self.env.clock.advance(SMALL.lease_s + 1); rep = self.env.janitor.run_once()
        self.assertEqual(rep["failed_worker_lost"], 1); self.assertEqual(rep["inputs_deleted"], 1)
        row = self.env.store.get(r.job_id); self.assertEqual((row["state"], row["error_code"], row["input_deleted"]), ("failed", "WORKER_LOST", 1))
        self.assertEqual(self.env.uploads(), []); self.assertEqual(self.env.service.status(r.job_id, "u1")["message"], user_message(Code.WORKER_LOST))

    def test_a_worker_that_lost_its_lease_publishes_nothing(self):
        e = Env(limits=Limits(job_timeout_s=2, lease_s=10, heartbeat_s=4)); self.addCleanup(e.close); r = e.submit()
        def slow_then_ok(spec):
            e.clock.advance(11); e.janitor.run_once()                       # the job is requeued while this worker is still "rendering"
            wb(spec.output_path, b"v"); return RunResult(1.0)
        e.worker.runner = FakeRunner(slow_then_ok); o = e.worker.process_one()
        self.assertEqual(o.state, "lost"); self.assertEqual(e.outputs(), []); self.assertEqual(e.store.get(r.job_id)["state"], "queued"); self.assertEqual(len(e.uploads()), 1)
        self.assertEqual(e.other_worker(runner=FakeRunner("ok")).process_one().state, "completed")                  # the new owner finishes it normally

    def test_a_late_worker_cannot_overwrite_the_new_owners_result(self):
        e = Env(limits=Limits(job_timeout_s=2, lease_s=10, heartbeat_s=4)); self.addCleanup(e.close); r = e.submit(); other = e.other_worker(runner=FakeRunner("ok"))
        def takeover(spec):
            e.clock.advance(11); e.janitor.run_once(); self.assertEqual(other.process_one().state, "completed")      # new owner completes while we are still running
            wb(spec.output_path, b"late"); return RunResult(1.0)
        e.worker.runner = FakeRunner(takeover); o = e.worker.process_one()
        self.assertEqual(o.state, "lost"); self.assertEqual(e.store.get(r.job_id)["state"], "completed"); self.assertEqual(len(e.outputs()), 1)
        with open(os.path.join(e.storage.root, e.outputs()[0]), "rb") as fh: self.assertIn(b"FAKEMP4", fh.read())

    def test_heartbeats_extend_the_lease_while_a_long_render_runs(self):
        r = self.env.submit(); seen = {}
        def slow(spec):
            seen["first"] = self.env.store.get(r.job_id)["lease_until"]; self.env.clock.advance(3); time.sleep(0.4)
            seen["later"] = self.env.store.get(r.job_id)["lease_until"]; wb(spec.output_path, b"v"); return RunResult(1.0)
        self.env.worker.runner = FakeRunner(slow); self.assertEqual(self.env.worker.process_one().state, "completed"); self.assertGreater(seen["later"], seen["first"])

    def test_photo_delete_failure_after_finishing_is_cleaned_by_the_janitor(self):
        real = self.env.storage.delete
        def broken(k): raise StorageError("transient")
        self.env.storage.delete = broken; r = self.env.submit(); self.assertEqual(self.env.worker.process_one().state, "completed")
        self.assertEqual(self.env.store.get(r.job_id)["input_deleted"], 0); self.assertEqual(len(self.env.uploads()), 1)
        self.env.storage.delete = real; rep = self.env.janitor.run_once(); self.assertEqual(rep["inputs_deleted"], 1); self.assertEqual(self.env.uploads(), [])

    def test_worker_death_after_completion_still_gets_the_photo_deleted(self):
        r = self.env.submit(); j = self.env.store.claim("dying"); self.assertTrue(self.env.store.complete(j["id"], "dying", "outputs/" + "a" * 24 + ".mp4"))
        self.assertEqual(len(self.env.uploads()), 1); self.assertEqual(self.env.janitor.run_once()["inputs_deleted"], 1); self.assertEqual(self.env.uploads(), [])


class TestRunForeverAndLogging(EnvTestCase):
    def test_processes_everything_then_exits_when_idle(self):
        self.env.submit(seed=1); self.env.submit(seed=2); slept = []
        def sleep(s): slept.append(s); self.env.clock.advance(s)
        res = self.env.worker.run_forever(poll_s=2, idle_exit_after_s=10, sleep=sleep, janitor=self.env.janitor, janitor_every_s=5)
        self.assertEqual(res, "idle_exit"); self.assertEqual(self.env.store.counts()["completed"], 2); self.assertGreaterEqual(sum(slept), 10)

    def test_idle_timer_restarts_after_work(self):
        def sleep(s): self.env.clock.advance(s)
        self.assertEqual(self.env.worker.run_forever(poll_s=3, idle_exit_after_s=9, sleep=sleep), "idle_exit")
        t = self.env.clock.t; self.env.submit(seed=3)
        self.assertEqual(self.env.worker.run_forever(poll_s=3, idle_exit_after_s=9, sleep=sleep), "idle_exit"); self.assertEqual(self.env.store.counts()["completed"], 1)

    def test_stop_event_ends_the_loop(self):
        stop = threading.Event(); stop.set(); self.assertEqual(self.env.worker.run_forever(stop=stop), "stopped")

    def test_logs_carry_no_photo_data_paths_or_user_ids(self):
        records = []
        class H(logging.Handler):
            def emit(self, rec): records.append(rec)
        h = H(); lg = logging.getLogger("worker"); lg.addHandler(h); lg.setLevel(logging.DEBUG); self.addCleanup(lg.removeHandler, h)
        self.env.worker.runner = FakeRunner("fail"); self.env.submit("alice-secret-user"); self.env.worker.process_one()
        blob = " ".join(str(v) for r in records for v in r.__dict__.values())
        self.assertTrue(records)
        for forbidden in ("alice-secret-user", "uploads/", "/secret", "gpu-node", "FAKEMP4", "\xff\xd8"):
            self.assertNotIn(forbidden, blob)


if __name__ == "__main__":
    unittest.main()
