# Exact run configuration, movie-template technical test (2026-11-30). PREPARED ONLY: nothing uploaded, no Pod contacted, nothing rendered.

## Allowlist (CLAUDE.md, backup `notes/backup_before_claude_movie_1152.md`)
Status ACTIVE for exactly two images, separate batches only: P002 `img_Virat_Kohli.jpg` (copy `selfies/consent/P002_virat.jpg`, sha 00798ba8...) and P003 `img_rohit.jpg` (copy `selfies/consent/P003_rohit.jpg`, sha 0abde6a4...). Copies are byte-identical. Checked with the real preflight: each passes alone; both together are BLOCKED; `Narendra_Modi.jpg`, `rahul gandhi.jpg`, `amit_shah.jpg` are BLOCKED. `authorized_selfies.json` untouched.

## Batches
| Batch | Source image | Run | Cut | Output on the Pod |
|---|---|---|---|---|
| 1 | `selfies/consent/P003_rohit.jpg` | M2 Nana Patekar (occlusion mask ON) | `M2_nana_seg0.0-5.4.mp4` (135 frames, 720x1280) | `out_movie/M2_P003_rohit.mp4` |
| 2 | `selfies/consent/P002_virat.jpg` | M3 Iron Man (occlusion mask OFF) | `M3_ironman_seg0.6-5.2_sq496.mp4` (138 frames, 496x496) | `out_movie/M3_P002_virat.mp4` |
M1 Dangal is skipped.

## Commands (to be used only after the owner sends Pod details and an approval sentence)
1. Read-only check of the Pod (`pod_check.sh`).
2. Upload, batch 1: `.\scripts\movie_upload.ps1 -ApprovedPodId <id> -PodHost <host> -PodPort <port> -SelfiePath selfies\consent\P003_rohit.jpg -KeyPath $env:USERPROFILE\.ssh\id_ed25519` (default `-Transfer pipe`; allow several minutes). It also sends the three cuts, manifests, scripts and an LF hash record; M1 is sent but not rendered.
3. Models on the Pod (xseg_1 and the rest): `bash /workspace/lab/fetch_models_sharp.sh /workspace/lab/movie/MANIFEST.sha256 /workspace/lab/movie/MANIFEST.crc`, then the independent sha256/CRC check (separate approval each).
4. Batch 1: `EXPECTED_POD_ID=<id> SELFIE=P003_rohit.jpg RUNS="M2" DEPLOY_EPOCH=<container start - 60> nohup bash /workspace/lab/movie_batch.sh >> /workspace/lab/logs_movie_batch.txt 2>&1 < /dev/null &` (wait for `MOVIE_BATCH_SUCCESS runs_succeeded=1 of 1`).
5. Batch 2 needs its own hash record, so re-run the upload with `-SelfiePath selfies\consent\P002_virat.jpg` (this overwrites `movie/expected_sha256.txt` with P002 plus the cuts; outputs of batch 1 are kept), then `... SELFIE=P002_virat.jpg RUNS="M3" ... movie_batch.sh` with the SAME `DEPLOY_EPOCH`.
   Caveat (also: batch 2 does not need xseg_1, only the other verified models): `batch_status.txt` and `metrics_*.csv` from batch 1 are overwritten or merged by batch 2; download after EACH batch (or accept the merged files) so no result is lost.
6. Download: `.\scripts\movie_download.ps1 -PodHost <host> -PodPort <port> -KeyPath ...` (refuses a folder that already holds finished files, so download once at the end, or into a differently named folder per batch).
7. Local analysis: `verify_swap.py` (no face map) and `diag_sheet.py`; session report; cost-reminder block; set `SRCIMG_STATUS=EXPIRED`.

## Time and cost (owner decision (b), 2026-11-30)
One Pod for both batches: 25 minutes of work window plus 3 minutes of buffer. Guards in `movie_batch.sh`: no new run starts after T+25 min (1500 s), hard stop at T+28 min (1680 s), both counted from the Pod start (`DEPLOY_EPOCH` = container start minus 60 s, the SAME value for both batches). Per-run timeouts: 300 s for the first run of a batch, 240 s after, always capped to the time left before the hard stop.
Cost: 28 min x $0.59/hr = **$0.2753** maximum, within the $0.28 limit (the rate is the owner's figure; the console price must be confirmed at Pod details). Expected actual cost is lower: the renders take about a minute each.

## Mask settings per run (owner decision 2026-11-30)
- M2 Nana Patekar (batch 1, P003): occlusion mask ON: `--face-mask-types box occlusion --face-occluder-model xseg_1` (xseg_1 must be on the Pod).
- M3 Iron Man (batch 2, P002): occlusion mask OFF initially: `--face-mask-types box` only, no occluder flag (xseg_1 not needed for this run).
- Everything else unchanged for both: swapper only `hyperswap_1a_256`, `--face-selector-order large-small`, libx264 quality 90, cuda.

## Tests (local, fake Pod, no network)
`test_movie_pod.sh` 63/63; 8 deliberate breakages (guards at 900/1080/1800 instead of 1500/1680, M2 or M3 mask flipped, xseg requirement dropped or widened) were each caught. `test_movie_ps.ps1` 43/43 (upload and download scripts unchanged since).

## Still needed from the owner
Pod ID, host, port, GPU, hourly price and start time from the console; an approval sentence naming the Pod and the two batches (M2 with P003, then M3 with P002).
