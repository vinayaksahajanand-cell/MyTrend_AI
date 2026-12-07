# RemotePodRunner: real FaceFusion rendering from the local backend (2026-12-03)

Status: **implemented and tested locally against a fake Pod. Never run against a real Pod: no Pod was started, nothing uploaded, no render, no cost.** Real-Pod behaviour is therefore UNVERIFIED (section 6).

## 1. What it is

The API, job database, storage and the worker core stay on this PC (the local chain of `docs/LOCAL_WORKER_INTEGRATION.md`). Only the render moves to an **owner-started** Pod:

```
frontend -> API -> SQLite jobs + local storage -> worker core (claim, validate photos, template check, finalize, store, delete photos)
                                                        |  runner.run(RunSpec)
                                                        v
                                    RemotePodRunner (PC)  --SSH, one tar stream-->  pod_agent.py (Pod)  -->  facefusion.py  (the SAME tested commands)
                                    guards, hashes, retries <--SSH, polls, output--  kill, timeout, verify_swap.py, cleanup
```
Files: `worker/remote_pod.py` (PC side), `worker/pod_agent.py` (Pod side, standard library only, uploaded hash-verified), `worker/local_server.py --pod`, `scripts/pod_session.py` (approval helper).

## 2. What each job does (about 6 SSH calls plus polls)

1. **Guards (PC, nothing sent):** the owner's approval file is valid, the session's time/cost/job limits allow a job, and every photo's SHA-256 is on the **ACTIVE** allowlist of `CLAUDE.md` (read on every job: setting it EXPIRED closes it at once).
2. **Upload:** photo(s) + template as one tar stream; the agent accepts only the expected file names and verifies every SHA-256 before the files get their names.
3. **Render:** the agent starts the commands **built by `worker.runner.build_facefusion_command` / `build_duo_commands`** (Pixel Boost 512, hyperswap_1a_256, box/occlusion mask, two passes with face slots for two people) as argument lists (no shell), detached, with a hard timeout; the PC polls every 2 s.
4. **Check:** `verify_swap.py --fast --expect-frames N` runs on the Pod, next to the render. It uses only the Python standard library plus `ffmpeg`/`ffprobe`, so the image's system `python3` is enough (it could also run on the PC; the Pod is simply where the render is). The PC then re-checks that the downloaded file is byte-identical to the file the Pod verified.
5. **Download:** over SSH, SHA-256 verified before it gets its final name (3 attempts).
6. **Cleanup (always):** a render still running is killed (the GPU is not left busy and billed), then the job folder on the Pod (photos, intermediate, logs, output) is deleted. Then the core finalizes (AI label, metadata), stores the video locally and deletes the local photos.

## 3. Safety rules (all enforced in code and tested)

| Rule | How |
|---|---|
| Nothing starts or spends without the owner | The runner never starts, stops or terminates a Pod. Without a valid approval file the job is **not claimed** and stays queued; the photo never leaves the PC |
| Owner approval is explicit and bounded | `out/pod_session/approval.json`: Pod id, host/port, rate, cost cap, deploy time, no new job after / hard stop (seconds), max jobs, `remote_cleanup: true`. Strict parser (unknown field, bad path, rate or cap out of bounds: refused). Re-read before every job |
| Cost estimate | elapsed Pod time x approved rate, checked before each job against the cap; ledger `out/pod_session/ledger.jsonl` (job ids, times, estimated cost; no photo, user id or key). **Estimates only: the bill comes from RunPod** |
| Consent | exact SHA-256 on the ACTIVE `CLAUDE.md` allowlist with 18+ confirmed, else the job fails (INTERNAL) before any connection |
| Pod identity and models | the agent checks the container's `RUNPOD_POD_ID` against the approved id; another FaceFusion process on the Pod makes it "not ready". For every required model BOTH `<name>.onnx` and `<name>.hash` must exist and be non-empty (the layout `fetch_models_sharp.sh` writes and FaceFusion uses), the `.hash` text must be 8 hex digits and, with the verified manifest loaded (`MODEL_MANIFEST_SHA` / `MODEL_MANIFEST_CRC`, set in `worker.pod.env`), equal to the manifest's CRC32. The models' SHA-256 was verified when they were fetched |
| Agent confinement | one root folder, validated job ids and file names, size cap, only `[python, facefusion.py, headless-run, ...]` and the `verify_swap.py` check may run, absolute paths only inside the job/FaceFusion/agent folders |
| No secrets in logs | the channel returns generic errors only (no host, key path or remote output) |

## 4. Failures, timeouts, retries

| Situation | Result |
|---|---|
| No approval / Pod unreachable / wrong Pod / models missing / limits used up | job **stays queued** (`worker_unhealthy`, nothing consumed); the poll loop asks again every 10 s |
| Transfer fails (upload 3 attempts, 5 lost polls, download 3 attempts) | `RUNNER_FAILED` (retryable): the core runs the job at most twice; remote render killed and folder deleted each time |
| Render too slow | killed on the Pod, `TIMEOUT` (retryable) |
| No face in photo 1 / photo 2 | `NO_FACE` / `NO_FACE_2` (photo message, no retry) |
| FaceFusion exit 2 / model validation text | `INTERNAL` / `MODEL_INVALID` (no retry), same classification as the local runner (parity-tested) |
| `verify_swap.py` fails on the Pod | `OUTPUT_INVALID` (no retry) |
| Worker shutdown (Ctrl+C) | remote render killed, folder deleted, job requeued (`WORKER_LOST`) |
| Cleanup on the Pod fails | counted (`cleanup_failures`) and logged in the ledger; never raised. **Terminating the Pod removes everything** |

## 5. Verification done (all local)

* `worker/tests/test_remote_pod.py`: 36 tests (the model files in them use the real layout: `<name>.onnx` + `<name>.hash`). The REAL agent runs locally in a temp folder that plays the Pod's disk; FaceFusion and the checker are fake scripts that record their command lines. Covered: exact command parity for solo and duo (the argv the agent ran equals the tested builders), two passes chained, failure classification and parity with `FaceFusionRunner`, kill on timeout and on shutdown (no process left), upload/download retries and corruption detection, lost polls, cleanup failure, guards (approval strictness, limits, allowlist ACTIVE/EXPIRED, wrong Pod id, missing models), SSH option parity with `scripts/pod_transfer.py`, agent refusal of foreign commands and bad tar members, and the whole worker core end to end (job stays queued without approval, then the same job completes after approval).
* Regression: `test_local_server.py`, the web suite and the stand-in chain are unchanged.
* Bugs found and fixed while testing (the first item was found by the compatibility check of 2026-12-03 and fixed the same day): the readiness check looked for bare model names instead of `<name>.onnx` + `<name>.hash`, which would have kept every real Pod "not ready" (now checked on both files, the `.hash` format and the manifest CRC; also tried on the exact runtime image's Python 3.12 in a local container); Windows `os.kill(pid, 0)` terminates a process (use the Win32 API); a state-file rename race on Windows (retry); Pod paths in the defaults (`/workspace/facefusion`, `/workspace/ffenv/bin/python`).

## 6. Not verified (needs the first real Pod) and open blockers

* **Real SSH behaviour:** quoting of the agent command, `python3`/`tar` on the Pod, `nvidia-smi` output, and the RunPod SSH proxy's speed (the older per-file transfers took about 30 s per file; this design makes about 6 calls per job: expected 20 to 40 s overhead, UNKNOWN).
* **Real templates: PREPARED (2026-12-03, free, local).** `py -3.12 scripts/pod_templates_prepare.py` validated and staged `duo_couch_talk_1` (Session 1 clip) and `drishyam_solo_01` (read from the Session 2 worktree, never modified) into `out/pod_session/` (section 8). The API shows only these two in this mode; the development catalog with the mock templates is unchanged.
* **Photos:** every photo uploaded through the frontend must be on the ACTIVE allowlist (today it is EXPIRED), so the owner must name the photos and give the written statements first.
* **Stop:** no automation (the API key still answers 401): the owner presses Stop. Recommended also: terminate the Pod afterwards to remove everything on it.
* One job at a time; no queue across Pods; the PC must stay on and connected for the whole test.

## 7. Exact steps for the first real GPU test

Free preparation: **done** for the templates and the approval dry run (section 8). Still to do before the Pod: the owner names the photos and gives the written statements, and Claude sets the allowlist ACTIVE for the test (`JOB_TIMEOUT_S=300` is already in `worker.pod.env`).

| # | Who | Step | Pod time / est. cost |
|---|---|---|---|
| 1 | Owner | Deploy the A40 per `docs/POD_DEPLOY_CHECKLIST.md` (runtime image, `PUBLIC_KEY`, TCP 22); note the **Deploy time** and the hourly price | T+0 |
| 2 | Owner | Send: SSH line, Pod ID, Deploy time, rate (<= $0.59/h), and the written GO with cap ($0.25), 25-min limit, max 3 jobs | |
| 3 | Claude | Write `out/pod_session/approval.json` from those values; `pod_session.py check` | |
| 4 | Claude | Fetch the 13 models as in `docs/DUO_GPU_TEST_RUNSHEET.md` 5.2 (upload only the three helper files `scripts/pod_experiments/fetch_models_sharp.sh`, `infra_models/facefusion-3.9.2/MANIFEST.sha256` and `MANIFEST.crc` with `pod_transfer.py`, then run `fetch_models_sharp.sh`; no photos) | T+4 to 8 min, $0.08 |
| 5 | Claude | `py -3.12 scripts/pod_session.py preflight` (uploads only the agent and `verify_swap.py`; read-only checks) | T+9 |
| 6 | Claude | Start the stack (the memory-mode API on 8787 must be stopped first: owner's OK): worker `py -3.12 -m worker.local_server --pod --pod-config out/pod_session/approval.json --env-file out/pod_session/worker.pod.env`, API `npm run dev:chain -- --env ../out/pod_session/api.pod.env` (in `web/`), frontend `npm run dev` | T+10 |
| 7 | Owner | In the frontend submit **one solo** then **one duo** job with the allowlisted photos | T+11 to 17 |
| 8 | Claude | Watch the ledger and job rows; verify both outputs (hashes match the Pod's, `duo_verify.py` on the duo result); report | |
| 9 | Owner | Press **Stop** (and Terminate if no further test); send the stop time and billed amount | T+17 to 20, about $0.17 to $0.20 |
| 10 | Claude | Stop the stack, move the approval file to `approval.used.json`, set the allowlist EXPIRED, write the report and STATUS entry | |

Hard limits during the run: no new job after T+20 min, hard stop T+25 min, cost cap $0.25 (estimates); the runner refuses beyond them and kills a render that would pass them.

## 8. Free preparation done (2026-12-03): the real template IDs and what was validated

**Template IDs:** `duo_couch_talk_1` (two people, Session 1 clip, 5.80 s, 145 frames) and `drishyam_solo_01` (one person, Session 2 clip read-only from `.worktrees/gpu-optimization/templates/prep/drishyam_solo_01/`, 7.28 s, 182 frames). Both 1080x1920, 25 fps, H.264, no audio, mask `box`, `label_region` [670, 1768, 378, 120]; duo face slots left-right positions 0 and 1 at reference frame 45, distance 0.3 (as tested in Session 1). SHA-256 `e6b310ff...6c0a` (duo) and `be7cc69d...5a8b` (solo), equal to the drafts and re-checked after copying.

**`scripts/pod_templates_prepare.py`** checks per template: hash, ffprobe facts (codec, size, constant fps, decoded frame count, no audio, <= 10 s), label region inside the frame, the worker's registry parser and hash check, and the REAL label finalizer (ffmpeg only): 12 PASS lines each. It writes only into `out/pod_session/` (git-ignored): `templates/`, `registry.json` and `api_registry.json` (the two ids, active only in this private copy), `api_catalog.json` (titles start with "Private test:", duo slot labels "Person on the left" / "Person on the right"), `worker.pod.env`, `api.pod.env` (no secrets), `PREPARE_REPORT.txt`. The repository drafts stay `active: false`.

**Guarantees tested** (`web/test/pod_templates.test.ts`, `worker/tests/test_pod_templates.py`, `worker/tests/test_pod_approval_dryrun.py`): the API lists exactly the two ids with the right faces/labels/sizes; the production-strict review WITHHOLDS both (restricted footage can never reach users); the development catalog still lists the mock templates and none of the private ones; the API and worker registries agree on every fact; solo and duo run through the worker core on the real template files (duo: slot 0 then slot 1, frame 45; the pass-2 input is the pass-1 video); wrong photo counts are refused before anything is sent. Approval dry run (CLI under a guard that blocks network and process spawning): valid file accepted with an estimate; 13 malformed or out-of-bounds files refused; 5 valid files refused by the session limits (expired, past the hard stop, future deploy time, over the cap, stale); a different Pod id, a closed session, an unapproved photo and the job allowance all stop a job before any connection.
