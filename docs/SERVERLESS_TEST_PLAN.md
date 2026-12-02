# Real RunPod Serverless test: plan (PREPARED 2026-11-30, NOTHING RUN)

Status: a plan for the owner to approve. No endpoint exists, RunPod was not contacted, nothing was uploaded or deployed, no cost was incurred. Every step that spends money, uploads data or touches an outside account needs the owner's separate approval (section 11). Facts that come from memory or second-hand reading are marked **(unverified)**; the owner confirms them in the consoles before approving.

## 1. What this test proves, and what it does not

Proves (one session, capped): the real platform runs the worker image; a cold start with the baked models and the template fetch from storage works and how long it takes; one complete job (photo in, labelled MP4 out, photo deleted); duplicate delivery does not render twice; what the platform does at SIGTERM; what progress updates look like; what the platform does with a FAILED job.

Does NOT prove: a shared job database (not built), payments, the app, load, or commercial readiness. It is a private technical test with one source image.

## 2. Findings from planning: things that block the test until fixed (all fixable on CPU, free)

| # | Finding | Why it matters | Proposed fix (needs your OK to build) |
|---|---|---|---|
| B1 | **Job state is a SQLite file on the worker's own disk.** The handler only accepts `{"job_id": ...}` and needs an existing row. A fresh Serverless worker has an empty database, so the answer would be `job_not_found`. A second worker can never see the first one's jobs. | A real end-to-end job cannot run, and "retry on another worker" cannot work, until jobs live in a shared database (not chosen, not built) or a test shortcut exists. | **Test-only bootstrap action** `{"action": "test_submit", "job_id": "<24 hex>", "template_id": "...", "input_key": "uploads/<job_id>.jpg"}`: creates the row from a photo already in storage if it is missing (idempotent by job id), then processes it. Enabled ONLY when `ENABLE_TEST_SUBMIT=1` is set on the endpoint; refused otherwise. The production design (shared database) stays a separate decision. |
| B2 | **GPU and driver are not visible.** The image is CUDA 13.2 (built and validated on an A40 Pod with driver 595; other RunPod hosts are NOT verified). If a host's driver is too old, ONNX Runtime may silently fall back to CPU or fail. `health` reports no GPU information. | A CPU fallback would burn the job timeout (and money) for nothing. | Add GPU name, driver version and the ONNX Runtime provider list to `health`; make the first request a `health` call. Set the endpoint's allowed CUDA version filter (section 3). |
| B3 | **`S3Storage` has never touched a real bucket** (R2 was postponed: no payment details). It is tested only against a local fake. | The first real use is in this session. | Run a free local-only check first (sign/list/put/get/delete) against R2 from the PC before any RunPod spend, so storage problems cost $0. |
| B4 | **RunPod API access returned HTTP 401** (STATUS.md, unresolved). | Claude cannot see or control endpoints through the API. | Default: the **owner drives the RunPod console** (create endpoint, send requests, terminate worker, delete endpoint) exactly as Pods are handled today; Claude never uses the API. Fixing the key is optional and a separate decision. |
| B5 | **The image must be reachable by RunPod.** It exists only on this PC (10.84 GB; the base 7.26 GB is already in your private GHCR package). | A push (upload) and a registry credential for RunPod are required. | Push only the NEW layers (about 2 GB: worker layer 0.22 GB, models 1.81 GB, rest shared) to the existing private GHCR package; give RunPod a **separate read-only token** (`read:packages`, nothing else), never the development token. Check the GitHub Packages quota/billing for the account first **(unverified: free private storage and transfer limits)**. |
| B6 | **The photo would travel PC -> cloud bucket -> RunPod worker.** Until now the selfie only went to a Pod over SSH. | New data flow for a face image. | Covered by the permission wording in section 5; the worker deletes the photo after the job, and the test verifies the deletion in the bucket. |

**Update 2026-12-01: B1 (bootstrap) and B2 (GPU/ONNX info) are BUILT and tested locally (CPU only); B3 is NOT started (R2 is not approved: no account, bucket, token or payment method exists).**

How to read the bootstrap (B1), plainly:
- It is a **test-only shortcut, off by default.** It needs `ENABLE_TEST_SUBMIT=1` AND `TEST_SUBMIT_ALLOWED_SHA256=<the exact SHA-256 of each photo you allowlisted>` on the endpoint (at most 5). With the flag off, the `test_submit` action does not exist (the worker answers `invalid_input` like for any unknown action). A flag without an allowlist, or a value other than 0/1, stops the worker from starting.
- It keeps the 18+ and allowlist rules: the event must carry `age_confirmed: true` (literally), the stored photo's SHA-256 must be on the allowlist (the same exact-hash principle as `CLAUDE.md`), `input_key` must be exactly `uploads/<job_id>.<jpg|png>`, the template must be active, and the photo must pass the normal image validation. It does not upload anything and does not change `CLAUDE.md` or the PC-side upload gate, which still decides what may be put into storage.
- **It does NOT solve shared job state or cross-worker retries.** Job state is still a SQLite file on the one worker. A second worker, or the same one after a restart, has no row, so each (re)delivery of the same event creates a NEW row with the attempt counter back at 0: `max_attempts` protects nothing across workers, and the platform may re-run the event. Whoever re-sends the event must cap the number of tries by hand, and the cost cap bounds the damage. A real shared database (and the production flow) is still a separate, undecided task. A unit test locks this limitation in.
- Remove `ENABLE_TEST_SUBMIT` and `TEST_SUBMIT_ALLOWED_SHA256` from the endpoint after the test.

Health now also reports `gpu` (name, driver, memory, from nvidia-smi; null when there is none) and `onnxruntime` (version, available providers, ACTIVE providers of a small real session, and `cuda_active`). **`cuda_active: false` while CUDA is available means a silent CPU fallback: stop, do not send a job.** It is measured once at cold start (also written to the worker log) and cached.

**Update 2026-12-01 (shared job state): a PostgreSQL job store is now BUILT and tested locally** (`worker/store_pg.py`, `infra/sql/001_jobs.sql`, `docs/SUPABASE_SETUP.md`; SQLite stays the default). With it the real test no longer needs the bootstrap: the backend inserts the job row, the event carries only the `job_id`, and a killed worker's job can be recovered and finished by ANOTHER worker, which is what T5/T6 are meant to show. It needs a Supabase project (owner, later; Free needs no card (unverified)), the `DATABASE_URL` secret, and the worker image rebuilt with `PSYCOPG_VERSION` (done locally). **Event re-dispatch is now ALSO built and tested locally** (`worker/dispatch.py`, `scripts/dispatcher.py`, `infra/sql/003_dispatch.sql`, `docs/DISPATCH_DESIGN.md`), so T5/T6 can run with the dispatcher doing the re-send instead of the owner, **but it has never contacted RunPod or Supabase**: the real `/run` call, the API key (earlier 401) and the production scheduler (`pg_cron` + `pg_net`, a sketch) are unverified; in the first real test run the dispatcher from the PC with `--allow-network` ONLY after the owner approves contacting the endpoint. The bootstrap stays available as a fallback and is unrelated to the new store.

Still blocked: B3 (S3/R2 never used against a real bucket), B4 (API 401; console-driven), B5 (image push and registry token), and everything marked unverified. Nothing below runs until those are done and you approve.

## 3. Required endpoint configuration (console, set by the owner)

| Setting | Value | Reason |
|---|---|---|
| Type | Queue-based Serverless endpoint, custom container image (private GHCR, read-only credential) | Matches the `handler` design (no HTTP server). |
| Image | `ghcr.io/vinayaksahajanand-cell/mytrend-worker:<tag>` pinned **by digest** | Reproducible; rollback by digest. |
| GPU | One class only: 48 GB A40-class, the validated GPU (peak GPU memory 7 to 9 GB, so 24 GB would also fit; stay on the validated one) | Fewer unknowns. |
| Allowed CUDA versions | **13.2 or newer only** (if the console offers the filter) | Image is built for CUDA 13.2. **(unverified: filter availability)** |
| Active (min) workers | **0** | No idle charge. |
| Max workers | **1** | One lease per worker; hard limit on spend. |
| Idle timeout | 30 s for the test (lowest practical value; lets the warm-start test run, then the worker spins down) | Idle seconds are billed. |
| Execution timeout | **300 s** | Must be at least `EXECUTION_BUDGET_S` + 30 and at least `JOB_TIMEOUT_S` + 60 (`validate_endpoint_settings`). |
| Request TTL | 15 min | A stuck request cannot wait for hours. |
| FlashBoot | **Off** for the first cold-start measurement | Measure the true cold start. |
| Container disk | **30 GB** (image 10.8 GB + frame temp files per job); the default is far too small **(unverified default)** | Out-of-space failures. |
| Network volume | None (see section 4) | Avoids region lock and paid storage. |
| Worker concurrency | 1 (SDK default; keep) | One render per GPU. |

Environment variables (non-secret): `STORAGE_BACKEND=s3`, `S3_ENDPOINT`, `S3_BUCKET`, `S3_REGION=auto`, `TEMPLATES_SOURCE=storage`, `TEMPLATES_REGISTRY_SHA256=<pin of the published registry>`, `JOB_TIMEOUT_S=120`, `EXECUTION_BUDGET_S=200`, `RATE_PER_HOUR=<the rate shown in the console>`, `ENABLE_TEST_SUBMIT=1` (test only, removed afterwards), `MODELS_DIR` etc. at their image defaults. Secrets: `S3_ACCESS_KEY_ID` and `S3_SECRET_ACCESS_KEY` through the console's secret mechanism **(unverified: confirm the endpoint secrets feature; otherwise plain env vars on a throw-away, bucket-scoped token)**. The check `validate_endpoint_settings(300, cfg)` must return no problems before the endpoint is created.

## 4. Recommended external template storage

**Recommended: Cloudflare R2, one private bucket, one bucket-scoped API token** (object read/write on that bucket only; no public access, no custom domain). Why: it is the production target, `S3Storage` already speaks to it, there are no egress fees, and the expected volume (a 5 s template of a few MB plus one photo and one output) fits in the free tier **(unverified: free tier size and that a payment method must be on file even for $0 use; R2 was postponed for exactly this reason)**.

Layout (already implemented): `templates/registry.json`, `templates/<name>.mp4` (the labelled M3 template baked in Gate 2A), `uploads/<job_id>.jpg`, `outputs/<job_id>.mp4`.
Publishing: `publish_templates` from the PC (hash-verified, registry last), then compute the registry file's SHA-256 and set it as `TEMPLATES_REGISTRY_SHA256` so a tampered registry is refused.
Fallbacks if you do not want to add payment details: (a) a RunPod network volume holding the templates (read through `TEMPLATES_SOURCE=local`; paid storage, region-locked, needs a way to fill it) **(unverified: price and fill method)**; (b) another S3-compatible free tier. Neither is better than R2 for this project; R2 is the recommendation.
Bucket hygiene: a lifecycle rule deleting `uploads/` objects after 24 h (the project's backstop), no public listing.

## 5. Source-image permission (from you, in writing, in the session)

All allowlist entries in `CLAUDE.md` are EXPIRED, so the upload gate blocks every image. To activate ONE image I need, in one message from you:
1. The exact file (default: `selfies/img_Virat_Kohli.jpg`, code P002, byte-identical copy `selfies/consent/P002_virat.jpg`, as in Gate 2A), or another single image you name.
2. "I confirm the person shown is 18 or older."
3. Authorization to **upload this photo to a private cloud bucket and process it on a RunPod Serverless worker, for this private technical test only**, with automatic deletion after the job and my verification of the deletion.
4. Not covered, as always: politicians' images, any other person's photo, public sharing, promotion, training.
Then I set the allowlist ACTIVE for that file only (with a backup of `CLAUDE.md`), and back to EXPIRED when the report is delivered. The template is the third-party movie clip M3 (labelled): private testing only; the bucket copy is deleted in cleanup.

## 6. Test steps and pass criteria

Order is fixed; each phase has a spend estimate; stop rules are in section 9. "Console" actions are done by the owner; Claude prepares exact values and reads results the owner pastes.

**Phase 0, free, on the PC, before any approval of paid activity:** B1 and B2 are built (2026-12-01); B3 (needs R2) is open; unit tests; rebuild the images; container tests; `validate_endpoint_settings`; R2 round-trip check from the PC; dry run of the publish step; print the exact settings sheet and the exact event JSONs.

**Phase 1, uploads (approval needed):** push the new layers to GHCR; publish templates to R2; create the read-only registry credential.

**Phase 2, endpoint (approval needed; cost starts at the first request):** owner creates the endpoint with section 3 values and gives me the endpoint ID.

| Test | Action | Pass criteria | Expected billed time |
|---|---|---|---|
| T0 health / cold start 1 | Request `{"input": {"action": "health"}}` | COMPLETED; `ok: true`; 10 models verified; 1 template downloaded and verified; GPU name and driver shown; **cold start (queue delay) and total time recorded**; CUDA provider present | 2 to 6 min (worst 10) |
| T1 one complete job | Put `uploads/<job_id>.jpg` in R2 from the PC, then `{"input": {"action": "test_submit", ...}}` | COMPLETED, `state: completed`; output downloaded; SHA-256 equals the worker's; `verify_swap.py` PASS; label region and 5 metadata tags verified with the local tools; **photo gone from `uploads/`**; worker cost record has processing seconds, GPU peak, output size | 40 to 60 s (worst 150) |
| T2 duplicate delivery | Send the identical request again | `duplicate: true`, no second render (execution time a few seconds), output object unchanged | under 10 s |
| T3 progress | Poll the request status every 2 s during T1 and T4 | Record whether and how `progress_update` texts (`started`, `retrying`) appear; mismatch with expectations is a finding, not a failure | none extra |
| T4 warm job | New job id, same photo | COMPLETED; queue delay near zero (warm worker); compare execution time with T1 | 40 to 60 s (worst 150) |
| T5 SIGTERM | Start a new job; while `IN_PROGRESS` the owner terminates the worker in the console (or sets max workers to 0) | Worker log shows `shutdown requested`; **seconds from SIGTERM to process exit recorded** (the grace period); no output published; photo still in `uploads/`; platform state of the request recorded | 60 to 90 s |
| T6 retry / redelivery | Restore max workers 1; re-send the SAME event | New worker completes the job from the photo in storage (attempt restarts because job state is local, which is the B1 limitation); record whether the platform re-queued the killed request by itself and what a FAILED `worker_shutting_down` looks like to the client | cold start 2 (1 to 4 min; worst 10) + 60 s |
| T7 invalid input | `{"input": {"x": 1}}` and an unknown `job_id` | FAILED with error `invalid_input` / `job_not_found` within seconds; no GPU work | under 10 s |
| T8 cold start 3 (optional, only if the running total is under $0.60) | Wait past the idle timeout, send `health` | Cold-start time with the image cached on the host vs T0 | 1 to 6 min |

Measurements recorded for the report: queue delay and total time of every request; cold-start components if the console log shows them (image pull, container start, model check, template fetch); GPU name, driver, peak GPU memory; worker log lines (read by the owner from the console, scrubbed of keys); the RunPod billing page total before and after (the API is not used, so the owner reads it).

## 7. Cost estimate and proposed cap

Rate: **not verified**. RunPod bills Serverless per second of worker time, including start-up **(unverified)**. From memory an A40-class flex worker is about $0.00034 per second (about $1.22 per hour); this plan uses a **ceiling of $0.0004 per second ($1.44 per hour)**. The Pod rate you paid for the same GPU was $0.59 per hour; Serverless is higher per second because it is pay-per-use. Confirm the real number in the console before approving; `RATE_PER_HOUR` is set to it.

| Item | Expected (s) | Worst (s) |
|---|---|---|
| T0 cold start 1 (10.8 GB image pull, models hash, template fetch) | 240 | 600 |
| T1 job | 60 | 150 |
| T2 + T7 | 15 | 20 |
| T4 job | 60 | 150 |
| T5 job + teardown | 90 | 180 |
| T6 cold start 2 + redelivered job | 180 | 750 |
| Idle seconds between steps (30 s idle timeout, about 5 spin-downs) | 150 | 150 |
| **Core plan total** | **795 s (about 13 min), about $0.32** | **2,000 s (about 33 min), about $0.80** |
| T8 optional | 120 | 600 (+$0.24) |

Other costs: GHCR $0 expected **(check quota)**; R2 $0 expected on the free tier **(unverified)**; no Pod; no network volume.
**Proposed hard cap: $1.00 for the whole session** (includes the optional T8), a **60-minute wall-clock limit** from the first request, max workers 1. Recommendation: load only about $2 to $3 of RunPod credit for this session, so the account balance is itself a second brake (RunPod has no per-endpoint spend cap that I know of **(unverified)**). Claude adds the running estimate after every test from the numbers the owner pastes; no new test starts once the estimate reaches $0.60 unless you say so.

## 8. What Claude will and will not do

Will: (B1 and B2 done) build and test the rest locally, prepare the settings sheet, event files and checklists, verify outputs on the PC (hash, label, metadata, `verify_swap.py`), update `docs/STATUS.md`, write the report with the cost block.
Will not: use the RunPod API, create or delete anything in RunPod or R2 without your approval of that exact action, print or store any secret, start any step after a stop rule fires.

## 9. Stop rules (any one ends the session; the owner sets max workers to 0, Claude reports)

- Estimated or billed total reaches the $1.00 cap, or 60 minutes pass since the first request.
- Cold start longer than 15 minutes, a CUDA or GPU error, `ok: false` on `health`, or a model/template hash failure.
- A job runs longer than the 120 s job timeout without finishing (it should fail by itself; if the platform does not stop it by 300 s, terminate the worker).
- Any unexpected request, charge or credential prompt.

## 10. Cleanup and rollback

Cleanup (owner does the console steps; I give the checklist and verify what I can from the PC):
1. Set max workers to 0, then delete the endpoint (owner; deleting needs your explicit word).
2. R2: confirm `uploads/` is empty; delete `outputs/` and `templates/` test objects; delete the bucket or revoke the token; remove the credentials from the endpoint and from any local environment.
3. GHCR/RunPod: delete the read-only registry credential in RunPod and revoke the token; keep or delete the pushed tag by your decision (it is private).
4. Local: outputs stay in git-ignored folders; allowlist back to EXPIRED; nothing committed.
5. Billing: owner records the RunPod total; STATUS and the report hold both my estimate and the real amount.
Rollback: nothing is in production, so rollback is only: scale to 0 workers, delete the endpoint, point nothing at it. Image rollback is "deploy the previous digest" (digests are recorded in the report). Code rollback: the worker package is versioned in the repo and backups under `notes/`. No database migration exists to undo.

## 11. Approvals needed, each separately (in this order)

1. ~~Build B1 and B2~~ (done 2026-12-01); build the settings sheet (CPU only, free).
2. Add R2 payment details and create the bucket and token yourself (or choose a fallback from section 4); the local R2 round-trip check.
3. Push the new layers to GHCR (an upload of about 2 GB) and create the read-only credential.
4. The source-image permission (section 5).
5. The paid session: endpoint creation by you, the cap ($1.00 proposed), the confirmed rate, the loaded credit, and the sentence "start the Serverless test".

## 12. Report at the end (the project's cost block, adapted to Serverless)

GPU WORK COMPLETED - COST REMINDER: tasks completed / remaining; files safely saved locally; endpoint status (workers 0, endpoint deleted or not); total worker time; rate used; total estimated compute cost vs the RunPod billing figure; successful and failed jobs; average processing time and processing-only cost per job; allocated cost per successful job (including cold starts); cold-start times; SIGTERM grace period; recommendation. Remember: a worker with a non-zero minimum, or an endpoint left with workers running, keeps charging.
