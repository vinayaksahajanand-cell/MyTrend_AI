# GPU performance validation: plan, estimate and approval request (PROPOSAL, NOTHING STARTED)

Written 2026-12-02. **No Pod was started, nothing was pushed, deployed or spent.** Everything below the line "What I need from you" waits for the owner's explicit approval.

## 1. Local image preparation (DONE, free)

| Item | Result |
|---|---|
| New images (the old ones are untouched) | `mytrend-worker:prodbase-opt-local` (7.57 GB, id `e75d60550a7a`) and `mytrend-worker:prod-models-opt-local` (10.86 GB, id `fef78ce21848`) |
| Base | the pinned runtime image, digest `sha256:5594bebd...a900` (same as the documented pin), taken from the local copy: nothing was pulled; the runpod/psycopg layer came from the build cache |
| Packaging | `worker/*.py` (29 files) and `verify_swap.py` are copied in ONE build; all 29 SHA-256 inside the image equal the project files; `PIXEL_BOOST = "512x512"` and the fast checker (`fast=True`) are in the image |
| Dependencies | FaceFusion commit `decc6c9d`, Python 3.12.3, onnxruntime 1.31.0 (CUDA, TensorRT and CPU providers listed; the real GPU is not visible locally), ffmpeg/ffprobe 6.1.1, runpod 2.2.1 and psycopg 3.3.9 in `/opt/workerenv`, 13 models baked in (+ hashes + manifests) |
| Container tests (`scripts/test_worker_image.py --prod --baked --templates-storage --bootstrap --postgres`, no network except an internal throwaway database) | **49 of 49 passed** (content, health, tamper detection, template fetch, bootstrap guards, shared Postgres state, SIGTERM as PID 1) |
| Fast checker inside the image | `verify_swap.py` default and `--fast` both run with the system `python3` and with the FaceFusion venv (it needs no cv2/numpy) |
| Worker zip for a Pod session | `out/perf_pkg/worker.zip`, SHA-256 `3f5539cc...618f` (28 files; the old Gate 2A zip `c322bf41...` predates the integration and must NOT be used) |
| Not done | nothing pushed (the Pod uses the already-pushed runtime image plus this zip, as in Gate 2A; the worker image only matters for the later Serverless endpoint) |

## 2. What the Pod session would measure

Everything runs on ONE Community/Secure A40 Pod in one session, same photo, same templates, so the comparisons are not distorted by host differences (Session 5 and D1 were on different hosts).

Baselines to compare against (all MEASURED on earlier Pods; **CORRECTED 2026-12-02**: my first version of this plan compared with Session 5, but Session 5 used Config B = swapper PLUS the gfpgan enhancer, which the production worker does NOT use, so its times are too high to be the baseline of the worker pipeline):

| Baseline | Pipeline | Processing | Total per render | GPU memory peak |
|---|---|---|---|---|
| **Quick Q1** (closest to the worker), 1080x1920, 280 frames | swapper only, box mask | 32.6 s | 37.1 s | 7,601 MiB (util peak 51 %) |
| Gate 2A, 496x496, 138 frames, through the worker | swapper only, box mask | 16.4 s | 20.8 s script / 23.1 s worker job | 7,012 MiB |
| D1 two-person (two passes), 1440 wide, 300 frames | swapper only, box mask | 54.2 s | 62.9 s | 9,031 MiB |
| Session 5, 1080p, 300 frames (reference only) | swapper + gfpgan enhancer | 44.8 to 47.4 s | 52.0 to 59.1 s | 8.0 to 8.9 GiB |
| Session 5, 720p, 300 frames (reference only) | swapper + gfpgan enhancer | 37.3 to 37.8 s | 44.2 to 45.1 s | 8.1 to 8.6 GiB |

Also known: Pixel Boost 512 on short segments (Session 6, with the enhancer): +2.2 to +2.7 % processing, +1.8 to +2.6 GiB. There is NO earlier swapper-only 720p baseline and no 300-frame swapper-only 1080p baseline, so the in-session control **A (worker command without Pixel Boost)** is the real baseline for the Pixel Boost comparison; the old numbers only show whether this Pod is in the expected range.

### Run list (the PRODUCTION worker command: swapper only, box mask, `--face-selector-mode one --face-selector-order large-small`, libx264 q90)

| Id | Tier | Pixel Boost | Threads | Count | Purpose |
|---|---|---|---|---|---|
| W | 1080p | 512 | 8 | 1 | warm-up, discarded (cold file cache) |
| A | 1080p | OFF | 8 | 2 | in-session control = the worker command as it was BEFORE Pixel Boost |
| B | 1080p | 512 | 8 | 2 | the production configuration (8 = FaceFusion's default; the flag is omitted exactly like the worker does) |
| C | 1080p | 512 | 16 | 2 | thread-count test |
| D | 720p | 512 | 8 | 1 | 720p tier |
| E | 720p | 512 | 16 | 1 | 720p thread test |
| G | 1080p | 512 | 8 (worker default) | 2 | **two real worker jobs through `Worker.process_job`** (real runner, fast checker, finalizer): reads `stage_seconds`, `render_overhead`, GPU peaks from the cost log |
| H | CPU only | | | 3 + 3 | `verify_swap.py` default vs `--fast` on one real output on the Pod's CPU (the PC numbers, 15.9 s vs 8.7 s, may not hold there); also `nproc` |

Optional, only if the clock allows and you want them (each about 2 minutes, occlusion mask is the production default for some templates): 1080p occlusion + Pixel Boost at 8 and 16 threads. Two-person job: NOT in this session (needs two activated photos); the two-person path with Pixel Boost is covered by tests and the integrated code but stays unmeasured on a GPU until a later session.

Decision rules, written down BEFORE the run:
* **Pixel Boost 512 stays** unless processing time rises by more than 10 % or GPU memory peak exceeds 12 GiB; the numbers go into `docs/PERF_PROGRESS.md`.
* **16 threads are adopted only if** processing is at least 5 % faster on both tiers, the output passes `verify_swap.py` with the same counts, and a frame comparison against the 8-thread output shows no visible difference (PSNR above 40 dB; any larger difference is reported, not hidden). Adoption would be a separate code change (a worker setting) with its own tests.
* **Fast checker** is confirmed if it is at least 30 % faster on the Pod CPU with identical verdict lines.
* A run that fails or times out (240 s limit per render) is recorded and not retried more than once.

## 3. Cost and duration estimate (A40 at $0.59/h = $0.00983 per minute; the console price must be read first)

| Phase | Minutes (estimate) | Basis |
|---|---|---|
| Deploy to SSH ready | 3 | Phase 3: 190 s uptime at first check |
| Read-only check, upload (photo, 2 templates 12.6 MB + 4.9 MB, worker zip, scripts, verify_swap.py, manifests) + hash check | 5 | Session 6 / D1 transfers; pipe transfer, SHA-256 verified |
| Models present and verified (13 files, 1.68 GiB; fetch if the runtime image does not carry them) | 3 to 5 | Phase 3: all 13 verified inside about 10 minutes together with boot |
| Renders W, A1, B1, C1, A2, B2, C2, D1, E1 (9 renders; swapper-only 1080p about 40 s, 720p about 30 s each, incl. overhead; CORRECTED from 55 s/45 s, which were the with-enhancer Session 5 times) | 6.5 | Quick Q1: 37.1 s total at 1080p |
| Worker jobs G (2) | 2.5 | render + fast check + finalize |
| Checker timing H, comparison of outputs | 2.5 | 6 checker runs about 9 to 16 s each, PSNR on CPU |
| Gaps between commands (reading output, my turns) | 3 | observed idle in Session 6 |
| Download results + hash verification + your manual Stop | 3 | |
| **Expected total** | **about 28 to 30 min = about $0.28 to $0.30** | comparable to Session 6 (28.4 min, $0.284) |
| Best case | 24 min = $0.24 | |
| **Proposed cap** | **40 minutes and $0.40**, hard stop at T+40, no new render after T+32 | |

Not included: image storage or registry costs (none, the Pod uses the existing runtime image), the optional occlusion runs (+about 4 min, +$0.04), billing rounding. The billed amount is read from the RunPod billing page afterwards and reported separately from this estimate. The RunPod API key still answers 401, so **you start and stop the Pod in the console; the clock keeps running until you press Stop.** An idle Pod is the biggest avoidable cost.

## 4. What I will prepare before you start the Pod (free, CPU only; say if you want it)

1. `scripts/pod_experiments/perf_batch.sh` (+ single-render script and a PowerShell upload script modelled on `session6_upload.ps1` / `gate2a_upload.ps1`): the run list above, per-render timeout, clock guard (T+32 no new render, T+40 hard stop), Pod-ID check, hash-verified inputs, never downloads or deletes anything outside its folders, writes metrics CSV.
2. Fake-FaceFusion tests of those scripts (like `test_movie_pod.sh`), dry-run command printing for every run id, parser checks for the PowerShell.
3. A registry for the worker jobs (G) with the real `frames` and SHA-256 of `male02_1080.mp4` (counts verified locally) and a results report script (`scripts/perf_stage_report.py` already exists).
4. A written run sheet with the exact commands in order, as for Session 6.

## 5. What I need from you before any Pod is started

1. Approval of this plan, the cap ($0.40 / 40 minutes proposed) and the A40 rate you see in the console.
2. **Source image:** the `CLAUDE.md` allowlist is EXPIRED. Name ONE photo (an adult who agreed; for example your own P001) and confirm in writing that it is approved for this private technical test; I then add the exact SHA-256 entry as for D1.
3. The Pod itself, deployed by you per `docs/POD_DEPLOY_CHECKLIST.md` (image digest `5594bebd...a900`, `PUBLIC_KEY`, 30 GB, port 22), then the SSH line and the sentence "Approved Pod ID: <id>. Approved: A40 at $<rate>/hr, cap <minutes> minutes and $<amount>, for the GPU performance validation."
4. Your manual Stop at the end (or tell me again if the API key is fixed).
