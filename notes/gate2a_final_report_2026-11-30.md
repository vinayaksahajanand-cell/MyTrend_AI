# Gate 2A final report (2026-11-30): first real FaceFusion integration test through the worker

**Verdict: Gate 2A PASSES for its approved scope (one real M3 job with P002 and the baked-in label).** Optional tests B (no-face) and C (forced timeout) were not approved and were not run, so those two behaviours stay unverified on the real FaceFusion (section 7). No RunPod contact, new Pod, upload or GPU job happened in this closure step; it is local analysis only. P002 allowlist: EXPIRED again (section 6).

## 1. What ran
- Pod `outside_magenta_snipe-migration`, id `xgi8gppohoqw8q`, NVIDIA A40, driver 595.112.07, fresh container (empty `/workspace/lab`, nothing left from older Pods), `ffmpeg`/`ffprobe` 6.1.1, Python 3.12.3, sqlite3 3.45.1. Read-only identity check equalled the approved id before anything was sent.
- Upload through the gated script: 13 files, SHA-256 verified; verified model fetch (17 models); worker zip extracted with `python3 -m zipfile`.
- One real job through submit -> worker -> model preflight -> decode check -> FaceFusion (unique per-job `--temp-path`) -> output check -> label verification and metadata -> store -> complete, using template `m3_ironman_labelled` (M3 cut with the approved label baked in), mask `box`, photo P002.
- One defect found and fixed during the run (no GPU used by it): the first submission was refused with "JPEG is truncated" because the real P002 photo has a 1,407-byte maker-note trailer after its end marker; the structural check now requires an end marker after the main frame header (trailing data allowed, thumbnails handled) and the ffmpeg decode check still catches damaged pixels. 184 tests pass; the worker package was rebuilt (v2 sha256 `d28df47d5e28881266e0b57479aba25c95ccb2d752ab1c23a6327d0e7b52f5da`), re-sent and verified on the Pod, and test A was re-run: `GATE2A_SUCCESS test=A`. (A path-conversion slip in my shell on the first re-send was refused by the transfer tool and changed nothing on the Pod.)

## 2. Timing, memory, cost (GPU WORK COMPLETED - COST REMINDER)
- GPU tasks completed: model fetch, one worker job (test A). Remaining: none approved.
- **Processing time (FaceFusion's own line): 16.39 s** (owner's figure 16.4 s). **Job wall time: 23.12 s** (runner 20.59 s, decode check and checks around it, metadata/label step 0.53 s, store). Harness total 25.07 s including the 1.8 s model preflight (9 models rehashed).
- **GPU memory peak: 7,012 MiB** (7.0 GiB); GPU utilisation peak 78% (sampled every 0.5 s, so the peaks are approximate).
- Versus the earlier script session for the same clip: 20.8 s total / 16.57 s processing / 7,775 MiB peak; the worker adds about 2.3 s of wall time (decode check, output check, label/metadata step, storage) for the same processing time.
- **Actual cost: $0.13** (owner, from the console after stopping Pod `xgi8gppohoqw8q`); within the $0.177 cap (73% of it). At the assumed $0.59/hr that corresponds to about 13.2 minutes of Pod time (derived estimate; the console price and the stop time were not supplied to me, and the T clock showed the job finishing at about T+11.5 min).
- Processing-only cost: 16.39 s x $0.59/3600 = about $0.0027 (estimate at the assumed rate). Worker-time cost: 23.12 s -> about $0.0038 (estimate). **Allocated cost per successful video: $0.13** (includes boot, upload, model fetch, my defect fix and idle; it is one video, so one-off setup dominates). Successful videos 1, failed videos 0 (the refused first submission never reached a job).
- Pod status: Stopped by the owner. Files safely saved locally: yes (hash verified).

## 3. Output, hash, label, metadata
- File: `out/gate2a/761f2c61958ee898e695defc.mp4`, 4,140,642 bytes, H.264, yuv420p, **496 x 496, 30 fps, 138 frames, 4.60 s**.
- **SHA-256 `d676bbeb920cf0b2fb2a904a657c8c80f230bdd372d767875571fd13136c6173`: local equals the Pod's list (match confirmed again here).**
- **Label:** present and verified. Label region (174 x 56 px at x 307, y 425): output vs the labelled template mean difference 1.74, worst frame 1.96 over 138 frames (tolerance 6.0); against the unlabelled cut the same region differs by 55.8 mean / 65.7 worst, proving the label is really there. The label in this output is the owner-approved design, unchanged.
- **Metadata read back (ffprobe 6.1.1 on the Pod, again locally):** `ai_generated=true`, `generator=Mytrend_AI`, `source_template=m3_ironman_labelled`, `job_id=761f2c61958ee898e695defc`, `created_utc=2026-11-30T09:57:47Z`. Written by stream copy (no second encode).
- `verify_swap.py` (all frames counted, no face map), output vs labelled template: PASS, 138/138 frames changed, 0 unswapped, longest unswapped run 0.

## 4. Comparison with the baseline outside the label
Baseline = `out/movie/M3_P002_virat.mp4` (hash `a284f79f...`, unchanged): the earlier real swap of the unlabelled cut with the same photo and settings, rendered by the script pipeline without `--temp-path`. Label region blacked out in both videos before measuring.
| Region | PSNR average (min frame) | SSIM |
|---|---|---|
| whole frame minus the label | 45.2 dB (43.3) | 0.992 |
| face area (x 100-385, y 25-410) | 46.2 dB (42.5) | 0.993 |
| top-left corner 100 x 100 (untouched background) | 43.0 dB (38.8) | n/a |
| top-right corner 60 x 60 | 46.7 dB (44.9) | n/a |
| reference: baseline vs the original actor, face area | 38.3 dB | 0.990 |
| reference: Gate 2A output vs the labelled template, face area | 38.4 dB | 0.990 |
Reading: the swapped face is the same swap as the baseline. The gap to the baseline (43-47 dB everywhere, including untouched corners) is generic video re-encode noise: the labelled template went through one extra H.264 generation at its one-time bake, then FaceFusion encoded again. The face area is not more different from the baseline than the untouched background is, while it differs by 38 dB from the original actor, so the swap itself is reproduced. The output is not bit-identical to the baseline (it could not be: different input file); the new `--temp-path` flag changed nothing visible.

## 5. Cleanup results (from the Pod report, all as expected)
Photo deleted after the job (`input_deleted` 1; uploads folder empty); work folders gone (so the FaceFusion temp folder inside the job folder is gone); the default FaceFusion temp location `/tmp/facefusion` was never created; no FaceFusion process left; GPU compute apps 0; models folder unchanged by the job (no download or deletion); one output stored for the job. Pod-side files (the two uploaded inputs, the worker storage output, logs) stayed on that Pod's container disk until it was stopped; the docs say the container disk is cleared at stop (not confirmed by me).

## 6. Allowlist reset and protected files
`CLAUDE.md` set to `SRCIMG_STATUS=EXPIRED` (backup `notes/backup_before_claude_gate2a_close_1539.md`). Verified with the real preflight right afterwards: `selfies/consent/P002_virat.jpg`, `selfies/img_Virat_Kohli.jpg`, both P003 copies, `P001_front.jpg`, `Narendra_Modi.jpg`, `rahul gandhi.jpg`, `amit_shah.jpg` and "P002 + P003 together" are all BLOCKED. `notes/ct_eval/authorized_selfies.json` unchanged. Baseline outputs unchanged (M2 `ea41d67a...`, M3 `a284f79f...`). Nothing committed.

## 7. What Gate 2A proved, and what it did not
Proved on the real Pod and real FaceFusion 3.9.2: the exact tested command plus a unique per-job `--temp-path` works and reproduces the swap; temp isolation and cleanup after a successful job; model preflight (9 models, 1.8 s, no download, models folder untouched); the ffmpeg decode pre-check on a real photo; label Option B end to end (baked label kept within tolerance after a real FaceFusion pass, metadata by stream copy, ffmpeg/ffprobe 6.1.1 behaviour); the clock guard started the job at T+10.9 min; the cost record carries GPU memory peak, output size, resolution and frames; `python3` has sqlite3 and the zip extraction works.
Not verified on real FaceFusion (tests B and C were not approved): the exact no-source-face message and time to fail (marker `no source face detected` is from the source code as read by a helper); the kill path with FaceFusion's real child processes and a free GPU afterwards; temp cleanup after a failure or a kill (verified only with a stand-in program); damaged-photo and EXIF behaviour inside FaceFusion; the occlusion path (M2) through the worker; FaceFusion's per-run URL pings (latency, not measured); cold start of any Serverless worker; throughput under several jobs.

## 8. Next Phase 3 task
Phase 3 in `docs/PLAN.md` is "production worker: RunPod endpoint, models baked in; measured cold start and cost per successful video". The worker core and the real-Pod integration are now proven for one job, so the next task is **Gate 2B-local: the Serverless-ready worker package, built and tested locally with no endpoint created** (needs your approval to start):
1. A worker-mode container entrypoint (the current image boots sshd) with the models baked in or on a read-only layer, so a cold worker needs no 30-second fetch; build plan and size/cold-start estimate.
2. The Serverless `handler` adapter around `process_job` (about 15 lines plus tests; the `runpod` package and an endpoint are not needed to test it locally, only to deploy).
3. State and storage behind interfaces for production: an external jobs table (Postgres-compatible; the worker's SQLite is a stand-in) and object storage (R2 was postponed, so the decision of where uploads and outputs live is needed before deploying anything).
Decisions needed from you for that task: storage provider (R2 or another), database host (Supabase Postgres per the plan), and whether the next paid Pod session should also close the unverified items (tests B and C, M2 with the occlusion path, a cold-start measurement), which would cost about $0.03-0.10 more in Pod time. Separate parallel items still owed: the manual privacy check of the old Pods, earlier Pods' stop times, blind ratings (Sessions 5 and 6, three-source sheet), and licensed or original template footage before any public use.
