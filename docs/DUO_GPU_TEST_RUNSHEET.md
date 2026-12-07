# First two-person GPU test: RUN SHEET (every command, in order)

Status 2026-12-02: **PREPARED AND FAKE-TESTED ONLY. NOTHING HAS BEEN RUN ON A POD, NOTHING UPLOADED, NO PHOTO USED.** Nothing below may be executed until the owner gives the separate approval for paid GPU activity. Replace the `<...>` values. Never paste keys or tokens into chat.

Template: `templates/private_test/duo/duo_couch_talk_1.mp4` (5.80 s, 145 frames, 1080x1920, 25 fps, label baked, no audio; SHA-256 `e6b310ff...6c0a`), from unlicensed third-party footage: **private technical test only**. Its registry entry `templates/private_test/duo/templates_private_duo.json` stays **inactive**; only a temporary activated COPY is uploaded.

## 0. What is ready (all local, free)

| Piece | File |
|---|---|
| Pod harness: the PRODUCTION worker core with two photos (both 18+ confirmations), real runner, fast checker, label finalizer, stage timing | `scripts/duo_worker_job.py` |
| Pod batch with guards (identity, one-at-a-time lock, inputs and hashes, 13 models, clock T+20/T+25, cost cap), runs the harness twice, then the per-face check | `scripts/pod_experiments/duo_batch.sh` |
| PC upload (each photo through the consent gate ALONE, hash record, activated private registry copy, fresh worker package) | `scripts/duo_upload.ps1` |
| PC download with hash verification against the Pod's own lists | `scripts/duo_test_download.ps1` |
| Per-face region check (existing tool) | `scripts/duo_verify.py` |
| Package | `out/perf_pkg/worker.zip` (sha256 `3f5539cc...618f`; the upload refuses it if it ever differs from a fresh build of `worker/*.py`) |
| Tests (all pass) | `scripts/tests/test_duo_job_py.py` (9), `test_duo_pod.sh` (35), `test_duo_ps.ps1` (32) |

## 1. What the test does, and why two runs

* **Run 1 "production":** the worker exactly as it is: `JobService.submit` with photo 1 (LEFT person) and photo 2 (RIGHT person) -> claim -> validate -> **pass 1** (photo 1 on slot 0, reference frame 45) -> **pass 2** (photo 2 on slot 1, on the pass-1 video) -> fast output check -> label check -> stored output. Both passes carry `--face-swapper-pixel-boost 512x512`. Yields: does the real path work, stage times, GPU peak.
* **Run 2 "diagnostic":** the SAME code; the only difference is that the pass-1 video is kept (the worker always deletes it) so that `duo_verify.py` can show, per face region, that pass 1 changed ONLY the left person and pass 2 ONLY the right one.
* The two finals should be byte-identical (FaceFusion was deterministic in the benchmark); a difference is reported, not an error.
* **Not tested here:** many photos, other templates, the API/frontend, the dispatch.

## 2. What I need from you BEFORE the Pod (nothing is spent)

1. **Two adult source photos** (exact file names in `selfies/consent/` or the originals) and which one goes LEFT (the man in the dark polo with glasses) and which RIGHT (the man in the white shirt). The two must be different people/files.
2. **Written statements**, one per person, in this form: "Use `<file>` as photo <1 or 2> for the duo test. The person shown is 18 or older and has agreed to this one private technical test. Not for sharing, publishing, promotion or training."
3. I then write two ACTIVE allowlist entries (exact file name and SHA-256, scope this test only, expiry when the report is delivered) and run the consent check on EACH photo alone. The allowlist is **EXPIRED** today; nothing can be uploaded until this is done.
4. The Pod (section 3), the rate (must be $0.59/h or less) and your final go.

## 3. You: deploy the Pod (console), per `docs/POD_DEPLOY_CHECKLIST.md`

A40 x1, image `ghcr.io/vinayaksahajanand-cell/mytrend-facefusion-runtime:3.9.2-cuda13.2.1` (digest `sha256:5594bebd...a900`), `PUBLIC_KEY` set, 30 GB disk, TCP 22, no network volume. **Note the Deploy time and the hourly price.** Send me: the SSH line "SSH over exposed TCP", the Pod ID, and "Approved Pod ID: <id>. Approved: A40 at $<rate>/hr, cap 25 minutes and $0.25, for the first two-person GPU test. GO."

## 4. Upload (PC, PowerShell, repo root), about 3 min

```
.\scripts\duo_upload.ps1 -ApprovedPodId <id> -PodHost <ip> -PodPort <port> -SelfiePath selfies\consent\<P###_left.jpg> -SelfiePath2 selfies\consent\<P###_right.jpg> -Owner1ConfirmedAdult -Owner2ConfirmedAdult -Transfer pipe [-KeyPath <key>]
```
First `-DryRun` (sends nothing, shows the checks). Expected end: `UPLOAD VERIFIED (17 files).` and `worker package extracted on the Pod: 29 files in pkg/worker`.

## 5. On the Pod (ssh in; each block is one paste)

```
export DE=$(( $(date +%s) - $(ps -o etimes= -p 1 | tr -d ' ') - 60 )); echo $DE > /workspace/lab/DEPLOY_EPOCH.txt
export POD=<id> P1=<P###_left.jpg> P2=<P###_right.jpg> RATE=<price per hour from the console, for example 0.59>
```
**5.1 read-only check (about 20 s):** `bash /workspace/lab/verify_pod.sh`.

**5.2 models, 13 files, about 1.7 GiB from the public FaceFusion GitHub release URLs (external download: part of the approval), about 1 to 3 min:**
```
bash /workspace/lab/fetch_models_sharp.sh /workspace/lab/duo/MANIFEST.sha256 /workspace/lab/duo/MANIFEST.crc
```
Expected last line `FETCH_MODELS_OK 13 files verified ...`. Anything else: stop and tell me.

**5.3 the batch, detached (about 3 to 4 min):**
```
EXPECTED_POD_ID=$POD PHOTO1=$P1 PHOTO2=$P2 RATE=$RATE DEPLOY_EPOCH=$DE \
nohup bash /workspace/lab/duo_batch.sh >> /workspace/lab/logs_duo_batch.txt 2>&1 < /dev/null &
```
Watch: `tail -5 /workspace/lab/logs_duo_batch.txt` (a `[cost]` line before the jobs) and `cat /workspace/lab/logs_duo/batch_status.txt`. Finished when the last line is `DUO_BATCH_SUCCESS runs_ok=2 of 2 verify=PASS` (or `verify=FAIL`: the jobs worked but the per-face check found a problem; look at the sheet). `DUO_BATCH_ABORTED reason="..."` names the cause (a failed guard, a failed job such as NO_FACE / NO_FACE_2, a model problem): send me the line and `tail -30 /workspace/lab/logs_duo_batch.txt`; nothing retries by itself.

## 6. Download (PC), then privacy cleanup, then STOP

```
.\scripts\duo_test_download.ps1 -PodHost <ip> -PodPort <port> -Transfer pipe [-KeyPath <key>]
```
Expected `DOWNLOAD VERIFIED.` Outputs: `out\duo_test\*.mp4` (finals), `out\duo_test\pass1\` (kept intermediate: one swapped face), `notes\duo_test_logs\` (batch log, `verify\duo_review_sheet.png`, `verify\duo_verify.txt`, `jobs\duo_jobs_report.json`, cost log), all git-ignored; private test material, never share.

**Optional privacy step, only with your OK (exact paths, I list them first):** delete the two photo files from the Pod before stopping: `rm /workspace/lab/selfies/<P###_left.jpg> /workspace/lab/selfies/<P###_right.jpg>` (the worker already deleted its own copies of the photos in the job storage; the uploaded originals stay on the Pod's disk until removed or the Pod is terminated).

**Then press Stop in the RunPod console immediately** (the API key still returns 401, so I cannot stop it). Note the stop time; send me the billed amount from the billing page when it appears.

## 7. What I will check and report

Acceptance, written before the run: (1) both jobs `completed`, attempts 1, no NO_FACE / NO_FACE_2; (2) the fast checker passes both finals; (3) `duo_verify.py`: step 1 changed only the LEFT region, step 2 only the RIGHT region, overall both; (4) the two finals byte-identical (or the difference explained); (5) **your eyes** on the review sheet and the video: photo 1's person on the LEFT man, photo 2's on the RIGHT man, no leakage, label visible, subtitles unchanged, faces stable through the head turns (the left man moves about 130 px sideways); (6) numbers: processing seconds of both passes, render overhead, output-check seconds, GPU memory peak with Pixel Boost in both passes, cost (estimate and billed, kept apart); (7) the allowlist set back to EXPIRED when the report is delivered.

Expected, before measuring (estimates, 145 frames at 1080x1920 with Pixel Boost): processing about 39 to 52 s for both passes (scaled from D1: 54 s for 300 frames at 1440x768, and the 40.5 s solo benchmark), render overhead about 11 s, checks and label about 9 s, so about 60 to 75 s per job (about $0.012).

## 8. Time and cost budget (A40 at $0.59/h; clock counted from Deploy)

| T+ (min) | Step | Cost at the end of the step |
|---|---|---|
| 0 to 4 | deploy, SSH ready | $0.04 |
| 4 to 8 | upload and verify (about 4 MB; the benchmark upload of 33 MB took 9 min) | $0.08 |
| 8 to 11 | read-only check + 13 models (5.1, 5.2) | $0.11 |
| 11 to 15 | the batch: 2 jobs + per-face check (5.3) | $0.15 |
| 15 to 17 | download, privacy step, Stop (6) | **about $0.17** |
| guards | no new job after T+20 (1200 s); hard stop T+25 (1500 s); cost guard $0.25 (checked before the jobs); per-job timeout 240 s | cap **$0.25** |

Range: 14 to 18 minutes, about $0.14 to $0.18. All cost lines the scripts print are ESTIMATES (elapsed seconds / 3600 x the rate you give). The bill is read from RunPod's billing page after the Stop.

## 9. If something goes wrong

* A script prints `*_ABORTED reason="..."`: stop, send me the line. Nothing retries by itself.
* A transfer stalls: the pipe transfer resumes and retries; if it still fails, Stop the Pod first, then tell me.
* Unsure whether something is still running: `ps aux | grep -E "facefusion|duo_" | grep -v grep` and `nvidia-smi`. Never start a second batch (a lock refuses it) and never leave the Pod running while we discuss.
* The scripts never install or download anything (except the model fetch in 5.2) and never delete anything on the Pod outside their own folders; they never touch Pod settings.

## 10. Known limits

Faces are small (160 to 178 px wide), so expect softer swaps than the solo clip; subtitles are burned into the footage and stay; both people are men, so a tracking leak between them is possible (pass 2 should correct a leak from pass 1; the sheet and your eyes decide); Pixel Boost in both passes and the whole two-person path through the worker have never run on a GPU; rights: unlicensed footage, private only.
