"""Stage C2: static checks of migration 010 and its rollback. No database: these read the SQL text only (the behaviour is tested in test_gpu_ledger.py against a throwaway PostgreSQL)."""
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
SQL = open(os.path.join(ROOT, "infra", "sql", "010_gpu_controller.sql"), encoding="utf-8").read()
RB = open(os.path.join(ROOT, "infra", "sql", "rollback", "010_gpu_controller_rollback.sql"), encoding="utf-8").read()
CODE = re.sub(r"--[^\n]*", "", SQL)


class TestMigration010(unittest.TestCase):
    def test_it_inserts_no_limit_values_and_no_secret(self):
        self.assertNotRegex(CODE, r"INSERT INTO public\.gpu_limits")
        self.assertNotRegex(CODE, r"(?i)password|secret|api[_-]?key|token\s*=\s*'")
        self.assertIn("ON CONFLICT DO NOTHING", CODE)

    def test_it_is_idempotent_by_construction(self):
        for stmt in re.findall(r"CREATE (?:UNIQUE )?(?:TABLE|INDEX)[^\n(]*", CODE):
            self.assertIn("IF NOT EXISTS", stmt, stmt)
        self.assertNotRegex(CODE, r"(?i)\bDROP TABLE\b|\bTRUNCATE\b|\bDELETE FROM\b")

    def test_every_function_is_security_definer_with_a_fixed_search_path_or_an_internal_helper(self):
        funcs = re.findall(r"CREATE OR REPLACE FUNCTION public\.(\w+)\((.*?)\n(?=CREATE|--|DO \$\$|INSERT)", CODE + "\nINSERT", re.S)
        self.assertGreaterEqual(len(funcs), 18)
        for name, body in funcs:
            head = body[:400]
            if name in ("gpu_day_start", "gpu_spend_in_day", "gpu_log", "gpu_event_append_only", "gpu_limits_audit"):
                continue                                                            # internal helpers / triggers: no EXECUTE grant to any app role
            self.assertIn("SET search_path = public, pg_temp", head, name)
            if name != "gpu_lease_ok":
                self.assertIn("SECURITY DEFINER", head, name)

    def test_the_controller_gets_execute_on_the_public_functions_only(self):
        grant = re.search(r"pub text\[\] := ARRAY\[(.*?)\];", CODE, re.S).group(1)
        granted = set(re.findall(r"'(gpu_\w+)'", grant))
        for hidden in ("gpu_lease_ok", "gpu_log", "gpu_day_start", "gpu_spend_in_day", "gpu_event_append_only", "gpu_limits_audit"):
            self.assertNotIn(hidden, granted)
        for need in ("gpu_acquire_lease", "gpu_open_session", "gpu_authorize_action", "gpu_resolve_action", "gpu_reconcile_action", "gpu_recover_actions"):
            self.assertIn(need, granted)
        self.assertNotRegex(CODE, r"GRANT\s+(SELECT|INSERT|UPDATE|DELETE|ALL)\b[^;]*TO\s+mytrend_controller")
        self.assertIn("REVOKE ALL ON FUNCTION %s FROM PUBLIC", CODE)

    def test_every_writing_function_checks_the_lease(self):
        for name in ("gpu_renew_lease", "gpu_release_lease", "gpu_mark_recovered", "gpu_open_session", "gpu_set_session_state", "gpu_adopt_session", "gpu_note_job",
                     "gpu_record_event", "gpu_intend_action", "gpu_authorize_action", "gpu_resolve_action", "gpu_reconcile_action", "gpu_recover_actions"):
            m = re.search(r"FUNCTION public\.%s\(.*?\nEND \$\$;" % name, CODE, re.S)
            self.assertIsNotNone(m, name)
            self.assertIn("gpu_lease_ok(", m.group(0), name)

    def test_the_database_enforces_one_open_session_and_one_unresolved_action_per_pod(self):
        self.assertIn("uq_gpu_one_open_session", CODE)
        self.assertIn("uq_gpu_one_unresolved_action", CODE)
        self.assertIn("gpu_event is append-only", CODE)

    def test_it_uses_the_database_clock_only(self):
        self.assertNotRegex(CODE, r"\bnow\(\)|clock_timestamp|current_timestamp|statement_timestamp")
        self.assertIn("public.mytrend_now()", CODE)

    def test_no_outside_call_and_no_extension(self):
        self.assertNotRegex(CODE, r"(?i)pg_net|pg_cron|net\.http|CREATE EXTENSION|dblink|COPY\s")

    def test_it_records_schema_version_8_and_the_rollback_removes_exactly_that(self):
        self.assertIn("mytrend_schema_version (version) VALUES (8)", CODE)
        self.assertIn("WHERE version = 8", RB)

    def test_the_rollback_warns_and_drops_every_object_it_created(self):
        self.assertIn("WARNING", RB)
        for tbl in re.findall(r"CREATE TABLE IF NOT EXISTS public\.(\w+)", CODE):
            self.assertIn("DROP TABLE IF EXISTS public.%s;" % tbl, RB, tbl)
        for fn in re.findall(r"CREATE OR REPLACE FUNCTION public\.(\w+)\(", CODE):
            self.assertIn("DROP FUNCTION IF EXISTS public.%s(" % fn, RB, fn)
        self.assertIn("DROP VIEW IF EXISTS public.gpu_open_without_lease", RB)
        self.assertNotRegex(re.sub(r"--[^\n]*", "", RB), r"DROP ROLE|DROP SCHEMA|DROP EXTENSION|CASCADE")        # (the comment may mention the role)

    def test_the_rollback_lives_in_a_subdirectory_so_the_migration_checker_ignores_it(self):
        top = [f for f in os.listdir(os.path.join(ROOT, "infra", "sql")) if f.endswith(".sql")]
        self.assertIn("010_gpu_controller.sql", top)
        self.assertFalse([f for f in top if "rollback" in f])

    def test_ledger_modules_have_no_network_provider_or_secret_handling(self):
        for mod in ("gpu_ledger.py", "gpu_actions.py"):
            src = open(os.path.join(ROOT, "worker", mod), encoding="utf-8").read()
            self.assertNotRegex(src, r"RUNPOD_API_KEY|urllib|requests|http\.client|socket|boto3|os\.environ|getenv")


class TestMigration011(unittest.TestCase):
    SQL = open(os.path.join(ROOT, "infra", "sql", "011_gpu_demand.sql"), encoding="utf-8").read()
    RB = open(os.path.join(ROOT, "infra", "sql", "rollback", "011_gpu_demand_rollback.sql"), encoding="utf-8").read()
    CODE = re.sub(r"--[^\n]*", "", SQL)

    def test_counts_only_read_only_and_granted_to_the_controller_alone(self):
        c = self.CODE
        self.assertIn("SECURITY DEFINER SET search_path = public, pg_temp", c)
        self.assertIn("STABLE", c)
        self.assertNotRegex(c, r"(?i)\b(UPDATE|DELETE|DROP|TRUNCATE|ALTER)\b")
        self.assertEqual(len(re.findall(r"INSERT INTO", c)), 1)                         # only the schema version row
        self.assertNotRegex(c, r"(?i)\b(user_id|template_id|idem_key|input_key|output_key|worker_id)\b")   # no job identity leaves the function
        self.assertIn("REVOKE ALL ON FUNCTION public.gpu_demand() FROM PUBLIC", c)
        self.assertIn("GRANT EXECUTE ON FUNCTION public.gpu_demand() TO mytrend_controller", c)
        self.assertNotRegex(c, r"(?i)pg_net|pg_cron|CREATE EXTENSION|password")

    def test_version_9_and_a_data_free_rollback(self):
        self.assertIn("mytrend_schema_version (version) VALUES (9)", self.CODE)
        self.assertIn("WHERE version = 9", self.RB)
        self.assertNotRegex(re.sub(r"--[^\n]*", "", self.RB), r"(?i)DROP TABLE|TRUNCATE|DROP ROLE")


class TestMigration012(unittest.TestCase):
    SQL = open(os.path.join(ROOT, "infra", "sql", "012_gpu_claim_gate.sql"), encoding="utf-8").read()
    RB = open(os.path.join(ROOT, "infra", "sql", "rollback", "012_gpu_claim_gate_rollback.sql"), encoding="utf-8").read()
    CODE = re.sub(r"--[^\n]*", "", SQL)

    def test_it_changes_no_job_data_and_no_job_function(self):
        c = self.CODE
        self.assertNotRegex(c, r"(?i)\b(UPDATE|INSERT INTO|DELETE FROM)\s+public\.jobs\b")
        self.assertNotRegex(c, r"(?i)CREATE OR REPLACE FUNCTION public\.mytrend_")
        self.assertNotRegex(c, r"(?i)pg_net|pg_cron|CREATE EXTENSION|password|DROP TABLE|TRUNCATE")

    def test_the_gate_is_void_unless_gate_lease_and_session_all_agree(self):
        m = re.search(r"FUNCTION public\.gpu_claims_blocked\(\).*?\$\$;", self.CODE, re.S).group(0)
        for part in ("g.blocked_until > public.mytrend_now()", "l.lease_until > public.mytrend_now()", "l.fencing_token = g.fencing_token", "l.holder = g.holder",
                     "s.fencing_token = g.fencing_token", "('draining', 'stopping')"):
            self.assertIn(part, m)

    def test_writers_check_the_lease_and_the_stop_counts_jobs_in_its_own_transaction(self):
        for name in ("gpu_begin_drain", "gpu_hold_gate", "gpu_stop_if_idle"):
            m = re.search(r"FUNCTION public\.%s\(.*?\nEND \$\$;" % name, self.CODE, re.S).group(0)
            self.assertIn("gpu_lease_ok(", m, name)
            self.assertIn("SECURITY DEFINER SET search_path = public, pg_temp", m, name)
        m = re.search(r"FUNCTION public\.gpu_stop_if_idle\(.*?\nEND \$\$;", self.CODE, re.S).group(0)
        self.assertIn("FROM public.jobs", m)
        self.assertIn("'busy'", m)
        self.assertIn("gate_not_held", m)

    def test_privileges_the_worker_may_only_ask(self):
        c = self.CODE
        self.assertIn("GRANT EXECUTE ON FUNCTION public.gpu_claims_blocked() TO mytrend_worker", c)
        self.assertEqual(len(re.findall(r"TO mytrend_worker", c)), 1)
        self.assertNotRegex(c, r"GRANT\s+(SELECT|INSERT|UPDATE|DELETE|ALL)\b[^;]*TO\s+mytrend_(worker|controller)")
        self.assertIn("REVOKE ALL ON TABLE public.gpu_claim_gate FROM mytrend_worker", c)
        self.assertIn("ENABLE ROW LEVEL SECURITY", c)

    def test_version_10_and_a_rollback_that_warns_about_the_worker_setting(self):
        self.assertIn("mytrend_schema_version (version) VALUES (10)", self.CODE)
        self.assertIn("WHERE version = 10", self.RB)
        self.assertIn("GPU_CLAIM_GATE_ENABLED", self.RB)
        self.assertNotRegex(re.sub(r"--[^\n]*", "", self.RB), r"(?i)jobs|DROP ROLE|TRUNCATE")


def _read(*parts):
    return open(os.path.join(ROOT, "infra", "sql", *parts), encoding="utf-8").read()


def _fn(sql, name):
    """One CREATE OR REPLACE FUNCTION public.<name>( ... $$; with comments removed and whitespace collapsed (to compare bodies)."""
    m = re.search(r"CREATE OR REPLACE FUNCTION public\.%s\(.*?\$\$;" % name, sql, re.S)
    assert m, name
    return re.sub(r"\s+", " ", re.sub(r"--[^\n]*", "", m.group(0))).strip()


S010, S012, S013, S014 = (_read(n) for n in ("010_gpu_controller.sql", "012_gpu_claim_gate.sql", "013_gpu_pause.sql", "014_gpu_ready_gate.sql"))
R013, R014 = _read("rollback", "013_gpu_pause_rollback.sql"), _read("rollback", "014_gpu_ready_gate_rollback.sql")


def _code(s):
    return re.sub(r"--[^\n]*", "", s)


class TestMigration013(unittest.TestCase):
    def test_no_default_pause_no_job_data_no_outside_call(self):
        c = _code(S013)
        self.assertRegex(c, r"paused\s+boolean NOT NULL DEFAULT false")
        self.assertIn("INSERT INTO public.gpu_pause (id) VALUES (1) ON CONFLICT DO NOTHING", c)
        self.assertNotRegex(c, r"(?i)\b(UPDATE|INSERT INTO|DELETE FROM)\s+public\.jobs\b|pg_net|pg_cron|CREATE EXTENSION|password|DROP TABLE|TRUNCATE")

    def test_only_gpu_clear_pause_sets_paused_false_and_no_application_role_may_run_it(self):
        c = _code(S013)
        self.assertEqual(len(re.findall(r"paused\s*=\s*false", c)), 1)
        self.assertIn("paused = false", _fn(S013, "gpu_clear_pause"))
        self.assertIn("IF r.proname <> 'gpu_clear_pause' THEN EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO mytrend_controller'", c)
        self.assertIn("REVOKE ALL ON FUNCTION %s FROM mytrend_controller", c)
        self.assertNotRegex(c, r"GRANT\s+(SELECT|INSERT|UPDATE|DELETE|ALL)\b[^;]*TO\s+mytrend_")
        self.assertIn("ENABLE ROW LEVEL SECURITY", c)
        self.assertNotRegex(c, r"GRANT[^;]*TO mytrend_worker")

    def test_every_function_is_security_definer_with_a_fixed_search_path_and_the_writers_check_the_lease(self):
        for n in ("gpu_set_pause", "gpu_pause_state", "gpu_clear_pause", "gpu_open_session"):
            self.assertIn("SECURITY DEFINER SET search_path = public, pg_temp", _fn(S013, n), n)
        self.assertIn("gpu_lease_ok(", _fn(S013, "gpu_set_pause"))
        m = _fn(S013, "gpu_clear_pause")
        for part in ("note_required", "not_paused", "session_open", "baseline_session_id"):
            self.assertIn(part, m)

    def test_open_session_is_the_010_body_plus_exactly_the_pause_check(self):
        body = _fn(S013, "gpu_open_session")
        check = "IF (SELECT paused FROM public.gpu_pause WHERE id = 1) IS NOT FALSE THEN RETURN jsonb_build_object('ok', false, 'reason', 'paused'); END IF;"
        self.assertIn(check, body)
        self.assertEqual(body.replace(check + " ", "", 1), _fn(S010, "gpu_open_session"))

    def test_version_11_and_the_rollback_restores_the_010_body_and_refuses_while_014_is_applied(self):
        self.assertIn("mytrend_schema_version (version) VALUES (11)", _code(S013))
        self.assertEqual(_fn(R013, "gpu_open_session"), _fn(S010, "gpu_open_session"))
        self.assertIn("WHERE version = 12", R013)
        self.assertIn("RAISE EXCEPTION", R013)
        self.assertIn("DELETE FROM public.mytrend_schema_version WHERE version = 11", R013)
        self.assertNotRegex(_code(R013), r"(?i)jobs|DROP ROLE|TRUNCATE")


class TestMigration014(unittest.TestCase):
    def test_no_outside_call_no_job_data_change_and_idempotent_objects(self):
        c = _code(S014)
        self.assertNotRegex(c, r"(?i)\b(INSERT INTO|DELETE FROM)\s+public\.jobs\b|pg_net|pg_cron|CREATE EXTENSION|password|DROP TABLE|TRUNCATE")
        self.assertIn("ADD COLUMN IF NOT EXISTS ready_evidence jsonb", c)
        self.assertEqual(len(re.findall(r"DROP TRIGGER IF EXISTS", c)), 2)

    def test_the_claims_blocked_function_keeps_the_012_condition_verbatim(self):
        m012 = _fn(S012, "gpu_claims_blocked")
        m014 = _fn(S014, "gpu_claims_blocked")
        inner = re.search(r"AS \$\$ (.*) \$\$;", m012).group(1)
        self.assertIn(inner, m014)
        self.assertIn("OR EXISTS (SELECT 1 FROM public.gpu_session s WHERE s.state NOT IN ('ended', 'abandoned') AND s.ready_at IS NULL)", m014)
        self.assertEqual(_fn(R014, "gpu_claims_blocked"), m012)

    def test_set_session_state_is_the_010_body_plus_exactly_the_mark_ready_check(self):
        body = _fn(S014, "gpu_set_session_state")
        check = "IF p_new = 'active' AND s.ready_at IS NULL THEN RETURN jsonb_build_object('ok', false, 'reason', 'use_mark_ready'); END IF;"
        self.assertIn(check, body)
        self.assertEqual(body.replace(check + " ", "", 1), _fn(S010, "gpu_set_session_state"))
        self.assertEqual(_fn(R014, "gpu_set_session_state"), _fn(S010, "gpu_set_session_state"))

    def test_open_session_is_the_013_body_plus_exactly_the_guard_check(self):
        body = _fn(S014, "gpu_open_session")
        check = "IF NOT public.gpu_gate_guard_ok() THEN RETURN jsonb_build_object('ok', false, 'reason', 'guard_missing'); END IF;"
        self.assertIn(check, body)
        self.assertEqual(body.replace(check + " ", "", 1), _fn(S013, "gpu_open_session"))
        self.assertEqual(_fn(R014, "gpu_open_session"), _fn(S013, "gpu_open_session"))

    def test_mark_ready_checks_everything_and_only_the_controller_may_call_it(self):
        m = _fn(S014, "gpu_mark_ready")
        for part in ("gpu_lease_ok(", "recovered_fencing", "gpu_gate_guard_ok()", "'paused'", "not_owner", "bad_transition", "action_pending", "bad_evidence", "ready_evidence = p_evidence"):
            self.assertIn(part, m)
        self.assertIn("SECURITY DEFINER SET search_path = public, pg_temp", m)
        c = _code(S014)
        self.assertIn("IF r.proname IN ('gpu_mark_ready', 'gpu_gate_guard_ok', 'gpu_set_session_state', 'gpu_open_session', 'gpu_claims_blocked') THEN EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO mytrend_controller'", c)
        self.assertEqual(len(re.findall(r"TO mytrend_worker", c)), 1)                                      # only gpu_claims_blocked, as in 012
        self.assertIn("r.proname = 'gpu_claims_blocked' THEN EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO mytrend_worker'", c)
        self.assertIn("('gpu_mark_ready', 'gpu_gate_guard_ok', 'gpu_session_ready_guard', 'mytrend_jobs_gpu_claim_guard') AND EXISTS", c)
        self.assertNotRegex(c, r"GRANT\s+(SELECT|INSERT|UPDATE|DELETE|ALL)\b[^;]*TO\s+mytrend_")

    def test_the_triggers_raise_the_documented_sqlstates(self):
        self.assertEqual(len(re.findall(r"ERRCODE = 'MT002'", S014)), 5)
        self.assertIn("ERRCODE = 'MT001'", S014)
        self.assertIn("WHEN (OLD.state = 'queued' AND NEW.state = 'processing')", S014)
        self.assertIn("BEFORE UPDATE OF state ON public.jobs", S014)

    def test_version_12_and_a_rollback_that_removes_exactly_what_014_added(self):
        self.assertIn("mytrend_schema_version (version) VALUES (12)", _code(S014))
        r = _code(R014)
        for part in ("DROP TRIGGER IF EXISTS mytrend_jobs_gpu_claim_guard ON public.jobs", "DROP TRIGGER IF EXISTS gpu_session_ready_guard ON public.gpu_session", "gpu_mark_ready(text, bigint, bigint, jsonb)",
                     "DROP COLUMN", "WHERE version = 12"):
            self.assertIn(part, r)
        self.assertNotRegex(r, r"(?i)DROP TABLE|TRUNCATE|DROP ROLE|\b(UPDATE|DELETE FROM|INSERT INTO)\s+public\.jobs\b")
        self.assertIn("GPU_CLAIM_GATE_ENABLED", R014)


if __name__ == "__main__":
    unittest.main()
