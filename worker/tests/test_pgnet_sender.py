"""The production sender (infra/sql/004_pg_net_dispatch.sql, 005_pg_net_schedule.sql) against STAND-INS for pg_net, Vault and the platform's answers, inside a THROWAWAY
PostgreSQL 16 (scripts/run_pg_tests.py). IMPORTANT LIMIT: the stand-ins (net.http_post, net._http_response, vault.decrypted_secrets) are written from memory of pg_net and
Supabase Vault (UNVERIFIED). These tests prove the logic of OUR function (disabled by default, auto-pause, secret handling, error handling, the insert trigger); they do NOT prove
that the real extensions behave the same. pg_cron is not available locally, so 005's schedule is only checked as text. RunPod and Supabase are never contacted."""
import os
import unittest

from worker.tests.pg_common import LIM, jid

ADMIN = os.environ.get("MYTREND_TEST_PG_ADMIN_DSN")
WORKER = os.environ.get("MYTREND_TEST_PG_WORKER_DSN")
DISPATCH = os.environ.get("MYTREND_TEST_PG_DISPATCH_DSN")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
KEY = "rpa_STANDIN_KEY_not_a_real_secret_123"
EP = "abcd1234efgh"

STANDINS = """
CREATE SCHEMA IF NOT EXISTS net;
CREATE TABLE IF NOT EXISTS net.calls (id bigserial PRIMARY KEY, url text, body jsonb, headers jsonb, timeout_ms integer);
CREATE TABLE IF NOT EXISTS net._http_response (id bigint PRIMARY KEY, status_code integer, content_type text, headers jsonb, content text, timed_out boolean, error_msg text,
                                               created timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS net.fail_for (job_id text);
CREATE OR REPLACE FUNCTION net.http_post(url text, body jsonb DEFAULT '{}'::jsonb, params jsonb DEFAULT '{}'::jsonb,
                                         headers jsonb DEFAULT '{"Content-Type": "application/json"}'::jsonb, timeout_milliseconds integer DEFAULT 5000) RETURNS bigint
  LANGUAGE plpgsql AS $$
DECLARE i bigint;
BEGIN
  IF EXISTS (SELECT 1 FROM net.fail_for f WHERE f.job_id = body->'input'->>'job_id') THEN
    RAISE EXCEPTION 'stand-in failure that echoes the secret: %', headers->>'Authorization';
  END IF;
  INSERT INTO net.calls (url, body, headers, timeout_ms) VALUES (url, body, headers, timeout_milliseconds) RETURNING id INTO i;
  RETURN i;
END $$;
CREATE SCHEMA IF NOT EXISTS vault;
CREATE TABLE IF NOT EXISTS vault.decrypted_secrets (name text PRIMARY KEY, decrypted_secret text);
"""


def admin():
    import psycopg
    from psycopg.rows import dict_row
    return psycopg.connect(ADMIN, autocommit=True, row_factory=dict_row)


@unittest.skipUnless(ADMIN and WORKER and DISPATCH, "set the MYTREND_TEST_PG_*_DSN variables (scripts/run_pg_tests.py does it)")
class SenderCase(unittest.TestCase):
    def setUp(self):
        from worker.store_pg import PostgresJobStore
        self.adm = admin()
        self.addCleanup(self.adm.close)
        self.notices = []
        self.adm.add_notice_handler(lambda d: self.notices.append(d.message_primary or ""))
        self.adm.execute(STANDINS)
        with open(os.path.join(REPO, "infra", "sql", "004_pg_net_dispatch.sql"), encoding="utf-8") as fh:
            self.sql004 = fh.read()
        self.adm.execute(self.sql004)
        self.adm.execute("TRUNCATE public.jobs")
        self.adm.execute("TRUNCATE net.calls, net._http_response, net.fail_for")
        self.adm.execute("DELETE FROM vault.decrypted_secrets")
        self.adm.execute("DROP TRIGGER IF EXISTS mytrend_dispatch_on_insert ON public.jobs")
        self.adm.execute("INSERT INTO vault.decrypted_secrets VALUES ('runpod_api_key', %s), ('runpod_endpoint_id', %s)", (KEY, EP))
        self.adm.execute("UPDATE public.mytrend_dispatch_control SET enabled = false, paused_reason = 'not enabled yet', base_url = 'https://api.runpod.ai/v2', per_sweep = 20, "
                         "max_attempts = 2, max_job_age_s = 86400, base_delay_s = 120, max_dispatches = 4 WHERE id = 1")
        self.store = PostgresJobStore(WORKER, LIM)
        self.addCleanup(self.store.close)
        self.addCleanup(lambda: self.adm.execute("DROP TRIGGER IF EXISTS mytrend_dispatch_on_insert ON public.jobs"))

    def enable(self, **cols):
        sets = ", ".join(["enabled = true", "paused_reason = NULL"] + ["%s = %%s" % c for c in cols])
        self.adm.execute("UPDATE public.mytrend_dispatch_control SET " + sets + " WHERE id = 1", tuple(cols.values()))

    def mk(self, n):
        return self.store.create(jid(n), "u%d" % n, "t_occ", "idem-%d" % n, "uploads/%s.jpg" % jid(n))

    def send(self):
        return self.adm.execute("SELECT public.mytrend_dispatch_via_pg_net() AS n").fetchone()["n"]

    def calls(self):
        return self.adm.execute("SELECT * FROM net.calls ORDER BY id").fetchall()

    def ctl(self):
        return self.adm.execute("SELECT * FROM public.mytrend_dispatch_control WHERE id = 1").fetchone()

    def row(self, n):
        return self.adm.execute("SELECT * FROM public.jobs WHERE id = %s", (jid(n),)).fetchone()


class TestStagedAndPrivate(SenderCase):
    def test_applies_twice_starts_disabled_and_records_version_3(self):
        self.adm.execute(self.sql004)
        c = self.ctl()
        self.assertEqual((c["enabled"], c["base_url"], c["max_attempts"], c["base_delay_s"], c["max_dispatches"], c["per_sweep"]),
                         (False, "https://api.runpod.ai/v2", 2, 120.0, 4, 20))
        self.assertIn(3, [r["version"] for r in self.adm.execute("SELECT version FROM public.mytrend_schema_version").fetchall()])

    def test_a_fresh_install_starts_disabled_and_a_call_sends_nothing(self):
        self.adm.execute("DROP TABLE public.mytrend_dispatch_control")                                # a brand-new database: no control row yet
        self.adm.execute(self.sql004)
        c = self.ctl()
        self.assertEqual((c["enabled"], c["paused_reason"]), (False, "not enabled yet"))
        self.mk(1)
        self.assertEqual(self.send(), 0)
        self.assertEqual(self.calls(), [])

    def test_004_alone_sends_nothing_and_schedules_nothing(self):
        text = self.sql004
        self.assertNotIn("cron.schedule", text)
        self.assertNotIn("CREATE TRIGGER mytrend_dispatch_on_insert", text)                           # no trigger on the jobs table (the one on the control row only records the resume moment)
        self.assertNotIn("ON public.jobs FOR EACH STATEMENT", text)
        self.assertNotIn("CREATE EXTENSION", text)
        self.assertIn("UNTESTED", text)
        self.assertIn("STAND-INS", text)
        self.mk(1)
        self.assertEqual(self.adm.execute("SELECT count(*) AS c FROM pg_trigger WHERE tgname = 'mytrend_dispatch_on_insert'").fetchone()["c"], 0)
        self.assertEqual(self.calls(), [])

    def test_005_is_marked_untested_stages_the_switch_and_holds_no_secret(self):
        with open(os.path.join(REPO, "infra", "sql", "005_pg_net_schedule.sql"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("NOT applied or tested", text)
        self.assertIn("cron.schedule('mytrend-dispatch'", text)
        self.assertIn("mytrend_dispatch_via_pg_net()", text)
        self.assertIn("AFTER INSERT ON public.jobs FOR EACH STATEMENT", text)
        self.assertIn("mytrend_dispatch_control SET enabled = true", text)                       # the owner's explicit switch is documented there
        for secret in (KEY, "rpa_"):                                                                  # the function legitimately builds 'Bearer ' || key from Vault; no literal key anywhere
            self.assertNotIn(secret, text + self.sql004)

    def test_only_the_owner_can_run_the_sender_and_nobody_else_can_read_the_control_row(self):
        import psycopg
        for dsn in (WORKER, DISPATCH):
            c = psycopg.connect(dsn, autocommit=True)
            self.addCleanup(c.close)
            for stmt in ("SELECT public.mytrend_dispatch_via_pg_net()", "SELECT public.mytrend_dispatch_pause('x')", "SELECT * FROM public.mytrend_dispatch_control",
                         "UPDATE public.mytrend_dispatch_control SET enabled = true", "SELECT * FROM net.calls", "SELECT * FROM vault.decrypted_secrets"):
                with self.subTest(stmt=stmt), self.assertRaises(psycopg.Error):
                    c.execute(stmt)
        self.adm.execute("DROP ROLE IF EXISTS mytrend_probe_s")
        self.adm.execute("CREATE ROLE mytrend_probe_s LOGIN PASSWORD 'probe-pw'")
        self.addCleanup(lambda: self.adm.execute("DROP ROLE IF EXISTS mytrend_probe_s"))
        c = psycopg.connect("postgresql://mytrend_probe_s:probe-pw@" + ADMIN.split("@", 1)[1], autocommit=True)
        self.addCleanup(c.close)
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            c.execute("SELECT public.mytrend_dispatch_via_pg_net()")

    def test_functions_are_security_definer_with_a_fixed_search_path(self):
        rows = self.adm.execute("SELECT proname, prosecdef, proconfig FROM pg_proc WHERE proname IN ('mytrend_dispatch_via_pg_net', 'mytrend_dispatch_pause', 'mytrend_dispatch_after_insert')").fetchall()
        self.assertEqual(len(rows), 3)
        for r in rows:
            self.assertTrue(r["prosecdef"], r["proname"])
            self.assertTrue(any("search_path=public, pg_temp" in c for c in (r["proconfig"] or [])), r["proname"])

    def test_base_url_must_be_https_and_well_formed(self):
        import psycopg
        for bad in ("http://api.runpod.ai/v2", "https://", "https://x y/z", "ftp://x/y", "https://host/path?x=1", "https://host/../x y", ""):
            with self.subTest(bad=bad), self.assertRaises(psycopg.errors.CheckViolation):
                self.adm.execute("UPDATE public.mytrend_dispatch_control SET base_url = %s", (bad,))
        self.adm.execute("UPDATE public.mytrend_dispatch_control SET base_url = 'https://abc.supabase.co/functions/v1/echo'")
        self.adm.execute("UPDATE public.mytrend_dispatch_control SET base_url = 'https://host.example:8443/v2'")


class TestSending(SenderCase):
    def test_disabled_sends_nothing_but_still_recovers_dead_workers(self):
        self.mk(1)
        self.mk(2)
        self.store.claim_job(jid(2), "wA")
        self.adm.execute("UPDATE public.jobs SET lease_until = 0 WHERE id = %s", (jid(2),))          # a dead worker's job
        self.assertEqual(self.send(), 0)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.row(2)["state"], "queued")                                              # the maintenance ran
        self.assertEqual(self.row(1)["dispatch_count"], 0)

    def test_enabled_sends_one_request_per_due_job_with_the_documented_shape(self):
        for n in (1, 2, 3):
            self.mk(n)
        self.enable()
        self.assertEqual(self.send(), 3)
        calls = self.calls()
        self.assertEqual(len(calls), 3)
        self.assertEqual({c["url"] for c in calls}, {"https://api.runpod.ai/v2/%s/run" % EP})
        self.assertEqual({c["body"]["input"]["job_id"] for c in calls}, {jid(1), jid(2), jid(3)})
        for c in calls:
            self.assertEqual(c["body"], {"input": {"job_id": c["body"]["input"]["job_id"]}})        # only the job id travels
            self.assertEqual(c["headers"], {"Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
            self.assertEqual(c["timeout_ms"], 10000)
        for n in (1, 2, 3):
            r = self.row(n)
            self.assertEqual(r["dispatch_count"], 1)
            self.assertRegex(r["dispatch_request_id"], r"^pgnet:\d+$")
        self.assertEqual({self.row(n)["dispatch_request_id"] for n in (1, 2, 3)}, {"pgnet:%d" % c["id"] for c in calls})

    def test_the_second_run_sends_nothing_new_and_the_per_sweep_limit_holds(self):
        for n in range(1, 6):
            self.mk(n)
        self.enable(per_sweep=2)
        self.assertEqual(self.send(), 2)
        self.assertEqual(self.send(), 2)
        self.assertEqual(self.send(), 1)
        self.assertEqual(self.send(), 0)                                                              # all five were sent once; backoff keeps them quiet
        self.assertEqual(len(self.calls()), 5)

    def test_the_lifetime_cap_comes_from_the_control_row(self):
        self.mk(1)
        self.enable(max_dispatches=1)
        self.assertEqual(self.send(), 1)
        self.adm.execute("UPDATE public.jobs SET dispatched_at = 1 WHERE id = %s", (jid(1),))         # as if the backoff had long passed
        self.assertEqual(self.send(), 0)                                                              # cap of 1 reached: not sent again ...
        self.assertEqual(self.row(1)["state"], "failed")                                              # ... and the maintenance ended the job
        self.assertEqual(self.row(1)["error_code"], "DISPATCH_FAILED")

    def test_a_pause_stops_everything_and_the_owner_can_pause_with_a_reason(self):
        self.mk(1)
        self.enable()
        self.adm.execute("SELECT public.mytrend_dispatch_pause('stopped for the test')")
        c = self.ctl()
        self.assertEqual((c["enabled"], c["paused_reason"]), (False, "stopped for the test"))
        self.assertEqual(self.send(), 0)
        self.assertEqual(self.calls(), [])
        self.adm.execute("SELECT public.mytrend_dispatch_pause(NULL)")
        self.assertEqual(self.ctl()["paused_reason"], "paused by the owner")


class TestSecretsAndAutoPause(SenderCase):
    def pause_case(self, setup, reason_part):
        self.adm.execute("TRUNCATE public.jobs")
        self.adm.execute("TRUNCATE net.calls")
        self.adm.execute("DELETE FROM vault.decrypted_secrets")
        self.adm.execute("INSERT INTO vault.decrypted_secrets VALUES ('runpod_api_key', %s), ('runpod_endpoint_id', %s)", (KEY, EP))
        setup()
        self.mk(1)
        self.enable()
        self.notices.clear()
        self.assertEqual(self.send(), 0)
        c = self.ctl()
        self.assertFalse(c["enabled"])
        self.assertIn(reason_part, c["paused_reason"])
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.row(1)["dispatch_count"], 0)                                            # nothing was spent
        self.assertTrue(self.notices)
        self.assertNotIn(KEY, " ".join(self.notices))

    def test_missing_or_malformed_secrets_pause_the_sender(self):
        ex = lambda q, *a: self.adm.execute(q, a)  # noqa: E731
        for label, setup in (("no key", lambda: ex("DELETE FROM vault.decrypted_secrets WHERE name = 'runpod_api_key'")),
                             ("no endpoint", lambda: ex("DELETE FROM vault.decrypted_secrets WHERE name = 'runpod_endpoint_id'")),
                             ("empty key", lambda: ex("UPDATE vault.decrypted_secrets SET decrypted_secret = '' WHERE name = 'runpod_api_key'")),
                             ("newline in key", lambda: ex("UPDATE vault.decrypted_secrets SET decrypted_secret = E'abc\\ndef' WHERE name = 'runpod_api_key'")),
                             ("endpoint with a slash", lambda: ex("UPDATE vault.decrypted_secrets SET decrypted_secret = 'abc/../x12345' WHERE name = 'runpod_endpoint_id'")),
                             ("endpoint too short", lambda: ex("UPDATE vault.decrypted_secrets SET decrypted_secret = 'abc' WHERE name = 'runpod_endpoint_id'")),
                             ("endpoint with spaces", lambda: ex("UPDATE vault.decrypted_secrets SET decrypted_secret = 'abcd 1234efgh' WHERE name = 'runpod_endpoint_id'"))):
            with self.subTest(label=label):
                self.pause_case(setup, "Vault secret")

    def respond(self, job, status, age="0 seconds", rid=None):
        call_id = int(self.row(job)["dispatch_request_id"].split(":")[1]) if rid is None else rid
        self.adm.execute("INSERT INTO net._http_response (id, status_code, created) VALUES (%s, %s, now() - %s::interval) ON CONFLICT (id) DO UPDATE SET status_code = EXCLUDED.status_code, "
                         "created = EXCLUDED.created", (call_id, status, age))

    def test_a_client_error_answer_from_the_platform_pauses_the_sender(self):
        for status in (400, 401, 403, 404, 422):
            with self.subTest(status=status):
                self.adm.execute("TRUNCATE public.jobs")
                self.adm.execute("TRUNCATE net.calls, net._http_response")
                self.mk(1)
                self.mk(2)
                self.enable(per_sweep=1)
                self.assertEqual(self.send(), 1)                                                      # job 1 goes out
                first = 1 if self.row(1)["dispatch_request_id"] else 2
                self.respond(first, status)
                self.notices.clear()
                self.assertEqual(self.send(), 0)                                                      # job 2 would be due, but the sender pauses itself
                c = self.ctl()
                self.assertFalse(c["enabled"])
                self.assertIn("client error", c["paused_reason"])
                self.assertEqual(len(self.calls()), 1)
                self.assertNotIn(KEY, " ".join(self.notices))

    def test_other_answers_old_answers_and_unknown_answers_do_not_pause(self):
        for label, status, age, known in (("200", 200, "0 seconds", True), ("202", 202, "0 seconds", True), ("429 rate limit", 429, "0 seconds", True),
                                          ("500", 500, "0 seconds", True), ("502", 502, "0 seconds", True), ("timed out (NULL)", None, "0 seconds", True),
                                          ("401 but 20 minutes old", 401, "20 minutes", True), ("401 for a request that is not ours", 401, "0 seconds", False)):
            with self.subTest(label=label):
                self.adm.execute("TRUNCATE public.jobs")
                self.adm.execute("TRUNCATE net.calls, net._http_response")
                self.mk(1)
                self.mk(2)
                self.enable(per_sweep=1)
                self.adm.execute("UPDATE public.mytrend_dispatch_control SET resumed_at = 1 WHERE id = 1")      # as if the sender had been on for a long time: only the 15-minute window protects now
                self.assertEqual(self.send(), 1)
                first = 1 if self.row(1)["dispatch_request_id"] else 2
                self.respond(first, status, age, rid=None if known else 999999)
                self.assertEqual(self.send(), 1)                                                      # keeps going
                self.assertTrue(self.ctl()["enabled"])

    def test_a_failure_to_queue_one_request_gives_its_dispatch_back_and_never_leaks_the_key(self):
        for n in (1, 2, 3):
            self.mk(n)
        self.adm.execute("INSERT INTO net.fail_for VALUES (%s)", (jid(2),))
        self.enable()
        self.notices.clear()
        self.assertEqual(self.send(), 2)                                                              # the other two still went out
        self.assertEqual({c["body"]["input"]["job_id"] for c in self.calls()}, {jid(1), jid(3)})
        r = self.row(2)
        self.assertEqual((r["dispatch_count"], r["dispatched_at"], r["dispatch_request_id"]), (0, None, None))   # given back
        text = " ".join(self.notices)
        self.assertIn("could not be queued", text)
        self.assertIn("sqlstate", text)
        self.assertNotIn(KEY, text)                                                                   # the stand-in's error message DID echo it; ours must not
        self.assertNotIn("echoes", text)
        self.assertTrue(self.ctl()["enabled"])
        self.adm.execute("TRUNCATE net.fail_for")
        self.assertEqual(self.send(), 1)                                                              # the given-back job is due again at once

    def test_a_pause_does_not_lose_the_recorded_state_of_other_jobs(self):
        self.mk(1)
        self.enable()
        self.assertEqual(self.send(), 1)
        self.respond(1, 401)
        self.assertEqual(self.send(), 0)
        r = self.row(1)
        self.assertEqual((r["state"], r["dispatch_count"]), ("queued", 1))                            # untouched: nothing was released or failed by the pause


class TestResumeAfterAutoPause(SenderCase):
    def respond(self, job, status, age="0 seconds"):
        call_id = int(self.row(job)["dispatch_request_id"].split(":")[1])
        self.adm.execute("INSERT INTO net._http_response (id, status_code, created) VALUES (%s, %s, now() - %s::interval) ON CONFLICT (id) DO UPDATE SET status_code = EXCLUDED.status_code, "
                         "created = EXCLUDED.created", (call_id, status, age))

    def paused_by_a_401(self):
        self.mk(1)
        self.enable(per_sweep=1)
        self.assertEqual(self.send(), 1)
        self.respond(1, 401)                                                                          # the platform refuses job 1's request (an answer AFTER the sender was enabled)
        self.assertEqual(self.send(), 0)
        self.assertFalse(self.ctl()["enabled"])

    def test_after_the_owner_resumes_old_answers_do_not_pause_it_again(self):
        self.paused_by_a_401()
        self.mk(2)                                                                                    # a new job is waiting; job 1 is still queued and still linked to the old 401
        self.adm.execute("UPDATE public.mytrend_dispatch_control SET enabled = true, paused_reason = NULL WHERE id = 1")      # the owner fixed the cause and resumes (a plain UPDATE)
        self.assertEqual(self.send(), 1)                                                              # job 2 goes out: NOT paused again by the stale answer
        self.assertTrue(self.ctl()["enabled"])
        self.assertEqual(self.row(2)["dispatch_count"], 1)

    def test_a_new_client_error_after_the_resume_pauses_it_again(self):
        self.paused_by_a_401()
        self.mk(2)
        self.adm.execute("UPDATE public.mytrend_dispatch_control SET enabled = true, paused_reason = NULL WHERE id = 1")
        self.assertEqual(self.send(), 1)
        self.respond(2, 403)                                                                          # fresh answer, after the resume
        self.assertEqual(self.send(), 0)
        c = self.ctl()
        self.assertFalse(c["enabled"])
        self.assertIn("client error", c["paused_reason"])

    def test_resumed_at_changes_only_when_enabled_goes_from_false_to_true(self):
        self.assertIsNone(self.ctl()["resumed_at"] if self.ctl()["resumed_at"] is None else None)    # tolerate rows resumed by earlier tests: only compare transitions below
        self.adm.execute("UPDATE public.mytrend_dispatch_control SET resumed_at = NULL WHERE id = 1")
        self.enable()
        first = self.ctl()["resumed_at"]
        self.assertIsNotNone(first)
        self.adm.execute("UPDATE public.mytrend_dispatch_control SET per_sweep = 7 WHERE id = 1")      # still enabled: no change
        self.assertEqual(self.ctl()["resumed_at"], first)
        self.adm.execute("SELECT public.mytrend_dispatch_pause('x')")                                  # pausing: no change
        self.assertEqual(self.ctl()["resumed_at"], first)
        self.adm.execute("UPDATE public.mytrend_dispatch_control SET enabled = true, paused_reason = NULL WHERE id = 1")
        self.assertGreater(self.ctl()["resumed_at"], first)                                           # false -> true again: a new moment

    def test_a_fresh_install_has_no_resume_moment_and_the_column_is_added_to_an_older_table(self):
        self.adm.execute("DROP TABLE public.mytrend_dispatch_control")
        self.adm.execute("CREATE TABLE public.mytrend_dispatch_control (id integer PRIMARY KEY CHECK (id = 1), enabled boolean NOT NULL DEFAULT false, paused_reason text, updated_at double precision, "
                         "base_url text NOT NULL DEFAULT 'https://api.runpod.ai/v2', max_attempts integer NOT NULL DEFAULT 2, max_job_age_s double precision NOT NULL DEFAULT 86400, "
                         "base_delay_s double precision NOT NULL DEFAULT 120, max_dispatches integer NOT NULL DEFAULT 4, per_sweep integer NOT NULL DEFAULT 20)")      # the table as 004 first made it
        self.adm.execute("INSERT INTO public.mytrend_dispatch_control (id) VALUES (1)")
        self.adm.execute(self.sql004)                                                                  # re-applying 004 upgrades it
        self.assertIn("resumed_at", self.ctl())


class TestInsertTrigger(SenderCase):
    TRIGGER = "CREATE TRIGGER mytrend_dispatch_on_insert AFTER INSERT ON public.jobs FOR EACH STATEMENT EXECUTE FUNCTION public.mytrend_dispatch_after_insert()"

    def test_a_new_job_is_sent_right_after_the_insert_when_enabled(self):
        self.adm.execute(self.TRIGGER)
        self.enable()
        self.assertEqual(self.calls(), [])
        self.mk(1)                                                                                    # inserted by the WORKER role: the trigger function runs as the owner
        calls = self.calls()
        self.assertEqual([c["body"]["input"]["job_id"] for c in calls], [jid(1)])
        self.assertEqual(self.row(1)["dispatch_count"], 1)

    def test_when_disabled_the_trigger_sends_nothing(self):
        self.adm.execute(self.TRIGGER)
        self.mk(1)
        self.assertEqual(self.calls(), [])

    def test_a_failing_sender_never_makes_the_insert_fail(self):
        self.adm.execute(self.TRIGGER)
        self.enable()
        self.adm.execute("DROP TABLE net._http_response")                                             # the sender will now raise inside the trigger
        try:
            self.assertEqual(self.mk(1), (jid(1), True))                                              # inserted by the WORKER role: the insert succeeds
            self.assertEqual(self.row(1)["state"], "queued")
            self.notices.clear()                                                                       # and the warning is seen on the admin connection when the admin inserts
            self.adm.execute("INSERT INTO public.jobs (id, user_id, template_id, idem_key, state, created_at, updated_at) VALUES (%s, 'u9', 't_occ', 'idem-9', 'queued', public.mytrend_now(), public.mytrend_now())", (jid(9),))
            self.assertEqual(self.row(9)["state"], "queued")
            self.assertIn("on insert failed", " ".join(self.notices))
            self.assertNotIn(KEY, " ".join(self.notices))
        finally:
            self.adm.execute("CREATE TABLE net._http_response (id bigint PRIMARY KEY, status_code integer, content_type text, headers jsonb, content text, timed_out boolean, "
                             "error_msg text, created timestamptz NOT NULL DEFAULT now())")


if __name__ == "__main__":
    unittest.main()
