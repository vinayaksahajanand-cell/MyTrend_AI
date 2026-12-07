# Mytrend_AI API status (updated 2026-12-04; contract `openapi.yaml` v0.2.0, no route or schema change in this update)

**The HTTP API is implemented and tested locally. It is NOT deployed: there is no staging or production URL yet.** It lives in `web/` (Next.js route handlers) on top of the existing job database, storage layout and Python GPU worker, which are unchanged. The package from 2026-12-02 (v0.1, contract only) was upgraded in place; the mock server still works for building without a backend. Nothing was deployed, uploaded or paid for.

Legend: **IMPLEMENTED** = code exists and passes the tests listed below (local only). **MISSING** = does not exist. **MOCK** = also answered by `mock_server` (fake data).

## 1. Endpoints

| # | Endpoint | Status | Notes |
|---|---|---|---|
| 1 | `GET /v1/health` | IMPLEMENTED, MOCK | checks the database; no internal detail |
| 2 | `GET /v1/templates` | IMPLEMENTED, MOCK | facts from the worker's registry + display data from a catalog file; **the real catalog content (titles, previews, slot labels) still has to be authored** (`web/data/dev` is sample data) |
| 3 | `GET /v1/templates/{id}` | IMPLEMENTED, MOCK | unknown, unlisted and inactive ids are the same 404 |
| 4 | `POST /v1/jobs` (one-person **and** two-person) | IMPLEMENTED, MOCK | the template's `faces` decides; all worker rules and messages preserved |
| 5 | `GET /v1/jobs/{id}` (status) | IMPLEMENTED, MOCK | |
| 6 | `GET /v1/jobs` (history / My Videos) | IMPLEMENTED, MOCK | newest first, opaque cursor |
| 7 | `GET /v1/jobs/{id}/video` (download link) | IMPLEMENTED, MOCK | S3/R2 presigned link or signed local link; **presigning against a real bucket was never run** (no bucket exists) |
| 8 | `GET /v1/media/{token}` | IMPLEMENTED (development / no-GPU staging only) | disabled with the S3/R2 driver; not part of the app's contract |
| 9 | `POST /v1/jobs/{id}/report` | IMPLEMENTED, MOCK | `202 {status: received}`; own jobs only (another user's job is the same 404); one report per user per job; stored in `public.job_reports` (migration 008, row-level security). Reviewing reports is an operator task: no moderation endpoint yet |
| 9a | `DELETE /v1/jobs/{id}` and `DELETE /v1/jobs/{id}/video` | IMPLEMENTED (local, fake S3, throwaway PostgreSQL; not deployed, no real bucket) | `204` empty body; owner only (another user's or unknown job = 404); active job `409 JOB_NOT_COMPLETED`; the video object is deleted FIRST, the job row SECOND, `204` only when both are done, storage or database failure `503` (safe to repeat); `.../video` deletes only the file (job stays, link then `410`) and is idempotent. Needs `infra/sql/009_delete.sql` on a real database (the API role may delete only a finished job of the bound user). Photos, reports and account deletion: not touched here. Client: `deleteJob`, `deleteJobVideo` (`examples/mytrend_client.ts`, `.mjs`, `frontend/src/api/`); mock server: same routes, messages and order, plus the failure header `X-Mock-Delete-Failure`; app: delete buttons with a confirmation step on My videos and on the video screen. |
| 9c | `DELETE /v1/jobs` (delete ALL my finished videos) and `video_expires_at` on completed jobs | IMPLEMENTED (local, fake S3; not deployed) | `200 {deleted, remaining}`, at most 100 per call; any running job: `409`, nothing deleted; failures `503` after the jobs already done (repeat is safe); reports kept; the sign-in account is NOT touched (identity provider). `video_expires_at` = `finished_at` + retention, only for completed jobs when `VIDEO_RETENTION_DAYS` is set; the app shows 'available until' and an Expired label. Client `deleteAllJobs()`, mock (`MOCK_RETENTION_S` for expiry), app: Delete all my videos on My videos. |
| 9b | `GET /v1/openapi.yaml`, `GET /v1/docs` | IMPLEMENTED (not part of the app contract) | the contract and Swagger UI served by the API itself; public; `API_DOCS=0` switches them off |
| 10 | Credits, Razorpay, delete-MY-ACCOUNT (the per-job delete above exists), admin | **MISSING** | deliberately not built yet; the job cap is not tied to credits |

New since v0.1 (the spec `openapi.yaml` v0.2 documents them): `410 VIDEO_UNAVAILABLE` on the video link, `slot_labels` and `description` on templates, `415` for a non-multipart upload, `503 SERVICE_UNAVAILABLE` and `500 INTERNAL` on every route, and the `X-Request-Id` response header.

## 2. What was verified, and how

| Evidence | Result |
|---|---|
| Worker rules ported exactly: error codes/messages/categories, 24 image-validation samples, idempotency keys, 28 job views, checked against fixtures generated from the REAL Python worker code | all identical (`web/test/parity.test.ts`); a Python test fails if the worker rules change without the port |
| Authentication: valid token, wrong secret, expired, wrong issuer/audience, wrong algorithm, unsigned token, tampered payload, anonymous/anon-role, bad subject, JWKS (RS256) incl. algorithm confusion | all behave correctly (`web/test/auth.test.ts`) |
| Every endpoint's behaviour, user isolation, strict form parsing, body limits, cleanup of photos on every failure, signed downloads, CORS, privacy (no photo bytes in responses or logs) | 39 API tests |
| The shipped frontend client against the real handlers (refresh-and-retry on 401, polling resilience, upload progress incl. abort and errors, all error mappings) and the generated JavaScript copy | 20 tests; 15 of 16 deliberate breakages caught (the 16th is an equivalent change) |
| The sample page in a **real headless browser** (Edge) against the real local API and against the mock: cross-origin calls with the Authorization header, XHR upload progress, polling, `<video>` playback of the signed link, Blob download, readable error bodies | 10 of 10 checks on both servers (`npm run browser:check`) |
| Real responses vs `openapi.yaml`: schemas, documented status codes, every example, status labels | contract tests pass |
| Real PostgreSQL 16 (throwaway container, `mytrend_api` role): isolation, parallel submissions keep the cap at exactly 2, parallel identical requests collapse to one, keyset history paging, DB-down handling | pass (also `worker/tests/test_api_role_pg.py`: the database itself refuses cross-user reads, updates, deletes, internal columns) |
| **Real Python worker** claims, validates, completes and fails jobs the Node API created (one-person, two-person JPEG+PNG, a failure with the worker's own message), and deletes the photos through the API-written keys | pass, 5 consecutive runs |
| Real Next.js build and server over HTTP: the developer's demo (11 checks), a 21 MB two-photo upload stored byte-exact, a 26 MB body refused with 413, CORS allow/deny | pass |
| 34 deliberate breakages of the security-critical code (auth, isolation, cap, cleanup, limits, CORS, signed links) | 32 caught; the 2 survivors are redundant defence-in-depth checks whose removal changes no behaviour |
| `npm audit` | 0 vulnerabilities |

Full commands and counts: `web/README.md`.

## 2b. API quality review for frontend developers (2026-12-02)

Reviewed on the running real server (about 20 probes: unusual methods, trailing slashes, odd ids and headers, wrong content types, oversize bodies, CORS) and against `openapi.yaml`.

| Finding | Action |
|---|---|
| `Authorization: bearer <token>` (lowercase scheme) was refused although RFC 7235 makes the scheme case-insensitive and many HTTP libraries send it lowercase | **Fixed** (accepted in any case; tests added) |
| `/v1/jobs/` (trailing slash) answered a `308` redirect, and a browser cannot follow a redirect on a CORS preflight | **Fixed** (both forms work; verified including the preflight) |
| An invalid media-link token said "Job not found." (development-only route) | **Fixed** (says the link is not valid or has expired) |
| An unsupported method on a known path (for example `DELETE /v1/jobs`) answers a bare `405` with no body | **Left as is** and documented: no app should send it; fixing it would add a new status to the contract |
| `INVALID_REQUEST` always has `category: "photo"` (the worker's classification), also for a bad query parameter | **Left as is** and documented: it is a client bug there, never show "retake your photo" |
| Failed-job screens could not be seen on the real local API (the simulation always succeeded) | **Added** (development only): templates `mock_fail_no_face`, `mock_fail_duo`, `mock_fail_service` always fail, on the real local API (`DEV_SIMULATE_FAILURES`) and on the mock |
| Status codes and messages against the spec | consistent: 20 responses probed, every JSON error uses the one envelope, every status is documented (contract tests); no change to the request/response contract |
| The frontend needs backend secrets? | **No.** The examples need `API_BASE_URL` and the user's access token only; a test fails if an example or a guide code block mentions RunPod, storage, database or signing secrets, or contains anything that looks like a credential |

## 2c. Developer tooling added (all local, all tested)

`npm run setup:local` (safe `.env.local` with random secrets), `npm run token`, `npm run mock`, `npm run demo`, `npm run demo:failures`, `npm run browser:check` (real headless browser), `npm run build:examples` / `check:examples` (the `.mjs` files are generated from the `.ts`, so they cannot drift), `npm run typecheck:examples`, `npm run catalog:check` (template readiness, see `TEMPLATE_CATALOG_CHECKLIST.md`). Switching between the mock and the real API needs configuration only (`API_BASE_URL`, token): both ran the same demos, the same failure demo and the same real-browser page, all passing.

## 2d. Production API work, stage 2 (2026-12-02, branch `feature/production-api`; local only, nothing deployed)

| Addition | Evidence |
|---|---|
| Rate limiting (`429 RATE_LIMITED`, `Retry-After`, per user and per trusted address; writes stricter than reads) | `web/test/ratelimit.test.ts` (10) |
| Postman collection + REST guide | `web/test/postman_collection.test.ts` (static validation and the whole collection executed on the real handlers and on the mock: all embedded Postman tests pass) |
| Client + mock + app deletion | `web/test/client_delete.test.ts` (7: typed errors 401/404/409/503, history after delete, video-only keeps the job, refresh-once on 401, and ONE scenario run on the real handlers AND the real mock server with identical traces), `mock_server/test_mock_server.py` TestDelete (7), `test_contract.py` (needs pyyaml/jsonschema: not run here), `web/test/contract.test.ts` (delete responses vs the spec), `frontend/test/e2e_delete.mjs` (20 browser checks) |
| `DELETE /v1/jobs/{id}`, `DELETE /v1/jobs/{id}/video` + `infra/sql/009_delete.sql` | `web/test/delete.test.ts` (32: both storage drivers, ownership, idempotency, ordering, storage and database failures, links and history afterwards), `web/test/delete_sqlite.test.ts`, `web/test/integration/pg_delete.test.ts` (4, real PostgreSQL: the database itself deletes only the bound user's finished rows) |
| `POST /v1/jobs/{id}/report` + `infra/sql/008_reports.sql` | `web/test/report.test.ts` (7), `web/test/integration/pg_report.test.ts` (5, real PostgreSQL: the database itself refuses a report about another user's job, a forged user id, an update, a delete, and reading other users' reports); the contract test covers the 202/400/401/404 answers |
| `GET /v1/openapi.yaml` and `GET /v1/docs` (Swagger UI 5.17.14, subresource-integrity hashes, strict CSP; "Try it out" calls the same server) | `web/test/docs.test.ts` (6) |
| Video retention (`VIDEO_RETENTION_DAYS`, 410 after it) and the operator sweep `npm run sweep` (dry run by default; only `outputs/<id>.mp4`; never photos or templates; refuses a retention under one day) | `web/test/retention.test.ts` (12) |
| Strict template availability in production: a LISTED template that is restricted, a placeholder, an example/mock id, longer than 10 s, or with a bad or missing video file is withheld (logged by id and field only); no template content was added | `web/test/catalog_strict.test.ts` (10) |
| Worker notification port (`web/lib/worker_port.ts`) and `WORKER_INTEGRATION.md` | `web/test/worker_port.test.ts` (5) |

## 2e. Handoff completion, 2026-12-04 (documentation, specification and tests only; no route, worker, template, consent or Session 2 change)

| Item | Result |
|---|---|
| `npm run docs:check` was failing | **Cause: the API was not running** (the check needs it; it printed five confusing FAILs). Nothing was wrong in the docs page. With `npm run dev` running it passes 6/6. The script now stops with a clear message and exit code 2 when the API does not answer, and no check was weakened |
| Idempotency was under-specified | Verified in code and tests: an identical request returns `200` + `created: false` while the existing job is queued, processing **or completed**; a failed or deleted job does not block (`202`). Spec (both copies), `FRONTEND_GUIDE.md` and `API_LIFECYCLE.md` now say so; new test `web/test/job_idempotency.test.ts` (3 tests) covers the completed and delete cases that were missing |
| 24 h expiry was described as automatic | It is implemented in SQL and the worker janitor but **runs nowhere yet**; the spec and guide now say so |
| `video_expires_at`, `Retry-After` | Already implemented and documented; checked again. `X-RateLimit-*` headers and an `Idempotency-Key` header do **not** exist and are listed as future requirements |
| New documents | `API_LIFECYCLE.md` (states, transitions, timeouts, retries, stale-job rules), `PRODUCTION_BLOCKERS.md` (one list), `TEMPLATE_CATEGORY_PROPOSAL.md` (proposal for the catalogue owner; nothing implemented) |
| Updated | `README.md` (accurate intro, run modes, how to test), `FRONTEND_GUIDE.md`, `.env.example` (`DEV_SIMULATE_FAILURES` added, no values), `openapi.yaml` (both copies identical) |
| Test run | `npm run typecheck` clean; `npm run test:unit`: 500 passed, 1 skipped (36 files); mock server and contract tests (Python): 41 run, OK, 4 skipped; `npm run docs:check`: OK |
| Not re-run in this update | the PostgreSQL integration tests and the real-worker integration tests (they need a Docker engine: `py -3.12 scripts/run_web_tests.py`), `browser:check`, `container:smoke`, `compose:smoke` |

Behaviour worth knowing that the old text did not say: asking again for a **completed** video with the same photo and template returns that video (`200`, `created: false`) until the user deletes it.

## 3. Caveats the developer must know

* **Not deployed.** Build against the mock, or run the real API locally (`web/README.md`). The staging URL will come from the owner.
* **Nothing processes a job in production yet.** The API inserts a queued job; the GPU worker is started by the database dispatch (pg_cron + pg_net, designed in `docs/DISPATCH_DESIGN.md`, not applied) and a RunPod endpoint that does not exist yet. The no-GPU local run simulates progress and returns one sample video.
* **Product quality is not signed off** (the project's 80%-acceptable-on-50-adult-selfies gate is not met); measured GPU time is roughly 20 to 55 s per video; end-to-end time through the production queue is UNKNOWN.
* **Video retention: the mechanism exists, the number is the owner's decision.** `VIDEO_RETENTION_DAYS` (placeholder 30): after it the link answers `410 VIDEO_UNAVAILABLE` even if the file is still stored; `npm run sweep` (dry run by default) or an R2 lifecycle rule reclaims the storage. Photos are deleted after every job. Plan for `410 VIDEO_UNAVAILABLE`.
* **Authentication** expects Supabase Auth tokens. A real login flow cannot be tested until a Supabase project exists; locally use `web/scripts/mint-dev-token.mjs`.
* **Container:** `web/Dockerfile` builds the API as a plain Node container and `npm run container:smoke` proves it locally (18/18: health, auth, fail-closed configuration, graceful shutdown): `docs/CONTAINER.md`. Not pushed or deployed.
* **Hosting is an open decision:** a two-photo upload is about 20 MB and serverless hosts such as Vercel cap request bodies at about 4.5 MB, so host the API on a plain Node server/container (recommended) or switch to direct-to-R2 uploads (`web/README.md`).
* **Browser downloads from R2** need a CORS rule on the bucket.
* **Rate limiting is per API instance** (defaults: 240 reads and 10 job submissions per user per minute, 600 requests per address per minute behind a trusted proxy; `429 RATE_LIMITED` with `Retry-After`). With several instances, also put a global limit at the edge. The per-user cap of 2 active jobs (`TOO_MANY_JOBS`) is separate.
* **Policy rules the app must follow:** an 18+ tick for every person whose face is used, camera-only capture in v1, the "AI Generated" label baked into every video and never hidden, no photos in logs or analytics.

## 4. What it takes to go live (owner steps; none done). The consolidated, up-to-date list is `PRODUCTION_BLOCKERS.md`.

1. Supabase project: apply `infra/sql/001, 003, 006, 007`, set role passwords, run the owner's verification runbook.
2. Storage bucket (R2) and credentials; test a presigned link against it.
3. Apply the dispatch SQL (004/005) with the RunPod endpoint; create the endpoint; a real end-to-end test with an approved cost cap (the RunPod API key currently answers 401).
4. Author the real template registry + catalog; decide video retention.
5. Choose the host (above), set the production environment (`web/.env.example`), put rate limiting in front, deploy.
6. Then: the report endpoint, credits/Razorpay, delete-my-data, a minimal admin.
