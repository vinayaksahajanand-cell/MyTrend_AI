# Serverless: local verification and the minimum path to ONE supervised real GPU test (2026-12-07)

Status: **local verification only. Nothing was deployed, pushed, created, started or paid for; no credential exists or was used.** Complements `docs/SERVERLESS_TEST_PLAN.md` (endpoint settings, test sequence, cost caps) and `docs/DISPATCH_DESIGN.md`. Facts from RunPod or Cloudflare documentation are second-hand and marked (unverified).

## 1. What was verified locally (free)
| Area | Result |
|---|---|
| Handler (`worker/serverless.py`), mock platform | `test_serverless`: 37 pass. **4 new duo tests (handler level):** a duo job renders with both photos and both slots and deletes both photos; duplicate delivery of a finished duo does not re-render; a missing face in the second photo comes back as a safe `failed` / `NO_FACE_2` / category `photo`; an event carrying `age_confirmed`, `age_confirmed_2`, `input_key_2` or `photo_2` is refused (`invalid_input`). |
| Duo core | `test_duo`: 51 pass (two photos stored and deleted together, every second-photo rule, per-pass errors, retries keep both photos). |
| Storage, dispatch sender, validation | `test_s3`, `test_dispatch_unit`, `test_validation_storage_templates`: pass (108 with the handler tests). |
| PostgreSQL (throwaway PG 16 container, removed afterwards) | `test_store_pg`, `test_dispatch_pg`, `test_duo_pg`: **73 pass**: claim with `SKIP LOCKED`, dead-worker recovery, retry limit ending in `WORKER_LOST`, two worker processes receiving the same event (only one renders), lost event re-sent, never-delivered job ends `DISPATCH_FAILED`, duo rows. |
| Image (built locally, NOT pushed) | `mytrend-worker:sls-verify-models` (10.9 GB) rebuilt from `Dockerfile.worker` + `Dockerfile.worker-models` on the pinned runtime digest `sha256:5594bebd…ca900`. Inside it: all **13/13 model SHA-256** match `MANIFEST.sha256` (0 failures); `health` returns `ok` with 9 models CRC-checked for the registry; ONNX Runtime lists CUDA but, with no GPU here, correctly reports `cuda_active:false` (the guard that stops a silent CPU fallback). |
Gaps found: duo had no handler-level test (now added). The consent gate and the claim gate are discussed in section 4.

## 2. Duo and the 18+ / consent confirmations
* The API (`JobService.submit`) is the only place that sees `age_confirmed` and `age_confirmed_2` (both must be literally `true`, per person; tested). The `jobs` table does not store them, so the worker cannot re-check. A queued row is trusted to have passed the API gate; the least-privilege roles (only `mytrend_api` inserts) are the protection.
* The Serverless event carries only `job_id`; extra fields are rejected. The test-only `test_submit` shortcut refuses two-person templates, so **a duo can only be tested through a real API-created row.**
* **UPDATE 2026-12-07 (later): Session 1's production consent gate has landed** (`worker/consent.py`, migration 015) and was verified end to end for solo and duo against PostgreSQL: see `docs/SERVERLESS_DEPLOY_RUNBOOK.md` section 6. The `CLAUDE.md` allowlist is still not applied to normal Serverless jobs (it governs owner TEST photos on the Pod path and `test_submit`). Open: the owner/legal approval of the wording.

## 3. R2: what the first live test needs (you create; Claude never sees secrets)
Code: `worker/storage_s3.py` (`S3Storage`, SigV4, path style, region `auto`; only ever tested against a local fake) and the API's `web/lib/storage_s3.ts` (presigned download links; never run against R2).
| Item | Needed |
|---|---|
| Account | A Cloudflare account with R2 enabled (a payment method may be required even for the free tier, unverified). Guide: `docs/R2_SETUP_GUIDE.md`. |
| Bucket | ONE private bucket (no public access, no custom domain). Prefixes used: `uploads/<job_id>.<ext>` (selfies), `outputs/<job_id>.mp4`, `templates/registry.json` and `templates/<file>.mp4`. |
| Lifecycle rules | `uploads/` deleted after 1 day (backstop for photos); `outputs/` after the same number as `VIDEO_RETENTION_DAYS` (owner decision; 30 is a placeholder). |
| Tokens | Bucket-scoped **Object Read & Write**, never Admin or the global key. Three separate tokens so each can be revoked alone: PC check (`mytrend-pc`), worker (`mytrend-worker`), API (presigning). |
| CORS | A rule on the bucket for browser downloads of presigned links (only if a browser app downloads directly). |
| Worker environment | `STORAGE_BACKEND=s3`, `S3_ENDPOINT=https://<ACCOUNT_ID>.r2.cloudflarestorage.com`, `S3_BUCKET`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` (secret), `S3_REGION=auto`, `TEMPLATES_SOURCE=storage`, `TEMPLATES_REGISTRY_SHA256=<pin of the published registry>`. |
| API environment | `STORAGE_DRIVER=s3` plus the same `S3_*` names with the API's own token. |
| Free pre-check from the PC (no GPU) | `docs/R2_SETUP_GUIDE.md` section 5 (round trip: sign, put, get, list, delete synthetic bytes) and `cd web; node scripts/r2-check.mjs --plan`, then without `--plan`. Must pass before any GPU spend. |

## 4. Reconciliation with Session 1's public API and `docs/API_DEPLOY_RUNBOOK.md`
| Topic | Runbook (Session 1) | Serverless | Action |
|---|---|---|---|
| Queue | one `public.jobs` table, API inserts `queued`, roles `mytrend_api` / `mytrend_worker` (`mytrend_controller` only counts) | the same table; the worker role claims | none |
| Dispatch | API notifier `database-dispatch` (default): the database dispatches | `pg_cron` + `pg_net` sender posts `{"input":{"job_id"}}` to the endpoint (`004`, `005`) | none in the API; apply 004, enable after the runbook V1-V9 |
| GPU section 9 | `hosted_pod_worker.py` + controller on a persistent Pod (SQL 010-014) | no Pod, no controller | **Choose ONE path per environment.** Add a "9b Serverless" paragraph to the runbook (Session 1's file; proposed, not edited). |
| Claim gate | `GPU_CLAIM_GATE_ENABLED=1` mandatory for production workers | the Serverless config also requires it in production; with no controller session, `gpu_claims_blocked()` returns false (read from 012/014 SQL, **not executed**; add one PG test before relying on it) | apply 012+014 or test the worker without them first |
| Consent | Pod runner refuses non-allowlisted photos; sandbox until the owner decides | no allowlist on normal jobs | owner decision BEFORE enabling dispatch (section 2) |
| Storage | `STORAGE_DRIVER=s3`, bucket + lifecycle rule | same bucket, worker token | section 3 |
| Templates | licensed registry/catalogue files mounted into the API | same registry published to `templates/` in R2 and pinned by SHA-256 | `worker/template_sync.py`; publish only licensed templates |

## 5. Remaining blockers
1. **Accounts and credentials do not exist:** R2 bucket and tokens, Supabase project (and its Vault), a RunPod API key that works (401 when last tried), a container registry read credential. All yours to create.
2. **Image not pushed:** it exists only on this PC (10.9 GB). A push to the private GHCR package and RunPod's registry credential need your approval.
3. **R2 never used for real** (storage code, presigning, CORS, lifecycle).
4. **`pg_net` / `pg_cron` / Vault never run** on a real Supabase project (runbook V1-V9).
5. **Production consent model** not decided (no gate on normal jobs).
6. **No licensed templates**, and the 80% quality gate is not met (not changed by Serverless).
7. A free local test that the claim gate does not block a worker when no controller session exists.

## 6. Minimum steps for ONE supervised real Serverless GPU test
Each step that spends, uploads or creates needs your written approval; the cap is set at that time.
1. You: Cloudflare R2 bucket and the PC token; run `docs/R2_SETUP_GUIDE.md` section 5 and `r2-check.mjs`. Free; fixes storage problems before any GPU time.
2. You: Supabase project; apply 001, 003, 004, 006, 007, (012, 014 if the gate is on); run the runbook V1-V9 with dummy secrets (RunPod untouched).
3. Claude (free, local): publish ONE approved template and its registry to R2 from the PC with `template_sync.py`; confirm the SHA-256 pin.
4. You: approve the push of the 10.9 GB image to the private GHCR package (only the new layers upload) and create a read-only registry credential for RunPod.
5. You, in the console: one endpoint per `SERVERLESS_TEST_PLAN.md` section 3: A40-class, active workers 0, max workers 1, idle timeout 30 s, execution timeout 300 s, FlashBoot off, container disk 30 GB, CUDA 13.2 or newer if the filter exists, no Network Volume; environment from section 3 above (non-secret values) and the secrets entered by you.
6. Test with the approved photo only (`hardik.jpg` P008, solo, `kling_solo_01`; SHA-256 on the allowlist), through `test_submit` (allowlist-enforced) or a row created through the API, never another photo: T0 `health` (cold start, GPU, `cuda_active:true`), T1 one job, T2 duplicate delivery, T3 worker killed mid-job and recovery, T4 a failed job. Record cold-start time, billed seconds, GPU memory.
7. After the test: delete the endpoint, the objects, the tokens and the registry credential unless you decide to keep them; you confirm the console shows no running worker.
8. A duo test is a separate, later step (needs a real API-created row and its own photo approvals).
