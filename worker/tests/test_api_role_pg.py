"""The HTTP API's database role (`mytrend_api`, infra/sql/007_api.sql) against a throwaway PostgreSQL (scripts/run_pg_tests.py). Skipped without the DSNs.
Proves the database itself keeps users apart and keeps the API role small, even if the web code had a bug; and that a job the API role inserts is claimable by the worker's own store."""
import os
import unittest

from worker.tests.pg_common import LIM, jid

ADMIN = os.environ.get("MYTREND_TEST_PG_ADMIN_DSN")
WORKER = os.environ.get("MYTREND_TEST_PG_WORKER_DSN")
API = os.environ.get("MYTREND_TEST_PG_API_DSN")


@unittest.skipUnless(ADMIN and WORKER and API, "set the MYTREND_TEST_PG_* variables (scripts/run_pg_tests.py does it)")
class ApiRole(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        self.psycopg = psycopg
        self.adm = psycopg.connect(ADMIN, autocommit=True, row_factory=dict_row)
        self.addCleanup(self.adm.close)
        self.adm.execute("TRUNCATE public.jobs")

    def api(self, user=None):
        """A connection as the API role inside a transaction bound to `user` (None = no user bound)."""
        c = self.psycopg.connect(API, row_factory=self.psycopg.rows.dict_row)
        self.addCleanup(c.close)
        if user is not None:
            c.execute("SELECT set_config('app.user_id', %s, true)", (user,))
        return c

    def insert(self, c, n, user, state="queued", attempts=0, progress=0):
        return c.execute("INSERT INTO public.jobs (id, user_id, template_id, idem_key, state, progress, attempts, input_key, input_key_2, created_at, updated_at) "
                         "VALUES (%s, %s, 't', %s, %s, %s, %s, %s, NULL, public.mytrend_now(), public.mytrend_now()) RETURNING id",
                         (jid(n), user, "idem-%d" % n, state, progress, attempts, "uploads/%s.jpg" % jid(n)))

    def seed(self):
        for n, u in ((1, "u1"), (2, "u1"), (3, "u2")):
            self.insert(self.adm, n, u)


class TestIsolation(ApiRole):
    def test_with_no_user_bound_the_api_role_sees_nothing(self):
        self.seed()
        c = self.api()
        self.assertEqual(c.execute("SELECT count(*) AS c FROM public.jobs").fetchone()["c"], 0)

    def test_a_bound_user_sees_only_their_own_rows_even_without_a_where_clause(self):
        self.seed()
        c = self.api("u1")
        self.assertEqual(sorted(r["id"] for r in c.execute("SELECT id FROM public.jobs").fetchall()), [jid(1), jid(2)])
        c2 = self.api("u2")
        self.assertEqual([r["id"] for r in c2.execute("SELECT id FROM public.jobs").fetchall()], [jid(3)])
        self.assertIsNone(c2.execute("SELECT id FROM public.jobs WHERE id = %s", (jid(1),)).fetchone())      # another user's id is invisible

    def test_the_binding_lasts_one_transaction_only(self):
        self.seed()
        c = self.api("u1")
        c.commit()                                                                                          # a new transaction: set_config(..., true) is gone
        self.assertEqual(c.execute("SELECT count(*) AS c FROM public.jobs").fetchone()["c"], 0)

    def test_it_cannot_insert_a_job_for_someone_else_or_in_a_non_initial_state(self):
        for kw in ({"user": "u2"}, {"state": "completed"}, {"state": "processing"}, {"attempts": 1}, {"progress": 50}):
            c = self.api("u1")
            with self.assertRaises(self.psycopg.errors.InsufficientPrivilege, msg=str(kw)):
                self.insert(c, 9, kw.get("user", "u1"), state=kw.get("state", "queued"), attempts=kw.get("attempts", 0), progress=kw.get("progress", 0))
            c.rollback()
        c = self.api("u1")
        self.assertEqual(self.insert(c, 10, "u1").fetchone()["id"], jid(10))                                # the honest insert works
        c.commit()
        self.assertEqual(self.adm.execute("SELECT user_id, state FROM public.jobs WHERE id = %s", (jid(10),)).fetchone(), {"user_id": "u1", "state": "queued"})


class TestPrivileges(ApiRole):
    def test_it_cannot_update_delete_or_truncate(self):
        self.seed()
        for stmt in ("UPDATE public.jobs SET state = 'failed'", "DELETE FROM public.jobs", "TRUNCATE public.jobs"):
            c = self.api("u1")
            with self.assertRaises(self.psycopg.errors.InsufficientPrivilege, msg=stmt):
                c.execute(stmt)
            c.rollback()

    def test_it_cannot_read_internal_columns_or_select_star(self):
        self.seed()
        for q in ("SELECT worker_id FROM public.jobs", "SELECT lease_until FROM public.jobs", "SELECT internal_detail FROM public.jobs", "SELECT input_key FROM public.jobs",
                  "SELECT input_key_2 FROM public.jobs", "SELECT attempts FROM public.jobs", "SELECT * FROM public.jobs"):
            c = self.api("u1")
            with self.assertRaises(self.psycopg.errors.InsufficientPrivilege, msg=q):
                c.execute(q)
            c.rollback()

    def test_it_can_read_exactly_the_columns_the_api_needs(self):
        self.seed()
        c = self.api("u1")
        r = c.execute("SELECT id, user_id, template_id, idem_key, state, progress, error_code, output_key, created_at, finished_at FROM public.jobs ORDER BY id LIMIT 1").fetchone()
        self.assertEqual(set(r), {"id", "user_id", "template_id", "idem_key", "state", "progress", "error_code", "output_key", "created_at", "finished_at"})

    def test_it_cannot_touch_other_tables_or_create_things(self):
        c = self.api("u1")
        for stmt in ("SELECT * FROM public.mytrend_schema_version", "CREATE TABLE public.x (a int)", "CREATE ROLE evil", "SELECT public.mytrend_recover_stale(2)"):
            with self.assertRaises(self.psycopg.Error, msg=stmt):
                c.execute(stmt)
            c.rollback()

    def test_the_role_is_small(self):
        r = self.adm.execute("SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls, rolcanlogin, rolconnlimit FROM pg_roles WHERE rolname = 'mytrend_api'").fetchone()
        self.assertEqual((r["rolsuper"], r["rolcreatedb"], r["rolcreaterole"], r["rolreplication"], r["rolbypassrls"], r["rolcanlogin"], r["rolconnlimit"]), (False, False, False, False, False, True, 20))

    def test_the_migration_is_idempotent_and_has_no_password(self):
        repo = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
        with open(os.path.join(repo, "infra", "sql", "007_api.sql"), encoding="utf-8") as fh:
            sql = fh.read()
        self.adm.execute(sql); self.adm.execute(sql)
        self.assertIn(5, [r["version"] for r in self.adm.execute("SELECT version FROM public.mytrend_schema_version").fetchall()])
        self.assertNotIn("PASSWORD", sql.upper().replace("NO PASSWORD", ""))
        self.assertEqual(self.adm.execute("SELECT count(*) AS c FROM pg_policies WHERE tablename = 'jobs' AND policyname LIKE 'mytrend_api_%'").fetchone()["c"], 2)


class TestWorkerCompatibility(ApiRole):
    def test_a_job_inserted_by_the_api_role_is_claimed_completed_and_then_visible_to_the_api_as_completed(self):
        from worker.store_pg import PostgresJobStore
        c = self.api("u1")
        self.insert(c, 20, "u1"); c.commit()
        store = PostgresJobStore(WORKER, LIM)
        self.addCleanup(store.close)
        status, row = store.claim_job(jid(20), "worker-A")
        self.assertEqual(status, "claimed")
        self.assertEqual((row["input_key"], row["input_key_2"], row["user_id"]), ("uploads/%s.jpg" % jid(20), None, "u1"))
        self.assertTrue(store.complete(jid(20), "worker-A", "outputs/%s.mp4" % jid(20)))
        c = self.api("u1")
        r = c.execute("SELECT state, progress, output_key, finished_at FROM public.jobs WHERE id = %s", (jid(20),)).fetchone()
        self.assertEqual((r["state"], r["progress"], r["output_key"]), ("completed", 100, "outputs/%s.mp4" % jid(20)))
        self.assertIsNotNone(r["finished_at"])
        c2 = self.api("u2")
        self.assertIsNone(c2.execute("SELECT id FROM public.jobs WHERE id = %s", (jid(20),)).fetchone())      # still invisible to another user

    def test_the_workers_own_per_user_cap_and_the_apis_agree_on_what_counts_as_active(self):
        from worker.store_pg import PostgresJobStore
        store = PostgresJobStore(WORKER, LIM)
        self.addCleanup(store.close)
        c = self.api("u1")
        self.insert(c, 30, "u1"); self.insert(c, 31, "u1"); c.commit()
        n = self.api("u1").execute("SELECT count(*)::int AS c FROM public.jobs WHERE user_id = 'u1' AND state IN ('queued','processing')").fetchone()["c"]
        self.assertEqual(n, LIM.max_active_per_user)                                                        # the API's cap query counts what the worker's cap counts
        from worker.errors import Code, JobError
        with self.assertRaises(JobError) as cm:
            store.create(jid(32), "u1", "t", "idem-32", "uploads/%s.jpg" % jid(32))
        self.assertEqual(cm.exception.code, Code.TOO_MANY_JOBS)


if __name__ == "__main__":
    unittest.main()
