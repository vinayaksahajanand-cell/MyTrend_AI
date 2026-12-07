"""SQLite local stack: a crashed worker's stale `processing` job is recovered by the local service's poll loop even when no new job arrives, so the lifecycle manager's idle check
(processing_count) is no longer blocked. Real SQLite JobStore; a tiny fake runtime (no GPU, no network, no RunPod)."""
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import types
import unittest

from worker.config import Limits
from worker.jobs import JobStore
from worker.local_server import LocalWorkerService, processing_count, queued_job_ids

LIM = Limits(max_attempts=2, job_timeout_s=10, lease_s=30, heartbeat_s=5, max_active_per_user=50)


def jid(n): return "%024x" % n


class Fixture(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="stale_"); self.addCleanup(shutil.rmtree, self.dir, True)
        self.db = os.path.join(self.dir, "jobs.sqlite")
        self.store = JobStore(self.db, LIM); self.addCleanup(self.store.close) if hasattr(self.store, "close") else None
        self.handled = []
        self.rt = types.SimpleNamespace(c=types.SimpleNamespace(store=self.store), janitor_every=0.0,
                                        handle=lambda ev: self.handled.append(ev["input"]["job_id"]) or {"ok": True}, request_shutdown=lambda: None)
        self.svc = LocalWorkerService(self.rt, self.db, poll_s=0.05)
        self.svc.recover_every_s = 0.0

    def job(self, n, state="queued", attempts=0, lease_in=None):
        self.store.create(jid(n), "u%d" % n, "t", "k%d" % n, "uploads/%s.png" % jid(n))
        if state == "processing":
            con = sqlite3.connect(self.db)
            con.execute("UPDATE jobs SET state='processing', worker_id='dead', attempts=?, lease_until=? WHERE id=?", (attempts, time.time() + lease_in, jid(n)))
            con.commit(); con.close()
        return jid(n)

    def row(self, j):
        con = sqlite3.connect(self.db); con.row_factory = sqlite3.Row
        try: return dict(con.execute("SELECT state, error_code, attempts FROM jobs WHERE id=?", (j,)).fetchone())
        finally: con.close()

    def wait(self, cond, t=5.0):
        end = time.time() + t
        while time.time() < end:
            if cond(): return True
            time.sleep(0.02)
        return False


class StaleRecovery(Fixture):
    def test_a_crashed_job_with_no_attempts_left_is_failed_worker_lost_and_idle_is_unblocked(self):
        j = self.job(1, "processing", attempts=LIM.max_attempts, lease_in=-600)
        self.assertEqual(processing_count(self.db), 1)                                  # what the lifecycle manager sees today: busy, no new job will come
        self.svc.start(); self.addCleanup(self.svc.stop)                                # the poll loop alone, nothing enqueued
        self.assertTrue(self.wait(lambda: processing_count(self.db) == 0))
        self.assertEqual((self.row(j)["state"], self.row(j)["error_code"]), ("failed", "WORKER_LOST"))
        self.assertEqual(queued_job_ids(self.db), [])                                   # nothing left to wait for: the idle stop may proceed

    def test_a_crashed_job_with_attempts_left_is_requeued_and_then_processed_normally(self):
        j = self.job(2, "processing", attempts=1, lease_in=-600)
        self.svc.start(); self.addCleanup(self.svc.stop)
        self.assertTrue(self.wait(lambda: j in self.handled))                           # requeued (WORKER_LOST kept as the reason), then picked up by the same poll loop
        self.assertEqual(self.svc.rt.c.store.recover_stale(), {"requeued": 0, "failed": 0})

    def test_a_live_lease_is_never_touched(self):
        j = self.job(3, "processing", attempts=1, lease_in=+600)
        self.assertEqual(self.svc.recover_stale(), {"requeued": 0, "failed": 0})
        self.assertEqual(self.row(j)["state"], "processing")
        self.assertEqual(processing_count(self.db), 1)                                  # a really running job still blocks the stop

    def test_a_normal_queued_job_is_still_claimed_and_handled(self):
        j = self.job(4)
        self.svc.start(); self.addCleanup(self.svc.stop)
        self.assertTrue(self.wait(lambda: j in self.handled))

    def test_recovery_is_skipped_while_this_service_is_inside_a_job(self):
        j = self.job(5, "processing", attempts=LIM.max_attempts, lease_in=-600)
        self.svc._busy.set()
        self.assertIsNone(self.svc.recover_stale())
        self.assertEqual(self.row(j)["state"], "processing")
        self.svc._busy.clear()
        self.assertEqual(self.svc.recover_stale()["failed"], 1)

    def test_it_is_throttled(self):
        self.svc.recover_every_s = 3600.0
        self.assertIsNotNone(self.svc.recover_stale())
        j = self.job(6, "processing", attempts=LIM.max_attempts, lease_in=-600)
        self.assertIsNone(self.svc.recover_stale())                                     # inside the window: nothing runs
        self.assertEqual(self.row(j)["state"], "processing")

    def test_two_simultaneous_recoveries_never_run_at_once(self):
        calls, inside, overlap = [], [0], [False]
        real = self.store.recover_stale
        def slow():
            inside[0] += 1; overlap[0] = overlap[0] or inside[0] > 1
            time.sleep(0.2); inside[0] -= 1; calls.append(1); return real()
        self.store.recover_stale = slow
        ts = [threading.Thread(target=self.svc.recover_stale) for _ in range(4)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual((len(calls), overlap[0]), (1, False))

    def test_a_failing_store_never_kills_the_poll_loop(self):
        self.store.recover_stale = lambda: (_ for _ in ()).throw(RuntimeError("db locked"))
        self.assertIsNone(self.svc.recover_stale())
        j = self.job(7)
        self.svc.start(); self.addCleanup(self.svc.stop)
        self.assertTrue(self.wait(lambda: j in self.handled))


if __name__ == "__main__":
    unittest.main()
