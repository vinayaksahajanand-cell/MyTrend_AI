"""Scenario tests for the automatic GPU lifecycle (2026-12-07): one reusable Pod, start on the first job, reuse, idle stop, and the failure paths. Fake RunPod, fake Pod preparation, fake clock:
no network, no Pod, no GPU, no cost, no credentials. auto_start/auto_stop are switched on ONLY inside these fake rigs; the shipped policy keeps them off."""
import os
import tempfile
import threading
import unittest

from worker.errors import Code
from worker.pod_lifecycle import LifecycleRunner, State
from worker.runner import RunnerFailure
from worker.tests.fake_pod_control import FakeRunPod
from worker.tests.test_pod_lifecycle import POD, Rig, policy


class FakeInner:
    """Stands in for the RemotePodRunner behind LifecycleRunner."""
    def __init__(self, outcome="ok"):
        self.outcome, self.calls, self.cancel = outcome, 0, None
    def run(self, spec):
        self.calls += 1
        if self.outcome == "fail":
            raise RunnerFailure(Code.RUNNER_FAILED, "boom")
        if self.outcome == "crash":
            raise RuntimeError("worker crashed")
        return object()


class TestScenarios(unittest.TestCase):
    # ---- first job: stopped Pod is started once; running Pod is reused
    def test_first_job_starts_the_stopped_pod_once_and_a_running_pod_is_reused(self):
        r = Rig(); r.to_ready()
        self.assertEqual((r.pod.start_calls, r.m.state), (1, State.READY))
        r.m.begin_job(); r.m.end_job(10.0); r.queued = 2; r.tick(5); r.m.begin_job(); r.m.end_job(10.0)
        self.assertEqual(r.pod.start_calls, 1)                                                  # many jobs, one start, no second initialization
        self.assertEqual(r.prep.calls.count("hash"), 1)                                          # the models were verified once for this session, not again per job
        r2 = Rig(pod=FakeRunPod(POD, status="RUNNING")); r2.to_ready()
        self.assertEqual(r2.pod.start_calls, 0)

    def test_several_queued_jobs_keep_the_pod_up_until_the_queue_is_empty_then_it_stops_after_the_idle_period(self):
        r = Rig(); r.to_ready(); r.queued = 3
        for _ in range(3):
            r.m.begin_job(); r.clock.advance(60); r.m.end_job(60.0); r.queued -= 1; r.tick(10)
        self.assertEqual((r.queued, r.pod.stop_calls), (0, 0))                                   # empty queue but the idle period has not passed
        r.tick(int(r.pol.idle_grace_s / 6) + 2)
        self.assertEqual((r.m.state, r.pod.stop_calls, r.pod.status), (State.STOPPED, 1, "EXITED"))

    # ---- startup failures and timeouts
    def test_a_pod_that_never_becomes_reachable_times_out_and_is_stopped_not_left_billing(self):
        r = Rig(); r.pod.boot_polls = 10 ** 6; r.queued = 1
        r.m.tick(); self.assertEqual(r.m.state, State.STARTING)
        r.clock.advance(r.pol.start_timeout_s + 5); r.tick(3)
        self.assertIn(r.m.state, (State.STOPPED, State.STOPPING, State.ERROR))
        self.assertEqual(r.pod.start_calls, 1); self.assertGreaterEqual(r.pod.stop_calls, 1)     # the half-started Pod is stopped
        self.assertIn("start_timeout", [e.get("kind") for e in r.m._events if e["event"] == "failure"])   # the timeout was recorded as the failure
        self.assertEqual(r.m.readiness_problems() != [], True)                                    # jobs stay queued

    def test_a_pod_whose_checks_never_pass_times_out_in_initializing_and_is_stopped(self):
        r = Rig(verify_ok=False); r.queued = 1
        for _ in range(8): r.tick()
        self.assertEqual(r.m.state, State.INITIALIZING)
        r.clock.advance(r.pol.init_timeout_s + 10); r.tick(4)
        self.assertGreaterEqual(r.pod.stop_calls, 1); self.assertNotIn(r.m.state, (State.READY, State.BUSY, State.IDLE))

    def test_start_failures_back_off_and_pause_without_a_start_loop(self):
        r = Rig(); r.pod.capacity_until_start = 99; r.queued = 1
        for _ in range(60):
            r.tick(step=40)
        self.assertLessEqual(r.pod.start_calls, r.pol.max_start_attempts)                        # bounded: no endless retry loop
        self.assertTrue(r.m.sticky_error)

    # ---- duplicate requests
    def test_concurrent_ticks_and_jobs_never_send_a_second_start_or_a_second_stop(self):
        r = Rig(); r.queued = 5
        ts = [threading.Thread(target=r.m.tick) for _ in range(8)]; [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(r.pod.start_calls, 1)
        r.to_ready(); r.queued = 0; r.pod.ignore_stop = True; r.clock.advance(r.pol.idle_grace_s + 1)
        ts = [threading.Thread(target=r.m.tick) for _ in range(8)]; [t.start() for t in ts]; [t.join() for t in ts]
        r.tick(5, step=1.0)                                                                       # still inside the stop-verification window
        self.assertEqual(r.pod.stop_calls, 1)

    # ---- worker failure and worker crash
    def test_a_failed_job_releases_the_pod_for_the_idle_timer_and_the_next_job_runs(self):
        r = Rig(); r.to_ready(); r.queued = 0
        lr = LifecycleRunner(FakeInner("fail"), r.m)
        with self.assertRaises(RunnerFailure): lr.run(None)
        self.assertEqual(r.m.active, 0)                                                           # the failed job is not counted as active forever
        self.assertTrue(r.m.usable); self.assertEqual(r.pod.stop_calls, 0)                        # no stop right after a failure (the idle period starts now)
        lr2 = LifecycleRunner(FakeInner("ok"), r.m); lr2.run(None)                                # the next job works on the same Pod
        r.tick(int(r.pol.idle_grace_s / 6) + 2); self.assertEqual(r.m.state, State.STOPPED)

    def test_a_crashing_job_thread_still_releases_the_active_count(self):
        r = Rig(); r.to_ready()
        with self.assertRaises(RuntimeError): LifecycleRunner(FakeInner("crash"), r.m).run(None)
        self.assertEqual(r.m.active, 0)

    def test_a_job_row_stuck_in_processing_never_lets_the_pod_stop_until_it_is_recovered(self):
        r = Rig(); r.to_ready(); r.queued = 0; r.processing = 1                                   # a crashed worker left the row 'processing'
        r.tick(int(3 * r.pol.idle_grace_s / 6)); self.assertEqual(r.pod.stop_calls, 0)            # safe side: never stop under a job it cannot rule out
        r.processing = 0; r.queued = 1                                                            # the janitor requeued it after the lease expired
        r.tick(5); self.assertEqual(r.pod.stop_calls, 0); self.assertTrue(r.m.usable)             # and the same Pod serves it
        r.queued = 0; r.tick(int(r.pol.idle_grace_s / 6) + 2); self.assertEqual(r.m.state, State.STOPPED)

    def test_a_restarted_worker_adopts_the_running_pod_and_still_stops_it_when_idle(self):
        pod = FakeRunPod(POD, status="RUNNING")
        r = Rig(pod=pod); r.queued = 0
        r.tick(); self.assertEqual(r.m.state, State.INITIALIZING)                                  # a fresh manager (worker restarted) finds the Pod already running and takes over
        r.tick(3); self.assertTrue(r.m.usable)
        r.tick(int(r.pol.idle_grace_s / 6) + 3)
        self.assertEqual((r.m.state, pod.status, pod.start_calls), (State.STOPPED, "EXITED", 0))

    # ---- never terminate / delete; manual override
    def test_a_job_arriving_during_the_idle_countdown_cancels_it_and_the_countdown_restarts_afterwards(self):
        r = Rig(); r.to_ready(); r.queued = 0
        r.tick(int(0.8 * r.pol.idle_grace_s / 6))                                                  # 80% of the idle period has passed
        r.queued = 1; r.tick(3); self.assertEqual((r.pod.stop_calls, r.m.usable), (0, True))        # a job arrived: no stop
        r.m.begin_job(); r.clock.advance(30); r.m.end_job(30.0); r.queued = 0
        r.tick(int(0.8 * r.pol.idle_grace_s / 6)); self.assertEqual(r.pod.stop_calls, 0)            # the countdown restarted from zero, not resumed at 80%
        r.tick(int(0.4 * r.pol.idle_grace_s / 6) + 2); self.assertEqual((r.m.state, r.pod.stop_calls), (State.STOPPED, 1))

    def test_a_queued_job_that_vanishes_restarts_the_idle_period_instead_of_stopping_at_once(self):
        r = Rig(); r.to_ready(); r.queued = 0
        r.tick(int(0.9 * r.pol.idle_grace_s / 6)); r.queued = 1; r.tick(2); r.queued = 0          # e.g. the user deleted it before it was claimed
        r.tick(2); self.assertEqual(r.pod.stop_calls, 0)
        r.tick(int(r.pol.idle_grace_s / 6) + 2); self.assertEqual(r.pod.stop_calls, 1)

    def test_stop_eligibility_needs_auto_stop_on_zero_queued_zero_processing_zero_active_and_the_idle_period(self):
        r = Rig(pol=policy(auto_stop_enabled=False)); r.to_ready(); r.queued = 0
        r.tick(int(3 * r.pol.idle_grace_s / 6)); self.assertEqual((r.pod.stop_calls, r.m.usable), (0, True))   # auto-stop off: never stops by itself
        r = Rig(); r.to_ready(); r.queued = 0; r.m.begin_job()
        r.tick(int(3 * r.pol.idle_grace_s / 6)); self.assertEqual(r.pod.stop_calls, 0)             # an active job blocks the stop
        r.m.end_job(1.0); r.processing = 1; r.tick(int(3 * r.pol.idle_grace_s / 6)); self.assertEqual(r.pod.stop_calls, 0)   # a processing row blocks it
        r.processing = 0; r.tick(int(r.pol.idle_grace_s / 6) + 2); self.assertEqual(r.pod.stop_calls, 1)

    def test_only_start_and_stop_exist_and_no_model_file_is_ever_touched(self):
        r = Rig(); r.to_ready(); before = dict(r.prep.files); r.queued = 0; r.tick(int(r.pol.idle_grace_s / 6) + 3)
        self.assertEqual(set(r.pod.log), {"start", "stop"}); self.assertEqual(r.prep.files, before)
        for name in ("terminate", "delete", "create", "remove"):
            self.assertFalse(hasattr(r.pod, name))

    def test_manual_hold_prevents_automatic_start_and_automatic_stop(self):
        with tempfile.TemporaryDirectory() as d:
            hold = os.path.join(d, "lifecycle.hold"); open(hold, "w").close()
            r = Rig(); r.m.hold_path = hold; r.queued = 1; r.tick(5)
            self.assertEqual((r.pod.start_calls, r.m.state), (0, State.STOPPED))                  # the owner starts the Pod by hand: nothing automatic starts it
            self.assertTrue(r.m.snapshot()["manual_hold"])
            r2 = Rig(pod=FakeRunPod(POD, status="RUNNING")); r2.m.hold_path = hold; r2.to_ready(); r2.queued = 0
            r2.tick(int(3 * r2.pol.idle_grace_s / 6)); self.assertEqual(r2.pod.stop_calls, 0)       # a manually run Pod is adopted but never idle-stopped
            os.remove(hold); r2.tick(2); self.assertEqual(r2.m.state, State.STOPPED)               # hold removed: the normal idle stop resumes

    def test_the_shipped_defaults_keep_automatic_start_and_stop_off(self):
        from worker.pod_lifecycle import LifecyclePolicy
        p = LifecyclePolicy(POD, "C:/k/key")
        self.assertFalse(p.auto_start_enabled); self.assertFalse(p.auto_stop_enabled)
        r = Rig(pol=policy(auto_start_enabled=False, auto_stop_enabled=False, budget_confirmed_by_owner=False)); r.queued = 1; r.tick(10)
        self.assertEqual(r.pod.start_calls, 0)


if __name__ == "__main__":
    unittest.main()
