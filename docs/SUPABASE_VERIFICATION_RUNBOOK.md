# Supabase verification runbook, steps V1 to V9 (PREPARED 2026-12-01, NOT RUN)

**You run this, in your own browser, on a throw-away Supabase project.** Claude has not created any project and cannot see it. This runbook checks that the production sender (`infra/sql/004_pg_net_dispatch.sql` and `005_pg_net_schedule.sql`, approved 2026-12-01) really works on Supabase's real `pg_net`, `pg_cron` and Vault. The sender is only tested so far against *stand-ins* for those three, whose shapes were written from memory.

## 0. Rules (read first)

1. **Dummy secrets only.** Nothing here uses a RunPod key, a RunPod endpoint id, a real selfie or a real job. **RunPod is never contacted**: the test target is a small function inside the same Supabase project.
2. **Use a new, separate project**, not the one you will use for the real product. Delete it afterwards (section 5).
3. **Never paste a secret into the chat.** What you send back is the result sheet in section 6 (pass/fail and a few plain numbers).
4. Supabase screens and a few SQL details below are **from memory and unverified**. Where the screen differs from this text, trust the screen and tell me what it said. A step that fails is a *useful result*, not a mistake: stop at the first failure, write down what you saw, and send it.
5. The SQL editor may show only the result of the **last** statement of a block. Run the statements **one at a time** (select one, press Run), in the order shown. "Expect" lines say what the result should be.
6. Time needed: about 60 to 90 minutes, including two waits of a couple of minutes.

Placeholders you replace everywhere: `YOUR-PROJECT-REF` (the part before `.supabase.co` in your project's URL) and `<DUMMY_KEY>` (a random string you make up in 2.2).

## 1. What each step proves

| Step | Proves |
|---|---|
| V1 | the three extensions exist in your project, and which versions |
| V2 | the migrations load and the sender starts switched off and sends nothing |
| V3 | the real `net.http_post`, `net._http_response` and Vault have the exact shape 004 assumes (the biggest unknown) |
| V4 | one real request goes out with the right body and header, and its answer is readable |
| V5 | a real 401 answer makes the sender pause itself, and resuming works |
| V6 | a missing secret pauses the sender |
| V7 | `pg_cron` runs the sender every minute, and a new job is sent right after its insert |
| V8 | pausing, unscheduling and dropping the trigger really stop everything |
| V9 | `pg_net` keeps answers long enough for the 15-minute pause window and copes with a burst of 20 |

## 2. Setup

### 2.1 Create the project and make the test endpoint

1. supabase.com, **New project** (free plan), name `mytrend-verify`, any region, a database password saved in your password manager. Note the project URL (`https://YOUR-PROJECT-REF.supabase.co`).
2. **Edge Functions**, create a new function named **`echo`** (dashboard editor), paste the whole content of `infra/supabase/functions/echo/index.ts`, deploy. **Turn OFF "Verify JWT" / "Enforce JWT verification" for this function** (the sender authenticates with the dummy key, not a Supabase token; with verification on, Supabase answers 401 before the function runs). **(unverified: the name and place of that switch)**
3. Edge Function **secrets**: add `ECHO_EXPECTED_KEY` with the value `<DUMMY_KEY>`.

### 2.2 Make the dummy key and test the function from your PC

PowerShell, to make a random dummy key (it is not a real secret, but treat it as one):

```powershell
-join ((48..57) + (97..122) | Get-Random -Count 32 | ForEach-Object { [char]$_ })
```

Then test the function directly (replace the two placeholders):

```powershell
$ref = "YOUR-PROJECT-REF"; $key = "<DUMMY_KEY>"
Invoke-RestMethod -Method Post -Uri "https://$ref.supabase.co/functions/v1/echo/abcd1234efgh/run" -Headers @{ Authorization = "Bearer $key" } -ContentType "application/json" -Body '{"input":{"job_id":"aaaaaaaaaaaaaaaaaaaaaaa1"}}'
```

**Expect:** an object with `id` starting `echo-` and `status` `IN_QUEUE`. Run it again with a wrong key (`Bearer wrong`): **expect** an error saying 401. If the right key also gives 401, JWT verification is still on (step 2.1.2) or the secret has a different value. Do not go on until the right key gives `echo-...`.

### 2.3 Load the project's database objects

SQL Editor. Run the **whole content** of each file, in this order, one file at a time: `infra/sql/001_jobs.sql`, then `infra/sql/003_dispatch.sql`, then `infra/sql/004_pg_net_dispatch.sql`. **Do not run 005 yet.** Do not set any role passwords (not needed here).

## 3. The steps

### V1. Extensions

Dashboard, **Database, Extensions**: enable **pg_net** and **pg_cron**. Vault is Supabase's secret store; it may need enabling too **(unverified)**. Then:

```sql
-- @V1 local-syntax
select name, installed_version, default_version from pg_available_extensions where name in ('pg_net', 'pg_cron', 'supabase_vault', 'vault') order by name;
select extname, extversion from pg_extension where extname in ('pg_net', 'pg_cron', 'supabase_vault') order by extname;
select table_schema, table_name from information_schema.views where table_schema = 'vault' and table_name = 'decrypted_secrets';
select name, setting from pg_settings where name like 'pg_net.%' or name like 'cron.%' order by name;
```

**Expect:** `pg_net` and `pg_cron` listed as installed; `supabase_vault` (or `vault`) installed; one row `vault | decrypted_secrets`. **Record** the versions (`pg_cron` below 1.5 cannot do sub-second-minute schedules) and the settings shown (the `pg_net.*` ones are used in V9).
**If a row is missing:** that extension is not available on your plan; stop and tell me which.

### V2. The migrations loaded, the sender is off

```sql
-- @V2 local
select enabled, paused_reason, base_url from public.mytrend_dispatch_control where id = 1;
select public.mytrend_dispatch_via_pg_net() as sent;
select count(*) as responses_before from net._http_response;
```

**Expect:** `false | not enabled yet | https://api.runpod.ai/v2`; then `sent = 0`; then a number (write it down).
**If the first query fails:** 004 did not load; copy me the error text.

### V3. The real functions have the shape 004 assumes

```sql
-- @V3 local
with fn as (
  select p.oid, p.proargnames, p.proargtypes::oid[] as argtypes, p.prorettype::regtype::text as ret
    from pg_proc p join pg_namespace n on n.oid = p.pronamespace
   where n.nspname = 'net' and p.proname = 'http_post'),
a as (
  select nm.name, tp.typ::regtype::text as typ
    from fn, unnest(fn.proargnames) with ordinality as nm(name, o) join unnest(fn.argtypes) with ordinality as tp(typ, o) using (o)),
expected(name, typ) as (values ('url', 'text'), ('body', 'jsonb'), ('headers', 'jsonb'), ('timeout_milliseconds', 'integer'))
select 'net.http_post argument ' || e.name as check_name, e.typ as expected, coalesce(string_agg(distinct a.typ, ','), '(missing)') as actual, coalesce(bool_or(a.typ = e.typ), false) as ok
  from expected e left join a on a.name = e.name group by e.name, e.typ
union all
select 'net.http_post returns', 'bigint', coalesce(string_agg(distinct ret, ','), '(function missing)'), coalesce(bool_or(ret = 'bigint'), false) from fn
union all
select 'net._http_response.' || e.col, e.typ, coalesce(c.data_type, '(missing)'), coalesce(c.data_type = e.typ, false)
  from (values ('id', 'bigint'), ('status_code', 'integer'), ('created', 'timestamp with time zone'), ('content', 'text')) e(col, typ)
  left join information_schema.columns c on c.table_schema = 'net' and c.table_name = '_http_response' and c.column_name = e.col
union all
select 'vault.decrypted_secrets.' || e.col, 'text', coalesce(c.data_type, '(missing)'), coalesce(c.data_type = 'text', false)
  from (values ('name'), ('decrypted_secret')) e(col)
  left join information_schema.columns c on c.table_schema = 'vault' and c.table_name = 'decrypted_secrets' and c.column_name = e.col
union all
select 'this role may call net.http_post', 'true', coalesce(bool_or(has_function_privilege(current_user, p.oid, 'execute')), false)::text, coalesce(bool_or(has_function_privilege(current_user, p.oid, 'execute')), false)
  from pg_proc p join pg_namespace n on n.oid = p.pronamespace where n.nspname = 'net' and p.proname = 'http_post'
union all
select 'this role may read net._http_response', 'true', coalesce(has_table_privilege(current_user, to_regclass('net._http_response'), 'select'), false)::text, coalesce(has_table_privilege(current_user, to_regclass('net._http_response'), 'select'), false)
union all
select 'this role may read vault.decrypted_secrets', 'true', coalesce(has_table_privilege(current_user, to_regclass('vault.decrypted_secrets'), 'select'), false)::text, coalesce(has_table_privilege(current_user, to_regclass('vault.decrypted_secrets'), 'select'), false)
order by 1;
```

**Expect:** every row has `ok = true`. **Record** the whole result (it is only function and column names).
**If any row is false or `(missing)`:** stop. Send me the result; 004 must be adjusted to the real shape before anything else (this is exactly what this step is for). Also run `select pg_get_function_arguments(p.oid) from pg_proc p join pg_namespace n on n.oid = p.pronamespace where n.nspname = 'net' and p.proname = 'http_post';` and send the text.

### V4. One real request, end to end

Store the dummy secrets and point the sender at your echo function:

```sql
-- @V4a local
select vault.create_secret('<DUMMY_KEY>', 'runpod_api_key', 'verification only');
select vault.create_secret('abcd1234efgh', 'runpod_endpoint_id', 'verification only');
update public.mytrend_dispatch_control set base_url = 'https://YOUR-PROJECT-REF.supabase.co/functions/v1/echo' where id = 1;
```

**Expect:** the first two return an id (a uuid); the update says 1 row. (If `vault.create_secret` does not exist or has a different signature, send me the error and the output of `\df vault.*` equivalent: `select proname, pg_get_function_arguments(oid) from pg_proc where pronamespace = 'vault'::regnamespace;`.)

Switch the sender on, add one test job, run the sender twice:

```sql
-- @V4b local
update public.mytrend_dispatch_control set enabled = true, paused_reason = null where id = 1;
insert into public.jobs (id, user_id, template_id, idem_key, state, created_at, updated_at) values ('aaaaaaaaaaaaaaaaaaaaaaa1', 'verify-user', 't_occ', 'verify-1', 'queued', public.mytrend_now(), public.mytrend_now());
select public.mytrend_dispatch_via_pg_net() as sent;
select public.mytrend_dispatch_via_pg_net() as sent_again;
```

**Expect:** `sent = 1`, then `sent_again = 0` (the job is backing off). Wait about 5 seconds, then:

```sql
-- @V4c local
select j.dispatch_count, j.dispatch_request_id, h.status_code, left(h.content, 80) as answer, h.timed_out, h.error_msg
  from public.jobs j left join net._http_response h on j.dispatch_request_id = 'pgnet:' || h.id::text where j.idem_key = 'verify-1';
```

**Expect:** `1 | pgnet:<number> | 200 | {"id":"echo-...","status":"IN_QUEUE"} | false | (empty)`. Also open the echo function's **Logs**: one line `echo: 200 job aaaaaaaaaaaaaaaaaaaaaaa1`, and **no** key anywhere.
**If `status_code` is empty after a minute:** pg_net has not answered; look at `select * from net._http_response order by created desc limit 5;` and send me what you see. **If it is 401:** the Edge Function secret differs from the Vault key. **If it is 404 or 5xx:** the function name or URL is wrong.

### V5. A real 401 pauses the sender, and resuming works

Store a wrong key, add a second job, run the sender:

```sql
-- @V5a local
select vault.update_secret(id, 'wrong-dummy-key') from vault.secrets where name = 'runpod_api_key';
update public.mytrend_dispatch_control set enabled = true, paused_reason = null where id = 1;
insert into public.jobs (id, user_id, template_id, idem_key, state, created_at, updated_at) values ('aaaaaaaaaaaaaaaaaaaaaaa2', 'verify-user', 't_occ', 'verify-2', 'queued', public.mytrend_now(), public.mytrend_now());
select public.mytrend_dispatch_via_pg_net() as sent;
```

**Expect:** `sent = 1` (the request goes out; the answer is not known yet). Wait about 5 seconds:

```sql
-- @V5b local
select h.status_code from net._http_response h join public.jobs j on j.dispatch_request_id = 'pgnet:' || h.id::text where j.idem_key = 'verify-2';
select public.mytrend_dispatch_via_pg_net() as sent;
select enabled, paused_reason from public.mytrend_dispatch_control where id = 1;
```

**Expect:** `401`; then `sent = 0`; then `false | the platform answered with a client error (check the key and the endpoint)`.

Fix the key and resume (the stale 401 must NOT pause it again):

```sql
-- @V5c local
select vault.update_secret(id, '<DUMMY_KEY>') from vault.secrets where name = 'runpod_api_key';
update public.mytrend_dispatch_control set enabled = true, paused_reason = null where id = 1;
select public.mytrend_dispatch_via_pg_net() as sent;
select enabled, resumed_at is not null as has_resume_moment from public.mytrend_dispatch_control where id = 1;
```

**Expect:** the last query shows `true | true` (the sender stayed on although job 2 is still linked to the old 401).
**If it shows `false`:** the resume logic does not work on the real tables; send me `select * from public.mytrend_dispatch_control;` and `select id, status_code, created from net._http_response order by created desc limit 5;`.

### V6. A missing secret pauses the sender

```sql
-- @V6a local
delete from vault.secrets where name = 'runpod_endpoint_id';
update public.mytrend_dispatch_control set enabled = true, paused_reason = null where id = 1;
select public.mytrend_dispatch_via_pg_net() as sent;
select enabled, paused_reason from public.mytrend_dispatch_control where id = 1;
```

**Expect:** `sent = 0`; `false | a Vault secret is missing or malformed`. (If the delete is refused, remove the secret in the dashboard's Vault page instead.) Restore it:

```sql
-- @V6b local
select vault.create_secret('abcd1234efgh', 'runpod_endpoint_id', 'verification only');
update public.mytrend_dispatch_control set enabled = true, paused_reason = null where id = 1;
```

### V7. The schedule and the insert trigger

Run the **whole content** of `infra/sql/005_pg_net_schedule.sql`, then:

```sql
-- @V7a real-only
select jobid, jobname, schedule, username, active from cron.job where jobname = 'mytrend-dispatch';
```

**Expect:** one row, `schedule = * * * * *`, `active = true`. **Record** the `username` (the sender runs as that role; it must be allowed to run the functions: that was checked for your SQL-editor role in V3). Wait 2 to 3 minutes, then:

```sql
-- @V7b real-only
select status, return_message, start_time from cron.job_run_details where jobid = (select jobid from cron.job where jobname = 'mytrend-dispatch') order by start_time desc limit 5;
```

**Expect:** at least two rows with `status = succeeded`. Now the insert trigger:

```sql
-- @V7c local
insert into public.jobs (id, user_id, template_id, idem_key, state, created_at, updated_at) values ('aaaaaaaaaaaaaaaaaaaaaaa3', 'verify-user', 't_occ', 'verify-3', 'queued', public.mytrend_now(), public.mytrend_now());
select dispatch_count, dispatch_request_id from public.jobs where idem_key = 'verify-3';
```

**Expect:** run the `select` right after the insert (a second or two): `1 | pgnet:<number>`, meaning the job was sent by the insert, before the next cron minute. (If it shows `0 | (empty)` and a minute later `1`, the cron run sent it and the trigger did not fire: tell me.)

### V8. Stopping really stops

```sql
-- @V8a local
select public.mytrend_dispatch_pause('verification over');
drop trigger if exists mytrend_dispatch_on_insert on public.jobs;
select count(*) as responses_now from net._http_response;
```

```sql
-- @V8b real-only
select cron.unschedule('mytrend-dispatch');
```

**Expect:** `unschedule` returns `true`. Insert one more test job (change the id and key: `...a4` / `verify-4`), wait 2 minutes, and run `select count(*) from net._http_response;` again plus `select dispatch_count from public.jobs where idem_key = 'verify-4';`. **Expect:** the count unchanged and `dispatch_count = 0`: nothing was sent.

### V9. Retention and a burst

```sql
-- @V9a real-only
select name, setting, unit from pg_settings where name like 'pg_net.%' order by name;
select count(*) as kept, min(created) as oldest, max(created) as newest from net._http_response;
```

**Record** the `pg_net.*` settings. The sender needs the answers kept for **at least 15 minutes** (the auto-pause window); the default is believed to be hours **(unverified)**, `pg_net.ttl` is the usual name. Then a burst of 25 jobs:

```sql
-- @V9b local
delete from public.jobs where idem_key like 'verify-%';
update public.mytrend_dispatch_control set enabled = true, paused_reason = null where id = 1;
insert into public.jobs (id, user_id, template_id, idem_key, state, created_at, updated_at)
  select lpad(to_hex(1000 + g), 24, '0'), 'verify-burst-user', 't_occ', 'verify-burst-' || g, 'queued', public.mytrend_now(), public.mytrend_now() from generate_series(1, 25) g;
select public.mytrend_dispatch_via_pg_net() as sent;
```

(The first statement removes the earlier test jobs, so that only the 25 burst jobs are due.) **Expect:** `sent = 20` (the per-sweep limit). Wait 30 seconds:

```sql
-- @V9c local
select count(*) filter (where h.status_code = 200) as ok_200, count(*) as answered
  from public.jobs j join net._http_response h on j.dispatch_request_id = 'pgnet:' || h.id::text where j.idem_key like 'verify-burst-%';
```

**Expect:** `20 | 20` within 30 seconds. **Record** how long the last answer took (`max(created)` minus the time you pressed Run, roughly).

## 4. Stop immediately if

- anything asks for or shows a real RunPod key, a real endpoint id or a real photo (none is needed);
- the Edge Function log ever shows a key or an Authorization header (tell me at once, that would be a leak in my function);
- V3 shows a missing function or column (stop and send it: 004 needs changing first).

## 5. Clean up

```sql
-- @C local
select public.mytrend_dispatch_pause('verification finished');
delete from public.jobs where idem_key like 'verify-%';
delete from vault.secrets where name in ('runpod_api_key', 'runpod_endpoint_id');
update public.mytrend_dispatch_control set base_url = 'https://api.runpod.ai/v2' where id = 1;
```

Then in the dashboard: delete the `echo` function and its secret, and **delete the whole `mytrend-verify` project** (Project settings, General, Delete project). Nothing from this project is reused: the real project is set up from scratch with the real secrets later, after the decisions in `docs/DISPATCH_DESIGN.md` section 10.

## 6. Result sheet (copy this, fill it in, send it back; no secrets)

| Step | Pass / Fail / Skipped | What you saw (plain numbers and words only) |
|---|---|---|
| 2.2 echo function test | | right key gives `echo-...`; wrong key gives 401 |
| V1 | | pg_net version / pg_cron version / vault present |
| V2 | | `false`, `sent = 0`, responses_before = |
| V3 | | every `ok = true`? paste the result; any false row |
| V4 | | sent / sent_again / status_code / answer / timed_out |
| V5 | | status 401? paused reason? after resume `true`, `true`? |
| V6 | | paused reason |
| V7 | | cron row (schedule, username); last runs; trigger: dispatch_count right after insert |
| V8 | | unschedule `true`? count unchanged? verify-4 `dispatch_count` |
| V9 | | `pg_net.*` settings; sent = 20? answered 20/20 and how fast |
| Surprises | | anything that differed from this text (screen names, extra steps, error messages) |

## 7. What happens next

All of V1 to V9 pass: I update the design record to "verified on a real project", you choose when to set up the real project, and the real RunPod endpoint stays a separate approval with its own cost cap. A step fails: I fix `004`/`005` (or this runbook) from your sheet, re-test against the stand-ins, and we repeat only the failed steps. If a check shows `pg_net` is unsuitable, the fallback is the already tested Python dispatcher (`scripts/dispatcher.py`) on some always-on host.
