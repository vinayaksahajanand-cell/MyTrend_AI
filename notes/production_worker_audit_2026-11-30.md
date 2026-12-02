# Production GPU worker (Phase 3): audit of what exists and the smallest local milestone (2026-11-30)

AUDIT AND PLAN ONLY. No code written, no Pod, upload, render, model download, paid service, allowlist change or politician image. Evidence: `docs/PLAN.md`, `docs/DECISIONS.md`, `docs/INFRA_DESIGN.md`, `docs/INFRA_PHASE3_PLAN.md`, `docs/STATUS.md`, `infra/docker/*`, `scripts/` (including `scripts/pod_experiments/`), `notes/`. A repository search for a handler, queue, API, database or storage client found nothing outside docs and the Pod experiment scripts.

## 1. What exists, what does not
| Area | Status | Where / note |
|---|---|---|
| Backend API | NONE | Stack decided (Next.js, Supabase, R2, Razorpay) but no app code; `CLAUDE.md` and `docs/PLAN.md` gate app code behind the Phase 2 quality bar |
| Job creation, status, states | NONE | Decision on record: "RunPod endpoint queue + `handler` + Postgres jobs table" (2026-11-26) |
| Job queue | NONE | Same decision: no Redis/Celery/BullMQ; RunPod Serverless is meant to queue |
| GPU worker | PARTIAL, experiment-grade | `run_movie.sh` + `movie_batch.sh` render one clip per call on a Pod driven over SSH; no handler, no job loop |
| FaceFusion integration | YES, as a CLI call | `python facefusion.py headless-run ...` per render (one process per job); pinned 3.9.2 commit `decc6c9d` |
| Model loading / caching | PARTIAL | Image (`infra/docker`, private GHCR, software only) + `fetch_models.sh` downloads 13 models and verifies SHA-256 and CRC against the PC manifests (about 25 s measured); models are NOT baked into the image (the plan says "models baked in"); FaceFusion reloads the ONNX models in every CLI call |
| Template preprocessing, face maps | PARTIAL | `scripts/build_face_map.py` (needs a detection-only GPU pass), maps for 6 old templates in `notes/face_maps/`; none for the movie cuts M1-M3; cuts made by hand with ffmpeg |
| Input validation | PARTIAL | Pod scripts check file names, SHA-256 hash records (LF only), template/model presence; the upload gate `consent_validate.py` is a test-participant gate, not a production user check; no image type/size/dimension/face-count check, no 18+ confirmation flow |
| Output storage / delivery | NONE | R2 postponed by the owner (no payment details); today files travel PC<->Pod with hash-checked `pod_transfer.py` |
| Output validation | YES (CPU) | `scripts/verify_swap.py` (structure, per-frame change, unswapped runs; face-map aware), `sharp_measure.py`, `identity_measure.py` |
| Failure handling, retries | PARTIAL | Per-render `timeout` with kill, partial renamed to `.partial`, abort on first failure, batch status tokens, flock single-batch lock; transfer retries/resume/stall-kill in `pod_transfer.py`; no job-level retry or crash recovery |
| Duplicate-job prevention | NONE | |
| Per-job timeout | YES at script level | `RENDER_TIMEOUT` 1-600 s (default 240), capped by the session clock guard (now T+25/T+28) |
| GPU idle shutdown | NONE by design | Owner stops Pods by hand; the RunPod API returned HTTP 401 and the owner restricted API use; a Serverless endpoint would scale to zero on its own |
| Logging and cost tracking | PARTIAL | per-render metrics CSV (seconds, GPU mem peak, sha256), `session6_cost.py` computes processing-only vs allocated cost per `CLAUDE.md`; no per-job cost record in a store |
| AI label + provenance metadata on outputs | NONE in code | Required by `CLAUDE.md`; no script burns a label or writes provenance (local ffmpeg 9.1 has no working `drawtext`; the Pod's ffmpeg 6.1.1 is untested for it); an overlay of a prepared PNG is the safe route |
| User-safe error messages | NONE | |
| Selfie deletion after job, no embeddings kept | NONE in code | Rule exists in `CLAUDE.md`; nothing enforces it yet |

Measured facts to design with (from the 2026-11-30 session): M2 720x1280, 135 frames: 51.5 s total, 47.3 s logged processing (about 4 s outside processing); M3 496x496, 138 frames: 20.8 s total, 16.6 s processing (about 4 s outside); peak GPU memory 7.3 and 7.8 GiB; GPU utilisation peak 37% and 89%. Whole Pod session about 17-18 min including uploads. Model fetch on a fresh Pod about 30 s; cold start of the persistent image not measured as a Serverless worker.

## 2. Gap to the desired workflow (steps 1-10)
Steps 1-3 (template choice, upload, validation) and 4-5 (job, queue): nothing. Step 6 (worker starts when jobs exist) and 10 (idle shutdown): only a platform feature (Serverless scale-to-zero) can do this without the RunPod API. Steps 7-8 (render, validate): exist as scripts, not as a worker. Step 9 (delivery): no storage. "Models stay loaded": not true today; each job starts a new FaceFusion process (about 4 s overhead per job, measured), so loading once per worker session needs either a long-lived FaceFusion Python process (feasibility NOT verified, FaceFusion is built around global state and a CLI) or only keeping the model files on local disk (already the case after the fetch). Per your "no complicated optimizations without measurements": keep the CLI call per job for now; a 4 s overhead on 20-50 s jobs is 8-20%.

## 3. Proposed production design (consistent with `docs/DECISIONS.md`)
- **Job core (pure Python, stdlib only, runs anywhere):** validate request, create job, state machine `queued -> processing -> completed | failed` (with `attempts`, `error_code` internal, `user_message` safe, `progress` by stage: validating 5, preparing 10, rendering 20-90, checking 95, done 100), idempotency key = SHA-256 of (user, template id, image bytes), lease + heartbeat so a crashed worker's `processing` job returns to `queued` (max 2 attempts, only for infrastructure failures, never for "no face"), per-job timeout, temp-file cleanup in `finally`, selfie deleted after the job (also on failure), cost record per job (wall and processing seconds x configured rate, labelled as estimates).
- **Template registry:** one JSON entry per template: file, SHA-256, frames, fps, size, mask setting (M2 occlusion on, M3 off), face-map file; the worker refuses a template whose hash or frame count differs.
- **Runner interface:** `FaceFusionRunner` (builds exactly the command of `run_movie.sh`, runs it under a hard timeout with process-group kill, never downloads a model) and a `FakeRunner` for tests.
- **Output check:** reuse `verify_swap.py` logic (structure + coverage) before a job becomes `completed`; failure maps to a user-safe message.
- **Storage:** an interface with a local-folder implementation now; the real store (R2 was decided, then postponed) is an open decision.
- **Queue and idle shutdown:** RunPod Serverless endpoint with a `handler` (platform queue, scale to zero, idle timeout set on the endpoint) as decided on 2026-11-26. The handler would be a ~15-line adapter calling the job core; it needs the `runpod` Python SDK and an endpoint; neither is created now. Pod-based polling is the alternative but cannot shut itself down without the API.
- **Not part of this milestone:** HTTP API, auth, payments, frontend, Postgres, real storage, AI-label burn-in (second milestone), identity-dominance work.

## 4. Smallest milestone that can be finished and tested locally with no GPU ("W0: job core")
Deliverables (new files under a new `worker/` folder, no existing file modified): job store with the state machine, idempotency and lease recovery (SQLite for tests, SQL kept portable to the planned Postgres); request validation (image magic bytes JPEG/PNG, byte limit, pixel limits, face-present check delegated to the runner, 18+ flag required, template exists, per-user concurrent-job limit); template registry with hash/frame checks; runner interface with a fake FaceFusion and the real command builder (command string tested, not run); per-job timeout with kill; output validation hook; error taxonomy with user-safe messages (no paths, no hostnames, no stack traces); cost log (JSONL); cleanup. Tests: stdlib `unittest`, about 60-80 cases plus deliberate-breakage checks as in earlier sessions; no network, no GPU, no installs. The existing Pod scripts stay untouched.
Suggested limits to confirm: image upload at most 10 MB, 256-4096 px per side, JPEG/PNG only; template cuts up to 10 s (current cuts are 4.6-5.4 s, the project target is 10 s); job timeout 240 s (existing default; measured jobs took 21-52 s); 1 job per GPU worker at a time (concurrency unmeasured); at most 2 attempts; at most 2 active jobs per user.

## 5. Cost and performance notes (estimates, labelled)
- Pod rate paid so far: $0.59/hr (owner's figure). Serverless prices read from RunPod's page on 2026-11-26 (`docs/DECISIONS.md`, not re-checked): 24 GB class (L4/A5000/3090) $0.75/hr, 48 GB class (A6000/A40) $1.22/hr per active hour. Pure render cost per job at those rates: M2 51.5 s -> about $0.011 (24 GB) to $0.017 (48 GB); M3 20.8 s -> about $0.004 to $0.007; the L4's speed is unmeasured, the numbers above assume A40 timings. Cold start and idle seconds billed on top: unmeasured.
- Biggest levers already identified: swapper-only default (enhancer costs about 39 s per 300 frames), precomputed template face maps (avoid a per-job detection pass), no extra masks unless needed (the occlusion pass costs about 71 s per 300 frames at 1080x1920).

## 6. Open decisions for the owner
1. **Phase gate:** `CLAUDE.md` says no app code (backend, frontend, payments) until the quality bar of `docs/PLAN.md` is met (80%+ acceptable on 50 selfies); that bar has not been met. Your request starts Phase 3 (worker) early. I read it as a waiver for worker code only, not for the app, payments or frontend; please confirm that in one line, or tell me to wait.
2. **Storage for uploads and outputs:** R2 is postponed (no payment details). Build against a local-folder interface now, decide the real store later? (recommended)
3. **Queue:** confirm RunPod Serverless (queue and scale-to-zero by the platform) as the target, per `docs/DECISIONS.md`, with the endpoint created later under a separate approval.
4. **Limits** in section 4.
5. **Templates:** the worker is template-agnostic, but the movie clips are third-party footage; a licensed or original route is still needed before any public launch (unchanged).
