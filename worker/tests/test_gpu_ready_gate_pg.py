"""Stage C2.5: migrations 013 and 014 against a real throwaway PostgreSQL (scripts/run_pg_tests.py): the ready-before-active trigger, the claim guard on public.jobs for a store WITHOUT the
worker setting, privileges, a disabled trigger, and races. Skipped without the throwaway database. No network, no RunPod."""
import os
import re
import threading
import time
import unittest

from worker.tests.fake_readiness import GOOD_EVIDENCE
from worker.tests.pg_common import LIM, jid
from worker.tests.test_gpu_ledger import A, ASK, B, POD, PgHarness

NEEDED = ("MYTREND_TEST_PG_ADMIN_DSN", "MYTREND_TEST_PG_CONTROLLER_DSN", "MYTREND_TEST_PG_WORKER_DSN")
ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))


def sqlstate(exc):
    return getattr(exc, "sqlstate", None) or getattr(getattr(exc, "diag", None), "sqlstate", None)


@unittest.skipUnless(all(os.environ.get(k) for k in NEEDED), "needs the throwaway PostgreSQL (scripts/run_pg_tests.py)")
class TestReadyGatePg(unittest.TestCase):
    def setUp(self):
        import psycopg
        from worker.store_pg import PostgresJobStore
        self.psycopg = psycopg
        self.h = PgHarness(); self.addCleanup(self.h.close)
        self.L, self.x = self.h.ledger, self.h.admin.execute
        self.dsn = os.environ["MYTREND_TEST_PG_WORKER_DSN"]
        self.plain = PostgresJobStore(self.dsn, LIM); self.addCleanup(self.plain.close)            # NO claim_gate: the database alone must protect

    # -- helpers
    def job(self, n):
        self.x("INSERT INTO public.jobs (id, user_id, template_id, idem_key, state, created_at, updated_at) VALUES (%s, 'u', 'gpu_gate_tpl', %s, 'queued', %s, %s)",
               (jid(0xfeed00 + n), "ready-gate-%d" % n, float(n), float(n)))
        return jid(0xfeed00 + n)

    def state_of(self, j):
        return self.x("SELECT state FROM public.jobs WHERE id = %s", (j,)).fetchone()[0]

    def open(self):
        self.h.set_limits()
        f = self.L.acquire_lease(A, 60)["fencing"]
        self.assertTrue(self.L.mark_recovered(A, f)["ok"])
        r = self.L.open_session(A, f, POD, ASK["rate"], ASK["req_session_cap"], ASK["req_daily_cap"], ASK["req_max_starts"], ASK["expected_job_s"], ASK["margin_usd"])
        self.assertTrue(r["ok"], r)
        return f, r["session_id"]

    def initializing(self):
        f, sid = self.open()
        self.assertTrue(self.L.set_session_state(A, f, sid, "initializing", "t")["ok"])
        return f, sid

    def refused(self, code, sql, params=None, dsn=None):
        if dsn:
            with self.psycopg.connect(dsn, autocommit=True) as c:
                with self.assertRaises(self.psycopg.Error) as cm:
                    c.execute(sql, params)
        else:
            with self.assertRaises(self.psycopg.Error) as cm:
                self.x(sql, params)
        self.assertEqual(sqlstate(cm.exception), code, str(cm.exception)[:120])

    # ------------------------------------------------------------------ the session trigger (MT002)
    def test_no_raw_write_can_make_a_session_active_without_evidence(self):
        f, sid = self.open()                                                           # starting
        self.refused("MT002", "UPDATE public.gpu_session SET state = 'active', ready_at = 1 WHERE id = %s", (sid,))
        self.refused("MT002", "UPDATE public.gpu_session SET state = 'active' WHERE id = %s", (sid,))
        self.refused("MT002", "UPDATE public.gpu_session SET ready_at = 1 WHERE id = %s", (sid,))
        self.assertTrue(self.L.set_session_state(A, f, sid, "initializing", "t")["ok"])
        self.refused("MT002", "UPDATE public.gpu_session SET state = 'active', ready_at = 1 WHERE id = %s", (sid,))
        self.refused("MT002", "UPDATE public.gpu_session SET state = 'active', ready_evidence = '{}'::jsonb WHERE id = %s", (sid,))
        self.assertEqual(self.x("SELECT state FROM public.gpu_session WHERE id = %s", (sid,)).fetchone()[0], "initializing")

    def test_a_session_can_only_be_inserted_as_starting(self):
        self.h.set_limits()
        for state, extra in (("active", ""), ("initializing", ""), ("draining", "")):
            self.refused("MT002", "INSERT INTO public.gpu_session (pod_id, controller_id, fencing_token, state, rate_usd_per_hour, reserved_usd, started_at) VALUES ('abc123def456','x',1,%s,0.5,0.1,1)", (state,))
        self.refused("MT002", "INSERT INTO public.gpu_session (pod_id, controller_id, fencing_token, state, rate_usd_per_hour, reserved_usd, started_at, ready_at) VALUES ('abc123def456','x',1,'starting',0.5,0.1,1,1)")

    def test_ready_at_and_the_evidence_are_immutable_once_set_and_the_function_sets_both(self):
        f, sid = self.initializing()
        self.assertTrue(self.L.mark_ready(A, f, sid, GOOD_EVIDENCE)["ok"])
        row = self.x("SELECT state, ready_at IS NOT NULL, ready_evidence ->> 'models_checked' FROM public.gpu_session WHERE id = %s", (sid,)).fetchone()
        self.assertEqual((row[0], row[1], row[2]), ("active", True, str(GOOD_EVIDENCE["models_checked"])))
        self.refused("MT002", "UPDATE public.gpu_session SET ready_at = ready_at + 1 WHERE id = %s", (sid,))
        self.refused("MT002", "UPDATE public.gpu_session SET ready_evidence = '{\"x\":1}'::jsonb WHERE id = %s", (sid,))
        self.refused("MT002", "UPDATE public.gpu_session SET ready_at = NULL WHERE id = %s", (sid,))
        self.assertTrue(self.L.set_session_state(A, f, sid, "draining", "t")["ok"])
        self.assertTrue(self.L.set_session_state(A, f, sid, "active", "t")["ok"])         # back to active later needs no new evidence

    # ------------------------------------------------------------------ the claim guard (MT001), independent of the worker setting
    def test_a_store_without_the_gate_setting_cannot_claim_while_a_session_is_not_active(self):
        j = self.job(1)
        f, sid = self.initializing()
        self.assertTrue(self.L.claims_blocked())
        self.assertIsNone(self.plain.claim("w-plain-1"))
        st, row = self.plain.claim_job(j, "w-plain-1")
        self.assertEqual((st, row is None or row.get("id") == j), ("not_ready", True))
        self.assertEqual(self.state_of(j), "queued")
        self.assertEqual(self.x("SELECT attempts FROM public.jobs WHERE id = %s", (j,)).fetchone()[0], 0)       # no attempt burnt
        self.refused("MT001", "UPDATE public.jobs SET state = 'processing' WHERE id = %s", (j,))                   # a raw UPDATE is refused too
        self.assertTrue(self.L.mark_ready(A, f, sid, GOOD_EVIDENCE)["ok"])
        self.assertEqual(self.plain.claim("w-plain-1")["id"], j)                                                   # at once

    def test_the_guard_opens_when_the_unready_session_ends(self):
        j = self.job(1)
        f, sid = self.initializing()
        self.assertIsNone(self.plain.claim("w-plain-1"))
        self.assertTrue(self.L.set_session_state(A, f, sid, "stopping", "initialization failed")["ok"])
        self.assertIsNone(self.plain.claim("w-plain-1"))                                                           # a failed initialization stays closed through the stop
        self.assertTrue(self.L.set_session_state(A, f, sid, "ended", "stopped")["ok"])
        self.assertEqual(self.plain.claim("w-plain-1")["id"], j)

    def test_a_job_that_is_already_processing_is_untouched_by_the_guard(self):
        j = self.job(1)
        self.assertEqual(self.plain.claim("w-plain-1")["id"], j)                                                   # idle system: claims normally
        f, sid = self.initializing()
        self.assertTrue(self.plain.heartbeat(j, "w-plain-1"))
        self.assertTrue(self.plain.set_progress(j, "w-plain-1", 40))
        self.assertTrue(self.plain.complete(j, "w-plain-1", "outputs/x.mp4"))
        self.assertEqual(self.state_of(j), "completed")
        j2 = self.job(2)
        self.x("UPDATE public.jobs SET state = 'processing' WHERE id = %s AND false", (j2,))                       # (no-op: nothing to do)
        self.x("UPDATE public.jobs SET state = 'queued', updated_at = 5 WHERE id = %s", (j2,))                      # queued -> queued is not a claim

    # ------------------------------------------------------------------ privileges
    def test_the_worker_role_cannot_disable_the_triggers_bypass_them_or_call_the_ready_function(self):
        ps = self.psycopg
        with ps.connect(self.dsn, autocommit=True) as c:
            for sql in ("ALTER TABLE public.jobs DISABLE TRIGGER mytrend_jobs_gpu_claim_guard", "ALTER TABLE public.gpu_session DISABLE TRIGGER gpu_session_ready_guard",
                        "DROP TRIGGER mytrend_jobs_gpu_claim_guard ON public.jobs", "SET session_replication_role = replica",
                        "SELECT public.gpu_mark_ready('x', 1, 1, '{}'::jsonb)", "SELECT public.gpu_gate_guard_ok()", "SELECT public.gpu_clear_pause('a long enough note here')",
                        "SELECT public.gpu_set_pause('x', 1, NULL, 'readiness_fatal', 'x')", "SELECT public.gpu_pause_state()"):
                with self.assertRaises(ps.errors.InsufficientPrivilege, msg=sql):
                    c.execute(sql)

    def test_the_controller_role_cannot_clear_the_pause_or_touch_the_tables_or_triggers(self):
        ps = self.psycopg
        with ps.connect(os.environ["MYTREND_TEST_PG_CONTROLLER_DSN"], autocommit=True) as c:
            for sql in ("SELECT public.gpu_clear_pause('a long enough note here')", "UPDATE public.gpu_pause SET paused = false", "SELECT * FROM public.gpu_pause",
                        "ALTER TABLE public.jobs DISABLE TRIGGER mytrend_jobs_gpu_claim_guard", "SET session_replication_role = replica", "SELECT public.gpu_session_ready_guard()",
                        "SELECT public.mytrend_jobs_gpu_claim_guard()"):
                with self.assertRaises(ps.Error, msg=sql):
                    c.execute(sql)

    def test_pause_state_row_is_unreadable_to_application_roles_and_rls_is_on(self):
        self.assertTrue(self.x("SELECT relrowsecurity FROM pg_class WHERE oid = 'public.gpu_pause'::regclass").fetchone()[0])
        for role in ("mytrend_controller", "mytrend_worker"):
            self.assertFalse(self.x("SELECT has_table_privilege(%s, 'public.gpu_pause', 'SELECT,INSERT,UPDATE,DELETE')", (role,)).fetchone()[0], role)

    # ------------------------------------------------------------------ a missing or disabled guard stops everything that depends on it
    def _toggle(self, table, trigger, enable):
        self.x("ALTER TABLE public.%s %s TRIGGER %s" % (table, "ENABLE" if enable else "DISABLE", trigger))

    def test_a_disabled_claim_guard_is_detected_and_no_session_opens_or_activates(self):
        self.assertTrue(self.L.gate_guard_ok())
        f, sid = self.initializing()
        self._toggle("jobs", "mytrend_jobs_gpu_claim_guard", False)
        try:
            self.assertFalse(self.L.gate_guard_ok())
            self.assertEqual(self.L.mark_ready(A, f, sid, GOOD_EVIDENCE)["reason"], "guard_missing")
            self.assertTrue(self.L.set_session_state(A, f, sid, "stopping", "x")["ok"])
            self.assertTrue(self.L.set_session_state(A, f, sid, "ended", "x")["ok"])
            self.assertEqual(self.L.open_session(A, f, POD, ASK["rate"], ASK["req_session_cap"], ASK["req_daily_cap"], ASK["req_max_starts"], ASK["expected_job_s"], ASK["margin_usd"])["reason"], "guard_missing")
        finally:
            self._toggle("jobs", "mytrend_jobs_gpu_claim_guard", True)
        self.assertTrue(self.L.gate_guard_ok())
        self.assertTrue(self.L.open_session(A, f, POD, ASK["rate"], ASK["req_session_cap"], ASK["req_daily_cap"], ASK["req_max_starts"], ASK["expected_job_s"], ASK["margin_usd"])["ok"])

    def test_a_disabled_session_trigger_is_detected_too(self):
        self._toggle("gpu_session", "gpu_session_ready_guard", False)
        try:
            self.assertFalse(self.L.gate_guard_ok())
        finally:
            self._toggle("gpu_session", "gpu_session_ready_guard", True)
        self.assertTrue(self.L.gate_guard_ok())

    # ------------------------------------------------------------------ takeover and races
    def test_a_crash_adopted_initializing_session_becomes_active_only_through_mark_ready(self):
        f, sid = self.initializing()
        self.h.advance(500)                                                             # controller A is gone; its lease expired
        self.assertTrue(self.L.claims_blocked())                                        # and the gate is still closed (no TTL)
        fb = self.L.acquire_lease(B, 60)["fencing"]
        self.assertTrue(self.L.adopt_session(B, fb, sid)["ok"])
        self.assertTrue(self.L.mark_recovered(B, fb)["ok"])
        self.assertEqual(self.L.set_session_state(B, fb, sid, "active", "x")["reason"], "use_mark_ready")
        self.assertTrue(self.L.mark_ready(B, fb, sid, GOOD_EVIDENCE)["ok"])
        self.assertFalse(self.L.claims_blocked())

    def test_claimers_racing_the_activation_never_win_a_job_before_mark_ready_commits(self):
        from worker.store_pg import PostgresJobStore
        jobs = [self.job(i) for i in range(1, 7)]
        f, sid = self.initializing()
        stores = [PostgresJobStore(self.dsn, LIM) for _ in range(4)]
        for s in stores:
            self.addCleanup(s.close)
        stop, claimed, lock = threading.Event(), [], threading.Lock()

        def claimer(i):
            while not stop.is_set():
                row = stores[i].claim("w-race-%d" % i)
                if row is not None:
                    with lock:
                        claimed.append((time.time(), row["id"]))
                time.sleep(0.01)
        ts = [threading.Thread(target=claimer, args=(i,), daemon=True) for i in range(4)]
        for t in ts:
            t.start()
        time.sleep(0.6)
        with lock:
            before = len(claimed)
        self.assertEqual(before, 0)                                                     # nothing before the activation
        self.assertEqual(self.x("SELECT count(*) FROM public.jobs WHERE state = 'processing'").fetchone()[0], 0)
        t_ready = time.time()
        self.assertTrue(self.L.mark_ready(A, f, sid, GOOD_EVIDENCE)["ok"])
        end = time.time() + 8
        while time.time() < end and not claimed:
            time.sleep(0.02)
        stop.set()
        for t in ts:
            t.join(5)
        self.assertTrue(claimed)
        self.assertTrue(all(c[0] >= t_ready - 0.05 for c in claimed))                   # every claim came after the activation
        self.assertEqual(len({c[1] for c in claimed}), len(claimed))                    # and no job was claimed twice

    # ------------------------------------------------------------------ static: who may move a job to processing
    def test_only_the_postgres_store_moves_a_job_from_queued_to_processing(self):
        hits = []
        for base in (os.path.join(ROOT, "worker"), os.path.join(ROOT, "scripts"), os.path.join(ROOT, "web", "lib"), os.path.join(ROOT, "web", "app")):
            for d, _, files in os.walk(base):
                if "tests" in d.split(os.sep) or "node_modules" in d:
                    continue
                for fn in files:
                    if not fn.endswith((".py", ".ts", ".mjs")):
                        continue
                    text = open(os.path.join(d, fn), encoding="utf-8", errors="replace").read()
                    if re.search(r"UPDATE\s+(public\.)?jobs\s+SET\s+state\s*=\s*'processing'", text, re.I):
                        hits.append(os.path.relpath(os.path.join(d, fn), ROOT).replace("\\", "/"))
        self.assertEqual(sorted(hits), ["worker/jobs.py", "worker/store_pg.py"])        # jobs.py is the SQLite local store (not under the database guard; see docs/GPU_LEDGER.md)


@unittest.skipUnless(all(os.environ.get(k) for k in NEEDED), "needs the throwaway PostgreSQL (scripts/run_pg_tests.py)")
class TestRollbackAndReapplyPg(unittest.TestCase):
    """Migrations 013 and 014: roll back in the documented order, check that the 010/012 behaviour is back, re-apply (twice: idempotent). The throwaway database is restored in `finally`."""
    def setUp(self):
        import psycopg
        self.psycopg = psycopg
        self.h = PgHarness(); self.addCleanup(self.h.close)
        self.L, self.x = self.h.ledger, self.h.admin.execute

    @staticmethod
    def sql(*parts):
        return open(os.path.join(ROOT, "infra", "sql", *parts), encoding="utf-8").read()

    def versions(self):
        return [r[0] for r in self.x("SELECT version FROM public.mytrend_schema_version ORDER BY version").fetchall()]

    def fdef(self, sig):
        return self.x("SELECT pg_get_functiondef(%s::regprocedure)", (sig,)).fetchone()[0]

    def exists(self, name):
        return bool(self.x("SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'public' AND p.proname = %s", (name,)).fetchone()[0])

    def trigger(self, table, name):
        return bool(self.x("SELECT count(*) FROM pg_trigger WHERE tgrelid = %s::regclass AND tgname = %s", ("public." + table, name)).fetchone()[0])

    def reapply(self):
        self.x(self.sql("013_gpu_pause.sql"))
        self.x(self.sql("014_gpu_ready_gate.sql"))

    def open(self, f):
        return self.L.open_session(A, f, POD, ASK["rate"], ASK["req_session_cap"], ASK["req_daily_cap"], ASK["req_max_starts"], ASK["expected_job_s"], ASK["margin_usd"])

    def test_rollback_in_order_restores_the_010_and_012_behaviour_and_reapplying_is_idempotent(self):
        from worker.store_pg import PostgresJobStore
        store = PostgresJobStore(os.environ["MYTREND_TEST_PG_WORKER_DSN"], LIM); self.addCleanup(store.close)
        try:
            self.assertTrue({11, 12} <= set(self.versions()))
            # 013 refuses to roll back while 014 is applied, and changes nothing
            with self.assertRaises(self.psycopg.Error):
                self.x(self.sql("rollback", "013_gpu_pause_rollback.sql"))
            self.assertTrue({11, 12} <= set(self.versions()))
            self.assertTrue(self.exists("gpu_set_pause"))

            # roll back 014
            self.x(self.sql("rollback", "014_gpu_ready_gate_rollback.sql"))
            v = self.versions()
            self.assertEqual((11 in v, 12 in v), (True, False))
            self.assertFalse(self.exists("gpu_mark_ready") or self.exists("gpu_gate_guard_ok"))
            self.assertFalse(self.trigger("jobs", "mytrend_jobs_gpu_claim_guard") or self.trigger("gpu_session", "gpu_session_ready_guard"))
            self.assertEqual(self.x("SELECT count(*) FROM information_schema.columns WHERE table_name = 'gpu_session' AND column_name = 'ready_evidence'").fetchone()[0], 0)
            self.assertNotIn("ready_at IS NULL", self.fdef("public.gpu_claims_blocked()"))
            self.assertNotIn("use_mark_ready", self.fdef("public.gpu_set_session_state(text, bigint, bigint, text, text)"))
            self.h.set_limits()
            f = self.L.acquire_lease(A, 60)["fencing"]
            self.assertTrue(self.L.mark_recovered(A, f)["ok"])
            sid = self.open(f)["session_id"]
            self.assertTrue(self.L.set_session_state(A, f, sid, "initializing", "t")["ok"])
            self.assertFalse(self.L.claims_blocked())                                                    # the 012 rule only: a never-ready session no longer blocks
            self.assertTrue(self.L.set_session_state(A, f, sid, "active", "t")["ok"])                    # the 010 behaviour: direct activation
            self.assertTrue(self.L.pause_state()["paused"] is False)                                     # 013 is still there
            self.assertTrue(self.L.begin_drain(A, f, sid, 60)["ok"])
            self.assertTrue(self.L.claims_blocked())                                                     # and 012's drain gate still works
            self.assertTrue(self.L.set_session_state(A, f, sid, "ended", "t")["ok"])

            # roll back 013
            self.x(self.sql("rollback", "013_gpu_pause_rollback.sql"))
            self.assertEqual({11, 12} & set(self.versions()), set())
            self.assertFalse(self.exists("gpu_set_pause") or self.exists("gpu_pause_state") or self.exists("gpu_clear_pause"))
            self.assertEqual(self.x("SELECT count(*) FROM pg_class WHERE oid = to_regclass('public.gpu_pause')::oid").fetchone()[0], 0)
            self.assertNotIn("paused", self.fdef("public.gpu_open_session(text, bigint, text, numeric, numeric, numeric, integer, double precision, numeric)"))
            self.assertTrue(self.open(f)["ok"])                                                          # the 010 open_session works
            self.x("UPDATE public.gpu_session SET state = 'ended', ended_at = 1 WHERE state NOT IN ('ended','abandoned')")

            # re-apply, twice
            for _ in range(2):
                self.reapply()
                self.assertTrue({11, 12} <= set(self.versions()))
            self.assertTrue(self.L.gate_guard_ok())
            self.assertFalse(self.L.pause_state()["paused"])                                             # no default pause after re-applying
            self.x("UPDATE public.gpu_session SET state = 'ended', ended_at = 1 WHERE state NOT IN ('ended','abandoned')")
            r = self.open(f)                                                                             # the same controller lease (A) is still valid
            self.assertTrue(r["ok"], r)
            sid = r["session_id"]
            self.assertTrue(self.L.set_session_state(A, f, sid, "initializing", "t")["ok"])
            self.assertEqual(self.L.set_session_state(A, f, sid, "active", "t")["reason"], "use_mark_ready")   # 014 is back in force
            self.assertTrue(self.L.mark_ready(A, f, sid, GOOD_EVIDENCE)["ok"])
        finally:
            for mig in ("013_gpu_pause.sql", "014_gpu_ready_gate.sql"):
                self.x(self.sql(mig))                                                                    # always leave the throwaway database fully migrated


if __name__ == "__main__":
    unittest.main()
