"""Stage C2.3 follow-up: the claim gate against a real PostgreSQL (migrations 001, 010, 011, 012) through the real PostgresJobStore as role mytrend_worker. Skipped without the throwaway
database (scripts/run_pg_tests.py). No network, no RunPod."""
import os
import threading
import time
import unittest

from worker.tests.fake_readiness import GOOD_EVIDENCE
from worker.tests.pg_common import LIM, jid
from worker.tests.test_gpu_ledger import A, ASK, B, POD, PgHarness

NEEDED = ("MYTREND_TEST_PG_ADMIN_DSN", "MYTREND_TEST_PG_CONTROLLER_DSN", "MYTREND_TEST_PG_WORKER_DSN")


@unittest.skipUnless(all(os.environ.get(k) for k in NEEDED), "needs the throwaway PostgreSQL (scripts/run_pg_tests.py)")
class TestClaimGatePg(unittest.TestCase):
    def setUp(self):
        from worker.store_pg import PostgresJobStore
        self.h = PgHarness(); self.addCleanup(self.h.close)
        self.L = self.h.ledger
        self.dsn = os.environ["MYTREND_TEST_PG_WORKER_DSN"]
        self.gated = PostgresJobStore(self.dsn, LIM, claim_gate=True); self.addCleanup(self.gated.close)
        self.plain = PostgresJobStore(self.dsn, LIM); self.addCleanup(self.plain.close)

    def job(self, n, state="queued"):
        self.h.admin.execute("INSERT INTO public.jobs (id, user_id, template_id, idem_key, state, created_at, updated_at) VALUES (%s, 'u', 'gpu_gate_tpl', %s, %s, %s, %s)",
                             (jid(0xfeed00 + n), "gate-claim-%d" % n, state, float(n), float(n)))
        return jid(0xfeed00 + n)

    def state_of(self, job_id):
        return self.h.admin.execute("SELECT state FROM public.jobs WHERE id = %s", (job_id,)).fetchone()[0]

    def active_session(self, lease_ttl=60):
        self.h.set_limits()
        f = self.L.acquire_lease(A, lease_ttl)["fencing"]
        self.assertTrue(self.L.mark_recovered(A, f)["ok"])
        a = ASK
        r = self.L.open_session(A, f, POD, a["rate"], a["req_session_cap"], a["req_daily_cap"], a["req_max_starts"], a["expected_job_s"], a["margin_usd"])
        self.assertTrue(r["ok"], r)
        self.assertTrue(self.L.set_session_state(A, f, r["session_id"], "initializing", "t")["ok"])
        self.assertTrue(self.L.mark_ready(A, f, r["session_id"], GOOD_EVIDENCE)["ok"])         # migration 014: the first activation only through gpu_mark_ready
        return f, r["session_id"]

    # ------------------------------------------------------------------ the gate in the real claim paths
    def test_without_the_gate_setting_the_database_guard_still_refuses_claims_while_draining(self):
        f, sid = self.active_session(); j = self.job(1)
        self.L.begin_drain(A, f, sid, 60)
        self.assertTrue(self.L.claims_blocked())
        self.assertIsNone(self.plain.claim("w-plain-1"))                               # migration 014: the guard is in the database, not in the worker setting
        self.assertEqual(self.state_of(j), "queued")
        self.assertTrue(self.L.set_session_state(A, f, sid, "active", "work appeared")["ok"])
        self.assertEqual(self.plain.claim("w-plain-1")["id"], j)                       # and claims resume at once

    def test_with_the_gate_setting_an_idle_system_claims_normally(self):
        j = self.job(1); j2 = self.job(2)
        self.assertEqual(self.gated.claim("w-gated-1")["id"], j)
        st, row = self.gated.claim_job(j2, "w-gated-2")
        self.assertEqual((st, row["id"]), ("claimed", j2))

    def test_while_draining_nothing_is_claimed_and_the_job_stays_queued(self):
        f, sid = self.active_session(); j = self.job(1)
        self.L.begin_drain(A, f, sid, 60)
        self.assertIsNone(self.gated.claim("w-gated-1"))
        st, row = self.gated.claim_job(j, "w-gated-1")
        self.assertEqual(st, "not_ready")
        self.assertEqual(self.state_of(j), "queued")
        self.assertEqual(self.h.admin.execute("SELECT attempts FROM public.jobs WHERE id = %s", (j,)).fetchone()[0], 0)    # no attempt was burnt
        self.assertTrue(self.L.set_session_state(A, f, sid, "active", "work appeared")["ok"])
        self.assertEqual(self.gated.claim("w-gated-1")["id"], j)                       # cancelled: claims resume at once

    def test_a_job_already_processing_finishes_normally_during_the_drain(self):
        f, sid = self.active_session(); j = self.job(1)
        row = self.gated.claim("w-gated-1"); self.assertEqual(row["id"], j)
        self.L.begin_drain(A, f, sid, 60)
        self.assertTrue(self.gated.heartbeat(j, "w-gated-1"))
        self.assertTrue(self.gated.set_progress(j, "w-gated-1", 50))
        self.assertEqual(self.L.stop_if_idle(A, f, sid, "idle")["reason"], "busy")      # processing counts as busy
        self.assertTrue(self.gated.complete(j, "w-gated-1", "outputs/x.mp4"))
        self.assertEqual(self.state_of(j), "completed")
        self.assertTrue(self.L.stop_if_idle(A, f, sid, "idle")["ok"])                   # only now idle

    def test_job_fencing_is_untouched_a_foreign_worker_still_cannot_write(self):
        f, sid = self.active_session(); j = self.job(1)
        self.gated.claim("w-gated-1"); self.L.begin_drain(A, f, sid, 60)
        self.assertFalse(self.gated.heartbeat(j, "w-other-worker"))
        self.assertFalse(self.gated.complete(j, "w-other-worker", "outputs/y.mp4"))

    # ------------------------------------------------------------------ concurrency
    def test_concurrent_claimers_racing_the_drain_never_let_the_stop_happen_over_a_job(self):
        for rounds in range(3):
            self.h.admin.execute("DELETE FROM public.jobs WHERE template_id = 'gpu_gate_tpl'")
            self.h.admin.execute("UPDATE public.gpu_session SET state = 'ended', ended_at = 1 WHERE state NOT IN ('ended','abandoned')")
            f, sid = self.active_session(); j = self.job(rounds + 1)
            stop, claimed = threading.Event(), []

            def spin(n):
                from worker.store_pg import PostgresJobStore
                s = PostgresJobStore(self.dsn, LIM, claim_gate=True)
                try:
                    while not stop.is_set():
                        r = s.claim("w-race-%d" % n)
                        if r:
                            claimed.append(r["id"])
                finally:
                    s.close()
            ts = [threading.Thread(target=spin, args=(n,)) for n in range(4)]
            for t in ts: t.start()
            time.sleep(0.05 * (rounds % 3))
            self.assertTrue(self.L.begin_drain(A, f, sid, 60)["ok"])
            for _ in range(5):
                r = self.L.stop_if_idle(A, f, sid, "idle")
                self.assertEqual((r["ok"], r["reason"]), (False, "busy"), r)            # the job is queued OR processing, never "neither"
                time.sleep(0.01)
            stop.set()
            for t in ts: t.join()
            self.assertLessEqual(len(claimed), 1)                                       # one job, claimed at most once
            self.assertEqual(self.status_state(sid), "draining")

    def status_state(self, sid):
        return self.h.admin.execute("SELECT state FROM public.gpu_session WHERE id = %s", (sid,)).fetchone()[0]

    def test_a_job_arriving_after_the_idle_stop_is_decided_stays_queued_until_the_pod_is_stopped(self):
        f, sid = self.active_session()
        self.L.begin_drain(A, f, sid, 60)
        self.assertTrue(self.L.stop_if_idle(A, f, sid, "idle")["ok"])
        j = self.job(1)
        stop, claimed = threading.Event(), []

        def spin(n):
            from worker.store_pg import PostgresJobStore
            s = PostgresJobStore(self.dsn, LIM, claim_gate=True)
            try:
                while not stop.is_set():
                    r = s.claim("w-late-%d" % n)
                    if r: claimed.append(r["id"])
            finally:
                s.close()
        ts = [threading.Thread(target=spin, args=(n,)) for n in range(3)]
        for t in ts: t.start()
        time.sleep(0.3); stop.set()
        for t in ts: t.join()
        self.assertEqual((claimed, self.state_of(j)), ([], "queued"))
        self.assertTrue(self.L.hold_gate(A, f, 60)["ok"])                               # stopping: the gate is renewed
        self.assertTrue(self.L.set_session_state(A, f, sid, "ended", "stopped")["ok"])
        self.assertEqual(self.gated.claim("w-late-9")["id"], j)                         # the Pod is stopped: the gate is void at once

    # ------------------------------------------------------------------ crash, lease expiry, recovery
    def test_after_a_controller_crash_the_gate_cannot_stay_stuck(self):
        f, sid = self.active_session(lease_ttl=20)
        self.L.begin_drain(A, f, sid, 300)
        j = self.job(1)
        self.assertIsNone(self.gated.claim("w-gated-1"))
        self.h.advance(21)                                                              # no renewals: the lease (not the long gate TTL) ends it
        self.assertFalse(self.L.claims_blocked())
        self.assertEqual(self.gated.claim("w-gated-1")["id"], j)

    def test_a_gate_ttl_that_runs_out_unblocks_even_while_the_lease_is_still_alive(self):
        f, sid = self.active_session()
        self.L.begin_drain(A, f, sid, 10)
        j = self.job(1)
        self.assertIsNone(self.gated.claim("w-gated-1"))
        self.h.advance(11); self.assertTrue(self.L.renew_lease(A, f, 60)["ok"])
        self.assertEqual(self.gated.claim("w-gated-1")["id"], j)

    def test_takeover_and_recovery_reestablish_the_gate_only_for_the_new_owner(self):
        f, sid = self.active_session(lease_ttl=20)
        self.L.begin_drain(A, f, sid, 300)
        self.h.advance(21)
        fb = self.L.acquire_lease(B, 60)["fencing"]
        self.assertGreater(fb, f)
        self.assertFalse(self.L.claims_blocked())
        self.assertEqual(self.L.stop_if_idle(A, f, sid, "x")["reason"], "stale_lease")
        self.assertTrue(self.L.adopt_session(B, fb, sid)["ok"]); self.assertTrue(self.L.mark_recovered(B, fb)["ok"])
        self.assertTrue(self.L.begin_drain(B, fb, sid, 60)["ok"])
        self.assertTrue(self.L.claims_blocked())
        self.assertIsNone(self.gated.claim("w-gated-1") if self.job(1) else None)

    # ------------------------------------------------------------------ privileges
    def test_the_worker_role_can_only_ask_it_cannot_read_or_change_the_gate(self):
        import psycopg
        with psycopg.connect(self.dsn, autocommit=True) as c:
            self.assertFalse(c.execute("SELECT public.gpu_claims_blocked()").fetchone()[0])
            for sql in ("SELECT * FROM public.gpu_claim_gate", "UPDATE public.gpu_claim_gate SET blocked_until = 1e18", "SELECT public.gpu_begin_drain('ctrl-aaaaaaaa', 1, 1, 60)",
                        "SELECT public.gpu_stop_if_idle('ctrl-aaaaaaaa', 1, 1, 'x')", "SELECT public.gpu_hold_gate('ctrl-aaaaaaaa', 1, 60)", "SELECT * FROM public.gpu_session"):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege, msg=sql):
                    c.execute(sql)

    def test_the_controller_cannot_touch_the_gate_table_or_the_jobs(self):
        import psycopg
        with psycopg.connect(os.environ["MYTREND_TEST_PG_CONTROLLER_DSN"], autocommit=True) as c:
            for sql in ("SELECT * FROM public.gpu_claim_gate", "UPDATE public.gpu_claim_gate SET blocked_until = 1e18", "SELECT * FROM public.jobs"):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege, msg=sql):
                    c.execute(sql)

    def test_a_job_row_is_never_modified_by_any_gate_function(self):
        f, sid = self.active_session(); j = self.job(1)
        before = self.h.admin.execute("SELECT state, attempts, worker_id, lease_until, updated_at FROM public.jobs WHERE id = %s", (j,)).fetchone()
        self.L.begin_drain(A, f, sid, 60); self.L.stop_if_idle(A, f, sid, "x"); self.L.hold_gate(A, f, 60)
        self.assertEqual(before, self.h.admin.execute("SELECT state, attempts, worker_id, lease_until, updated_at FROM public.jobs WHERE id = %s", (j,)).fetchone())


if __name__ == "__main__":
    unittest.main()
