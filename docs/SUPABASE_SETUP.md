# Shared job state on Supabase Postgres: production setup (PREPARED 2026-12-01; no Supabase project exists, nothing here has been run against Supabase)

Written for the project owner. The code (`worker/store_pg.py`) and the SQL (`infra/sql/001_jobs.sql`) were tested only against a **throwaway PostgreSQL 16 container on this PC**. Supabase screens, limits and prices below are from memory and marked **(unverified)**: trust the dashboard over this text. **Claude creates no Supabase account or project; you do the steps.**

## 0. What is and is not finished (read this first)

| Piece | Status |
|---|---|
| `PostgresJobStore` (claims, leases on the database clock, fencing, duplicate prevention, janitor safety) | **Built and tested** against local Postgres 16, including separate OS processes. SQLite remains the default backend. |
| SQL migration `001_jobs.sql` (table, indexes, recovery/expiry functions, least-privilege role, row-level security) | **Built and tested** locally (applies twice without error). |
| Recovery of a dead worker's job **at the store level** (another process recovers and finishes it when it is invoked) | **Tested** locally. |
| **Cross-worker recovery end to end** | **Built and tested locally, NOT proven on the real services.** The event re-dispatch now exists (`003_dispatch.sql`, `worker/dispatch.py`, `scripts/dispatcher.py`, design in `docs/DISPATCH_DESIGN.md`): tested against local Postgres with a FAKE platform and real worker processes (lost event re-sent; worker killed mid-job and the job finished by another process with no manual step; a never-delivering platform gets exactly the capped number of events). **Still unverified:** the production scheduler (`pg_cron` + `pg_net`, a sketch), the real RunPod `/run` call and API key, and Supabase itself. Do not call recovery finished until those are verified. |
| `002_pg_cron_recovery.sql` | **Written, never run.** Optional scheduler for recovery only (it does not send events). Requires the `pg_cron` extension on Supabase. |
| `003_dispatch.sql` (dispatch bookkeeping, the atomic pick, the dispatcher's role `mytrend_dispatcher`) | **Built and tested** locally; run it AFTER 001. Set the dispatcher role's password separately, like the worker's. |
| `004_pg_net_dispatch.sql` (the production sender: control row, `mytrend_dispatch_via_pg_net()`, auto-pause) | **Written (owner approved `pg_cron` + `pg_net` on 2026-12-01), tested only against STAND-INS for pg_net/Vault.** Applying it sends nothing: no schedule, no trigger, control row disabled. |
| `005_pg_net_schedule.sql` (the `pg_cron` schedule and the insert trigger) | **Written, NOT applied or tested.** Apply only after the real-project checks V1 to V9 in `docs/DISPATCH_DESIGN.md` section 10. |
| Connection pooler, TLS verification, RunPod secrets handling | Documented here, **not verified** on real services. |

## 1. Create the project (owner, later)

1. supabase.com, new organization and project **(Free plan needs no card (unverified); Free projects pause after about a week without activity (unverified), which would stop all jobs, so Free is for the test only)**. Production: Pro, about $25 per month **(unverified)**; you need this database anyway for login and the credits ledger.
2. Region: pick one close to where the workers run **(unknown until the endpoint exists)** or to your users (Mumbai); every job makes about a dozen short queries, so a distant region adds roughly 2 to 3 seconds per job, not more.
3. Set a long random **database password** for the `postgres` user in a password manager. It is for you and the migration only, **never for the worker**.

## 2. Apply the migration (owner, SQL editor)

1. Dashboard, **SQL Editor**, paste the whole of `infra/sql/001_jobs.sql`, run. It is idempotent (safe to run twice) and contains **no password**.
2. Set the worker role's password in a **separate** statement (the password is not in any file):
   `ALTER ROLE mytrend_worker WITH PASSWORD '<24+ random URL-safe characters>';`
   Use letters and digits only (no `@ : / ? # %`) so the password needs no URL encoding. Save it in the password manager.
3. Check: `SELECT count(*) FROM public.jobs;` works, and `SELECT relrowsecurity FROM pg_class WHERE oid = 'public.jobs'::regclass;` returns `true`.

## 3. The database role and what it may do

`mytrend_worker` (created by the migration): `LOGIN`, no superuser, no `CREATEDB`/`CREATEROLE`/`REPLICATION`, **no `BYPASSRLS`**, `CONNECTION LIMIT 20`.

| Allowed | Not allowed |
|---|---|
| `SELECT`, `INSERT`, `UPDATE` on `public.jobs` | `DELETE`, `TRUNCATE`, `DROP`, `ALTER`, creating tables, roles or extensions |
| `EXECUTE` the three `mytrend_*` functions | reading any other table (including `mytrend_schema_version`) or `pg_authid` |
| one row-level-security policy for this role only | everything for Supabase's `anon` and `authenticated` roles: the migration revokes their access and they have no policy |

Not covered by this role, decide separately: the future web backend (Next.js) also needs to create jobs and read their status. It must not reuse the worker role or the `postgres` password. The usual route is the server-side `service_role` key (it bypasses row-level security, so it must live only on the server, never in the browser) **(your decision, section 8)**.

## 4. Connection string and pooling

The worker needs ONE secret: `DATABASE_URL`, for example
`postgresql://mytrend_worker.<project-ref>:<password>@<pooler-host>:5432/postgres?sslmode=require`
(copy the exact host, port and user pattern from the dashboard's **Connect** button **(unverified wording)**).

- **Use a direct connection or the SESSION-mode pooler (port 5432 on the pooler host), not the transaction-mode pooler (port 6543).** The store sets per-session timeouts with `SET`, which only work reliably in session mode. (The store already disables prepared statements, so a transaction pooler would not break queries, but the timeouts would be unreliable; do not use it.)
- **Supabase's direct host may be IPv6-only unless you buy the IPv4 add-on (unverified).** Whether RunPod workers have IPv6 is unknown. The session pooler is the safe choice because it speaks IPv4. When you use the pooler, the user name has the project reference appended (`mytrend_worker.<project-ref>`) **(unverified)**.
- Each worker process holds **one** connection. With at most a few workers this is far below any limit; the role itself is capped at 20 connections.
- TLS: `sslmode=require` encrypts. Stronger is `verify-full` with Supabase's CA certificate, which means adding the certificate to the image: **not done** (section 8).

## 5. Secrets

| Secret | Where it lives | Never |
|---|---|---|
| `DATABASE_URL` (contains the worker role password) | RunPod endpoint secret (the console's secrets feature **(unverified)**; otherwise a plain environment variable on a throw-away role) | in the image, in Git, in a log, in chat, in `.env` files in the repo |
| `postgres` password, `service_role` key | password manager / the backend host only | on any worker |
| `DISPATCH_DATABASE_URL` (the dispatcher role's password) | wherever the dispatcher runs (for `pg_net`: the key is in Vault instead, see `docs/DISPATCH_DESIGN.md`) | on a worker, in the image, in Git, in a log |
| `RUNPOD_API_KEY` (to send events) | the dispatcher's environment / Supabase Vault | on a worker, in the image, in Git, in a log, in chat (the earlier 401 is unresolved) |
| `S3_*` (R2) | as in `docs/R2_SETUP_GUIDE.md` | same |

The worker never prints the URL: connection errors surface as generic messages (`the job database is unavailable`), `repr()` hides it, and the URL is read from the environment only when the store is built and never kept in the configuration object (all tested). Rotate by `ALTER ROLE ... PASSWORD` plus updating the endpoint secret. Emergency stop: `ALTER ROLE mytrend_worker NOLOGIN;` (workers then fail safely).

## 6. Worker settings

`STORE_BACKEND=postgres` (default `sqlite`), `DATABASE_URL=<secret>`. The `psycopg[binary]==3.3.9` driver is installed in the worker image's own venv `/opt/workerenv` (not in FaceFusion's). Leave `STORE_BACKEND` unset for local runs and tests: SQLite keeps working exactly as before.
`Limits.max_attempts` (2) and `Limits.max_job_age_s` (86400) must equal the numbers in `002_pg_cron_recovery.sql` (2 and 86400) and the dispatcher's settings (`DISPATCH_MAX_ATTEMPTS`, `DISPATCH_MAX_JOB_AGE_S`).

## 7. Event re-dispatch and scheduled recovery

**Re-dispatch (built, tested locally; design in `docs/DISPATCH_DESIGN.md`).** Apply `infra/sql/003_dispatch.sql` after 001, then `ALTER ROLE mytrend_dispatcher WITH PASSWORD '<24+ random URL-safe characters>';` in a separate statement. The dispatcher uses its OWN role (`DISPATCH_DATABASE_URL`, one more secret, capped at 5 connections): it can execute five dispatch functions and has no access to the jobs table. A sweep does the maintenance (recover dead workers, expire old jobs, fail jobs with no dispatch left), picks the queued jobs that are due, and sends one event per job, with growing waits (120, 240, 480 s) and at most 4 events per job. It runs as `scripts/dispatcher.py` (needs the RunPod API key and endpoint id; it refuses any non-local target unless `--allow-network` is given). **Production sender: `pg_cron` + `pg_net` inside Supabase (owner approved 2026-12-01), as `004` + `005`, staged and verified step by step (`docs/DISPATCH_DESIGN.md` sections 9 and 10); the secrets then live in Supabase Vault (`runpod_api_key`, `runpod_endpoint_id`), not in any environment.**

**`infra/sql/002_pg_cron_recovery.sql` (optional, UNTESTED).** It schedules only the recovery functions (the dispatcher's maintenance already does the same, so 002 is unnecessary when a dispatcher runs). It edits rows only and wakes no worker.

## 8. Production decisions still required

1. Supabase plan (Free for the test, Pro for production) and region.
2. ~~Where the dispatcher runs~~ **decided 2026-12-01: `pg_cron` + `pg_net`** (verify it on a real project first: V1 to V9). Still open: the RunPod API key (the earlier 401) and the constants (`base_delay_s` 120, `max_dispatches` 4) after the real cold-start time is measured.
3. Enable `pg_cron` (and `pg_net` for the recommended sender) on Supabase; apply `003`; skip `002` if a dispatcher runs.
4. How the backend creates jobs: reimplement the submit rules in the backend (TypeScript), or add a SQL function (`create_job`) so the duplicate and per-user-limit logic stays in one place. The Python `JobService` does not run inside a Next.js backend.
5. Whether to use `verify-full` TLS (adds the CA to the image) and whether to restrict network access (RunPod addresses are not fixed, so an allow-list is likely impossible; the defences are TLS, a strong password, the least-privilege role and the 20-connection cap).
6. Job-row retention (rows are about 0.5 KB; 1 million rows is about 0.5 GB) and what to keep for audit.
7. Backups and point-in-time recovery **(Pro, unverified)**.

## 9. Known limits of the current implementation

- **Ambiguous commit:** if a connection drops after the database committed a claim but before the worker saw the answer, the retry sees the job as `processing` (its own) and reports `in_progress`; the job then waits for its lease to lapse and is recovered. No work is duplicated, but that job is delayed.
- **Janitor clock:** the orphan-photo age compares the storage object's timestamp (R2 clock) with the worker's clock; skew of seconds is harmless against the one-hour limit.
- **Retries across workers are now counted** (attempts live in the database), but only claims count; a platform that re-sends an event for a finished job just gets the finished state back.
- The store serialises its one connection with a lock; a very slow query would delay the heartbeat (statement timeout is 15 s, the lease 300 s in production).
- Bootstrap (`test_submit`) is unrelated to this store and stays test-only; with the shared database it is no longer needed for the Serverless test.

## 10. Rollback and cleanup

- Switch back: unset `STORE_BACKEND` (or set `sqlite`); workers use the local file again. No data is moved between the two backends.
- Stop access immediately: `ALTER ROLE mytrend_worker NOLOGIN;`, or delete the endpoint secret.
- Remove the schema (destructive, **owner only**, shown for completeness): `DROP TABLE public.jobs; DROP TABLE public.mytrend_schema_version; DROP FUNCTION public.mytrend_recover_stale(integer); DROP FUNCTION public.mytrend_expire_old(double precision); DROP FUNCTION public.mytrend_now(); DROP ROLE mytrend_worker;` (and `SELECT cron.unschedule(...)` for both jobs if 002 was applied). For migration 003 (also owner only): `DROP TRIGGER mytrend_jobs_requeue_reset ON public.jobs; DROP FUNCTION public.mytrend_jobs_requeue_reset(); DROP FUNCTION public.mytrend_dispatch_maintenance(integer, double precision, double precision, integer); DROP FUNCTION public.mytrend_dispatch_sweep(integer, double precision, integer); DROP FUNCTION public.mytrend_dispatch_record(text, text); DROP FUNCTION public.mytrend_dispatch_release(text); DROP FUNCTION public.mytrend_dispatch_stats(); DROP ROLE mytrend_dispatcher;` and the three `dispatch_*` columns. Stop sending events at once: stop the dispatcher process, or `SELECT cron.unschedule('mytrend-dispatch');` if the `pg_net` sketch was used.
