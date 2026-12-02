# Production worker, milestone W0: local job core. Report (2026-11-30)

Scope as approved: a narrow waiver for the local CPU-only job core under `worker/` only (the 80% quality gate still applies to production backend, frontend, payments and launch). Standard library only, fake FaceFusion runner, no Pod, no RunPod contact, no upload, no model download, no render, no cloud or paid service, no endpoint, no change to existing pipeline scripts, movie outputs, models or the allowlist (EXPIRED), no politician images.

## Files created (all new, under `worker/`; about 1,400 lines of code, about 1,050 lines of tests)
| File | Purpose |
|---|---|
| `config.py` | the approved limits (10 MB image, 256-4096 px, 10 s templates, 240 s timeout, 2 active jobs per user, 2 attempts, lease 300 s, heartbeat 30 s, 24 h photo backstop) with consistency checks |
| `errors.py` | 19 error codes, each with a fixed user-safe message, a retryable flag and a category (photo / service); internal detail never reaches users |
| `storage.py` | `Storage` interface + `LocalStorage` (strict key format, no path escape, atomic writes, private files) so Cloudflare R2 can replace it later |
| `validation.py` | JPEG/PNG by content (magic bytes), size, dimensions from the headers, truncation detection; no imaging library |
| `templates.py` | template registry (JSON): per-template mask (M2 `occlusion`, M3 `box`), SHA-256 check with cache, duration limit, path-escape check |
| `jobs.py` | job store (SQLite now, portable SQL for Postgres): states queued/processing/completed/failed, duplicate prevention (unique index + transaction), per-user limit, FIFO claim, one live lease per worker, fencing, heartbeats, retry cap, stale-lease recovery, expiry, `public_view` whitelist |
| `service.py` | submit/status: strict 18+ confirmation (`True` only), template and image validation, upload stored then job created, duplicate and failure clean-up of the upload |
| `runner.py` | `Runner` interface, the exact approved FaceFusion command builder (mask per template, no enhancer, no weight flag, list not shell string), `FaceFusionRunner` (injectable exec), hard-timeout runner that kills the whole process tree |
| `checks.py` | output-validation hook; `VerifySwapChecker` wraps the existing `scripts/verify_swap.py` unchanged |
| `provenance.py` | AI label + provenance metadata requirement: the worker refuses to complete a job unless both are applied; `FfmpegFinalizer` (PNG overlay + MP4 tags, read back and verified) |
| `core.py` | `Worker.process_one` (claim, run, check, label, publish, always-clean-up) and `run_forever` with idle exit |
| `janitor.py` | crash recovery and privacy backstops (stale leases, 24 h expiry, photos of finished jobs, orphan uploads, work folders of dead jobs) |
| `costlog.py` | per-attempt JSONL cost record following CLAUDE.md formulas; null instead of invented numbers; summary |
| `fakes.py` | fake runner/checker/finalizer for CPU tests |
| `templates.example.json` | registry for the two movie cuts (real SHA-256 of the existing files; private technical testing only) |
| `tests/` | 7 files |

## Tests
- Complete local suite: **125 tests, all pass** on Windows (Python 3.12.10, with warnings-as-errors for unclosed files; 2 POSIX-only tests skipped there) and on Linux (WSL, Python 3.14.4; 1 skipped). Standard library only (verified from the import list).
- Real behaviour covered, not only mocks: process-tree kill on timeout (real child processes, also grandchildren on Linux), 8 threads and 8 threads on 4 separate database connections racing for jobs (each job claimed exactly once), concurrent duplicate submissions (one job), real ffmpeg overlay + metadata on synthetic video (label changes pixels, same size and frame count, 5 metadata tags read back).
- Mutation check: 19 deliberate breakages of safety-critical code (photo deletion, work-folder clean-up, fencing, attempt cap, recovery cap, user limit, duplicate index, provenance gate, retry rule, lease fence before publish, age confirmation, key validation, template hash, truncated-JPEG check, orphan rule, janitor deletion, command flags, public-view leak). One survived at first (the database unique index was redundant with the transaction check); a direct test was added and the mutant is now caught. All files were restored byte-identical afterwards.
- Bugs found by the tests and fixed: Python `$` accepted a trailing newline in storage keys, template ids and user ids (now full-match); a missing SQL binding in the final-failure update.

## How the requirements are met
- Job states, progress (validating 10, photo loaded 20, render done 90, checked 95, done 100), duplicate prevention (same user + template + photo bytes returns the same job; a failed job can be redone), 2 active jobs per user, one job per worker (live lease), FIFO.
- Crash recovery: leases + heartbeats + janitor; requeue while attempts remain, then failed with WORKER_LOST; a worker that lost its lease is fenced (cannot publish, complete, fail or overwrite the new owner's result; tested including a late finisher).
- Retry limits: at most 2 runs; retried only for TIMEOUT, RUNNER_FAILED, STORAGE_ERROR, WORKER_LOST; NO_FACE, bad output, provenance failure, bad template and unknown errors fail at once (no repeated GPU cost).
- Timeout: 240 s budget per job shared across steps, hard kill of the process tree.
- Selfie deletion: when a job reaches completed or failed the stored photo is deleted in the same worker call; if that fails or the worker dies, the janitor deletes it; unreferenced uploads are swept after 1 h; the 24 h backstop fails stale jobs and deletes their photo. A photo of a job that will be retried is deliberately kept until the job finishes. The work folder (which holds a photo copy) is removed in `finally` and by the janitor if the process was killed. Logs carry only job ids, never photo bytes, paths or user ids (tested).
- No internal details to users: public view is a whitelist (state, progress, fixed message, category, ids, times); tested against paths, host names, worker ids, keys and raw error codes.
- AI provenance: designed in and enforced (no label + metadata, no completed job); the real label graphic is still to be supplied.
- Cost: per-attempt log, processing-only and worker-time estimates, summary per successful job; allocated Pod/endpoint cost stays a provider-billing number.
- Idle shutdown: `run_forever(idle_exit_after_s=...)` returns "idle_exit"; the process never stops a Pod (no RunPod API); the platform (Serverless idle timeout) or a supervisor does the stopping.

## Remaining risks (honest list)
1. **Nothing here has touched a GPU or FaceFusion.** The runner command matches `run_movie.sh` flag for flag (tested against its text), but the real run, real failure messages and the NO_FACE log strings are unverified (the marker list is empty on purpose); until confirmed, a no-face photo is reported as a generic retryable RUNNER_FAILED and costs a second GPU attempt.
2. **FaceFusion reloads its models for every job** (about 4 s overhead measured); "models stay loaded" is not implemented. A long-lived process is unverified and was not attempted without measurements.
3. **Image check is structural**, not a decode: a file with valid headers but broken pixel data passes validation and fails later in the renderer. A real decode check (or a face-detect pre-check on the GPU side) is not built.
4. **SQLite is a stand-in.** Cross-connection races are tested, cross-process behaviour on a shared network volume is not; Postgres semantics (partial unique index, row locking, `BEGIN IMMEDIATE` equivalent) must be re-tested, and `now` comes from the worker clock (clock skew between workers is not handled).
5. **Output retention is undefined**: completed outputs are never deleted yet, and a duplicate submission of a completed job returns the old job (its output must still exist).
6. **Per-user and global rate limits** beyond "2 active jobs" do not exist; no cancel; no priority; no queue-depth limit.
7. **Label and re-encode:** the label overlay needs a second H.264 encode (CRF 17); its effect on face quality is unmeasured, and the label graphic and placement are not designed.
8. **Provenance is metadata plus a visible label only**; it is not a signed standard (for example C2PA).
9. **Local storage** has no encryption at rest, quotas or signed URLs; R2 integration (credentials, lifecycle rules for the 24 h backstop) is not started.
10. **Templates are third-party movie clips**; production needs licensed or original footage (unchanged). Face maps for template cuts are not used by the worker yet.
11. **Concurrency per GPU** stays 1 (unmeasured alternatives); heartbeat thread failures are logged but not alerting.

## What the next milestone needs (nothing started; each item needs your approval)
- **W1 - one real render through the worker on a GPU** (separate Pod approval and cost cap, plus a fresh source-image permission; allowlist is EXPIRED): confirm the real command, timing, NO_FACE message strings, output check with real clips and a first measured cost per job.
- **Decisions:** how outputs are delivered (R2 later vs another store), output retention period, who creates the label graphic, whether the check should include a decode/face-detect step.
- **W2 - Serverless adapter** (about 15 lines around `process_one`, needs the `runpod` SDK and an endpoint; neither created; billing and endpoint creation need your approval), a worker-mode entrypoint in the image instead of the SSH boot, and a measured cold start.
- **Later, gated by the 80% quality bar:** Postgres jobs table, API/auth, upload endpoint, payments, frontend.
