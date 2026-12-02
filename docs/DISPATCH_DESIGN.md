# Event re-dispatch design (2026-12-01)

Status: the database side and the Python sender are **built and tested locally** (throwaway PostgreSQL 16, fake platform, local stand-in HTTP server). **Nothing was run against Supabase or RunPod.** **Decision (owner, 2026-12-01): `pg_cron` + `pg_net` is the production sender.** It is prepared as `infra/sql/004_pg_net_dispatch.sql` and `005_pg_net_schedule.sql` (section 9), tested only against stand-ins for the extensions, and rolled out in stages: nothing is switched on until the checks in section 10 pass on a real Supabase project and the owner decides to contact RunPod.

## 1. The problem

RunPod Serverless delivers an event once. If a worker dies after claiming a job, shuts down on SIGTERM, hits a retryable error, or the first event is lost, the job goes back to `queued` in the database but **nobody tells a worker**. The job-state store (shared Postgres) already recovers the *row* (lease expiry requeues it); this design adds the missing half: **making sure every queued job has an event on its way, a bounded number of times.**

## 2. Recommendation (one)

**The database keeps the books and decides what is due; a thin sender sends one event per due job.** Concretely:

1. `infra/sql/003_dispatch.sql` (built, tested): per job a send count, a last-sent time and the platform's request id; one atomic function that picks the due jobs and marks them sent; one that does maintenance first (recover dead workers, expire old jobs, fail jobs that used every dispatch); two small ones to record a success or give a failed dispatch back. All five are `SECURITY DEFINER` and callable only by a separate role, `mytrend_dispatcher`, which has **no access to the jobs table**.
2. **Production sender (APPROVED 2026-12-01): Supabase `pg_cron` + `pg_net`, entirely inside the database** (no new service, no server to host): every minute, and once right after a job is inserted, a small function runs the sweep and posts one HTTP request per picked job to the endpoint's `/run` URL. The RunPod API key lives in Supabase Vault. **This part is written from memory of the extensions (section 9), tested only against stand-ins, and UNVERIFIED on real services**: section 10 lists the checks.
3. **`worker/dispatch.py` + `scripts/dispatcher.py` (built, tested)** is the same logic as a Python process. It is the tested reference, the manual tool for the real Serverless test, and the fallback if `pg_net` turns out unsuitable (it can run anywhere that can reach the database and RunPod, for example a small always-on host, if one ever exists).

Why this and not the alternatives: a backend cron needs a backend host that is not chosen yet (and some hosts only run daily crons); an extra queue service adds a service and its own failure modes; asking the platform to redeliver is not offered. Putting the scheduler where the data already is adds nothing to run. The cost of that choice: `pg_net` is fire-and-forget (no immediate error to react to), so a wrong API key shows up as failed requests in `net._http_response`, not as a stopped dispatcher. The Python dispatcher stops on a fatal answer; the `pg_net` version relies on the lifetime cap and on alerting (section 8).

## 3. How it behaves

Parameters (defaults; the worker's `Limits` and the SQL must agree on the first two): `max_attempts` 2 (claims per job), `max_job_age_s` 86400, `base_delay_s` 120, `max_dispatches` 4 (events per job in its life), `per_sweep` 20.

**Due** = queued, and (never sent since it was last queued, or last sent at least `base_delay_s x 2^(n-1)` seconds ago), and fewer than `max_dispatches` sent. So a job is sent at once, then after 120 s, 240 s, 480 s (waits double), then never again.

| Case | What happens |
|---|---|
| Normal | Backend inserts the row; the first sweep sends event 1; a worker claims the job; it completes; later sweeps ignore it (not queued). |
| First event lost | Job stays queued; after 120 s it is due, event 2 is sent; a worker claims it. (Tested with a fake platform that drops the first event.) |
| Worker dies mid-job | Its lease lapses (300 s in production); the maintenance requeues the job (attempts left) and a trigger clears "last sent", so the job is due **at once**; the next sweep sends a new event; another worker finishes it. Attempt 2. (Tested with real worker processes: killed mid-render, finished by another process.) |
| Worker dies on the last attempt | Maintenance fails it with `WORKER_LOST`; nothing is sent. |
| Worker shuts down on SIGTERM or hits a retryable error | The job goes back to queued by the worker; same as above, no lease wait. |
| Slow cold start (event 1 still waiting in the platform queue) | A duplicate event arrives later. Harmless: a worker claims a job atomically, so a duplicate event just reports the job's state, in about a second of worker time. |
| Platform never delivers | Exactly `max_dispatches` events are sent, with growing waits; then the job is failed with `DISPATCH_FAILED` and its photo is deleted by the janitor. (Tested: exactly 3 events with a cap of 3.) |
| Send fails (network, 429, 5xx) | The dispatch is **given back** (not counted); the circuit breaker stops the sweep after 3 consecutive failures and the run loop waits 60, 120, ... 300 s. |
| Bad API key, unknown endpoint, bad request (401, 403, 404, 400) | **Fatal**: the Python dispatcher gives back everything picked and stops for good (no loop, no spend). |
| Two dispatchers at once | The pick uses `FOR UPDATE SKIP LOCKED`: they take different jobs. (Tested with separate processes.) |
| Dispatcher crashes between marking and sending | That job loses one dispatch from its cap and is re-sent after its backoff. Accepted. |
| Database unreachable | The sweep raises a generic error; the loop backs off. Nothing is sent. |

## 4. Cost bounds

- At most `max_dispatches` (4) events per job in its whole life, so at most 3 beyond the first. With a platform that never delivers, a job costs 4 failed/queued requests and then ends. A job that fails over and over still ends after 2 claims.
- A duplicate event reaching a warm worker costs about a second of worker time; one that has to wait behind a running job costs the same when its turn comes. With the endpoint limited to a small number of workers, a duplicate should not start a second cold start (**unverified**; to be observed in the real Serverless test).
- One sweep sends at most 20 events; the breaker caps failed attempts at 3 per sweep.
- Worst-case time before a job nobody claims is failed: 120 + 240 + 480 + 960 s = 30 minutes.

## 5. Security

- The dispatcher role can execute five functions and nothing else (tested: no select, update, delete, truncate, drop, no other function, no catalog secrets). The worker role cannot call them either. Supabase's `anon` and `authenticated` roles are revoked.
- The event is `{"input": {"job_id": "<24 hex>"}}`: no photo, no user data. The job id is validated before sending.
- The API key: read from the environment only, never logged, printed, put in an error or shown by `repr()` (tested, including logs). The command-line tool refuses any non-local target unless `--allow-network` is given, so nothing contacts RunPod by accident.
- Output of the tool is counts only.

## 6. What was built and tested

| Piece | Tests |
|---|---|
| `infra/sql/003_dispatch.sql` | applies twice; records schema version 2; functions are `SECURITY DEFINER` with a fixed `search_path`; role privileges; due/backoff/cap sequence; only queued jobs picked; requeue resets the clock; dead-worker recovery; last-dispatch failure and photo deletion; expiry; per-sweep limit; record/release; stats; six processes sweeping at once never pick the same job |
| `worker/dispatch.py` | the RunPod sender against a local stand-in (request shape, status mapping, redirects not followed, bad answers retried, timeouts, key hygiene); the sweep (maintenance first, give-back, breaker, fatal stop, exceptions, logging); the run loop (backoff 60/120/240/300, outage, fatal, stop) |
| `scripts/dispatcher.py` | the network interlock, missing/bad configuration, exit codes, a real send to a local server, counts-only output, against the real database |
| The whole loop | dispatcher + fake platform + real worker processes: lost event re-sent and completed; worker killed mid-render and finished by another process **with no manual step**; never-delivered job sends exactly the cap and ends as `DISPATCH_FAILED` |

## 7. Not done, and limits

- **Nothing was run against Supabase or RunPod.** The URL shape and answer of `/run`, auth, rate limits and error codes are from RunPod's public docs read second-hand; the real API key problem (401 on earlier tries) is unresolved.
- The `pg_cron` / `pg_net` scheduler (section 9) is a sketch and untested; `pg_cron` sub-minute intervals depend on the version **(unverified)**.
- No dispatch on insert from the backend yet (the backend does not exist); until then the first event waits for the next sweep (up to a minute) or a manual call.
- No status polling of the platform request (the recorded request id is kept for it): a possible refinement so a job whose request is still `IN_QUEUE` is not re-sent.
- The constants (120 s, 4 dispatches) are guesses until the real cold-start time is measured.

## 8. Decisions and checks still needed

1. Approve `pg_cron` + `pg_net` as the production sender, and check on a real (free) Supabase project that: both extensions are available, the HTTP post works, `net._http_response` shows status codes, and the Vault secret can be read by the cron function. If not, host the Python dispatcher somewhere.
2. A RunPod API key that works (the earlier 401), ideally scoped to the one endpoint **(unverified whether RunPod offers that)**, stored in Vault.
3. Alerting: a daily/hourly look at `mytrend_dispatch_stats()` (queued, oldest queued age, DISPATCH_FAILED count) and at failed requests in `net._http_response`.
4. Tune `base_delay_s` and `max_dispatches` after the real cold-start and duplicate-event behaviour are measured.
5. Whether the backend should also call the sweep right after inserting a job (fast path), and whether to add the status-polling refinement.

## 9. The production sender as written (UNVERIFIED on the real extensions)

Two files, deliberately split so that applying the first sends nothing:

**`infra/sql/004_pg_net_dispatch.sql`** (no secret, idempotent, no schedule, no trigger):
- a control row `public.mytrend_dispatch_control` that starts **disabled** (`enabled = false`, reason "not enabled yet"); the owner enables it with one `UPDATE`. It also holds the tuning numbers (`base_url`, `max_attempts`, `max_job_age_s`, `base_delay_s`, `max_dispatches`, `per_sweep`; they must equal the worker's `Limits`) and is invisible to every role but the owner (row-level security with no policy);
- `mytrend_dispatch_via_pg_net()`: runs the maintenance (row recovery is always safe, even when paused), returns 0 when disabled, **pauses itself** (and says why) when one of its recent requests got a client error answer from the platform (400, 401, 403, 404, 422 within 15 minutes, read from `net._http_response`), or when a Vault secret is missing or malformed, then queues one `net.http_post` per due job (body `{"input": {"job_id": ...}}`, `Authorization: Bearer <Vault key>`), recording `pgnet:<request id>` on the job; a failure to queue one request gives that job's dispatch back and the others still go out; warnings carry only the SQLSTATE, never the message (it could echo the key);
- **resuming after an auto-pause:** a trigger on the control row records the moment `enabled` goes from false to true (`resumed_at`); the auto-pause only looks at answers that arrived AFTER it, so after you fix the key and set `enabled = true`, the old failed request (still linked to its queued job for a while) cannot pause the sender again (found while preparing the runbook; tested, and V5 checks it on the real project);
- `mytrend_dispatch_pause(reason)` for the owner, and `mytrend_dispatch_after_insert()` for the insert-time fast path (it swallows its own errors, so a dispatch problem can never make a job INSERT fail);
- the functions are `SECURITY DEFINER` with a fixed `search_path`, executable by no role but the owner; Supabase's API roles are revoked.

**`infra/sql/005_pg_net_schedule.sql`** (NOT applied or tested): `cron.schedule('mytrend-dispatch', '* * * * *', ...)` and the statement-level `AFTER INSERT` trigger. Applied only after section 10.

How the auto-pause relates to the tested Python dispatcher: the Python dispatcher stops at once on a fatal answer; `pg_net` is fire-and-forget, so the SQL version notices on the NEXT run (up to a minute later), after at most one sweep of requests (default 20). The lifetime cap (4 events per job) still bounds the spend. It has no per-sweep circuit breaker (a transport outage is only visible as timeouts or error rows in `net._http_response`).

What the local tests prove and do not: 20 tests run the functions against stand-ins for `net.http_post` / `net._http_response` / `vault.decrypted_secrets` (signatures from memory) inside a throwaway Postgres: disabled by default (also on a fresh install), the exact request shape, request ids recorded, the per-sweep limit and backoff, every pause reason, no pause for 200/202/429/5xx/timeouts/old or unrelated answers, a failed queueing given back without leaking the key, the insert trigger (sends right after an insert; a failing sender never fails the insert), and the privilege rules. They do **not** prove that real `pg_net`, `pg_cron` or Vault behave as assumed.

## 10. Staged verification on a REAL Supabase project, before 005 and before contacting RunPod (owner-run; none of this has been done)

**The step-by-step runbook with the exact SQL, expected results, the test endpoint and a result sheet is `docs/SUPABASE_VERIFICATION_RUNBOOK.md`** (prepared 2026-12-01, not run). Its SQL was executed locally against the stand-ins (so typos are unlikely) and the test endpoint's logic was run under Node; the table below is the summary.

Use a free Supabase project and **dummy secrets**. The test target is a tiny Edge Function in the SAME project that logs each request and answers `200 {"id": "echo-1"}` (and `401` on demand), so nothing leaves the project and RunPod is not contacted.

| Step | Check | Pass criterion |
|---|---|---|
| V1 | Enable `pg_net`, `pg_cron` and Vault in the dashboard | all three listed as enabled |
| V2 | Apply 001, 003, 004 (not 005); set the two role passwords | the control row exists and is disabled; `SELECT public.mytrend_dispatch_via_pg_net()` returns 0 and sends nothing |
| V3 | Store dummy secrets `runpod_api_key` and `runpod_endpoint_id`; point `base_url` at the Edge Function; check the stand-in signature: `\df net.http_post` and `\d net._http_response` | the signature matches what 004 assumes (named arguments `url`, `body`, `headers`, `timeout_milliseconds`; the response table has `id`, `status_code`, `created`); if not, fix 004 before going on |
| V4 | Enable, insert one test job, call the function by hand | one request reaches the Edge Function with the right body and header; `dispatch_request_id` is `pgnet:<n>`; `net._http_response` shows status 200 for that id; a second call right away sends nothing |
| V5 | Make the Edge Function answer 401, send another test job, call twice | the second call pauses the sender with the "client error" reason and sends nothing |
| V6 | Remove a Vault secret | the next call pauses with the "secret" reason |
| V7 | Apply 005 | `cron.job` lists `mytrend-dispatch`; `cron.job_run_details` shows successful runs; inserting a job triggers a send within about a second |
| V8 | `SELECT public.mytrend_dispatch_pause('test over')`, then `cron.unschedule` and drop the trigger | nothing is sent any more |
| V9 | Look at how long `net._http_response` rows are kept and how many requests per minute `pg_net` allows | long enough to cover the 15-minute pause window; well above 20 per minute |

Only after V1 to V9: the owner decides whether to put the real RunPod endpoint id and key in Vault, set `base_url` back to RunPod's, and enable the sender. That step contacts RunPod and needs its own approval, a working API key (the earlier 401 is unresolved) and the cost cap of the Serverless test plan.
