# Gate 2A: local implementation (R1-R8) and final readiness report (2026-11-30)

LOCAL CPU WORK ONLY. No Pod, no RunPod contact, no upload, no GPU render, no model download, no Serverless endpoint, no package install. The allowlist is still EXPIRED (checked with the real preflight: P002 and P003 are blocked), politician images untouched, no commit, existing movie outputs and baseline hashes unchanged (M2 `ea41d67a...`, M3 `a284f79f...`, cuts `520d83b3...`, `4a476d22...`, `9941ce66...`). Backups of every existing file I changed: `notes/backup_before_gate2a/`. No GPU activity is approved by the owner's message; none happened.

## 1. What was built (R1-R8) and the owner's decisions
| # | Item | Files | Status |
|---|---|---|---|
| R1 | Runner: venv interpreter path, **unique per-job `--temp-path`** inside the job's work folder (removed after success, failure, kill), classification (model text -> MODEL_INVALID, `no source face detected` -> NO_FACE, exit 2 -> INTERNAL, else RUNNER_FAILED), new non-retryable code MODEL_INVALID | `worker/runner.py`, `errors.py` | done, tested |
| R2 | **Model preflight**: read-only, no network, never writes or deletes; existence + CRC32 vs `.hash` + SHA-256 vs manifest; runs before every claim; a failure claims nothing; occlusion model required only for occlusion masks | `worker/models.py`, `core.py` | done, tested on real files |
| R3 | **ffmpeg CPU decode pre-check** before any GPU step (one stream, right codec, one frame, size equals header, zero decoder errors) | `worker/decode.py`, `core.py` | done, tested with real ffmpeg |
| R4 | Output checker passes a template's face map to `verify_swap.py` | `worker/checks.py` | done, tested |
| R5 | **Label Option B**: original label artwork, template baking tool, per-job metadata by stream copy, visible-label verification; Option A kept as a fixed fallback (label scaled to video width) | `worker/assets/*`, `prep_template.py`, `provenance.py`, `templates.py` | done, validated on real data (section 3) |
| R6 | Cost record per attempt now carries GPU memory peak, utilisation peak, output bytes, resolution, frames, runner and finalizer seconds | `worker/gpu.py`, `costlog.py`, `core.py` | done, tested |
| R7 | Pod harness (`gate2a_run.py`, tests A/B/C, fake dry-run mode), config and registry, worker zip builder, upload and download scripts | `worker/gate2a_run.py`, `gate2a_config.example.json`, `templates_gate2a.json`, `scripts/build_worker_zip.py`, `scripts/gate2a_upload.ps1`, `gate2a_download.ps1` | done, tested with fakes |
| R8 | Session clock guard: no new job after T+15 min, hard stop T+18 min, job timeout capped to the time left | `worker/clockguard.py`, `gate2a_run.py` | done, tested |
Owner decisions applied: unique per-job `--temp-path`; ffmpeg decode check included; label Option B preferred (to be validated before permanent adoption); first real render is M3 + P002 only (no M2, no occlusion path); original SVG label created for review; politicians excluded; allowlist untouched.
`Worker` now REQUIRES a decoder and a model preflight (keyword-only), so a worker cannot be built without them.

## 2. The label for your review (nothing uses it in production yet)
Original, simple artwork: a dark rounded plate with a pixel-letter wordmark, line 1 white "AI GENERATED", line 2 teal "MYTREND AI". Generated from one geometry list, so the SVG and PNG always match (no SVG renderer needed).
- **SVG (please review): `worker/assets/ai_label.svg`** (open it in the editor's preview; 632 x 200 units, 208 shapes). PNG master: `worker/assets/ai_label.png`. A preview on a mid-grey background is `out/gate2a_prep/label_preview_on_grey.png` (I looked at it: legible, clean edges).
- Placement used for M3: bottom-right, 35% of the frame width (174 x 56 px on the 496 x 496 template, at x 307, y 425), margin 3%. On a small clip the text is about 15 px tall; if you want it bigger, change `--width-fraction` (for example 0.40) and the template is re-baked. Colours, wording and size are yours to change before any production use.

## 3. Option B validated on real files (CPU only)
- Baked into a copy of the M3 cut (`templates/gate2a/M3_ironman_seg0.6-5.2_sq496_labelled.mp4`, sha256 `ff8c3348...`, 138 frames, 1.3 s encode, original cut untouched).
- **A real FaceFusion output keeps the label region almost exactly:** the real M3 baseline output vs the unlabelled cut, label region: mean difference 1.80, worst frame 1.93 (scale 0-255).
- **A missing label is obvious:** the same real output without a label vs the labelled template: mean 54.0, worst 63.9. The default tolerance 6.0 sits about 3x above the preserved-region noise and about 9x below the missing-label difference.
- **Finalizer verdicts:** a stand-in for FaceFusion(labelled template) (label overlaid on the real output, encoded at crf 5 like FaceFusion's quality 90): label verified, metadata verified, 0.4 s. The unlabelled real output: label NOT applied, job would fail PROVENANCE_FAILED. Synthetic tests additionally show a swap that covers the label is refused.
- **Per-job cost:** the metadata step is a stream copy, so the frame checksums are identical to the input (lossless) and no second encode happens. Measured on the real clip: 0.4 s including the label check.
- Not yet proven: that FaceFusion run on the baked template really leaves the label region within tolerance (needs the real Pod render), and the Pod's ffmpeg/ffprobe 6.1.1 behaviour (all of this ran on 9.1).

## 4. Model preflight validated on the real model files
Run read-only against the PC's verified copies (`infra_models/facefusion-3.9.2`, 17 model files): the 9 models needed for the box mask passed (10 with `xseg_1`); first check 3.0 s (hashing), repeat check 0.001 s; the network was blocked during the run and not used; the folder's sizes and timestamps were identical afterwards, also after checking against a deliberately wrong manifest (reported as `SHA-256 differs`, nothing deleted, renamed or fetched). This also confirms the `.hash` file format assumption (8 lowercase hex digits of CRC32) on real files.

## 5. Tests
- Worker suite: **182 tests pass on Windows** (3 skipped) **and on Linux/WSL** (5 skipped there because Ubuntu has no ffmpeg; those run on Windows with ffmpeg 9.1). Warnings treated as errors for unclosed files.
- Real-subprocess tests against a stand-in `facefusion.py` (no GPU): success, no-face text, model-error text, exit 2, generic failure, hang with a child process: the process tree is killed at the timeout, the per-job temp folder, partial output and work folder are gone, two jobs on one template never share a temp folder, nothing goes to the shared default temp location. On Linux also verified that the hung child process is dead.
- New PowerShell tests for the upload and download scripts: **45/45** (identity first, gate first, LF hash record, worker zip extracted on the fake Pod, config carries the adult confirmation only with `-OwnerConfirmedAdult`, 13 files verified, resume, dry run).
- Older suites rerun after I touched the shared fake ssh (additive): `test_movie_ps` 43/43, `test_diag2_ps` 43/43, `test_movie_pod` 63/63 (all pass).
- **Mutation check: 21 deliberate breakages of the new safety code, all caught** (decode and model preflight bypass, temp path, classification, CRC/SHA checks, label tolerance, metadata check, clock guard, face-map pass-through, per-job output expectation, label size and region checks). One survived at first (the harness's per-job output expectation); a test was added and it is now caught. Bugs found by testing: the harness' "no output" check looked at all outputs instead of this job's; a label could be planned at an unreadable size (now minimum 96 px and at most 60% of the width).

## 6. Package and commands for the (not yet approved) Gate 2A session
Prepared artifacts: `out/gate2a_pkg/worker.zip` (21 files, sha256 `c322bf41b1bfeccede1d9f2ea1d75d113b01742a7858c3c6d51ee026db048b20`; rebuild if any worker file changes), the labelled template and its registry `worker/templates_gate2a.json`.
1. Owner: written adult statement for P002, allowlist entry (I back up `CLAUDE.md` first and expire it afterwards), deploy one A40 from the private image, send the console screenshot, approve the Pod and the $0.177 cap.
2. Read-only check on the Pod (identity, uptime, GPU idle, ffmpeg version, `python3 -c "import sqlite3"`, models folder, free disk).
3. `.\scripts\gate2a_upload.ps1 -ApprovedPodId <id> -PodHost <host> -PodPort <port> -SelfiePath selfies\consent\P002_virat.jpg -OwnerConfirmedAdult -KeyPath $env:USERPROFILE\.ssh\id_ed25519` (13 files, gate first, identity check before any transfer).
4. `bash /workspace/lab/fetch_models_sharp.sh /workspace/lab/gate2a/MANIFEST.sha256 /workspace/lab/gate2a/MANIFEST.crc` (about 30 s).
5. `cd /workspace/lab/gate2a && python3 -m worker.gate2a_run --config /workspace/lab/gate2a/gate2a_config.json --test A --deploy-epoch <container start minus 60 s>`; then optionally `--test B` (non-person image made on the Pod) and `--test C --c-timeout 8` (forced timeout).
6. `.\scripts\gate2a_download.ps1 -PodHost <host> -PodPort <port> -KeyPath ...` into `out\gate2a` and `notes\gate2a_logs`; you stop the Pod; local analysis (frames vs baseline, verify_swap, tags, label region, cost record), report, cost block, allowlist back to EXPIRED.
Expected results: see `notes/gate2a_real_worker_preparation_2026-11-30.md` section 9 (A: completed, label verified, metadata read back, photo/work/temp folders gone, models folder untouched, no download; B: failed NO_FACE with the exact FaceFusion text and time to fail recorded; C: TIMEOUT, no process left, GPU free).
Time and cost: unchanged estimate, about 8-13 minutes of Pod time (about $0.08-0.13 at $0.59/hr, estimate), cap 15 + 3 minutes = $0.177. The harness refuses new jobs after T+15 min and stops at T+18 min.

## 7. Confirmed only when approved testing begins (unverified now)
1. That FaceFusion accepts `--temp-path` with the otherwise unchanged command and the output equals the baseline (near-identical frames outside the label).
2. The exact no-source-face text and time to fail (the marker `no source face detected` is from the source code as read by a helper, second-hand).
3. Decode-failure behaviour for a damaged photo inside FaceFusion (our ffmpeg pre-check should make it moot) and EXIF orientation handling.
4. The model preflight's required list is a superset guess (box mask: detector, landmarkers, recogniser, face classifier, three content-analyser models, swapper); a model FaceFusion needs but the list lacks would show as a fatal "validating ..." line (MODEL_INVALID).
5. ffmpeg/ffprobe 6.1.1 on the Pod: stream-copy with `use_metadata_tags`, tag read-back, region crop for the label check.
6. The label region staying within tolerance after a real FaceFusion pass over the baked template (calibrated here on the real output of the unlabelled template).
7. `sqlite3` in the Pod's `python3`; the worker package extraction with `python3 -m zipfile`.
8. Kill behaviour on the real FaceFusion (its ffmpeg children) and a free GPU afterwards.
9. FaceFusion's per-run pings of the download URLs (latency; it also ran during the M2/M3 session).

## 8. Remaining blockers
- Your separate approval of: fresh P002 permission (allowlist entry), Pod creation, and the $0.177 budget. Nothing else is needed from the local side.
- Your review of the label (SVG and preview), including size and wording; changing it means re-baking the template (1 s, local) and rebuilding the zip.
- Still not built (outside Gate 2A): Serverless adapter, R2 storage, Postgres jobs table, API/auth, payments, frontend, licensed/original template footage, decode-level EXIF handling, output retention policy.
- Privacy: see `notes/pod_privacy_check_outside_magenta_snipe_2026-11-30.md` (container disk is documented as cleared at stop; confirm in the console; terminating is your decision).
