"""Stage C2.2: controller lease handling and fenced, durable provider actions, on the in-memory ledger and the fake RunPod. No network, no real Pod, no database."""
import os
import re
import unittest

from worker.gpu_actions import ControllerLease, GpuActionGate, verdict_for
from worker.gpu_ledger import GpuLedgerError, MemoryGpuLedger
from worker.pod_control import PodControlError, PodInfo
from worker.tests.fake_pod_control import FakeRunPod
from worker.tests.test_gpu_ledger import A, ASK, B, LIM, MemHarness, POD


class Base(unittest.TestCase):
    def setUp(self):
        self.h = MemHarness()
        self.L = self.h.ledger
        self.h.set_limits()
        self.pod = FakeRunPod(POD)

    def gate(self, who=A, ttl=60, ledger=None, pods=None, **kw):
        lease = ControllerLease(ledger or self.L, who, ttl)
        self.assertTrue(lease.acquire())
        g = GpuActionGate(ledger or self.L, lease, pods or self.pod, **kw)
        return lease, g

    def session(self, lease):
        self.assertTrue(self.L.mark_recovered(lease.holder, lease.fencing)["ok"])
        a = dict(ASK)
        r = self.L.open_session(lease.holder, lease.fencing, POD, a["rate"], a["req_session_cap"], a["req_daily_cap"], a["req_max_starts"], a["expected_job_s"], a["margin_usd"])
        self.assertTrue(r["ok"], r)
        return r["session_id"]

    def action(self, aid):
        return next(a for a in self.L.actions if a["id"] == aid)


class TestHappyPathAndRefusals(Base):
    def test_start_is_intended_authorized_sent_once_and_confirmed(self):
        lease, g = self.gate()
        sid = self.session(lease)
        r = g.start(sid, POD)
        self.assertEqual((r.ok, r.outcome), (True, "confirmed"))
        self.assertEqual(self.pod.start_calls, 1)
        self.assertEqual([a["state"] for a in self.L.actions], ["confirmed"])
        self.assertEqual([x["outcome"] for x in self.L.attempts], ["authorized", "confirmed"])

    def test_without_the_lease_nothing_is_sent(self):
        lease, g = self.gate()
        sid = self.session(lease)
        lease.fencing = None
        self.assertEqual((g.start(sid, POD).outcome, g.start(sid, POD).reason), ("refused", "no_lease"))
        self.assertEqual(self.pod.start_calls, 0)

    def test_a_controller_that_lost_the_lease_cannot_send(self):
        lease, g = self.gate(ttl=10)
        sid = self.session(lease)
        self.h.advance(11)
        lease2 = ControllerLease(self.L, B, 60)
        self.assertTrue(lease2.acquire())
        r = g.start(sid, POD)
        self.assertEqual((r.outcome, r.reason), ("refused", "stale_lease"))
        self.assertEqual(self.pod.start_calls, 0)

    def test_a_lease_that_is_nearly_over_does_not_authorize_a_call(self):
        lease, g = self.gate(ttl=25)
        sid = self.session(lease)
        r = g.start(sid, POD)                                                         # needs 20 s call + 10 s margin; 25 s left
        self.assertEqual((r.outcome, r.reason), ("refused", "lease_too_short"))
        self.assertEqual(self.pod.start_calls, 0)

    def test_a_client_with_a_longer_timeout_than_the_authorization_is_refused(self):
        self.pod.timeout_s = 60.0
        lease, g = self.gate()
        sid = self.session(lease)
        self.assertEqual(g.start(sid, POD).reason, "client_timeout_too_long")
        self.assertEqual(self.pod.start_calls, 0)

    def test_a_ledger_outage_before_the_send_means_nothing_is_sent(self):
        class Down(MemoryGpuLedger):
            def intend_action(self, *a, **k):
                raise GpuLedgerError("down")
        lease, g = self.gate()
        sid = self.session(lease)
        g.ledger = Down()
        r = g.start(sid, POD)
        self.assertEqual((r.outcome, r.reason), ("refused", "ledger_unavailable"))
        self.assertEqual(self.pod.start_calls, 0)

    def test_a_definite_refusal_is_failed_and_abandons_the_session_releasing_the_reservation(self):
        self.pod.fail_auth = True
        lease, g = self.gate()
        sid = self.session(lease)
        r = g.start(sid, POD)
        self.assertEqual(r.outcome, "failed")
        self.assertEqual(self.pod.start_calls, 1)
        self.assertEqual(self.L.sessions[0]["state"], "abandoned")
        self.assertIsNone(self.L.budget_status()["open_session"])

    def test_capacity_refusal_is_a_definite_failure_too(self):
        self.pod.capacity_until_start = 1
        lease, g = self.gate()
        sid = self.session(lease)
        self.assertEqual(g.start(sid, POD).outcome, "failed")
        self.assertEqual(self.L.attempts[-1]["outcome"], "refused")

    def test_stop_is_sent_once_for_a_stopping_session(self):
        self.pod.status = "RUNNING"
        lease, g = self.gate()
        sid = self.session(lease)
        self.L.set_session_state(A, lease.fencing, sid, "stopping", "idle")
        r = g.stop(sid, POD)
        self.assertEqual((r.ok, self.pod.stop_calls, self.pod.status), (True, 1, "EXITED"))

    def test_the_gate_has_no_way_to_create_or_delete_a_pod(self):
        src = open(os.path.join(os.path.dirname(__file__), "..", "gpu_actions.py"), encoding="utf-8").read()
        self.assertIsNone(re.search(r"\.(terminate|delete|create|deploy|restart)\w*\(", src))
        from worker.pod_control import PodControl
        self.assertEqual(sorted(n for n in vars(PodControl) if not n.startswith("_")), ["get", "start", "stop"])


class TestUnknownOutcomeIsReconciledNeverRetried(Base):
    def unknown_start(self):
        self.pod.start_error = PodControlError("timeout")
        lease, g = self.gate()
        sid = self.session(lease)
        r = g.start(sid, POD)
        self.assertEqual(r.outcome, "unknown")
        return lease, g, sid, r

    def test_after_an_unknown_start_no_second_start_is_ever_sent(self):
        lease, g, sid, r = self.unknown_start()
        for _ in range(3):
            again = g.start(sid, POD)
            self.assertEqual((again.outcome, again.reason), ("refused", "action_pending"))
        self.assertEqual(self.pod.start_calls, 1)
        self.assertEqual(self.pod.stop_calls, 0)

    def test_the_pod_is_running_so_the_start_is_applied_and_the_session_goes_on(self):
        lease, g, sid, r = self.unknown_start()
        self.pod.status = "STARTING"                                                  # the request did reach the provider
        self.assertEqual(g.reconcile()[0]["verdict"], "applied")
        self.assertEqual(self.action(r.action_id)["state"], "applied")
        self.assertEqual(self.L.sessions[0]["state"], "starting")
        self.assertTrue(self.L.set_session_state(A, lease.fencing, sid, "initializing", "ok")["ok"])
        self.assertEqual(self.pod.start_calls, 1)

    def test_a_pod_still_stopped_is_not_concluded_too_early_then_not_applied_after_the_settle_time(self):
        lease, g, sid, r = self.unknown_start()
        self.assertEqual(g.reconcile()[0]["verdict"], "pending")                      # the request may still be in flight at the provider
        self.assertEqual(self.action(r.action_id)["state"], "unknown")
        self.assertEqual(g.start(sid, POD).reason, "action_pending")
        self.h.advance(31)
        lease.renew()
        self.assertEqual(g.reconcile()[0]["verdict"], "not_applied")
        self.assertEqual(self.L.sessions[0]["state"], "abandoned")
        self.assertEqual(self.pod.start_calls, 1)                                      # still ONE start in total: reconciliation never sends

    def test_a_status_check_that_fails_changes_nothing(self):
        lease, g, sid, r = self.unknown_start()
        self.pod.fail_auth = True
        self.assertEqual(g.reconcile()[0]["verdict"], "pending")
        self.assertEqual(self.action(r.action_id)["state"], "unknown")

    def test_an_unknown_stop_is_reconciled_by_status_and_a_still_running_pod_can_be_stopped_again_only_after_that(self):
        self.pod.status = "RUNNING"
        lease, g = self.gate()
        sid = self.session(lease)
        self.L.set_session_state(A, lease.fencing, sid, "stopping", "idle")
        self.pod.stop_error = PodControlError("timeout")
        self.assertEqual(g.stop(sid, POD).outcome, "unknown")
        self.pod.stop_error = None
        self.assertEqual(g.stop(sid, POD).reason, "action_pending")
        self.assertEqual(self.pod.stop_calls, 1)
        self.h.advance(31)
        lease.renew()
        self.assertEqual(g.reconcile()[0]["verdict"], "not_applied")                  # still RUNNING after the settle time
        self.assertTrue(g.stop(sid, POD).ok)
        self.assertEqual(self.pod.stop_calls, 2)

    def test_the_session_cannot_be_closed_while_a_stop_is_unknown(self):
        self.pod.status = "RUNNING"
        lease, g = self.gate()
        sid = self.session(lease)
        self.L.set_session_state(A, lease.fencing, sid, "stopping", "idle")
        self.pod.stop_error = PodControlError("timeout")
        g.stop(sid, POD)
        self.assertEqual(self.L.set_session_state(A, lease.fencing, sid, "ended", "x")["reason"], "action_pending")

    def test_a_ledger_outage_after_the_send_keeps_the_authorized_row_for_recovery(self):
        lease, g = self.gate()
        sid = self.session(lease)
        real = self.L.resolve_action

        def boom(*a, **k):
            raise GpuLedgerError("down")
        self.L.resolve_action = boom
        r = g.start(sid, POD)
        self.L.resolve_action = real
        self.assertEqual((r.outcome, self.pod.start_calls), ("unknown", 1))
        self.assertEqual(self.action(r.action_id)["state"], "authorized")
        self.h.advance(25)                                                             # its 20 s call window is over
        lease.renew()
        out = g.reconcile()
        self.assertEqual(out[0]["verdict"], "applied")                                 # the fake Pod really started
        self.assertEqual(self.pod.start_calls, 1)


class TestCrashRecovery(Base):
    def test_a_crash_after_the_send_is_recovered_by_the_next_controller_without_a_second_start(self):
        la, ga = self.gate(who=A, ttl=60)
        sid = self.session(la)
        real = self.L.resolve_action
        self.L.resolve_action = lambda *a, **k: (_ for _ in ()).throw(GpuLedgerError("process died"))
        ga.start(sid, POD)                                                              # A sent the start and died before recording the answer
        self.L.resolve_action = real
        self.assertEqual(self.pod.status, "STARTING")
        self.h.advance(61)
        lb, gb = self.gate(who=B, ttl=30)
        self.assertEqual(self.L.open_session(B, lb.fencing, POD, 0.59, 0.6, 1.2, 3, 120, 0.1)["reason"], "recovery_pending")
        rec = gb.recover()
        self.assertTrue(rec["recovered"], rec)
        self.assertEqual(rec["reconciled"][0]["verdict"], "applied")
        s = self.L.budget_status()["open_session"]
        self.assertEqual((s["id"], s["fencing"]), (sid, lb.fencing))                    # adopted
        self.assertEqual(self.pod.start_calls, 1)
        self.assertTrue(self.L.set_session_state(B, lb.fencing, sid, "initializing", "adopted")["ok"])

    def test_a_crash_before_the_send_is_recovered_as_not_applied_and_the_session_is_abandoned(self):
        la, ga = self.gate(who=A, ttl=60)
        sid = self.session(la)
        i = self.L.intend_action(A, la.fencing, sid, POD, "start")
        self.assertTrue(self.L.authorize_action(A, la.fencing, i["action_id"], 20, 10)["ok"])        # authorized, then A died before sending anything
        self.h.advance(70)
        lb, gb = self.gate(who=B, ttl=30)
        rec = gb.recover()
        self.assertEqual(rec["reconciled"][0]["verdict"], "not_applied")
        self.assertTrue(rec["recovered"], rec)
        self.assertEqual(self.L.sessions[0]["state"], "abandoned")
        self.assertEqual(self.pod.start_calls, 0)

    def test_recovery_with_an_undecidable_action_stays_not_recovered_and_opens_nothing(self):
        la, ga = self.gate(who=A, ttl=60)
        sid = self.session(la)
        i = self.L.intend_action(A, la.fencing, sid, POD, "start")
        self.L.authorize_action(A, la.fencing, i["action_id"], 20, 10)
        self.h.advance(61)
        self.pod.get = lambda pid: PodInfo(POD, "ERROR")
        lb, gb = self.gate(who=B, ttl=30)
        rec = gb.recover()
        self.assertEqual((rec["recovered"], rec["reason"]), (False, "actions_pending"))
        self.assertEqual(self.pod.start_calls, 0)

    def test_two_controllers_only_one_can_ever_send(self):
        la, ga = self.gate(who=A, ttl=60)
        sid = self.session(la)
        lb = ControllerLease(self.L, B, 60)
        self.assertFalse(lb.acquire())
        gb = GpuActionGate(self.L, lb, self.pod)
        self.assertEqual(gb.start(sid, POD).reason, "no_lease")
        self.assertEqual(ga.start(sid, POD).outcome, "confirmed")
        self.assertEqual(self.pod.start_calls, 1)


class TestLeaseHelper(Base):
    def test_renew_failure_after_takeover_clears_the_token_and_blocks_actions(self):
        la, ga = self.gate(who=A, ttl=10)
        self.h.advance(11)
        self.assertTrue(ControllerLease(self.L, B, 30).acquire())
        self.assertFalse(la.renew())
        self.assertIsNone(la.fencing)
        self.assertEqual(ga.stop(None, POD).reason, "no_lease")

    def test_release_frees_the_lease_for_a_successor(self):
        la, _ = self.gate(who=A)
        self.assertTrue(la.release())
        self.assertTrue(ControllerLease(self.L, B, 30).acquire())

    def test_a_ledger_outage_during_renew_reports_not_renewed_without_losing_the_token(self):
        la, _ = self.gate(who=A)
        real = self.L.renew_lease
        self.L.renew_lease = lambda *a, **k: (_ for _ in ()).throw(GpuLedgerError("down"))
        self.assertFalse(la.renew())
        self.L.renew_lease = real
        self.assertIsNotNone(la.fencing)


class TestVerdict(unittest.TestCase):
    def test_table(self):
        v = verdict_for
        self.assertEqual([v("start", s, 0, 30) for s in ("RUNNING", "STARTING", "PROVISIONING")], ["applied"] * 3)
        self.assertEqual([v("start", s, 0, 30) for s in ("EXITED", None, "TERMINATED")], ["pending"] * 3)
        self.assertEqual([v("start", s, 31, 30) for s in ("EXITED", None, "TERMINATED")], ["not_applied"] * 3)
        self.assertEqual(v("start", "ERROR", 999, 30), "pending")
        self.assertEqual([v("stop", s, 0, 30) for s in ("EXITED", None, "TERMINATED")], ["applied"] * 3)
        self.assertEqual((v("stop", "RUNNING", 0, 30), v("stop", "RUNNING", 31, 30)), ("pending", "not_applied"))
        self.assertEqual((v("stop", "STARTING", 999, 30), v("stop", "ERROR", 999, 30), v("start", "WEIRD", 999, 30)), ("pending",) * 3)


if __name__ == "__main__":
    unittest.main()
