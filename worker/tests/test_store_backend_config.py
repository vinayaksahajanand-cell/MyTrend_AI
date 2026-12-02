"""STORE_BACKEND selection: SQLite stays the default and keeps working; the Postgres backend is opt-in, fails clearly and never leaks the connection string.
Runs in the default test run (no psycopg, no Postgres needed)."""
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from worker.fakes import FakeChecker, FakeDecoder, FakeFinalizer, FakeModelPreflight, FakeRunner
from worker.jobs import JobStore
from worker.serverless import Components, Runtime, build_components, config_from_env
from worker.store_api import JobStoreBase, JobStoreError
from worker.tests.helpers import Env
from worker.tests.pg_common import make_registry

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
DSN = "postgresql://mytrend_worker:very-secret-pw-789@db.example.invalid:5432/postgres"


class TestBackendConfig(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="wk_cfg_")
        self.addCleanup(shutil.rmtree, self.d, True)
        make_registry(self.d)
        with open(os.path.join(self.d, "t.json"), "w") as fh:
            json.dump({"templates": []}, fh)
        self.env = {"LOCAL_STORAGE_DIR": os.path.join(self.d, "s"), "JOBS_DB_PATH": os.path.join(self.d, "jobs.sqlite"), "WORK_DIR": os.path.join(self.d, "w"),
                    "COST_LOG": os.path.join(self.d, "c.jsonl"), "TEMPLATES_JSON": os.path.join(self.d, "t.json"), "TEMPLATES_ROOT": os.path.join(self.d, "templates")}

    def build(self, **over):
        env = dict(self.env, **over)
        return build_components(config_from_env(env), env, runner=FakeRunner("ok"), checker=FakeChecker(True), finalizer=FakeFinalizer(), decoder=FakeDecoder(),
                                models=FakeModelPreflight())

    def test_sqlite_is_the_default_and_unchanged(self):
        self.assertEqual(config_from_env({})["store_backend"], "sqlite")
        comp = self.build()
        self.addCleanup(comp.store.close)
        self.assertIsInstance(comp.store, JobStore)
        self.assertEqual(comp.store.backend, "local")
        self.assertTrue(os.path.exists(self.env["JOBS_DB_PATH"]))                                          # the file is created exactly as before
        self.assertEqual(config_from_env({"STORE_BACKEND": "sqlite"})["store_backend"], "sqlite")

    def test_unknown_backend_names_are_a_configuration_error(self):
        for bad in ("mysql", "postgresql", "SQLITE", "true", " "):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as cm:
                config_from_env({"STORE_BACKEND": bad})
            self.assertNotIn(bad.strip() or "x" * 40, str(cm.exception).replace("sqlite or postgres", ""))

    def test_the_connection_string_is_never_kept_in_the_config(self):
        cfg = config_from_env(dict(self.env, STORE_BACKEND="postgres", DATABASE_URL=DSN))
        self.assertNotIn("very-secret-pw-789", json.dumps(cfg, default=str))
        self.assertNotIn("DATABASE_URL", json.dumps(cfg, default=str))

    def test_postgres_without_a_database_url_fails_naming_only_the_variable(self):
        with self.assertRaises(JobStoreError) as cm:
            self.build(STORE_BACKEND="postgres")
        self.assertIn("DATABASE_URL", str(cm.exception))
        with self.assertRaises(JobStoreError):
            self.build(STORE_BACKEND="postgres", DATABASE_URL="")

    def test_a_missing_driver_is_a_clear_message_without_the_url(self):
        with mock.patch.dict(sys.modules, {"psycopg": None, "psycopg.rows": None}):
            with self.assertRaises(JobStoreError) as cm:
                self.build(STORE_BACKEND="postgres", DATABASE_URL=DSN)
        self.assertIn("psycopg", str(cm.exception))
        self.assertNotIn("very-secret-pw-789", str(cm.exception) + repr(cm.exception))

    def test_a_non_postgres_url_is_refused_without_echoing_it(self):
        pytest_driver = mock.MagicMock()
        with mock.patch.dict(sys.modules, {"psycopg": pytest_driver, "psycopg.rows": pytest_driver.rows}):
            with self.assertRaises(ValueError) as cm:
                self.build(STORE_BACKEND="postgres", DATABASE_URL="mysql://u:pw-should-not-appear@h/db")
        self.assertNotIn("pw-should-not-appear", str(cm.exception))

    def test_sqlite_health_shows_the_local_store_and_stays_ok(self):
        e = Env()
        self.addCleanup(e.close)
        rt = Runtime(Components(e.store, e.storage, e.worker, e.janitor, e.registry, e.worker.models, e.limits), {}, clock=e.clock)
        rt.sysinfo_fn = lambda: {"gpu": None, "onnxruntime": None}
        h = rt.health()
        self.assertEqual((h["ok"], h["job_store"]), (True, {"backend": "local", "ok": True}))

    def test_a_store_that_fails_its_ping_makes_health_not_ok_without_details(self):
        e = Env()
        self.addCleanup(e.close)
        e.store.ping = lambda: False
        rt = Runtime(Components(e.store, e.storage, e.worker, e.janitor, e.registry, e.worker.models, e.limits), {}, clock=e.clock)
        rt.sysinfo_fn = lambda: {"gpu": None, "onnxruntime": None}
        h = rt.health()
        self.assertEqual((h["ok"], h["job_store"]["ok"]), (False, False))

    def test_the_interface_defaults_and_the_postgres_class_has_every_method_with_the_same_signature(self):
        import inspect
        self.assertTrue(JobStoreBase.ping(object.__new__(JobStore)))
        src = open(os.path.join(REPO, "worker", "store_pg.py"), encoding="utf-8").read()
        for name in JobStoreBase.__abstractmethods__:
            self.assertIn("def %s(" % name, src, name)                                                      # implemented (checked by signature below when psycopg exists)
        try:
            import psycopg  # noqa: F401
        except ImportError:
            return
        from worker.store_pg import PostgresJobStore
        self.assertEqual(PostgresJobStore.__abstractmethods__, frozenset())
        for name in JobStoreBase.__abstractmethods__:
            self.assertEqual(list(inspect.signature(getattr(PostgresJobStore, name)).parameters), list(inspect.signature(getattr(JobStoreBase, name)).parameters), name)


class TestSqlFilesAndDocs(unittest.TestCase):
    def read(self, *p):
        with open(os.path.join(REPO, *p), encoding="utf-8") as fh:
            return fh.read()

    def test_the_migration_has_no_secret_and_no_cron_dependency_and_the_role_is_least_privilege(self):
        sql = self.read("infra", "sql", "001_jobs.sql")
        self.assertIsNone(re.search(r"PASSWORD\s+'", sql, re.I))                                              # no password literal anywhere in the file
        self.assertIn("NOBYPASSRLS", sql)
        self.assertIn("GRANT SELECT, INSERT, UPDATE ON public.jobs TO mytrend_worker", sql)
        self.assertNotIn("DELETE ON public.jobs TO", sql)
        self.assertIn("ENABLE ROW LEVEL SECURITY", sql)
        self.assertNotIn("CREATE EXTENSION", sql)

    def test_the_pg_cron_file_is_marked_untested_and_does_not_claim_redispatch(self):
        sql = self.read("infra", "sql", "002_pg_cron_recovery.sql")
        self.assertIn("NOT applied or tested", sql)
        self.assertIn("does NOT re-send", sql)


if __name__ == "__main__":
    unittest.main()
