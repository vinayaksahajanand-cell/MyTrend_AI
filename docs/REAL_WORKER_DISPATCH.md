# Real-worker dispatch and abandoned-job handling (API side), 2026-12-03

**Status: implemented and tested against a FAKE worker and against the local Python stand-in worker (a sample clip). Real FaceFusion rendering is NOT operational through this path:** no remote worker adapter exists, no Pod was started, no GPU job ran. Demo mode is unchanged and still the default.

## 1. The layers (all in `web/lib/`)
| Layer | File | What it does |
|---|---|---|
| Notifier port | `worker_port.ts` | "tell the worker a job is queued" (id only, best effort). Default: `database-dispatch` (nothing to tell: the database dispatches) |
| Dispatch layer | `worker_dispatch.ts` | explicit answer from the worker (**accepted / rejected / unavailable**), ONE dispatch per job id, a timeout per attempt, bounded retries with doubling backoff (only for unavailable), a guarded state change on rejection |
| Adapters | `worker_http.ts` (loopback only, this computer), `FakeWorkerDispatcher` (tests) | the labelled boundary where a real remote worker would plug in. **No remote adapter exists and none was invented** |
| Queue-age policy | `queue_age.ts` | fails jobs that wait in `queued` too long (EXPIRED) and deletes their photos; development stores only |

## 2. Configuration (all off by default = demo mode / database dispatch)
| Variable | Meaning |
|---|---|
| `WORKER_NOTIFIER=local-http`, `WORKER_NOTIFY_URL=http://127.0.0.1:<port>/` | a worker on THIS computer (`worker/local_server.py`); loopback URLs only, refused in production |
| `WORKER_DISPATCH=on` | use the dispatch layer (needs the notifier above and a store that can fail a rejected job: SQLite or memory). Refused in production (no remote adapter) |
| `DISPATCH_MAX_ATTEMPTS` (1-10, default 3), `DISPATCH_TIMEOUT_MS` (50-30000, default 2000) | retry budget and per-attempt timeout |
| `QUEUE_MAX_AGE_SECONDS` (60-604800; unset = off), `QUEUE_SWEEP_SECONDS` (5-3600, default 60) | the queue-age policy. Memory and SQLite only; with PostgreSQL it is **ignored with a warning** (section 5) |

## 3. Job lifecycle and what the API does at each step
`submit` stores the job `queued` and dispatches it in the background (never delays or fails the submission). The worker then owns the row; the API only reads it.

| Event | Result (tested, memory and SQLite) |
|---|---|
| Worker **accepts** (HTTP 2xx) | job stays `queued` until the worker claims it |
| Worker **claims** and renders | `processing`, progress rises and never falls, then `completed` (video link works) or `failed` with the worker's fixed message |
| Worker **rejects** (HTTP 4xx except 408/429) | no retry; job `queued -> failed` with `DISPATCH_FAILED` (category service, can_retry) in one guarded statement that cannot touch a claimed or finished job; it can never be claimed afterwards |
| Worker **unavailable** (connection error, 5xx, 408/429, timeout, an adapter that throws) | retried up to the limit with backoff; then the job **stays queued** (nothing invented); the worker's own poll or the database dispatcher can still pick it up and finish it |
| **Timeout** | each attempt is aborted (abort signal) after its timeout; counted as unavailable |
| **Worker crash** mid-processing | the API never changes a `processing` job (the guards match only `queued`); recovery is the worker's lease or the database function, not the API |
| **Invalid response** from an adapter (null, a string, an unknown status, an array, ...) | counts as unavailable (retried, never accepted, never throws, never logged); a rejection without a usable reason is still a rejection with the word `unspecified` |
| **Duplicate dispatch** (concurrent, later, or after the job finished) | the worker is contacted once per job id; duplicates share the first result |
| **Accepted but never claimed** | with the queue-age policy on: failed `EXPIRED` after the limit, photos deleted, user message "This request took too long and was cancelled. Please try again." |

## 4. Queue-age policy (Phase D)
* One guarded atomic step in the store (`expireQueued`): `UPDATE ... WHERE state = 'queued' AND <untouched for longer than the limit>`. A job that is processing or finished is never touched; if the worker claims at the same moment, whoever acts first wins and the other matches no row (tested with the real SQLite store).
* **Age** = time since the job was created (memory) or since its LAST UPDATE (SQLite; the real worker refreshes `updated_at` on every claim, requeue and progress report), so a job the worker requeued is not expired because it was created long ago.
* **Photos:** after the state change the API deletes the four possible upload keys of that job (jpg/png, one or two photos; idempotent; a failure is ignored and logged by count only, the worker janitor and the bucket's 1-day `uploads/` rule are the backstops).
* The demo simulation is respected (a row that is logically processing or done is not "queued"). One sweeper per process (a development hot reload replaces the previous one); the timer never keeps the process alive. Logs: job ids and counts only.
* Error code `EXPIRED` already exists in the worker's table, so the app shows the existing fixed message.

## 5. PostgreSQL: limitation (nothing was changed in the database)
The API's database role (`mytrend_api`, `infra/sql/007_api.sql`, plus the guarded DELETE of `009_delete.sql`) has **SELECT and INSERT on jobs only**: no UPDATE, and no EXECUTE on `public.mytrend_expire_old`, which is granted to the **worker role only** (`001_jobs.sql`). Verified on a real PostgreSQL 16: the API role gets `permission denied` for both, the worker role can run the function. Granting the API role an UPDATE or a new function would be a production database permission change, which was deliberately **not made**. Therefore: with PostgreSQL the queue-age policy is **disabled** (the setting is ignored and a warning `queue_age_disabled` is logged), and the database's own mechanism applies: `mytrend_expire_old(max_age)` fails over-age **queued and processing** jobs with EXPIRED, scheduled by pg_cron every 10 minutes at 86400 s = 24 h (`infra/sql/002_pg_cron_recovery.sql`, **not applied anywhere yet**, no Supabase project exists). That function counts from `created_at` and also expires processing jobs, which the API-side policy deliberately does not.

## 6. Tests (unit and integration reported separately)
**Unit tests** (no worker process, fakes only): `test/worker_dispatch.test.ts` 17 (existing, preserved), `test/worker_lifecycle.test.ts` **19 new** (acceptance, claim, processing, progress, completion, rejection, unavailable worker, timeout, crash, 7 invalid-response shapes, duplicates; memory and SQLite), `test/queue_age.test.ts` **13 new** (guarded expiry on both stores, age from last update, claim/expire race, photo deletion, failures never throw, accepted-but-never-claimed end to end, configuration, PostgreSQL warning, the SQL grants, one sweeper).
**Integration tests:** `test/integration/dispatch_chain.test.ts` **4 new**: the API dispatch layer against the REAL Python worker core (`worker.local_server --stand-in`, loopback, shared SQLite and storage folder): accepted over HTTP with the worker's own poll set to 10 minutes (so the dispatch, not the poll, starts the job), rejected by a non-worker HTTP 422 server, unavailable dispatch with the worker's poll picking the job up, and a job nobody ever claims expiring with its photo deleted; `test/integration/pg_queue_age.test.ts` **2 new**: real PostgreSQL, the API role cannot update or expire, the worker role can run the database function; `test/integration/local_chain.test.ts` 4 (existing, still green).
Whole web suite with the real PostgreSQL and the Python worker: **521 passed, 1 skipped** (the opt-in live Postman run). `tsc` clean for web, examples and frontend; docs and OpenAPI checks pass; worker suite OK (untouched code). Browser regression against both localhost start commands: `npm run dev` (mock only): `e2e.mjs` 34/34; `npm run dev:local-templates`: `e2e_templates.mjs` 27/27, `e2e.mjs` 34/34, `npm run browser:check` OK (job submission, status transitions, progress, completion, failure messages, result delivery, demo mode, the five-template gallery).

## 7. What this does NOT do (remaining requirements for real rendering)
* **No remote worker adapter exists.** `WORKER_DISPATCH=on` is refused in production; the shipped adapter talks to a worker on this computer only. A remote adapter would be new code for an owner-approved endpoint (RunPod Serverless or the Pod path), which does not exist and was not invented.
* The real renderer is FaceFusion on a GPU: an owner-started Pod, the cost approval, a fresh written consent statement for the exact photo, the 13-model download and the manual Stop (`docs/REAL_SOLO_READINESS.md`). The localhost dispatch tests use the stand-in worker, which copies a sample clip.
* A 2xx answer from the notify URL counts as "accepted" (the local worker answers 202 `{accepted: true}`); the body is not validated, so a non-worker server on that loopback port would be misread as a worker. The queue-age policy bounds the harm (the job expires); validating the body would be a small hardening of `worker_http.ts`.
* PostgreSQL queue-age expiry (section 5), the API-side photo cleanup after a rejected dispatch (only the expiry path deletes photos; the worker janitor and the bucket rule cover the rest), and a retry policy across API restarts (the dispatch memory is per process; the worker's poll and the database dispatcher are the safety net).
