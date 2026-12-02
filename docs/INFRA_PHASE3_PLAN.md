# Phase 3 test plan: replacement Pod from the private GHCR image (PLAN ONLY, 2026-11-27)

Status: **PLAN ONLY. Nothing is started, created or run.** No Pod, template, registry credential or script for this phase exists yet. (est.) = estimate. Every step below needs the approvals in section 2. See `docs/INFRA_DESIGN.md` sections 13-15 for the design.

> **UPDATE 2026-11-28:** the infrastructure part of this plan WAS run (non-rendering checks only, replacement Pod `oqha1ij7kcbw1u`) and ended `PHASE3_PARTIAL_RENDER_GATED`. **The render was NOT performed.** Actual results are in section 10 at the end of this file. Sections 1-9 below are the original plan and approvals, kept unchanged as history.

## 1. Question this test answers
Can a brand-new Community Cloud Pod, started from `ghcr.io/vinayaksahajanand-cell/mytrend-facefusion-runtime:3.9.2-cuda13.2.1` (digest `sha256:5594bebdaede27c9a92ed530611794eef469c62d859060a72cb674d24b8ca900`), reach a working FaceFusion state in minutes with **no reinstall, no venv rebuild and no manual model download**, and does it reproduce Session 6's Config B result?

## 2. Approvals and preparation needed first (owner)
1. **Read-only registry credential:** create a separate token with `read:packages` only; enter it in RunPod's container-registry settings yourself (never in chat, never in the repo). The PC's write token must not go to RunPod.
2. **Template:** you create the RunPod template: image above, Community Cloud, A40, container disk 30 GB (est.; image 7.3 GB uncompressed plus models 1.7 GB plus work files), expose TCP 22, environment `PUBLIC_KEY` = your public key (the public half only).
3. **Cost cap approval:** proposed below.
4. **Selfie decision:** the only baseline we can compare with uses `selfie2` on `male02_seg150-230` (Session 6). `selfie2` is a stock preview approved for Session 6 only. Reusing it needs your explicit approval; otherwise the run proves the Pod works but cannot be compared with a baseline.
5. **Scripts (written after approval, tested with fakes first, as before):** `phase3_check.sh` (Pod side) and a small PowerShell wrapper. Every step stops at the first failure or unexpected condition.

## 3. Timeline, limits and cost (est.; Community Cloud A40 listed at $0.35/hr, to be confirmed in the console)
| Step | What | Time (est.) | Pass condition |
|---|---|---|---|
| 0 | You start the Pod from the template; you note the start time | | Pod "Running" |
| 1 | Image pull and boot until SSH works | 3-8 min (unmeasured; RunPod documents no image caching) | SSH login within **10 min**, else you stop the Pod |
| 2 | Identity: read-only Pod-ID check (must equal the Pod ID you approve), GPU, driver | 0.5 min | ID matches; A40; driver and CUDA 13.2 usable |
| 3 | Self-check: `selfcheck.sh full` (commit `decc6c9d`, onnxruntime CUDA provider, ffmpeg 6.1.1, headless-run works, GPU visible) | 0.5 min | all values as in section 14 of the design |
| 4 | Method A: send the 2 KB manifests by scp, run `fetch_models.sh` for all 13 models | about 0.5-1 min (est.; Session 6 host measured 25 s) | 13 of 13 verified (SHA-256 and CRC), 1.68 GiB |
| 5 | One Config B render of `male02_seg150-230_1080` with `selfie2` (upload about 5 MB, hash-checked; render about 30 s) | 1.5 min | exit 0, checker v2 PASS, 80 frames |
| 6 | Compare with the Session 6 baseline `s2_B` | CPU, after download | see section 4 |
| 7 | Download the output (about 13 MB) and hash-verify; you stop the Pod | 1-2 min | SHA-256 matches the Pod's list |
- **Expected Pod time: about 10-18 min.** At $0.35/hr that is **about $0.06-0.11**. Processing-only is under $0.01.
- **Proposed cap: 25 minutes and $0.15** (25 min at $0.35/hr is $0.146). Beyond that I stop and ask. If the Pod is on Secure Cloud at about $0.59-0.60/hr, 25 minutes costs about $0.25, so the cap and the cloud type must be confirmed together.
- No idle standby GPU. You stop the Pod manually (the RunPod API still returns 401); I never stop or terminate it.

## 4. Acceptance criteria
1. Pod reaches SSH within 10 minutes of start (boot-time figure recorded).
2. Pod-ID check works from SSH (the PID 1 fix tested locally).
3. Self-check values equal those of the local image.
4. All 13 models verified by SHA-256 and CRC; **no model downloaded by FaceFusion itself** (the `models_downloaded_this_session` list is empty after step 4).
5. Config B render succeeds. **Reproducibility:** best case the output's SHA-256 equals Session 6's `s2_B_male02_seg150-230_1080.mp4` (`d124c5ef...a203`). Cross-host byte equality is untested, so if it differs, the fallback criterion is: checker v2 PASS and mean per-frame difference to the baseline well under 1% of pixels changed, with similar face sharpness and flicker ratios (the Session 6 values: 1.13 and 1.008).
6. Processing time within about 20% of the Session 6 baseline (about 30 s processing) and GPU memory peak about 8.2 GiB.
7. Total Pod time and cost within the cap; the image pull time and the pull-bandwidth fact (GHCR) recorded.

## 5. Failure handling
- No SSH within 10 min, or the Pod has no `PUBLIC_KEY` access: you stop the Pod (RunPod's web terminal can show the boot log if you want to look first). Nothing else is attempted.
- Pod ID differs from the approved one, driver cannot run CUDA 13.2, or any model fails verification: stop at once and report.
- The image cannot be pulled (credential or policy): report; do not switch registries without approval.
- Fallbacks stay as designed and are not part of this test: Method B (PC to Pod over scp, slow) and `pod_setup.sh`.

## 6. Privacy and scope
Community Cloud is acceptable here because this is a non-sensitive technical test (stock preview selfie, internal test footage). No extra1 assets, no celebrity images, no customer data go near it. Outputs stay local. The test never uploads anything to a cloud store.

## 7. What I will deliver after approval
The two small scripts with fake-environment tests, the exact command list for your review, then the run, a download with hash verification and backup, and a report with boot time, pull time, model verification, reproducibility result, timings, GPU memory and the final cost.

## 8. Scripts prepared and tested with fakes (2026-11-27); nothing real has run
Limits adopted by the owner: Community Cloud A40 only, 25 minutes maximum, $0.15 maximum conditional on the console showing $0.35/hr, 30 GB container disk, private GHCR image, no R2. The render stays gated until the owner approves reusing selfie2.

New files: `scripts/pod_experiments/phase3_check.sh` (Pod side: identity and A40 check, image self-check with 0 of 13 models, Method A model fetch with an independent `sha256sum -c` and CRC check, gated Config B render, Pod-uptime cap of 1500 s checked before every stage, lock, timeouts, final status `PHASE3_SUCCESS` / `PHASE3_PARTIAL_RENDER_GATED` / `PHASE3_ABORTED`), `scripts/phase3_run.ps1` (manifest check against the Session 6 record, identity before any transfer, upload with SHA-256 check, run, poll), `scripts/phase3_download.ps1`.
Fake tests: Pod script 18 of 18 passed (no id, wrong id, wrong GPU, gated run, approved run, tampered input, FaceFusion fetching a model itself, failed fetch, models already present, wrong commit, uptime over the limit, render timeout, duplicate run); wrapper 11 of 11 passed with fake ssh/scp (wrong or missing id sends nothing; without the approval switch only the two manifests and the check script are sent, never selfie2 or the segment; with it the render approval is passed; dry run makes no call). The tests found and fixed one real bug (upload verification applied a regex to an array of lines).
Operational note: stage 2 requires a clean image (0 of 13 models), so one Pod session supports ONE pass of the script. Decide the selfie2 question BEFORE starting the Pod; a second pass on the same Pod would fail stage 2 by design.

## 9. Owner approval recorded (2026-11-27)
The owner approved reusing `selfies/selfie2.jpg` for the Phase 3 render, for this technical test only (a Session 6 stock preview; its consent status is unchanged: not the owner's own photo, not authorized by the person shown). Scope: one Config B render of `templates/male02_seg150-230_1080.mp4` on the Phase 3 Pod, nothing else, no other selfie. Run with `-ApproveSelfie2Reuse`, in ONE pass per Pod session. Recorded local hashes: selfie2.jpg `587864e9c6942518e77d54b66813b2482067bb1305ee76d9e3cf79a1f5ed0989`, male02_seg150-230_1080.mp4 `fb88fd14d6d14f34e3a1cc1424bdba0e2e7cb53350077b8d6ee4dca7d4a4f6c2`. Still required before any real RunPod operation: the owner creates the template and registry credential, confirms $0.35/hr in the console, starts the Pod and gives the Pod ID, host and port.

**Status of this approval (added 2026-11-28; the text above is unchanged history):** it was a historical approval for the original plan. It is NOT authorization for any render, for another use of selfie2, or for any future Pod session. On 2026-11-28 the owner approved the non-rendering infrastructure checks only (section 10); selfie2 and the male02 segment were not to be used.

## 10. What actually happened (recorded 2026-11-28)

**Outcome: infrastructure checks COMPLETED. The render was NOT performed. No output video exists.** Final status token: `PHASE3_PARTIAL_RENDER_GATED stages=3 (render NOT run)`. The owner accepted the infrastructure checks.

### 10.1 Approval actually used (replaces the cost cap of sections 3 and 8 for this run)
- 2026-11-28, owner: "Approved Pod ID: oqha1ij7kcbw1u. Approved: A40 at $0.59/hr, maximum 25 minutes and $0.25 GPU spend, for non-rendering Phase 3 infrastructure checks only."
- Why the cap changed: the console offered the A40 only at **$0.59/hr** (the planned $0.35/hr Community price was not offered); the $0.15 cap was conditional on $0.35/hr and therefore did not apply.
- The run used `scripts/phase3_run.ps1` WITHOUT `-ApproveSelfie2Reuse`, so the Pod-side render stage stayed gated.

### 10.2 The replacement Pod
- Pod ID: **`oqha1ij7kcbw1u`** (read from inside the Pod via PID 1's environment and equal to the ID the owner approved). Name `vicious_peach_canidae`; direct SSH <IP redacted> port <port redacted>.
- GPU: **NVIDIA A40**, driver **595.112.07**; container disk 30 GB.
- Started about 03:52:55 UTC on 2026-11-28 (derived from a measured container uptime of 35 s at 03:53:30 UTC).
- **SSH key authentication worked** (first attempt, key `~/.ssh/id_ed25519`). The first SSH check succeeded when the container uptime was 35 s; the image pull time before that was not measured.

### 10.3 Results by stage (log copies in `notes/phase3_logs/`)
| Stage | Result |
|---|---|
| 1 Identity | Pod ID matched the approved ID; A40 confirmed |
| 2 Image self-check | FaceFusion commit `decc6c9d8f8e014878624452c6e8fe208726b4ec` (the pin); **onnxruntime 1.31.0** with CUDAExecutionProvider (TensorRT and CPU providers also listed); **ffmpeg 6.1.1**; Python 3.12.3; `headless-run` usage printed; "models present: 0 of 13" (clean image) |
| 3 Models (Method A) | All **13 of 13 models** fetched by `fetch_models.sh` from the manifests and **independently verified**: `sha256sum -c` 13 OK, and the CRC (`.hash`) check passed for all 13. About 23 s after the script started. FaceFusion fetched nothing itself in this stage |
| 4 Render | **NOT RUN (gated).** `out_phase3/` on the Pod is empty; `out/phase3/` on the PC is empty |

### 10.4 Accidentally uploaded files: removed and verified
- A first invocation of the wrapper was interrupted by the owner. Before it stopped it had uploaded, at about 03:54 UTC, two files that the owner's scope excluded: `/workspace/lab/phase3/selfie2.jpg` (202,220 bytes, SHA-256 `587864e9...0989`) and `/workspace/lab/phase3/male02_seg150-230_1080.mp4` (4,208,284 bytes, SHA-256 `fb88fd14...f6c2`). Both hashes equal the local originals. They were never used; the check script had not started.
- On the owner's instruction, only those two exact paths were removed with `rm` (exit 0) at about 03:59 UTC. Verification afterwards: a search of the whole container filesystem for `selfie2*` and `male02_seg*` found **nothing**; `/workspace/lab/phase3/` holds only `MANIFEST.crc` and `MANIFEST.sha256`; the models folder still holds 26 entries (13 `.onnx` + 13 `.hash`); scripts and logs were untouched. The files are **not** on the Pod. (They were transferred to the Pod host for about 5 minutes before removal; the PC originals are unchanged.)

### 10.5 Pod usage and cost (APPROXIMATE)
- **Approximately 10 minutes** of Pod time, **approximately $0.10** at $0.59/hr (the container disk adds about $0.004/hr, negligible). Measured points: uptime 190 s when the checks began (03:56:05 UTC), about 6 minutes at the file removal (about 03:59 UTC). The Stop time is not known to Claude, so the 10-minute figure is the owner-directed estimate, to be confirmed against the RunPod billing page. Well inside the 25-minute / $0.25 cap.
- Processing-only cost: not applicable (no render). Average cost per successful video: not applicable (0 videos).
- **Pod status at the time of the original documentation: awaiting the owner's manual Stop (later, the owner stated it was manually stopped; still not verified by Claude).** Claude has NOT confirmed it is stopped (the RunPod API returns 401 and Claude performs no Pod operations). Stopping erases the container disk, including the 13 models and the manifests.
- Earlier attempts the same session before this Pod (not counted in the cap above, cost not tracked in this repo, check the billing page): a Pod without our image (`6kr59812lhsi1t`, PID 1 `docker-init`, no `/opt/mytrend`); a Pod whose SSH rejected the key (proxy ID prefix `skq0zwlhuavkug`; the names `short_teal_trout` / `harsh_aqua_toad` were given and their mapping to IDs is unverified; its Pod ID was never read); and `1kpgs1yhtid1jr` (`elderly_blush_wolverine`), where our image was verified present, but the run did not proceed and the host later refused connections (the owner reported it unavailable). Causes were not established.

### 10.6 Acceptance criteria (section 4) after this run
| # | Criterion | Status |
|---|---|---|
| 1 | SSH within 10 min of start | MET for this Pod (SSH answered by about 35 s of container uptime); pull time before that not measured |
| 2 | Pod-ID check works over SSH | MET |
| 3 | Self-check values equal the local image | MET (commit, onnxruntime CUDA provider, ffmpeg, clean 0/13) |
| 4 | 13 models verified by SHA-256 and CRC; none downloaded by FaceFusion | PARTLY: 13/13 verified; "FaceFusion downloads nothing itself" is checked during the render stage, which did not run |
| 5 | Config B render succeeds; reproducibility vs Session 6 `s2_B` | **NOT TESTED** (no render) |
| 6 | Processing time and GPU memory within the baseline | **NOT TESTED** |
| 7 | Cost within the cap; pull time and bandwidth recorded | Cost within the cap (approximate); pull time and bandwidth **not measured** |

### 10.7 Not verified / not done
- No render, so no check of render quality, processing time, GPU memory, cross-host reproducibility, or the content analyser on this image.
- The running image's registry digest was not read from the Pod; the pinned commit and the `/opt/mytrend` contents matched. The end of the image tag on the deploy page was not fully visible in the screenshot.
- Whether the $0.59/hr offer was Community or Secure Cloud was not confirmed (the page did not state it).
- Exact Stop time and final billed amount.
- Not changed: scripts, the Docker image, the registry, configuration. No R2, no extra1 asset and no celebrity image were involved.

### 10.8 Next steps (each needs a new explicit owner approval)
- Any render, including a Phase 3 render and any reuse of selfie2: new approval, new cost approval, and a Pod session in which stage 2 finds a clean image (a Pod that already holds the 13 models fails stage 2 by design, so it needs a new Pod session or a reviewed script change).
- Owner: stop the Pod manually and tell Claude, then check billing.
