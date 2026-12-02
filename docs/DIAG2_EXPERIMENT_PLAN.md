# Diagnosis experiment 2: enhancer and speed (prepared 2026-11-28, NOT RUN)

Why: round 2 of the diagnosis (`notes/diagnosis_round2_2026-11-28/`, `notes/diag_logs/SESSION_REPORT_diag.md`) found (a) the enhancer makes the face uniformly crisp while the template head is soft or motion-blurred (frame 44), (b) the occlusion mask costs 2.6x processing time while the GPU is LESS busy (mean 17.8 % vs 45.3 %), and (c) fragments at hand entry (frames 72-73, 223) that may include enhancer-sharpened line artifacts. This experiment tests (a) and (b) and attributes (c), one change per run, all built on X1 (Config B + occlusion mask).

## Runs (full `templates/male02_1080.mp4`, one source image, one Pod session)
| Run | Change from X1 | Question |
|---|---|---|
| Y0 | none (it IS X1) | same-session control. MANDATORY if the source image is not P003 (the existing X1 used P003); optional with P003 |
| Y1 | `--face-enhancer-blend 40` (was 80) | does less enhancement reduce the crisp-face-on-blurred-head mismatch? |
| Y2 | `--processors face_swapper` only (no enhancer flags) | what does the enhancer cause: texture, the rim line, time? |
| Y3 | `--execution-thread-count 16` | speed only; the output should match Y0/X1 (also validates a reused X1 control) |
Every run keeps `--face-mask-types box occlusion --face-occluder-model xseg_1`. Y0's command is tested to be identical to the command logged on the Pod for X1 (apart from the paths).

## Limits
Cap **$0.20** and **T+18 min** from Deploy (same as last time unless the owner changes it); no new run after T+14 min (840 s); hard stop 1080 s; abort on the first failed run. Estimate (est.): Y0 about 125 s, Y1 about 125 s, Y2 about 60-80 s, Y3 at most 125 s, plus about 7 s per render and 15 s cold start; renders end about T+12 with four runs (about T+10 with three); session about 12-14 min; about $0.12 to $0.14 at an assumed $0.59/hr (read the real price from the console). The owner starts and stops the Pod; Claude never stops or deletes it.

## Success criteria (decided before the run)
1. Y1: at frame 44 and the other soft-template frames the output face is closer to the template's softness than Y0, identity still recognisable, hand-entry fragments not worse.
2. Y2: shows how much of the over-sharp look and of the rim line at frames 72-73 comes from the enhancer; processing time compared with Y0 (does dropping the enhancer remove part of the 2.6x?).
3. Y3: processing time at most 0.8 x Y0 (that is, a real speed-up) AND output close to Y0 (ffmpeg PSNR against Y0 of 50 dB or more, or identical frames). If the output changes visibly, the flag is not safe and that is the finding.
4. Unswapped frames over all 300 (checker without a face map): not worse than Y0 for any run.

## Exact commands (nothing has been run; each Pod step needs the owner's approval)
0. The owner names the source image and confirms in writing that the person is an adult; Claude then adds ONE allowlist entry for it in CLAUDE.md (hash, status ACTIVE) and makes the byte-identical `selfies/consent/P###_<label>.jpg` copy if needed. Nothing is done before that approval.
1. The owner deploys the Pod and sends: Pod ID, host, port, uptime, GPU and price, and the approval sentence.
2. Upload: `.\scripts\diag2_upload.ps1 -ApprovedPodId <id> -PodHost <host> -PodPort <port> -SelfiePath selfies\consent\<P###_label.jpg> -KeyPath $env:USERPROFILE\.ssh\id_ed25519 -Transfer pipe`
   `-Transfer pipe` (recommended after the scp stall of 2026-11-28) sends every file through `scripts\pod_transfer.py` over the ssh command channel: it resumes after a dropped connection, kills a transfer with no progress for `-StallSeconds` (default 30), tries each file at most `-Retries` times (default 4) and checks each file by SHA-256 before it gets its final name. `-Transfer scp` (the default) is the old behaviour. The image gate runs in both modes. If a transfer still fails after the retries, stop and tell the owner to press Stop: do not loop.
3. Model fetch, then Claude's own check: `bash /workspace/lab/fetch_models_sharp.sh /workspace/lab/diag2/MANIFEST.sha256 /workspace/lab/diag2/MANIFEST.crc`
4. Batch (one line, detached; `RUNS` is mandatory; conservative `DEPLOY_EPOCH` = container start minus 60 s; add Y0 for a new image):
   `EXPECTED_POD_ID=<id> SELFIE=<P###_label.jpg> SEG=male02_1080.mp4 RUNS="Y0 Y1 Y2 Y3" DEPLOY_EPOCH=<unix seconds> nohup bash /workspace/lab/diag2_batch.sh >> /workspace/lab/logs_diag2_batch.txt 2>&1 < /dev/null &`
   Final status: `DIAG2_BATCH_SUCCESS runs_succeeded=N of N`.
5. Download: `.\scripts\diag2_download.ps1 -PodHost <host> -PodPort <port> -KeyPath <key> -Transfer pipe` (new folders `out\diag2`, `notes\diag2_logs`). The last download dropped once and took 4 min 40 s for 140 MB. With `-Transfer pipe` a dropped connection RESUMES from the bytes already received (unfinished files are `*.part`, which the "folder must be empty" check ignores, so simply run the same command again). Tell the owner to stop the Pod as soon as the files are verified.
6. Analysis (CPU only): `verify_swap.py` without a face map per run (gap count) and with it (regression); `diag_sheet.py` for frames 44, 72-73 and 221-224 with rows template / Y0 / Y1 / Y2 / Y3; the speed check `ffmpeg -i out\diag2\Y3_*.mp4 -i out\diag2\Y0_*.mp4 -lavfi psnr -f null -`; timing from `notes\diag2_logs\metrics_ALL.csv`.
7. Cost reminder block; the owner presses Stop and reports the stop time.

## Does NOT test
Other occluder or landmarker models (xseg_2/3, hrffa, peppa_wutz: each needs a model download and its own approval), code-level fixes (soft matte for blurred hands, gap interpolation, blur matching, relighting), identity or expression leakage across sources, or any commercial or public use. Private test material only.

Scripts: `run_diag2.sh`, `diag2_batch.sh`, `diag2_upload.ps1`, `diag2_download.ps1` and the transfer fallback `scripts/pod_transfer.py` (new files; the first experiment's scripts are unchanged). Tests: `scripts/tests/test_diag2_pod.sh` (56 tests, 16 deliberate breaks all caught), `scripts/tests/test_diag2_ps.ps1` (43 tests, including the pipe mode; the deliberate breaks of the new switches are all caught) and `py -3.12 -I scripts/pod_transfer.py selftest` (29 tests against `scripts/tests/fake_ssh.py` with injected resets, stalls and corruption; 12 deliberate breaks all caught). The pipe mode has never run against a real Pod: its first real use is the first real test of the ssh-command-channel transfer on that host.
