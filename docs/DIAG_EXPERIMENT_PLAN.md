# Distortion-diagnosis experiment (prepared 2026-11-28, NOT RUN)

Why: the frame-by-frame diagnosis (`notes/diagnosis_2026-11-28/`) ranked two defects first: (1) the swapped face is painted over hands that cross the face (Config B uses the box mask only), and (2) the swap switches on and off when the detector loses the face (3.8 % to 10.7 % of frames in the templates). Session 6's occlusion mask (E1) fixed the first on an 80-frame segment. This experiment checks both on the FULL 10 s clip.

## What runs (one source, one template, one Pod session, 3 renders)
| Run | Settings | Question |
|---|---|---|
| X0 | Config B: `--processors face_swapper face_enhancer --face-swapper-model hyperswap_1a_256 --face-enhancer-model gfpgan_1.4 --face-enhancer-blend 80 --face-selector-mode one --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90` | control: does the old behaviour repeat on the full clip? |
| X1 | X0 + `--face-mask-types box occlusion --face-occluder-model xseg_1` | is the face-on-hand patch gone for the whole clip? |
| X2 | X1 + `--face-detector-score 0.3` | are gaps closed, and are faces wrongly swapped onto hands? |

- Template: `templates/male02_1080.mp4` (300 frames, 1080x1920; face 153 to 829 px; 22 frames without a detectable face; hand-over-face at frames 165-229, head bowed at the end).
- Source: `selfies/consent/P003_rohit.jpg` (byte copy of `selfies/img_rohit.jpg`, owner's choice; allowlisted in CLAUDE.md for P003 ONLY, re-activated 2026-11-28).
- Nothing else changes: same models (the 17-entry verified manifest), same Pod type, same session. Runs never download a model: FaceFusion is refused if one is missing.

## Limits (owner decision 2026-11-28)
Cap **$0.20** and **T+18 min** from Deploy. No new run after T+14 min (840 s); hard stop at T+18 min (1080 s). Abort on the first failed run. Estimate (est.): X0 about 55 s (cold +15 s), X1 and X2 about 100 s each; renders end about T+11 to T+12; session about 12 min, about $0.12 at an assumed $0.59/hr. The owner starts and stops the Pod; Claude never stops or deletes it.

## Success criteria (decided before the run)
1. X1 and X2: no face patch on any hand in the template's hand-over-face frames (contact sheets, frames 185-190 and 223-228 at least).
2. Unswapped frames, counted over ALL 300 frames (checker WITHOUT `--face-map`, because the face-map mode deliberately excludes the 22 frames the template detector cannot see, which are exactly the frames X2 is meant to close): X2 fewer than X1 and X0 (expected baseline: the 22 frames 74-76, 78-79, 187, 226-227, 286-299 of Session 5); no new swap on a hand, background or second face (sheets). The face-map mode is run too, as a regression check (it must stay at 0 unswapped face frames).
3. No new halo or seam along the hand edges from the occluder mask.
4. Processing time of X1/X2 at most 2.2 x X0.
Edge-energy numbers are context only; the decision is by looking at frames.

## Exact commands (nothing has been run; each Pod step needs the owner's approval)
1. The owner deploys the Pod and sends: Pod ID, host, port, Deploy time or uptime, GPU and price, and the approval sentence.
2. Upload (PowerShell, repo root):
   `.\scripts\diag_upload.ps1 -ApprovedPodId <id> -PodHost <host> -PodPort <port> -SelfiePath selfies\consent\P003_rohit.jpg -KeyPath $env:USERPROFILE\.ssh\id_ed25519`
3. Model fetch (on the Pod), then Claude's own check (`sha256sum -c` and the CRC loop against `/workspace/lab/diag/MANIFEST.*`):
   `bash /workspace/lab/fetch_models_sharp.sh /workspace/lab/diag/MANIFEST.sha256 /workspace/lab/diag/MANIFEST.crc`
4. Batch (on the Pod, detached, one line; `RUNS` is mandatory; use a conservative `DEPLOY_EPOCH` = container start minus 60 s):
   `EXPECTED_POD_ID=<id> SELFIE=P003_rohit.jpg SEG=male02_1080.mp4 RUNS="X0 X1 X2" DEPLOY_EPOCH=<unix seconds> nohup bash /workspace/lab/diag_batch.sh >> /workspace/lab/logs_diag_batch.txt 2>&1 < /dev/null &`
   Final status line: `DIAG_BATCH_SUCCESS runs_succeeded=3 of 3`.
5. Download: `.\scripts\diag_download.ps1 -PodHost <host> -PodPort <port> -KeyPath <key>` (new folders `out\diag` and `notes\diag_logs`).
6. Analysis (CPU only):
   - per run, gap count over all frames (no face map): `py -3.12 -I scripts\verify_swap.py templates\male02_1080.mp4 out\diag\X0_P003_rohit_male02_1080.mp4 --csv notes\diag_logs\verify_all_X0.csv --label X0` (and X1, X2)
   - per run, regression check with the face map: `py -3.12 -I scripts\verify_swap.py templates\male02_1080.mp4 out\diag\X0_P003_rohit_male02_1080.mp4 --face-map notes\face_maps\male02_1080.json --csv notes\diag_logs\verify_map_X0.csv --label X0` (and X1, X2)
   - sheets, rows template / X0 / X1 / X2: `py -3.12 -I scripts\diag_sheet.py notes\diag_logs\sheet_hand_223.png notes\face_maps\male02_1080.json 223,224,225,226,227,228 240 1.5 TEMPLATE=templates\male02_1080.mp4 X0=out\diag\X0_P003_rohit_male02_1080.mp4 X1=out\diag\X1_P003_rohit_male02_1080.mp4 X2=out\diag\X2_P003_rohit_male02_1080.mp4` (also frames 185-190, 74-79, and 284-299 for the head-bowed end)
7. Cost reminder block; the owner presses Stop.

## Lessons from the last session already built in
RUNS mandatory; hash record written with LF endings (a CR broke the Pod-side match), and both Pod scripts now refuse a CR record with a clear message; bounded waits only (the last session lost minutes to a hung status poll); the real stop time is to be written down by the owner.

## Does NOT test
Identity likeness and expression leakage (needs several sources), the enhancer's texture look, template authoring, a head or hair swapper, `expression_restorer` (needs a model download and its own approval), or any commercial or public use. Private test material only; outputs stay in git-ignored folders.

Tests: `scripts/tests/test_diag_pod.sh` (52 tests, 15 deliberate breaks all caught) and `scripts/tests/test_diag_ps.ps1` (28 tests, mutation-tested).
