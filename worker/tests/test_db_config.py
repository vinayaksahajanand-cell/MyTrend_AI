"""Stage B: database connection settings of the worker, and the owner's migration check tool. No database, no network, no psycopg needed."""
import io
import json
import os
import re
import unittest

from worker.serverless import config_from_env
from scripts import db_migrate_check as mig

PW = "very-secret-pw-5551"
DSN = "postgresql://admin:%s@db.example.invalid:5432/postgres" % PW


class TestWorkerDbSettings(unittest.TestCase):
    def test_defaults_are_the_values_that_were_hard_coded_before(self):
        c = config_from_env({})
        self.assertEqual((c["db_connect_timeout_s"], c["db_statement_timeout_ms"], c["db_lock_timeout_ms"]), (10, 15000, 10000))

    def test_settings_are_read_from_the_environment_and_range_checked(self):
        c = config_from_env({"DB_CONNECT_TIMEOUT_S": "5", "DB_STATEMENT_TIMEOUT_MS": "20000", "DB_LOCK_TIMEOUT_MS": "3000"})
        self.assertEqual((c["db_connect_timeout_s"], c["db_statement_timeout_ms"], c["db_lock_timeout_ms"]), (5, 20000, 3000))
        for bad in ({"DB_CONNECT_TIMEOUT_S": "0"}, {"DB_STATEMENT_TIMEOUT_MS": "1"}, {"DB_LOCK_TIMEOUT_MS": "abc"}, {"DB_CONNECT_TIMEOUT_S": "9999"}):
            with self.assertRaises(ValueError) as cm:
                config_from_env(bad)
            self.assertNotIn("9999", str(cm.exception).replace("DB_CONNECT_TIMEOUT_S", ""))

    def test_the_store_is_given_the_configured_values_and_there_is_no_fallback_to_sqlite(self):
        from worker import serverless
        from worker.store_api import JobStoreError
        seen = {}

        class Fake:
            def __init__(self, dsn, limits, **kw):
                seen.update(kw)
        import worker.store_pg as sp
        real = sp.PostgresJobStore
        sp.PostgresJobStore = Fake
        try:
            env = {"STORE_BACKEND": "postgres", "DATABASE_URL": DSN, "DB_CONNECT_TIMEOUT_S": "4", "DB_STATEMENT_TIMEOUT_MS": "7000", "DB_LOCK_TIMEOUT_MS": "2000", "LOCAL_STORAGE_DIR": "x"}
            try:
                serverless.build_components(config_from_env(env), env, registry=object(), models=object(), runner=object(), checker=object(), finalizer=object(), decoder=object(), storage=object())
            except Exception:
                pass
        finally:
            sp.PostgresJobStore = real
        self.assertEqual(seen, {"connect_timeout_s": 4, "statement_timeout_ms": 7000, "lock_timeout_ms": 2000})
        env = {"STORE_BACKEND": "postgres", "LOCAL_STORAGE_DIR": "x"}
        with self.assertRaises(JobStoreError):                                              # no DATABASE_URL: an error, never a silent SQLite file
            serverless.build_components(config_from_env(env), env, storage=object())

    def test_no_url_in_the_config(self):
        self.assertNotIn(PW, json.dumps(config_from_env({"STORE_BACKEND": "postgres", "DATABASE_URL": DSN}), default=str))


class TestWorkerStoreSelection(unittest.TestCase):
    """Closure fix: the worker never silently ends up on SQLite when PostgreSQL was intended. Only variable names appear in errors."""
    def err(self, env):
        with self.assertRaises(ValueError) as cm:
            config_from_env(env)
        msg = str(cm.exception)
        self.assertNotIn(PW, msg); self.assertNotIn("db.example", msg)
        return msg

    def test_production_without_store_backend_is_refused(self):
        msg = self.err({"MYTREND_ENV": "production"})
        self.assertIn("STORE_BACKEND", msg)
        self.err({"MYTREND_ENV": "production", "DATABASE_URL": DSN})                         # a URL alone is not a choice either
        self.assertIn("MYTREND_ENV", self.err({"MYTREND_ENV": "prod"}))                       # a misspelt environment name is an error, not "development"

    def test_database_url_with_sqlite_is_refused_explicit_or_default(self):
        for env in ({"STORE_BACKEND": "sqlite", "DATABASE_URL": DSN}, {"DATABASE_URL": DSN}, {"MYTREND_ENV": "production", "STORE_BACKEND": "sqlite", "DATABASE_URL": DSN}):
            msg = self.err(env)
            self.assertIn("DATABASE_URL", msg); self.assertIn("STORE_BACKEND", msg)
        c = config_from_env({"STORE_BACKEND": "sqlite", "DATABASE_URL": ""})                  # an empty URL is "not set"
        self.assertEqual(c["store_backend"], "sqlite")

    def test_production_with_postgres_correctly_configured_is_accepted(self):
        c = config_from_env({"MYTREND_ENV": "production", "STORE_BACKEND": "postgres", "DATABASE_URL": DSN, "STORAGE_BACKEND": "s3", "GPU_CLAIM_GATE_ENABLED": "1", "CONSENT_WORDING_VERSIONS": "w1"})
        self.assertEqual((c["store_backend"], c["storage_backend"], c["gpu_claim_gate"]), ("postgres", "s3", True))
        self.assertNotIn(PW, json.dumps(c, default=str))

    def test_development_defaults_are_unchanged(self):
        c = config_from_env({})
        self.assertEqual((c["store_backend"], c["storage_backend"]), ("sqlite", "local"))
        self.assertEqual(config_from_env({"MYTREND_ENV": "development"})["store_backend"], "sqlite")
        self.assertEqual(config_from_env({"STORE_BACKEND": "postgres"})["store_backend"], "postgres")

    def test_a_postgres_configuration_error_never_creates_a_sqlite_file(self):
        import tempfile, shutil
        from worker import serverless
        from worker.store_api import JobStoreError
        d = tempfile.mkdtemp(prefix="wk_nofb_"); self.addCleanup(shutil.rmtree, d, True)
        db = os.path.join(d, "sub", "jobs.sqlite")
        for extra in ({}, {"DATABASE_URL": ""}, {"DATABASE_URL": "mysql://u:%s@h/d" % PW}):
            env = dict({"STORE_BACKEND": "postgres", "JOBS_DB_PATH": db, "LOCAL_STORAGE_DIR": os.path.join(d, "s")}, **extra)
            with self.assertRaises((JobStoreError, ValueError)) as cm:
                serverless.build_components(config_from_env(env), env, storage=object())
            self.assertNotIn(PW, str(cm.exception))
            self.assertFalse(os.path.exists(os.path.dirname(db)), "a SQLite folder or file was created")


class TestProductionGpuWorker(unittest.TestCase):
    """C2.5 condition 1: every MYTREND_ENV=production worker is a GPU worker: PostgreSQL, DATABASE_URL and GPU_CLAIM_GATE_ENABLED=1 exactly, refused before any store exists."""
    OK = {"MYTREND_ENV": "production", "STORE_BACKEND": "postgres", "DATABASE_URL": DSN, "GPU_CLAIM_GATE_ENABLED": "1", "CONSENT_WORDING_VERSIONS": "w1", "LOCAL_STORAGE_DIR": "x"}

    def err(self, env, exc=ValueError):
        with self.assertRaises(exc) as cm:
            config_from_env(env)
        msg = str(cm.exception)
        for secret in (PW, "db.example", "postgresql://"):
            self.assertNotIn(secret, msg)
        return msg

    def build(self, env, cfg=None, **kw):
        from worker import serverless
        import worker.store_pg as sp
        seen = {}

        class Fake:
            def __init__(self, dsn, limits, **k):
                seen.update(k); seen["dsn"] = dsn
        real = sp.PostgresJobStore
        sp.PostgresJobStore = Fake
        try:
            try:
                serverless.build_components(cfg or config_from_env(env), env, registry=object(), models=object(), runner=object(), checker=object(), finalizer=object(), decoder=object(), storage=object(), **kw)
            except Exception as exc:
                seen["exc"] = exc
        finally:
            sp.PostgresJobStore = real
        return seen

    def test_the_enabled_configuration_is_accepted_and_the_store_gets_the_gate(self):
        c = config_from_env(self.OK)
        self.assertEqual((c["mytrend_env"], c["store_backend"], c["gpu_claim_gate"]), ("production", "postgres", True))
        self.assertIs(self.build(self.OK)["claim_gate"], True)

    def test_a_missing_empty_disabled_or_invalid_gate_is_refused_naming_only_the_variable(self):
        for val in (None, "", "0", "true", "yes", "True", "2", " 1", "on"):
            env = dict(self.OK)
            env.pop("GPU_CLAIM_GATE_ENABLED")
            if val is not None:
                env["GPU_CLAIM_GATE_ENABLED"] = val
            self.assertIn("GPU_CLAIM_GATE_ENABLED", self.err(env), repr(val))

    def test_sqlite_is_refused_in_production_explicit_or_missing(self):
        env = dict(self.OK, STORE_BACKEND="sqlite")
        env.pop("DATABASE_URL")
        self.assertIn("STORE_BACKEND", self.err(env))
        self.assertIn("STORE_BACKEND", self.err(dict(self.OK, STORE_BACKEND="sqlite")))             # with a URL: the older, more specific refusal
        env = dict(self.OK); env.pop("STORE_BACKEND")
        self.assertIn("STORE_BACKEND", self.err(env))

    def test_a_missing_or_empty_database_url_is_refused(self):
        for val in (None, ""):
            env = dict(self.OK)
            env.pop("DATABASE_URL")
            if val is not None:
                env["DATABASE_URL"] = val
            self.assertIn("DATABASE_URL", self.err(env))

    def test_nothing_is_built_when_the_configuration_is_refused(self):
        import tempfile, shutil
        d = tempfile.mkdtemp(prefix="wk_prod_"); self.addCleanup(shutil.rmtree, d, True)
        db = os.path.join(d, "sub", "jobs.sqlite")
        env = dict(self.OK, JOBS_DB_PATH=db, GPU_CLAIM_GATE_ENABLED="0")
        self.err(env)
        self.assertFalse(os.path.exists(os.path.dirname(db)))

    def test_build_components_forces_the_gate_even_for_a_hand_made_configuration(self):
        cfg = dict(config_from_env(self.OK), gpu_claim_gate=False)
        self.assertIs(self.build(self.OK, cfg=cfg)["claim_gate"], True)
        cfg = dict(config_from_env(self.OK)); cfg.pop("mytrend_env"); cfg["gpu_claim_gate"] = False        # production only known from the environment
        self.assertIs(self.build(self.OK, cfg=cfg)["claim_gate"], True)

    def test_build_components_refuses_sqlite_in_production_for_a_hand_made_configuration(self):
        import tempfile, shutil
        from worker import serverless
        from worker.store_api import JobStoreError
        d = tempfile.mkdtemp(prefix="wk_prod2_"); self.addCleanup(shutil.rmtree, d, True)
        db = os.path.join(d, "sub", "jobs.sqlite")
        cfg = dict(config_from_env({"JOBS_DB_PATH": db, "LOCAL_STORAGE_DIR": "x"}), mytrend_env="production")      # development cfg relabelled
        with self.assertRaises(JobStoreError):
            serverless.build_components(cfg, {"MYTREND_ENV": "production"}, storage=object())
        self.assertFalse(os.path.exists(os.path.dirname(db)))

    def test_development_is_unchanged(self):
        c = config_from_env({})
        self.assertEqual((c["mytrend_env"], c["store_backend"], c["gpu_claim_gate"]), ("development", "sqlite", False))
        for val, want in (("", False), ("0", False), ("1", True)):
            self.assertIs(config_from_env({"GPU_CLAIM_GATE_ENABLED": val})["gpu_claim_gate"], want)
        self.assertIs(config_from_env({"MYTREND_ENV": "development", "STORE_BACKEND": "postgres", "DATABASE_URL": DSN})["gpu_claim_gate"], False)
        self.assertNotIn("claim_gate", self.build({"STORE_BACKEND": "postgres", "DATABASE_URL": DSN, "LOCAL_STORAGE_DIR": "x"}))     # development: no forced gate
        with self.assertRaises(ValueError):
            config_from_env({"GPU_CLAIM_GATE_ENABLED": "true"})                                                  # invalid stays invalid in development too


class TestMigrateCheck(unittest.TestCase):
    def run_main(self, argv, env=None, connect=None):
        out = io.StringIO()
        rc = mig.main(argv, environ=env or {}, out=out, connect=connect)
        return rc, out.getvalue()

    def test_offline_lists_the_files_and_contacts_nothing(self):
        rc, text = self.run_main([])
        self.assertEqual(rc, 0); self.assertIn("001_jobs.sql", text); self.assertIn("no database was contacted", text)

    def test_expected_versions_match_the_files(self):
        v = [x[0] for x in mig.expected_versions() if x[0] is not None]
        self.assertEqual(v, sorted(v)); self.assertEqual(v[:3], [1, 2, 3])

    def test_bad_usage_and_a_missing_url(self):
        self.assertEqual(self.run_main(["--apply"])[0], 2)
        rc, text = self.run_main(["--online"]); self.assertEqual(rc, 1); self.assertIn("DATABASE_ADMIN_URL is not set", text)

    def fake_connect(self, versions, fail=False):
        class Conn:
            read_only = False
            def __enter__(s): return s
            def __exit__(s, *a): return False
            def execute(s, sql):
                assert sql.strip().upper().startswith("SELECT"), "read-only tool must only SELECT"
                class R:
                    def fetchall(r): return [(v,) for v in versions]
                return R()
        def connect(dsn, connect_timeout=10):
            if fail: raise Exception("password authentication failed for " + PW)
            return Conn()
        return connect

    def test_online_compares_and_never_prints_the_url(self):
        want = [v for v, _, _ in mig.expected_versions() if v is not None]
        rc, text = self.run_main(["--online"], {"DATABASE_ADMIN_URL": DSN}, self.fake_connect(want)); self.assertEqual(rc, 0); self.assertIn("OK", text)
        rc, text = self.run_main(["--online"], {"DATABASE_ADMIN_URL": DSN}, self.fake_connect(want[:3])); self.assertEqual(rc, 1); self.assertIn("BEHIND", text)
        rc, text = self.run_main(["--online"], {"DATABASE_ADMIN_URL": DSN}, self.fake_connect(want + [99])); self.assertEqual(rc, 1); self.assertIn("AHEAD", text)
        rc, text = self.run_main(["--online"], {"DATABASE_ADMIN_URL": DSN}, self.fake_connect([], fail=True)); self.assertEqual(rc, 1)
        for t in (text,): self.assertNotIn(PW, t); self.assertNotIn("db.example", t)
        rc, text = self.run_main(["--online"], {"DATABASE_ADMIN_URL": "mysql://u:%s@h/d" % PW}, self.fake_connect([])); self.assertNotIn(PW, text)

    def test_the_tool_has_no_write_statement(self):
        src = open(mig.__file__, encoding="utf-8").read()
        self.assertIsNone(re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE)\s+(INTO|TABLE|FROM|SCHEMA)\b", src.replace("INSERT INTO public\\.mytrend_schema_version", "")))


if __name__ == "__main__":
    unittest.main()
