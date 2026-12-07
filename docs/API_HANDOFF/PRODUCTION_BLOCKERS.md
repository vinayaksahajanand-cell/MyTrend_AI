# Production blockers and open decisions (one list, 2026-12-04)

Consolidated from `API_STATUS.md` (section 4), `PRODUCTION_API_PROGRESS.md`, `WORKER_INTEGRATION.md`, `docs/STATUS.md` and the checks made for this handoff. **Nothing in this list has been done by this
handoff work**: it is documentation, specification and tests only. "Frontend can proceed" tells the app developer whether the item stops them from building against the local API or the mock today.

## A. What already works (locally, not deployed)
* The API contract, all endpoints, authentication checks, validation, user isolation, deletion, reports, rate limiting, signed video links, retention and the docs routes: tested (`web/README.md`, `API_STATUS.md`).
* Real face-swap generation through frontend, API, worker and FaceFusion on an owner-started GPU Pod, on localhost only: solo, two-person and one more solo template ran for real on 2026-12-03 (`docs/STATUS.md`).
* Mock server and a simulated-video local API for building the app with no GPU.

## B. Blockers before a real launch

| # | Blocker | Needs | Frontend can proceed? | Evidence / note |
|---|---|---|---|---|
| 1 | **No deployed API and no staging URL** | owner decision on a host, then deployment | yes (mock or local API) | `API_STATUS.md` section 3. Hosting is open: a two-photo upload is about 20 MB, serverless hosts cap bodies near 4.5 MB, so a plain Node container is recommended (`web/Dockerfile`, `docs/CONTAINER.md`, built and smoke-tested locally, never pushed) |
| 2 | **No Supabase project**: real sign-in, the production database, row-level security | owner creates the project; apply `infra/sql/001, 003, 006, 007, 008, 009`; run the verification runbook | yes (locally `npm run token`) | the SQL ran only on a throwaway local PostgreSQL 16 |
| 3 | **No object storage bucket**: presigned links were never produced against a real R2 or S3 bucket | owner creates the bucket and credentials; CORS rule on the bucket for browser downloads; `npm run r2:check` | yes | only a local fake S3 was used (`docs/STORAGE_READINESS.md`, `docs/R2_SETUP_GUIDE.md`) |
| 4 | **No job dispatch in production** and no GPU endpoint | apply the dispatch SQL (`003`, `004/005`: pg_cron + pg_net) and create a RunPod serverless endpoint; an end-to-end test with an approved cost cap | yes | `docs/DISPATCH_DESIGN.md`. The RunPod API key answered 401 when last tried (2026-12-02 note). The only real runs used an owner-started Pod over SSH (local mode) |
| 5 | **Stale and expired jobs are not recovered anywhere**: the SQL recovery and 24 h expiry are written but not scheduled; the worker janitor is not started by any deployment | database + scheduler (`infra/sql/002_pg_cron_recovery.sql`) or a running janitor | yes (client should give up gracefully after a long wait) | `API_LIFECYCLE.md` section 1 |
| 6 | **Product quality is not signed off**: the project's gate (80% acceptable on 50 adult selfies) is not met | quality work and a consented test set | yes | measured GPU time is 20 to 55 s per video; end-to-end time through a production queue (queue + cold start) is UNKNOWN |
| 7 | **No licensed template catalogue**: every real template tested so far is private test footage (third-party, unlicensed). The production-strict review withholds it, correctly | the owner supplies licensed templates and their rights wording; the catalogue owner (Session 3) registers them | partly (mock templates exist) | `TEMPLATE_CATALOG_CHECKLIST.md`; category proposal: `TEMPLATE_CATEGORY_PROPOSAL.md` |
| 8 | **Real photo consent and age gate are an owner process**, not an API feature: the API trusts the app's 18+ tick | owner policy; the source-image allowlist governs GPU test photos only | yes | `CLAUDE.md` consent rules; the app must show one 18+ tick per person |
| 9 | **Credits, payments (Razorpay), delete-my-account, admin and report review** do not exist (per-job delete, delete-all-videos and report submission do exist) | product decisions, then build | yes (not in the contract yet) | `API_STATUS.md` endpoint 10 |
| 10 | **Rate limiting is per API instance** | a global limit at the edge when more than one instance runs; `TRUST_PROXY` set only behind a trusted proxy | yes | `web/lib/ratelimit.ts`. Only `Retry-After` is sent; `X-RateLimit-*` headers are a future requirement |

## C. Decisions that belong to the owner (do not guess)

| Decision | Current state |
|---|---|
| Video retention in days | `VIDEO_RETENTION_DAYS=30` is a **placeholder**; also set the same value as a storage lifecycle rule |
| Hosting target | open (see B1) |
| Final template category list, and one or many per template | proposal only (`TEMPLATE_CATEGORY_PROPOSAL.md`) |
| Which person is "person 1" in each two-person template | the catalogue must provide `slot_labels`; the real catalogue does not exist yet (B7) |
| Final upload size limit | 10 MB per photo today, about 20 MB per two-photo request |
| Product prices and credits | not decided; none are written into project documents |

## D. Handoff package gaps still open after this work
* No staging URL, so the staging Postman environment has an empty base URL on purpose.
* The Swagger "Try it out" check (`npm run docs:check`) needs the API running and internet access (it loads Swagger UI from a pinned CDN); it is a developer check, not a CI check.
* A real Supabase token flow, real R2 presigning and the PostgreSQL integration tests need the owner's services or a Docker engine and were not re-run for this documentation update unless stated in `API_STATUS.md`.
