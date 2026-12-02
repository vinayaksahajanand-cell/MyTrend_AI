# Real generation: how the app reaches the GPU worker, and the first real test

Status (2026-12-02): **all code is local and tested without a GPU. NOTHING was started, uploaded, deployed or paid for. Real GPU generation through the app has NOT been tested.** This page says what connects to what, what you must provide, and the exact steps for the first real generation.

## 1. The chain (nothing new had to be invented; every link already exists)

```
frontend (frontend/) --Bearer JWT--> API (web/) --INSERT queued job--> PostgreSQL `jobs` (Supabase)
        photos (private)                 |                                   |  pg_cron + pg_net (infra/sql/004,005)  OR  scripts/dispatcher.py
                                         v                                   v  one event {"input":{"job_id":...}} per due job
                              object storage (R2)  <------------ RunPod Serverless worker (worker/serverless.py, FaceFusion, Pixel Boost 512)
        video link <-- API signs a short-lived R2 link  <-- outputs/<job_id>.mp4 written by the worker, photos deleted after the job
```
* The API never calls RunPod; it only inserts the job and reads status (`web/README.md`). The database decides what is due and a sender posts one event per job (`docs/DISPATCH_DESIGN.md`).
* The worker claims the job, validates photos, renders (single person: one FaceFusion pass; two-person: two passes, `worker/runner.py`), checks the result, uploads `outputs/<job_id>.mp4`, deletes the photos and writes progress/state to the same row. The frontend polls `GET /v1/jobs/{id}` and shows the worker's own messages.
* **GPU optimization integrated (2026-12-02, from the reviewed `feature/gpu-optimization` patch; report `docs/PERF_PROGRESS.md`):** faster output check (`verify_swap.py --fast`, the worker uses it; it falls back to the slow way if an old script rejects the flag; same verdicts, about 7 s less per 10 s 1080p video on the development PC), per-stage seconds (`stage_seconds`) in every cost-log record, start-up timing in `health`, no second template hashing after a cold start. `scripts/perf_stage_report.py` turns the cost log of the first real run into per-stage numbers and cost per video. **Not measured on a GPU yet.** The fast checker takes the template's frame count from the registry, so every real registry entry's `frames` must equal the decoded count (verified for the current entries, see STATUS).
* **Pixel Boost 512 is ON** in every real render: `--face-swapper-pixel-boost 512x512` (one constant, `PIXEL_BOOST` in `worker/runner.py`, in the one-person command and in BOTH two-person passes; tests lock it). Until 2026-12-02 the worker command did NOT contain it (Session 6 E3 only tested it); it was added on the owner's instruction. Measured cost in Session 6: +2-3 % time, +1.8-2.6 GiB GPU memory (an A40 has 48 GB).
* **Mock mode is untouched and separate:** `API_STORE=memory` + `npm run dev` + `VITE_GENERATION_MODE=mock` (the default) still work exactly as before.

## 2. What is proven locally, and what is not

| Link | Evidence |
|---|---|
| frontend <-> API (auth, upload, polling, video link, history, errors) | `frontend/test/e2e.mjs` 31/31 in a real browser, against mock generation |
| API-created jobs claimed, rendered (stand-in FaceFusion), completed/failed by the REAL worker store and storage code; one- and two-person | `web/test/integration/worker_compat.test.ts` (throwaway PostgreSQL) |
| FaceFusion command (incl. Pixel Boost 512), process handling, timeouts | `worker/tests/test_runner.py`, `test_duo.py`, `test_fake_facefusion.py` (stand-in `facefusion.py`) |
| fast checker (`--fast`), stage timing, start-up timing, template hash hand-over | `worker/tests/test_checker_fast.py`, `test_perf_stages.py`; checker verdicts identical in both modes on the real D1 two-person output |
| dispatch (due jobs, backoff, caps, lost workers), Serverless handler | `worker/tests/test_dispatch_*`, `test_serverless.py`, `test_pgnet_sender.py` |
| API real-mode configuration check | `npm run real:check` in `web/` (offline), `web/test/real_check.test.ts` |
| **NOT proven:** a real Supabase database, a real R2 bucket (never touched), the RunPod endpoint cold start, FaceFusion on the endpoint's GPU with Pixel Boost, pg_net posting to RunPod, Supabase sign-in, two-person render through the app | needs the items in section 3 |

## 3. What YOU must provide (none of it exists yet; each needs your decision)

| # | Item | Used by | Notes |
|---|---|---|---|
| 1 | **Supabase project** (free tier is enough to start) | API, worker, dispatch | apply `infra/sql/001, 003, 006, 007, 008` (+ `004, 005` for pg_net dispatch, `002`); set the passwords of roles `mytrend_api` and `mytrend_worker` (`ALTER ROLE ... PASSWORD`, never in a file); `docs/SUPABASE_SETUP.md`, `docs/SUPABASE_VERIFICATION_RUNBOOK.md` |
| 2 | Supabase **Auth** settings: issuer URL and JWKS URL | API (`AUTH_ISSUER`, `AUTH_JWKS_URL`), frontend sign-in | the frontend then swaps `src/auth.ts` to Supabase (`signUp`, `signInWithPassword`) and drops `devauth.ts`; needs the project URL + anon (public) key |
| 3 | **Cloudflare R2 bucket** + one API token per side (R2 tokens are per bucket) | API and worker (`S3_*`) | `docs/R2_SETUP_GUIDE.md`; run the free round-trip check first (`scripts/r2_roundtrip.py`); R2 needs payment details on file |
| 4 | **RunPod Serverless endpoint** from the existing private GHCR image + a working **RunPod API key** | dispatch, worker | the current key answers 401 (unresolved); the image must be pushed/pullable by RunPod (`docs/SERVERLESS_TEST_PLAN.md` B5); endpoint settings: max concurrency 1, workers max 1, execution timeout > `EXECUTION_BUDGET_S` + 30 s |
| 5 | **Approved templates** uploaded to the bucket + the **registry** (worker format) + the **catalog** (titles, preview URLs, two-person slot labels) | worker (`TEMPLATES_SOURCE=storage`), API (`TEMPLATE_REGISTRY_PATH`, `CATALOG_PATH`) | `npm run catalog:check` and `npm run real:check` list what is missing; the real catalog does not exist yet |
| 6 | **Source-image activation** for the first test | your decision | the `CLAUDE.md` allowlist is EXPIRED; the first test needs your written activation naming the exact photo(s), and photos must be adults who agreed (18+ confirmation is enforced by the API and the worker) |
| 7 | A **cost cap** and your go-ahead per paid step | you | endpoint time, storage |
| 8 | A **host** for the API with no 4.5 MB request cap (a plain Node server/container), or the direct-to-R2 upload change | API | `web/README.md` "Hosting" |

Variable names (values only in your own env files, never in git or chat):

| Setting | API (`web/`) | Worker (RunPod endpoint env) | Dispatcher (`scripts/dispatcher.py`) |
|---|---|---|---|
| database | `DATABASE_URL_API` (role `mytrend_api`) | `STORE_BACKEND=postgres`, `DATABASE_URL` (role `mytrend_worker`) | `DISPATCH_DATABASE_URL` (dispatcher role) |
| storage | `STORAGE_DRIVER=s3`, `S3_ENDPOINT`, `S3_BUCKET`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `S3_REGION` | `STORAGE_BACKEND=s3` + the same `S3_*` | |
| templates | `TEMPLATE_REGISTRY_PATH`, `CATALOG_PATH` | `TEMPLATES_SOURCE=storage`, `TEMPLATES_REGISTRY_SHA256` | |
| auth | `AUTH_ISSUER`, `AUTH_JWKS_URL` | | |
| RunPod | | | `RUNPOD_API_KEY`, `RUNPOD_ENDPOINT_ID` |
| frontend | `VITE_API_BASE_URL`, `VITE_GENERATION_MODE=real` | | |

## 4. Exact next steps for the first real generation (in order; stop at each paid or external step for your approval)

Free, local, no approval needed (I can do these on request):
1. `cd web; npm run real:check` with your real env file: `node --env-file=<file> scripts/real-check.mjs` until it says nothing is missing.
2. Author the real catalog and registry for the ONE template of the first test (the owner-chosen clip) and run `npm run catalog:check`.

Needs your approval each (external or paid):
3. Create the Supabase project; apply the SQL; set the role passwords yourself; run `docs/SUPABASE_VERIFICATION_RUNBOOK.md` (free checks against the real database).
4. Create the R2 bucket and tokens; run `scripts/r2_roundtrip.py` (sign/put/get/delete, a few KB).
5. Upload the approved template(s) + registry to the bucket (external upload: needs your word and the template's rights).
6. Push the worker image's new layers to GHCR and create the Serverless endpoint (concurrency 1, max workers 1, timeouts as above); set the worker env from section 3. **Cost cap first.**
7. Write the source-image activation in `CLAUDE.md` for the one photo you will use (exact hash).
8. Run the API (`NODE_ENV=production`, `next build`, `next start`) on your computer pointed at Supabase and R2, and the frontend (`VITE_GENERATION_MODE=real`) against it with Supabase sign-in.
9. One single-person job through the app. Expect a cold start of several minutes the first time (the app says so after 45 s). Check: the worker log, the job row `completed`, `outputs/<job_id>.mp4` in the bucket, the video plays and downloads, the photo is gone from `uploads/`, and the billed cost.
10. Only then one two-person job (`docs/DUO_TEMPLATES.md`), then scale-to-zero check (endpoint idle = no cost) and delete the endpoint if you are done.

Until step 9 succeeds, nothing in this repository may be described as "real generation works".
