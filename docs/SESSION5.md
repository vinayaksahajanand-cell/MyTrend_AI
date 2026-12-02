# Session 5 plan - Config B on the two new templates (prepared 2026-11-27, nothing run on a GPU yet)

Goal: check whether Config B (hyperswap_1a_256 + gfpgan_1.4 blend 80, plus explicit `--face-selector-mode one`) gives a clean swap on a female Indian-style dancer (female02) and a male street dancer (male02), with proof that every frame was swapped.

## Inputs
| Template | Source | Window | Notes |
|---|---|---|---|
| female02_1080 / _720 | Pexels 8751975 (Kathak, 2160x4096) | 1.0-11.0 s, cropped to 9:16 | veil + forehead jewellery overlap the face edge; hands pass beside the face |
| male02_1080 / _720 | Pexels 2795743 (2160x3840) | 2.0-12.0 s | close face, strong tilts, bearded dancer, not Indian |

| Pairing (no cross-gender mixing) | Selfies | Note |
|---|---|---|
| female02 | selfie6 (easy), selfie17 (face smaller), selfie8 (hard: extreme high angle) | selfie23 NOT used (consent unconfirmed) |
| male02 | selfie2 (easy), selfie4 (dark skin, tilt), selfie28 (round glasses + beard) | selfie22 NOT used (consent unconfirmed) |

Runs: 6 x 1080p + 2 x 720p (selfie6 on female02_720, selfie2 on male02_720) + 2 detection-only diagnostics. Expected about 45-50 s per run once warm, so roughly 10-15 minutes of GPU after setup, plus any first-run model downloads.

## Step 0 - free, local, DONE (2026-11-27)
- `scripts/verify_swap.py`: structural check + per-frame changed-pixel fraction (output vs template). Thresholds calibrated on known cases:

| Case | Result | Expected |
|---|---|---|
| Session 4 failed run (swap only in first 10 frames) | FAIL, 290/300 unswapped | FAIL |
| Session 4 variant (`--face-selector-mode one`) | PASS, 0 unswapped | PASS |
| Session 3 selfie2 / selfie4 on clip01 1080p | PASS, 0 unswapped | PASS |
| Control: clip01 re-encoded, no swap | FAIL (0.0065% changed) | FAIL |
| Control: female02_1080 re-encoded, no swap | FAIL (0.0007% changed) | FAIL |
| Control: male02_1080 re-encoded, no swap | FAIL (0.0006% changed) | FAIL |

  Limits: it catches "no swap" and "partial swap"; it does NOT catch a distorted face (the Session 4 close-up case) or a wrong face. Those need your eyes: I will build contact sheets of the worst frames for you to rate.
- `scripts/pod_experiments/run5.sh` (one run, Config B + `--face-selector-mode one`), `session5_batch.sh` (pre-flight, detection-only diagnostics, all runs), `scripts/session5_upload.ps1`, `scripts/session5_download.ps1`, `scripts/session5_verify_all.py`.

## Step 1 - pod (YOU start it; billing begins; I never start, stop or terminate it)
Requirement: a running pod with FaceFusion 3.9.2 at `/workspace/facefusion` and venv `/workspace/ffenv`. Session 4 showed a migrated pod can come back EMPTY. If it is empty, the rebuild is `scripts/pod_setup.sh` (installs software, about 15 min of billed time) and needs your separate approval before I run it.
From the RunPod console copy the SSH host and port ("SSH over exposed TCP").

## Step 2 - upload (PowerShell, repo root)
```powershell
.\scripts\session5_upload.ps1 -PodHost <HOST> -PodPort <PORT> [-KeyPath C:\path\to\private_key]
```
It creates `/workspace/lab/{templates,selfies,out5,logs5}`, copies the 4 templates, the 6 selfies and the scripts, then lists what arrived. It deletes nothing.

## Step 3 - run (on the pod; detached so an SSH drop does not stop it)
```powershell
ssh -p <PORT> [-i <KEY>] root@<HOST> "nohup bash /workspace/lab/session5_batch.sh > /workspace/lab/logs5_batch.txt 2>&1 &"
ssh -p <PORT> [-i <KEY>] root@<HOST> "tail -n 20 /workspace/lab/logs5_batch.txt"
```
Wait for the line `SESSION5_BATCH_FINISHED`. The batch aborts early with a clear message if inputs, FaceFusion or the venv are missing.

## Step 4 - download (PowerShell, repo root)
```powershell
.\scripts\session5_download.ps1 -PodHost <HOST> -PodPort <PORT> [-KeyPath C:\path\to\private_key]
```
Writes only into NEW folders `out\session5` and `notes\session5_logs`; refuses to run if they already hold files.

## Step 5 - local verification (CPU)
```powershell
py -3.12 -I scripts\session5_verify_all.py
```
Writes a NEW `results_session5_verify.csv` (refuses to overwrite). Then I inspect the detection diagnostics, the weak spots (veil/jewellery frames, male02 first 2 s), and write `notes/session5_report.md` and `results_session5.csv`.

## Done means
- 6/6 1080p runs produced a file, verify_swap PASS on all (or each FAIL explained).
- Detection diagnostics show the face found in every shot of both templates.
- Timing and GPU memory logged per run.
- Output files and logs saved locally BEFORE any stop recommendation.

## GPU cost rule
When the downloads are verified I will give the GPU WORK COMPLETED - COST REMINDER block. A dedicated pod keeps charging while idle (about $0.60/hr on the A40).

---

# Session 5 closeout (CPU only, 2026-11-27)

Nothing new was rendered; no Pod was started, restarted or modified; nothing was installed or downloaded. Original masters, original verification results (`results_session5_verify.csv`) and the original report text were kept. New results are saved in new files.

## 1. Why the checker said FAIL (root cause) and the fix
The v1 checker judged EVERY frame by "did any pixels change". A template frame with no detectable face has nothing to swap, so it can never change, and was counted as a failed swap. female02 has 32 such frames (dancer faces away, veil over the head: frames 14-29 and 95-110); male02 has 22 (face behind a hand or head bowed: 74-76, 78-79, 187, 226-227, 286-299). The same frames were "unswapped" for every selfie, which pointed at the template.
Fix (`scripts/verify_swap.py` v2; v1 kept as `scripts/verify_swap_v1.py`):
- `scripts/build_face_map.py` turns each detection-only (face_debugger) video into a per-frame "template has a detectable face" map (`notes/face_maps/*.json`). The map was cross-checked against the swap results: the no-face frames it finds are exactly the frames the swaps left unchanged.
- v2 counts only frames where the template has a face. Frames without a face are EXCLUDED and reported. A face frame that did not change is a failed frame. FAIL when more than 5% of face frames are unchanged or more than 15 consecutive face frames are unchanged (about 0.5 s). Structure checks (size, fps, frames, duration) are kept. WARN lines appear for no-face frames that changed, and for a template whose face coverage is under 30%.
- Without a face map v2 behaves like v1 and says so.
- What it cannot see: distorted or wrong-looking faces (the Session 4 close-up case). That still needs human review.

## 2. Checker tests (`scripts/verify_swap_selftest.py`, saved in `notes/session5_review/checker_v2_selftest.txt`): all 12 cases as expected
Known good: 4 Session 5 outputs (PASS); Session 4 car-template selector-one variant (PASS); Session 3 clip01 render without a map (PASS). Known bad: Session 4 failed run, 10 of 300 frames swapped (FAIL, 290 unswapped); re-encoded female02 and male02 with no swap (FAIL). Synthetic partial swaps built from a real output by splicing template frames back in: first half unswapped (FAIL), 20 consecutive face frames unswapped (FAIL), 5 frames unswapped (PASS, tolerated glitch).
Re-verification of all 8 Session 5 outputs (`results_session5_verify_v2.csv`, `scripts/session5_verify_v2.py`): **8 of 8 PASS**; face frames 268 (female02) and 278 (male02), 0 unswapped, 0 no-face frames changed.

## 3. Delivery encodes (CPU, libx264 slow, 2-pass, `out/session5/delivery/`; masters untouched)
Test over 6-10 Mbps on three masters first (`notes/session5_review/delivery_test.csv`), then all 8 (`results_session5_delivery.csv`, `scripts/make_delivery.py`). Chosen: 8 Mbps for 1080p, 6 Mbps for 720p. Metrics are vs the master via ffmpeg libvmaf; "face" = fixed crop around where the face appears.

| Video | Master MB | Delivery MB | Smaller by | VMAF whole / face | PSNR Y whole dB |
|---|---|---|---|---|---|
| female02 1080 (selfie6 / 17 / 8) | 76.0 / 76.1 / 76.1 | 9.95 each | 7.6x | 96.7 / 96.8 | about 45.7 |
| male02 1080 (selfie2 / 4 / 28) | 49.0 / 49.1 / 49.1 | 9.9 each | 5.0x | 98.1 / 98.0 | about 48.7 |
| female02 720 (selfie6) | 33.3 | 7.48 | 4.5x | 97.9 / 97.9 | 47.0 |
| male02 720 (selfie2) | 26.1 | 7.37 | 3.5x | 98.6 / 98.6 | 49.1 |

- Encode time 9-35 s per file on this PC. At 10 s per video these are about 10 MB, under the roughly 16 MB messaging-app limit. Silent, H.264 High, yuv420p, faststart.
- Worst single-frame VMAF is about 89-94 depending on the file (in the CSVs); the mean is what matters for viewing.
- Visual check (my reading, not your judgement): in 4 face/hand/jewellery crops, master and delivery looked identical at normal size, and the x8 amplified difference showed only faint speckle along edges (`notes/session5_review/delivery_compare_master_vs_delivery.jpg`). VMAF above about 95 is usually treated as near-transparent, but please compare the delivery files yourself before treating this as approved.
- 4 and 6 Mbps were also tried on 720p; 6 Mbps was chosen to stay inside the 6-10 Mbps range asked for.

## 4. Review material for your rating (`notes/session5_review/`)
- `faces_female02.jpg`, `faces_male02.jpg`: rows are moments, columns are template | three selfie outputs; top row shows the selfies. Frame numbers in `frames_*.txt` (male02 includes frame 190, the hand-across-mouth weak spot).
- `res_female02.jpg`, `res_male02.jpg`: template | 1080p output | 720p output (scaled up), same frames.
- `overview_<video>.jpg`: 10 full frames from each of the 8 videos.
- `quality_metrics.csv`: sharpness and flicker proxies (see `docs/SESSION6.md`).
- `RATING_SHEET.csv`: your 1-5 identity and artifacts ratings. **All fields are PENDING. No rating has been entered by me.** The original `results_session5.csv` rating columns are also still empty.

## 5. Remaining after this closeout
- Your ratings (and your own look at the delivery files).
- Session 6 quality experiments: see `docs/SESSION6.md` (plan only; waiting for your approval).
- Licence verification of hyperswap_1a_256 and the other models (ledger updated; unknown counts as NO).
- Pexels licence/release position for the female02 and male02 sources, consent for selfie21/22/23.
- Pod status is unknown to me; I rely on what you tell me.

## 6. New files this closeout
scripts: `verify_swap.py` (v2), `verify_swap_v1.py`, `verify_swap_selftest.py`, `build_face_map.py`, `session5_verify_v2.py`, `make_delivery.py`, `make_review_sheets.py`, `analyze_quality.py`, `make_segments.py`. Data: `notes/face_maps/`, `notes/session5_review/`, `out/session5/delivery/`, `results_session5_verify_v2.csv`, `results_session5_delivery.csv`, three short test segments in `templates/`.
