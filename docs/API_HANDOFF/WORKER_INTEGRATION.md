# API <-> GPU worker: the integration contract (2026-12-02)

Audience: the engineer who connects the real GPU worker to the production API. **Nothing here requires changing the worker or the API routes.** Nothing has been deployed; the real chain was never run end to end.

## 1. The boundary is one table

```
App --Bearer JWT--> API (web/) --INSERT queued row--> PostgreSQL `public.jobs` <--claims / progress / done / failed-- GPU worker (worker/)
                       |  photos (private storage)                                     |
                       +--> uploads/<job_id>.<jpg|png>  [uploads/<job_id>_2.<jpg|png>]  +--> outputs/<job_id>.mp4 ; photos deleted after the job
 App <-- signed, short-lived link <-- API (reads the row, never the bytes)
```

* The API **never calls the GPU or RunPod.** It inserts a queued job and reads the row. The worker owns every later state change. Two different database roles enforce this (`mytrend_api`: insert + limited select, row-level security per user; the worker's own role).
* Waking a worker for a queued job is **dispatch**, done by the database (`infra/sql/004`, `005`: pg_cron + pg_net) or by `scripts/dispatcher.py`; design and cost bounds: `docs/DISPATCH_DESIGN.md`. Both are written and tested against stand-ins only; **neither is applied anywhere.**

## 2. What the API writes (verified in `web/lib/db_pg.ts`, `web/lib/service.ts`)

One INSERT per new job, in one transaction bound to the user (advisory lock per user, so the cap cannot race):

| Column | Value |
|---|---|
| `id` | 24 lowercase hex characters, random |
| `user_id` | the JWT `sub` (the identity provider's user id) |
| `template_id` | an id that is active in the registry AND listed in the catalog |
| `idem_key` | SHA-256 of `user_id|template_id|photo sha` (two-person: `...|photo sha|photo_2 sha`, in order). An identical live request returns the existing job |
| `state`, `progress`, `attempts` | `queued`, 0, 0 (the database policy refuses anything else) |
| `input_key`, `input_key_2` | `uploads/<id>.jpg|png`, and for a two-person template `uploads/<id>_2.jpg|png` (else NULL) |
| `created_at`, `updated_at` | the database clock (`public.mytrend_now()`) |

Before the insert the API has validated both photos exactly as the worker would (JPEG/PNG magic bytes, at most 10 MB, 256 to 4096 px per side, the 18+ confirmation per person, two different photos for a two-person template) and stored them in private storage. If the insert fails, the stored photos are deleted. This port is proven identical to the Python rules by `web/test/parity.test.ts` (fixtures generated from the real worker code) and `worker/tests/test_web_parity_fixtures.py`.

Also in the API's database footprint: `public.job_reports` (migration 008): one row per user and job when the app's report button is used. The worker neither reads nor writes it.

## 3. What the worker does (existing behaviour, `worker/`)

| Step | Detail |
|---|---|
| Event | `{"input": {"job_id": "<24 hex>"}}` (or `{"action": "process", "job_id": ...}`); `{"action": "health"}` for readiness. Nothing large travels in the event; duplicates are harmless (the claim is atomic) |
| Claim | oldest queued job becomes `processing` (`attempts + 1`, a lease of 300 s with heartbeats); one active job per worker |
| Render | one FaceFusion pass (one person) or two passes (two people), Pixel Boost 512, per-job timeout 240 s, then output checks and the baked "AI Generated" label check |
| Success | writes `outputs/<job_id>.mp4`, deletes the photo(s), sets `completed`, `progress` 100, `finished_at` |
| Failure | sets `failed` with an `error_code` and `finished_at`; deletes the photo(s). Infrastructure faults go back to `queued` (at most 2 runs per job); a dead worker's lease expires and the job is requeued or failed `WORKER_LOST` |
| Backstops | a job not finished 24 h after creation is failed (`EXPIRED`), an upload no job references is deleted after 1 h, a job never delivered is failed `DISPATCH_FAILED` |

The API turns `error_code` into the user's `message`, `category` (`photo` or `service`) and `can_retry` through the ported `public_view`; **the raw code never reaches the app.** `output_key` must be exactly `outputs/<job_id>.mp4` or the API answers `410 VIDEO_UNAVAILABLE`.

## 4. The code seam for a direct-dispatch backend (optional, not needed for the database route)

`web/lib/worker_port.ts` defines `WorkerNotifier { jobQueued({jobId}) }`. `submitJob` calls it once after a NEW job row is stored. It receives only the job id; it is time-limited (2 s) and best-effort, so it can never fail or slow a submission, and a lost notification is covered by the database dispatcher. The default is a no-op (`database-dispatch`). A future adapter that posts `{"input":{"job_id": ...}}` to a RunPod Serverless endpoint would implement this interface and be assigned in `runtimeFromEnv`; it needs the endpoint, a working API key (the current key answers 401) and a cost cap, and **must not be added without the owner's approval.** For development, `API_STORE=memory` simulates progress with no worker at all; the mock server (`mock_server/`) answers the contract with fake data.

## 5. What connecting the real worker requires (in order; every external step needs the owner's approval)

1. **Database.** A Supabase (PostgreSQL 16) project. Apply `infra/sql/001_jobs.sql`, `003_dispatch.sql`, `006_duo.sql`, `007_api.sql`, `008_reports.sql`, in that order (each is idempotent). Set the passwords of the roles `mytrend_api` and `mytrend_worker` (never in git). Then run the owner's verification runbook (`docs/DISPATCH_DESIGN.md` section 10) before dispatch SQL 004/005.
2. **Auth.** Supabase Auth issues the user tokens; set `AUTH_ISSUER`, `AUTH_AUDIENCE`, and either `AUTH_JWKS_URL` (asymmetric, preferred) or `AUTH_JWT_SECRET`. Registration and login are done by the app against Supabase Auth directly; the API only verifies tokens. Anonymous sign-ins are refused.
3. **Storage.** An R2 (S3-compatible) bucket with separate credentials for the API (put/delete/head/get on `uploads/` and `outputs/`) and the worker. A CORS rule for browser downloads. A lifecycle rule on `outputs/` equal to `VIDEO_RETENTION_DAYS` (or schedule `npm run sweep -- --apply`). Test a presigned link against the real bucket (never done).
4. **Templates.** A real registry (original or licensed footage only, real SHA-256, `frames`, `fps`, size, `faces`) loaded by the worker, and a catalog file with the display data (`docs/API_HANDOFF/TEMPLATE_CATALOG_CHECKLIST.md`). In production the API runs the strict review and withholds any listed template that is restricted, a placeholder or too long; set `TEMPLATE_FILES_ROOT` where the API can see the files to also withhold missing ones.
5. **Worker image.** Rebuild the worker image (it must contain the fast output check and `verify_swap.py` together), push to the registry, create the RunPod Serverless endpoint. Needs a working RunPod API key and an agreed cost cap.
6. **Dispatch.** Apply `004`/`005` with the endpoint URL and key stored in the database vault, or run `scripts/dispatcher.py` somewhere small. Bounds: at most 4 events per job, back-off 120 s x 2^n.
7. **API hosting.** A plain Node server or container (a two-photo upload is about 20 MB, above serverless body limits), `NODE_ENV=production`, exact `API_CORS_ORIGINS`, `TRUST_PROXY=1` behind a proxy that appends the client address, a global rate limit at the edge.
8. **First real test** with a cost cap: one job through app -> API -> database -> dispatch -> worker -> R2 -> signed link, then read the real `stage_seconds` (`scripts/perf_stage_report.py`).

## 6. What guards this boundary today

| Guard | Where |
|---|---|
| API-created jobs claimed, rendered (stand-in FaceFusion), completed and failed by the REAL worker code and store, one- and two-person | `web/test/integration/worker_compat.test.ts` (throwaway PostgreSQL) |
| Worker rules cannot change without the TypeScript port | `worker/tests/test_web_parity_fixtures.py` + `web/test/parity.test.ts` |
| The API role can do nothing but insert queued jobs, read its own rows, and add reports | `worker/tests/test_api_role_pg.py` (007), `web/test/integration/pg*.test.ts` (007, 008) |
| Every response and status code matches the OpenAPI contract | `web/test/contract.test.ts` |
| The worker is told only a job id | `web/test/worker_port.test.ts` |

**If the worker's error codes, messages, validation limits or idempotency keys change, regenerate the fixtures (`py -3.12 -I scripts/gen_web_parity_fixtures.py`) and port the change to `web/lib`.**

## 7. Local worker chain (2026-12-03)

For development without PostgreSQL or a GPU, the API can share job state and storage with a worker running on the same computer (`API_STORE=sqlite`, `WORKER_NOTIFIER=local-http`, `worker/local_server.py`). Same boundary, same rows, same keys; development only, refused in production. See `docs/LOCAL_WORKER_INTEGRATION.md`.
