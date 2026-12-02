# Production API: progress report (branch `feature/production-api`, 2026-12-02)

Written by the production-API session. **Local only: nothing was committed, pushed, deployed, uploaded or paid for; no Pod, GPU, RunPod, Supabase or R2 account was touched.** `docs/STATUS.md` was NOT edited (it is shared); the text it needs is in section 9. The worker, `scripts/verify_swap.py`, Dockerfiles and benchmark files were not modified (the `worker/` copy in this worktree is byte-identical to the main folder's).

## 1. Status in one paragraph

The API that the developer package described already existed in `web/` (health, templates, jobs, history, status, signed video link, JWT auth, user isolation, storage interfaces, worker contract). This session closed the remaining production gaps that can be closed without external accounts: rate limiting, the report endpoint with its migration, Swagger UI served by the API, video retention with an expiry sweep, strict template availability, and a documented worker integration port. **The API is a production-ready foundation, not a production service: it is not deployed and the real chain (Supabase, R2, RunPod, GPU) has never run.**

## 2. Stages

| Stage | Result |
|---|---|
| 1. Production HTTP API | Done earlier (real handlers, PostgreSQL store, multipart upload and validation, OpenAPI 0.2). **New:** Swagger UI at `GET /v1/docs` working against the real server, spec at `GET /v1/openapi.yaml` |
| 2. Authentication and user management | JWT verification, user isolation (query + row-level security), secure file access: done earlier. **New:** rate limiting. **Registration and login are deliberately NOT in this API:** Supabase Auth does them and the app talks to it directly, so no password ever reaches this service. They cannot be tested until a Supabase project exists (dev tokens are used until then) |
| 3. Template management | Catalog, metadata, slot labels, one/two-person: done earlier. **New:** strict availability in production (a listed template that is restricted, a placeholder, an example/mock id, longer than 10 s, or whose video file is bad or missing is withheld). **No template content was invented**: there is still no real catalog |
| 4. Job management | Submit, store, status, history, validation errors: done earlier. **New:** the report endpoint, and the `WorkerNotifier` port (the clean worker integration interface) |
| 5. Video delivery preparation | Signed links, ownership checks, `410` for gone/expired videos, failed jobs `409`: done earlier. **New:** retention (`VIDEO_RETENTION_DAYS`) enforced by the API and an operator sweep |

## 3. Endpoints (all under `/v1`)

| Endpoint | Auth | Notes |
|---|---|---|
| `GET /health` | no | database reachable |
| `GET /templates`, `GET /templates/{id}` | yes | only active + listed + (in production) strictly valid templates |
| `POST /jobs` | yes | one- and two-person; `202` created, `200` identical live job |
| `GET /jobs`, `GET /jobs/{id}` | yes | history (cursor) and status; other users' jobs look missing |
| `GET /jobs/{id}/video` | yes | signed short-lived link; `409` not ready/failed; `410` gone or past retention |
| **`POST /jobs/{id}/report`** (new) | yes | `202 {status: received}`; own jobs only; one report per user and job |
| **`GET /openapi.yaml`, `GET /docs`** (new) | no | the contract and Swagger UI; `API_DOCS=0` turns both off |
| `GET /media/{token}` | token | development / no-GPU staging only (local storage driver) |

New error: `429 RATE_LIMITED` with a `Retry-After` header (documented in `openapi.yaml`; additive, no existing status, code or field changed).

## 4. Database

| Migration | Content |
|---|---|
| `infra/sql/008_reports.sql` (new, idempotent) | table `public.job_reports` (job_id, user_id, template_id, reason 1 to 200 chars, status open/reviewed/dismissed/actioned, created_at; unique per user and job; no foreign key on purpose so a report outlives the pruned job row). Row-level security: `mytrend_api` may INSERT only a report whose job belongs to the same user (checked by the database itself) and SELECT only its own rows, without the `reason` column; no UPDATE or DELETE. Schema version 6 |

Order to apply on a real database: `001, 003, 006, 007, 008` (`004/005` only for pg_net dispatch). `scripts/run_web_tests.py` now applies 008. **`scripts/run_pg_tests.py` (the worker's runner) was left alone and does not apply 008**; if it ever does, `worker/tests/test_dispatch_pg.py` must expect versions `[1, 2, 4, 5, 6]` (that is a worker test file: Session 1's decision).

## 5. Tests (all local; PostgreSQL is a throwaway Docker container, no real credentials or photos)

| Suite | Result |
|---|---|
| Web suite incl. real PostgreSQL and the real Python worker code (`py -3.12 scripts/run_web_tests.py`) | **304 passed** (baseline before this work: 230 unit tests + the integration files) |
| New tests | rate limit 11, report 7 (+ contract), report on real PostgreSQL 5, docs 6, retention 12, strict catalog 10, worker port 5, client 429 handling 3 |
| Mock server + contract tests | 30 OK (3 skipped, as before) |
| Worker parity (Python side) | 2 passed; `parity.json` regenerated and byte-identical to the original |
| OpenAPI | valid (openapi-spec-validator); every real response conforms (contract test) |
| Typecheck of the API and of the examples; generated JavaScript client up to date; spec copy up to date | clean |
| **Real server** (`next dev` on a spare port, then stopped): developer demo 12/12, failure demo, real-browser sample page 10/10, **Swagger UI in headless Edge** (8 operations render, no CSP violation, "Try it out" on `/v1/health` = 200, "Authorize" + `/v1/templates` = 200) | pass |
| Real `next build` | compiles every new route, no warning |
| **Deliberate breakages** (rate limits, report ownership and validation, retention, sweep safety, strict catalog, docs CSP/SRI/switch, notifier, client 429 handling, CORS exposure, four SQL policies) | **43 of 43 caught** |
| `npm audit` (production dependencies) / credential scan of the patch | 0 vulnerabilities / 0 matches |
| **Frontend with the patched API, in the worktree on spare ports** (API :8799, app :5273): typecheck, 4 unit tests, real-browser end-to-end `frontend/test/e2e.mjs` | clean / 4 pass / **31 of 31 pass** |

Real bugs found by this testing and fixed: a `chr(0)` check in the first draft of migration 008 that made every insert fail (found by the real database); a new check in the template review tool that broke 7 existing tests (entries without a `file`); the example client treated a polling `429` as fatal; a browser could not read `Retry-After` because CORS did not expose it; the developer demos tripped the new write limit when run twice in a minute (local setup now writes relaxed limits).

## 6. Security notes

* Rate limit: per user (240 reads, 10 submissions per minute) and per client address only when `TRUST_PROXY=1`; it uses the LAST `X-Forwarded-For` entry (the proxy's), never the client-supplied first. **State is per instance**: with several instances also limit at the edge.
* The report table is protected by the database, not only by the application (4 policy breakages caught). Reason text is limited, control characters refused, never logged or returned.
* Docs page: Swagger UI 5.17.14 from a pinned CDN with SRI hashes under a strict CSP (no `unsafe-eval`, the one inline script allowed by hash, `connect-src 'self'`). Needs internet in the viewer's browser. `API_DOCS=0` removes both routes.
* Retention: the API refuses the link after the period even if the file still exists; the sweep deletes only `outputs/<id>.mp4`, never photos or templates, is a dry run unless `--apply`, refuses a retention under one day, and caps deletions per run.
* The notifier port receives only a job id, is time-limited and cannot fail a submission.
* Strict catalog is forced on when `NODE_ENV=production`; withheld templates are logged by id and field name only.

## 7. Run it locally

```
cd web
npm run setup:local          # once: .env.local with random secrets (relaxed rate limits)
npm run dev                  # API on http://localhost:8787, docs at /v1/docs
npm run token                # a dev access token for Authorization: Bearer <token>
npm run demo                 # developer demo (11+ checks)       npm run docs:check   # Swagger UI in a real browser
npm run sweep                # retention sweep, dry run          npm run sync:openapi # refresh web/openapi/ after editing the spec
py -3.12 ..\scripts\run_web_tests.py     # whole suite with a throwaway PostgreSQL (needs Docker)
```

## 8. Remaining (nothing here was started; each external step needs the owner's approval)

1. Supabase project, migrations `001, 003, 006, 007, 008`, role passwords, Auth settings (registration and login screens use Supabase Auth directly).
2. R2 bucket, credentials, CORS rule, lifecycle rule equal to `VIDEO_RETENTION_DAYS`; test a presigned link against it (never done).
3. A real template registry and catalog (owner content; `TEMPLATE_CATALOG_CHECKLIST.md`); video retention number (30 days is a placeholder).
4. RunPod endpoint, working RunPod API key (currently 401), worker image rebuild, dispatch SQL `004/005`: see `WORKER_INTEGRATION.md` section 5.
5. Hosting decision (plain Node server/container: a two-photo upload is about 20 MB), exact CORS origins, `TRUST_PROXY=1`, edge rate limit.
6. Still not built: delete-my-data, credits/Razorpay, admin/moderation, a global (multi-instance) rate limiter.
7. `frontend/` needs a 2-file change for `429 RATE_LIMITED` (section 10, prepared and tested in the worktree, not applied to the main folder).

## 9. Text for the shared `docs/STATUS.md` (to be pasted by whoever owns it)

> **Production API stage 2 (2026-12-02, branch `feature/production-api`, local only):** rate limiting (`429 RATE_LIMITED`), `POST /v1/jobs/{id}/report` + migration `infra/sql/008_reports.sql`, Swagger UI at `/v1/docs` and the spec at `/v1/openapi.yaml`, video retention (`VIDEO_RETENTION_DAYS`) and the operator sweep `npm run sweep`, strict template availability in production, `WorkerNotifier` port and `docs/API_HANDOFF/WORKER_INTEGRATION.md`. Web suite 304 passed (real PostgreSQL), 43/43 deliberate breakages caught, Swagger UI verified in a real browser. Not deployed; no Supabase/R2/RunPod account touched; worker untouched. Patch: `docs/production_api.patch` in `.worktrees/production-api/`.

## 10. Integration plan into the main project (prepared 2026-12-02; NOTHING below has been applied, the main folder was only read)

### 10.1 Review result

| Question | Answer |
|---|---|
| What is integrated | `docs/production_api.patch`: **22 new + 23 modified files** (45 paths), all under `web/`, `docs/API_HANDOFF/`, `infra/sql/008_reports.sql`, `scripts/run_web_tests.py` and one runbook line in `docs/REAL_GENERATION_RUNBOOK.md`. `docs/frontend_ratelimit.patch`: **2 files** in `frontend/` (+10 -6 lines). Exact lists: `docs/integration/new_files.txt`, `docs/integration/modified_files.txt` |
| Conflicts | **None.** Since the worktree was made, the main folder changed only in Session 1's benchmark files and `docs/STATUS.md` (`docs/GPU_BENCHMARK_*.md`, `scripts/perf_*`, `scripts/tests/test_perf_*`); none is in either patch. Both patches apply cleanly to scratch copies of main's current files and reproduce the tested worktree files byte for byte |
| Overwritten files | The 23 + 2 modified files are changed in place, almost purely by addition (for example `service.ts` +20 -0, `http.ts` +24 -2, `runtime.ts` +17 -1; the largest removal is 5 lines). Nothing is deleted. No new npm dependency (`package-lock.json` untouched) |
| `worker/` excluded | **Yes, confirmed three ways:** no `worker/` path in either patch; every file of the worktree's `worker/` copy is byte-identical to main's (0 differences); `scripts/` contributes only `run_web_tests.py` (no `verify_swap.py`, benchmark or upload script) |
| Shared files not in the patch | `docs/STATUS.md` (Session 1 edits it): the text to paste is in section 9 |
| Missing changes found and added | `web/README.md` (new commands, migration 008), `docs/REAL_GENERATION_RUNBOOK.md` (migration list), the frontend client copy and one message line (below) |

### 10.2 Does `frontend/` need changes? Yes, two files (prepared, tested, not applied)

* `frontend/src/api/mytrend_client.ts` is a byte copy of the OLD example client. Without the refresh, a `429` while polling would end the job screen with an error message in the middle of a job, and `Retry-After` would be unreadable. **Fix:** replace it with the new `docs/API_HANDOFF/examples/mytrend_client.ts` (waits `Retry-After` and keeps polling; `RATE_LIMITED` maps to the `wait` action).
* `frontend/src/screens/CreateScreen.tsx` line 60 appends "You can follow your other video in My videos." to every `wait` action; that sentence is only true for `TOO_MANY_JOBS`. **Fix:** add `&& e instanceof MytrendApiError && e.code === "TOO_MANY_JOBS"` to that condition, so a rate limit shows the API's own message ("Too many requests. Please wait a moment and try again.").
* Tested in `.worktrees/production-api/frontend/` (a copy, without the main folder's dev accounts): typecheck clean, 4 unit tests, and the real-browser end-to-end `e2e.mjs` **31/31** against the patched API, on spare ports. Not tested in a browser: an actual 429 on the job screen (covered by the client tests: polling waits `Retry-After` twice and finishes, beyond the transient-error budget).

### 10.3 Steps (run from the main project folder; each step stops on failure)

1. **Get approval**, and agree with Session 1 that nobody edits the 47 listed files, `web/`, or `frontend/` during the apply (about 5 minutes). Stop any dev servers started from the main folder (`web` on :8787, `frontend` on :5173); they keep serving the old code until restarted.
2. **Check for drift (read-only; exit 0 = safe):**
   `powershell -NoProfile -ExecutionPolicy Bypass -File .worktrees\production-api\docs\integration\check_drift.ps1`
   If it reports a change, stop: the patches must be rebuilt.
3. **Back up** the 25 files that will be modified (the project has no git history to roll back to):
   ```powershell
   foreach ($f in Get-Content .worktrees\production-api\docs\integration\modified_files.txt) {
     $d = "notes\backup_pre_production_api\" + ($f -replace '/', '\'); New-Item -ItemType Directory -Force (Split-Path $d) | Out-Null; Copy-Item $f $d }
   ```
4. **Dry run** (Git Bash; changes nothing; both must print only "checking file ..." lines):
   ```bash
   patch -p1 --binary --dry-run -i .worktrees/production-api/docs/production_api.patch
   patch -p1 --binary --dry-run -i .worktrees/production-api/docs/frontend_ratelimit.patch
   ```
5. **Apply** (Git Bash; `--binary` keeps the files' line endings):
   ```bash
   patch -p1 --binary -i .worktrees/production-api/docs/production_api.patch
   patch -p1 --binary -i .worktrees/production-api/docs/frontend_ratelimit.patch
   ```
6. **Relax the local rate limits** in the main `web/.env.local` (two non-secret lines; otherwise a developer running the demos or the e2e twice in a minute hits the default of 10 job submissions per minute): add `RATE_LIMIT_USER_READ_PER_MIN=2400` and `RATE_LIMIT_USER_WRITE_PER_MIN=120`. Never print or copy the secrets in that file.
7. **Verify in the main folder** (no network, no spend; the suite uses a throwaway Docker PostgreSQL):
   ```powershell
   cd web; npm run typecheck; npm run typecheck:examples; npm run check:openapi; npm run check:examples
   cd ..; py -3.12 scripts\run_web_tests.py                       # expect: 19 files, 304 tests passed
   cd docs\API_HANDOFF\mock_server; py -3.12 -m unittest discover -s . -p "test_*.py"   # expect OK (skipped=3)
   cd ..\..\..\frontend; npm run typecheck; npm test               # expect 4 pass
   cd ..\web; npm run dev                                           # new terminal, from a shell WITHOUT AUTH_JWT_SECRET set
   cd ..\frontend; npm run dev                                      # new terminal
   node test\e2e.mjs                                                # expect 31/31; then: cd ..\web; npm run docs:check   (Swagger UI, expect OK)
   ```
   Also confirm `worker/` is untouched: `Select-String -Path .worktrees\production-api\docs\production_api.patch -Pattern '^\+\+\+ b/worker'` prints nothing.
8. **Documentation:** the owner (or Session 1, who is editing it) pastes the section 9 text into `docs/STATUS.md`; this report moves with the patch (`docs/API_HANDOFF/PRODUCTION_API_PROGRESS.md`).
9. **Keep** `.worktrees/production-api/` (and its `frontend/` test copy) until you confirm the main folder works; then remove the worktree with `git worktree remove` only on your say-so (it holds `web/node_modules` and a frontend copy, about 0.5 GB).

### 10.4 Rollback (if any verify step fails)

```powershell
foreach ($f in Get-Content .worktrees\production-api\docs\integration\modified_files.txt) { Copy-Item ("notes\backup_pre_production_api\" + ($f -replace '/', '\')) $f -Force }
foreach ($f in Get-Content .worktrees\production-api\docs\integration\new_files.txt) { Remove-Item -LiteralPath $f -Force }
Remove-Item web\openapi -Recurse -Force -ErrorAction SilentlyContinue      # empty after the line above
```
Then run step 2's check in reverse (the files equal the manifest again) and restart the dev servers.

### 10.5 Risks to know before approving

* **Restart needed:** running dev servers keep the old code; a second `npm run dev` cannot start while the first runs (Next allows one per project).
* **Inherited environment wins over `.env.local`** (the earlier dev-token incident): start the servers from a shell without `AUTH_JWT_SECRET`.
* **Default limits are strict for scripts** (10 submissions per minute per user): that is why step 6 exists; production keeps the defaults.
* **Line endings:** new files are LF, the repository's older files are CRLF; the patches keep each existing file's own endings. Cosmetic only.
* **Everything else in section 8 stays open** (Supabase, R2, RunPod, real catalog, retention number, hosting): integration changes none of it and starts no external service.
