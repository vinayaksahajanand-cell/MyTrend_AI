# Gate 2A preparation: validating the real FaceFusion integration through the worker (2026-11-30)

PREPARATION ONLY. No Pod, no RunPod contact, no upload, no render, no model download, no package install, no code change, no allowlist change (EXPIRED), no politician image, nothing committed. Existing movie outputs untouched.
Evidence: the Gate 1 report and code (`worker/`, 125 tests), `notes/movie_logs/` (the real commands and logs of the 2026-11-30 M2/M3 session), `notes/facefusion_flags.txt`, `infra/docker/*`, and FaceFusion 3.9.2 source at the pinned commit `decc6c9d` (read from the public repository by a helper agent, so the source facts below are second-hand and marked "to verify on the Pod" where they matter).

## 1. Readiness assessment
| Component | State | Note |
|---|---|---|
| Job core (states, limits, leases, retries, janitor, selfie deletion) | READY (local) | 125 tests, 19 mutants caught; never run against a real GPU |
| Command builder | READY for the command itself | Compared programmatically with the commands logged on the Pod: **IDENTICAL for M2 and M3** (after path normalisation) and flag-by-flag against `run_movie.sh`. Gaps are around it (python path, temp folder, model checks), section 3 |
| Real FaceFusion invocation (python path, cwd, PATH) | NOT READY | worker uses bare `python`; on the Pod it must be `/opt/ffenv/bin/python` run from `/workspace/facefusion` |
| Model safety | NOT READY | FaceFusion has **no skip-download flag**; it pings the download URLs on each run, **deletes** a model whose CRC does not match, and downloads again when a file is missing; the worker has no model check yet |
| Error classification | PARTIAL | the no-face message is now known (below) but unverified on a real run |
| Output check | PARTIAL | works without a face map (M2/M3 reached 100%); the worker does not yet pass a template's face map to `verify_swap.py` |
| AI label + metadata | PARTIAL | metadata path tested locally (ffmpeg 9.1); label has a fixed size, no real graphic, untested on the Pod's ffmpeg 6.1.1 |
| Photo decode check | NOT BUILT | validation is structural only |
| Cost record | PARTIAL | no GPU memory peak, resolution or output size in the worker's cost record (required by CLAUDE.md per video) |
| Pod-side harness and upload/download scripts for the worker | NOT BUILT | |
| Serverless readiness | NOT READY (by design) | section 7 |

## 2. Components that must be verified against the real FaceFusion install
1. The exact command runs from the worker (python path, cwd, PATH has `curl`, `ffmpeg`, `ffprobe`) and produces the output at the given `-o` path.
2. Exit codes and message strings for: success, no source face, undecodable source, missing model, timeout kill.
3. The processing-time line (the local logs show `[FACEFUSION.TO_VIDEO] processing to video succeeded in 47.29 seconds`, so the worker's `succeeded in X seconds` regex is confirmed by real logs).
4. Temp-file location and cleanup after success, failure and kill.
5. That no model is downloaded or deleted during the job; time FaceFusion spends pinging the download URLs before work starts.
6. Process-tree kill on a real run (FaceFusion starts ffmpeg children) and that the GPU is free afterwards.
7. The label overlay and metadata read-back with the Pod's ffmpeg/ffprobe 6.1.1 (all local tests used 9.1).
8. `python3` on the Pod has `sqlite3` and runs the stdlib-only worker (read-only check).
9. Determinism: the same source + template + settings should reproduce the baseline `M3_P002_virat.mp4` (compare frames, expect near-identical).
10. Measured GPU time, GPU memory peak and cost per job through the worker versus the script session (M3: 20.8 s total, 16.6 s processing, 7.8 GiB).

## 3. Command verification
- Logged real command, M3: `python facefusion.py headless-run -s <src> -t <M3 cut> -o <out> --processors face_swapper --face-swapper-model hyperswap_1a_256 --face-selector-mode one --face-selector-order large-small --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90 --face-mask-types box`; M2 adds `box occlusion --face-occluder-model xseg_1`. `worker/runner.py::build_facefusion_command` yields exactly these argument lists (checked in code, plus the unit test against `run_movie.sh`).
- Differences between script and worker that still need a decision or a fix: (a) `python` vs the venv's interpreter; (b) the scripts activate the venv and `cd` into the FaceFusion folder, the worker passes `cwd` (fine) but not the venv; (c) **temp folder**: FaceFusion writes `<temp>/facefusion/<template file name>/` (an intermediate video that contains the swapped face) and, per the source, **skips cleanup when a step fails**; so after a failed or killed job swapped-face data can remain in `/tmp` and two jobs on one template would share a folder. Proposed fix: add `--temp-path <per-job work folder>/ff_temp` so the worker's own clean-up removes it. That adds a flag the tested command does not have, so it is verified in the test (output must equal the baseline); (d) the scripts also verify `xseg_1` exists first, the worker does not.

## 4. How real FaceFusion errors will be classified (from the source; to verify on the Pod)
Logging has no timestamps or levels; lines look like `[FACEFUSION.CORE] message`.
| Case | FaceFusion behaviour (source) | Worker mapping |
|---|---|---|
| Source has no face | `pre_process` logs `no source face detected!` and returns False, exit 1; runs **before any frame extraction** (default workflow strategy `memory`), so it should fail in seconds | add marker `no source face detected` to `no_face_markers` -> NO_FACE (not retried) |
| Source missing | `choose an image for the source!`, exit 1 | INPUT_MISSING |
| Source cannot be decoded | read returns None, then either "no source face" or an uncaught exception, exit 1 | **unverified**; a decode pre-check removes the question (section 6) |
| Target video has no face in some/all frames | **no error**, frames copied unchanged, exit 0 | caught only by the output check; needs a template face map or the "all frames" rule (works for M2/M3 at 100%; fails templates with face-less frames) |
| Model missing or CRC mismatch | `validating hash ... failed` / `validating source ... failed` / `deleting corrupt source ...`, exit 1; a corrupt file is **deleted** and a later run re-downloads | must be prevented by a model check before the job, never retried blindly; operator alert |
| Argument or pre-check failure | exit 2 | INTERNAL, not retried |
| Timeout kill | worker sends SIGTERM then SIGKILL to the process group; SIGINT would exit 0, so it is not used | TIMEOUT (retryable) |
| Unknown non-zero exit | exit 1 and unknown text | RUNNER_FAILED (retryable once) |
Success = exit 0 + output file + the `processing to video succeeded in X seconds` line.

## 5. AI label and metadata review
- Requirement (CLAUDE.md): visible "AI Generated" label and provenance metadata on every output, never removable by a tier. The worker already refuses to complete a job unless both are reported applied; the real label asset does not exist yet.
- Findings: (1) the label PNG has a fixed pixel size, so it would be tiny on a 1080x1920 video and huge on 496x496; scale it by the video width (probe with ffprobe, then `scale=W:-1` on the label input; avoid `scale2ref`, which differs between ffmpeg 6.1.1 on the Pod and 9.1 here). (2) The overlay costs a second H.264 encode (CRF 17) per job: time and generation loss are unmeasured. (3) `use_metadata_tags` and custom tag read-back worked on ffmpeg 9.1 only; must be confirmed on 6.1.1. (4) The tags are plain metadata, trivially strippable; the visible label is the protected part.
- Option B to measure instead of deciding now: bake the label into each template once (one encode per template, away from the face area) and write only the metadata per job with a stream copy (`-c copy -metadata ...`, no re-encode, no quality loss). The check then verifies that the label region of the output equals the template's. Option A (per-job overlay) is what the code does today.

## 6. Decode and face pre-check
- **Decode pre-check: yes.** A cheap CPU check before the GPU stage: `ffmpeg -v error -i photo -frames:v 1 -f null -` (ffmpeg is already in the image, no new package) plus probed width/height against the limits. It removes the unverified "undecodable photo" behaviour and catches headers-valid-but-broken files. Also reject multi-frame/animated inputs.
- **Separate face-detection pre-check: not for now.** A no-face source already fails inside FaceFusion before any video work (to be timed in test B). A separate detector would need onnxruntime, numpy and the detector model on a CPU service, which means more infrastructure. Revisit if the measured fail time or the no-face rate is high. Policy question outside this gate: with several faces in the photo, `large-small` picks the largest.
- EXIF orientation: OpenCV normally applies it, FaceFusion has no handling of its own (unverified); a phone photo test is a later item.

## 7. SQLite assumptions that matter for Serverless (no adapter built)
1. Worker disks are ephemeral and not shared: a SQLite file (and `LocalStorage`) on a worker is lost on scale-to-zero and invisible to other workers. The jobs table must be an external database (the planned Postgres) and storage must be R2 or similar before Serverless.
2. In Serverless the platform queue hands a job to the handler; our `claim`/`run_forever` loop is replaced by "handler receives job id -> `process_job`". The platform's own timeouts and re-queues overlap our lease/attempts logic: decide who owns retries to avoid double retries and double GPU cost.
3. `BEGIN IMMEDIATE` transactions become row locks (`SELECT ... FOR UPDATE SKIP LOCKED`); the partial unique index works in Postgres; REAL timestamps become `timestamptz`; time must come from the database, not each worker's clock.
4. One job per worker comes from the endpoint's concurrency setting, not from the store.
5. Payload limit (10-20 MB): photos and outputs travel by storage key, never in the payload (already the design).
6. Idle shutdown is the endpoint's idle timeout; `run_forever` is unused there. Cold start (image pull, model load; models are fetched today, not baked in) is unmeasured.
7. FaceFusion's per-run pings of the download URLs add up to several seconds if egress is blocked or slow; consider restricting `--download-providers` after measuring.

## 8. Required code changes before the real test (none made now; each needs your approval to implement; all CPU-testable locally)
| # | Change | Why |
|---|---|---|
| R1 | Runner: configurable interpreter (`/opt/ffenv/bin/python`), `--temp-path` per job, classification markers (`no source face detected`), exit code 2 = INTERNAL non-retryable, hash-failure text = fatal model error | sections 3-4 |
| R2 | `ModelPreflight`: before claiming jobs verify every required `.onnx` and `.hash` (CRC32 as FaceFusion computes it) and SHA-256 against the manifest; refuse to start otherwise | FaceFusion deletes corrupt models and downloads |
| R3 | Photo decode check (ffmpeg, stdlib) with dimensions and frame-count rule | section 6 |
| R4 | `VerifySwapChecker`: pass `--face-map` when the template has one; configurable interpreter | section 1 |
| R5 | Finalizer: label scaled to video width, portable filter, optional Option B (stream-copy metadata) switch; a placeholder label PNG for the test (final graphic still to be designed) | section 5 |
| R6 | Cost record: GPU memory peak (nvidia-smi sampling like the scripts), output bytes, resolution, frames | CLAUDE.md cost tracking |
| R7 | Gate 2A harness for the Pod (new files only): `worker/gate2a_run.py` (builds store, storage, registry, runner, checker, finalizer from a small JSON config, runs the chosen test, prints one status line like `GATE2A_SUCCESS` or `GATE2A_ABORTED`), `scripts/gate2a_upload.ps1`, `scripts/gate2a_download.ps1` (derived from the tested movie scripts: identity check first, hash record with LF, pipe transfer, SHA-256 verification, refuses to overwrite), the worker shipped as one zip | no way to run the worker on a Pod today |
| R8 | A session clock guard in the harness (same idea as `movie_batch.sh`: no new job after T+15 min, hard stop T+18) | cost cap |
Unit tests, mutation checks and the existing 125 tests are rerun after R1-R8; existing worker modules are backed up first.

## 9. Test procedure (after R1-R8 are implemented and approved; nothing here has been run)
Local, no Pod: implement R1-R8; run the suite on Windows and Linux; build `worker.zip`; make a placeholder label PNG and the Pod config JSON; dry-run the upload script with network stubs; compute the SHA-256 record.
Pod session (needs your approval sentence naming the Pod and the tests):
1. **Read-only check** (ssh, no files): Pod id equals the approved id; uptime; GPU idle; `ffmpeg -version` (expect 6.1.1); `python3 -c "import sqlite3"`; `/opt/ffenv/bin/python --version`; models folder state; free disk.
2. **Upload** with the identity check first: P002 photo, the M3 cut, `worker.zip`, `verify_swap.py`, label PNG, model manifests, LF hash record, scripts. Command shape: `.\scripts\gate2a_upload.ps1 -ApprovedPodId <id> -PodHost <host> -PodPort <port> -SelfiePath selfies\consent\P002_virat.jpg -KeyPath $env:USERPROFILE\.ssh\id_ed25519 -Transfer pipe`.
3. **Models:** existing verified fetch (`fetch_models_sharp.sh <manifest> <crc>`, about 30 s measured), then the worker's model preflight.
4. **Test A, the single real job (required):** M3 cut, P002, box mask, through submit -> worker -> check -> label -> store. Command on the Pod: `python3 /workspace/lab/gate2a/run_gate2a.py --config /workspace/lab/gate2a/config.json --test A`.
   Expected: `GATE2A_SUCCESS`; job `completed`, attempts 1; one output in storage; the photo, work folder and FaceFusion temp folder gone; exit 0 from FaceFusion; processing about 16-20 s and total about 20-30 s (script baseline 16.6/20.8 s); GPU memory peak about 7.8 GiB; `verify_swap` PASS 138/138; label visible and 5 metadata tags read back; before-label render matches the baseline `M3_P002_virat.mp4` (near-identical frames); no model downloaded or deleted; finalizer time recorded.
5. **Test B, no-face negative (optional, no personal data, about 15 s):** a synthetic non-person JPEG generated on the Pod with ffmpeg (never uploaded from the PC). Expected: `failed`, NO_FACE, attempts 1, no output, photo deleted, **time to fail recorded** (expected a few seconds). If the message differs, record it and add the marker; do not guess.
6. **Test C, forced timeout (optional, about 15 s):** the same job with `job_timeout_s` 8 and one attempt. Expected: TIMEOUT, process tree gone (`pgrep -f facefusion` empty, `nvidia-smi` shows no compute process), partial output and temp folder removed, photo deleted.
7. **Download** with `.\scripts\gate2a_download.ps1 -PodHost <host> -PodPort <port> -KeyPath ...` into new folders `out\gate2a` and `notes\gate2a_logs`, SHA-256 verified; then tell me to stop; **you stop the Pod**.
8. **Local analysis:** frames vs baseline, `verify_swap`, metadata read-back, cost record, report, cost-reminder block, allowlist back to EXPIRED.
Abort rules: stop at the first unexpected result and ask; no new job after T+15 min; hard stop T+18 min.

## 10. Permission and Pod requirements (minimum)
- **Source image:** exactly one: `selfies/consent/P002_virat.jpg` (SHA-256 starting 00798ba8, byte copy of `img_Virat_Kohli.jpg`), for template M3 only, with your written statement that the person shown is an adult, and a fresh allowlist re-activation for P002 only (I back up `CLAUDE.md` first and expire it afterwards). P002 is chosen because a baseline output exists to compare with. No second image is needed; tests B and C use no person data (image made on the Pod). M2 (P003, occlusion mask) is not required for Gate 2A; add it only if you want the mask path through the worker too (extra permission for P003 and about 1 more minute of GPU).
- **Politician images:** excluded.
- **Pod:** one A40 as before (timings and the $0.59/hr figure come from that class; any other GPU invalidates the baseline comparison), deployed by you from the private image `ghcr.io/vinayaksahajanand-cell/mytrend-facefusion-runtime:3.9.2-cuda13.2.1` with the registry credential, your SSH key in `PUBLIC_KEY`, TCP 22 exposed, about 30 GB container disk, GitHub reachable (model fetch and FaceFusion's URL pings), no network volume; Community Cloud is acceptable only because the photo is the owner-approved test image (real customer photos need Secure Cloud per the infra docs). You send the console screenshot (Pod id, host, port, GPU, price) and an approval sentence naming the Pod and tests A (and B, C).

## 11. Expected GPU time and cost (assumptions labelled)
- Rate: $0.59/hr (your figure; the console price must be confirmed). Session budget proposal: 15 + 3 minutes = at most **$0.177**.
- Estimated timeline: boot and read-only check 1-2 min; upload (about 12 small files and a 1.1 MB cut, pipe) 2-4 min; model fetch 0.5 min; preflight 0.5 min; test A about 0.5 min; B and C about 0.5 min together; download 1-2 min; slack. Total about 8-13 min, **about $0.08-0.13** (estimate). GPU actually working: about 1 min. Processing-only cost for test A about $0.003 (about 17-20 s x $0.59/3600).
- A failed session (stop at first surprise) costs less; nothing in the plan needs more than the cap.

## 12. Cost-recording checklist
Before: console screenshot (Pod id, GPU, price per hour); container start from the Pod (`ps -o etimes= -p 1`) and `DEPLOY_EPOCH` = start minus 60 s; your Deploy time.
During (worker cost log, one line per attempt): job id, test, attempt, outcome, wall seconds, processing seconds (FaceFusion's own line), GPU memory peak, output bytes, resolution, frames, finalizer seconds.
After: your Stop time; running time = stop minus deploy; allocated cost = minutes/60 x rate (estimate until the console bill is seen); processing-only cost = processing seconds/3600 x rate; worker-time cost; cost per successful job both ways; successful and failed counts (A success, B and C expected "failures" counted separately); billed amount from the console; the "GPU WORK COMPLETED - COST REMINDER" block; pending reminders (earlier Pod stop times, blind ratings).

## 13. Rollback and cleanup
- **Local:** every change is additive (new files; existing worker modules backed up under `notes/backup_before_gate2a/` first); `CLAUDE.md` backed up before the P002 entry and set back to EXPIRED at the end; no pipeline script, movie output, model or existing result is modified; nothing committed.
- **Pod:** stateless test; the worker deletes the photo and work folders itself and the harness lists `uploads/`, work and temp folders at the end to prove it. On any abort: stop the harness, you press Stop; nothing needs undoing. Never terminate or delete from my side.
- **Privacy item to decide (yours):** the Pod from the movie test (`outside_magenta_snipe`, id `4s96ts150a4e40`) still holds the source photos P002/P003 and the swapped outputs in its container disk unless it was already removed; if you no longer need it, terminating it (your decision, not mine) is the clean way to end that data; the same may apply to older Pods whose stop status I do not know.
- If a test fails: keep the logs, restore nothing (no state changed), report, and fix locally before any new Pod session (a new Pod session needs a new approval).

## 14. Remaining blockers
1. Your approval to implement R1-R8 (local CPU work only).
2. A fresh P002 permission and a Pod approval with the cost cap, only after the code is ready.
3. Decisions: accept `--temp-path` as a deliberate change from the tested command; decode pre-check yes/no; label Option A (overlay per job) vs B (baked-in label plus stream-copy metadata); whether Gate 2A should also cover M2 and the occlusion path; who produces the real label graphic.
4. Unverified until the Pod: the no-face message and time to fail, decode-failure behaviour, EXIF handling, ffmpeg 6.1.1 label and tag behaviour, kill cleanup, reproduction of the baseline output.
5. Not part of this gate: Serverless adapter, R2, Postgres, API, payments, frontend, licensed templates, the 80% quality gate for launch.
