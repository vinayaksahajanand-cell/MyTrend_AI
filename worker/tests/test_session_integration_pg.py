"""Session 1 (API / partner keys) x Session 2 (hosted GPU controller) against a real PostgreSQL (scripts/run_pg_tests.py). Skipped without the throwaway database.
Proves, on the ONE `public.jobs` table: jobs inserted exactly as web/lib/db_pg.ts inserts them (role mytrend_api, frontend user id AND partner-derived user id) are the demand the controller counts;
no claim before the GPU session is ready; complete and failed jobs leave the demand; a crashed worker's stale job cannot block the idle stop once recover_stale (janitor) has run.
No network, no RunPod, no spending."""
import os
import unittest

from worker.tests.fake_readiness import GOOD_EVIDENCE
from worker.tests.pg_common import LIM, jid
from worker.tests.test_gpu_ledger import A, ASK, POD, PgHarness

NEEDED = ("MYTREND_TEST_PG_ADMIN_DSN", "MYTREND_TEST_PG_CONTROLLER_DSN", "MYTREND_TEST_PG_WORKER_DSN", "MYTREND_TEST_PG_API_DSN")
FRONTEND_USER = "3f1c2a9e-1111-4222-8333-444455556666"            # a normal signed-in user id (UUID)
PARTNER_USER = "pa1b2c3d4_" + "0123456789abcdef" * 2              # shape of partnerUserId() in web/lib/partner_keys.ts


@unittest.skipUnless(all(os.environ.get(k) for k in NEEDED), "needs the throwaway PostgreSQL (scripts/run_pg_tests.py)")
class TestApiControllerIntegrationPg(unittest.TestCase):
    def setUp(self):
        import psycopg
        from worker.store_pg import PostgresJobStore
        self.psycopg = psycopg
        self.h = PgHarness(); self.addCleanup(self.h.close)
        self.L = self.h.ledger
        self.store = PostgresJobStore(os.environ["MYTREND_TEST_PG_WORKER_DSN"], LIM, claim_gate=True); self.addCleanup(self.store.close)

    def api_submit(self, n, user):
        """The exact INSERT of PgJobStore.create (web/lib/db_pg.ts) as the API role, bound to the user like asUser()."""
        with self.psycopg.connect(os.environ["MYTREND_TEST_PG_API_DSN"]) as c:
            c.execute("SELECT set_config('app.user_id', %s, true)", (user,))
            now = c.execute("SELECT public.mytrend_now()").fetchone()[0]
            c.execute("INSERT INTO public.jobs (id, user_id, template_id, idem_key, state, progress, attempts, input_key, input_key_2, created_at, updated_at) "
                      "VALUES (%s, %s, 'gpu_gate_tpl', %s, 'queued', 0, 0, %s, NULL, %s, %s)", (jid(0xabc000 + n), user, "int-%d" % n, "uploads/%s.jpg" % jid(0xabc000 + n), now, now))
        return jid(0xabc000 + n)

    def state_of(self, j):
        return self.h.admin.execute("SELECT state FROM public.jobs WHERE id = %s", (j,)).fetchone()[0]

    def session(self, ready):
        self.h.set_limits()
        f = self.L.acquire_lease(A, 60)["fencing"]
        self.assertTrue(self.L.mark_recovered(A, f)["ok"])
        a = ASK
        r = self.L.open_session(A, f, POD, a["rate"], a["req_session_cap"], a["req_daily_cap"], a["req_max_starts"], a["expected_job_s"], a["margin_usd"])
        self.assertTrue(r["ok"], r)
        self.assertTrue(self.L.set_session_state(A, f, r["session_id"], "initializing", "t")["ok"])
        if ready:
            self.assertTrue(self.L.mark_ready(A, f, r["session_id"], GOOD_EVIDENCE)["ok"])
        return f, r["session_id"]

    def test_frontend_and_partner_jobs_are_the_controllers_demand_and_flow_through_one_worker(self):
        fe, pa = self.api_submit(1, FRONTEND_USER), self.api_submit(2, PARTNER_USER)
        self.assertEqual(self.L.demand(), (2, 0))                                       # (1)(2) both API paths land in the table the controller counts
        f, sid = self.session(ready=False)
        self.assertIsNone(self.store.claim("w1"))                                       # (4) GPU session not ready: nothing is claimed
        self.assertEqual((self.state_of(fe), self.state_of(pa)), ("queued", "queued"))
        self.assertEqual(self.L.demand(), (2, 0))
        self.assertTrue(self.L.mark_ready(A, f, sid, GOOD_EVIDENCE)["ok"])
        first = self.store.claim("w1"); self.assertEqual(first["id"], fe)               # (3) the same worker claims frontend and partner jobs, oldest first
        self.assertEqual(self.L.demand(), (1, 1))
        self.assertTrue(self.store.complete(fe, "w1", "outputs/%s.mp4" % fe))           # (5) completed leaves the demand
        self.assertEqual(self.L.demand(), (1, 0))
        second = self.store.claim("w1"); self.assertEqual(second["id"], pa)
        self.store.fail(pa, "w1", __import__("worker.errors", fromlist=["Code"]).Code.NO_FACE, "no face", False)
        self.assertEqual(self.state_of(pa), "failed")                                   # (5) failed leaves the demand too
        self.assertEqual(self.L.demand(), (0, 0))
        self.L.begin_drain(A, f, sid, 60)                                               # the controller always drains first
        self.assertTrue(self.L.stop_if_idle(A, f, sid, "idle")["ok"])

    def test_a_crashed_workers_stale_job_blocks_the_stop_only_until_recover_stale_runs(self):
        j = self.api_submit(3, PARTNER_USER)
        f, sid = self.session(ready=True)
        self.assertEqual(self.store.claim("w-dead")["id"], j)
        self.h.admin.execute("UPDATE public.jobs SET lease_until = lease_until - 3600, attempts = %s WHERE id = %s", (LIM.max_attempts, j))      # the worker died: lease long expired, no attempts left
        self.assertEqual(self.L.demand(), (0, 1))
        self.L.begin_drain(A, f, sid, 60)
        self.assertEqual(self.L.stop_if_idle(A, f, sid, "idle")["reason"], "busy")      # (6) until recovery, the stale row counts as work (the safe direction)
        rec = self.store.recover_stale()                                                # the janitor / pg_cron step
        self.assertEqual((rec["requeued"], rec["failed"]), (0, 1))
        self.assertEqual(self.state_of(j), "failed")
        self.assertEqual(self.L.demand(), (0, 0))
        self.assertTrue(self.L.stop_if_idle(A, f, sid, "idle")["ok"])                   # (6) idle shutdown is possible again

    def test_a_stale_job_with_attempts_left_is_requeued_and_counts_as_real_work(self):
        j = self.api_submit(4, FRONTEND_USER)
        f, sid = self.session(ready=True)
        self.assertEqual(self.store.claim("w-dead")["id"], j)
        self.h.admin.execute("UPDATE public.jobs SET lease_until = lease_until - 3600 WHERE id = %s", (j,))
        self.assertEqual(self.store.recover_stale()["requeued"], 1)
        self.assertEqual(self.L.demand(), (1, 0))                                       # a requeued job is genuine demand: the Pod must stay for it
        self.assertEqual(self.store.claim("w2")["id"], j)


if __name__ == "__main__":
    unittest.main()
