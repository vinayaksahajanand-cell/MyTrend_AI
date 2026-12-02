# Gate 2A: final approval checklist (2026-11-30)

**Statement of what did and did not happen.** In this review no GPU, Pod, RunPod console or API, upload, download, model download, package install, allowlist change (it is EXPIRED and blocks P002, P003 and the politician images), production action, commit or push occurred. P002, P003 and politician images were not used. Baselines are unchanged (M2 output `ea41d67a...`, M3 output `a284f79f...`). Work done: reading, CPU-only preview images from the original movie cuts and the label-baked M3 template, one run of the existing test suite, and this report.

## 1. Label review findings (nothing in the design was changed)
**Files and dimensions**
| File | Size | What it is |
|---|---|---|
| `worker/assets/ai_label.svg` | 632 x 200 units, 10,385 bytes, 208 shapes | the label artwork (please open it in the editor preview) |
| `worker/assets/ai_label.png` | 632 x 200 RGBA, 2,650 bytes | master raster, same geometry |
| `out/gate2a_prep/label_preview_on_grey.png` | 800 x 300 | label on mid-grey |
| `out/gate2a_prep/label_M3_dark_frame_496.png` | 496 x 496 | actual M3 output resolution, darkest background under the label (frame 89, luma 45/255) |
| `out/gate2a_prep/label_M3_bright_frame_496.png` | 496 x 496 | actual M3 resolution, brightest background (frame 56, luma 93/255) |
| `out/gate2a_prep/label_M3_dark_closeup_x4.png`, `label_M3_bright_closeup_x4.png` | 760 x 288 each | 4x close-ups (nearest neighbour, real pixels) |
| `out/gate2a_prep/label_review_sheet_M3.png` | 1520 x 784 | both frames at 1:1 over both close-ups (the one to look at) |
| `out/gate2a_prep/label_M2_bright_frame_720x1280.png` | 720 x 1280 | worst case: bright white clothing, M2 frame 109, label planned by the same rule at 252 x 80 px at (446, 1178); preview only, no M2 template exists |
**Findings**
- **Wording:** "AI GENERATED" (white) and "MYTREND AI" (teal), upper case pixel letters. Clear, no ambiguity.
- **Colours:** plate rgb(15,15,20) at 72% opacity, white text (255,255,255), teal text (79,209,197).
- **Readability (measured contrast, WCAG formula):** white text 15-18:1 over the real M3 backgrounds, 7.8:1 over pure white, 19.7:1 over black; teal text 8-10:1 over the real M3 backgrounds, 10.5:1 over black, 4.2:1 over pure white (the only value below 4.5:1, and it is large pixel text on a worst-case background). On the M3 frames at 1:1 both lines are legible (text about 15 px tall); on the bright M2 frame it stays legible against white clothing because of the plate.
- **Placement:** bottom-right with a 3% margin (15 px on M3): at x 307-481, y 425-481 of the 496 x 496 frame. It sits over the collar/shirt, not over the face.
- **Collision check with the swap area (new, CPU only, original M3 cut):** the detector's face box never touches the label in the 17 sampled frames (0% overlap; tightest case frame 122: box bottom y 423 vs label top y 425, a 2 px gap). The swapper's crop is larger than the detector box; my estimate from the swapper template geometry puts the crop's bottom edge near y 414-430, but its outer ~30 px band is zeroed/feathered by the box mask, so the blended area should end around y 385-400, above the label. That is an estimate, not a measurement. The job's label check (tolerance 6.0) fails the job instead of shipping if the swap ever alters the label.
- **Optional adjustments for you to decide (not applied):** a smaller label (`--width-fraction 0.30` gives 150 x 48 px at y about 433, +8 px of clearance) or a larger one (0.40) if you want more presence; wording or colours. Any change means re-baking the template (about 1 s, local), updating the registry hash and rebuilding the worker zip.
- **Approval needed from you:** the label as it is (yes/no, and size choice).

## 2. Readiness audit (verified again in this review)
| Item | Evidence |
|---|---|
| R1 per-job `--temp-path`, classification, MODEL_INVALID | code + 10 real-subprocess stand-in tests (success, no-face, model, exit 2, fail, hang + child kill, same-template jobs never share a temp folder); suite rerun today: 182 tests pass (Windows; Linux earlier: 182, 5 skipped for missing ffmpeg) |
| R2 model preflight | read-only, no network (tested with sockets blocked), real model files passed (9 for the box mask, 3.0 s first check, 0.001 s repeat), wrong manifest reported and nothing touched; runs before every claim, a failure claims no job |
| R3 CPU decode pre-check | real ffmpeg tests: valid JPEG/PNG pass; truncated, animated PNG, wrong type, structure-only file refused |
| R4 face-map pass-through | tested (also missing / escaping map refused) |
| R5 label Option B | baked M3 template sha256 `ff8c3348...` = registry value; label region [307,425,174,56] = registry; preserved-region diff 1.9 vs missing-label diff 54-64 vs tolerance 6.0; metadata by stream copy, lossless, 0.4 s |
| R6 cost record | GPU memory/utilisation peak, output bytes, resolution, frames, runner and finalizer seconds (tested) |
| R7 harness + scripts | `gate2a_run.py` tests A/B/C with fakes; upload/download PowerShell tests 45/45 (identity and gate first, LF hash record, zip extracted on the fake Pod, adult flag only with `-OwnerConfirmedAdult`, 13 files verified); older movie/diag2 PowerShell suites 43/43 and Pod-script suite 63/63 after my shared-fake change |
| R8 clock guard | defaults 900 s (T+15) and 1080 s (T+18) in `clockguard.py`; boundary, cap and refusal tested in the unit tests and in the harness |
| Mutation check | 21 deliberate breakages of the new safety code, all caught |
| Prepared package | `out/gate2a_pkg/worker.zip`, 21 files, sha256 `c322bf41b1bfeccede1d9f2ea1d75d113b01742a7858c3c6d51ee026db048b20`, identical to a fresh rebuild today (so it matches the current code) |
| Files the upload will send exist | worker.zip 41 KB, verify_swap.py 9 KB, config 1 KB, registry 1 KB, labelled template 1.2 MB, 2 manifests, 4 Pod scripts (no CR bytes), `pod_transfer.py`; the photo is excluded until the allowlist is active; total transfer is small (about 1.3 MB plus the photo) |
Minor known item: `gate2a_upload.ps1` does not include the config file in its "local file missing" list, but it reads the config before any ssh call, so a missing config fails with a clear PowerShell error before anything is sent.
Verified only on the real Pod (cannot be done locally): see section 5.

## 3. Old Pod manual privacy checklist (RunPod Console; you do this, I do not access it)
Menu names may differ slightly from my wording; the facts to collect are what matter. Do **not** press Start, Restart, Reset or Terminate while checking.
1. **Pod status.** Open the Pods list, find `outside_magenta_snipe` (id `4s96ts150a4e40`). Write down: listed or not listed; Running / Exited / other. Not listed = terminated or removed; "Exited" = stopped but still existing. Do the same for the other ids in `notes/pod_privacy_check_outside_magenta_snipe_2026-11-30.md` section 4.
2. **Disks on that Pod.** In the Pod's details (or Edit Pod), write down the container disk size and the volume disk size. A volume disk of 0 GB means no persistent volume. RunPod's docs say the container disk is cleared on stop and the volume disk survives a stop and is deleted on terminate.
3. **Network volume.** Check whether a network volume is attached to the Pod (details/storage area) and, separately, whether you own any network volumes (Storage section). A network volume outlives Pods and is not deleted by terminating a Pod.
4. **Charges that reveal persisted storage.** On the Billing page look for storage charges after the stop time (about 07:00 UTC on 2026-11-30). A charge for a stopped Pod means a disk still exists.
5. **What may remain if a disk exists:** two source photos (`selfies/P002_virat.jpg`, `selfies/P003_rohit.jpg`), the swapped videos `M2_P003_rohit.mp4` and `M3_P002_virat.mp4`, the three movie cuts, logs and hash records (file names only), 17 public model files, your SSH public key, and possibly FaceFusion temp frames if a run had left any (both runs succeeded). Nothing there is irreplaceable; you already hold local copies.
6. **Record the result** (status, disk sizes, volume yes/no, charges yes/no, screenshot) and send it to me. I will not state that any data was deleted unless you confirm that you terminated the Pod and the console shows it gone; even then RunPod's docs do not describe how or when data is physically erased.
7. **Your decision:** if a disk or volume exists and you do not need it, terminating removes everything not on a network volume (per the docs). That is your action and your call.

## 4. Exact GPU test plan (nothing is approved yet)
**Scope:** ONE real worker job: template M3 only (label-baked), box mask (no occlusion), photo P002 only. No M2. Tests B (synthetic no-face image made on the Pod) and C (forced timeout) run only if you approve them separately in the approval sentence.
**Preconditions (all yours):**
1. Written adult statement for the person in `selfies/consent/P002_virat.jpg` and your decision to re-activate the allowlist for P002 only (I back up `CLAUDE.md` first, add the entry, and set it back to EXPIRED when the report is delivered). The real upload gate blocks every image until then.
2. One RunPod A40 Pod deployed by you from the private image `ghcr.io/vinayaksahajanand-cell/mytrend-facefusion-runtime:3.9.2-cuda13.2.1` (registry credential, your SSH key in `PUBLIC_KEY`, TCP port 22 exposed, about 30 GB container disk, GitHub reachable, no network volume), and a console screenshot with Pod id, host, port, GPU and price per hour.
3. An approval sentence, for example: "I approve Gate 2A on Pod <id> at <host>:<port> (A40, $<price>/hr): P002 re-activated with my adult statement; test A (M3, label-baked template, box mask) [and tests B and C]; hard cap $0.177 (15 + 3 minutes); no model downloads except the verified fetch; I will press Stop."
**Budget and clock:** A40 at $0.59/hr (to be confirmed by the console price). Hard cap 18 minutes = **$0.177**. T is counted from the Pod start (container start minus 60 s). **T+15 min: the harness refuses to accept any new job. T+18 min: all activity stops and you press Stop** (earlier is fine and cheaper). Estimated use 8-13 minutes (about $0.08-0.13).
**Sequence (estimated times from Pod start):**
| T (min) | Step | Command or action |
|---|---|---|
| 0-2 | you deploy and send details | screenshot + approval sentence |
| 2-3 | read-only check (ssh only): Pod id equals the approved id; uptime; GPU idle; ffmpeg/ffprobe versions (expect 6.1.1); `python3 -c "import sqlite3"`; `/opt/ffenv/bin/python --version`; models folder state; free disk | no files written |
| 3-7 | upload, identity checked first, 13 files, SHA-256 verified, zip extracted | `.\scripts\gate2a_upload.ps1 -ApprovedPodId <id> -PodHost <host> -PodPort <port> -SelfiePath selfies\consent\P002_virat.jpg -OwnerConfirmedAdult -KeyPath $env:USERPROFILE\.ssh\id_ed25519` |
| 7-8 | verified model fetch (about 30 s) | `bash /workspace/lab/fetch_models_sharp.sh /workspace/lab/gate2a/MANIFEST.sha256 /workspace/lab/gate2a/MANIFEST.crc` |
| 8-9 | **test A** (the preflight hashing takes a few seconds, the job about 20-30 s) | `cd /workspace/lab/gate2a && python3 -m worker.gate2a_run --config /workspace/lab/gate2a/gate2a_config.json --test A --deploy-epoch <container start minus 60 s>` |
| 9-10 | optional **test B** (about 10-20 s) | same command with `--test B` |
| 10-11 | optional **test C** (about 15 s) | same command with `--test C --c-timeout 8` |
| 11-13 | download and hash check | `.\scripts\gate2a_download.ps1 -PodHost <host> -PodPort <port> -KeyPath $env:USERPROFILE\.ssh\id_ed25519` (new folders `out\gate2a`, `notes\gate2a_logs`) |
| 13 | you press **Stop**, tell me the time | I never stop, terminate or touch the Pod |
**Expected results**
- **A:** last line `GATE2A_SUCCESS test=A`; job completed on attempt 1; one output in the worker storage; photo, work folder and FaceFusion temp folder gone; models folder unchanged (no download, no deletion); FaceFusion exit 0 with the line `processing to video succeeded in X seconds` (X about 16-20 s, script baseline 16.6 s of 20.8 s total); GPU memory peak about 7.8 GiB; `verify_swap` PASS 138/138; label region verified within tolerance 6.0; the five metadata tags read back; before-label content close to the M3 baseline outside the label.
- **B (if approved):** failed with NO_FACE on attempt 1, no output, photo deleted; the exact FaceFusion text and the time to fail are recorded (a few seconds expected). If the text differs from `no source face detected`, nothing is guessed: it is recorded and the marker is corrected locally afterwards.
- **C (if approved):** failed with TIMEOUT after about 8 s, no FaceFusion process left, `nvidia-smi` shows no compute process, partial output, temp and work folders gone, photo deleted.
**Abort rules:** stop at the first unexpected result and ask; no new job after T+15; hard stop T+18; any model preflight problem aborts before a job; no model is ever fetched by FaceFusion on purpose.
**Recording (written to `report_<test>.json` and the cost log, then analysed locally):** Pod id, GPU, console price, container start, Deploy and Stop times, running time; per job: wall seconds, processing seconds, GPU memory peak, GPU utilisation peak, output bytes, resolution (496 x 496), frames (138), runner seconds, finalizer seconds, label-region numbers, metadata read-back, validation result; model preflight seconds and rehash count; tool versions (ffmpeg, ffprobe, python); cleanup listings (uploads, outputs, work folders, FaceFusion processes, GPU compute apps, default FaceFusion temp folder). Afterwards I compute processing-only cost (`processing seconds / 3600 x rate`), worker-time cost, allocated Pod cost (`minutes / 60 x rate`, labelled estimate until you give the console bill), cost per successful job both ways, success and failure counts, and the "GPU WORK COMPLETED - COST REMINDER" block.
**Rollback and cleanup:** the test changes no Pod state worth undoing; the worker deletes the photo and work folders itself and the harness lists what is left; you stop the Pod; locally `CLAUDE.md` goes back to EXPIRED (backup first), no existing file or baseline is modified, nothing is committed. If the test fails: stop, keep the logs, fix locally, and ask before any new Pod session.

## 5. Unverified until the real Pod test
1. FaceFusion accepts `--temp-path` with the otherwise unchanged command and reproduces the baseline outside the label; 2. the exact no-source-face text and time to fail; 3. damaged-photo and EXIF behaviour inside FaceFusion; 4. the required-model list (a superset guess) is complete; 5. ffmpeg/ffprobe 6.1.1 on the Pod (stream copy with `use_metadata_tags`, tag read-back, label crop); 6. the label region staying within tolerance after a real pass over the baked template (see section 1 about the crop estimate); 7. `sqlite3` in the Pod's `python3` and extraction by `python3 -m zipfile`; 8. kill behaviour on the real FaceFusion and its children; 9. FaceFusion's per-run URL pings (latency); 10. GPU time, memory and cost through the worker versus the script session.

## 6. Every remaining blocker
1. **Your decision on the label** (as is, or size/wording/colour changes).
2. **Your written adult statement and allowlist re-activation for P002 only** (not given; the allowlist is EXPIRED).
3. **Your approval of Pod creation, the cap ($0.177 = 15 + 3 minutes) and the tests** (A required; B and C optional).
4. **The Pod itself** (deployed by you with the private image, SSH key, port 22, A40) and its details and price screenshot.
5. **Your manual privacy check of the old Pods** (section 3) and decision on terminating; no claim of deletion until you confirm.
6. Still owed from earlier: stop times or billed amounts of earlier Pods; blind ratings for Sessions 5 and 6 and the three-source sheet.
7. Not part of Gate 2A, still unbuilt: Serverless adapter, R2 storage, Postgres jobs table, API/auth, payments, frontend, licensed or original template footage, output retention policy, the 80% quality gate for launch, the deferred identity-dominance work.
