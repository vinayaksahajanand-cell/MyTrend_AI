# Serverless-only production: deployment runbook (PREPARED 2026-12-07, NOTHING RUN)

**This is a separate path from the persistent Pod.** `docs/API_DEPLOY_RUNBOOK.md` section 9 (`hosted_pod_worker.py`, the GPU controller, a Pod, SSH) is the Pod path. Do NOT run both against one database: a Pod controller session that is not ready blocks every claim, including Serverless workers (migration 014). In a Serverless-only deployment: no Pod, no controller process, no `hosted_pod_worker`, no `gpu_controller.py`, no SSH key, no `--lifecycle-policy`.
Nothing here creates an account, credential, endpoint or GPU worker, or pushes an image; each step is yours, with your own approval. Facts about RunPod, Supabase and Cloudflare are second-hand (unverified) until the first supervised test (`docs/SERVERLESS_FIRST_TEST.md`).

## 1. Verified locally (2026-12-07)
* Claim gate ON (`claim_gate=True`, the production setting), NO controller state (no `gpu_session` row): `gpu_claims_blocked()` is false; a worker claims and completes a job through the handler; duplicate delivery renders once (in process and across two OS processes); a worker killed mid-job is recovered and another worker finishes it (attempt 2); the retry limit still ends in `WORKER_LOST`. `worker/tests/test_serverless_gate_pg.py` (10 tests including the consent gate, throwaway PostgreSQL 16, passes).
* Production configuration fails closed (3 tests): production needs `STORE_BACKEND=postgres`, `DATABASE_URL`, `GPU_CLAIM_GATE_ENABLED` exactly `1` and `CONSENT_WORDING_VERSIONS`; the test-only bootstrap stays off.
* Migration order below applied twice (idempotent) on a throwaway PostgreSQL 16; running 012 without 010 is refused.

## 2. Migrations, exact order (admin connection; each file idempotent, no password inside)
| # | File | Why Serverless needs it |
|---|---|---|
| 1 | `001_jobs.sql` | jobs table, recovery functions, role `mytrend_worker` |
| 2 | `003_dispatch.sql` | event re-dispatch, role `mytrend_dispatcher` |
| 3 | `006_duo.sql` | second photo key for two-person jobs |
| 4 | `007_api.sql` | role `mytrend_api`, row-level security |
| 5 | `008_reports.sql`, 6 `009_delete.sql` | report and delete features of the API |
| 7 | `010_gpu_controller.sql` | **required by the claim gate** (its tables and the `mytrend_controller` role); stays empty in Serverless-only |
| 8 | `011_gpu_demand.sql`, 9 `013_gpu_pause.sql` | required in the chain (012 and 014 depend on them); unused by Serverless |
| 10 | `012_gpu_claim_gate.sql`, 11 `014_gpu_ready_gate.sql` | `public.gpu_claims_blocked()` and the claim guard on `jobs`; the worker calls it on every claim (`GPU_CLAIM_GATE_ENABLED=1` is mandatory in production) |
| 12 | `015_photo_consent.sql` | photo declarations: the API inserts, the worker verifies before every render (section 6) |
| 13 | `004_pg_net_dispatch.sql` | the in-database event sender; needs the extensions `pg_net` and Supabase Vault; **disabled until you enable it** |
| 14 | `002_pg_cron_recovery.sql` (optional) | extra stale-job recovery; needs `pg_cron`. The dispatch sweep also recovers dead workers. |
| last | `005_pg_net_schedule.sql` | the schedule and insert trigger; ONLY after `docs/SUPABASE_VERIFICATION_RUNBOOK.md` V1-V9 pass |
Then set four passwords yourself (never in a file in the repo): `ALTER ROLE mytrend_api|mytrend_worker|mytrend_dispatcher|mytrend_controller PASSWORD '<random>'`. The controller role is never used in Serverless-only; give it a random password you discard. Use TLS (`sslmode=require`) and the session-mode pooler port (5432), not transaction mode.
Simplification (owner/Session 2 decision, NOT made here): the 010-014 chain exists only to satisfy the production claim-gate rule. A "serverless" mode with the gate off would drop it, but that weakens a safeguard and was not changed.

## 3. Worker (Serverless endpoint) environment: names only
Non-secret: `MYTREND_ENV=production`, `STORE_BACKEND=postgres`, `GPU_CLAIM_GATE_ENABLED=1`, `STORAGE_BACKEND=s3`, `S3_ENDPOINT`, `S3_BUCKET`, `S3_REGION=auto`, `TEMPLATES_SOURCE=storage`, `TEMPLATES_REGISTRY_SHA256=<pin>`, `JOB_TIMEOUT_S` (120), `EXECUTION_BUDGET_S` (200; the endpoint execution timeout must be at least +30 s), `RATE_PER_HOUR=<console rate>`, **`CONSENT_WORDING_VERSIONS=<approved wording id(s)>`** (required in production); optional `DB_CONNECT_TIMEOUT_S`, `DB_STATEMENT_TIMEOUT_MS`, `DB_LOCK_TIMEOUT_MS`, `JANITOR_EVERY_S`.
Template fetching (`TEMPLATES_FETCH`, added 2026-12-18): `eager` (the default, and what a worker does when the name is not set) downloads and hash-checks every active template at start-up, so the cold start grows with every published template (37 templates, about 356 MB, took about 111 s on 2026-12-18). `lazy` fetches only `registry.json` at start-up and fetches the video (and the matte files) of the template a job needs, once per worker, with the same SHA-256 check, size cap, retries and atomic write; it needs `TEMPLATES_SOURCE=storage`. Switch by setting `TEMPLATES_FETCH=lazy` on the endpoint (a new release); to go back set `eager` or remove the name. A missing or corrupt template file then fails that job with `TEMPLATE_INVALID` (not retried); a storage outage while fetching gives `STORAGE_ERROR` (retried). `health` shows `template_sync.mode`, `fetched`, `reused` and `failed` (template ids and fixed words only). Not changed: the optional `TEMPLATES_REGISTRY_SHA256` pin.
Secret (entered by you in the endpoint settings, never in a file): `DATABASE_URL` (role `mytrend_worker`), `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`.
Must NOT be set: `ENABLE_TEST_SUBMIT`, `TEST_SUBMIT_ALLOWED_SHA256` (test only, removed after), `JOBS_DB_PATH`, `LOCAL_STORAGE_DIR`. Models, manifests, FaceFusion, `verify_swap.py` are inside the image (defaults).
API (Session 1): **`CONSENT_WORDING_VERSION=<the same id>`** (required in production), `STORAGE_DRIVER=s3` plus the `S3_*` names with the API's own token, its database role `mytrend_api`, `WORKER_NOTIFIER=database-dispatch` (default), `VIDEO_RETENTION_DAYS` with the same bucket lifecycle rule. Dispatcher secrets live in Supabase Vault: `runpod_api_key`, `runpod_endpoint_id`.

## 4. Endpoint and image
* Image: local only (`mytrend-worker:sls-verify-models`, 10.9 GB). **Not pushed.** A push to the private GHCR package and a read-only registry credential for RunPod need your approval.
* Endpoint (console, by you): `docs/SERVERLESS_TEST_PLAN.md` section 3 (A40-class, active workers 0, max workers 1 for the first test, concurrency 1, idle timeout, execution timeout 300 s, FlashBoot off at first, container disk 30 GB, no Network Volume, CUDA 13.2 or newer if filterable).

## 5. Order of operations (every step needs your approval where it spends, uploads or creates)
1. R2 bucket and tokens; free round-trip check (`docs/R2_SETUP_GUIDE.md`, `web/scripts/r2-check.mjs`).
2. Supabase project; migrations in section 2 (up to 015 and 004, NOT 005); passwords; dummy-secret verification V1-V9.
3. Publish the licensed registry and templates to R2 (`worker/template_sync.py`); record the registry SHA-256.
4. Push the image (approved), create the endpoint, enter secrets; `health` request (cold start, GPU, `cuda_active:true`).
5. Supervised test per `SERVERLESS_FIRST_TEST.md` section 6.
6. Only then: Vault secrets, `004` enabled, `005` applied, dispatch on. Alerts: `mytrend_dispatch_stats()` and failed `net._http_response`.
Rollback: `pg_cron` unschedule, `mytrend_dispatch_pause('...')`, set endpoint max workers 0, delete the endpoint; rollback SQL in `infra/sql/rollback/`.

## 6. Consent: Session 1's implementation, reviewed 2026-12-07 (it landed while this runbook was written)
* **API side:** migration `015_photo_consent.sql` and the transactional INSERT in `web/lib/db_pg.ts` (one row per person: both declarations, SHA-256 of the stored photo, wording id). Production API needs `CONSENT_WORDING_VERSION` (refused without it).
* **Worker side:** `worker/consent.py` (`ConsentGate`) wired in `worker/core.py` after the decode check and before any render time, and in `worker/serverless.py`: **in production the gate is always on and cannot be configured away**; production needs `CONSENT_WORDING_VERSIONS` (comma-separated approved wording ids) and the PostgreSQL store with migration 015.
* **Verified here against the real database (10 tests, `worker/tests/test_serverless_gate_pg.py`, claim gate on, no Pod controller):**
  * a solo job with a matching record (same photo SHA-256, 18+ and rights true, accepted wording) renders;
  * no record, a wrong photo hash or an unknown wording id: the job fails with `CONSENT_NOT_CONFIRMED`, **nothing renders**, the photo is deleted, no retry;
  * a duo needs a valid record for **every person**: only person 1, or person 2 recorded for a different photo, is refused with no render; both valid renders;
  * the database refuses to store a "no" (`adult_confirmed` / `rights_confirmed` are CHECKed true);
  * the worker role can SELECT but never INSERT, UPDATE or DELETE declarations;
  * a database error while reading the record stops the job without a render.
* **Therefore: "Serverless verifies stored 18+ and permission declarations for every person before rendering" is TRUE for the production configuration, as tested locally.** It records and enforces a user declaration; it cannot prove it is true (`docs/PRODUCTION_CONSENT_BLOCKER.md` section 3).
* **Still open:** the owner/legal approval of the wording and its id; the deny list and takedown commands (not built); retention of the records; the design's rule "`attested_at` not after the job's creation" is not enforced in the worker; Session 1's own tests for `consent.py` were not present at review time (mine above cover the worker path end to end). The owner allowlist (`CLAUDE.md`) is not used by the Serverless path; it stays the control for owner TEST photos on the Pod path and for `test_submit`.

## 7. Preflight: the two consent wording settings must agree
Before any deployment, run offline (reads two env files, prints names and problems only, contacts nothing):
`py -3.12 -I scripts/consent_wording_preflight.py --api-env <api.env> --worker-env <worker.env>`
It must end with `OK`: the API's `CONSENT_WORDING_VERSION` has to be one of the ids in the worker's `CONSENT_WORDING_VERSIONS`. A mismatch makes every job fail safely with `CONSENT_NOT_CONFIRMED`. Tested by `worker/tests/test_consent_wording_preflight.py` (matching, list, mismatch, missing, invalid, placeholder, secrets never printed). It compares the two settings only; it never relaxes the worker's gate.
