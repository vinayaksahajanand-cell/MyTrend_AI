"""Stage C2.3: the hosted GPU controller loop and its entry point, on the in-memory ledger, the fake Pod and a fake demand probe. No network, no database, no real Pod."""
import io
import json
import os
import re
import tempfile
import unittest

from scripts import gpu_controller as entry
from worker.gpu_controller import HostedGpuController
from worker.gpu_ledger import GpuLedgerError, MemoryGpuLedger, PostgresGpuLedger, postgres_demand
from worker.pod_lifecycle import LifecyclePolicy
from worker.tests.fake_pod_control import FakeRunPod
from worker.tests.fake_readiness import FakeReadiness
from worker.tests.test_gpu_ledger import A, B, MemHarness, POD


class Dem:
    def __init__(self, v=(1, 0)):
        self.v = v

    def __call__(self):
        return self.v


class Base(unittest.TestCase):
    def setUp(self):
        self.h = MemHarness(); self.L = self.h.ledger; self.h.set_limits()
        self.pod = FakeRunPod(POD); self.dem = Dem((1, 0))
        self.L.demand_source = self.dem                                              # the jobs table the database-side stop check counts
        self.policy = LifecyclePolicy(approved_pod_id=POD, key_path="k", auto_start_enabled=True, auto_stop_enabled=True, idle_grace_s=60, start_timeout_s=120, init_timeout_s=60,
                                      stop_verify_timeout_s=30, min_restart_gap_s=0, max_starts_per_day=3)

    def ctl(self, who=A, policy=None, ready=None, **kw):
        kw.setdefault("allow_auto_start", True)
        if ready is not None and not hasattr(ready, "poll"):
            ready = FakeReadiness(ready)                                             # a plain function scripts the answer: list of problems, [] = ready
        self.ready = ready or FakeReadiness()
        return HostedGpuController(policy or self.policy, kw.pop("ledger", self.L), kw.pop("pod", self.pod), kw.pop("dem", self.dem), self.ready, holder=who,
                                   clock=lambda: self.h.t, drain_s=15, **kw)

    def go_on(self, c, secs, step=10):
        for _ in range(int(secs / step)):
            self.h.advance(step); c.tick()

    def sess(self):
        return self.L.sessions[-1] if self.L.sessions else None

    def active(self):
        c = self.ctl()
        for _ in range(4):
            self.h.advance(2); c.tick()
        self.assertEqual(self.sess()["state"], "active", self.sess())
        return c

    def events(self, kind):
        return [e for e in self.L.events if e["kind"] == kind]


class TestStartAndReady(Base):
    def test_a_queued_job_starts_the_pod_once_and_the_session_becomes_active(self):
        c = self.active()
        self.assertEqual(self.pod.start_calls, 1)
        self.assertEqual(self.pod.stop_calls, 0)
        self.assertEqual(c.snapshot()["phase"], "active")

    def test_nothing_is_started_without_queued_work(self):
        self.dem.v = (0, 0)
        c = self.ctl(); self.go_on(c, 100)
        self.assertEqual((self.pod.start_calls, len(self.L.sessions)), (0, 0))

    def test_unknown_demand_never_starts_a_pod(self):
        self.dem.v = None
        c = self.ctl(); self.go_on(c, 100)
        self.assertEqual((self.pod.start_calls, len(self.L.sessions)), (0, 0))

    def test_start_needs_both_the_policy_flag_and_the_explicit_flag(self):
        for pol, allow in ((self.policy, False), (LifecyclePolicy(approved_pod_id=POD, key_path="k", auto_start_enabled=False, auto_stop_enabled=True), True)):
            c = self.ctl(policy=pol, allow_auto_start=allow); self.go_on(c, 60)
            self.assertEqual((self.pod.start_calls, len(self.L.sessions)), (0, 0))
        self.assertEqual(len(self.events("start_refused")), 2)                      # one event per controller instance, not one per tick

    def test_a_ledger_refusal_stops_the_start_and_is_logged_once(self):
        self.L.limits["daily_cap_usd"] = 0.05; self.L.limits["session_cap_usd"] = 0.05
        c = self.ctl(); self.go_on(c, 100)
        self.assertEqual((self.pod.start_calls, len(self.L.sessions)), (0, 0))
        self.assertEqual(len(self.events("start_refused")), 1)

    def test_a_price_above_the_ceiling_is_not_started(self):
        self.pod.cost_per_hr = 0.75
        c = self.ctl(); self.go_on(c, 60)
        self.assertEqual(self.pod.start_calls, 0)

    def test_a_provider_refusal_abandons_the_session_and_backs_off(self):
        self.pod.capacity_until_start = 1
        c = self.ctl(); self.go_on(c, 20)
        self.assertEqual((self.pod.start_calls, self.sess()["state"], c.failures), (1, "abandoned", 1))

    def test_an_unknown_start_is_never_repeated(self):
        from worker.pod_control import PodControlError
        self.pod.start_error = PodControlError("timeout")
        c = self.ctl(); self.go_on(c, 25)
        self.assertEqual((self.pod.start_calls, len(self.L.sessions), self.L.actions[0]["state"]), (1, 1, "unknown"))   # unresolved: nothing is sent again
        self.go_on(c, 40)
        self.assertEqual(self.L.sessions[0]["state"], "abandoned")                   # decided by the status check (Pod still stopped after the settle time), not by a retry
        self.assertEqual(self.pod.start_calls, 1)                                    # the next start waits for the backoff
        self.go_on(c, 600)
        self.assertLessEqual(self.pod.start_calls, 3)                                # a doubtful start cannot loop: failures pause automatic start
        self.assertTrue(c.paused)

    def test_identity_failure_after_start_stops_the_pod_and_pauses(self):
        c = self.ctl()
        self.h.advance(2); c.tick()
        self.pod.gpu_name = self.pod.gpu_id = "NVIDIA A100"
        self.go_on(c, 60, 5)
        self.assertEqual((self.sess()["state"], self.pod.status, c.paused), ("ended", "EXITED", True))

    def test_a_pod_that_never_becomes_ready_is_stopped_after_the_init_timeout(self):
        c = self.ctl(ready=lambda i: ["models missing"])
        self.go_on(c, 80, 5)
        self.assertEqual((self.sess()["state"], self.pod.status, self.pod.stop_calls), ("ended", "EXITED", 1))
        self.assertEqual((len(self.L.sessions), c.failures), (1, 1))                  # the failure backs off: no immediate second start
        self.go_on(c, 600, 5)
        self.assertEqual(c.paused, True)                                             # repeated failures pause automatic start
        self.assertLessEqual(self.pod.start_calls, 3)


class TestReadinessC25(Base):
    """C2.4/C2.5: readiness results, the durable pause, the evidence check, mark_ready, and the claim gate while a session has not become active."""
    def mismatch(self, info):
        from worker.gpu_readiness import HostKeyMismatch
        raise HostKeyMismatch("the Pod's SSH host key does not match the pinned key")

    def kinds(self):
        return [e["kind"] for e in self.L.events]

    def test_a_host_key_mismatch_pauses_durably_before_the_stop_and_alerts(self):
        c = self.ctl(ready=self.mismatch); self.go_on(c, 80, 5)
        self.assertEqual((self.sess()["state"], self.pod.status, self.pod.stop_calls), ("ended", "EXITED", 1))
        self.assertEqual((self.L.pause["paused"], self.L.pause["kind"]), (True, "readiness_fatal"))
        self.assertLess(self.kinds().index("gpu_paused"), self.kinds().index("session_stopping"))     # the pause is written FIRST
        self.assertIn("PAUSED", c.snapshot()["needs_attention"])
        self.assertEqual(len(self.events("readiness_fatal")), 1)
        self.go_on(c, 600, 5)
        self.assertEqual((self.pod.start_calls, len(self.L.sessions)), (1, 1))

    def test_a_persistent_failure_pauses_after_one_failed_start(self):
        c = self.ctl(ready=lambda i: ("persistent", ["a model differs from the manifest"])); self.go_on(c, 80, 5)
        self.assertEqual((self.L.pause["kind"], self.pod.start_calls, self.sess()["state"]), ("readiness_persistent", 1, "ended"))
        self.go_on(c, 600, 5)
        self.assertEqual(self.pod.start_calls, 1)

    def test_a_transient_failure_retries_until_the_init_timeout_then_backs_off(self):
        c = self.ctl(ready=lambda i: ["the Pod could not be reached over SSH"]); self.go_on(c, 40, 5)
        self.assertEqual((self.sess()["state"], self.pod.stop_calls, self.L.pause["paused"]), ("initializing", 0, False))
        self.go_on(c, 60, 5)
        self.assertEqual((self.L.sessions[0]["state"], c.failures, self.L.pause["paused"]), ("ended", 1, False))        # a later start waits for the backoff and is counted

    def test_the_owner_clear_then_reset_allows_a_later_start_but_reset_alone_does_not(self):
        c = self.ctl(ready=self.mismatch); self.go_on(c, 80, 5)
        c.reset(); self.go_on(c, 60, 5)
        self.assertTrue(c.paused)                                                       # reset() never clears the database pause
        self.assertEqual(self.pod.start_calls, 1)
        self.assertEqual(self.L.clear_pause("too short")["reason"], "note_required")
        self.assertTrue(self.L.clear_pause("owner checked the host key in the console")["ok"])
        self.assertTrue(c.paused)                                                       # still paused in this process until reset()
        self.ready.fn = None; c.reset(); self.go_on(c, 80, 5)
        self.assertFalse(c.paused)
        self.assertEqual(self.pod.start_calls, 2)

    def test_a_restart_or_takeover_cannot_clear_the_pause(self):
        c = self.ctl(ready=self.mismatch); self.go_on(c, 80, 5)
        c2 = self.ctl(who=B)                                                             # a fresh process: no memory of the failure
        self.h.advance(70); self.go_on(c2, 200, 5)                                       # the first lease has expired: B takes over
        self.assertTrue(c2.paused)
        self.assertEqual((self.pod.start_calls, len(self.L.sessions)), (1, 1))
        self.assertEqual(self.L.open_session(B, self.L.lease["fencing"], POD, 0.5, 0.5, 1.0, 3, 120.0, 0.05)["reason"], "paused")       # the database refuses too

    def test_an_unreadable_pause_state_never_starts_a_pod(self):
        self.L.pause_state = lambda: (_ for _ in ()).throw(GpuLedgerError("x"))
        c = self.ctl(); self.go_on(c, 60, 5)
        self.assertEqual((self.pod.start_calls, len(self.L.sessions)), (0, 0))
        self.assertTrue(c.paused)

    def test_a_pause_that_cannot_be_written_is_retried_and_the_pod_is_still_stopped(self):
        real, n = self.L.set_pause, [0]

        def flaky(*a, **k):
            n[0] += 1
            if n[0] <= 3:
                raise GpuLedgerError("down")
            return real(*a, **k)
        self.L.set_pause = flaky
        c = self.ctl(ready=self.mismatch); self.go_on(c, 80, 5)
        self.assertEqual((self.sess()["state"], self.pod.status), ("ended", "EXITED"))
        self.assertTrue(self.L.pause["paused"])                                          # written on a later tick
        self.assertGreater(n[0], 3)

    def test_consecutive_never_ready_sessions_survive_a_restart_and_pause(self):
        for i in range(3):
            c = self.ctl(ready=lambda i: ["models missing"], who=A if i % 2 == 0 else B); self.h.advance(70)
            self.go_on(c, 400, 5)
            if self.L.pause["paused"]:
                break
        self.assertTrue(self.L.pause["paused"])
        self.assertEqual(self.L.pause["kind"], "start_failures")
        self.assertLessEqual(self.pod.start_calls, 3)

    def test_an_adopted_initializing_session_under_a_durable_pause_is_stopped(self):
        c = self.ctl(ready=lambda i: ["slow"]); self.h.advance(2); c.tick(); c.tick()
        self.assertEqual(self.sess()["state"], "initializing")
        self.L.pause.update(paused=True, kind="readiness_persistent", reason="x", set_at=self.h.t)
        self.go_on(c, 40, 5)
        self.assertEqual(self.sess()["state"], "ended")

    def test_the_claim_gate_is_closed_from_the_start_until_active_and_through_a_failed_stop(self):
        c = self.ctl(ready=lambda i: ["slow"]); self.h.advance(2); c.tick()
        self.assertTrue(self.L.claims_blocked())                                         # starting
        self.go_on(c, 20, 5)
        self.assertEqual(self.sess()["state"], "initializing")
        self.assertTrue(self.L.claims_blocked())
        self.h.advance(500)                                                              # lease and any gate TTL long expired: still closed, no TTL
        self.assertTrue(self.L.claims_blocked())
        c = self.ctl(who=B, ready=lambda i: ("persistent", ["x"])); self.go_on(c, 200, 5)
        self.assertEqual(self.sess()["state"], "ended")
        self.assertFalse(self.L.claims_blocked())                                        # released only when the session ended

    def test_the_gate_is_open_once_the_session_is_active(self):
        c = self.active()
        self.assertFalse(self.L.claims_blocked())
        self.assertIsNotNone(self.sess()["ready_evidence"])

    def test_evidence_the_controller_cannot_confirm_is_rejected_and_never_activates(self):
        c = self.ctl(ready=FakeReadiness(verify_problems=["the manifest digest in the evidence is not the one of the local manifest"])); self.go_on(c, 80, 5)
        self.assertNotIn("session_active", self.kinds())
        self.assertEqual((self.L.pause["kind"], self.sess()["state"]), ("readiness_persistent", "ended"))
        self.assertTrue(self.ready.verified)                                             # verify() ran before mark_ready

    def test_the_database_refusing_the_activation_stops_the_pod(self):
        c = self.ctl(); self.h.advance(2); c.tick()
        self.L.guard_installed = False
        self.go_on(c, 60, 5)
        self.assertEqual((self.sess()["state"], self.L.pause["kind"]), ("ended", "readiness_persistent"))

    def test_an_exception_inside_the_check_is_a_problem_not_a_crash_and_the_check_gets_the_key(self):
        seen = []

        def bad(info):
            seen.append(info); raise RuntimeError("secret-detail-77")
        c = self.ctl(ready=bad); self.go_on(c, 30, 5)
        self.assertTrue(seen and seen[0].running)
        self.assertFalse(self.L.pause["paused"])
        self.assertNotIn("secret-detail-77", json.dumps(c.snapshot(), default=str))
        k = self.ready.keys[0]
        self.assertEqual((k.session_id, k.fencing, k.pod_id), (self.sess()["id"], self.L.lease["fencing"], POD))

    def test_an_identity_failure_pauses_durably_before_the_readiness_check_runs(self):
        c = self.ctl(ready=lambda i: self.fail("not reached"))
        self.h.advance(2); c.tick()
        self.pod.gpu_name = self.pod.gpu_id = "NVIDIA A100"
        self.go_on(c, 60, 5)
        self.assertEqual(self.L.pause["kind"], "readiness_persistent")

    def test_the_readiness_check_is_cancelled_when_the_session_leaves_initializing_and_on_close(self):
        c = self.active()
        self.assertGreater(self.ready.cancels, 0)
        c.close()
        self.assertEqual(self.ready.shutdowns, 1)

    def test_a_pod_that_cannot_become_ready_is_not_started_at_all(self):
        c = self.ctl(ready=FakeReadiness(start_problems=["the provider boot identity is UNVERIFIED"])); self.go_on(c, 60, 5)
        self.assertEqual((self.pod.start_calls, len(self.L.sessions)), (0, 0))
        self.assertIn("UNVERIFIED", self.L.events[-1]["detail"])


class TestIdleDrainStop(Base):
    def test_idle_goes_through_draining_then_stops_and_ends_only_after_the_pod_is_stopped(self):
        c = self.active(); self.dem.v = (0, 0)
        self.go_on(c, 70)
        self.assertEqual(self.sess()["state"], "draining")
        self.assertEqual(self.pod.stop_calls, 0)
        self.go_on(c, 30)
        self.assertEqual((self.sess()["state"], self.pod.status, self.pod.stop_calls), ("ended", "EXITED", 1))

    def test_work_appearing_during_the_drain_cancels_the_stop(self):
        c = self.active(); self.dem.v = (0, 0)
        self.go_on(c, 70)
        self.assertEqual(self.sess()["state"], "draining")
        self.dem.v = (1, 0); self.go_on(c, 10)
        self.assertEqual((self.sess()["state"], self.pod.stop_calls), ("active", 0))

    def test_unknown_demand_is_busy_and_never_stops_for_idleness(self):
        c = self.active(); self.dem.v = None
        self.go_on(c, 400)
        self.assertEqual((self.sess()["state"], self.pod.stop_calls), ("active", 0))

    def test_unknown_demand_during_the_drain_returns_to_active(self):
        c = self.active(); self.dem.v = (0, 0)
        self.go_on(c, 70); self.dem.v = None; self.go_on(c, 10)
        self.assertEqual((self.sess()["state"], self.pod.stop_calls), ("active", 0))

    def test_a_stop_that_does_not_take_is_retried_a_limited_number_of_times_then_reported(self):
        c = self.active(); self.dem.v = (0, 0); self.pod.ignore_stop = True
        self.go_on(c, 400)
        self.assertEqual((self.sess()["state"], self.pod.stop_calls), ("stopping", 3))
        self.assertIn("could NOT be confirmed", c.snapshot()["needs_attention"])
        self.assertIn("RunPod console", c.snapshot()["needs_attention"])

    def test_an_unknown_stop_blocks_closing_the_session_until_reconciled(self):
        from worker.pod_control import PodControlError
        c = self.active(); self.dem.v = (0, 0); self.pod.stop_error = PodControlError("timeout"); self.pod.ignore_stop = True
        self.go_on(c, 100)
        self.assertEqual(self.pod.stop_calls, 1)                                     # unresolved: no blind second stop
        self.assertEqual(self.sess()["state"], "stopping")
        self.pod.stop_error = None; self.pod.ignore_stop = False; self.pod.status = "EXITED"
        self.go_on(c, 100)
        self.assertEqual(self.sess()["state"], "ended")

    def test_with_automatic_stop_off_nothing_is_stopped_and_the_owner_is_told(self):
        pol = LifecyclePolicy(approved_pod_id=POD, key_path="k", auto_start_enabled=True, auto_stop_enabled=False, idle_grace_s=60, min_restart_gap_s=0, max_starts_per_day=3)
        c = self.ctl(policy=pol)
        for _ in range(4):
            self.h.advance(2); c.tick()
        self.dem.v = (0, 0); self.go_on(c, 200)
        self.assertEqual(self.pod.stop_calls, 0)
        self.assertIn("RunPod console", c.snapshot()["needs_attention"])


class TestBudgetStop(Base):
    def test_budget_used_stops_even_with_queued_work(self):
        c = self.active()
        self.go_on(c, 3600, 15)
        self.assertEqual(self.L.sessions[0]["state"], "active")
        self.dem.v = (1, 0); self.go_on(c, 150, 15)
        self.assertEqual((self.L.sessions[0]["state"], self.pod.stop_calls), ("ended", 1))

    def test_a_job_in_progress_gets_a_bounded_overrun_then_the_pod_is_stopped(self):
        c = self.active(); self.dem.v = (0, 1)
        self.go_on(c, 3800, 15)
        self.assertEqual(self.sess()["state"], "active")                              # budget used but a job is processing: allowed to finish
        self.go_on(c, 900, 15)
        self.assertEqual((self.sess()["state"], self.pod.stop_calls), ("ended", 1))   # past the overrun limit: stopped anyway

    def test_unknown_demand_does_not_prevent_the_budget_stop(self):
        c = self.active(); self.dem.v = None
        self.go_on(c, 5000, 15)
        self.assertEqual(self.sess()["state"], "ended")


class TestClaimGate(Base):
    def drained(self):
        c = self.active(); self.dem.v = (0, 0)
        self.go_on(c, 70)
        self.assertEqual(self.sess()["state"], "draining")
        return c

    def test_entering_draining_blocks_claims_and_the_gate_holds_until_the_pod_is_stopped(self):
        c = self.active()
        self.assertFalse(self.L.claims_blocked())
        self.dem.v = (0, 0); self.go_on(c, 70)
        self.assertTrue(self.L.claims_blocked())
        self.go_on(c, 20)
        self.assertEqual(self.L.sessions[0]["state"], "ended")
        self.assertFalse(self.L.claims_blocked())

    def test_the_gate_stays_up_while_the_pod_is_stopping_even_for_a_long_retry_period(self):
        c = self.active(); self.dem.v = (0, 0); self.pod.ignore_stop = True
        for _ in range(40):
            self.h.advance(10); c.tick()
            if self.sess()["state"] == "stopping":
                self.assertTrue(self.L.claims_blocked())                              # renewed every tick, far beyond one TTL

    def test_work_during_the_drain_cancels_it_and_unblocks_at_once(self):
        c = self.drained()
        self.assertTrue(self.L.claims_blocked())
        self.dem.v = (1, 0); self.go_on(c, 10)
        self.assertEqual((self.sess()["state"], self.L.claims_blocked(), self.pod.stop_calls), ("active", False, 0))

    def test_unknown_demand_during_the_drain_cancels_it(self):
        c = self.drained()
        self.dem.v = None; self.go_on(c, 10)
        self.assertEqual((self.sess()["state"], self.L.claims_blocked(), self.pod.stop_calls), ("active", False, 0))

    def test_the_stop_is_refused_by_the_database_when_a_job_appears_between_the_probe_and_the_stop(self):
        c = self.drained()
        self.L.demand_source = lambda: (1, 0)                                         # the controller's own probe still says idle (self.dem), the database count does not
        self.go_on(c, 20)
        self.assertEqual((self.sess()["state"], self.L.claims_blocked(), self.pod.stop_calls), ("active", False, 0))
        self.assertEqual(len(self.events("session_stopping")), 0)

    def test_a_processing_job_blocks_the_idle_stop_and_is_never_interrupted(self):
        c = self.drained()
        self.L.demand_source = lambda: (0, 1)
        self.go_on(c, 20)
        self.assertEqual(self.pod.stop_calls, 0)

    def test_a_controller_crash_while_draining_lets_claims_resume_by_themselves(self):
        c = self.drained()
        self.assertTrue(self.L.claims_blocked())
        self.h.advance(70)                                                            # the controller is gone: no renewals
        self.assertFalse(self.L.claims_blocked())
        self.assertEqual(self.pod.stop_calls, 0)

    def test_a_replacement_controller_adopts_the_draining_session_and_finishes_or_cancels_it(self):
        c = self.drained()
        self.h.advance(70)                                                            # old lease and gate are gone
        b = self.ctl(B)
        for _ in range(4):
            self.h.advance(2); b.tick()
        self.assertEqual(self.sess()["fencing"], 2)
        self.assertTrue(self.L.claims_blocked())                                      # the new owner re-established the gate for its own token
        self.go_on(b, 40)
        self.assertEqual((self.L.sessions[0]["state"], self.pod.stop_calls), ("ended", 1))
        self.assertFalse(self.L.claims_blocked())

    def test_a_replacement_controller_with_work_waiting_returns_to_active(self):
        c = self.drained()
        self.h.advance(70); self.dem.v = (2, 0)
        b = self.ctl(B)
        for _ in range(6):
            self.h.advance(2); b.tick()
        self.assertEqual((self.sess()["state"], self.L.claims_blocked(), self.pod.stop_calls), ("active", False, 0))

    def test_lease_expiry_mid_drain_voids_the_gate_and_the_old_controller_cannot_stop(self):
        c = self.drained()
        self.h.advance(65)                                                            # lease (60 s) expired, no tick
        self.assertFalse(self.L.claims_blocked())
        self.assertEqual(c.tick()["phase"], "lease_lost")                              # an expired lease cannot be renewed
        snap = c.tick()
        self.assertEqual(snap["fencing"], 2)                                           # the same process had to take a NEW token (and recover) after its lease expired
        self.assertEqual(self.pod.stop_calls, 0)                                       # and nothing was stopped by the old token

    def test_a_ledger_failure_while_renewing_the_gate_never_stops_the_pod(self):
        c = self.drained()
        real = self.L.begin_drain
        self.L.begin_drain = lambda *a, **k: (_ for _ in ()).throw(GpuLedgerError("down"))
        self.go_on(c, 100)
        self.L.begin_drain = real
        self.assertEqual(self.pod.stop_calls, 0)
        self.assertFalse(self.L.claims_blocked())                                      # lapsed after the TTL: claims resume, nothing was stopped


class TestUnownedPod(Base):
    def test_a_running_pod_without_a_session_is_stopped_never_adopted(self):
        self.pod.status = "RUNNING"; self.dem.v = (0, 0)
        c = self.ctl(); self.go_on(c, 60)
        self.assertEqual((self.pod.stop_calls, self.pod.status, len(self.L.sessions), self.pod.start_calls), (1, "EXITED", 0, 0))
        self.assertEqual(len(self.events("unowned_pod_stop")), 1)

    def test_also_a_starting_pod_without_a_session(self):
        self.pod.status = "STARTING"; self.dem.v = (0, 0)
        c = self.ctl(); self.go_on(c, 30)
        self.assertEqual((self.pod.stop_calls, len(self.L.sessions), self.pod.start_calls), (1, 0, 0))

    def test_a_stop_that_does_not_take_is_limited_and_reported(self):
        self.pod.status = "RUNNING"; self.pod.ignore_stop = True
        c = self.ctl(); self.go_on(c, 400)
        self.assertEqual(self.pod.stop_calls, 3)
        self.assertIn("RunPod console", c.snapshot()["needs_attention"])

    def test_with_automatic_stop_off_it_only_reports(self):
        self.pod.status = "RUNNING"
        pol = LifecyclePolicy(approved_pod_id=POD, key_path="k", auto_stop_enabled=False)
        c = self.ctl(policy=pol); self.go_on(c, 60)
        self.assertEqual(self.pod.stop_calls, 0)
        self.assertIn("billing", c.snapshot()["needs_attention"])

    def test_the_controller_only_ever_talks_about_the_approved_pod(self):
        self.pod.status = "RUNNING"
        c = self.ctl(); self.go_on(c, 30)
        self.assertEqual(set(self.pod.ids), {POD})


class TestControllersAndRecovery(Base):
    def test_a_second_controller_stays_in_standby_and_does_nothing(self):
        a = self.ctl(A); b = self.ctl(B)
        a.tick()
        for _ in range(5):
            self.assertEqual(b.tick()["phase"], "standby")
        self.assertEqual(self.pod.start_calls, 1)

    def test_a_crashed_controller_is_replaced_and_the_start_is_not_repeated(self):
        a = self.ctl(A)
        a.tick()                                                                      # A reserved, sent the start and dies
        self.assertEqual(self.sess()["state"], "starting")
        self.h.advance(70)
        b = self.ctl(B)
        for _ in range(5):
            self.h.advance(2); b.tick()
        self.assertEqual(self.pod.start_calls, 1)
        self.assertEqual((self.sess()["state"], self.sess()["fencing"]), ("active", 2))   # adopted by the new token
        self.assertEqual(len(self.L.sessions), 1)

    def test_a_crash_before_the_send_is_cleaned_up_without_a_start(self):
        a = self.ctl(A); a.tick()                                                     # make a session, then pretend the send never happened
        self.pod.status = "EXITED"; self.pod.start_calls = 0
        for ac in self.L.actions:
            ac["state"] = "intended"                                                  # as if the process died between reservation and authorization
        self.h.advance(70)
        b = self.ctl(B, allow_auto_start=False)
        for _ in range(12):
            self.h.advance(10); b.tick()
        self.assertEqual((self.sess()["state"], self.pod.start_calls), ("abandoned", 0))

    def test_a_ledger_outage_fails_closed(self):
        class Down(MemoryGpuLedger):
            def acquire_lease(self, *a, **k):
                raise GpuLedgerError("down")
        c = self.ctl(ledger=Down())
        for _ in range(5):
            self.assertEqual(c.tick()["phase"], "ledger_unavailable")
        self.assertEqual((self.pod.start_calls, self.pod.stop_calls), (0, 0))

    def test_an_unreadable_pod_status_changes_nothing(self):
        c = self.active(); self.dem.v = (0, 0)
        self.pod.fail_auth = True
        self.go_on(c, 300)
        self.assertEqual((self.sess()["state"], self.pod.stop_calls), ("active", 0))
        self.assertEqual(self.pod.start_calls, 1)

    def test_a_pod_stopped_from_outside_closes_the_session(self):
        c = self.active(); self.pod.status = "EXITED"
        self.go_on(c, 20)
        self.assertEqual(self.L.sessions[0]["state"], "ended")
        self.assertEqual(len(self.events("external_stop")), 1)

    def test_losing_the_lease_stops_all_action(self):
        a = self.ctl(A)
        a.tick(); self.h.advance(70)
        b = self.ctl(B); b.tick()                                                     # B takes the expired lease
        calls = (self.pod.start_calls, self.pod.stop_calls)
        self.assertEqual(a.tick()["phase"], "lease_lost")
        self.assertEqual((self.pod.start_calls, self.pod.stop_calls), calls)

    def test_the_event_log_is_not_flooded_by_idle_ticks(self):
        self.dem.v = (0, 0)
        c = self.ctl(); self.go_on(c, 300)
        self.assertLess(len(self.L.events), 6)


class TestDemandProbe(unittest.TestCase):
    def test_postgres_demand_maps_every_failure_to_unknown(self):
        class L:
            def __init__(self, r): self.r = r
            def demand(self):
                if isinstance(self.r, Exception): raise self.r
                return self.r
        self.assertEqual(postgres_demand(L((2, 1)))(), (2, 1))
        for bad in (GpuLedgerError("x"), (-1, 0), (None, 0), KeyError("queued"), ("a", "b")):
            self.assertIsNone(postgres_demand(L(bad))(), bad)


class TestEntryPoint(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="gpuctl_")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.d, True))
        self.pol = os.path.join(self.d, "p.json")
        with open(self.pol, "w") as fh:
            json.dump({"approved_pod_id": POD, "key_path": "k"}, fh)
        self.env = {"GPU_LEDGER_DATABASE_URL": "postgresql://mytrend_controller:pw-sentinel-9@db.example.invalid/x", "RUNPOD_API_KEY": "key-sentinel-9"}

    def go(self, argv, env=None, **kw):
        out = io.StringIO()
        rc = entry.main(argv, environ=self.env if env is None else env, out=out, sleep=lambda s: None, **kw)
        return rc, out.getvalue()

    def test_exactly_one_mode_and_a_sane_interval(self):
        self.assertEqual(self.go(["--policy", self.pol])[0], 2)
        self.assertEqual(self.go(["--policy", self.pol, "--check", "--run"])[0], 2)
        self.assertEqual(self.go(["--policy", self.pol, "--run", "--interval", "60"])[0], 2)

    def test_check_is_offline_and_prints_no_secret(self):
        rc, text = self.go(["--policy", self.pol, "--check"])
        self.assertEqual(rc, 0); self.assertIn("Nothing was contacted", text)
        for s in ("pw-sentinel-9", "key-sentinel-9", "db.example"):
            self.assertNotIn(s, text)

    def test_missing_settings_name_the_variable_only(self):
        rc, text = self.go(["--policy", self.pol, "--check"], env={})
        self.assertEqual(rc, 1); self.assertIn("GPU_LEDGER_DATABASE_URL", text)
        rc, text = self.go(["--policy", self.pol, "--run"], env={"GPU_LEDGER_DATABASE_URL": self.env["GPU_LEDGER_DATABASE_URL"]})
        self.assertEqual(rc, 1); self.assertIn("RUNPOD_API_KEY", text); self.assertNotIn("pw-sentinel-9", text)

    def test_a_missing_or_bad_policy_is_refused(self):
        rc, text = self.go(["--policy", os.path.join(self.d, "none.json"), "--check"])
        self.assertEqual(rc, 1)

    def test_a_policy_with_auto_start_is_refused_before_anything_is_built(self):
        built = []
        real = entry.load_policy
        entry.load_policy = lambda p: LifecyclePolicy(approved_pod_id=POD, key_path="k", auto_start_enabled=True)
        try:
            rc, text = self.go(["--policy", self.pol, "--run"], ledger_factory=lambda d: built.append(1), control_factory=lambda: built.append(2))
        finally:
            entry.load_policy = real
        self.assertEqual((rc, built), (2, []))
        self.assertIn("never start", text)

    def test_run_with_fakes_ticks_and_never_starts_a_pod(self):
        h = MemHarness(); h.set_limits(); pod = FakeRunPod(POD)
        led = h.ledger
        led.demand = lambda: (3, 0)                                                   # queued work is waiting
        rc, text = self.go(["--policy", self.pol, "--run", "--max-ticks", "6"], ledger_factory=lambda d: led, control_factory=lambda: pod)
        self.assertEqual(rc, 0)
        self.assertEqual((pod.start_calls, pod.stop_calls, len(led.sessions)), (0, 0, 0))
        self.assertIn("phase=", text)
        self.assertLessEqual(led.lease["until"], h.t + 0.001)                         # the lease was released on exit

    def test_check_reports_pin_and_manifest_status_without_secrets(self):
        rc, text = self.go(["--policy", self.pol, "--check"])
        self.assertIn("NOT pinned", text)
        from worker import ssh_pin
        import base64, hashlib, struct
        raw = struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32) + bytes(range(32))
        pub = base64.b64encode(raw).decode()
        fp = ssh_pin.fingerprint(pub)
        with open(self.pol, "w") as fh:
            json.dump({"approved_pod_id": POD, "key_path": "k-sentinel-path", "ssh_host_key_type": "ssh-ed25519", "ssh_host_key_public": pub, "ssh_host_key_fingerprint": fp}, fh)
        rc, text = self.go(["--policy", self.pol, "--check"])
        self.assertEqual(rc, 0)
        self.assertIn("pinned (%s)" % fp, text)
        self.assertNotIn(pub, text); self.assertNotIn("k-sentinel-path", text)
        pol = entry.load_policy(self.pol)
        from worker.gpu_readiness import GpuReadiness
        self.assertIsInstance(entry.make_ready_check(pol, self.env), GpuReadiness)

    def test_an_unreadable_manifest_gives_an_empty_expectation(self):
        env = dict(self.env, MODEL_MANIFEST_SHA=os.path.join(self.d, "no.sha"), MODEL_MANIFEST_CRC=os.path.join(self.d, "no.crc"))
        self.assertEqual(entry.expected_sha_from_env(env), {})

    def test_sources_cannot_create_delete_restart_or_enable_start(self):
        root = os.path.join(os.path.dirname(__file__), "..", "..")
        for rel in ("worker/gpu_controller.py", "scripts/gpu_controller.py", "worker/gpu_readiness.py", "worker/ssh_pin.py", "scripts/ssh_pin.py"):
            src = open(os.path.join(root, rel), encoding="utf-8").read()
            self.assertIsNone(re.search(r"\.(terminate|delete|create|deploy|restart)\w*\(", src), rel)
        self.assertNotIn("allow_auto_start=True", open(os.path.join(root, "scripts/gpu_controller.py"), encoding="utf-8").read())


if __name__ == "__main__":
    unittest.main()
