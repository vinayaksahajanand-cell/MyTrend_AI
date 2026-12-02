"""docs/SUPABASE_VERIFICATION_RUNBOOK.md: the document's structure (always on) and every SQL block marked `local`, executed against STAND-INS for pg_net and Vault in a scratch database
(needs the throwaway Postgres: scripts/run_pg_tests.py). This validates the SQL you are asked to paste and the stated "Expect" results LOCALLY; it proves nothing about the real Supabase
extensions, which is the purpose of running the runbook. RunPod and Supabase are never contacted."""
import os
import re
import unittest

ADMIN = os.environ.get("MYTREND_TEST_PG_ADMIN_DSN")
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
RUNBOOK = os.path.join(REPO, "docs", "SUPABASE_VERIFICATION_RUNBOOK.md")
DUMMY = "dummykey0123456789abcdefghijklmn"
REF = "abcdefgh"

STANDINS = """
create schema net;
create table net.calls (id bigserial primary key, url text, body jsonb, headers jsonb, timeout_ms integer);
create table net._http_response (id bigint primary key, status_code integer, content_type text, headers jsonb, content text, timed_out boolean, error_msg text, created timestamptz not null default now());
create function net.http_post(url text, body jsonb default '{}'::jsonb, params jsonb default '{}'::jsonb, headers jsonb default '{"Content-Type": "application/json"}'::jsonb, timeout_milliseconds integer default 5000)
  returns bigint language plpgsql as $$ declare i bigint; begin insert into net.calls(url, body, headers, timeout_ms) values (url, body, headers, timeout_milliseconds) returning id into i; return i; end $$;
create schema vault;
create table vault.secrets (id uuid primary key default gen_random_uuid(), name text unique, secret text not null, description text);
create view vault.decrypted_secrets as select id, name, description, secret as decrypted_secret from vault.secrets;
create function vault.create_secret(new_secret text, new_name text default null, new_description text default '') returns uuid language sql as
  $$ insert into vault.secrets (secret, name, description) values (new_secret, new_name, new_description) returning id $$;
create function vault.update_secret(secret_id uuid, new_secret text default null, new_name text default null, new_description text default null) returns void language sql as
  $$ update vault.secrets set secret = coalesce(new_secret, secret), name = coalesce(new_name, name), description = coalesce(new_description, description) where id = secret_id $$;
"""


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def blocks():
    text = read(RUNBOOK).replace("\r\n", "\n")
    return re.findall(r"```sql\n-- @(\S+) (\S+)\n(.*?)```", text, re.S)


def statements(body):
    no_comments = "\n".join(re.sub(r"--[^\n]*", "", line) for line in body.split("\n"))
    return [x.strip() for x in no_comments.split(";") if x.strip()]


class TestRunbookStructure(unittest.TestCase):
    def setUp(self):
        self.text = read(RUNBOOK)

    def test_it_says_clearly_that_it_was_not_run_and_that_nothing_real_is_used(self):
        for phrase in ("NOT RUN", "Dummy secrets only", "RunPod is never contacted", "Never paste a secret into the chat", "separate Supabase project", "throw-away Supabase project"):
            self.assertIn(phrase, self.text.replace("new, separate project", "separate Supabase project"), phrase)

    def test_every_step_v1_to_v9_has_a_heading_and_a_result_row(self):
        for n in range(1, 10):
            self.assertRegex(self.text, r"(?m)^### V%d\. " % n)
            self.assertRegex(self.text, r"(?m)^\| V%d \| " % n)
        self.assertIn("## 6. Result sheet", self.text)

    def test_every_marked_block_has_a_known_id_and_mode_and_the_expected_ones_exist(self):
        found = blocks()
        ids = [b[0] for b in found]
        self.assertEqual(len(ids), len(set(ids)))
        for _id, mode, _body in found:
            self.assertIn(mode, ("local", "local-syntax", "real-only"))
        for needed in ("V1", "V2", "V3", "V4a", "V4b", "V4c", "V5a", "V5b", "V5c", "V6a", "V6b", "V7a", "V7b", "V7c", "V8a", "V8b", "V9a", "V9b", "V9c", "C"):
            self.assertIn(needed, ids)
        self.assertEqual({i for i, m, _b in found if m == "real-only"}, {"V7a", "V7b", "V8b", "V9a"})      # the blocks that need the real cron / pg_net settings

    def test_only_placeholders_and_no_secret_like_strings(self):
        self.assertIn("<DUMMY_KEY>", self.text)
        self.assertIn("YOUR-PROJECT-REF", self.text)
        self.assertIsNone(re.search(r"rpa_[A-Za-z0-9]{8,}", self.text))
        self.assertIsNone(re.search(r"[0-9a-f]{40,}", self.text))
        self.assertNotIn("api.runpod.ai/v2/", self.text.replace("https://api.runpod.ai/v2'", ""))        # only the base URL value, never a full endpoint URL with an id

    def test_files_it_refers_to_exist(self):
        for rel in ("infra/sql/001_jobs.sql", "infra/sql/003_dispatch.sql", "infra/sql/004_pg_net_dispatch.sql", "infra/sql/005_pg_net_schedule.sql", "infra/supabase/functions/echo/index.ts",
                    "docs/DISPATCH_DESIGN.md"):
            self.assertIn(rel, self.text)
            self.assertTrue(os.path.exists(os.path.join(REPO, *rel.split("/"))), rel)

    def test_the_v3_block_checks_every_assumption_004_makes(self):
        v3 = [b for b in blocks() if b[0] == "V3"][0][2]
        sql004 = read(os.path.join(REPO, "infra", "sql", "004_pg_net_dispatch.sql"))
        for arg in ("url", "body", "headers", "timeout_milliseconds"):
            self.assertIn("'%s'" % arg, v3)
            self.assertIn("%s :=" % arg, sql004)                                                          # 004 really uses that named argument
        for col in ("id", "status_code", "created", "content"):
            self.assertIn("('%s'" % col, v3)
        for col in ("name", "decrypted_secret"):
            self.assertIn("('%s')" % col, v3)
        self.assertIn("_http_response", sql004)
        self.assertIn("decrypted_secrets", sql004)

    def test_the_echo_function_and_the_runbook_agree_on_the_url_shape_and_the_key_rule(self):
        ts = read(os.path.join(REPO, "infra", "supabase", "functions", "echo", "index.ts"))
        self.assertIn('endsWith("/run")', ts)
        self.assertIn("ECHO_EXPECTED_KEY", ts)
        self.assertIn("ECHO_EXPECTED_KEY", self.text)
        self.assertNotIn("console.log(auth", ts)
        self.assertNotIn("${expected}`)", ts.replace("auth !== `Bearer ${expected}`", ""))


@unittest.skipUnless(ADMIN, "set MYTREND_TEST_PG_ADMIN_DSN (scripts/run_pg_tests.py does it)")
class TestRunbookSqlAgainstStandIns(unittest.TestCase):
    TEMPLATE = "runbook_tpl"

    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.base = ADMIN.rsplit("/", 1)[0]
        with psycopg.connect(ADMIN, autocommit=True) as c:
            c.execute("DROP DATABASE IF EXISTS %s WITH (FORCE)" % cls.TEMPLATE)
            c.execute("CREATE DATABASE " + cls.TEMPLATE)
        with psycopg.connect(cls.base + "/" + cls.TEMPLATE, autocommit=True) as c:
            for f in ("001_jobs.sql", "003_dispatch.sql", "004_pg_net_dispatch.sql"):
                c.execute(read(os.path.join(REPO, "infra", "sql", f)))
            c.execute(STANDINS)
        cls.counter = 0

    @classmethod
    def tearDownClass(cls):
        import psycopg
        with psycopg.connect(ADMIN, autocommit=True) as c:
            c.execute("DROP DATABASE IF EXISTS %s WITH (FORCE)" % cls.TEMPLATE)

    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        type(self).counter += 1
        self.dbname = "rb_%d_%d" % (os.getpid(), self.counter)
        with psycopg.connect(ADMIN, autocommit=True) as c:
            c.execute("CREATE DATABASE %s TEMPLATE %s" % (self.dbname, self.TEMPLATE))
        self.conn = psycopg.connect(self.base + "/" + self.dbname, autocommit=True, row_factory=dict_row)
        self.addCleanup(self.drop)
        self.executed = set()

    def drop(self):
        import psycopg
        self.conn.close()
        with psycopg.connect(ADMIN, autocommit=True) as c:
            c.execute("DROP DATABASE IF EXISTS %s WITH (FORCE)" % self.dbname)

    def run_block(self, block_id):
        found = {b[0]: b for b in blocks()}
        _id, mode, body = found[block_id]
        self.assertIn(mode, ("local", "local-syntax"), block_id + " is not meant to run locally")
        self.executed.add(block_id)
        out = []
        for stmt in statements(body.replace("<DUMMY_KEY>", DUMMY).replace("YOUR-PROJECT-REF", REF)):
            cur = self.conn.execute(stmt)
            out.append(cur.fetchall() if cur.description else [])
        return out

    def platform_answers(self, expected=DUMMY):
        """What the echo function would answer for every request not yet answered: 200 for the right key, 401 otherwise."""
        for r in self.conn.execute("select id, headers from net.calls where id not in (select id from net._http_response)").fetchall():
            ok = r["headers"].get("Authorization") == "Bearer " + expected
            self.conn.execute("insert into net._http_response (id, status_code, content) values (%s, %s, %s)",
                              (r["id"], 200 if ok else 401, '{"id":"echo-x","status":"IN_QUEUE"}' if ok else '{"error":"unauthorized"}'))

    def test_walking_through_the_whole_runbook_gives_the_stated_results(self):
        rb = self.run_block
        self.assertEqual(len(rb("V1")), 4)                                                                # valid SQL; the stand-ins have no pg_extension rows to show
        v2 = rb("V2")
        self.assertEqual(v2[0], [{"enabled": False, "paused_reason": "not enabled yet", "base_url": "https://api.runpod.ai/v2"}])
        self.assertEqual((v2[1], v2[2]), ([{"sent": 0}], [{"responses_before": 0}]))
        v3 = rb("V3")[0]
        self.assertGreaterEqual(len(v3), 12)
        self.assertTrue(all(r["ok"] for r in v3), [r for r in v3 if not r["ok"]])
        v4a = rb("V4a")
        self.assertEqual(len(v4a[0]), 1)
        self.assertEqual(self.conn.execute("select base_url from public.mytrend_dispatch_control").fetchone()["base_url"], "https://%s.supabase.co/functions/v1/echo" % REF)
        v4b = rb("V4b")
        self.assertEqual((v4b[2], v4b[3]), ([{"sent": 1}], [{"sent_again": 0}]))
        self.platform_answers()
        v4c = rb("V4c")[0][0]
        self.assertEqual((v4c["dispatch_count"], v4c["status_code"], v4c["timed_out"], v4c["error_msg"]), (1, 200, None, None))
        self.assertRegex(v4c["dispatch_request_id"], r"^pgnet:\d+$")
        self.assertIn('"id":"echo-', v4c["answer"])
        call = self.conn.execute("select * from net.calls").fetchone()
        self.assertEqual(call["url"], "https://%s.supabase.co/functions/v1/echo/abcd1234efgh/run" % REF)
        self.assertEqual(call["body"], {"input": {"job_id": "a" * 23 + "1"}})
        # V5: a wrong key -> a real 401 -> the sender pauses; after the fix and a resume it stays on
        v5a = rb("V5a")
        self.assertEqual(v5a[3], [{"sent": 1}])
        self.platform_answers()
        v5b = rb("V5b")
        self.assertEqual(v5b[0], [{"status_code": 401}])
        self.assertEqual(v5b[1], [{"sent": 0}])
        self.assertEqual(v5b[2][0]["enabled"], False)
        self.assertTrue(v5b[2][0]["paused_reason"].startswith("the platform answered with a client error"))
        v5c = rb("V5c")
        self.assertEqual(v5c[3], [{"enabled": True, "has_resume_moment": True}])                         # job 2 is still linked to the old 401, yet the sender stayed on
        # V6: a missing secret pauses it
        v6a = rb("V6a")
        self.assertEqual(v6a[2], [{"sent": 0}])
        self.assertEqual((v6a[3][0]["enabled"], v6a[3][0]["paused_reason"]), (False, "a Vault secret is missing or malformed"))
        rb("V6b")
        self.assertTrue(self.conn.execute("select enabled from public.mytrend_dispatch_control").fetchone()["enabled"])
        # V7c: the insert trigger of 005 (the cron lines of 005 need pg_cron and are NOT run here)
        f005 = read(os.path.join(REPO, "infra", "sql", "005_pg_net_schedule.sql"))
        for stmt in re.findall(r"(DROP TRIGGER IF EXISTS mytrend_dispatch_on_insert ON public\.jobs;|CREATE TRIGGER mytrend_dispatch_on_insert [^;]*;)", f005):
            self.conn.execute(stmt)
        v7c = rb("V7c")
        self.assertEqual(v7c[1][0]["dispatch_count"], 1)
        self.assertRegex(v7c[1][0]["dispatch_request_id"], r"^pgnet:\d+$")
        # V8: pause and drop the trigger: a new job is not sent
        v8a = rb("V8a")
        self.assertEqual(self.conn.execute("select enabled from public.mytrend_dispatch_control").fetchone()["enabled"], False)
        self.conn.execute("insert into public.jobs (id, user_id, template_id, idem_key, state, created_at, updated_at) values ('aaaaaaaaaaaaaaaaaaaaaaa4', 'verify-user', 't_occ', 'verify-4', 'queued', public.mytrend_now(), public.mytrend_now())")
        self.assertEqual(self.conn.execute("select public.mytrend_dispatch_via_pg_net() as sent").fetchone()["sent"], 0)
        self.assertEqual(self.conn.execute("select dispatch_count from public.jobs where idem_key = 'verify-4'").fetchone()["dispatch_count"], 0)
        before = v8a[2][0]["responses_now"]
        self.assertEqual(self.conn.execute("select count(*) as c from net._http_response").fetchone()["c"], before)
        # V9: the burst, with the earlier test jobs cleared first
        v9b = rb("V9b")
        self.assertEqual(v9b[-1], [{"sent": 20}])
        self.platform_answers()
        self.assertEqual(rb("V9c")[0], [{"ok_200": 20, "answered": 20}])
        # cleanup
        rb("C")
        self.assertEqual(self.conn.execute("select count(*) as c from public.jobs").fetchone()["c"], 0)
        self.assertEqual(self.conn.execute("select count(*) as c from vault.secrets").fetchone()["c"], 0)
        c = self.conn.execute("select enabled, base_url from public.mytrend_dispatch_control").fetchone()
        self.assertEqual((c["enabled"], c["base_url"]), (False, "https://api.runpod.ai/v2"))
        self.assertEqual(self.executed, {i for i, m, _b in blocks() if m != "real-only"})                 # every local block was run; none was forgotten

    def test_v3_notices_a_real_function_with_a_different_shape(self):
        self.conn.execute("drop function net.http_post(text, jsonb, jsonb, jsonb, integer)")
        self.conn.execute("create function net.http_post(url text, body jsonb default '{}', headers jsonb default '{}', timeout_ms integer default 5000) returns bigint language sql as $$ select 1::bigint $$")
        bad = [r for r in self.run_block("V3")[0] if not r["ok"]]
        self.assertIn("net.http_post argument timeout_milliseconds", [r["check_name"] for r in bad])
        self.conn.execute("drop function net.http_post(text, jsonb, jsonb, integer)")
        self.conn.execute("create function net.http_post(url text, body jsonb default '{}', headers jsonb default '{}', timeout_milliseconds integer default 5000) returns integer language sql as $$ select 1 $$")
        self.assertIn("net.http_post returns", [r["check_name"] for r in self.run_block("V3")[0] if not r["ok"]])
        self.conn.execute("alter table net._http_response rename column status_code to code")
        self.assertIn("net._http_response.status_code", [r["check_name"] for r in self.run_block("V3")[0] if not r["ok"]])
        self.conn.execute("drop view vault.decrypted_secrets")
        failed = [r["check_name"] for r in self.run_block("V3")[0] if not r["ok"]]
        self.assertIn("vault.decrypted_secrets.decrypted_secret", failed)
        self.assertIn("this role may read vault.decrypted_secrets", failed)

    def test_v3_is_all_green_on_the_unmodified_stand_ins_and_reports_missing_pieces_as_missing(self):
        self.assertTrue(all(r["ok"] for r in self.run_block("V3")[0]))
        self.conn.execute("drop schema vault cascade")
        rows = {r["check_name"]: r for r in self.run_block("V3")[0]}
        self.assertEqual(rows["vault.decrypted_secrets.name"]["actual"], "(missing)")
        self.assertFalse(rows["vault.decrypted_secrets.name"]["ok"])


if __name__ == "__main__":
    unittest.main()
