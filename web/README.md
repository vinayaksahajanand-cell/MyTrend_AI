# Mytrend_AI web API (Next.js route handlers)

The real HTTP API behind `docs/API_HANDOFF/openapi.yaml`. It sits in front of the **existing** job database and storage layout, so the **existing Python GPU worker is unchanged**.

**Status (2026-12-02): implemented and tested locally. NOT deployed: no staging or production URL exists, no Supabase project, no R2 bucket, no GPU endpoint.** Nothing here was uploaded or paid for.

## Endpoints

| Method and path | What it does | Auth |
|---|---|---|
| `GET /v1/health` | liveness + database check | none |
| `GET /v1/templates`, `GET /v1/templates/{id}` | template catalog (facts from the worker's registry + display data) | bearer |
| `POST /v1/jobs` | upload photo(s), start a video: one-person AND two-person (the template's `faces` decides) | bearer |
| `GET /v1/jobs` | my history, newest first, cursor pagination | bearer |
| `GET /v1/jobs/{id}` | job status | bearer |
| `GET /v1/jobs/{id}/video` | short-lived signed download link for a completed job | bearer |
| `GET /v1/media/{token}` | serves a video for a signed link: **local storage driver only** (development / no-GPU staging); disabled with S3/R2 | token |
| any other `/v1/**` | JSON 404 | none |

**Not implemented:** `POST /v1/jobs/{id}/report`, credits and payments (Razorpay), account/data deletion, admin. See `docs/API_HANDOFF/API_STATUS.md`.

## How it fits together

```
 app ──HTTPS──> web/ (this API) ──mytrend_api role──> PostgreSQL `jobs` table <──mytrend_worker role── GPU worker (Python, RunPod Serverless)
                     │  photos (private)                                           ▲  photos (read), video (write), photos deleted after the job
                     └────────────────────> object storage (R2) <─────────────────┘
 database: pg_cron + pg_net (designed in docs/DISPATCH_DESIGN.md, NOT applied yet) tells RunPod about queued jobs; this API never calls RunPod.
```
The API only INSERTS a queued job and reads status. The worker owns every state change. They share exactly: the `jobs` table (migration `infra/sql/007_api.sql` gives the API its own least-privilege role), the storage keys (`uploads/<job_id>.<jpg|png>`, `uploads/<job_id>_2.<jpg|png>`, `outputs/<job_id>.mp4`) and the template registry file.

## Run it locally with no GPU and no accounts

```
cd web
npm install
cp .env.example .env.local        # then fill in the values below in .env.local (never commit it)
npm run dev                        # http://localhost:8787
```
Minimum `.env.local` for a local, no-GPU run (progress is simulated, every video is one sample clip):
```
NODE_ENV=development
AUTH_ISSUER=https://dev.invalid/auth/v1
AUTH_JWT_SECRET=<any random string of 32+ characters>
STORAGE_DRIVER=local
LOCAL_STORAGE_DIR=./storage_local
PUBLIC_BASE_URL=http://localhost:8787
MEDIA_SIGNING_SECRET=<another random 32+ character string>
API_STORE=memory
DEV_SIMULATE_SPEED=1
DEV_SAMPLE_VIDEO=../docs/API_HANDOFF/mock_server/sample_mock_video.mp4
TEMPLATE_REGISTRY_PATH=./data/dev/registry.json
CATALOG_PATH=./data/dev/catalog.json
API_CORS_ORIGINS=http://localhost:3000
```
Get a signed test token (same settings as the API; stdout is the token only, diagnostics go to stderr): `npm run --silent token [user-id]` (`--silent` hides npm's banner lines; PowerShell: `$t = npm run --silent token`), then call the API with `Authorization: Bearer <token>`. With the server running, the script also checks the token against it and exits with code 3 if it is rejected. Run the developer demo against it:
`MYTREND_TOKEN=<token> node ../docs/API_HANDOFF/examples/demo.mjs http://localhost:8787`.

**Troubleshooting: the token is valid but every call answers `401 UNAUTHENTICATED`.** Almost always the server and the token script use different `AUTH_JWT_SECRET` values. A variable already set in the terminal (or the system) that started `npm run dev` always **wins over `.env.local`**, so the server ignores the file. Check: the server prints `[mytrend-api] auth: HS256 key fingerprint …` at start-up (plus a `WARNING` when the environment overrides the file) and logs `auth_rejected reason=signature` for each refused token; `npm run --silent token` prints its own fingerprint. They must match. Fix: stop the server, clear the variables in that terminal (PowerShell: `Remove-Item Env:AUTH_JWT_SECRET,Env:AUTH_ISSUER -ErrorAction SilentlyContinue`), start `npm run dev` again. Also note Next allows ONE dev server per project: a second `npm run dev` exits and the old process keeps answering, so "restarting" can silently change nothing (`taskkill /PID <pid> /F` the old one). Authentication itself is unchanged (`test/dev_token.test.ts`).
`next start` / production mode **refuses** the in-memory store and local storage on purpose; use `npm run dev` for the no-GPU staging, or the real database (below).

## Developer commands (for the API and for the frontend developer)

| Command | What it does |
|---|---|
| `npm run setup:local` | once: writes `.env.local` with fresh random secrets and safe development settings (never overwrites) |
| `npm run dev` | the real API on `http://localhost:8787` (`npm run dev -- -p 9000` for another port) |
| `npm run --silent token` | prints a signed test access token for the local API (token only on stdout; checks it against the running server) |
| `npm run mock` | the mock API instead (fake data, any token) |
| `npm run demo`, `npm run demo:failures` | run the whole flow / the failed-job screens against whatever answers on `API_BASE_URL` (default `http://localhost:8787`), with `MYTREND_TOKEN` |
| `npm run docs:check` | Swagger UI at `/v1/docs` in a real headless browser against the running API (renders, no CSP violation, "Try it out" and "Authorize" work); needs internet for the pinned Swagger UI files |
| `npm run sweep` | delete generated videos older than `VIDEO_RETENTION_DAYS` (**dry run** unless `-- --apply`; outputs only, never photos or templates) |
| `npm run sync:openapi` / `check:openapi` | refresh / verify `web/openapi/openapi.yaml`, the copy of `docs/API_HANDOFF/openapi.yaml` that `GET /v1/openapi.yaml` serves (a test fails when stale) |
| `npm run browser:check` | the sample page in a real headless Edge/Chrome against the running API (CORS, upload progress, video playback, download) |
| `npm run build:examples`, `check:examples`, `typecheck:examples` | regenerate / verify the `.mjs` examples from the `.ts`; type-check the examples in strict mode |
| `npm run catalog:check` | validate a template registry + catalog and report what is missing before release |

In the no-GPU development simulation the templates `mock_fail_no_face`, `mock_fail_duo` and `mock_fail_service` always fail (`DEV_SIMULATE_FAILURES` in `.env.local`), so failed-job screens can be built against the real API.

## Configuration (names only; see `.env.example`)

| Group | Variables | Notes |
|---|---|---|
| Auth (required) | `AUTH_ISSUER`, `AUTH_AUDIENCE` (default `authenticated`), exactly one of `AUTH_JWT_SECRET` (HS256, 32+ chars) or `AUTH_JWKS_URL`, `AUTH_ALLOW_ANONYMOUS` (default off) | Supabase Auth tokens |
| Database | `DATABASE_URL_API` | the `mytrend_api` role; works through a transaction pooler |
| Storage | `STORAGE_DRIVER` (`s3` default in production, `local` for development), `S3_ENDPOINT`, `S3_BUCKET`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `S3_REGION`; local: `LOCAL_STORAGE_DIR`, `PUBLIC_BASE_URL`, `MEDIA_SIGNING_SECRET` | same `S3_*` names as the worker |
| Templates | `TEMPLATE_REGISTRY_PATH`, `CATALOG_PATH` | the registry is the file the worker loads |
| Browser | `API_CORS_ORIGINS` (exact origins; `*` only outside production), `VIDEO_LINK_TTL_SECONDS` (30..3600, default 600) | |

Any missing or unsafe setting makes the server answer `503 SERVICE_UNAVAILABLE` for everything (no details) instead of running half-configured.

## Using the real database (Supabase)

Apply to the project's database as the owner, in order: `infra/sql/001_jobs.sql`, `003_dispatch.sql`, `006_duo.sql`, **`007_api.sql`**, **`008_reports.sql`**; then set the password of the role (`ALTER ROLE mytrend_api PASSWORD ...`, outside any file) and put its connection string in `DATABASE_URL_API`. Migration 007 gives the API role: `INSERT` of queued jobs and `SELECT` of ten columns, only for the user bound to the transaction (row-level security on `app.user_id`), no update/delete, no internal columns, and a `(user_id, created_at DESC, id DESC)` index for history.

## Security model (what is enforced and where it is tested)

* **Authentication:** JWT signature, expiry, issuer, audience and algorithm are verified; only signed-in users (not the anon key, not anonymous sign-ins); the subject must match the worker's user-id rule; a refused token always answers the same `401` (`test/auth.test.ts`). No "accept any token" mode exists.
* **Authorization and isolation, two walls:** every query filters by the user; the database role independently sees only the user bound to the transaction (`test/integration/pg.test.ts`, `worker/tests/test_api_role_pg.py`). Another user's job id answers 404, same as an unknown id.
* **Rules preserved from the worker:** the 18+ confirmations (exact text `true`), image rules, two-person rules, idempotency, the per-user cap of 2, all error messages: a TypeScript port **proven identical** on 24 image samples, 23 error codes, 28 job views and the idempotency keys (`test/parity.test.ts`; `worker/tests/test_web_parity_fixtures.py` fails if the Python rules change without the port).
* **Files:** photos are validated in memory, written only to private storage under the worker's key rules (no user-controlled name ever reaches a path), deleted again on every failure path, never logged, never in a response; the body is read with a hard 25 MB limit even for chunked uploads (a real 21 MB two-photo upload was verified over HTTP).
* **Downloads:** a link is issued only to the owner of a completed job whose output key is exactly `outputs/<job_id>.mp4` and whose object exists; links expire (default 10 minutes).
* **Responses:** one error envelope, fixed user-safe messages, no internals, `X-Request-Id` on every answer, `Cache-Control: no-store`, `nosniff`; logs carry the error class name only.
* **Dependencies:** `npm audit`: 0 known vulnerabilities (2026-12-02); versions pinned, each at least two weeks old.

## Tests

```
npm run typecheck
npm run test:unit                                   # 160+ tests, no database needed
py -3.12 -I scripts/gen_web_parity_fixtures.py     # refresh the worker-parity fixtures after a worker rule change
<python with psycopg> scripts/run_web_tests.py     # EVERYTHING incl. a throwaway PostgreSQL container and the real Python worker (Docker needed; local, free)
```
Quirk: on Windows run vitest from a path with an **uppercase drive letter** (`C:\...`); with `c:\...` it fails to start. `scripts/run_web_tests.py` handles it. Integration test files run one at a time because they share one database table.

## Connecting this API to the GPU worker (what is done and what is left)

Done and proven: jobs the API creates are claimed, validated, completed and failed by the REAL Python worker store and storage code, and the API reports the results (`test/integration/worker_compat.test.ts`: one-person, two-person with a JPEG and a PNG, a worker failure shown with the worker's own message). The worker needs no change.

Left (each is an owner decision or an approved-spend step; none was done):
1. A Supabase project: apply the migrations, set the two role passwords, `DATABASE_URL_API` for this API and the worker's own DSN.
2. A storage bucket (R2) and credentials for both sides (R2 tokens are per bucket, not per folder).
3. The dispatch: apply `infra/sql/004`/`005` (pg_cron + pg_net) with the RunPod endpoint id and key in Vault, so a queued job starts the worker (`docs/DISPATCH_DESIGN.md`, `docs/SUPABASE_VERIFICATION_RUNBOOK.md`).
4. The real template registry and catalog content (the worker's registry file + `CATALOG_PATH` with titles, previews and two-person slot labels), kept in sync with what the worker loads.
5. A RunPod Serverless endpoint and a real end-to-end test (needs a cost cap and approval; the RunPod API key currently answers 401).

## Templates in the localhost gallery

The plain `npm run dev` API reads one registry + catalog pair (`web/data/dev`: the six mock templates). The private real templates live in other pairs and appear only when the API is pointed at them; `npm run dev:local-templates` starts the same API with every eligible one merged in (`npm run dev` stays mock-only; one API at a time). Why and how: `docs/LOCAL_TEMPLATES.md`.

## Hosting: one decision still open

**The whole stack runs with one command** (`node infra/compose/mytrend.mjs up`: PostgreSQL, this API, a mock worker, the frontend; `docs/COMPOSE.md`). **A container definition exists** (`web/Dockerfile`, plain Node, non-root, health check, graceful shutdown; local smoke test `npm run container:smoke`): see `docs/CONTAINER.md`. Choosing the host is still open.

A two-photo upload is about 20 MB. **Vercel (and similar serverless platforms) cap request bodies at about 4.5 MB**, so this API as written cannot run there. Options: (a) run it as a plain Node server or container on a host without that cap (Railway, Render, Fly.io, a VPS): recommended for the MVP, nothing to change; (b) change to direct-to-R2 uploads with presigned PUT links (the API would then validate the photos after upload): needed only if serverless hosting is a must, and about a day of work. Also: photos downloaded by a browser from R2 links need a CORS rule on the bucket.

## Known gaps

Rate limiting is per API instance (per user; per address behind a trusted proxy): put a global limit at the edge too (Cloudflare/the host); no delete-my-data, credits or admin endpoints (the report endpoint exists, reviewing reports is an operator task); the job cap is not yet tied to credits; no Supabase project / bucket / RunPod endpoint exist; presigned links were never tested against a real bucket; the two-person path through the real worker and GPU is untested end to end.
