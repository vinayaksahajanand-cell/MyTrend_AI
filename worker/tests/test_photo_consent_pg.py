"""Production photo-consent declaration against a real PostgreSQL (migrations 001-015): what the API role may write, what the worker role may read, and the worker's refusal to render
without a matching record. Skipped without the throwaway database (scripts/run_pg_tests.py). No GPU, no network, no spending."""
import hashlib
import os
import shutil
import tempfile
import unittest

from worker.consent import ConsentGate
from worker.core import Worker
from worker.errors import Code
from worker.fakes import FakeChecker, FakeDecoder, FakeFinalizer, FakeModelPreflight, FakeRunner
from worker.runner import RunResult
from worker.storage import LocalStorage
from worker.tests.helpers import make_jpeg
from worker.tests.pg_common import LIM, jid, make_registry

ADMIN = os.environ.get("MYTREND_TEST_PG_ADMIN_DSN")
WORKER = os.environ.get("MYTREND_TEST_PG_WORKER_DSN")
API = os.environ.get("MYTREND_TEST_PG_API_DSN")
WORDING = "test-wording-v0"


@unittest.skipUnless(ADMIN and WORKER and API, "set the MYTREND_TEST_PG_* variables (scripts/run_pg_tests.py does it)")
class PhotoConsentPg(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        self.psycopg = psycopg
        self.adm = psycopg.connect(ADMIN, autocommit=True, row_factory=dict_row); self.addCleanup(self.adm.close)
        self.adm.execute("TRUNCATE public.jobs, public.photo_consent")
        self.dir = tempfile.mkdtemp(prefix="pc_pg_"); self.addCleanup(shutil.rmtree, self.dir, True)
        self.photo = make_jpeg(640, 480, 0, 1)

    # --- the API's insert, exactly as web/lib/db_pg.ts does it: job + records in ONE transaction, bound to the user
    def api_submit(self, n, user="u1", records=None, photo=None):
        photo = self.photo if photo is None else photo
        records = [(1, hashlib.sha256(photo).hexdigest())] if records is None else records
        with self.psycopg.connect(API) as c:
            c.execute("SELECT set_config('app.user_id', %s, true)", (user,))
            now = c.execute("SELECT public.mytrend_now()").fetchone()[0]
            c.execute("INSERT INTO public.jobs (id, user_id, template_id, idem_key, state, progress, attempts, input_key, input_key_2, created_at, updated_at) "
                      "VALUES (%s, %s, 't_box', %s, 'queued', 0, 0, %s, NULL, %s, %s)", (jid(n), user, "idem-%d" % n, "uploads/%s.jpg" % jid(n), now, now))
            for slot, sha in records:
                c.execute("INSERT INTO public.photo_consent (job_id, slot, user_id, photo_sha256, adult_confirmed, rights_confirmed, wording_version, attested_at) "
                          "VALUES (%s, %s, %s, %s, true, true, %s, %s)", (jid(n), slot, user, sha, WORDING, now))

    def worker(self, store, renders, gate=True):
        storage = LocalStorage(os.path.join(self.dir, "storage"))
        def render(spec):
            renders.append(spec.job_id)
            open(spec.output_path, "wb").write(b"FAKEMP4")
            return RunResult(1.0, "ok")
        w = Worker(store, storage, make_registry(self.dir), FakeRunner(render), FakeChecker(True), FakeFinalizer(), os.path.join(self.dir, "work"), LIM, None, "w-pc",
                   decoder=FakeDecoder(), models=FakeModelPreflight(), consent_gate=ConsentGate(store.consents, [WORDING]) if gate else None)
        return w, storage

    def run_job(self, n, photo=None):
        from worker.store_pg import PostgresJobStore
        store = PostgresJobStore(WORKER, LIM); self.addCleanup(store.close)
        renders = []
        w, storage = self.worker(store, renders)
        storage.put_bytes("uploads/%s.jpg" % jid(n), self.photo if photo is None else photo)
        w.process_job(jid(n))
        row = self.adm.execute("SELECT state, error_code FROM public.jobs WHERE id = %s", (jid(n),)).fetchone()
        return row, renders

    # --- end to end through the worker
    def test_matching_record_renders(self):
        self.api_submit(1)
        row, renders = self.run_job(1)
        self.assertEqual((row["state"], renders), ("completed", [jid(1)]))

    def test_missing_record_fails_before_any_render(self):
        with self.psycopg.connect(API) as c:                                            # a job the API inserted WITHOUT a record (old API, bug, or a hand-made row)
            c.execute("SELECT set_config('app.user_id', 'u1', true)")
            c.execute("INSERT INTO public.jobs (id, user_id, template_id, idem_key, state, progress, attempts, input_key, input_key_2, created_at, updated_at) "
                      "VALUES (%s, 'u1', 't_box', 'idem-2', 'queued', 0, 0, %s, NULL, public.mytrend_now(), public.mytrend_now())", (jid(2), "uploads/%s.jpg" % jid(2)))
        row, renders = self.run_job(2)
        self.assertEqual((row["state"], row["error_code"], renders), ("failed", Code.CONSENT_NOT_CONFIRMED.value, []))

    def test_photo_hash_mismatch_fails_before_any_render(self):
        self.api_submit(3)                                                              # record is for self.photo ...
        row, renders = self.run_job(3, photo=make_jpeg(640, 480, 5, 9))                 # ... but another photo is in the bucket
        self.assertEqual((row["state"], row["error_code"], renders), ("failed", Code.CONSENT_NOT_CONFIRMED.value, []))

    def test_unknown_wording_version_fails(self):
        self.api_submit(4)
        self.adm.execute("UPDATE public.photo_consent SET wording_version = 'other-v9' WHERE job_id = %s", (jid(4),))
        row, renders = self.run_job(4)
        self.assertEqual((row["state"], row["error_code"], renders), ("failed", Code.CONSENT_NOT_CONFIRMED.value, []))

    # --- duo: the worker reads both records, in slot order
    def test_duo_records_are_read_back_in_slot_order(self):
        from worker.store_pg import PostgresJobStore
        a, b = b"photo-left", b"photo-right"
        self.api_submit(5, records=[(2, hashlib.sha256(b).hexdigest()), (1, hashlib.sha256(a).hexdigest())])
        store = PostgresJobStore(WORKER, LIM); self.addCleanup(store.close)
        recs = store.consents(jid(5))
        self.assertEqual([r["slot"] for r in recs], [1, 2])
        pa, pb = os.path.join(self.dir, "a"), os.path.join(self.dir, "b")
        open(pa, "wb").write(a); open(pb, "wb").write(b)
        gate = ConsentGate(store.consents, [WORDING])
        gate.check(jid(5), [pa, pb])
        from worker.errors import JobError
        with self.assertRaises(JobError):
            gate.check(jid(5), [pb, pa])                                                # swapped photos
        with self.assertRaises(JobError):
            gate.check(jid(5), [pa])                                                    # a duo record set on a one-photo job

    # --- what the database itself enforces
    def test_api_role_rules(self):
        self.api_submit(6, user="u1")
        def attempt(user, job, **kw):
            vals = dict(slot=1, adult="true", rights="true", sha="a" * 64, wording=WORDING); vals.update(kw)
            with self.psycopg.connect(API) as c:
                c.execute("SELECT set_config('app.user_id', %s, true)", (user,))
                c.execute("INSERT INTO public.photo_consent (job_id, slot, user_id, photo_sha256, adult_confirmed, rights_confirmed, wording_version, attested_at) "
                          "VALUES (%%s, %%s, %%s, %%s, %s, %s, %%s, 1)" % (vals["adult"], vals["rights"]), (job, vals["slot"], user, vals["sha"], vals["wording"]))
        for kw in ({"adult": "false"}, {"rights": "false"}, {"sha": "xyz"}, {"wording": "bad wording!"}, {"slot": 3}):
            with self.assertRaises(self.psycopg.Error, msg=str(kw)):
                attempt("u1", jid(6), **kw)                                             # a "no", a malformed hash/wording or a wrong slot cannot be stored
        with self.assertRaises(self.psycopg.Error):
            attempt("u1", jid(6), slot=1)                                               # slot 1 already recorded for this job: no overwrite
        with self.assertRaises(self.psycopg.Error):
            attempt("u2", jid(6), slot=2)                                               # another user's job
        with self.psycopg.connect(API) as c:                                            # the API role cannot read, change or delete records
            c.execute("SELECT set_config('app.user_id', 'u1', true)")
            for sql in ("SELECT * FROM public.photo_consent", "UPDATE public.photo_consent SET wording_version = 'x'", "DELETE FROM public.photo_consent"):
                with self.assertRaises(self.psycopg.errors.InsufficientPrivilege):
                    c.execute(sql)
                c.rollback(); c.execute("SELECT set_config('app.user_id', 'u1', true)")

    def test_worker_role_can_read_but_not_write_records(self):
        self.api_submit(7)
        with self.psycopg.connect(WORKER) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM public.photo_consent").fetchone()[0], 1)
            for sql in ("DELETE FROM public.photo_consent", "UPDATE public.photo_consent SET wording_version = 'x'",
                        "INSERT INTO public.photo_consent (job_id, slot, user_id, photo_sha256, adult_confirmed, rights_confirmed, wording_version, attested_at) VALUES ('%s', 2, 'u1', '%s', true, true, 'w', 1)" % (jid(7), "b" * 64)):
                with self.assertRaises(self.psycopg.errors.InsufficientPrivilege):
                    c.execute(sql)
                c.rollback()

    def test_a_failed_job_insert_leaves_no_orphan_record(self):
        with self.assertRaises(self.psycopg.Error):
            self.api_submit(8, records=[(1, "a" * 64), (1, "b" * 64)])                  # second record collides: the whole transaction (job included) is rolled back
        self.assertEqual(self.adm.execute("SELECT count(*) AS c FROM public.jobs").fetchone()["c"], 0)
        self.assertEqual(self.adm.execute("SELECT count(*) AS c FROM public.photo_consent").fetchone()["c"], 0)


if __name__ == "__main__":
    unittest.main()
