"""Two-person templates on the PostgreSQL job store (throwaway container via scripts/run_pg_tests.py; skipped without the DSNs): the second photo's key is stored, reported as
referenced (so no worker's janitor deletes a queued duo's second photo), listed for cleanup and removed together with the first."""
import os
import shutil
import tempfile
import time
import unittest

from worker.errors import Code
from worker.janitor import Janitor
from worker.storage import LocalStorage
from worker.tests.helpers import make_jpeg
from worker.tests.pg_common import LIM, jid

ADMIN = os.environ.get("MYTREND_TEST_PG_ADMIN_DSN")
WORKER = os.environ.get("MYTREND_TEST_PG_WORKER_DSN")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))


@unittest.skipUnless(ADMIN and WORKER, "set the MYTREND_TEST_PG_* variables (scripts/run_pg_tests.py does it)")
class DuoPg(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        from worker.store_pg import PostgresJobStore
        self.adm = psycopg.connect(ADMIN, autocommit=True, row_factory=dict_row)
        self.addCleanup(self.adm.close)
        self.adm.execute("TRUNCATE public.jobs")
        self.store = PostgresJobStore(WORKER, LIM)
        self.addCleanup(self.store.close)
        self.tmp = tempfile.mkdtemp(prefix="wk_duopg_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.storage = LocalStorage(os.path.join(self.tmp, "storage"))

    def duo(self, n, user=None):
        k1, k2 = "uploads/%s.jpg" % jid(n), "uploads/%s_2.jpg" % jid(n)
        self.storage.put_bytes(k1, make_jpeg(800, 1000, seed=n))
        self.storage.put_bytes(k2, make_jpeg(800, 1000, seed=n + 100))
        self.store.create(jid(n), user or "u%d" % n, "t_duo", "idem-%d" % n, k1, k2)
        return k1, k2

    def keys(self):
        return sorted(k for k, _ in self.storage.list_keys("uploads"))

    def row(self, n):
        return self.adm.execute("SELECT * FROM public.jobs WHERE id = %s", (jid(n),)).fetchone()


class TestDuoPgStore(DuoPg):
    def test_migration_006_applies_twice_adds_the_column_and_records_version_4(self):
        with open(os.path.join(REPO, "infra", "sql", "006_duo.sql"), encoding="utf-8") as fh:
            sql = fh.read()
        self.adm.execute(sql)
        self.adm.execute(sql)
        cols = {r["column_name"] for r in self.adm.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 'jobs'").fetchall()}
        self.assertIn("input_key_2", cols)
        self.assertIn(4, [r["version"] for r in self.adm.execute("SELECT version FROM public.mytrend_schema_version").fetchall()])
        self.assertNotIn("PASSWORD", sql.upper().replace("NO PASSWORD", ""))

    def test_both_keys_are_stored_and_a_one_person_job_leaves_the_second_empty(self):
        k1, k2 = self.duo(1)
        self.assertEqual((self.store.get(jid(1))["input_key"], self.store.get(jid(1))["input_key_2"]), (k1, k2))
        self.store.create(jid(2), "u2", "t_occ", "idem-2", "uploads/%s.jpg" % jid(2))
        self.assertIsNone(self.store.get(jid(2))["input_key_2"])

    def test_referenced_keys_include_the_second_photo_until_it_is_deleted(self):
        k1, k2 = self.duo(1)
        self.assertEqual(self.store.referenced_input_keys(), {k1, k2})
        self.store.claim_job(jid(1), "wA")
        self.store.complete(jid(1), "wA", "outputs/x.mp4")
        self.assertEqual([r["input_key_2"] for r in self.store.terminal_with_input()], [k2])
        self.store.mark_input_deleted(jid(1))
        self.assertEqual((self.store.referenced_input_keys(), self.store.terminal_with_input()), (set(), []))

    def test_the_worker_role_may_write_the_new_column_and_nothing_else_widened(self):
        import psycopg
        c = psycopg.connect(WORKER, autocommit=True)
        self.addCleanup(c.close)
        self.duo(1)
        c.execute("UPDATE public.jobs SET input_key_2 = NULL WHERE id = %s", (jid(1),))
        with self.assertRaises(psycopg.Error):
            c.execute("DELETE FROM public.jobs")


class TestDuoPgJanitor(DuoPg):
    def test_another_workers_janitor_never_deletes_a_queued_duos_second_photo(self):
        from worker.store_pg import PostgresJobStore
        k1, k2 = self.duo(1)
        time.sleep(1.4)                                                                                  # older than orphan_upload_age_s (1 s)
        other = PostgresJobStore(WORKER, LIM)
        self.addCleanup(other.close)
        out = Janitor(other, self.storage, os.path.join(self.tmp, "wkB"), LIM).run_once()
        self.assertEqual(out["orphans_deleted"], 0)
        self.assertEqual(self.keys(), sorted([k1, k2]))

    def test_a_real_orphan_second_photo_is_deleted_and_a_terminal_duo_loses_both(self):
        from worker.store_pg import PostgresJobStore
        k1, k2 = self.duo(1)
        orphan = "uploads/%s_2.jpg" % jid(777)
        self.storage.put_bytes(orphan, make_jpeg(800, 1000, seed=99))
        self.store.claim_job(jid(1), "wA")
        self.store.fail(jid(1), "wA", Code.NO_FACE_2, "x", False)
        time.sleep(1.4)
        other = PostgresJobStore(WORKER, LIM)
        self.addCleanup(other.close)
        out = Janitor(other, self.storage, os.path.join(self.tmp, "wkB"), LIM).run_once()
        self.assertEqual((out["inputs_deleted"], out["orphans_deleted"]), (1, 1))
        self.assertEqual(self.keys(), [])
        self.assertEqual(self.row(1)["input_deleted"], 1)
        self.assertEqual(self.row(1)["error_code"], "NO_FACE_2")


if __name__ == "__main__":
    unittest.main()
