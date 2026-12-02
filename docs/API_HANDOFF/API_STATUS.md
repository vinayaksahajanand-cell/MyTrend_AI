# Mytrend_AI API status (2026-12-02, v0.2)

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
| 9b | `GET /v1/openapi.yaml`, `GET /v1/docs` | IMPLEMENTED (not part of the app contract) | the contract and Swagger UI served by the API itself; public; `API_DOCS=0` switches them off |
| 10 | Credits, Razorpay, delete-my-data, admin | **MISSING** | deliberately not built yet; the job cap is not tied to credits |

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
| `POST /v1/jobs/{id}/report` + `infra/sql/008_reports.sql` | `web/test/report.test.ts` (7), `web/test/integration/pg_report.test.ts` (5, real PostgreSQL: the database itself refuses a report about another user's job, a forged user id, an update, a delete, and reading other users' reports); the contract test covers the 202/400/401/404 answers |
| `GET /v1/openapi.yaml` and `GET /v1/docs` (Swagger UI 5.17.14, subresource-integrity hashes, strict CSP; "Try it out" calls the same server) | `web/test/docs.test.ts` (6) |
| Video retention (`VIDEO_RETENTION_DAYS`, 410 after it) and the operator sweep `npm run sweep` (dry run by default; only `outputs/<id>.mp4`; never photos or templates; refuses a retention under one day) | `web/test/retention.test.ts` (12) |
| Strict template availability in production: a LISTED template that is restricted, a placeholder, an example/mock id, longer than 10 s, or with a bad or missing video file is withheld (logged by id and field only); no template content was added | `web/test/catalog_strict.test.ts` (10) |
| Worker notification port (`web/lib/worker_port.ts`) and `WORKER_INTEGRATION.md` | `web/test/worker_port.test.ts` (5) |

## 3. Caveats the developer must know

* **Not deployed.** Build against the mock, or run the real API locally (`web/README.md`). The staging URL will come from the owner.
* **Nothing processes a job in production yet.** The API inserts a queued job; the GPU worker is started by the database dispatch (pg_cron + pg_net, designed in `docs/DISPATCH_DESIGN.md`, not applied) and a RunPod endpoint that does not exist yet. The no-GPU local run simulates progress and returns one sample video.
* **Product quality is not signed off** (the project's 80%-acceptable-on-50-adult-selfies gate is not met); measured GPU time is roughly 20 to 55 s per video; end-to-end time through the production queue is UNKNOWN.
* **Video retention: the mechanism exists, the number is the owner's decision.** `VIDEO_RETENTION_DAYS` (placeholder 30): after it the link answers `410 VIDEO_UNAVAILABLE` even if the file is still stored; `npm run sweep` (dry run by default) or an R2 lifecycle rule reclaims the storage. Photos are deleted after every job. Plan for `410 VIDEO_UNAVAILABLE`.
* **Authentication** expects Supabase Auth tokens. A real login flow cannot be tested until a Supabase project exists; locally use `web/scripts/mint-dev-token.mjs`.
* **Hosting is an open decision:** a two-photo upload is about 20 MB and serverless hosts such as Vercel cap request bodies at about 4.5 MB, so host the API on a plain Node server/container (recommended) or switch to direct-to-R2 uploads (`web/README.md`).
* **Browser downloads from R2** need a CORS rule on the bucket.
* **Rate limiting is per API instance** (defaults: 240 reads and 10 job submissions per user per minute, 600 requests per address per minute behind a trusted proxy; `429 RATE_LIMITED` with `Retry-After`). With several instances, also put a global limit at the edge. The per-user cap of 2 active jobs (`TOO_MANY_JOBS`) is separate.
* **Policy rules the app must follow:** an 18+ tick for every person whose face is used, camera-only capture in v1, the "AI Generated" label baked into every video and never hidden, no photos in logs or analytics.

## 4. What it takes to go live (owner steps; none done)

1. Supabase project: apply `infra/sql/001, 003, 006, 007`, set role passwords, run the owner's verification runbook.
2. Storage bucket (R2) and credentials; test a presigned link against it.
3. Apply the dispatch SQL (004/005) with the RunPod endpoint; create the endpoint; a real end-to-end test with an approved cost cap (the RunPod API key currently answers 401).
4. Author the real template registry + catalog; decide video retention.
5. Choose the host (above), set the production environment (`web/.env.example`), put rate limiting in front, deploy.
6. Then: the report endpoint, credits/Razorpay, delete-my-data, a minimal admin.
