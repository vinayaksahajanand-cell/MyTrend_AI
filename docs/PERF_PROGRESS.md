# GPU processing speed and cost: progress report (branch `feature/gpu-optimization`)

Date: 2026-12-02. Written by Session 2. `docs/STATUS.md` was NOT touched (to be updated after coordinating with Session 1).
Everything here was done locally, on the CPU. **No Pod, no RunPod contact, no GPU run, no upload, no deployment, no spending.**
Labels used below: **MEASURED-PC** = timed on this development PC (Windows 10, Intel i5-9500, 6 cores, no GPU; the Pod's CPU may differ). **MEASURED-GPU** = taken from an earlier real
GPU run in the project reports, not re-measured now. **ESTIMATE** = computed or assumed, with the assumption stated. Missing numbers are written UNKNOWN.

## 1. Read this first

1. **Pixel Boost 512 was NOT in the worker's FaceFusion command before this change.** The brief says it must "remain" enabled; the code said the opposite (two tests asserted that
   "pixel-boost" must be absent, and the runner docstring said "no other tuning flag"). Gate 2A, the quick session and D1 were rendered without it. I made it part of the standard
   configuration as required: `--face-swapper-pixel-boost 512x512` in every render and in both passes of a two-person job (a module constant, not a job field, not an environment
   setting; tests fail if it is missing or changed). Effect: about +2 to +5 % processing time and +1.8 to +2.6 GiB GPU memory (MEASURED-GPU in Session 6 and the three-source test, not
   through the worker). **It has not been run through the worker on a GPU.** `512x512` is a valid choice for `hyperswap_1a_256` (checked in the FaceFusion 3.9.2 source in the local image:
   `256x256, 512x512, 768x768, 1024x1024`).
2. **Most of what the brief lists was already done in the code**, so I did not "fix" it (details in section 3): models are verified once and re-stat'ed afterwards, templates are hashed once
   per file state, there is one video encode, the GPU/ONNX facts are measured once at start-up.
3. **The real saving found is in the output checker**, not in model or template handling: about **7.2 s of worker time per 10 s 1080p video (45 % of the checker, about 12 % of the job)**.

## 2. What changed (12 files; patch: `docs/gpu_optimization.patch`, apply with `patch -p1 --binary`; dry run on `main` was clean)

| Change | File | Effect |
|---|---|---|
| Pixel Boost 512 mandatory | `worker/runner.py` (+ 2 tests updated, 3 added) | mandate enforced |
| `verify_swap.py --fast` and `--expect-frames` (default behaviour unchanged) | `scripts/verify_swap.py` | no decoding frame-count probes; the output's REAL decoded frame count comes from the comparison pass, which now stops at the shorter input, so a truncated file is never padded into a pass |
| Production worker uses the fast checker; falls back to the slow way if an old script rejects `--fast` | `worker/checks.py`, `worker/serverless.py` | 15.9 s to 8.7 s per 10 s 1080p pair (MEASURED-PC, 3 runs each) |
| `stage_seconds` in every cost-log record (also for failed attempts, up to the failing stage) | `worker/core.py` | stage-level timing |
| Start-up timing (`build_components`, `template_sync`, `model_preflight`, `sysinfo`, `since_module_import`), logged once and shown in `health` | `worker/serverless.py` | start-up measured |
| Template sync hands its hash check to the registry (signature taken BEFORE hashing) | `worker/template_sync.py`, `worker/templates.py` | first job after a cold start no longer hashes the templates a second time; a replaced file is still caught |
| `scripts/perf_stage_report.py` | new | per-stage means, GPU peaks, cost per video; MEASURED and ESTIMATED printed separately |

Checker detail (MEASURED-PC, `male02_1080.mp4` vs a real 300-frame 1080x1920 output): default 15.7 / 15.8 / 16.3 s, fast 8.5 / 9.0 / 8.6 s. The default mode costs: template frame count 2.6 s,
output frame count 5.1 s, comparison pass 7.8 s; `--fast` drops the first two. A second pair with a face map: 20 s to 9 s (single runs). Both modes print **identical** verdicts and numbers on
real clips, with and without a face map; the project's own 12-case self-test (`verify_swap_selftest.py`) passes with the modified script.

## 3. Items of the brief, one by one

| Item | Finding |
|---|---|
| 1. Model downloads | The worker never downloads: models are baked into the image and `ModelPreflight` only reads. Nothing repeated per job. |
| 2. Model verification | Already once per file state: first check 4.05 s for the 10 required models (1.31 GB, SHA-256 and CRC32 in one pass, MEASURED-PC), repeat check **0.8 ms**. It runs at start-up, not in a job. A replaced or corrupted file is re-hashed and refused. Regression tests added. |
| 3. Template downloads | Already cached on disk and hash-verified at first download; per-job `verify` is a stat (template hash 29 ms for 12.6 MB when it does run). Only the cold-start double hash was removed. |
| 4. Video decoding | Duplicate found and removed in the checker (above). The label check decodes both videos once more: 0.62 s + 1.11 s decode + 0.52 s comparison (MEASURED-PC). Caching the template side would save under 1 s per job: **left as is**. |
| 5. Video encoding | Already one video encode: FaceFusion's (libx264, q90). The finalizer does `-c copy` for video and re-encodes only the audio (AAC). Two-person jobs have the unavoidable second encode (pass 1 output). Nothing to remove. |
| 6. File transfers | One photo download, one output upload per job; no duplicate copies found in the worker. (`render.mp4` and `final.mp4` coexist briefly; removing the first earlier saves disk, not time.) |
| 7. Worker start-up | The GPU/ONNX facts were already measured once and cached; the model hashing already ran at start-up. Added: timing of each start-up step. FaceFusion loads its models inside each render process, so that cost is per job and cannot move to the worker without an in-process FaceFusion (see bottleneck 2). |
| 8. Cleanup | Already guaranteed on success, failure, kill and shutdown (existing tests). Unchanged. |

## 4. Two-person (duo) workflow review: kept as is

I read the FaceFusion 3.9.2 source in the local image (offline container). `extract_source_face` **averages** several source photos into ONE identity (`average_face_identity`), and the headless
selector modes are only `many`, `one`, `reference`. So a single headless pass cannot put two different people on two dancers; the two-pass workflow is the only CLI route. A single-pass
version would need custom in-process FaceFusion code, which cannot be validated without a GPU. **Not implemented.** If it is ever built, it must pass: both people replaced correctly, no
leakage, correct behaviour when the dancers cross (D1 never tested a crossing), and output quality and compatibility. Measured cost of the two passes (MEASURED-GPU, D1): 26.4 s + 27.8 s = 54.2 s processing.

## 5. Cost of one 10 s 1080p single-person video at $0.59/h (worker busy time only)

| Stage | Before | After | Basis |
|---|---|---|---|
| FaceFusion processing | 35.1 s | 36.3 s | quick session 32.6 s for a 9.3 s clip, scaled to 10 s (ESTIMATE); after = +3.5 % for Pixel Boost (ESTIMATE, midpoint of 2 to 5 %) |
| Render overhead (process start, set-up) | 4.4 s | 4.4 s | quick session: 37 s wall minus 32.6 s processing (MEASURED-GPU, Pod harness level) |
| Output check | 15.9 s | 8.7 s | MEASURED-PC; the Pod's CPU is UNKNOWN |
| Finalize (remux, label check) | 2.8 s | 2.8 s | 2.5 s MEASURED-PC for the label check + about 0.3 s remux (ESTIMATE) |
| Photo and template handling | 0.5 s | 0.5 s | ESTIMATE |
| Output upload | UNKNOWN | UNKNOWN | R2 never tested; not included |
| **Total** | **58.7 s** | **52.7 s** | |
| **Cost** | **$0.0096** | **$0.0086** | seconds / 3600 x $0.59 |

Saving about **$0.001 per video (10 %)**; Pixel Boost costs about $0.0002 of that. This is **not** the billed cost: cold starts, idle time, failed jobs and the provider's rounding are not in it. For
templates with the occlusion mask the render is much longer (X1 took 125 s on a Config B render), so the same 7.2 s is a smaller share. Real numbers will come from `perf_stage_report.py` after
one approved GPU run.

## 6. The three biggest remaining bottlenecks (ranked by share of the 52.7 s)

1. **The FaceFusion render itself, about 69 % (36 s).** With the occlusion mask it is about 2.6x longer while the GPU is under-used (17.8 % vs 45.3 % utilisation, Diagnosis round 2);
   two-person jobs run it twice. FaceFusion's thread count defaults to **8** (allowed 1 to 32) and was never tuned: the planned test with 16 (Y3) was never run. Temp frames default to PNG
   (`bmp`, `jpeg`, `tiff` also exist). Needs a GPU session: thread count 8 vs 16, with and without Pixel Boost.
2. **Per-job FaceFusion launch and cold start, about 4.4 s per job plus an UNMEASURED cold start.** Every job starts a new FaceFusion process that re-validates and loads its models. Removing that
   needs FaceFusion running inside the worker (new design, GPU test). The cold start of the 10.9 GB image has never been timed and may dominate the real cost when traffic is sparse.
3. **The CPU checks after the render, about 11 s (21 %): output check 8.7 s + label check 2.5 s.** Next steps, in order of risk: run the two checks at the same time (saves up to about 2.5 s,
   needs two or more vCPUs, UNKNOWN on the Pod), overlap them with the upload, or compare at a lower resolution (changes calibrated thresholds, needs re-calibration on the 12 self-test cases).

## 7. Tests

Full worker suite in the worktree: **427 passed, 116 skipped, 0 failed before; 464 passed, 116 skipped, 0 failed after** (+37 tests: 19 in `test_perf_stages.py`, 15 in `test_checker_fast.py`, 3 in
`test_runner.py`/`test_duo.py`). A 26-mutant check (each change broken on purpose) caught all 26; the first run caught 22 and showed one weak test (a truncated file only failed by an off-by-one),
which I strengthened until the mutant was caught. The web parity fixture test still passes (no message, error code or public job view changed).
Not run: shell/PowerShell Pod suites (unaffected files), database suites, Docker container suites (the images were not rebuilt).

## 8. Before this can go into an image or be merged

- **Rebuild the worker image** before any push: `worker/*.py` and `scripts/verify_swap.py` are baked in together (the fallback in `checks.py` covers a version skew, but they should ship together).
  The images in the repo are already stale versus the code. Not done here.
- **`main` has no commits**, so the branch is an orphan and nothing was committed. The patch is the merge route. Merging needs your approval.
- The Pod-side scripts (`run_movie.sh` etc.) still render without Pixel Boost, so their results are not comparable with worker renders. Not changed.
- Pixel Boost should be measured once through the worker on a GPU (processing time, GPU memory peak) before it is relied on for cost.

## 9. Proposed next step (needs your explicit approval and a cost cap; nothing started)

One short A40 session on the existing worker path: one single-person job with Pixel Boost 512 to read the real `stage_seconds`, GPU peaks and render overhead; then the same clip with thread
count 16 to see whether the render gets faster; plus one cold-start timing if the endpoint exists by then. `perf_stage_report.py` turns the cost log into the final numbers.

## 10. REAL GPU RESULTS (added 2026-12-02, owner-approved A40 session, Pod `06a2r12johmaf2`, source P002, report `notes/perf_report.md`, raw logs `notes/perf_logs/`, videos `out/perf/`)

All numbers MEASURED on one A40 (driver 595.112.07, host CPU Xeon Gold 6342, 96 vCPUs), worker command (swapper only, box mask, 10 s, 300 frames), 9 of 9 renders OK, all 9 video hashes verified. Warm-up W discarded.

| Setting | 1080p processing / total | 720p processing / total | GPU memory peak (sampled 0.5 s) |
|---|---|---|---|
| Pixel Boost OFF, 8 threads (control A, n=2) | 36.9 s / 42.5 s | not run | 7.6 to 7.8 GiB |
| **Pixel Boost 512, 8 threads (B, n=2)** | **40.5 s / 46.2 s** (+9.8 % processing) | 33.0 s / 38.4 s (n=1) | 7.4 to 7.5 GiB |
| Pixel Boost 512, 16 threads (C / E) | 49.9 s / 55.8 s (**23 % SLOWER**) | 43.4 s / 49.3 s (**32 % slower**) | **12.3 to 12.3 GiB (+4.9 GiB)** |

* **Pixel Boost 512: kept** (rule: at most +10 % time, at most 12 GiB). It costs +9.8 % processing, which is at the edge of the rule and about twice the 2 to 5 % assumed earlier; the memory peak did NOT rise (7.7 GiB vs 7.8 GiB; the average rose 3.1 to 3.7 GiB). Frames with and without it differ only slightly (PSNR 54.1 dB). Cost per video about $0.0007 more at $0.59/h.
* **16 threads: REJECTED.** Slower on both tiers and +4.9 GiB of GPU memory; the output is frame-identical to 8 threads (PSNR inf), so there is no quality reason either. 8 (FaceFusion's default) stays; no worker change.
* **Fast checker: CONFIRMED on the Pod CPU:** default 21.0 s vs `--fast` 12.3 s (41.6 % faster; the PC measured 45 %), identical verdict lines. With the 96-vCPU host the checker is single-process, so the gain is the removed decoding, not parallelism.
* **Baseline check:** the control A (36.9 s / 42.5 s, 300 frames) agrees with the Quick Q1 run (32.6 s / 37.1 s for 280 frames, scaled to 300 frames about 35.0 s / 39.8 s): this Pod is about 5 % slower than the Q1 Pod. The Session 5 numbers (44.8 to 47.4 s) include the enhancer and are not comparable.
* **Worker job (G): 1 attempt, NOT completed.** `OUTPUT_INVALID` from the output check: the v1 checker, with no face map for `male02`, counts the 22 template frames (7.3 %, longest run 14) where the dancer's face is hidden or turned away as "unswapped" (the same FAIL that Session 5 showed for male02 under v1; v2 with a face map passes). So `finalize`, `output_upload` and a second job were not measured. Stage seconds of the failed attempt (MEASURED): template_verify 0.02, photo_validate 0.15, **render 45.2 (FaceFusion processing 39.9 + render overhead 5.3)**, **output_check 13.0 (fast checker)**. The job's cost record was not downloaded (the Pod was stopped during the download); the numbers above come from the console line.
* **Process facts:** the upload took 9 minutes (estimated 5); the pipe download of nine 24 to 44 MB videos was slow and was still running at minute 37, when the Pod was stopped; `verify_perf.csv`, `outputs_sha256.txt`, `psnr.csv` (hand-transcribed, see `notes/perf_logs/README_transcribed.txt`) and the job logs were not all downloaded.
* **Cost (ESTIMATE, not the bill):** the batch ended at Pod clock 1352 s ($0.222); verification ended at about 1603 s; the Pod was stopped at about minute 38 (exact stop time UNKNOWN), so about $0.37 to $0.38 at $0.59/h, inside the $0.40 / 40-minute cap. The billed amount is UNKNOWN until the owner reads the billing page.

Open follow-ups: a face map (or the v2 checker) for male02 so a worker job can complete end to end on a GPU; the 720p control and a second 720p run; the two-person path with Pixel Boost on a GPU; the occlusion-mask runs (O1/O2) were not run.
