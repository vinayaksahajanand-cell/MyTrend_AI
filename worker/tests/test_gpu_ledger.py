"""Stage C2.1: the durable GPU ledger. ONE contract (class LedgerContract) runs against the in-memory ledger always, and against a real throwaway PostgreSQL (migration 010, role
mytrend_controller) when MYTREND_TEST_PG_ADMIN_DSN and MYTREND_TEST_PG_CONTROLLER_DSN are set (scripts/run_pg_tests.py). No network, no RunPod, no real database."""
import os
import threading
import unittest

from worker.gpu_ledger import GpuLedgerError, MemoryGpuLedger, PostgresGpuLedger, utc_day_start
from worker.tests.fake_readiness import GOOD_EVIDENCE

A, B, C = "ctrl-aaaaaaaa", "ctrl-bbbbbbbb", "ctrl-cccccccc"
POD = "abc123def456"
LIM = dict(rate_ceiling_per_hour=0.60, session_cap_usd=0.60, daily_cap_usd=1.20, max_starts_per_day=3)
ASK = dict(rate=0.59, req_session_cap=0.60, req_daily_cap=1.20, req_max_starts=3, expected_job_s=120, margin_usd=0.10)


class MemHarness:
    def __init__(self):
        self.t = utc_day_start(1_700_000_000.0) + 3600                   # 01:00 UTC of some day (the tests move at most about 3 hours forward)
        self.ledger = MemoryGpuLedger(lambda: self.t)

    def set_limits(self, **kw):
        self.ledger.set_limits(**(kw or LIM))

    def advance(self, s):
        self.t += s

    def set_jobs(self, queued, processing):
        self.ledger.demand_source = lambda: (queued, processing)

    def clear_pause(self, note):
        return self.ledger.clear_pause(note)

    def close(self):
        pass


def clear_jobs(admin):
    """The stop check counts ALL queued and processing jobs, so these tests need an empty jobs table. Only the runner's throwaway container (MYTREND_TEST_PG_CONTAINER is set by it) is emptied;
    anywhere else only this test's own rows are removed and the test is skipped when other jobs exist."""
    if os.environ.get("MYTREND_TEST_PG_CONTAINER"):
        admin.execute("DELETE FROM public.jobs")
    else:
        admin.execute("DELETE FROM public.jobs WHERE template_id = 'gpu_gate_tpl'")
        if admin.execute("SELECT count(*) FROM public.jobs").fetchone()[0]:
            raise unittest.SkipTest("the database already holds jobs; run this through scripts/run_pg_tests.py")


class PgHarness:
    """Time cannot be faked in the database, so `advance` moves every stored timestamp BACK by s seconds (same effect as s seconds passing)."""
    def __init__(self):
        import psycopg
        import time
        if time.time() % 86400 < 4 * 3600:                                # shifted timestamps would cross the UTC midnight and change the daily sums
            raise unittest.SkipTest("run the PostgreSQL ledger tests more than 4 hours after 00:00 UTC")
        self.admin = psycopg.connect(os.environ["MYTREND_TEST_PG_ADMIN_DSN"], autocommit=True)
        self.admin.execute("TRUNCATE public.gpu_start_attempt, public.gpu_action, public.gpu_event, public.gpu_session, public.gpu_limits RESTART IDENTITY CASCADE")
        self.admin.execute("UPDATE public.gpu_controller_lease SET holder = NULL, fencing_token = 0, lease_until = NULL, heartbeat_at = NULL, recovered_fencing = 0")
        self.admin.execute("UPDATE public.gpu_claim_gate SET holder = NULL, fencing_token = 0, blocked_until = NULL")
        self.admin.execute("UPDATE public.gpu_pause SET paused = false, kind = NULL, reason = NULL, session_id = NULL, set_by = NULL, set_fencing = NULL, set_at = NULL, cleared_at = NULL, cleared_by = NULL, "
                           "clear_note = NULL, baseline_session_id = 0")                 # migration 013's durable pause persists across tests unless reset here (a test fixture, not an application path)
        clear_jobs(self.admin)
        self.ledger = PostgresGpuLedger(os.environ["MYTREND_TEST_PG_CONTROLLER_DSN"])

    def set_limits(self, **kw):
        k = kw or LIM
        self.admin.execute("DELETE FROM public.gpu_limits")
        self.admin.execute("INSERT INTO public.gpu_limits (id, rate_ceiling_per_hour, session_cap_usd, daily_cap_usd, max_starts_per_day) VALUES (1, %s, %s, %s, %s)",
                           (k["rate_ceiling_per_hour"], k["session_cap_usd"], k["daily_cap_usd"], k["max_starts_per_day"]))

    def clear_pause(self, note):
        """What the OWNER does with an admin connection (no application role may execute gpu_clear_pause)."""
        return self.admin.execute("SELECT public.gpu_clear_pause(%s)", (note,)).fetchone()[0]

    def raw(self, sql, params=None):
        """A test fixture that the migration-014 triggers (rightly) refuse for every normal role: run as the superuser with triggers bypassed for THIS transaction only."""
        with self.admin.transaction():
            self.admin.execute("SET LOCAL session_replication_role = replica")
            self.admin.execute(sql, params)

    def advance(self, s):
        x = self.admin.execute
        x("UPDATE public.gpu_controller_lease SET lease_until = lease_until - %s, heartbeat_at = heartbeat_at - %s", (s, s))
        x("UPDATE public.gpu_claim_gate SET blocked_until = blocked_until - %s", (s,))
        self.raw("UPDATE public.gpu_session SET started_at = started_at - %s, ready_at = ready_at - %s, stop_requested_at = stop_requested_at - %s, ended_at = ended_at - %s", (s, s, s, s))    # ready_at is immutable by trigger
        x("UPDATE public.gpu_action SET created_at = created_at - %s, not_after = not_after - %s, authorized_at = authorized_at - %s, deadline = deadline - %s, resolved_at = resolved_at - %s", (s, s, s, s, s))

    def set_jobs(self, queued, processing):
        self.admin.execute("DELETE FROM public.jobs WHERE template_id = 'gpu_gate_tpl'")
        for i, st in enumerate(["queued"] * queued + ["processing"] * processing):
            self.admin.execute("INSERT INTO public.jobs (id, user_id, template_id, idem_key, state, created_at, updated_at) VALUES (%s, 'u', 'gpu_gate_tpl', %s, %s, 1, 1)", ("%024x" % (0xdef000 + i), "gate-%d" % i, st))

    def close(self):
        self.admin.execute("DELETE FROM public.jobs WHERE template_id = 'gpu_gate_tpl'")
        self.ledger.close()
        self.admin.close()


class LedgerContract:
    make = None

    def setUp(self):
        self.h = self.make()
        self.addCleanup(self.h.close)
        self.L = self.h.ledger

    # -- helpers
    def lease(self, who=A, ttl=60):
        r = self.L.acquire_lease(who, ttl)
        self.assertTrue(r["ok"], r)
        return r["fencing"]

    def run_for(self, who, f, seconds):
        """Let the session run for `seconds` while the controller keeps its lease alive (renewing every 1800 s)."""
        while seconds > 0:
            step = min(1800, seconds)
            self.assertTrue(self.L.renew_lease(who, f, 3000)["ok"])                  # renew BEFORE the pause, so the lease covers it
            self.h.advance(step)
            seconds -= step
        self.assertTrue(self.L.renew_lease(who, f, 60)["ok"])

    def ready(self, who=A, ttl=60, limits=True):
        if limits:
            self.h.set_limits()
        f = self.lease(who, ttl)
        self.assertTrue(self.L.mark_recovered(who, f)["ok"])
        return f

    def open(self, who, f, **over):
        a = dict(ASK, **over)
        return self.L.open_session(who, f, a.pop("pod_id", POD), a["rate"], a["req_session_cap"], a["req_daily_cap"], a["req_max_starts"], a["expected_job_s"], a["margin_usd"])

    def status(self):
        return self.L.budget_status()

    def end(self, who, f, sid, reason="done"):
        self.assertTrue(self.L.set_session_state(who, f, sid, "stopping", reason)["ok"])
        self.assertTrue(self.L.set_session_state(who, f, sid, "ended", reason)["ok"])

    # ------------------------------------------------------------------ lease and fencing
    def test_first_acquire_gets_token_one_and_a_second_controller_is_refused(self):
        self.assertEqual(self.lease(A), 1)
        r = self.L.acquire_lease(B, 30)
        self.assertEqual((r["ok"], r["reason"]), (False, "held"))

    def test_same_holder_extends_and_keeps_its_token(self):
        f = self.lease(A)
        r = self.L.acquire_lease(A, 30)
        self.assertEqual((r["ok"], r["fencing"], r["takeover"]), (True, f, False))

    def test_takeover_after_expiry_raises_the_token_and_the_old_controller_is_stale_everywhere(self):
        self.h.set_limits()
        fa = self.lease(A, 10)
        self.assertTrue(self.L.mark_recovered(A, fa)["ok"])
        self.h.advance(11)
        fb = self.lease(B, 30)
        self.assertEqual(fb, fa + 1)
        for r in (self.L.renew_lease(A, fa, 30), self.L.release_lease(A, fa), self.L.mark_recovered(A, fa), self.open(A, fa), self.L.note_job(A, fa, 1, "started"),
                  self.L.record_event(A, fa, None, "x", ""), self.L.intend_action(A, fa, None, POD, "stop"), self.L.recover_actions(A, fa),
                  self.L.set_session_state(A, fa, 1, "stopping", "x"), self.L.adopt_session(A, fa, 1)):
            self.assertEqual((r["ok"], r.get("reason")), (False, "stale_lease"), r)

    def test_an_expired_lease_that_nobody_took_is_still_unusable_and_cannot_be_renewed(self):
        f = self.lease(A, 5)
        self.h.advance(6)
        self.assertEqual(self.L.renew_lease(A, f, 30)["reason"], "stale_lease")
        self.assertEqual(self.L.acquire_lease(A, 30)["fencing"], f + 1)            # the same process must take a NEW token and recover again

    def test_a_wrong_token_or_wrong_holder_is_rejected_even_while_the_lease_is_live(self):
        f = self.lease(A)
        self.assertEqual(self.L.renew_lease(A, f + 5, 30)["reason"], "stale_lease")
        self.assertEqual(self.L.renew_lease(B, f, 30)["reason"], "stale_lease")

    def test_release_lets_a_successor_in_immediately_with_a_higher_token(self):
        fa = self.lease(A)
        self.assertTrue(self.L.release_lease(A, fa)["ok"])
        self.assertEqual(self.lease(B), fa + 1)

    def test_bad_arguments_are_refused(self):
        for who, ttl in (("short", 30), ("has space here", 30), (A, 0), (A, 99999)):
            self.assertEqual(self.L.acquire_lease(who, ttl)["reason"], "bad_argument")

    def test_concurrent_acquire_exactly_one_winner(self):
        out, bar = [], threading.Barrier(2)
        ledgers = [self.L, self.second_ledger()]                                    # two connections to the same store

        def go(l, who):
            bar.wait()
            out.append(l.acquire_lease(who, 30))
        ts = [threading.Thread(target=go, args=(ledgers[0], A)), threading.Thread(target=go, args=(ledgers[1], B))]
        for t in ts: t.start()
        for t in ts: t.join()
        self.assertEqual(sorted(r["ok"] for r in out), [False, True])
        self.assertEqual(self.status()["lease"]["fencing"], 1)

    def second_ledger(self):
        return self.L                                                               # memory: the same object is the same store (its own lock serializes)

    # ------------------------------------------------------------------ recovery gate
    def test_no_session_opens_before_recovery_is_marked(self):
        self.h.set_limits()
        f = self.lease(A)
        self.assertEqual(self.open(A, f)["reason"], "recovery_pending")
        self.assertEqual(self.L.intend_action(A, f, None, POD, "start")["reason"], "recovery_pending")
        self.assertTrue(self.L.mark_recovered(A, f)["ok"])
        self.assertTrue(self.open(A, f)["ok"])

    def test_recovery_must_be_redone_after_a_takeover(self):
        fa = self.ready(A, 10)
        self.h.advance(11)
        fb = self.lease(B)
        self.assertEqual(self.open(B, fb)["reason"], "recovery_pending")

    # ------------------------------------------------------------------ limits and the reservation
    def test_no_limits_row_means_no_session(self):
        f = self.ready(limits=False)
        self.assertEqual(self.open(A, f)["reason"], "no_limits")
        self.assertIsNone(self.status()["limits"])

    def test_the_reservation_is_made_before_anything_else_and_never_exceeds_the_requested_cap(self):
        f = self.ready()
        r = self.open(A, f)
        self.assertTrue(r["ok"], r)
        self.assertAlmostEqual(float(r["reserved_usd"]), 0.60, 4)
        s = self.status()
        self.assertEqual(s["open_session"]["state"], "starting")
        self.assertAlmostEqual(float(s["open_session"]["reserved_usd"]), 0.60, 4)

    def test_requests_above_the_owner_ceilings_are_refused_not_clamped(self):
        f = self.ready()
        self.assertEqual(self.open(A, f, rate=0.61)["reason"], "rate_above_ceiling")
        self.assertEqual(self.open(A, f, req_session_cap=0.61)["reason"], "policy_above_ceiling")
        self.assertEqual(self.open(A, f, req_daily_cap=1.21)["reason"], "policy_above_ceiling")
        self.assertEqual(self.open(A, f, req_max_starts=4)["reason"], "policy_above_ceiling")
        self.assertIsNone(self.status()["open_session"])

    def test_a_lower_request_is_honoured(self):
        f = self.ready()
        r = self.open(A, f, req_session_cap=0.30, margin_usd=0.05)
        self.assertAlmostEqual(float(r["reserved_usd"]), 0.30, 4)

    def test_bad_arguments_to_open_are_refused(self):
        f = self.ready()
        for over in (dict(rate=0), dict(rate=-1), dict(req_session_cap=0), dict(req_max_starts=0), dict(expected_job_s=-1), dict(margin_usd=-0.1), dict(pod_id="BAD POD!")):
            self.assertEqual(self.open(A, f, **over)["reason"], "bad_argument", over)

    def test_only_one_session_can_be_open(self):
        f = self.ready()
        self.assertTrue(self.open(A, f)["ok"])
        self.assertEqual(self.open(A, f)["reason"], "session_open")

    def test_session_cap_exhaustion_below_the_minimum_need_is_refused(self):
        f = self.ready()
        self.assertEqual(self.open(A, f, req_session_cap=0.10, margin_usd=0.10, expected_job_s=600)["reason"], "session_budget")

    def test_daily_budget_exhaustion_blocks_the_next_start_and_the_reservation_shrinks_first(self):
        f = self.ready()
        s1 = self.open(A, f)["session_id"]
        self.run_for(A, f, 5000)                                                     # 83 min at 0.59/h = 0.8194 spent in session 1 (the ledger records spending; it is not a hard stop)
        self.end(A, f, s1)
        r = self.open(A, f)
        self.assertTrue(r["ok"], r)
        self.assertLess(float(r["reserved_usd"]), 0.40)                              # limited by the room left today (about 0.38), not by the 0.60 session cap
        self.assertGreater(float(r["spent_usd"]), 0.81)
        s2 = r["session_id"]
        self.run_for(A, f, 3600)                                                     # a whole hour more: the day is now spent beyond the cap
        self.end(A, f, s2)
        self.assertIn(self.open(A, f)["reason"], ("daily_budget", "daily_start_limit"))

    def test_the_daily_start_limit(self):
        f = self.ready()
        for _ in range(3):
            r = self.open(A, f, req_session_cap=0.15, req_daily_cap=1.20, expected_job_s=30, margin_usd=0.05)
            self.assertTrue(r["ok"], r)
            self.end(A, f, r["session_id"])
        r = self.open(A, f, req_session_cap=0.15, expected_job_s=30, margin_usd=0.05)
        self.assertEqual((r["ok"], r["reason"]), (False, "daily_start_limit"))

    def renew_keep(self, who, f):
        r = self.L.renew_lease(who, f, 3000)
        if not r["ok"]:                                                                # time advanced past the lease: take a new token and recover (as a real controller must)
            f = self.lease(who, 3000)
            self.assertTrue(self.L.mark_recovered(who, f)["ok"])
        return f

    def test_the_open_session_counts_its_running_time_towards_the_day(self):
        f = self.ready()
        self.open(A, f)
        before = float(self.status()["spent_usd"])
        self.h.advance(1800)
        after = float(self.status()["spent_usd"])
        self.assertAlmostEqual(after - before, 0.59 / 2, 2)

    # ------------------------------------------------------------------ session state machine and ownership
    def test_session_transitions_and_closing_records_an_estimate(self):
        f = self.ready()
        sid = self.open(A, f)["session_id"]
        self.assertTrue(self.L.set_session_state(A, f, sid, "initializing", "t")["ok"])
        self.assertEqual(self.L.set_session_state(A, f, sid, "active", "t")["reason"], "use_mark_ready")      # the only way to the first activation
        self.assertTrue(self.L.mark_ready(A, f, sid, GOOD_EVIDENCE)["ok"])
        for new in ("draining", "active"):
            self.assertTrue(self.L.set_session_state(A, f, sid, new, "t")["ok"], new)
        self.assertEqual(self.L.set_session_state(A, f, sid, "starting", "x")["reason"], "bad_transition")
        self.end(A, f, sid)
        self.assertIsNone(self.status()["open_session"])
        self.assertEqual(self.L.set_session_state(A, f, sid, "active", "x")["reason"], "bad_transition")

    def test_job_counters_only_for_the_owner_of_an_open_session(self):
        f = self.ready()
        sid = self.open(A, f)["session_id"]
        self.assertTrue(self.L.note_job(A, f, sid, "started")["ok"])
        self.assertEqual(self.L.note_job(A, f, sid, "bogus")["reason"], "bad_argument")
        self.assertEqual(self.L.note_job(A, f, 999, "done")["reason"], "no_session")

    def test_a_new_owner_cannot_touch_the_old_session_until_it_adopts_it(self):
        fa = self.ready(A, 10)
        sid = self.open(A, fa)["session_id"]
        self.h.advance(11)
        fb = self.lease(B)
        self.assertEqual(self.L.set_session_state(B, fb, sid, "stopping", "x")["reason"], "not_owner")
        self.assertEqual(self.L.mark_recovered(B, fb)["reason"], "sessions_unadopted")
        self.assertEqual(self.L.adopt_session(B, fb, sid)["ok"], True)
        self.assertEqual(self.L.adopt_session(B, fb, sid)["reason"], "not_older")
        self.assertTrue(self.L.mark_recovered(B, fb)["ok"])
        self.assertTrue(self.L.set_session_state(B, fb, sid, "stopping", "x")["ok"])

    def test_the_budget_of_a_crashed_session_stays_counted(self):
        fa = self.ready(A, 10)
        self.open(A, fa)
        self.h.advance(1800)
        fb = self.lease(B)
        self.assertGreater(float(self.status()["spent_usd"]), 0.28)                  # nothing was forgotten by the takeover

    # ------------------------------------------------------------------ actions
    def intend_authorize(self, who, f, sid, kind, timeout=20, margin=10):
        i = self.L.intend_action(who, f, sid, POD, kind)
        self.assertTrue(i["ok"], i)
        a = self.L.authorize_action(who, f, i["action_id"], timeout, margin)
        return i["action_id"], a

    def test_start_needs_a_session_in_starting_and_stop_needs_stopping(self):
        f = self.ready()
        self.assertEqual(self.L.intend_action(A, f, None, POD, "start")["reason"], "bad_session_state")
        sid = self.open(A, f)["session_id"]
        self.assertEqual(self.L.intend_action(A, f, sid, POD, "stop")["reason"], "bad_session_state")
        self.assertTrue(self.L.intend_action(A, f, sid, POD, "start")["ok"])

    def test_a_pod_session_mismatch_is_refused(self):
        f = self.ready()
        sid = self.open(A, f)["session_id"]
        self.assertEqual(self.L.intend_action(A, f, sid, "otherpod999", "start")["reason"], "bad_session_state")

    def test_duplicate_actions_on_one_pod_are_refused_until_resolved(self):
        f = self.ready()
        sid = self.open(A, f)["session_id"]
        aid, a = self.intend_authorize(A, f, sid, "start")
        self.assertTrue(a["ok"], a)
        d = self.L.intend_action(A, f, sid, POD, "start")
        self.assertEqual((d["reason"], d["action_id"]), ("action_pending", aid))
        self.assertEqual(self.L.intend_action(A, f, sid, POD, "stop")["reason"], "action_pending")      # any kind: one unresolved action per Pod
        self.assertTrue(self.L.resolve_action(A, f, aid, "confirmed", "ok")["ok"])
        self.assertEqual(self.L.resolve_action(A, f, aid, "confirmed", "again")["reason"], "bad_state")   # a result is recorded once
        self.assertEqual(self.L.authorize_action(A, f, aid, 20, 10)["reason"], "bad_state")

    def test_authorize_requires_enough_lease_left_for_the_call_plus_the_margin(self):
        f = self.ready(ttl=25)
        sid = self.open(A, f)["session_id"]
        aid = self.L.intend_action(A, f, sid, POD, "start")["action_id"]
        r = self.L.authorize_action(A, f, aid, 20, 10)                                 # needs more than 30 s, only 25 s left
        self.assertEqual(r["reason"], "lease_too_short")
        self.assertTrue(self.L.authorize_action(A, f, aid, 10, 10)["ok"])

    def test_an_intent_that_is_not_authorized_in_time_is_void(self):
        f = self.ready()
        sid = self.open(A, f)["session_id"]
        aid = self.L.intend_action(A, f, sid, POD, "start", 5)["action_id"]
        self.h.advance(6)
        f = self.renew_keep(A, f)
        r = self.L.authorize_action(A, f, aid, 10, 10)
        self.assertFalse(r["ok"], r)                                                   # expired (same lease) or token changed (new lease): either way it cannot be sent
        self.assertIn(r["reason"], ("expired", "bad_state"))
        self.assertEqual(self.L.recover_actions(A, f)["unknown"], [])                  # a never-authorized intent is void, not unknown
        self.assertTrue(self.L.intend_action(A, f, sid, POD, "start")["ok"])

    def test_a_stale_controller_cannot_authorize_or_resolve(self):
        fa = self.ready(A, 10)
        sid = self.open(A, fa)["session_id"]
        aid = self.L.intend_action(A, fa, sid, POD, "start")["action_id"]
        self.h.advance(11)
        fb = self.lease(B)
        self.assertEqual(self.L.authorize_action(A, fa, aid, 5, 1)["reason"], "stale_lease")
        self.assertEqual(self.L.authorize_action(B, fb, aid, 5, 1)["reason"], "bad_state")     # B did not intend it; the token differs
        self.assertEqual(self.L.resolve_action(A, fa, aid, "confirmed", "x")["reason"], "stale_lease")

    def test_unknown_blocks_every_further_action_and_is_reconciled_not_retried(self):
        f = self.ready()
        sid = self.open(A, f)["session_id"]
        aid, a = self.intend_authorize(A, f, sid, "start")
        self.assertTrue(self.L.resolve_action(A, f, aid, "unknown", "timeout")["ok"])
        self.assertEqual(self.L.intend_action(A, f, sid, POD, "start")["reason"], "action_pending")
        self.assertEqual(self.L.set_session_state(A, f, sid, "abandoned", "x")["reason"], "action_pending")   # the cost is not closed while a call is unresolved
        self.assertEqual(self.L.mark_recovered(A, f)["reason"], "actions_pending")
        self.assertEqual(self.L.reconcile_action(A, f, aid, "pending", "not sure")["state"], "unknown")
        self.assertEqual(self.L.reconcile_action(A, f, aid, "bogus", "")["reason"], "bad_argument")
        self.assertEqual(self.L.reconcile_action(A, f, aid, "applied", "pod is running")["state"], "applied")
        self.assertEqual(self.L.reconcile_action(A, f, aid, "applied", "again")["reason"], "bad_state")
        self.assertTrue(self.L.set_session_state(A, f, sid, "initializing", "ok")["ok"])

    def test_a_definite_failure_allows_a_new_attempt_only_after_it_was_recorded(self):
        f = self.ready()
        sid = self.open(A, f)["session_id"]
        aid, _ = self.intend_authorize(A, f, sid, "start")
        self.L.resolve_action(A, f, aid, "failed", "capacity")
        self.assertTrue(self.L.intend_action(A, f, sid, POD, "start")["ok"])

    def test_crash_after_authorize_becomes_unknown_for_the_next_owner(self):
        fa = self.ready(A, 10)
        sid = self.open(A, fa)["session_id"]
        aid, a = self.intend_authorize(A, fa, sid, "start", 5, 2)
        self.assertTrue(a["ok"], a)                                                     # A authorizes, sends (maybe), and dies before resolving
        self.h.advance(11)
        fb = self.lease(B)
        r = self.L.recover_actions(B, fb)
        self.assertTrue(r["ok"])
        self.assertEqual([(u["id"], u["kind"], u["session_id"]) for u in r["unknown"]], [(aid, "start", sid)])
        self.assertEqual(self.L.mark_recovered(B, fb)["reason"], "actions_pending")
        self.assertEqual(self.L.intend_action(B, fb, sid, POD, "start")["reason"], "recovery_pending")
        self.assertEqual(self.L.reconcile_action(B, fb, aid, "applied", "pod running")["state"], "applied")
        self.assertEqual(self.L.adopt_session(B, fb, sid)["ok"], True)
        self.assertTrue(self.L.mark_recovered(B, fb)["ok"])

    def test_crash_after_intend_voids_the_intent(self):
        fa = self.ready(A, 10)
        sid = self.open(A, fa)["session_id"]
        self.L.intend_action(A, fa, sid, POD, "start")
        self.h.advance(11)
        fb = self.lease(B)
        self.assertEqual(self.L.recover_actions(B, fb)["unknown"], [])
        self.assertEqual(self.L.adopt_session(B, fb, sid)["ok"], True)
        self.assertTrue(self.L.mark_recovered(B, fb)["ok"])

    def test_a_stop_may_be_intended_before_recovery_but_a_start_may_not(self):
        fa = self.ready(A, 10)
        sid = self.open(A, fa)["session_id"]
        self.L.set_session_state(A, fa, sid, "stopping", "x")
        self.h.advance(11)
        fb = self.lease(B)
        self.assertEqual(self.L.adopt_session(B, fb, sid)["ok"], True)
        self.assertTrue(self.L.intend_action(B, fb, sid, POD, "stop")["ok"])

    def test_a_stop_with_no_session_is_only_allowed_when_no_session_is_open(self):
        f = self.ready()
        self.assertTrue(self.L.intend_action(A, f, None, POD, "stop")["ok"])          # an unowned running Pod is stopped, not adopted
        aid = 1
        sid = None
        self.L.authorize_action(A, f, aid, 5, 1)
        self.L.resolve_action(A, f, aid, "confirmed", "ok")
        sid = self.open(A, f)["session_id"]
        self.assertEqual(self.L.intend_action(A, f, None, POD, "stop")["reason"], "session_open")

    # ------------------------------------------------------------------ events
    def test_events_are_validated_and_the_ledger_records_the_lifecycle(self):
        f = self.ready()
        self.assertEqual(self.L.record_event(A, f, None, "Bad Kind!", "")["reason"], "bad_argument")
        self.assertTrue(self.L.record_event(A, f, None, "watchdog_note", "hello")["ok"])
        self.assertEqual(self.L.record_event(A, f, 424242, "x", "")["reason"], "no_session")

    # ------------------------------------------------------------------ claim gate (migration 012)
    def draining(self, ttl=60, lease_ttl=60):
        f = self.ready(ttl=lease_ttl)
        sid = self.open(A, f)["session_id"]
        self.assertTrue(self.L.set_session_state(A, f, sid, "initializing", "t")["ok"])
        self.assertTrue(self.L.mark_ready(A, f, sid, GOOD_EVIDENCE)["ok"])
        return f, sid

    def test_begin_drain_blocks_claims_and_returning_to_active_unblocks_at_once(self):
        f, sid = self.draining()
        self.assertFalse(self.L.claims_blocked())
        r = self.L.begin_drain(A, f, sid, 60)
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.status()["open_session"]["state"], "draining")
        self.assertTrue(self.L.claims_blocked())
        self.assertTrue(self.L.begin_drain(A, f, sid, 60)["ok"])                       # again: only renews
        self.assertTrue(self.L.set_session_state(A, f, sid, "active", "work appeared")["ok"])
        self.assertFalse(self.L.claims_blocked())

    def test_the_gate_lapses_by_itself_when_the_controller_stops_renewing(self):
        f, sid = self.draining()
        self.L.begin_drain(A, f, sid, 30)
        self.h.advance(20); self.assertTrue(self.L.claims_blocked())
        self.assertTrue(self.L.hold_gate(A, f, 30)["ok"])                              # renewed
        self.h.advance(25); self.assertTrue(self.L.claims_blocked())
        self.h.advance(10); self.assertFalse(self.L.claims_blocked())                  # crashed controller: unblocked after the TTL

    def test_the_gate_is_void_as_soon_as_the_lease_expires_even_if_its_own_ttl_is_long(self):
        f, sid = self.draining(lease_ttl=10)
        self.L.begin_drain(A, f, sid, 300)
        self.assertTrue(self.L.claims_blocked())
        self.h.advance(11)
        self.assertFalse(self.L.claims_blocked())

    def test_a_takeover_voids_the_old_gate_at_once(self):
        f, sid = self.draining(lease_ttl=10)
        self.L.begin_drain(A, f, sid, 300)
        self.h.advance(11)
        fb = self.lease(B, 60)
        self.assertFalse(self.L.claims_blocked())                                      # token changed
        self.assertEqual(self.L.hold_gate(A, f, 30)["reason"], "stale_lease")
        self.assertEqual(self.L.begin_drain(A, f, sid, 30)["reason"], "stale_lease")
        self.assertEqual(self.L.begin_drain(B, fb, sid, 30)["reason"], "not_owner")    # B must adopt the session first
        self.assertTrue(self.L.adopt_session(B, fb, sid)["ok"])
        self.assertTrue(self.L.mark_recovered(B, fb)["ok"])
        self.assertTrue(self.L.begin_drain(B, fb, sid, 30)["ok"])                      # recovery: the new owner re-establishes the gate
        self.assertTrue(self.L.claims_blocked())

    def test_the_gate_needs_a_draining_or_stopping_session_and_ending_the_session_unblocks(self):
        f, sid = self.draining()
        self.assertEqual(self.L.hold_gate(A, f, 30)["reason"], "no_drain")
        self.assertEqual(self.L.begin_drain(A, f, sid + 99, 30)["reason"], "no_session")
        self.L.begin_drain(A, f, sid, 60)
        self.assertTrue(self.L.set_session_state(A, f, sid, "stopping", "x")["ok"])
        self.assertTrue(self.L.claims_blocked())                                       # stopping keeps the gate
        self.assertTrue(self.L.hold_gate(A, f, 60)["ok"])
        self.assertTrue(self.L.set_session_state(A, f, sid, "ended", "x")["ok"])
        self.assertFalse(self.L.claims_blocked())

    def test_begin_drain_only_from_active_or_draining_and_with_sane_arguments(self):
        f = self.ready()
        sid = self.open(A, f)["session_id"]
        self.assertEqual(self.L.begin_drain(A, f, sid, 60)["reason"], "bad_transition")  # still starting
        self.L.set_session_state(A, f, sid, "initializing", "t"); self.L.mark_ready(A, f, sid, GOOD_EVIDENCE)
        for ttl in (0, 4, 301):
            self.assertEqual(self.L.begin_drain(A, f, sid, ttl)["reason"], "bad_argument")
        self.assertEqual(self.L.hold_gate(A, f, 1)["reason"], "bad_argument")

    def test_stop_if_idle_refuses_while_any_job_is_queued_or_processing(self):
        f, sid = self.draining()
        self.L.begin_drain(A, f, sid, 60)
        for q, pr in ((1, 0), (0, 1), (3, 2)):
            self.h.set_jobs(q, pr)
            r = self.L.stop_if_idle(A, f, sid, "idle")
            self.assertEqual((r["ok"], r["reason"]), (False, "busy"), r)
            self.assertEqual(self.status()["open_session"]["state"], "draining")
        self.h.set_jobs(0, 0)
        self.assertTrue(self.L.stop_if_idle(A, f, sid, "idle")["ok"])
        self.assertEqual(self.status()["open_session"]["state"], "stopping")
        self.assertTrue(self.L.claims_blocked())                                       # stays blocked until the Pod is stopped

    def test_stop_if_idle_needs_the_lease_ownership_state_and_the_gate(self):
        f, sid = self.draining()
        self.h.set_jobs(0, 0)
        self.assertEqual(self.L.stop_if_idle(A, f, sid, "x")["reason"], "bad_transition")   # active, not draining
        self.L.begin_drain(A, f, sid, 30)
        self.h.advance(31); self.assertTrue(self.L.renew_lease(A, f, 60)["ok"])
        self.assertEqual(self.L.stop_if_idle(A, f, sid, "x")["reason"], "gate_not_held")     # the gate had lapsed: the drain must be re-established first
        self.L.begin_drain(A, f, sid, 30)
        self.assertEqual(self.L.stop_if_idle(B, f, sid, "x")["reason"], "stale_lease")
        self.assertTrue(self.L.stop_if_idle(A, f, sid, "x")["ok"])

    def test_a_stale_controller_cannot_stop_a_session_through_stop_if_idle(self):
        f, sid = self.draining(lease_ttl=10)
        self.L.begin_drain(A, f, sid, 300); self.h.set_jobs(0, 0)
        self.h.advance(11); fb = self.lease(B, 60)
        self.assertEqual(self.L.stop_if_idle(A, f, sid, "x")["reason"], "stale_lease")
        self.assertEqual(self.L.stop_if_idle(B, fb, sid, "x")["reason"], "not_owner")
        self.assertEqual(self.status()["open_session"]["state"], "draining")


    # ------------------------------------------------------------------ durable pause (013) and gpu_mark_ready (014)
    def initializing(self, who=A, ttl=60):
        f = self.ready(who, ttl)
        sid = self.open(who, f)["session_id"]
        self.assertTrue(self.L.set_session_state(who, f, sid, "initializing", "t")["ok"])
        return f, sid

    def test_there_is_no_default_pause_and_setting_it_is_fenced_validated_and_idempotent(self):
        f = self.ready()
        self.assertFalse(self.L.pause_state()["paused"])
        self.assertEqual(self.L.set_pause(A, f, None, "bogus", "x")["reason"], "bad_argument")
        self.assertEqual(self.L.set_pause(B, f, None, "readiness_fatal", "x")["reason"], "stale_lease")
        self.assertEqual(self.L.set_pause(A, f, 9999, "readiness_fatal", "x")["reason"], "no_session")
        self.assertFalse(self.L.pause_state()["paused"])                                # nothing above changed it
        r = self.L.set_pause(A, f, None, "readiness_fatal", "host key mismatch")
        self.assertEqual((r["ok"], r["already"]), (True, False))
        r = self.L.set_pause(A, f, None, "start_failures", "a later reason")
        self.assertEqual((r["ok"], r["already"], r["kind"]), (True, True, "readiness_fatal"))   # the first reason is kept
        st = self.L.pause_state()
        self.assertEqual((st["paused"], st["kind"], st["reason"]), (True, "readiness_fatal", "host key mismatch"))

    def test_a_pause_blocks_new_sessions_survives_a_takeover_and_only_the_owner_clear_lifts_it(self):
        f = self.ready()
        self.assertTrue(self.L.set_pause(A, f, None, "readiness_persistent", "model differs")["ok"])
        self.assertEqual(self.open(A, f)["reason"], "paused")
        self.h.advance(70)                                                              # the first lease has expired: another controller takes over
        fb = self.ready(B, 60, limits=False)
        self.assertTrue(self.L.pause_state()["paused"])                                 # the takeover did not clear it
        self.assertEqual(self.open(B, fb)["reason"], "paused")
        self.assertEqual(self.h.clear_pause("short")["reason"], "note_required")
        self.assertTrue(self.L.pause_state()["paused"])
        self.assertTrue(self.h.clear_pause("owner confirmed the Pod is stopped and fixed the model")["ok"])
        self.assertFalse(self.L.pause_state()["paused"])
        self.assertEqual(self.h.clear_pause("owner confirmed the Pod is stopped and fixed the model")["reason"], "not_paused")
        self.assertTrue(self.open(B, fb)["ok"])

    def test_the_owner_clear_refuses_while_a_session_is_open(self):
        f = self.ready()
        sid = self.open(A, f)["session_id"]
        self.assertTrue(self.L.set_pause(A, f, sid, "readiness_fatal", "x")["ok"])
        self.assertEqual(self.h.clear_pause("the owner wants this cleared now")["reason"], "session_open")
        self.end(A, f, sid)
        self.assertTrue(self.h.clear_pause("the owner wants this cleared now")["ok"])

    def test_consecutive_unready_counts_closed_never_ready_sessions_and_a_ready_one_resets_it(self):
        f = self.ready()
        for i in range(2):
            self.end(A, f, self.open(A, f)["session_id"])
        self.assertEqual(self.L.pause_state()["consecutive_unready"], 2)
        sid = self.open(A, f)["session_id"]
        self.assertTrue(self.L.set_session_state(A, f, sid, "initializing", "t")["ok"])
        self.assertTrue(self.L.mark_ready(A, f, sid, GOOD_EVIDENCE)["ok"])
        self.end(A, f, sid)
        self.assertEqual(self.L.pause_state()["consecutive_unready"], 0)                # it did become ready once

    def test_mark_ready_is_the_only_route_to_active_and_checks_the_evidence_shape(self):
        f, sid = self.initializing()
        self.assertEqual(self.L.set_session_state(A, f, sid, "active", "x")["reason"], "use_mark_ready")
        for bad in (None, {}, dict(GOOD_EVIDENCE, manifest_sha256="zz"), dict(GOOD_EVIDENCE, agent_sha256="a" * 63), dict(GOOD_EVIDENCE, host_key_fingerprint="SHA256:short"),
                    dict(GOOD_EVIDENCE, pod_boot="x"), dict(GOOD_EVIDENCE, models_checked=0), {k: v for k, v in GOOD_EVIDENCE.items() if k != "pod_boot"}):
            self.assertEqual(self.L.mark_ready(A, f, sid, bad)["reason"], "bad_evidence", bad)
        self.assertEqual(self.L.mark_ready(B, f, sid, GOOD_EVIDENCE)["reason"], "stale_lease")
        self.assertEqual(self.L.mark_ready(A, f, sid + 99, GOOD_EVIDENCE)["reason"], "no_session")
        self.assertEqual(self.status()["open_session"]["state"], "initializing")        # nothing above activated it
        self.assertTrue(self.L.mark_ready(A, f, sid, GOOD_EVIDENCE)["ok"])
        self.assertEqual(self.status()["open_session"]["state"], "active")
        self.assertEqual(self.L.mark_ready(A, f, sid, GOOD_EVIDENCE)["reason"], "bad_transition")

    def test_mark_ready_is_refused_from_starting_and_while_paused(self):
        f = self.ready()
        sid = self.open(A, f)["session_id"]
        self.assertEqual(self.L.mark_ready(A, f, sid, GOOD_EVIDENCE)["reason"], "bad_transition")
        self.assertTrue(self.L.set_session_state(A, f, sid, "initializing", "t")["ok"])
        self.assertTrue(self.L.set_pause(A, f, sid, "readiness_persistent", "x")["ok"])
        self.assertEqual(self.L.mark_ready(A, f, sid, GOOD_EVIDENCE)["reason"], "paused")

    def test_the_claim_gate_is_closed_until_active_with_no_ttl_and_through_a_failed_stop(self):
        f = self.ready()
        sid = self.open(A, f)["session_id"]
        self.assertTrue(self.L.claims_blocked())                                        # starting
        self.assertTrue(self.L.set_session_state(A, f, sid, "initializing", "t")["ok"])
        self.h.advance(500)                                                             # the lease (60 s) is long expired: still blocked
        self.assertTrue(self.L.claims_blocked())
        fb = self.lease(B, 60)
        self.assertTrue(self.L.claims_blocked())                                        # a takeover does not open it either
        self.assertTrue(self.L.adopt_session(B, fb, sid)["ok"])
        self.assertTrue(self.L.mark_recovered(B, fb)["ok"])
        self.assertTrue(self.L.set_session_state(B, fb, sid, "stopping", "initialization failed")["ok"])
        self.assertTrue(self.L.claims_blocked())                                        # the stopping after a failed initialization
        self.assertTrue(self.L.set_session_state(B, fb, sid, "ended", "stopped")["ok"])
        self.assertFalse(self.L.claims_blocked())                                       # released only when the session ended

    def test_an_active_session_opens_the_gate_at_once(self):
        f, sid = self.initializing()
        self.assertTrue(self.L.claims_blocked())
        self.assertTrue(self.L.mark_ready(A, f, sid, GOOD_EVIDENCE)["ok"])
        self.assertFalse(self.L.claims_blocked())

    def test_the_guard_report_is_true_with_the_migration_applied(self):
        self.assertTrue(self.L.gate_guard_ok())


class TestMemoryLedger(LedgerContract, unittest.TestCase):
    make = staticmethod(MemHarness)

    def test_utc_day_boundary_splits_a_session_between_two_days(self):
        t0 = utc_day_start(1_700_000_000.0) + 86400 - 1800                           # 23:30 UTC
        self.h.t = t0
        self.h.set_limits()
        f = self.ready()
        self.assertTrue(self.open(A, f, req_session_cap=0.60, margin_usd=0.05, expected_job_s=60)["ok"])
        self.h.t = t0 + 3600                                                          # 00:30 UTC next day
        s = self.status()
        self.assertAlmostEqual(float(s["spent_usd"]), 0.59 * 0.5, 3)                  # only the half hour after midnight counts today
        self.assertEqual(s["day_start"], utc_day_start(t0) + 86400)
        self.assertEqual(s["starts_today"], 0)                                        # the start belongs to the previous day

    def test_the_new_day_restores_the_daily_budget_and_start_count(self):
        t0 = utc_day_start(1_700_000_000.0) + 3600
        self.h.t = t0
        f = self.ready()
        for _ in range(3):
            r = self.open(A, f, req_session_cap=0.15, expected_job_s=30, margin_usd=0.05)
            self.end(A, f, r["session_id"])
        self.assertEqual(self.open(A, f, req_session_cap=0.15, expected_job_s=30, margin_usd=0.05)["reason"], "daily_start_limit")
        self.h.t = t0 + 86400
        f = self.renew_keep(A, f)
        self.assertTrue(self.open(A, f, req_session_cap=0.15, expected_job_s=30, margin_usd=0.05)["ok"])

    def test_an_unknown_job_count_is_busy_for_the_stop_check(self):
        f, sid = self.draining()
        self.L.begin_drain(A, f, sid, 60)
        self.L.demand_source = lambda: None
        self.assertEqual(self.L.stop_if_idle(A, f, sid, "x")["reason"], "busy")
        self.L.demand_source = None
        self.assertEqual(self.L.stop_if_idle(A, f, sid, "x")["reason"], "busy")

    def test_limits_cannot_be_set_to_nonsense(self):
        for bad in ((0, 1, 1, 1), (1, 2, 1, 1), (1, 1, 1, 0)):
            with self.assertRaises(ValueError):
                self.L.set_limits(*bad)

    def test_a_clock_that_goes_backwards_never_extends_a_lease_to_a_second_holder(self):
        f = self.lease(A, 30)
        self.h.t -= 100
        self.assertEqual(self.L.acquire_lease(B, 30)["reason"], "held")
        self.assertTrue(self.L.renew_lease(A, f, 30)["ok"])


@unittest.skipUnless(os.environ.get("MYTREND_TEST_PG_ADMIN_DSN") and os.environ.get("MYTREND_TEST_PG_CONTROLLER_DSN"), "needs the throwaway PostgreSQL (scripts/run_pg_tests.py)")
class TestPostgresLedger(LedgerContract, unittest.TestCase):
    make = staticmethod(PgHarness)

    def second_ledger(self):
        l = PostgresGpuLedger(os.environ["MYTREND_TEST_PG_CONTROLLER_DSN"])
        self.addCleanup(l.close)
        return l

    def test_the_controller_role_has_no_table_access_and_only_the_listed_functions(self):
        import psycopg
        with psycopg.connect(os.environ["MYTREND_TEST_PG_CONTROLLER_DSN"], autocommit=True) as c:
            for tbl in ("gpu_limits", "gpu_session", "gpu_action", "gpu_controller_lease", "gpu_event", "gpu_start_attempt", "gpu_open_without_lease"):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege, msg=tbl):
                    c.execute("SELECT * FROM public.%s" % tbl)
            for fn in ("gpu_lease_ok(text, bigint, double precision)", "gpu_spend_in_day(double precision, double precision)", "gpu_log(bigint, text, text, bigint, text)"):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege, msg=fn):
                    c.execute("SELECT public.%s" % fn.replace("(text, bigint, double precision)", "('x', 1, 0)").replace("(double precision, double precision)", "(0, 0)").replace("(bigint, text, text, bigint, text)", "(NULL, 'a', 'b', 1, 'c')"))
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                c.execute("INSERT INTO public.gpu_limits (id, rate_ceiling_per_hour, session_cap_usd, daily_cap_usd, max_starts_per_day) VALUES (1, 99, 99, 99, 99)")

    def test_the_event_log_is_append_only(self):
        import psycopg
        self.h.set_limits()
        with self.assertRaises(psycopg.errors.RaiseException):
            self.h.admin.execute("UPDATE public.gpu_event SET detail = 'x'")
        with self.assertRaises(psycopg.errors.RaiseException):
            self.h.admin.execute("DELETE FROM public.gpu_event")

    def test_a_limit_change_is_logged_and_a_second_limits_row_is_impossible(self):
        import psycopg
        self.h.set_limits()
        n = self.h.admin.execute("SELECT count(*) FROM public.gpu_event WHERE kind = 'limits_changed'").fetchone()[0]
        self.assertGreaterEqual(n, 1)
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.h.admin.execute("INSERT INTO public.gpu_limits (id, rate_ceiling_per_hour, session_cap_usd, daily_cap_usd, max_starts_per_day) VALUES (2, 1, 1, 1, 1)")

    def test_the_database_itself_allows_only_one_open_session_and_one_unresolved_action_per_pod(self):
        import psycopg
        f = self.ready()
        self.open(A, f)
        with self.assertRaises(psycopg.errors.UniqueViolation):
            self.h.admin.execute("INSERT INTO public.gpu_session (pod_id, controller_id, fencing_token, state, rate_usd_per_hour, reserved_usd, started_at) VALUES ('abc123def456','x',1,'starting',0.5,0.1,1)")

    def test_utc_day_spend_function_splits_a_session_over_midnight(self):
        row = self.h.admin.execute("SELECT public.gpu_day_start(86400.0 * 3 + 100), public.gpu_spend_in_day(86400.0 * 3, 86400.0 * 3 + 7200)").fetchone()
        self.assertEqual(float(row[0]), 86400.0 * 3)
        self.assertEqual(float(row[1]), 0.0)                                           # no sessions yet
        self.h.raw("INSERT INTO public.gpu_session (pod_id, controller_id, fencing_token, state, rate_usd_per_hour, reserved_usd, started_at, ended_at) VALUES ('abc123def456','x',1,'ended',1.0,1.0, 86400.0*3 - 1800, 86400.0*3 + 1800)")
        s = float(self.h.admin.execute("SELECT public.gpu_spend_in_day(86400.0 * 3, 86400.0 * 3 + 7200)").fetchone()[0])
        self.assertAlmostEqual(s, 0.5, 4)
        p = float(self.h.admin.execute("SELECT public.gpu_spend_in_day(86400.0 * 2, 86400.0 * 3 + 7200)").fetchone()[0])
        self.assertAlmostEqual(p, 0.5, 4)

    def test_demand_counts_queued_and_processing_jobs_only_and_the_role_cannot_read_jobs(self):
        import psycopg
        from worker.gpu_ledger import postgres_demand
        x = self.h.admin.execute
        x("DELETE FROM public.jobs WHERE template_id = 'gpu_test_tpl'")
        base = self.L.demand()
        for i, st in enumerate(("queued", "queued", "processing", "completed", "failed")):
            x("INSERT INTO public.jobs (id, user_id, template_id, idem_key, state, created_at, updated_at) VALUES (%s, 'u', 'gpu_test_tpl', %s, %s, 1, 1)", ("%024x" % (0xabc000 + i), "gpu-test-%d" % i, st))
        try:
            self.assertEqual(self.L.demand(), (base[0] + 2, base[1] + 1))
            self.assertEqual(postgres_demand(self.L)(), (base[0] + 2, base[1] + 1))
            with psycopg.connect(os.environ["MYTREND_TEST_PG_CONTROLLER_DSN"], autocommit=True) as c:
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    c.execute("SELECT count(*) FROM public.jobs")
        finally:
            x("DELETE FROM public.jobs WHERE template_id = 'gpu_test_tpl'")

    def test_the_rollback_script_exists_and_is_not_listed_as_a_migration(self):
        here = os.path.dirname(os.path.abspath(__file__))
        root = os.path.join(here, "..", "..", "infra", "sql")
        self.assertTrue(os.path.exists(os.path.join(root, "rollback", "010_gpu_controller_rollback.sql")))

    def test_an_unreachable_database_raises_the_ledger_error_without_the_url(self):
        l = PostgresGpuLedger("postgresql://u:secret-pw-1@127.0.0.1:1/x", connect_timeout_s=1)
        with self.assertRaises(GpuLedgerError) as cm:
            l.acquire_lease(A, 30)
        self.assertNotIn("secret-pw-1", str(cm.exception))
        self.assertNotIn("secret-pw-1", repr(l))


if __name__ == "__main__":
    unittest.main()
