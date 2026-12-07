"""Event re-dispatch against a THROWAWAY PostgreSQL 16 container (scripts/run_pg_tests.py): the dispatch functions of infra/sql/003_dispatch.sql, the dispatcher role's
privileges, concurrent sweeps from separate OS processes, and the whole recovery loop (dispatcher -> fake platform -> real worker processes) without any manual re-send.
Skipped when the DSNs are not set. The platform is a FAKE (processes started by the test); RunPod is never contacted."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from worker.dispatch import DispatchLimits, Dispatcher, PostgresDispatchStore, SendResult, Transport
from worker.errors import Code
from worker.janitor import Janitor
from worker.service import JobService
from worker.storage import LocalStorage
from worker.tests.helpers import make_jpeg
from worker.tests.pg_common import LIM, jid, make_registry

ADMIN = os.environ.get("MYTREND_TEST_PG_ADMIN_DSN")
WORKER = os.environ.get("MYTREND_TEST_PG_WORKER_DSN")
DISPATCH = os.environ.get("MYTREND_TEST_PG_DISPATCH_DSN")
HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pg_proc_helper.py")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
OFF = "set the MYTREND_TEST_PG_*_DSN variables (scripts/run_pg_tests.py does it)"
LIMS = DispatchLimits(base_delay_s=1.0, max_dispatches=3, per_sweep=5, max_attempts=2, max_job_age_s=3600.0)


def admin():
    import psycopg
    from psycopg.rows import dict_row
    return psycopg.connect(ADMIN, autocommit=True, row_factory=dict_row)


def spawn(*args):
    env = dict(os.environ, PYTHONPATH=REPO)
    return subprocess.Popen([sys.executable, "-W", "ignore", HELPER] + [str(a) for a in args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)


def result(p, timeout=90):
    out, err = p.communicate(timeout=timeout)
    lines = [l for l in out.splitlines() if l.startswith("RESULT ")]
    if not lines:
        raise AssertionError("helper gave no result; stderr: " + err[-400:])
    return json.loads(lines[-1][7:])


@unittest.skipUnless(ADMIN and WORKER and DISPATCH, OFF)
class DbCase(unittest.TestCase):
    def setUp(self):
        from worker.store_pg import PostgresJobStore
        self.adm = admin()
        self.addCleanup(self.adm.close)
        self.adm.execute("TRUNCATE public.jobs")
        self.store = PostgresJobStore(WORKER, LIM)
        self.addCleanup(self.store.close)
        self.ds = PostgresDispatchStore(DISPATCH)
        self.addCleanup(self.ds.close)
        self.tmp = tempfile.mkdtemp(prefix="wk_dp_")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def row(self, job):
        return self.adm.execute("SELECT * FROM public.jobs WHERE id = %s", (job,)).fetchone()

    def mk(self, n, user=None):
        return self.store.create(jid(n), user or "u%d" % n, "t_occ", "idem-%d" % n, "uploads/%s.jpg" % jid(n))

    def sweep_ids(self, lim=LIMS):
        return [j for j, _n in self.ds.sweep(lim)]

    def with_photo(self, n=1):
        storage = LocalStorage(os.path.join(self.tmp, "storage"))
        svc = JobService(self.store, storage, make_registry(self.tmp), LIM)
        return storage, svc.submit("u%d" % n, "t_occ", make_jpeg(800, 1000, seed=n), True).job_id


class TestMigrationAndRoles(DbCase):
    def test_migration_003_applies_again_without_error_and_is_recorded(self):
        with open(os.path.join(REPO, "infra", "sql", "003_dispatch.sql"), encoding="utf-8") as fh:
            sql = fh.read()
        self.mk(1)
        self.adm.execute(sql)
        self.assertEqual(self.row(jid(1))["dispatch_count"], 0)
        self.assertEqual([r["version"] for r in self.adm.execute("SELECT version FROM public.mytrend_schema_version ORDER BY version").fetchall()], [1, 2, 4, 5, 8, 9, 10, 11, 12, 13])   # 13 = migration 015 (photo consent); 4 = migration 006 (duo), 5 = migration 007 (HTTP API role), 8..12 = migrations 010..014 (GPU ledger, demand, claim gate, durable pause, ready gate): all applied by the test runner too

    def test_functions_are_security_definer_with_a_fixed_search_path(self):
        rows = self.adm.execute("SELECT proname, prosecdef, proconfig FROM pg_proc WHERE proname LIKE 'mytrend_dispatch_%'").fetchall()
        self.assertEqual(sorted(r["proname"] for r in rows), ["mytrend_dispatch_maintenance", "mytrend_dispatch_record", "mytrend_dispatch_release", "mytrend_dispatch_stats",
                                                             "mytrend_dispatch_sweep"])
        for r in rows:
            self.assertTrue(r["prosecdef"], r["proname"])
            self.assertTrue(any("search_path=public, pg_temp" in c for c in (r["proconfig"] or [])), r["proname"])

    def test_a_burst_of_connections_beyond_the_role_limit_fails_generically(self):
        from worker.store_api import JobStoreError
        held = []
        try:
            for _ in range(4):                                                                            # self.ds is the first of the 5 the role may hold
                held.append(PostgresDispatchStore(DISPATCH))
            with self.assertRaises(JobStoreError) as cm:
                PostgresDispatchStore(DISPATCH, connect_timeout_s=3)
            self.assertNotIn("mytrend_dispatcher", str(cm.exception))
        finally:
            for h in held:
                h.close()

    def test_the_dispatcher_role_can_only_run_its_functions_and_never_touch_the_table(self):
        import psycopg
        c = psycopg.connect(DISPATCH, autocommit=True)
        self.addCleanup(c.close)
        self.mk(1)
        self.assertEqual(c.execute("SELECT count(*) FROM public.mytrend_dispatch_sweep(5, 1.0, 3)").fetchone()[0], 1)          # the allowed path works
        for stmt in ("SELECT * FROM public.jobs", "UPDATE public.jobs SET progress = 5", "DELETE FROM public.jobs", "INSERT INTO public.jobs (id) VALUES ('x')", "TRUNCATE public.jobs",
                     "DROP TABLE public.jobs", "SELECT * FROM public.mytrend_schema_version", "SELECT public.mytrend_recover_stale(2)", "SELECT public.mytrend_expire_old(1)",
                     "SELECT public.mytrend_now()", "CREATE TABLE public.evil (x int)", "SELECT rolpassword FROM pg_authid"):
            with self.subTest(stmt=stmt), self.assertRaises(psycopg.Error):
                c.execute(stmt)
        role = self.adm.execute("SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb, rolconnlimit FROM pg_roles WHERE rolname = 'mytrend_dispatcher'").fetchone()
        self.assertEqual((role["rolsuper"], role["rolbypassrls"], role["rolcreaterole"], role["rolcreatedb"], role["rolconnlimit"]), (False, False, False, False, 5))

    def test_the_worker_role_cannot_call_the_dispatch_functions(self):
        import psycopg
        c = psycopg.connect(WORKER, autocommit=True)
        self.addCleanup(c.close)
        for stmt in ("SELECT * FROM public.mytrend_dispatch_sweep(5, 1.0, 3)", "SELECT * FROM public.mytrend_dispatch_maintenance(2, 3600, 1.0, 3)",
                     "SELECT public.mytrend_dispatch_release('x')", "SELECT public.mytrend_dispatch_record('x', 'y')", "SELECT * FROM public.mytrend_dispatch_stats()"):
            with self.subTest(stmt=stmt), self.assertRaises(psycopg.errors.InsufficientPrivilege):
                c.execute(stmt)

    def test_an_unrelated_role_cannot_call_them_either(self):
        import psycopg
        self.adm.execute("DROP ROLE IF EXISTS mytrend_probe_x")
        self.adm.execute("CREATE ROLE mytrend_probe_x LOGIN PASSWORD 'probe-pw'")
        self.addCleanup(lambda: self.adm.execute("DROP ROLE IF EXISTS mytrend_probe_x"))
        c = psycopg.connect("postgresql://mytrend_probe_x:probe-pw@" + ADMIN.split("@", 1)[1], autocommit=True)
        self.addCleanup(c.close)
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            c.execute("SELECT * FROM public.mytrend_dispatch_sweep(5, 1.0, 3)")

    def test_the_error_code_in_sql_matches_the_python_enum(self):
        self.mk(1)
        self.adm.execute("UPDATE public.jobs SET dispatch_count = 3 WHERE id = %s", (jid(1),))
        self.ds.maintenance(LIMS)
        self.assertEqual(self.row(jid(1))["error_code"], Code.DISPATCH_FAILED.value)


class TestPickAndBackoff(DbCase):
    def test_a_new_job_is_due_at_once_then_backs_off_1_2_s_and_stops_at_the_lifetime_cap(self):
        self.mk(1)
        self.assertEqual(self.ds.sweep(LIMS), [(jid(1), 1)])
        self.assertEqual(self.ds.sweep(LIMS), [])                                                        # just sent: not due again
        r = self.row(jid(1))
        self.assertEqual((r["dispatch_count"], r["state"]), (1, "queued"))
        self.assertIsNotNone(r["dispatched_at"])
        time.sleep(1.2)                                                                                  # backoff after the 1st dispatch: 1 s
        self.assertEqual(self.ds.sweep(LIMS), [(jid(1), 2)])
        time.sleep(1.2)
        self.assertEqual(self.ds.sweep(LIMS), [])                                                        # backoff after the 2nd: 2 s, not elapsed yet
        time.sleep(1.0)
        self.assertEqual(self.ds.sweep(LIMS), [(jid(1), 3)])
        time.sleep(4.5)
        self.assertEqual(self.ds.sweep(LIMS), [])                                                        # cap of 3 reached: nothing more is ever sent

    def test_a_job_that_used_every_dispatch_is_failed_after_the_last_backoff_and_its_photo_is_deleted(self):
        storage, job = self.with_photo()
        for _ in range(3):
            self.assertEqual(self.sweep_ids(), [job])
            time.sleep(2.2 if _ == 1 else 1.2)
        m = self.ds.maintenance(LIMS)                                                                    # last backoff (4 s after the 3rd) has not elapsed yet
        self.assertEqual(m["exhausted"], 0)
        self.assertEqual(self.row(job)["state"], "queued")
        time.sleep(3.0)
        m = self.ds.maintenance(LIMS)
        self.assertEqual(m["exhausted"], 1)
        r = self.row(job)
        self.assertEqual((r["state"], r["error_code"], r["dispatch_count"]), ("failed", "DISPATCH_FAILED", 3))
        self.assertIsNotNone(r["finished_at"])
        self.assertEqual(self.ds.maintenance(LIMS)["exhausted"], 0)                                      # idempotent
        out = Janitor(self.store, storage, os.path.join(self.tmp, "wk"), LIM).run_once()
        self.assertEqual(out["inputs_deleted"], 1)
        self.assertFalse(storage.exists("uploads/%s.jpg" % job))

    def test_only_queued_jobs_are_ever_picked(self):
        for n in (1, 2, 3, 4):
            self.mk(n)
        self.store.claim_job(jid(2), "wA")                                                               # processing
        self.store.claim_job(jid(3), "wB")
        self.store.complete(jid(3), "wB", "outputs/x.mp4")                                               # completed
        self.store.claim_job(jid(4), "wC")
        self.store.fail(jid(4), "wC", Code.NO_FACE, "x", False)                                          # failed
        self.assertEqual(self.sweep_ids(), [jid(1)])
        time.sleep(3.5)
        self.assertEqual(self.sweep_ids(), [jid(1)])                                                     # still only the queued one, never the others

    def test_a_requeued_job_is_due_at_once_but_keeps_its_count(self):
        self.mk(1)
        self.assertEqual(self.sweep_ids(), [jid(1)])
        self.store.claim_job(jid(1), "wA")
        self.assertEqual(self.sweep_ids(), [])                                                           # claimed: nothing to send
        self.assertEqual(self.store.fail(jid(1), "wA", Code.RUNNER_FAILED, "x", True), "queued")        # retry scheduled by the worker
        r = self.row(jid(1))
        self.assertEqual((r["state"], r["dispatched_at"], r["dispatch_request_id"], r["dispatch_count"]), ("queued", None, None, 1))
        self.assertEqual(self.ds.sweep(LIMS), [(jid(1), 2)])                                             # due immediately (no backoff wait), count continues

    def test_a_dead_workers_job_is_recovered_by_the_maintenance_and_is_due_at_once(self):
        self.mk(1)
        self.sweep_ids()
        self.store.claim_job(jid(1), "wA")
        time.sleep(2.3)                                                                                  # the 2 s lease lapses: the worker is gone
        m = self.ds.maintenance(LIMS)
        self.assertEqual((m["requeued"], m["failed"]), (1, 0))
        self.assertEqual(self.row(jid(1))["error_code"], Code.WORKER_LOST.value)
        self.assertEqual(self.ds.sweep(LIMS), [(jid(1), 2)])

    def test_a_dead_worker_with_no_attempts_left_fails_and_is_never_dispatched_again(self):
        self.mk(1)
        self.sweep_ids()
        self.store.claim_job(jid(1), "wA")
        self.adm.execute("UPDATE public.jobs SET attempts = 2, lease_until = 0 WHERE id = %s", (jid(1),))
        m = self.ds.maintenance(LIMS)
        self.assertEqual((m["requeued"], m["failed"]), (0, 1))
        self.assertEqual(self.sweep_ids(), [])

    def test_a_requeued_job_with_every_dispatch_used_is_failed_at_once(self):
        self.mk(1)
        self.adm.execute("UPDATE public.jobs SET dispatch_count = 3, dispatched_at = NULL WHERE id = %s", (jid(1),))                # e.g. 3 events, claimed, died, requeued
        self.assertEqual(self.ds.maintenance(LIMS)["exhausted"], 1)
        self.assertEqual(self.row(jid(1))["error_code"], "DISPATCH_FAILED")

    def test_over_age_jobs_are_expired(self):
        self.mk(1)
        self.adm.execute("UPDATE public.jobs SET created_at = 0 WHERE id = %s", (jid(1),))
        self.assertEqual(self.ds.maintenance(LIMS)["expired"], 1)
        self.assertEqual(self.row(jid(1))["error_code"], Code.EXPIRED.value)

    def test_per_sweep_limit_and_oldest_first(self):
        for n in range(1, 9):
            self.mk(n)
            time.sleep(0.02)
        first = self.sweep_ids()
        self.assertEqual(first, [jid(n) for n in range(1, 6)])                                           # the five oldest (limit 5), returned in id order
        self.assertEqual(self.sweep_ids(), [jid(6), jid(7), jid(8)])                                     # the rest; the first five are still backing off

    def test_record_and_release(self):
        self.mk(1)
        self.sweep_ids()
        self.assertTrue(self.ds.record(jid(1), "req-abc"))
        self.assertEqual(self.row(jid(1))["dispatch_request_id"], "req-abc")
        self.assertTrue(self.ds.release(jid(1)))
        r = self.row(jid(1))
        self.assertEqual((r["dispatch_count"], r["dispatched_at"]), (0, None))
        self.assertFalse(self.ds.release(jid(1)))                                                        # nothing left to give back; never negative
        self.assertEqual(self.row(jid(1))["dispatch_count"], 0)
        self.assertEqual(self.sweep_ids(), [jid(1)])                                                     # given back = due again at once
        self.store.claim_job(jid(1), "wA")
        self.assertFalse(self.ds.record(jid(1), "late"))                                                 # only while queued
        self.assertFalse(self.ds.release(jid(1)))
        self.assertFalse(self.ds.record(jid(99), "x"))

    def test_stats(self):
        self.mk(1)
        self.mk(2)
        self.store.claim_job(jid(2), "wA")
        time.sleep(0.3)
        s = self.ds.stats()
        self.assertEqual((s["queued"], s["processing"], s["dispatch_failed"]), (1, 1, 0))
        self.assertGreater(s["oldest_queued_age_s"], 0.2)
        self.adm.execute("TRUNCATE public.jobs")
        s = self.ds.stats()
        self.assertEqual((s["queued"], s["oldest_queued_age_s"]), (0, None))


class TestConcurrentSweeps(DbCase):
    def test_three_processes_sweeping_at_once_never_pick_the_same_job(self):
        for n in range(1, 21):
            self.mk(n)
        start = time.time() + 4
        procs = [spawn("dispatch_sweep", 1.0, 3, 8, start) for _ in range(3)]                           # the dispatcher role allows 5 connections: 3 processes + this test
        picked = [j for p in procs for j in result(p)["picked"]]
        self.assertEqual(len(picked), len(set(picked)))                                                  # nobody was picked twice
        self.assertEqual(len(picked), 20)                                                                # three sweeps x up to 8 = 24 >= 20: every job was picked exactly once
        self.assertEqual(self.adm.execute("SELECT count(*) AS c FROM public.jobs WHERE dispatch_count = 1").fetchone()["c"], 20)

    def test_two_sweeps_in_the_same_instant_split_the_work(self):
        for n in range(1, 5):
            self.mk(n)
        start = time.time() + 4
        a, b = spawn("dispatch_sweep", 1.0, 3, 2, start), spawn("dispatch_sweep", 1.0, 3, 2, start)
        got = result(a)["picked"] + result(b)["picked"]
        self.assertEqual(sorted(got), sorted(jid(n) for n in range(1, 5)))


class ProcTransport(Transport):
    """The FAKE platform: delivering an event = starting a real worker process that handles it. drop = how many first events the platform silently loses."""
    def __init__(self, test, drop=0, hang_first=False):
        self.test, self.drop, self.hang_first, self.sends, self.procs = test, drop, hang_first, 0, []
        self.log = os.path.join(test.tmp, "renders.log")

    def send(self, job_id):
        self.sends += 1
        if self.sends <= self.drop:
            return SendResult("ok", request_id="lost-%d" % self.sends)                                  # accepted, never delivered
        hang = "1" if (self.hang_first and self.sends == 1) else "0"
        ev = json.dumps({"id": "x", "input": {"job_id": job_id}})
        p = spawn("handle", ev, os.path.join(self.test.tmp, "storage"), os.path.join(self.test.tmp, "run%d" % self.sends), self.log, 0, hang, 0)
        self.procs.append(p)
        return SendResult("ok", request_id="req-%d" % self.sends)

    def renders(self):
        return len(open(self.log).read().splitlines()) if os.path.exists(self.log) else 0


class TestRecoveryLoop(DbCase):
    def test_a_lost_first_event_is_sent_again_and_the_job_completes(self):
        storage, job = self.with_photo()
        tr = ProcTransport(self, drop=1)
        d = Dispatcher(self.ds, tr, LIMS)
        self.assertEqual(d.sweep().sent, [job])                                                          # the platform loses this event
        self.assertEqual((self.row(job)["state"], tr.procs), ("queued", []))
        self.assertEqual(d.sweep().sent, [])                                                             # not due yet
        time.sleep(1.2)
        self.assertEqual(d.sweep().sent, [job])                                                          # re-sent automatically
        res = result(tr.procs[0])
        self.assertEqual((res["state"], res["attempts"]), ("completed", 1))
        r = self.row(job)
        self.assertEqual((r["state"], r["dispatch_count"], r["dispatch_request_id"]), ("completed", 2, "req-2"))
        self.assertEqual(storage.list_keys("uploads"), [])

    def test_a_worker_dies_mid_job_and_the_dispatcher_alone_finishes_it_on_another_process(self):
        """No manual re-send: dispatcher sweep 1 delivers to a worker whose render hangs; the worker process is killed; after the lease lapses sweep 2 recovers the job
        (maintenance) and re-sends the event; a second worker process completes it."""
        storage, job = self.with_photo()
        tr = ProcTransport(self, hang_first=True)
        d = Dispatcher(self.ds, tr, LIMS)
        self.assertEqual(d.sweep().sent, [job])
        end = time.time() + 40
        while time.time() < end and not (self.row(job)["state"] == "processing" and tr.renders() == 1):
            time.sleep(0.1)
        self.assertEqual(self.row(job)["state"], "processing")
        tr.procs[0].kill()
        tr.procs[0].communicate()
        self.assertEqual(len(storage.list_keys("uploads")), 1)                                           # the photo is still there for the retry
        time.sleep(2.6)                                                                                  # the dead worker's lease lapses
        rep = d.sweep()
        self.assertEqual((rep.maintenance["requeued"], rep.sent), (1, [job]))
        res = result(tr.procs[1])
        self.assertEqual((res["state"], res["attempts"]), ("completed", 2))
        r = self.row(job)
        self.assertEqual((r["state"], r["attempts"], r["dispatch_count"]), ("completed", 2, 2))
        self.assertEqual(storage.list_keys("uploads"), [])
        self.assertEqual(tr.renders(), 2)                                                                # one render died, one finished: at most one completed render

    def test_if_the_platform_never_delivers_exactly_the_cap_of_events_is_sent_and_the_job_ends_as_dispatch_failed(self):
        storage, job = self.with_photo()
        tr = ProcTransport(self, drop=99)
        d = Dispatcher(self.ds, tr, LIMS)
        for pause in (1.2, 2.2, 4.4):
            d.sweep()
            time.sleep(pause)
        rep = d.sweep()
        self.assertEqual(tr.sends, 3)                                                                    # the cost bound: three events, never more
        self.assertEqual(rep.maintenance["exhausted"], 1)
        r = self.row(job)
        self.assertEqual((r["state"], r["error_code"], r["dispatch_count"]), ("failed", "DISPATCH_FAILED", 3))
        d.sweep()
        self.assertEqual(tr.sends, 3)                                                                    # and it stays that way
        Janitor(self.store, storage, os.path.join(self.tmp, "wk"), LIM).run_once()
        self.assertEqual(storage.list_keys("uploads"), [])

    def test_a_failed_send_does_not_use_up_a_dispatch(self):
        self.mk(1)

        class Flaky(Transport):
            def __init__(self):
                self.n = 0

            def send(self, job_id):
                self.n += 1
                return SendResult("retry", reason="http_503") if self.n <= 2 else SendResult("ok", request_id="req-9")
        tr = Flaky()
        d = Dispatcher(self.ds, tr, DispatchLimits(base_delay_s=1.0, max_dispatches=3, per_sweep=5, breaker_failures=5))
        for _ in range(2):
            rep = d.sweep()
            self.assertEqual((rep.sent, rep.released), ([], [jid(1)]))
            self.assertEqual(self.row(jid(1))["dispatch_count"], 0)                                      # given back each time
        rep = d.sweep()
        self.assertEqual(rep.sent, [jid(1)])
        r = self.row(jid(1))
        self.assertEqual((r["dispatch_count"], r["dispatch_request_id"]), (1, "req-9"))

    def test_a_fatal_answer_leaves_every_picked_job_untouched_and_stops(self):
        for n in (1, 2, 3):
            self.mk(n)

        class Denied(Transport):
            def send(self, job_id):
                return SendResult("fatal", reason="unauthorized")
        d = Dispatcher(self.ds, Denied(), LIMS)
        rep = d.sweep()
        self.assertEqual((rep.fatal, sorted(rep.released)), ("unauthorized", [jid(1), jid(2), jid(3)]))
        self.assertEqual([self.row(jid(n))["dispatch_count"] for n in (1, 2, 3)], [0, 0, 0])             # nothing was spent
        with self.assertRaises(RuntimeError):
            d.sweep()

    def test_two_dispatchers_at_once_never_send_the_same_job_twice_in_a_round(self):
        for n in range(1, 7):
            self.mk(n)
        t1, t2 = ProcTransport(self, drop=99), ProcTransport(self, drop=99)
        d1, d2 = Dispatcher(PostgresDispatchStore(DISPATCH), t1, LIMS), Dispatcher(PostgresDispatchStore(DISPATCH), t2, LIMS)
        self.addCleanup(d1.store.close)
        self.addCleanup(d2.store.close)
        import threading
        res = []
        ts = [threading.Thread(target=lambda d=d: res.append(d.sweep())) for d in (d1, d2)]
        [t.start() for t in ts]
        [t.join(30) for t in ts]
        sent = [j for r in res for j in r.sent]
        self.assertEqual(len(sent), len(set(sent)))
        self.assertEqual(sorted(sent), sorted(jid(n) for n in range(1, 7)))                              # two sweeps of up to 5 over 6 jobs: all six, each exactly once


class TestCliAgainstTheDatabase(DbCase):
    def run_cli(self, *args, env_extra=None):
        env = dict(os.environ, PYTHONPATH=REPO, DISPATCH_DATABASE_URL=DISPATCH, RUNPOD_API_KEY="rpa_cli_test_key_424242", RUNPOD_ENDPOINT_ID="abcd1234efgh",
                   DISPATCH_BASE_DELAY_S="1")
        env.update(env_extra or {})
        return subprocess.run([sys.executable, "-W", "ignore", os.path.join(REPO, "scripts", "dispatcher.py")] + list(args), capture_output=True, text=True, env=env, timeout=120)

    def test_once_sends_to_a_local_server_records_the_request_id_and_prints_counts_only(self):
        from worker.tests.fake_runpod_http import FakeRunPodHttp
        srv = FakeRunPodHttp()
        self.addCleanup(srv.stop)
        self.mk(1)
        self.mk(2)
        p = self.run_cli("--once", "--base-url", srv.base_url)
        self.assertEqual(p.returncode, 0, p.stderr[-300:])
        out = json.loads(p.stdout.strip().splitlines()[-1])
        self.assertEqual((out["sent"], out["released"], out["fatal"]), (2, 0, None))
        self.assertEqual(len(srv.requests), 2)
        self.assertEqual({json.loads(r[3])["input"]["job_id"] for r in srv.requests}, {jid(1), jid(2)})
        self.assertEqual({self.row(jid(n))["dispatch_request_id"] for n in (1, 2)}, {"req-0001", "req-0002"})
        for secret in ("rpa_cli_test_key_424242", jid(1), DISPATCH.split("//", 1)[1].split("@", 1)[0].split(":", 1)[1]):
            self.assertNotIn(secret, p.stdout + p.stderr)

    def test_the_interlock_refuses_runpod_without_the_flag_and_touches_nothing(self):
        self.mk(1)
        p = self.run_cli("--once")                                                                       # the default base URL is RunPod
        self.assertEqual(p.returncode, 2)
        self.assertIn("--allow-network", p.stdout)
        self.assertEqual(self.row(jid(1))["dispatch_count"], 0)

    def test_a_fatal_answer_exits_3_and_spends_nothing(self):
        from worker.tests.fake_runpod_http import FakeRunPodHttp
        srv = FakeRunPodHttp(status=401)
        self.addCleanup(srv.stop)
        self.mk(1)
        p = self.run_cli("--once", "--base-url", srv.base_url)
        self.assertEqual(p.returncode, 3)
        self.assertEqual(json.loads(p.stdout.strip().splitlines()[-1])["fatal"], "unauthorized")
        self.assertEqual(self.row(jid(1))["dispatch_count"], 0)

    def test_a_wrong_database_password_is_a_generic_error_without_secrets(self):
        host = DISPATCH.split("@", 1)[1]
        p = self.run_cli("--once", "--base-url", "http://127.0.0.1:9/v2", env_extra={"DISPATCH_DATABASE_URL": "postgresql://mytrend_dispatcher:wrong-pw-5551@" + host})
        self.assertEqual(p.returncode, 2)
        for secret in ("wrong-pw-5551", "rpa_cli_test_key_424242", "127.0.0.1:%s" % host.split(":")[-1].split("/")[0]):
            self.assertNotIn(secret, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
