# First real GPU test: final checklist (prepared 2026-12-03)

Scope: one solo job (`drishyam_solo_01`) and one duo job (`duo_couch_talk_1`), typed into the real frontend on this PC, rendered by FaceFusion on ONE owner-started A40 Pod through the RemotePodRunner. Design and safety rules: `docs/REMOTE_POD_RUNNER.md`.
**Nothing in this document has been run.** No Pod, SSH, model download, photo upload, consent activation or spend happened while preparing it. All commands are PowerShell from the repo root `C:\Users\DREAMWORLD\Downloads\myprojects\mytrend_AI` unless a step says otherwise. Replace `<...>` values. Never paste keys or tokens into chat.

> **Update 2026-12-07 (read this first).** This checklist is **HISTORICAL**: it was prepared on 2026-12-03 for a Pod **without** a Network Volume, with a 25-minute / $0.25 cap and the A40 assumed at "at most $0.59/hr". The consent records in `CLAUDE.md` show that test ran on 2026-12-03 and its activation ended; nothing below is approval for a new session. What changed since: (1) the planned persistent setup is an **A40 Secure Pod in CA-MTL-1 with one 10 GB High-performance Network Volume at `/workspace`** (estimated about $1.40/month; the volume does not exist yet); (2) the console total on 2026-12-07 was about **$0.594/hr** (GPU $0.59 + container disk $0.004; shown rounded as $0.59), so the "at most 0.59" wording below can be exceeded by a fraction of a cent and **every price must be re-read in the console before a deploy**; (3) a new supervised procedure with its own limits (40 minutes, $0.40, no renders) is `docs/PHASE1B_SUPERVISED_RUNBOOK.md`; the Pod checklist is `docs/POD_DEPLOY_CHECKLIST.md`. Statements below that say "no network volume", "models fetched again on every Pod" or use the 25-minute / $0.25 numbers describe the 2026-12-03 test, not the current plan.

## 0. Verdict

Technically ready. Blocked only by owner decisions and approvals (section 7): photos and consent statements, the Pod with its approval, the two servers already running on ports 8787 / 5173, and the model download.

## 1. What was verified today (read-only, all PASS)

| Item | Result |
|---|---|
| Template `duo_couch_talk_1` | prepared copy SHA-256 `e6b310ff2b58...` = registry = repository draft; 3,538,263 bytes, 145 frames, 25 fps, 1080x1920, faces 2 (slots left-right, positions 0 and 1, reference frame 45, distance 0.3), `label_region` [670, 1768, 378, 120], mask `box` |
| Template `drishyam_solo_01` | prepared copy SHA-256 `be7cc69dff62...` = registry = Session 2 draft (read only); 4,436,233 bytes, 182 frames, 25 fps, 1080x1920, faces 1, same `label_region`, mask `box` |
| Drafts | both still `active: false` in the repository / Session 2 worktree; active only in the private copy `out/pod_session/registry.json` |
| Model manifest | `infra_models/facefusion-3.9.2/MANIFEST.sha256` + `MANIFEST.crc`: 13 models, total 1.68 GiB |
| Local model files | all 13: SHA-256 = manifest, CRC32 = manifest, `.hash` file text = CRC32 |
| Models the test needs | 9 of the 13 (mask `box`): `yoloface_8n, 2dfan4, fan_68_5, arcface_w600k_r50, fairface, nsfw_1, nsfw_2, nsfw_3, hyperswap_1a_256`; all in the manifest |
| Fetch script | `scripts/pod_experiments/fetch_models_sharp.sh` knows a release tag for all 13, downloads with `curl` from `github.com/facefusion/facefusion-assets`, refuses a hash mismatch (`.BAD`) |
| Pod readiness rule | per model BOTH `<name>.onnx` and `<name>.hash`, non-empty, `.hash` = 8 hex digits and = the manifest CRC32 (worker readiness loads `MODEL_MANIFEST_*` from `out/pod_session/worker.pod.env`) |
| Pod image | `ghcr.io/vinayaksahajanand-cell/mytrend-facefusion-runtime:3.9.2-cuda13.2.1`, digest `sha256:5594bebdaede27c9a92ed530611794eef469c62d859060a72cb674d24b8ca900`; Python 3.12.3, tar 1.35, ffmpeg 6.1.1, sshd; FaceFusion `/opt/facefusion` and venv `/opt/ffenv` (symlinked to `/workspace/facefusion` and `/workspace/ffenv` at boot); software only, no models. Session 2's `mytrend-worker:prod-models-s2fix-local` is NOT used |
| Pod-side files | `worker/pod_agent.py` (sha256 `85086d21...`) and `scripts/verify_swap.py` (`26fa508f...`) are uploaded by the runner itself, hash-verified; `verify_swap.py` is standard library + ffmpeg |
| Approval | `out/pod_session/approval.json` does not exist yet; `py -3.12 scripts/pod_session.py check` answers "NOT APPROVED: no approval file" (correct) |
| Consent | `CLAUDE.md` allowlist is EXPIRED (correct until the owner's statements) |
| SSH | OpenSSH 10.6 present; key pair `~/.ssh/id_ed25519(.pub)` present |
| Tests | worker 643 OK, web 307 passed, `tsc` clean (last full run) |
| Session 2 | worktree status identical to before; untouched |

## 2. Approvals to give together at the start (one message)

1. **Photos** (exact files) and one written statement per person, for example: "Use `<file>` for the solo test and `<file 1>` (LEFT) and `<file 2>` (RIGHT) for the duo test. Every person shown is 18 or older and has agreed to these private technical tests. Not for sharing, publishing, promotion or training." The files must be the exact bytes you pick in the browser (the `selfies/consent/P###_*.jpg` copies are byte-identical to the originals). Claude then writes the ACTIVE allowlist entries (exact SHA-256) and checks each photo with the gate.
2. **The Pod:** deployed by you per `docs/POD_DEPLOY_CHECKLIST.md` (A40 x1, the image above, `PUBLIC_KEY` set, 30 GB disk, TCP 22, empty start command, no network volume [2026-12-03 setup; the current plan mounts a Network Volume at `/workspace`, see the update above]). Send the "SSH over exposed TCP" line, the Pod ID, the Deploy time and the hourly price.
3. **Money and time:** "Approved Pod ID: `<id>`. Approved: A40 at $`<rate>`/hr (at most 0.59), cap 25 minutes and $0.25, solo + duo test, max 4 render attempts. GO."
4. **External download:** the 13 models (1.68 GiB) from the public FaceFusion GitHub releases onto the Pod (this is the only download; no other external action).
5. **Local processes:** what to do with the servers already on 8787 (Next, PID 7708, started 11:41) and 5173 (Vite, PID 1984, started 11:41): you stop them yourself, or you approve that Claude stops exactly those two PIDs and starts them again in memory/mock mode afterwards. The frontend must run with `VITE_GENERATION_MODE=real`, otherwise the finished screen says "Demo mode: sample clip" over a real video.
6. **Stopping:** you press Stop in the console (the API key still answers 401, so Claude cannot).

## 3. Before the Pod (free, Claude)

| # | Command | Expected |
|---|---|---|
| 3.1 | `py -3.12 scripts/consent_validate.py preflight --mode participant --files selfies\consent\<P###_file>.jpg` (one call per photo, after the allowlist is ACTIVE) | `PREFLIGHT PASS` for each chosen photo; every other image still BLOCKED |
| 3.2 | `py -3.12 scripts/pod_templates_prepare.py` (idempotent, only if the templates changed) | `RESULT: PREPARED` |
| 3.3 | `py -3.12 -W ignore -m unittest worker.tests.test_remote_pod worker.tests.test_pod_templates worker.tests.test_pod_approval_dryrun` | OK (57 tests) |
| 3.4 | ports 8787, 8899, 5173 free (section 2, item 5) | no listener |

## 4. The Pod session (T+ is minutes from the Deploy time)

| T+ | Who | Step and exact command |
|---|---|---|
| 0 | Owner | Deploy; note the Deploy time and price; send the message of section 2 |
| 4 | Claude | **Approval file.** Deploy epoch from the stated local time: `py -3.12 -c "import datetime;print(int(datetime.datetime(2026,12,3,<H>,<M>).timestamp()))"`. Write `out\pod_session\approval.json` (fields: `approved_pod_id, host, port, key_path` = `C:/Users/DREAMWORLD/.ssh/id_ed25519`, `rate_per_hour, cost_cap_usd` 0.25, `deploy_epoch, no_new_job_after_s` 1200, `hard_stop_s` 1500, `max_jobs` 4, `remote_cleanup` true, `note`); template from `py -3.12 scripts/pod_session.py template`. Then `py -3.12 scripts/pod_session.py check` -> "approval OK ... a new job would be allowed" |
| 4 | Claude | **Helper files (no photos):** `py -3.12 -I scripts/pod_transfer.py up --host <ip> --port <port> --key $env:USERPROFILE\.ssh\id_ed25519 --to /workspace/lab scripts\pod_experiments\fetch_models_sharp.sh` then `py -3.12 -I scripts/pod_transfer.py up --host <ip> --port <port> --key $env:USERPROFILE\.ssh\id_ed25519 --to /workspace/lab/duo infra_models\facefusion-3.9.2\MANIFEST.sha256 infra_models\facefusion-3.9.2\MANIFEST.crc` -> `OK up ...` for 3 files |
| 5 | Claude | **Models:** `ssh -i $env:USERPROFILE\.ssh\id_ed25519 -p <port> root@<ip> "bash /workspace/lab/fetch_models_sharp.sh /workspace/lab/duo/MANIFEST.sha256 /workspace/lab/duo/MANIFEST.crc"` -> last line `FETCH_MODELS_OK 13 files verified into /opt/facefusion/.assets/models` (any other line: stop and report) |
| 8 | Claude | **Readiness:** `$env:TEMPLATES_JSON="out/pod_session/registry.json"; $env:TEMPLATES_ROOT="out/pod_session/templates"; py -3.12 scripts/pod_session.py preflight` (uploads only the agent and `verify_swap.py`, then read-only checks, including the CRC32 of the 9 required models against the verified manifest) -> a line `model CRC32 comparison: ON (13 models in the verified manifest)` and then `READY`. It refuses (exit 2, `NOT CHECKED`) before any connection if the manifest cannot be read |
| 9 | Claude | **Stack, three terminals.** (1) worker: `py -3.12 -m worker.local_server --pod --pod-config out/pod_session/approval.json --env-file out/pod_session/worker.pod.env` -> prints `listening ... "mode": "pod"` and the two template ids. (2) API: `cd web; npm run dev:chain -- --env ../out/pod_session/api.pod.env` -> `API on :8787 store=sqlite notifier=local-http`. (3) frontend: `cd frontend; $env:VITE_GENERATION_MODE="real"; npm run dev` -> http://localhost:5173 |
| 10 | Owner | Open http://localhost:5173, register or sign in (local dev account) |
| 11 | Owner | **Solo:** card "Private test: movie scene (one person)" -> choose the solo photo -> tick the 18+ box -> Create. Wait for the video (expected 1 to 2 min), play it, press Download |
| 14 | Owner | **Duo:** card "Private test: couch talk (two people)" -> LEFT slot = the man in the dark polo (photo 1), RIGHT slot = the man in the white shirt (photo 2) -> tick both boxes -> Create. Wait (expected 1.5 to 2.5 min), play, Download |
| during | Claude | Watch `Get-Content out\pod_session\ledger.jsonl -Tail 5`, the worker terminal and `py -3.12 scripts/pod_session.py check` (shows the cost ESTIMATE) |
| 17 | Claude | **Verify:** each output in `out\pod_session\storage\outputs\<job_id>.mp4`: `ffprobe -v error -show_entries stream=codec_name,width,height,r_frame_rate,nb_read_frames -count_frames -of csv=p=0 <file>` (expect h264, 1080x1920, 25/1, 182 resp. 145 frames); ledger shows `job_start` then `job_done` per job; job rows `completed`; no `cleanup_failed` or `kill_failed` line; the Pod's job folders are gone |
| 18 | Owner | Look at both videos: who is on which face (solo; duo LEFT/RIGHT), no leakage, label visible, subtitles unchanged |
| 19 | Owner | **Press Stop** in the console; send the stop time and, when it appears, the billed amount. (Terminate only if no further test: it removes everything on the Pod) |
| after | Claude | Stop my terminals; `Move-Item out\pod_session\approval.json out\pod_session\approval.used.json`; set the allowlist EXPIRED; write the report and a STATUS entry; restart the servers you approved me to restart |

## 5. Estimated cost (ESTIMATES, not bills; A40 at $0.59/h = $0.00983 per minute) [historical 2026-12-03 basis; the 2026-12-07 console total is about $0.594/h = about $0.0099 per minute, plus about $1.40/month for the planned volume]

| Phase | Minutes | Basis |
|---|---|---|
| Deploy to SSH ready | 4 | earlier sessions (image pull + boot) |
| Helper files, model fetch (1.68 GiB), agent, readiness | 5 | fetch 1 to 3 min on a fresh Pod (18 s when cached); transfers small |
| Solo: browser steps + job | 4 | solo clip processing measured 19.2 s (182 frames, before Pixel Boost, +2 to 5 % expected); per job add about 10 s start-up, 5 s check, label, and 20 to 40 s of SSH transfer (UNKNOWN, first real run) |
| Duo: browser steps + job | 5 | duo processing measured 41.8 s for both passes (145 frames, Pixel Boost 512); job wall 58.7 s on the Pod disk, plus the same transfer overhead |
| Review, download, Stop | 2 | |
| **Total** | **about 20** | **about $0.20** (range $0.17 to $0.25) |

Limits that bound it: cap **$0.25**, no new job after T+20 min, hard stop T+25 min (the runner refuses beyond them and kills a render that would pass them). A retried job counts as a started job (`max_jobs` 4 = 2 jobs + 2 retries). PC work costs nothing. The billed amount is UNKNOWN until the console shows it.

## 6. Abort rules

* Any `*_ABORTED`, `NOT READY`, `FETCH_MODELS` other than `..._OK 13`, identity mismatch or `cleanup_failed`: stop, send me the line; nothing retries by itself.
* A job that does not finish within its limit is killed on the Pod by the runner; if the worker itself hangs, **press Stop in the console first**, then tell me.
* Unsure whether something still runs on the Pod: do not leave it running while we discuss.

## 7. Remaining blockers

1. **Photos and consent:** the allowlist is EXPIRED; I need the exact photo files and your written statements (section 2, item 1).
2. **Pod, approval and go:** you deploy the Pod and send the values and the GO (items 2 and 3); the model download needs your OK (item 4).
3. **Existing servers on 8787 and 5173:** not mine, not stopped (item 5). The frontend must be restarted in `real` mode for the test.
4. **Unverified on a real Pod** (cannot be tested without one): SSH quoting of the agent command, the RunPod SSH proxy's speed and reliability, `nvidia-smi` output, the first real run of the agent.
5. **Small known gaps (none blocks the test):** (a) closed 2026-12-03: `pod_session.py preflight` now compares the Pod's model CRC32 values with the verified manifest, like the worker's own check at job time; (b) the duo per-face region check (`scripts/duo_verify.py`) needs the pass-1 video, which the runner deletes like the production worker, so the duo result is judged by `verify_swap.py` on the Pod plus your eyes (Session 1's earlier duo run already proved the pass separation); (c) both templates have no preview image, so the cards show placeholders.
6. **Stop is manual** (the RunPod API key answers 401).
