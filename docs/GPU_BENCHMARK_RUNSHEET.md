# GPU performance validation: RUN SHEET (every command, in order)

Status 2026-12-02: **PREPARED AND FAKE-TESTED ONLY. NOTHING HAS BEEN RUN ON A POD.** Plan, estimate and decision rules: `docs/GPU_BENCHMARK_PLAN.md`. Nothing below may be executed until the owner gives the separate approval for paid GPU activity (Pod, cap, photo). Replace the `<...>` values. Never paste keys or tokens into chat.

## 0. What is ready (all local, free)

| Piece | File |
|---|---|
| New worker package (28 files, includes Pixel Boost 512 and the fast checker) | `out\perf_pkg\worker.zip`, SHA-256 `3f5539ccfa747c3462d743b100b4d72ee7f745eec2b986e74576cb791997618f` (the upload script refuses any package that differs from a fresh build of `worker/*.py`, and anything under `gate2a_pkg`) |
| Label-baked 1080p template for the worker jobs | `templates\perf\male02_1080_labelled.mp4`, 300 frames, 1080x1920, SHA-256 `46e58208...016e`, label region `[670, 1768, 378, 120]` (made with `worker\prep_template.py`) |
| Registry for it (worker format) | `out\perf_pkg\templates_perf.json` (from `scripts\perf_make_registry.py`; loads with the worker's own `TemplateRegistry`) |
| Upload / download (PC) | `scripts\perf_upload.ps1`, `scripts\perf_download.ps1` |
| On the Pod | `scripts\pod_experiments\run_perf.sh` (one render), `perf_batch.sh` (the matrix with guards), `perf_verify.sh` (output checks, checker timing, PSNR), `scripts\perf_worker_jobs.py` (real worker jobs) |
| Analysis (PC) | `scripts\perf_report.py` |
| Tests | `scripts\tests\test_perf_pod.sh` (62 checks), `test_perf_py.py` (11), `test_perf_ps.ps1` (26) |

## 1. Before the Pod (PC, free, I can do these)

1. Your approval message with: the Pod/GPU/rate/cap, the photo, and the sentence for the Pod (see `docs/POD_DEPLOY_CHECKLIST.md`).
2. The `CLAUDE.md` allowlist is **EXPIRED**: you name ONE photo (an adult who agreed) in writing and I add its exact SHA-256 entry with status ACTIVE. Without that, `perf_upload.ps1` stops at the consent check before any network call (verified).
3. Nothing else to prepare: the upload script itself checks that the worker package equals a fresh build of the current `worker/*.py`, that the registry matches the baked template, and that the manifests match the Session 6 record.

## 2. You: deploy the Pod (console), per `docs/POD_DEPLOY_CHECKLIST.md`

A40 x1, image `ghcr.io/vinayaksahajanand-cell/mytrend-facefusion-runtime:3.9.2-cuda13.2.1` (digest `sha256:5594bebd...a900`), `PUBLIC_KEY` set, 30 GB disk, TCP 22, no network volume. **Write down the clock time of Deploy and the hourly price shown.** Send me: the SSH line "SSH over exposed TCP", the Pod ID and "Approved Pod ID: <id>. Approved: A40 at $<rate>/hr, cap 40 minutes and $0.40, for the GPU performance validation."

## 3. Upload (PC, PowerShell, repo root) about 5 min

```
.\scripts\perf_upload.ps1 -ApprovedPodId <id> -PodHost <ip> -PodPort <port> -SelfiePath selfies\consent\<P###_label.jpg> -OwnerConfirmedAdult -Transfer pipe [-KeyPath <key>]
```
Dry run first (sends nothing): add `-DryRun`. Expected end: `UPLOAD VERIFIED (19 files).` and `worker package extracted on the Pod: 29 files`.

## 4. On the Pod (ssh in; every block is one paste)

Set the clock once (DEPLOY_EPOCH = container start minus 60 s, the project convention) and the Pod variables:
```
export DE=$(( $(date +%s) - $(ps -o etimes= -p 1 | tr -d ' ') - 60 ))
export POD=<id> SRC=<P###_label.jpg> RATE=<price per hour from the console, for example 0.59>
```
**4.1 read-only check (about 20 s):** `bash /workspace/lab/verify_pod.sh`  (GPU is an A40, FaceFusion and the venv exist, templates and the photo are listed).

**4.2 models: 13 files, about 1.7 GiB from the public FaceFusion GitHub release URLs (an external download: part of the approval), about 3 to 5 min:**
```
bash /workspace/lab/fetch_models_sharp.sh /workspace/lab/perf/MANIFEST.sha256 /workspace/lab/perf/MANIFEST.crc
```
Expected last line: `FETCH_MODELS_OK 13 files verified into ...`. Anything else: stop and tell me.

**4.3 the render matrix, detached (about 7 to 8 min):**
```
EXPECTED_POD_ID=$POD SELFIE=$SRC RATE=$RATE RUNS="W A1 B1 C1 A2 B2 C2 D1 E1" DEPLOY_EPOCH=$DE \
nohup bash /workspace/lab/perf_batch.sh >> /workspace/lab/logs_perf_batch.txt 2>&1 < /dev/null &
```
Watch: `tail -5 /workspace/lab/logs_perf_batch.txt` (a `[cost]` line before every run) and `cat /workspace/lab/logs_perf/batch_status.txt`. The run order is interleaved on purpose (W warm-up, then A B C, again A B C, then the 720p pair) so drift on the host does not favour one setting. Finished when the last line is `PERF_BATCH_SUCCESS runs_succeeded=9 of 9`; `PERF_BATCH_ABORTED ...` names the reason (time guard T+32, hard stop T+40, cost guard $0.40, a failed or hung render, a changed input, a model problem): tell me, do not retry blindly. **Optional, only if the clock shows less than 20 minutes elapsed:** a second batch `RUNS="O1 O2"` (occlusion mask, 8 vs 16 threads, about 2 min each); the batch refuses to start it if the guards say no.

**4.4 two real worker jobs (about 2 min), AFTER the batch has finished (never at the same time: the GPU would be shared):**
```
cd /workspace/lab/perf && python3 /workspace/lab/perf_worker_jobs.py --config /workspace/lab/perf/perf_config.json --jobs 2 --deploy-epoch $DE --pkg-dir /workspace/lab/perf/pkg
```
Expected: `job 1: completed in ... s, stages {...}` twice and `PERF_JOBS_SUCCESS jobs=2`. The report with `stage_seconds` per job (template_verify, photo_download, photo_validate, render, facefusion_processing, render_overhead, output_check, finalize, output_upload) is `/workspace/lab/perf/jobs/logs/perf_jobs_report.json`.

**4.5 verification and timing, CPU only (about 3 min):**
```
EXPECTED_POD_ID=$POD RATE=$RATE DEPLOY_EPOCH=$DE bash /workspace/lab/perf_verify.sh
```
Expected last line `PERF_VERIFY_SUCCESS outputs_checked=9`. It checks every output exactly like the worker does (`--fast --expect-frames 300`), times the checker default vs `--fast` three times each on THIS Pod's CPU, and compares frames (PSNR) for 16 vs 8 threads and Pixel Boost on vs off.

## 5. Download (PC) about 2 min, then STOP THE POD

```
.\scripts\perf_download.ps1 -PodHost <ip> -PodPort <port> -Transfer pipe [-KeyPath <key>]
```
Expected: `DOWNLOAD VERIFIED.` Outputs go to `out\perf`, logs to `notes\perf_logs` (both new folders; the script refuses to overwrite). **Then press Stop in the RunPod console immediately** (the API key still returns 401, so I cannot stop it), note the stop time, and send me the billed amount from the billing page when it appears.

## 6. Report (PC, free)

```
py -3.12 -I scripts\perf_report.py --logs notes\perf_logs --billed <amount from the billing page> --rate <rate> --out notes\perf_report.md
```
It prints MEASURED and ESTIMATED values apart, evaluates the three pre-agreed decision rules (Pixel Boost stays / 16 threads candidate / fast checker confirmed), compares with the earlier baselines and keeps the estimated cost apart from the confirmed billed amount. I then update `docs/PERF_PROGRESS.md`, `docs/STATUS.md` and the runbook with the real numbers.

## 7. Time and cost budget (A40 at $0.59/h; clock counted from Deploy)

| T+ (min) | Step | Cost at the end of the step |
|---|---|---|
| 0 to 3 | deploy, SSH ready | $0.03 |
| 3 to 9 | upload and verify (step 3) | $0.09 |
| 9 to 14 | read-only check + 13 models (4.1, 4.2) | $0.14 |
| 14 to 21 | render matrix (4.3) | $0.21 |
| 21 to 24 | worker jobs (4.4) | $0.24 |
| 24 to 27 | verification and timing (4.5) | $0.27 |
| 27 to 30 | download, Stop (5) | **about $0.30** |
| guards | no new render after T+32 (1920 s); hard stop T+40 (2400 s); cost guard $0.40; per-render timeout 240 s (first 300 s) | cap $0.40 |

All cost lines the scripts print are ESTIMATES (elapsed seconds / 3600 x the rate you give). The bill is read from RunPod's billing page after the Stop.

## 8. If something goes wrong

* A script prints `*_ABORTED reason="..."`: stop, send me the line and `tail -30 /workspace/lab/logs_perf_batch.txt`. Nothing retries by itself.
* The Pod is unreachable or a transfer stalls: the pipe transfer resumes and retries; if it still fails, Stop the Pod first, then tell me.
* You are unsure whether a run is still going: `ps aux | grep -E "facefusion|perf_" | grep -v grep` and `nvidia-smi`. Never start a second batch (a lock refuses it) and never leave the Pod running while we discuss.
* The scripts never install, download (except the model fetch in 4.2), or delete anything on the Pod outside their own folders; they never touch Pod settings.
