# Session 6 runbook: E1 + E3 only (prepared 2026-11-27, nothing run on a GPU)

> **Updated 2026-11-28:** Pod ID changed from `kcf35yr14r9r48` to `ps5kgq72hxzyo1`, the replacement Pod approved on 2026-11-27 and used for the Session 6 run. This runbook was written before that run; the run itself is recorded in `notes/session6_report.md`. Before any new Pod session use `docs/POD_DEPLOY_CHECKLIST.md`.

Rules that apply the whole time (from CLAUDE.md and the user's approval): the user starts and stops the Pod in the RunPod Console; Claude never starts, stops, terminates or modifies it and does not use the RunPod API (HTTP 401). Max 30 min and $0.30; the user confirmed the rate at **$0.59/hr**, so 30 min = $0.295. Only Pod `ps5kgq72hxzyo1`. Only the 8 renders in `docs/SESSION6_PREFLIGHT.md`. Never expose keys. Never delete anything on the Pod.
While the Pod is stopped, all CPU work (docs, scripts, analysis) can continue. Start the Pod only when step 1 is ready.

## 1. User: before starting the Pod (RunPod Console)
1. Open Pod `ps5kgq72hxzyo1` and glance at the **hourly price**: you confirmed **$0.59/hr**. **If the console shows anything above $0.60, do not start: tell me and I will ask for a new approval.**
2. Start the Pod (billing starts now). Write down the clock time you clicked Start.
3. Copy "Connect > SSH over exposed TCP": host and port. Send them to me. Mention the key file path if one is needed.
Planned clock: T0 = Start. Limit T0 + 30 min.

## 2. Claude: upload and verify (about 2 min)
```powershell
.\scripts\session6_upload.ps1 -PodHost <HOST> -PodPort <PORT> [-KeyPath C:\path\to\key]
```
Uploads 2 segments, 4 selfies, 5 scripts; compares SHA-256 against the local files; deletes nothing. (`-DryRun` shows the steps without connecting.)
**Pod identity is checked FIRST**, before any folder is created or any file is sent: the script asks the Pod for its own id and stops with nothing uploaded if the id is not exactly `ps5kgq72hxzyo1`, cannot be read, or the check fails. There is no override in this script.

## 3. Claude: Pod identity and pre-flight (read-only)
```powershell
ssh -p <PORT> [-i <KEY>] root@<HOST> "bash /workspace/lab/pod_identity.sh; bash /workspace/lab/verify_pod.sh"
```
- `pod_identity.sh` prints only the Pod id (read from the container's main process), the container start time and the GPU name. It never prints other environment variables.
- The id must equal `ps5kgq72hxzyo1` and the GPU must be an A40. If the id is unreadable, `session6_upload.ps1` has already stopped before any transfer (it has no override): I tell you and wait for your decision. The batch keeps its own `ALLOW_UNVERIFIED_POD_ID=1` override, to be used only after you have confirmed the id in the console. If it is a different id: stop, nothing is run.
- If `/workspace/facefusion` or `/workspace/ffenv` is missing (empty Pod): **stop here, report section 7, ask for approval.** Do not run anything else.

## 4. Claude: run the batch (about 5-8 min when FaceFusion is present)
```powershell
ssh -p <PORT> [-i <KEY>] root@<HOST> "nohup bash /workspace/lab/session6_batch.sh >> /workspace/lab/logs6_batch.txt 2>&1 &"
ssh -p <PORT> [-i <KEY>] root@<HOST> "tail -n 20 /workspace/lab/logs6_batch.txt"
```
Wait for the final line: `SESSION6_BATCH_SUCCESS renders_succeeded=8 of 8` (the ONLY success signal) or `SESSION6_BATCH_ABORTED renders_succeeded=N of 8 reason="..."` (any failure, timeout, time-guard stop, lock conflict or identity problem; the same line is saved in `/workspace/lab/logs6/batch_status.txt`). Anything else is not success. The launch command appends (`>>`) so a second launch cannot truncate the first log. The batch takes a lock so only one batch runs at a time, re-checks the Pod id, runs each render under a timeout (420 s for render 1, 240 s for renders 2-8), aborts on the first failed or timed-out render (a timed-out render's partial file is renamed `*.TIMEOUT.*.partial`, never deleted), stops starting renders after 15 minutes, installs nothing and downloads nothing itself (FaceFusion fetches its helper models by itself on an empty Pod; see the manifest in the ledger). It saves `models_before/after.txt` (with SHA-256 of every model file), `models_downloaded_this_session.txt`, per-render logs, GPU memory samples, metrics and `outputs_sha256.txt`, and warns if a non-approved model (ghost, LivePortrait, xseg_2/3, hyperswap_1b/1c, inswapper) is present on the disk; it never deletes it.
Checkpoints: T0+15 min: if renders are not finished, tell the user and decide; T0+25 min: stop and report whatever exists; T0+30 min: hard limit, tell the user to stop the Pod. Over 30 min or over $0.30 needs a new approval.

## 5. Claude: download, verify, back up (about 3 min)
```powershell
.\scripts\session6_download.ps1 -PodHost <HOST> -PodPort <PORT> [-KeyPath ...]   # new folders out\session6 and notes\session6_logs; SHA-256 vs the Pod's own list
py -3.12 -I scripts\session6_verify.py                                           # structure + checker v2 + hashes; writes results_session6_verify.csv
.\scripts\session6_backup.ps1                                                    # second copy in out\session6_backup, hash-checked
```
"Files safely saved locally = Yes" only if the download verification, `session6_verify.py` (ALL 8 VERIFIED) and the backup all pass. If anything fails, the Pod stays running until fixed or until the user decides.

## 6. Claude: tell the user the GPU work is complete
Message: "GPU work complete, files saved and verified. You can stop the Pod now in the RunPod Console: choose **Stop** (ends GPU billing; storage may still cost a little), NOT **Terminate** (deletes the Pod and possibly its storage). A dedicated Pod keeps charging while running, even when idle." Then the user stops it and gives me the stop time (and, if possible, a console screenshot of the billing or the uptime).
Final numbers and the report (CPU, Pod can already be stopped):
```powershell
py -3.12 -I scripts\session6_compare.py      # timing, proxies, review sheets, blind A/B sheets + key (writes results_session6_compare.csv)
py -3.12 -I scripts\session6_cost.py --rate 0.59 --pod-start "<console start>" --pod-stop "<console stop>" --saved yes --pod-status Stopped
```
`session6_cost.py` writes `results_session6.csv` and prints the "GPU WORK COMPLETED - COST REMINDER" block. It separates processing-only cost, `(processing s / 3600) x rate`, from the allocated cost `(Pod running min / 60) x rate`, and flags over-budget, over-time and a rate above $0.60. Missing inputs are printed as PENDING, never invented. The container start time in `logs6/pod_identity.txt` is only a proxy for the billing start; the console times win.

## 7. If the Pod is empty: what `scripts/pod_setup.sh` does (inspected, NOT run)
Nothing is executed without the user's yes. The script is `set -euo pipefail`, re-runnable, contains no secrets and no delete commands.
| Step | Effect |
|---|---|
| `git clone --depth 1 --branch 3.9.2 https://github.com/facefusion/facefusion` into `/workspace/facefusion` (only if absent) | downloads the source (a few MB) from GitHub; pinned to the tested tag (commit decc6c9d8f8e014878624452c6e8fe208726b4ec) |
| `python3 -m venv /workspace/ffenv` (only if absent) | creates a virtual environment under /workspace. Fallback only if venv creation fails: `apt-get update` and `apt-get install python3.12-venv`, which changes system packages |
| `pip install --upgrade pip` | inside the venv only |
| `python install.py cuda@13 --skip-conda` | removes any onnxruntime packages in the venv, then `pip install` of the 3.9.2 requirements from the default PyPI index (as reported from the source: gradio 5.50.0, gradio-rangeslider 0.0.8, numpy 2.5.4, onnx 1.23.2, opencv-python-headless 5.0.0.93, tqdm 4.70.1, scipy 1.18.1) and `onnxruntime-gpu==1.31.0`. No conda, no apt, no ffmpeg, no CUDA libraries are installed |
| final `python -c "import onnxruntime ..."` | prints the providers; must list CUDAExecutionProvider |
Downloads no models. Writes only under `/workspace` plus the pip cache, needs outbound internet (GitHub, PyPI), took about 2 minutes in Session 5. FaceFusion needs `ffmpeg`, `ffprobe` and `curl` on the PATH (the Pod image had ffmpeg 6.1.1). Models (about 1.7 GiB, listed in the ledger manifest) download automatically on the first render, usually in under a minute at the speeds seen before.
After the user approves: run it as `ssh ... "bash /workspace/pod_setup.sh"` if the file is on the Pod, or upload it first (new file, `scp scripts\pod_setup.sh root@<HOST>:/workspace/`), then continue at step 3. The time counts against the 30-minute limit.

## 8. Final report (Claude writes it after step 6)
`notes/session6_report.md`, new file: (1) baseline vs experiment comparison per pair, with the review sheets listed and the human ratings marked PENDING until the user supplies them; (2) checker v2 results (`results_session6_verify.csv`); (3) quality observations (my reading, labelled as such, never a rating); (4) GPU runtime per render and the Pod's total running time; (5) actual allocated cost and processing-only cost, with the rate used; (6) models actually downloaded in this session (`models_downloaded_this_session.txt`) and unresolved licence risks (ledger); (7) the GPU cost-reminder block; (8) proposed updates to STATUS.md and the ledger, for the user's approval.
