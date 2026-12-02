import hashlib
import threading
import unittest

from worker.config import Limits
from worker.errors import Code, JobError
from worker.jobs import JobStore, new_job_id, public_view
from worker.storage import StorageError
from worker.tests.helpers import EnvTestCase, Env, FakeClock, SMALL, make_jpeg, make_png


def mk(store, user="u1", tpl="t", idem=None, n=[0]):
    n[0] += 1
    jid = new_job_id()
    return store.create(jid, user, tpl, idem or hashlib.sha256(str(n[0]).encode()).hexdigest(), "uploads/%s.jpg" % jid)


class TestJobStore(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock(); self.s = JobStore(":memory:", SMALL, self.clock); self.addCleanup(self.s.close)

    def test_create_and_get_for_user_hides_other_users_jobs(self):
        jid, created = mk(self.s, "alice"); self.assertTrue(created)
        self.assertEqual(self.s.get(jid)["state"], "queued")
        self.assertIsNotNone(self.s.get_for_user(jid, "alice")); self.assertIsNone(self.s.get_for_user(jid, "bob")); self.assertIsNone(self.s.get_for_user("nope", "alice"))

    def test_duplicate_idempotency_key_returns_the_original_job(self):
        a, c1 = mk(self.s, idem="k" * 64); b, c2 = mk(self.s, idem="k" * 64)
        self.assertTrue(c1); self.assertFalse(c2); self.assertEqual(a, b); self.assertEqual(self.s.counts()["queued"], 1)

    def test_duplicate_of_a_completed_job_is_also_blocked_but_a_failed_one_can_be_redone(self):
        a, _ = mk(self.s, idem="d" * 64); j = self.s.claim("w1"); self.assertEqual(j["id"], a)
        self.assertTrue(self.s.complete(a, "w1", "outputs/" + "a" * 24 + ".mp4"))
        b, created = mk(self.s, idem="d" * 64); self.assertFalse(created); self.assertEqual(a, b)
        c, _ = mk(self.s, idem="e" * 64); self.s.claim("w1"); self.assertEqual(self.s.fail(c, "w1", Code.NO_FACE, "x", False), "failed")
        d, created = mk(self.s, idem="e" * 64); self.assertTrue(created); self.assertNotEqual(c, d)

    def test_the_database_itself_refuses_a_second_live_job_with_the_same_key(self):
        import sqlite3
        ins = "INSERT INTO jobs (id,user_id,template_id,idem_key,state,created_at,updated_at) VALUES (?,?,?,?,?,1,1)"
        self.s._db.execute(ins, ("a" * 24, "u", "t", "z" * 64, "queued"))
        with self.assertRaises(sqlite3.IntegrityError): self.s._db.execute(ins, ("b" * 24, "u", "t", "z" * 64, "processing"))
        with self.assertRaises(sqlite3.IntegrityError): self.s._db.execute(ins, ("c" * 24, "u", "t", "z" * 64, "completed"))
        self.s._db.execute(ins, ("d" * 24, "u", "t", "z" * 64, "failed"))                       # failed rows do not block a new attempt

    def test_concurrent_identical_submissions_create_exactly_one_job(self):
        results = []; barrier = threading.Barrier(8)
        def go():
            barrier.wait(); results.append(mk(self.s, user="u", idem="c" * 64))
        ts = [threading.Thread(target=go) for _ in range(8)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(sum(1 for _, c in results if c), 1); self.assertEqual(len({i for i, _ in results}), 1); self.assertEqual(self.s.counts()["queued"], 1)

    def test_per_user_active_limit(self):
        mk(self.s, "u"); mk(self.s, "u")
        with self.assertRaises(JobError) as cm: mk(self.s, "u")
        self.assertEqual(cm.exception.code, Code.TOO_MANY_JOBS)
        mk(self.s, "other")                                                  # other users unaffected
        j = self.s.claim("w1"); self.s.complete(j["id"], "w1", "outputs/" + "a" * 24 + ".mp4")
        mk(self.s, "u")                                                      # a finished job frees a slot

    def test_limit_counts_queued_and_processing_but_not_finished(self):
        a, _ = mk(self.s, "u"); mk(self.s, "u"); self.s.claim("w1")
        with self.assertRaises(JobError): mk(self.s, "u")

    def test_claim_is_fifo_and_one_active_job_per_worker(self):
        a, _ = mk(self.s, "u1"); self.clock.advance(1); b, _ = mk(self.s, "u2")
        j1 = self.s.claim("w1"); self.assertEqual(j1["id"], a); self.assertEqual(j1["attempts"], 1); self.assertEqual(j1["state"], "processing")
        self.assertIsNone(self.s.claim("w1"))                               # w1 already holds a live lease
        self.assertEqual(self.s.claim("w2")["id"], b); self.assertIsNone(self.s.claim("w3"))

    def test_a_worker_can_claim_again_after_its_lease_expired(self):
        mk(self.s, "u1"); mk(self.s, "u2"); self.s.claim("w1"); self.assertIsNone(self.s.claim("w1"))
        self.clock.advance(SMALL.lease_s + 1); self.assertIsNotNone(self.s.claim("w1"))

    def test_fencing_blocks_a_worker_that_lost_the_job(self):
        a, _ = mk(self.s); self.s.claim("w1")
        self.clock.advance(SMALL.lease_s + 1); self.assertEqual(self.s.recover_stale(), {"requeued": 1, "failed": 0})
        self.assertEqual(self.s.claim("w2")["id"], a)                          # w2 owns it now
        k = "outputs/" + "a" * 24 + ".mp4"
        self.assertFalse(self.s.complete(a, "w1", k)); self.assertFalse(self.s.heartbeat(a, "w1")); self.assertFalse(self.s.set_progress(a, "w1", 50))
        self.assertIsNone(self.s.fail(a, "w1", Code.RUNNER_FAILED, "x", True)); self.assertEqual(self.s.get(a)["state"], "processing")
        self.assertTrue(self.s.complete(a, "w2", k)); self.assertEqual(self.s.get(a)["output_key"], k)

    def test_completed_jobs_cannot_be_changed_again(self):
        a, _ = mk(self.s); self.s.claim("w1"); self.assertTrue(self.s.complete(a, "w1", "outputs/" + "a" * 24 + ".mp4"))
        self.assertFalse(self.s.complete(a, "w1", "outputs/" + "b" * 24 + ".mp4")); self.assertIsNone(self.s.fail(a, "w1", Code.INTERNAL, "x", False))
        self.assertEqual(self.s.get(a)["state"], "completed")

    def test_heartbeat_extends_the_lease(self):
        a, _ = mk(self.s); self.s.claim("w1"); before = self.s.get(a)["lease_until"]
        self.clock.advance(5); self.assertTrue(self.s.heartbeat(a, "w1")); self.assertEqual(self.s.get(a)["lease_until"], before + 5)

    def test_retry_then_final_failure_at_the_attempt_cap(self):
        a, _ = mk(self.s); self.s.claim("w1")
        self.assertEqual(self.s.fail(a, "w1", Code.RUNNER_FAILED, "boom", True), "queued")
        row = self.s.get(a); self.assertEqual((row["state"], row["attempts"], row["worker_id"], row["progress"]), ("queued", 1, None, 0))
        self.assertEqual(self.s.claim("w1")["attempts"], 2)
        self.assertEqual(self.s.fail(a, "w1", Code.RUNNER_FAILED, "boom", True), "failed")          # retryable, but no attempts left
        self.assertEqual(self.s.get(a)["state"], "failed")

    def test_non_retryable_failure_is_immediate(self):
        a, _ = mk(self.s); self.s.claim("w1"); self.assertEqual(self.s.fail(a, "w1", Code.NO_FACE, "x", False), "failed")

    def test_recover_stale_requeues_with_attempts_left_and_fails_at_the_cap(self):
        a, _ = mk(self.s); self.s.claim("w1")
        self.clock.advance(SMALL.lease_s - 1); self.assertEqual(self.s.recover_stale(), {"requeued": 0, "failed": 0})   # lease still valid
        self.clock.advance(2); self.assertEqual(self.s.recover_stale(), {"requeued": 1, "failed": 0})
        self.s.claim("w2"); self.clock.advance(SMALL.lease_s + 1)
        self.assertEqual(self.s.recover_stale(), {"requeued": 0, "failed": 1})
        row = self.s.get(a); self.assertEqual((row["state"], row["error_code"]), ("failed", "WORKER_LOST"))

    def test_recover_is_idempotent(self):
        mk(self.s); self.s.claim("w1"); self.clock.advance(SMALL.lease_s + 1)
        self.s.recover_stale(); self.assertEqual(self.s.recover_stale(), {"requeued": 0, "failed": 0})

    def test_expire_old_fails_unfinished_jobs_only(self):
        a, _ = mk(self.s); self.clock.advance(SMALL.max_job_age_s - 1); b, _ = mk(self.s, "u2")
        self.assertEqual(self.s.expire_old(), 0); self.clock.advance(2)
        self.assertEqual(self.s.expire_old(), 1)
        self.assertEqual(self.s.get(a)["error_code"], "EXPIRED"); self.assertEqual(self.s.get(b)["state"], "queued")

    def test_progress_is_monotonic_and_clamped(self):
        a, _ = mk(self.s); self.s.claim("w1"); self.s.set_progress(a, "w1", 40); self.s.set_progress(a, "w1", 20); self.assertEqual(self.s.get(a)["progress"], 40)
        self.s.set_progress(a, "w1", 500); self.assertEqual(self.s.get(a)["progress"], 100)

    def test_complete_clears_the_last_error(self):
        a, _ = mk(self.s); self.s.claim("w1"); self.s.fail(a, "w1", Code.RUNNER_FAILED, "x", True); self.s.claim("w1")
        self.s.complete(a, "w1", "outputs/" + "a" * 24 + ".mp4"); r = self.s.get(a); self.assertIsNone(r["error_code"]); self.assertIsNone(r["internal_detail"])

    def test_job_ids_are_unguessable_hex(self):
        ids = {new_job_id() for _ in range(200)}; self.assertEqual(len(ids), 200); self.assertTrue(all(len(i) == 24 and int(i, 16) >= 0 for i in ids))


class TestSeparateConnections(unittest.TestCase):
    def test_workers_with_their_own_database_connections_never_claim_a_job_twice(self):
        import os, shutil, tempfile
        d = tempfile.mkdtemp(prefix="wk_db_"); self.addCleanup(shutil.rmtree, d, True); path = os.path.join(d, "jobs.db")
        stores = [JobStore(path, SMALL) for _ in range(4)]
        for s in stores: self.addCleanup(s.close)
        ids = []
        for i in range(24):
            jid, _ = mk(stores[0], "user%d" % i); ids.append(jid)
        claimed = []; lock = threading.Lock(); barrier = threading.Barrier(8)
        def worker(n):
            st = stores[n % 4]; barrier.wait()
            while True:
                j = st.claim("w%d" % n)
                if j is None: break
                with lock: claimed.append(j["id"])
                st.complete(j["id"], "w%d" % n, "outputs/" + "a" * 24 + ".mp4")
        ts = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(sorted(claimed), sorted(ids)); self.assertEqual(stores[0].counts()["completed"], 24)


class TestPublicView(unittest.TestCase):
    def test_no_internal_fields_ever_appear(self):
        s = JobStore(":memory:", SMALL, FakeClock()); self.addCleanup(s.close)
        a, _ = mk(s, "u"); s.claim("w-secret-9")
        s.fail(a, "w-secret-9", Code.RUNNER_FAILED, "crash in /opt/facefusion/x.py on host gpu-12 (RUNPOD_POD_ID=abc)", False)
        view = public_view(s.get(a)); blob = repr(view)
        for forbidden in ("/opt", "facefusion", "gpu-12", "RUNPOD", "w-secret", "uploads/", "RUNNER_FAILED", "attempts", "input_key", "lease_until", "worker_id", "internal_detail"):
            self.assertNotIn(forbidden, blob)
        self.assertEqual(sorted(view), ["can_retry", "category", "created_at", "finished_at", "job_id", "message", "progress", "state", "template_id"])
        self.assertEqual(view["category"], "service")

    def test_messages_for_every_state_and_code(self):
        from worker.errors import user_message
        base = dict(id="x", template_id="t", progress=0, created_at=1.0, finished_at=None, error_code=None)
        for st, text in (("queued", "waiting"), ("processing", "Creating"), ("completed", "ready")):
            self.assertIn(text, public_view(dict(base, state=st))["message"])
        for code in Code:
            m = user_message(code)
            self.assertTrue(m and "/" not in m and "\\" not in m and "Traceback" not in m and "facefusion" not in m.lower(), code)
            self.assertEqual(public_view(dict(base, state="failed", error_code=code.value))["message"], m)
        self.assertIn("couldn't create", public_view(dict(base, state="failed", error_code="not-a-code"))["message"])


class TestService(EnvTestCase):
    def test_happy_submit(self):
        r = self.env.submit(); self.assertTrue(r.created); self.assertEqual(r.status["state"], "queued"); self.assertEqual(len(self.env.uploads()), 1)
        self.assertEqual(self.env.service.status(r.job_id, "u1")["state"], "queued"); self.assertIsNone(self.env.service.status(r.job_id, "intruder"))

    def test_age_confirmation_must_be_the_boolean_true(self):
        for v in (False, None, "true", "yes", 1, 0, [], "on"):
            with self.assertRaises(JobError, msg=repr(v)) as cm: self.env.service.submit("u1", "t_occ", make_jpeg(800, 800), v)
            self.assertEqual(cm.exception.code, Code.AGE_NOT_CONFIRMED)
        self.assertEqual(self.env.uploads(), []); self.assertEqual(self.env.store.counts()["queued"], 0)

    def test_rejections_store_nothing(self):
        cases = [(("u1", "nope", make_jpeg(800, 800), True), Code.UNKNOWN_TEMPLATE), (("u1", None, make_jpeg(800, 800), True), Code.UNKNOWN_TEMPLATE),
                 (("bad user!", "t_occ", make_jpeg(800, 800), True), Code.INVALID_REQUEST), (("u1\n", "t_occ", make_jpeg(800, 800), True), Code.INVALID_REQUEST),
                 (("", "t_occ", make_jpeg(800, 800), True), Code.INVALID_REQUEST), (("u1", "t_occ", b"GIF89a" + b"\x00" * 50, True), Code.UNSUPPORTED_TYPE),
                 (("u1", "t_occ", make_jpeg(100, 100), True), Code.IMAGE_DIMENSIONS), (("u1", "t_occ", b"", True), Code.BAD_IMAGE)]
        for args, code in cases:
            with self.assertRaises(JobError, msg=str(code)) as cm: self.env.service.submit(*args)
            self.assertEqual(cm.exception.code, code)
        self.assertEqual(self.env.uploads(), [])

    def test_duplicate_submission_returns_the_same_job_and_keeps_one_upload(self):
        a = self.env.submit(seed=5); b = self.env.submit(seed=5)
        self.assertTrue(a.created); self.assertFalse(b.created); self.assertEqual(a.job_id, b.job_id); self.assertEqual(len(self.env.uploads()), 1)

    def test_same_photo_by_another_user_or_template_is_a_separate_job(self):
        a = self.env.submit("u1", "t_occ", seed=1); b = self.env.submit("u2", "t_occ", seed=1); c = self.env.submit("u1", "t_box", seed=1)
        self.assertEqual(len({a.job_id, b.job_id, c.job_id}), 3); self.assertEqual(len(self.env.uploads()), 3)

    def test_user_limit_rejects_and_removes_the_new_upload(self):
        self.env.submit("u1", seed=1); self.env.submit("u1", seed=2)
        with self.assertRaises(JobError) as cm: self.env.submit("u1", seed=3)
        self.assertEqual(cm.exception.code, Code.TOO_MANY_JOBS); self.assertEqual(len(self.env.uploads()), 2)

    def test_storage_failure_is_reported_safely_and_creates_no_job(self):
        def boom(*a, **k): raise StorageError("disk /secret/path full")
        self.env.storage.put_bytes = boom
        with self.assertRaises(JobError) as cm: self.env.submit()
        self.assertEqual(cm.exception.code, Code.STORAGE_ERROR); self.assertEqual(self.env.store.counts()["queued"], 0)

    def test_a_failed_job_can_be_submitted_again(self):
        a = self.env.submit(seed=9); self.env.store.claim("wx"); self.env.store.fail(a.job_id, "wx", Code.NO_FACE, "x", False)
        b = self.env.submit(seed=9); self.assertTrue(b.created); self.assertNotEqual(a.job_id, b.job_id)


if __name__ == "__main__":
    unittest.main()
