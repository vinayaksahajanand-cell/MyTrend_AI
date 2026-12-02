"""PostgresJobStore against a THROWAWAY PostgreSQL 16 container (scripts/run_pg_tests.py starts it and exports the DSNs). Skipped when the DSNs are not set,
so the default test run (SQLite, no psycopg) is unaffected. Includes tests with separate OS processes racing on the same database."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from worker.errors import Code, JobError
from worker.jobs import JobStore
from worker.janitor import Janitor
from worker.service import JobService
from worker.storage import LocalStorage
from worker.tests.helpers import make_jpeg
from worker.tests.pg_common import LIM, build_runtime, jid, make_registry

ADMIN = os.environ.get("MYTREND_TEST_PG_ADMIN_DSN")
WORKER = os.environ.get("MYTREND_TEST_PG_WORKER_DSN")
HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pg_proc_helper.py")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
OFF = "set MYTREND_TEST_PG_ADMIN_DSN / MYTREND_TEST_PG_WORKER_DSN (scripts/run_pg_tests.py does it)"


def admin():
    import psycopg
    from psycopg.rows import dict_row
    return psycopg.connect(ADMIN, autocommit=True, row_factory=dict_row)


def spawn(*args, env_extra=None):
    env = dict(os.environ, PYTHONPATH=REPO, **(env_extra or {}))
    return subprocess.Popen([sys.executable, "-W", "ignore", HELPER] + [str(a) for a in args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)


def result(p, timeout=90):
    out, err = p.communicate(timeout=timeout)
    lines = [l for l in out.splitlines() if l.startswith("RESULT ")]
    if not lines:
        raise AssertionError("helper gave no result; stderr: " + err[-400:])
    return json.loads(lines[-1][7:])


@unittest.skipUnless(ADMIN and WORKER, OFF)
class PgCase(unittest.TestCase):
    def setUp(self):
        from worker.store_pg import PostgresJobStore
        self.adm = admin()
        self.addCleanup(self.adm.close)
        self.adm.execute("TRUNCATE public.jobs")
        self.store = PostgresJobStore(WORKER, LIM)
        self.addCleanup(self.store.close)
        self.tmp = tempfile.mkdtemp(prefix="wk_pg_")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def row(self, job):
        return self.adm.execute("SELECT * FROM public.jobs WHERE id = %s", (job,)).fetchone()

    def mk(self, n, user="u1", idem=None, tpl="t_occ"):
        return self.store.create(jid(n), user, tpl, idem or "idem-%d" % n, "uploads/%s.jpg" % jid(n))


class TestMigration(PgCase):
    def test_migration_applies_again_without_error_and_leaves_the_data_alone(self):
        self.mk(1)
        with open(os.path.join(REPO, "infra", "sql", "001_jobs.sql"), encoding="utf-8") as fh:
            self.adm.execute(fh.read())
        self.assertEqual(self.row(jid(1))["state"], "queued")
        self.assertIn(1, [r["version"] for r in self.adm.execute("SELECT version FROM public.mytrend_schema_version").fetchall()])        # 001 is recorded (003 adds 2)

    def test_the_worker_role_has_least_privilege(self):
        import psycopg
        c = psycopg.connect(WORKER, autocommit=True)
        self.addCleanup(c.close)
        self.mk(1)
        self.assertEqual(c.execute("SELECT count(*) FROM public.jobs").fetchone()[0], 1)                  # select / insert / update work (the store uses them)
        for stmt in ("DELETE FROM public.jobs", "TRUNCATE public.jobs", "DROP TABLE public.jobs", "ALTER TABLE public.jobs ADD COLUMN x int",
                     "CREATE TABLE public.evil (x int)", "SELECT * FROM public.mytrend_schema_version", "SELECT rolpassword FROM pg_authid", "CREATE ROLE evil",
                     "DROP FUNCTION public.mytrend_now()", "CREATE EXTENSION pg_trgm"):
            with self.subTest(stmt=stmt), self.assertRaises(psycopg.Error):
                c.execute(stmt)
        role = self.adm.execute("SELECT rolsuper, rolcreaterole, rolcreatedb, rolbypassrls, rolreplication, rolconnlimit FROM pg_roles WHERE rolname = 'mytrend_worker'").fetchone()
        self.assertEqual((role["rolsuper"], role["rolcreaterole"], role["rolcreatedb"], role["rolbypassrls"], role["rolreplication"]), (False,) * 5)
        self.assertEqual(role["rolconnlimit"], 20)

    def test_row_level_security_is_on_and_other_roles_see_nothing(self):
        import psycopg
        self.assertTrue(self.adm.execute("SELECT relrowsecurity FROM pg_class WHERE oid = 'public.jobs'::regclass").fetchone()["relrowsecurity"])
        self.mk(1)
        for role, grant in (("mytrend_probe_nogrant", False), ("mytrend_probe_grant_no_policy", True)):
            self.adm.execute("DROP ROLE IF EXISTS " + role)
            self.adm.execute("CREATE ROLE %s LOGIN PASSWORD 'probe-pw'" % role)
            self.addCleanup(lambda r=role: (self.adm.execute("DROP OWNED BY " + r), self.adm.execute("DROP ROLE IF EXISTS " + r)))
            if grant:
                self.adm.execute("GRANT SELECT, UPDATE, DELETE ON public.jobs TO " + role)
        base = ADMIN.split("@", 1)[1]
        nogrant = psycopg.connect("postgresql://mytrend_probe_nogrant:probe-pw@" + base, autocommit=True)
        self.addCleanup(nogrant.close)
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            nogrant.execute("SELECT * FROM public.jobs")
        granted = psycopg.connect("postgresql://mytrend_probe_grant_no_policy:probe-pw@" + base, autocommit=True)
        self.addCleanup(granted.close)
        self.assertEqual(granted.execute("SELECT count(*) FROM public.jobs").fetchone()[0], 0)            # RLS: no policy for this role = no rows
        self.assertEqual(granted.execute("UPDATE public.jobs SET progress = 50").rowcount, 0)
        self.assertEqual(granted.execute("DELETE FROM public.jobs").rowcount, 0)
        self.assertEqual(self.row(jid(1))["progress"], 0)
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            granted.execute("SELECT public.mytrend_recover_stale(2)")                                    # functions are not public either

    def test_sql_error_codes_match_the_python_enum(self):
        self.mk(1)
        self.store.claim_job(jid(1), "wA")
        self.adm.execute("UPDATE public.jobs SET lease_until = 0, attempts = 2 WHERE id = %s", (jid(1),))
        self.store.recover_stale()
        self.assertEqual(self.row(jid(1))["error_code"], Code.WORKER_LOST.value)
        self.mk(2)
        self.adm.execute("UPDATE public.jobs SET created_at = 0 WHERE id = %s", (jid(2),))
        self.assertEqual(self.store.expire_old(), 1)
        self.assertEqual(self.row(jid(2))["error_code"], Code.EXPIRED.value)

    def test_the_pg_cron_file_is_separate_documented_as_untested_and_calls_the_shared_functions(self):
        with open(os.path.join(REPO, "infra", "sql", "002_pg_cron_recovery.sql"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("NOT applied or tested", text)
        self.assertIn("mytrend_recover_stale(2)", text)
        self.assertIn("mytrend_expire_old(86400)", text)
        self.assertIn("does NOT re-send", text)
        with open(os.path.join(REPO, "infra", "sql", "001_jobs.sql"), encoding="utf-8") as fh:
            sql001 = fh.read()
        self.assertNotIn("CREATE EXTENSION", sql001)                                                    # 001 never depends on the extension
        self.assertNotIn("cron.schedule", sql001)


class TestDuplicatesAndLimits(PgCase):
    def test_identical_live_key_returns_the_existing_job(self):
        self.assertEqual(self.mk(1, idem="same"), (jid(1), True))
        self.assertEqual(self.mk(2, idem="same"), (jid(1), False))
        self.assertEqual(self.adm.execute("SELECT count(*) AS c FROM public.jobs").fetchone()["c"], 1)

    def test_a_completed_job_still_blocks_but_a_failed_one_does_not(self):
        self.mk(1, idem="k")
        self.store.claim_job(jid(1), "wA")
        self.assertTrue(self.store.complete(jid(1), "wA", "outputs/x.mp4"))
        self.assertEqual(self.mk(2, idem="k"), (jid(1), False))                                          # completed = live: no second GPU job
        self.mk(3, idem="f")
        self.store.claim_job(jid(3), "wA")
        self.assertEqual(self.store.fail(jid(3), "wA", Code.NO_FACE, "x", False), "failed")
        self.assertEqual(self.mk(4, idem="f"), (jid(4), True))                                           # the user may try again

    def test_per_user_active_limit_and_other_users_are_independent(self):
        self.mk(1)
        self.mk(2)
        with self.assertRaises(JobError) as cm:
            self.mk(3)
        self.assertEqual(cm.exception.code, Code.TOO_MANY_JOBS)
        self.assertEqual(self.mk(4, user="u2"), (jid(4), True))

    def test_racing_threads_with_one_key_create_exactly_one_job(self):
        out, errs = [], []

        def go(n):
            from worker.store_pg import PostgresJobStore
            s = PostgresJobStore(WORKER, LIM)
            try:
                out.append(s.create(jid(100 + n), "u%d" % n, "t_occ", "shared-key", "uploads/%s.jpg" % jid(100 + n)))      # different users, SAME key
            except Exception as exc:
                errs.append(exc)
            finally:
                s.close()
        ts = [threading.Thread(target=go, args=(i,)) for i in range(8)]
        [t.start() for t in ts]
        [t.join(30) for t in ts]
        self.assertEqual(errs, [])
        self.assertEqual(sum(1 for _id, created in out if created), 1)
        self.assertEqual(len({_id for _id, _c in out}), 1)
        self.assertEqual(self.adm.execute("SELECT count(*) AS c FROM public.jobs").fetchone()["c"], 1)

    def test_racing_threads_cannot_beat_the_per_user_limit(self):
        res = []

        def go(n):
            from worker.store_pg import PostgresJobStore
            s = PostgresJobStore(WORKER, LIM)
            try:
                s.create(jid(200 + n), "same-user", "t_occ", "k%d" % n, "uploads/%s.jpg" % jid(200 + n))
                res.append("ok")
            except JobError as exc:
                res.append(exc.code.value)
            finally:
                s.close()
        ts = [threading.Thread(target=go, args=(i,)) for i in range(10)]
        [t.start() for t in ts]
        [t.join(30) for t in ts]
        self.assertEqual((res.count("ok"), res.count("TOO_MANY_JOBS")), (2, 8))
        self.assertEqual(self.adm.execute("SELECT count(*) AS c FROM public.jobs WHERE user_id = 'same-user'").fetchone()["c"], 2)


class TestClaimsAndOwnership(PgCase):
    def test_claim_job_statuses(self):
        self.assertEqual(self.store.claim_job(jid(9), "wA"), ("missing", None))
        self.mk(1)
        st, row = self.store.claim_job(jid(1), "wA")
        self.assertEqual((st, row["state"], row["attempts"], row["worker_id"]), ("claimed", "processing", 1, "wA"))
        self.assertEqual(self.store.claim_job(jid(1), "wB")[0], "in_progress")
        self.mk(2)
        self.assertEqual(self.store.claim_job(jid(2), "wA")[0], "worker_busy")                           # wA already holds a live lease
        self.store.complete(jid(1), "wA", "outputs/a.mp4")
        self.assertEqual(self.store.claim_job(jid(1), "wB")[0], "completed")
        self.adm.execute("UPDATE public.jobs SET attempts = 2 WHERE id = %s", (jid(2),))
        self.assertEqual(self.store.claim_job(jid(2), "wC")[0], "not_ready")
        self.adm.execute("UPDATE public.jobs SET state = 'failed' WHERE id = %s", (jid(2),))
        self.assertEqual(self.store.claim_job(jid(2), "wC")[0], "failed")

    def test_claim_is_fifo_and_one_live_lease_per_worker(self):
        for n in (3, 1, 2):
            self.mk(n, user="u%d" % n)
            time.sleep(0.02)
        first = self.store.claim("wA")
        self.assertEqual(first["id"], jid(3))                                                            # created first
        self.assertIsNone(self.store.claim("wA"))                                                        # wA is busy
        self.assertEqual(self.store.claim("wB")["id"], jid(1))
        self.assertEqual(self.store.claim("wC")["id"], jid(2))
        self.assertIsNone(self.store.claim("wD"))

    def test_only_the_owner_can_write_and_a_recovered_worker_is_fenced_out(self):
        self.mk(1)
        self.store.claim_job(jid(1), "wA")
        for call in (lambda: self.store.heartbeat(jid(1), "wB"), lambda: self.store.set_progress(jid(1), "wB", 50), lambda: self.store.complete(jid(1), "wB", "outputs/x.mp4"),
                     lambda: self.store.fail(jid(1), "wB", Code.RUNNER_FAILED, "x", True)):
            self.assertIn(call(), (False, None))
        self.assertEqual(self.row(jid(1))["state"], "processing")
        # wA's lease expires, the job is recovered and wB takes it over; the old owner must not be able to publish
        self.adm.execute("UPDATE public.jobs SET lease_until = 0 WHERE id = %s", (jid(1),))
        self.assertEqual(self.store.recover_stale(), {"requeued": 1, "failed": 0})
        self.assertEqual(self.store.claim_job(jid(1), "wB")[0], "claimed")
        self.assertFalse(self.store.complete(jid(1), "wA", "outputs/old.mp4"))
        self.assertIsNone(self.store.fail(jid(1), "wA", Code.INTERNAL, "late", False))
        self.assertFalse(self.store.heartbeat(jid(1), "wA"))
        self.assertTrue(self.store.complete(jid(1), "wB", "outputs/new.mp4"))
        self.assertEqual((self.row(jid(1))["output_key"], self.row(jid(1))["worker_id"]), ("outputs/new.mp4", "wB"))

    def test_progress_only_moves_forward_and_complete_clears_the_error(self):
        self.mk(1)
        self.store.claim_job(jid(1), "wA")
        self.store.set_progress(jid(1), "wA", 60)
        self.store.set_progress(jid(1), "wA", 30)
        self.assertEqual(self.row(jid(1))["progress"], 60)
        self.store.set_progress(jid(1), "wA", 500)
        self.assertEqual(self.row(jid(1))["progress"], 100)
        self.adm.execute("UPDATE public.jobs SET error_code = 'RUNNER_FAILED', internal_detail = 'old' WHERE id = %s", (jid(1),))
        self.assertTrue(self.store.complete(jid(1), "wA", "outputs/z.mp4"))
        r = self.row(jid(1))
        self.assertEqual((r["state"], r["progress"], r["error_code"], r["internal_detail"], r["lease_until"]), ("completed", 100, None, None, None))
        self.assertIsNotNone(r["finished_at"])

    def test_retry_limit_non_retryable_and_detail_truncation(self):
        self.mk(1)
        self.store.claim_job(jid(1), "wA")
        self.assertEqual(self.store.fail(jid(1), "wA", Code.RUNNER_FAILED, "x" * 900, True), "queued")      # attempt 1 of 2: back to the queue
        r = self.row(jid(1))
        self.assertEqual((r["state"], r["progress"], r["worker_id"], r["lease_until"], r["error_code"], len(r["internal_detail"])), ("queued", 0, None, None, "RUNNER_FAILED", 500))
        self.assertEqual(self.store.claim_job(jid(1), "wB")[1]["attempts"], 2)
        self.assertEqual(self.store.fail(jid(1), "wB", Code.RUNNER_FAILED, "again", True), "failed")      # attempts used up: retryable or not, it ends here
        self.assertEqual(self.store.claim_job(jid(1), "wC")[0], "failed")
        self.mk(2)
        self.store.claim_job(jid(2), "wA")
        self.assertEqual(self.store.fail(jid(2), "wA", Code.NO_FACE, "no face", False), "failed")           # never retried
        self.assertIsNotNone(self.row(jid(2))["finished_at"])

    def test_same_sequence_gives_the_same_answers_as_the_sqlite_store(self):
        def script(s):
            t = []
            t.append(s.create(jid(1), "u", "t_occ", "i1", "uploads/%s.jpg" % jid(1)))
            t.append(s.create(jid(2), "u", "t_occ", "i1", "uploads/%s.jpg" % jid(2)))
            t.append(s.claim_job(jid(1), "wA")[0])
            t.append(s.claim_job(jid(1), "wB")[0])
            t.append(s.heartbeat(jid(1), "wB"))
            t.append(s.set_progress(jid(1), "wA", 40))
            t.append(s.fail(jid(1), "wA", Code.RUNNER_FAILED, "d", True))
            t.append(s.claim_job(jid(1), "wA")[1]["attempts"])
            t.append(s.fail(jid(1), "wA", Code.RUNNER_FAILED, "d", True))
            t.append(s.claim_job(jid(1), "wA")[0])
            t.append(s.create(jid(3), "u", "t_occ", "i1", "uploads/%s.jpg" % jid(3)))
            t.append(sorted(s.counts().items()))
            t.append(s.complete(jid(9), "wA", "outputs/x.mp4"))
            t.append(s.get_for_user(jid(3), "someone-else"))
            t.append(sorted(k for k in s.referenced_input_keys()))
            return t
        sqlite = JobStore(":memory:", LIM)
        self.addCleanup(sqlite.close)
        self.assertEqual(script(self.store), script(sqlite))


class TestDatabaseClockAndLeases(PgCase):
    def test_leases_use_the_database_clock_not_the_workers(self):
        self.mk(1)
        real = time.time()
        with mock.patch("time.time", lambda: real + 10 * 86400):                                         # a worker whose clock is ten days ahead
            st, row = self.store.claim_job(jid(1), "wA")
        db_now = self.adm.execute("SELECT extract(epoch FROM clock_timestamp())::double precision AS n").fetchone()["n"]
        self.assertAlmostEqual(row["lease_until"], db_now + LIM.lease_s, delta=5)
        self.assertAlmostEqual(row["started_at"], db_now, delta=5)

    def test_lease_expiry_requeues_then_a_heartbeat_keeps_a_lease_alive(self):
        self.mk(1)
        self.mk(2)
        self.store.claim_job(jid(1), "wA")
        self.store.claim_job(jid(2), "wB")
        self.assertEqual(self.store.recover_stale(), {"requeued": 0, "failed": 0})                       # nothing is stale yet
        time.sleep(1.2)
        self.assertTrue(self.store.heartbeat(jid(2), "wB"))                                              # wB lives on, wA is silent
        time.sleep(1.2)                                                                                  # wA: 2.4 s since claim > 2 s lease; wB: 1.2 s since heartbeat
        self.assertEqual(self.store.recover_stale(), {"requeued": 1, "failed": 0})
        self.assertEqual((self.row(jid(1))["state"], self.row(jid(1))["error_code"], self.row(jid(1))["worker_id"]), ("queued", "WORKER_LOST", None))
        self.assertEqual(self.row(jid(2))["state"], "processing")
        self.assertEqual(self.store.live_job_ids(), {jid(2)})

    def test_an_expired_lease_with_no_attempts_left_fails_with_worker_lost_and_is_not_requeued(self):
        self.mk(1)
        self.store.claim_job(jid(1), "wA")
        self.adm.execute("UPDATE public.jobs SET attempts = 2 WHERE id = %s", (jid(1),))
        time.sleep(2.3)
        self.assertEqual(self.store.recover_stale(), {"requeued": 0, "failed": 1})
        r = self.row(jid(1))
        self.assertEqual((r["state"], r["error_code"], r["lease_until"]), ("failed", "WORKER_LOST", None))
        self.assertIsNotNone(r["finished_at"])
        self.assertEqual(self.store.recover_stale(), {"requeued": 0, "failed": 0})                       # idempotent

    def test_max_job_age_backstop(self):
        from worker.config import Limits
        from worker.store_pg import PostgresJobStore
        short = PostgresJobStore(WORKER, Limits(job_timeout_s=1, lease_s=2, heartbeat_s=0.5, max_attempts=2, max_job_age_s=1))
        self.addCleanup(short.close)
        self.mk(1)
        self.mk(2)
        self.store.claim_job(jid(2), "wA")
        self.assertEqual(short.expire_old(), 0)
        time.sleep(1.4)
        self.assertEqual(short.expire_old(), 2)                                                          # queued and processing alike
        self.assertEqual({self.row(jid(n))["state"] for n in (1, 2)}, {"failed"})
        self.assertEqual(self.row(jid(2))["worker_id"], None)
        self.assertEqual(short.expire_old(), 0)

    def test_concurrent_recovery_never_double_counts(self):
        for n in range(1, 7):
            self.mk(n, user="u%d" % n)
            self.store.claim_job(jid(n), "w%d" % n)
        time.sleep(2.3)
        res = []

        def go():
            from worker.store_pg import PostgresJobStore
            s = PostgresJobStore(WORKER, LIM)
            res.append(s.recover_stale())
            s.close()
        ts = [threading.Thread(target=go) for _ in range(5)]
        [t.start() for t in ts]
        [t.join(30) for t in ts]
        self.assertEqual(sum(r["requeued"] for r in res), 6)
        self.assertEqual(self.store.counts()["queued"], 6)


class TestSeparateProcesses(PgCase):
    def test_six_processes_racing_for_one_job_exactly_one_wins(self):
        self.mk(1)
        start = time.time() + 4
        procs = [spawn("claim_job", jid(1), "w%d" % i, start) for i in range(6)]
        got = [result(p) for p in procs]
        self.assertEqual(sorted(r["status"] for r in got), ["claimed"] + ["in_progress"] * 5)
        self.assertEqual((self.row(jid(1))["attempts"], self.row(jid(1))["state"]), (1, "processing"))

    def test_four_processes_draining_twelve_jobs_never_get_the_same_job(self):
        for n in range(1, 13):
            self.mk(n, user="u%d" % n)
        start = time.time() + 4
        procs = [spawn("claim_many", "p%d" % i, 12, start) for i in range(4)]
        claimed = [j for p in procs for j in result(p)["claimed"]]
        self.assertEqual(sorted(claimed), sorted(jid(n) for n in range(1, 13)))                          # all twelve, each exactly once
        self.assertEqual(len(claimed), len(set(claimed)))
        self.assertEqual(self.adm.execute("SELECT count(*) AS c FROM public.jobs WHERE attempts = 1 AND state = 'processing'").fetchone()["c"], 12)

    def wait_processing(self, job, worker, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            r = self.row(job)
            if r and r["state"] == "processing" and r["worker_id"] == worker:
                return r
            time.sleep(0.1)
        self.fail("the worker never claimed the job")

    def test_a_worker_process_dies_and_another_process_recovers_and_finishes_the_job(self):
        self.mk(1)
        dead = spawn("claim_hang", "wDead", jid(1))
        self.addCleanup(lambda: (dead.kill(), dead.communicate()))
        self.wait_processing(jid(1), "wDead")
        dead.kill()                                                                                      # the worker process is gone: no heartbeat, no completion
        dead.communicate()
        early = result(spawn("recover_finish", "wLive", jid(1)))                                         # lease still valid (< 2 s since the claim, give or take)
        if early["claim"] != "claimed":                                                                  # normally: nothing recoverable yet, the job still belongs to the dead worker
            self.assertEqual((early["recovered"], early["claim"]), ({"requeued": 0, "failed": 0}, "in_progress"))
            time.sleep(2.5)
            late = result(spawn("recover_finish", "wLive", jid(1)))
        else:                                                                                            # process start-up was slow enough for the lease to lapse: still correct
            late = early
        self.assertEqual((late["claim"], late["completed"], late["state"], late["attempts"], late["worker"]), ("claimed", True, "completed", 2, "wLive"))
        self.assertEqual(self.row(jid(1))["output_key"], "outputs/%s.mp4" % jid(1))

    def test_retry_limit_across_two_dead_workers_ends_in_worker_lost(self):
        self.mk(1)
        for attempt, name in ((1, "wDead1"), (2, "wDead2")):
            p = spawn("claim_hang", name, jid(1))
            self.wait_processing(jid(1), name)
            p.kill()
            p.communicate()
            self.assertEqual(self.row(jid(1))["attempts"], attempt)
            time.sleep(2.5)
            rec = self.store.recover_stale()
            self.assertEqual(rec, {"requeued": 1, "failed": 0} if attempt == 1 else {"requeued": 0, "failed": 1})
        r = self.row(jid(1))
        self.assertEqual((r["state"], r["error_code"], r["attempts"]), ("failed", "WORKER_LOST", 2))
        self.assertEqual(self.store.claim_job(jid(1), "wThird")[0], "failed")                            # no third worker may run it

    def make_job_with_photo(self, store=None, n=1, user="u1"):
        storage = LocalStorage(os.path.join(self.tmp, "storage"))
        svc = JobService(store or self.store, storage, make_registry(self.tmp), LIM)
        return storage, svc.submit(user, "t_occ", make_jpeg(800, 1000, seed=n), True).job_id

    def test_two_worker_processes_get_the_same_event_and_only_one_renders(self):
        storage, job = self.make_job_with_photo()
        log = os.path.join(self.tmp, "renders.log")
        start = time.time() + 4
        ev = json.dumps({"id": "x", "input": {"job_id": job}})
        procs = [spawn("handle", ev, os.path.join(self.tmp, "storage"), os.path.join(self.tmp, "r%d" % i), log, 2.0, 0, start) for i in range(2)]
        got = [result(p) for p in procs]
        self.assertEqual(sorted(r["state"] for r in got), ["completed", "processing"])
        loser = [r for r in got if r["state"] == "processing"][0]
        self.assertEqual((loser["retry"], loser["duplicate"]), (True, True))
        with open(log) as fh:
            self.assertEqual(len(fh.read().splitlines()), 1)                                             # exactly ONE render for two deliveries
        later = result(spawn("handle", ev, os.path.join(self.tmp, "storage"), os.path.join(self.tmp, "r3"), log, 0, 0, 0))
        self.assertEqual((later["state"], later["duplicate"]), ("completed", True))
        with open(log) as fh:
            self.assertEqual(len(fh.read().splitlines()), 1)
        r = self.row(job)
        self.assertEqual((r["state"], r["attempts"]), ("completed", 1))
        self.assertEqual(storage.list_keys("uploads"), [])                                               # photo deleted after the job
        self.assertEqual([k for k, _ in storage.list_keys("outputs")], ["outputs/%s.mp4" % job])

    def test_a_render_process_is_killed_mid_job_and_the_resent_event_finishes_it_on_another_process(self):
        """The event is re-sent BY THE TEST: the dispatcher that would do this in production does not exist yet."""
        storage, job = self.make_job_with_photo()
        log = os.path.join(self.tmp, "renders.log")
        ev = json.dumps({"id": "x", "input": {"job_id": job}})
        sdir = os.path.join(self.tmp, "storage")
        dead = spawn("handle", ev, sdir, os.path.join(self.tmp, "rA"), log, 0, 1, 0)                     # hang=1: the fake render never finishes
        self.addCleanup(lambda: (dead.kill(), dead.communicate()))
        end = time.time() + 40
        while time.time() < end and not (self.row(job)["state"] == "processing" and os.path.exists(log)):
            time.sleep(0.1)
        self.assertEqual(self.row(job)["state"], "processing")
        dead.kill()
        dead.communicate()
        self.assertEqual(len(storage.list_keys("uploads")), 1)                                           # the photo is still there for the retry
        time.sleep(2.6)                                                                                  # the dead worker's lease lapses
        res = result(spawn("handle", ev, sdir, os.path.join(self.tmp, "rB"), log, 0, 0, 0))
        self.assertEqual((res["state"], res["attempts"]), ("completed", 2))
        r = self.row(job)
        self.assertEqual((r["state"], r["attempts"]), ("completed", 2))
        self.assertEqual(storage.list_keys("uploads"), [])


class TestJanitorAcrossWorkers(PgCase):
    def test_a_janitor_cannot_delete_another_workers_queued_photo(self):
        from worker.store_pg import PostgresJobStore
        storage, job = TestSeparateProcesses.make_job_with_photo(self)                                  # worker A's job: queued, photo in shared storage
        key = "uploads/%s.jpg" % job
        time.sleep(1.4)                                                                                  # older than orphan_upload_age_s (1 s)
        other = PostgresJobStore(WORKER, LIM)                                                            # worker B: its own connection (and, below, its own process)
        self.addCleanup(other.close)
        out = Janitor(other, storage, os.path.join(self.tmp, "wkB"), LIM).run_once()
        self.assertEqual(out["orphans_deleted"], 0)
        self.assertTrue(storage.exists(key))
        res = result(spawn("janitor", os.path.join(self.tmp, "storage")))                               # and from a separate OS process
        self.assertEqual(res["orphans_deleted"], 0)
        self.assertTrue(storage.exists(key))
        self.assertEqual(self.row(job)["state"], "queued")

    def test_controls_a_real_orphan_is_deleted_and_a_finished_jobs_photo_is_deleted(self):
        from worker.store_pg import PostgresJobStore
        storage, job = TestSeparateProcesses.make_job_with_photo(self, n=1)
        orphan = "uploads/%s.jpg" % jid(777)
        storage.put_bytes(orphan, make_jpeg(800, 1000, seed=99))                                         # no job row references it
        self.store.claim_job(job, "wA")
        self.store.complete(job, "wA", "outputs/%s.mp4" % job)
        time.sleep(1.4)
        other = PostgresJobStore(WORKER, LIM)
        self.addCleanup(other.close)
        out = Janitor(other, storage, os.path.join(self.tmp, "wkB"), LIM).run_once()
        self.assertEqual(out["orphans_deleted"], 1)
        self.assertFalse(storage.exists(orphan))
        self.assertEqual(out["inputs_deleted"], 1)                                                       # terminal job: its photo goes
        self.assertFalse(storage.exists("uploads/%s.jpg" % job))
        self.assertEqual(self.row(job)["input_deleted"], 1)

    def test_why_a_per_worker_database_is_not_enough_the_same_janitor_with_its_own_sqlite_deletes_the_photo(self):
        storage, job = TestSeparateProcesses.make_job_with_photo(self)
        key = "uploads/%s.jpg" % job
        time.sleep(1.4)
        private = JobStore(":memory:", LIM)                                                              # what every worker had before: an empty private database
        self.addCleanup(private.close)
        out = Janitor(private, storage, os.path.join(self.tmp, "wkC"), LIM).run_once()
        self.assertEqual(out["orphans_deleted"], 1)                                                      # the other worker's queued photo is gone: the hazard being fixed
        self.assertFalse(storage.exists(key))

    def test_expired_queued_job_is_failed_and_its_photo_deleted_by_any_worker(self):
        from worker.config import Limits
        from worker.store_pg import PostgresJobStore
        lim = Limits(job_timeout_s=1, lease_s=2, heartbeat_s=0.5, max_attempts=2, orphan_upload_age_s=3600, max_job_age_s=1)
        short = PostgresJobStore(WORKER, lim)
        self.addCleanup(short.close)
        storage, job = TestSeparateProcesses.make_job_with_photo(self)
        time.sleep(1.4)
        out = Janitor(short, storage, os.path.join(self.tmp, "wkD"), lim).run_once()
        self.assertEqual((out["expired"], out["inputs_deleted"]), (1, 1))
        self.assertEqual((self.row(job)["state"], self.row(job)["error_code"]), ("failed", "EXPIRED"))
        self.assertFalse(storage.exists("uploads/%s.jpg" % job))


class TestConnectionHandling(PgCase):
    def test_a_dropped_connection_is_reopened_transparently(self):
        self.mk(1)
        pid = self.store._conn.info.backend_pid
        self.adm.execute("SELECT pg_terminate_backend(%s)", (pid,))
        self.assertEqual(self.store.get(jid(1))["state"], "queued")                                     # reconnected and retried once
        self.assertNotEqual(self.store._conn.info.backend_pid, pid)
        self.assertTrue(self.store.ping())

    def test_failures_are_generic_and_never_contain_the_connection_string(self):
        from worker.store_api import JobStoreError
        from worker.store_pg import PostgresJobStore
        host = WORKER.split("@", 1)[1]
        user_pw = WORKER.split("//", 1)[1].split("@", 1)[0]
        pw = user_pw.split(":", 1)[1]
        for dsn in ("postgresql://mytrend_worker:definitely-wrong-pw-123@" + host, "postgresql://nobody:secret-pw-456@127.0.0.1:1/none"):
            with self.subTest(dsn=dsn[:30]), self.assertRaises(JobStoreError) as cm:
                PostgresJobStore(dsn, LIM, connect_timeout_s=2)
            text = str(cm.exception) + repr(cm.exception)
            for secret in ("definitely-wrong-pw-123", "secret-pw-456", pw, "127.0.0.1", "nobody"):
                self.assertNotIn(secret, text)
        self.assertNotIn(pw, repr(self.store))
        with self.assertRaises(ValueError) as cm:
            PostgresJobStore("mysql://x:y@z/w", LIM)
        self.assertNotIn("mysql", str(cm.exception))

    def test_a_database_error_becomes_a_generic_store_error(self):
        from worker.store_api import JobStoreError
        with self.assertRaises(JobStoreError) as cm:
            self.store._run(lambda c: c.execute("SELECT * FROM public.no_such_table"))
        self.assertNotIn("no_such_table", str(cm.exception))

    def test_ping_is_false_when_the_database_is_unreachable_and_never_raises(self):
        from worker.store_pg import PostgresJobStore
        s = PostgresJobStore(WORKER, LIM)
        s._dsn = "postgresql://x:y@127.0.0.1:1/z"                                                       # simulate an outage after start-up
        s._drop()
        self.assertFalse(s.ping())
        s.close()

    def test_health_reports_the_postgres_store(self):
        rt, _storage, _reg = build_runtime(self.store, os.path.join(self.tmp, "storage"), self.tmp)
        h = rt.health()
        self.assertEqual((h["ok"], h["job_store"]), (True, {"backend": "postgres", "ok": True}))
        self.store._dsn = "postgresql://x:y@127.0.0.1:1/z"
        self.store._drop()
        h2 = rt.health()
        self.assertEqual((h2["ok"], h2["job_store"]), (False, {"backend": "postgres", "ok": False}))
        self.assertNotIn("127.0.0.1", json.dumps(h2))

    def test_build_components_selects_postgres_from_the_environment(self):
        from worker.serverless import build_components, config_from_env
        from worker.store_pg import PostgresJobStore
        env = {"STORE_BACKEND": "postgres", "DATABASE_URL": WORKER, "LOCAL_STORAGE_DIR": os.path.join(self.tmp, "s"), "WORK_DIR": os.path.join(self.tmp, "w"),
               "COST_LOG": os.path.join(self.tmp, "c.jsonl"), "TEMPLATES_JSON": os.path.join(self.tmp, "t.json"), "TEMPLATES_ROOT": os.path.join(self.tmp, "templates")}
        make_registry(self.tmp)
        with open(env["TEMPLATES_JSON"], "w") as fh:
            json.dump({"templates": []}, fh)
        from worker.fakes import FakeChecker, FakeDecoder, FakeFinalizer, FakeModelPreflight, FakeRunner
        comp = build_components(config_from_env(env), env, runner=FakeRunner("ok"), checker=FakeChecker(True), finalizer=FakeFinalizer(), decoder=FakeDecoder(),
                                models=FakeModelPreflight())
        self.addCleanup(comp.store.close)
        self.assertIsInstance(comp.store, PostgresJobStore)
        self.assertEqual(comp.store.backend, "postgres")


if __name__ == "__main__":
    unittest.main()
