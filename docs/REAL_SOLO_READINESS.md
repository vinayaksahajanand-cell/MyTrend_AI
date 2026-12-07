# Readiness for ONE real solo video through the localhost frontend (checked 2026-12-03, afternoon)

Scope: read-only inspection. **Nothing was started, uploaded, activated, changed or spent**: no Pod, no SSH, no external network call, no photo read, no consent change, no commit. Extends `docs/FIRST_GPU_TEST_CHECKLIST.md` (the first real test, which ran once today) and `docs/ENHANCER_VARIANT_TEST.md`. Session 2 untouched.

**Re-verified read-only later on 2026-12-03 (after the Compose work):** nothing in the table changed. Allowlist still EXPIRED (0 entries), no approval file (only `approval.used.json`), 13/13 models and all templates (baseline and the three enhancer variants) hash-OK, image id unchanged, worker runner tests OK (84), Session 2 unchanged, no Compose containers or volumes left. The only difference: the Next.js server on 8787 is now PID 9344 (restarted 15:15); the Vite server on 5173 is still PID 13592. The Compose stack is NOT part of the Pod session (it uses the SQLite local chain, section 4).

## 1. Classification

| # | Requirement | Class | Evidence / what is missing |
|---|---|---|---|
| 1 | RemotePodRunner implementation and configuration | **READY** | `worker/remote_pod.py`, `pod_agent.py`, `local_server.py --pod`. Full worker suite re-run now: **667 tests OK** (115 skipped: database/docker ones), including the 36 runner tests, enhancer, template, approval dry-run and local-server tests. Ran for real once today: ledger shows solo `job_done` (26.5 s processing) and duo `job_done` (47.3 s) on Pod `wsq5en2fwfpnmk`. |
| 1b | The enhancer path (`gfpgan_1.4`) on a real Pod | **NOT VERIFIED** | Added after the real run (`worker/runner.py` and others are modified, uncommitted). Unit-tested only; never run on a Pod. |
| 2 | Compatibility with image `ghcr.io/vinayaksahajanand-cell/mytrend-facefusion-runtime:3.9.2-cuda13.2.1` | **READY** (local) | The tag is present locally and its id is `sha256:5594bebd...b24ca900`, equal to the digest recorded in the checklist; it is the image the first real run used today. |
| 2b | The tag is still pullable by RunPod from GHCR | **NOT VERIFIED** | Needs a network call (not allowed now); proven only by today's earlier deploy. |
| 3 | SSH configuration | **READY** locally, **BLOCKED** for the session | Key pair `~/.ssh/id_ed25519(.pub)` present; OpenSSH for Windows 9.5p1 (the checklist said 10.6: only the version text differs). The host, port and Pod id of a NEW Pod do not exist yet. `pod_session.py check` answers "NOT APPROVED: no approval file" (correct). |
| 3b | Models on this PC | **READY** | All 13 files: SHA-256 = `MANIFEST.sha256`, 1.68 GiB. The solo job needs 9 of them (+ `gfpgan_1.4` if the enhancer is used; it is one of the 13). |
| 3c | Models on the Pod | **NEEDS USER APPROVAL** | A new Pod has none (Stop erases the container disk): the 13-model download (1.68 GiB, public FaceFusion GitHub releases) is the only external download and needs your OK. A Stopped-and-resumed Pod may still have them: UNKNOWN (the docs disagree; the readiness check decides). |
| 4 | Solo template | **READY** | `drishyam_solo_01`: file hash = registry (`be7cc69d...5a8b`), 4,436,233 bytes, 182 frames, 25 fps, 1080x1920, box mask, label region; active only in the private copy `out/pod_session/registry.json`, withheld by the production-strict catalog review. Variants `_e50`, `_e75`, `_e100` (same video file) are prepared in `out/pod_variants/`. |
| 4b | Duo template | not needed | `duo_couch_talk_1` is prepared but out of scope for this run. |
| 5 | Flow API -> RemotePodRunner -> FaceFusion -> storage -> signed download | **READY** | Proven end to end once today (outputs `out/pod_session/storage/outputs/*.mp4`, you watched both videos; the signed `/v1/media` link is the local-storage one). Locally re-proven by the suites. Unverified for a NEW Pod: SSH behaviour is the first-contact part (it worked today). |
| 6 | Consent and allowlist enforcement | **BLOCKED** + **NEEDS USER APPROVAL** | The allowlist in `CLAUDE.md` is EXPIRED; the parser the worker uses returns **0 entries** ("status is not exactly one ACTIVE token"), so every photo is refused before any connection (fail closed, read on every job). The consent preflight also refuses without a register. Needs your written statement for the exact file (section 3). Whether the file's bytes still equal the recorded SHA-256 is **NOT VERIFIED** (I did not read the photo). Consent is not activated or extended here. |
| 7 | Cost cap, timeouts, failure handling, cleanup | **READY**; amounts **NEEDS USER APPROVAL** | `SessionGuard`: cost estimate = Pod time x approved rate against the cap, no new job after N s, hard stop, max jobs; `JOB_TIMEOUT_S=300`; upload/download 3 attempts, 5 lost polls tolerated; a render that is too slow is killed on the Pod; the job folder on the Pod is always deleted; failures follow the table in `docs/REMOTE_POD_RUNNER.md` section 4. The approval file does not exist now. The billed amount of today's Pod is **UNKNOWN** (you have not sent it). |
| 8 | Pod shutdown | **READY** (instructions), manual | **You press Stop** in the RunPod console (the API key answers 401, so Claude cannot); Terminate only if you decide (it removes everything). If anything is unclear while a Pod runs: Stop first. No code stops a Pod. |
| 9 | Local servers | **NEEDS USER APPROVAL** | Ports 8787 (Next, PID 9344, restarted 15:15) and 5173 (Vite, PID 13592, started 14:14) are your localhost test servers, in a mode that is not the Pod mode. They must be replaced by the Pod-mode stack; the frontend must run with `VITE_GENERATION_MODE=real` or the finished screen says "Demo mode". 8899 is free. I did not touch them. |
| 10 | Solo quality setting | **NEEDS USER APPROVAL** (decision) | The first real solo video was below your mark (measured: 0.97 edge energy but 0.88 fine detail). Baseline (swapper only) repeats that. The enhancer variants are prepared and NOT VERIFIED on a Pod. Recommendation: one job on `drishyam_solo_01_e75` (middle strength; target detail ratio about 1.00, not above 1.10 edge). |

## 2. Cost estimate (ESTIMATES, not bills; A40 at $0.59/h = $0.0098 per minute)

Deploy to SSH about 4 min, helper files + 13-model download + readiness about 5 min, stack start and sign-in about 2 min, the solo job about 1 to 1.5 min of Pod time (today: 64 s from job start to done including transfers), review and Stop about 2 min: **about 15 minutes, about $0.15** (range $0.12 to $0.20). Proposed limits: rate at most $0.59/h, **cap $0.25**, no new job after 1200 s, hard stop 1500 s, **max 2 jobs** (1 plus 1 retry).

## 3. What I need from you, in one message

1. **Decision on quality:** baseline `drishyam_solo_01` or the enhancer variant (recommended `_e75`).
2. **Photo and consent:** the exact file (for example `selfies/consent/P002_virat.jpg`) and a written statement: "The person shown is 18 or older and has agreed to this private technical test. Not for sharing, publishing, promotion or training." The file you pick in the browser must be byte-identical to the one recorded; I will activate the allowlist for that ONE file only, after your statement.
3. **The Pod:** you deploy an A40 per `docs/POD_DEPLOY_CHECKLIST.md` (this image tag, `PUBLIC_KEY` set, 30 GB disk, TCP 22, empty start command) and send the "SSH over exposed TCP" line, Pod id, Deploy time and hourly price.
4. **Money and time:** "Approved Pod ID `<id>`: A40 at $<rate>/hr (at most 0.59), cap $0.25, 25 min, 1 solo job, max 2 attempts. GO."
5. **External download:** OK for the 13 models (1.68 GiB) onto the Pod (unless a resumed Pod already has them).
6. **Servers:** you stop PID 9344 and PID 13592 yourself, or you approve that I stop exactly those two.
7. **Stop:** you press Stop in the console afterwards and send the stop time and the billed amounts (today's and this one).

## 4. Exact steps after your message (PowerShell, repo root `C:\Users\DREAMWORLD\Downloads\myprojects\mytrend_AI`)

Variant setup (recommended): use `out/pod_variants`; baseline only: use `out/pod_session` and its `registry.json`. Replace `<...>`; never paste keys.

1. **Claude, free:** set the allowlist ACTIVE for the one file; `py -3.12 scripts/consent_validate.py preflight --mode participant --files <that file>` must say `PREFLIGHT PASS`; `py -3.12 scripts/pod_variants_prepare.py` (idempotent) and `py -3.12 scripts/pod_session.py template` for the approval layout.
2. **Owner:** deploy the Pod; send the values (section 3, item 3 and 4).
3. **Claude:** write the approval file (variants: `out/pod_variants/approval.json`; baseline: `out/pod_session/approval.json`); `py -3.12 scripts/pod_session.py check <that file>` must show "approval OK" and "a new job would be allowed".
4. **Claude:** upload the three helper files with `scripts/pod_transfer.py up ...`, run `fetch_models_sharp.sh` on the Pod: last line must be `FETCH_MODELS_OK 13 files verified into /opt/facefusion/.assets/models` (exact commands: `docs/FIRST_GPU_TEST_CHECKLIST.md` section 4, T+4/T+5).
5. **Claude:** readiness: `$env:TEMPLATES_JSON="out/pod_variants/registry.json"; $env:TEMPLATES_ROOT="out/pod_session/templates"; py -3.12 scripts/pod_session.py preflight` must print `model CRC32 comparison: ON (13 models ...)` and `READY` (use the `out/pod_session` paths for the baseline).
6. **Claude, three terminals:** worker `py -3.12 -m worker.local_server --pod --pod-config out/pod_variants/approval.json --env-file out/pod_variants/worker.variants.env` (baseline: `out/pod_session/approval.json` and `out/pod_session/worker.pod.env`); API `cd web; npm run dev:chain -- --env ../out/pod_variants/api.variants.env`; frontend `cd frontend; $env:VITE_GENERATION_MODE="real"; npm run dev`. The worker must print `listening ... "mode": "pod"`.
7. **Owner:** open http://localhost:5173, sign in, open the card "Private test: movie scene, enhancer 75%" (baseline: "Private test: movie scene (one person)"), choose the photo, tick the 18+ box, Create. Expect 1 to 2 minutes; play and download.
8. **Claude:** check `out\pod_variants\storage\outputs\<job_id>.mp4` with ffprobe (h264, 1080x1920, 25 fps, 182 frames), the ledger (`job_start`, `job_done`, no `cleanup_failed`/`kill_failed`) and `py -3.12 scripts/face_quality_report.py` numbers; report them.
9. **Owner: press Stop** in the console; send the stop time and the billed amount. Look at the video.
10. **Claude, after:** stop my terminals, move the approval file to `approval.used.json` next to it, set the allowlist EXPIRED, write the report and the STATUS entry, and restart the servers you approved.

Abort rules: any `*_ABORTED`, `NOT READY`, `FETCH_MODELS` other than `..._OK 13`, `cleanup_failed`, or doubt about what runs on the Pod: stop and tell me; **press Stop first** if a render may be hanging.

## 5. Better solo template than `drishyam_solo_01`: survey and recommendation (2026-12-03, read-only)

Why look: the first real solo video was below your mark. The survey shows the template itself is the main cause: **the `drishyam_solo_01` face is dark** (median face luma 24 on a 0..255 scale, about 16 % of face pixels crushed to black, strong one-sided warm light, subtitles burned in) and very large (529 px, 2.07 times the swapper's native 256 px), so the swapper has little light to work with and has to enlarge the face a lot.

**What was done:** `scripts/template_face_survey.py` (new, read-only: reads the template videos only, prints numbers, writes nothing; no personal photo, no Pod, no consent) ran FaceFusion's own face detector (`yoloface_8n`, CPU) on 24 evenly spaced frames of every prepared candidate in the private catalogue (`templates/`), and I looked at an 8-frame contact sheet of the finalists (made in my scratch folder, not kept in the repo). Candidate files, frame counts, resolutions and hashes were read with `ffprobe` and `sha256`. Session 2's worktree was only read (its Drishyam cut), never changed.

| Template (all private, prepared) | Frames, size, fps | Frames with exactly 1 face | Face height median / min | Frontal | Face luma | Footage detail at 256 px | Occlusion and other notes |
|---|---|---|---|---|---|---|---|
| `drishyam_solo_01` (current) | 182, 1080x1920, 25 | 24/24 | 529 / 515 px (27 % of height) | 96 % | **24 (dark)** | 115 (grain) | warm side light, half the face in shadow, burned-in subtitles |
| `solo_closeup_talk_1` | same shot as the above (63.9 to 71.3 s of the same trailer, Session 1's cut) | 24/24 | 527 / 514 | 96 % | 20 | 115 | **not an alternative**: identical footage |
| **`m3_ironman_labelled`** | **138, 496x496, 30** | **24/24** | **381 / 332 px (77 % of the frame)** | **100 %** | 52 (face incl. dark hair and goatee; skin well exposed in the frames) | **183 (the sharpest)** | **no hand or object near the face**; glitch-slice rectangles from other scenes in the BACKGROUND (one touches the hair edge, not the face) |
| `m2_nana` (unlabelled) | 135, 720x1280, 25 | 24/24 | 409 / 386 (32 %) | 100 % | 77 (bright, even light) | 16 (soft, about 1 Mbps source) | hands gesture below the chin, one raised hand touches the jaw edge in the first fraction of a second (needs the occlusion mask); logo over the top of the hair |
| `female02_seg030-095` | 65, 1080x1920, 30 | 24/24 | 325 / 318 | 46 % (profile turns) | 125 | 103 | a woman (cross-gender for a male photo), jewellery and veil over forehead and cheek, only 2.2 s |
| `male02_seg150-230` | 80, 1080x1920, 30 | 23/24 (1 frame: a second face) | 401 / 299 | **17 %** (head turned) | 92 | 50 | not frontal |
| `male02_seg040-120` | 80, 1080x1920, 30 | 22/24 | 267 / 225 | 54 % | 105 | 12 | soft, 2 frames without a face |
| `male02_1080` (= `perf_male02_1080_labelled`) | 300, 1080x1920, 30 | 21/24 (3 without a face) | 366 / 198 | 29 % | 103 | n/a | head moves, face lost in 3 frames |
| `clip01_1080` | 300, 1080x1920, 30 | 23/24 | 300 / 250 | 42 % | 40 | 9 | beanie and headphones, flickering light, 23 % of face pixels crushed or clipped |
| `new01_1080_10s_upscaled` | 300, 1080x1920, 30 | 24/24 | 220 / 100 | 46 % | 71 | n/a | face small and varying (steady 0.17), face touches the frame edge in 7 frames |
| `M1_dangal` | 147, 1080x1786, 30 | 4/24 (20 frames show a second face) | 441 / 391 | 33 % | 47 | n/a | a crowd: not solo |
| `ct1/ct2` (audio copies of female02/male02) | 300 | same as female02_1080 / male02_1080 | | | | | duplicates |
| `Video-50577` | 806, 720x1280, 25 | 17/24 | 147 / 66 | 25 % | 72 | n/a | face small, 7 frames without a face (a car scene) |
| `duo_*` | two people | n/a | | | | | not solo |

Hashes (registry vs file): `drishyam_solo_01` `be7cc69d...5a8b` OK; `solo_closeup_talk_1` `88f2cfa2...89a0` OK; **`m3_ironman_labelled` `ff8c3348...ca87` = registry (`worker/templates_gate2a.json`) = file, OK**; `m2_nana` `4a476d22...a53b` = registry (`worker/templates.example.json`) = file, OK. Sources named in the notes are unlicensed third-party footage for every movie template (private technical testing only).

### Recommendation: `m3_ironman_labelled` (one person, 496x496, 138 frames, 30 fps)

Why it is the best fit for your priorities, in your order:
1. **Clear:** the sharpest footage of all candidates at the swapper's working size (detail 183 against 115 for Drishyam, 16 for M2).
2. **Large:** the face is 381 px tall and fills 77 % of the frame, in every sampled frame (steady 0.82), exactly one face in 24 of 24 frames.
3. **Front-facing:** 100 % of sampled frames are near frontal (the head turns only slightly).
4. **Lighting:** the skin is evenly and well exposed in the frames (the Drishyam problem, a dark one-sided shot, is absent); the measured face luma of 52 includes the dark hair and goatee.
5. **Occlusion:** none on the face (no hands, glasses, veil or subtitles); only the background has rectangles from other scenes.
6. **Already prepared and proven:** the AI label is baked (`label_region [307, 425, 174, 56]`), the registry entry exists, hash verified, and this exact template has already been run through the complete worker pipeline on a Pod (Gate 2A, 2026-11-30: submit, worker, FaceFusion, output check, label and metadata verification, store; and again in the movie test with P002 on 2026-11-30, `verify_swap.py` PASS 138/138 with no hand-occlusion mask). It is also the cheapest of the solo options: about 16.6 s of processing in the movie test (Drishyam 26.5 s).

Honest caveats: (a) **it is square, 496x496**, not the 9:16 product format, and small; the result will look like a small clip, so judge face quality, not resolution; (b) the glitch rectangles in the background may leave halos at the hair edge; (c) the footage is unlicensed (private test only); (d) your rating of the earlier M3 output is not in my notes.

**Runner-up, if you need a vertical 9:16 test:** `m2_nana`: bright and frontal and 9:16 at 720p, but its footage is soft (about 1 Mbps), hands move near the face and it has no baked label (a labelled copy would first have to be made with `worker/prep_template.py bake`). I would not choose it first.

### What using `m3_ironman_labelled` would change in the plan (needs your approval; nothing is done)
* A private registry entry for it for the Pod session: `scripts/pod_templates_prepare.py` today stages only the two Drishyam and couch-talk templates, so a small, local, free extension (or a copy of its output) would stage `m3_ironman_labelled` from `templates/gate2a/` into `out/pod_session/` with a private "active" copy and a "Private test: ..." catalog title (the same pattern, same tests). This is the "add a template to the private catalogue" step and is why I did not do it now.
* Everything else stays: the same consent statement for ONE photo (the earlier M3 test used P002), the same Pod, limits, model download and manual Stop. No enhancer variant is needed first; if you want it, the enhancer applies to one-person templates and could be tried on M3 afterwards.
* Cost estimate changes slightly downward: job processing about 17 s instead of 27 s; the session estimate stays about 15 minutes, about $0.15 (an estimate, not a bill).

## 6. One command for the real run: `npm run dev:real` (added 2026-12-03)

`npm run dev:real` (in `web/`, script `web/scripts/dev-real.mjs`) replaces the three manual terminals of `docs/FIRST_GPU_TEST_CHECKLIST.md` step 9. It never starts, stops, pays for or creates a Pod and never reads a photo. It first checks the preconditions, each of which is an OWNER decision, and prints exactly which are BLOCKED; with any blocked it starts NOTHING:

| Gate | PASS when | Today |
|---|---|---|
| files | worker, Pod session configuration and private templates are in place | PASS |
| python | Python 3.9+ | PASS |
| owner approval | `out/pod_session/approval.json` exists, is valid, and the session guard would allow a new job (`pod_session.py check`) | **BLOCKED** (no approval file) |
| photo consent | the allowlist in `CLAUDE.md` is ACTIVE for at least one image (only the participant code is printed) | **BLOCKED** (EXPIRED) |
| sign-in key | `web/.env.local` has the local authentication key | PASS |
| ports 8787, 5173, 8899 | free (the mock/demo API and frontend must be stopped first) | **BLOCKED** (8787 and 5173 are in use by the demo-mode API and the frontend) |
| Pod readiness | `pod_session.py preflight` against the APPROVED Pod prints READY (identity, GPU, 13 models); run automatically unless `--skip-preflight` | not reached |

When every gate passes it starts, in ONE terminal (Ctrl+C stops all three, the Pod is NOT stopped: you press Stop in the RunPod console): the worker in Pod mode (`worker.local_server --pod`, RemotePodRunner over SSH, the allowlist gate re-read on every job), the API with the Pod session settings (`dev-chain.mjs --env out/pod_session/api.pod.env`: SQLite job file and local storage shared with the worker, loopback notifier) and the frontend with `VITE_GENERATION_MODE=real` (without it a real video would be labelled a demo sample). No mock worker, stand-in renderer or sample clip is ever started by it. `npm run dev:real -- --check` runs the gates only; `--set m3` selects the M3 set (`out/pod_m3`). Tests: `web/test/dev_real.test.ts` (8, fixtures only: refuses with no approval and expired consent, neither alone is enough, an expired time limit is refused, a busy port blocks, all-pass starts nothing under `--check`, it is the real path only and cannot touch a Pod).

**The M3 template for the real solo test (registered 2026-12-03 with your approval).** `py -3.12 scripts/pod_templates_prepare.py --m3` validated and staged `m3_ironman_labelled` (the labelled 496x496 close-up: SHA-256 `ff8c3348...ca87` = file = `worker/templates_gate2a.json`, 138 frames, 30 fps, 4.6 s, label region [307, 425, 174, 56], real label finalizer PASS) into its OWN private set `out/pod_m3/` (git-ignored): worker registry, API registry and catalog (title "Private test: close-up scene (one person, square)", active and listed ONLY in this private copy, the restriction note "UNLICENSED third-party footage, private technical test only" on the file and on the entry), and the two env files. `out/pod_session` (the first-test pair) and the tests that read it are unchanged. `npm run dev:local-templates` now shows it too (9 templates: the overlay reads `out/pod_m3`), and **`npm run dev:real -- --set m3`** starts the real stack with this one template. Production-strict review still withholds it. Your statement in chat ("img_rohit.jpg is adult, I approve") is NOTED but NOT acted on: the allowlist in `CLAUDE.md` is unchanged (EXPIRED), no photo was read; consent is activated only in the real-run step, for the exact file, after the Pod exists.

**Exact steps now (after your approvals in section 3):** stop the demo-mode API and frontend; deploy the Pod; send the SSH line, Pod id, Deploy time and rate; I write the approval file and (after your consent statement for ONE photo) activate the allowlist; I fetch the models (your OK); then `npm run dev:real` in `web/`; open http://localhost:5173, sign in, choose the template, upload the authorized photo, create; the job reaches the worker over loopback, the worker uploads the photo and template to the Pod, FaceFusion renders, the MP4 returns over SSH, is verified, labelled and stored, and the app plays and downloads it; you press Stop.

## 7. Run sheet for the FIRST REAL M3 GENERATION (prepared 2026-12-03; nothing in it has been run)

Your limits: **one A40, at most 20 minutes of Pod time, at most $0.20 GPU cost.** At the A40's $0.59/h, 20 minutes is $0.197, so the two limits agree; **the Pod's hourly price must be at most $0.60** (above that, 20 minutes would pass $0.20 and the hard stop would have to be shortened to `floor(0.20 / rate x 3600)` seconds; if the console shows more than $0.60/h, do not deploy and tell me). Limits proved against the real session guard with synthetic fixtures: at $0.59/h a new job is allowed until 15 minutes of Pod time (estimated cost then $0.148) and refused after; the hard stop is at 20 minutes.

**The approval file I will write (the values are fixed now; the Pod fields come from you):** `out/pod_session/approval.json` with `approved_pod_id`, `host`, `port` (your SSH line), `key_path` `C:/Users/DREAMWORLD/.ssh/id_ed25519`, `rate_per_hour` (your price, at most 0.60), `cost_cap_usd` **0.20**, `deploy_epoch` (from your Deploy time), `no_new_job_after_s` **900**, `hard_stop_s` **1200**, `max_jobs` **2** (the job and one retry), `remote_cleanup` true, `note` in your words. It does not exist yet and this preparation did not create it.

**Timeline (T = Deploy time):** T+0 you deploy; T+4 SSH ready; T+5 helper files; T+5 to 8 the 13-model download (1.68 GiB); T+9 readiness; T+10 `npm run dev:real -- --set m3`; T+11 you create the video; about T+13 it is done (processing about 17 s plus transfers); T+15 you press Stop. **Estimated about 15 minutes, about $0.15 (an estimate, not a bill).**

| # | Who | Step and exact command (PowerShell, repo root `C:\Users\DREAMWORLD\Downloads\myprojects\mytrend_AI`) |
|---|---|---|
| 0 | You | Stop your Vite on 5173 (PID 21912 now; Ctrl+C in its terminal). Nothing else is needed: the real command starts its own frontend in real mode. Port 8787 and 8899 are already free |
| 1 | You | Deploy the A40 per `docs/POD_DEPLOY_CHECKLIST.md` (the image `ghcr.io/vinayaksahajanand-cell/mytrend-facefusion-runtime:3.9.2-cuda13.2.1`, `PUBLIC_KEY` set, 30 GB disk, TCP 22, empty start command). Send: the SSH line, Pod id, Deploy time, hourly price, and one message with: "Approved: A40 Pod `<id>`, max 20 minutes, max $0.20, the 13-model download, GO", plus your consent statement for `img_rohit.jpg` (adult, agreed to this private test, not for sharing, publishing, promotion or training) |
| 2 | Me | Write the approval file; `py -3.12 scripts/pod_session.py check` must say "approval OK" and "a new job would be allowed" |
| 3 | Me | Consent, for that ONE file: verify the file's bytes equal the recorded SHA-256 (P003, `0abde6a4...41bd`), set the allowlist ACTIVE for P003 only in `CLAUDE.md` (the owner-approved step I was not allowed to do in the preparation task), `py -3.12 scripts/consent_validate.py preflight --mode participant --files selfies\consent\P003_rohit.jpg` must say `PREFLIGHT PASS` |
| 4 | Me | Helper files: `py -3.12 -I scripts/pod_transfer.py up --host <ip> --port <port> --key $env:USERPROFILE\.ssh\id_ed25519 --to /workspace/lab scripts\pod_experiments\fetch_models_sharp.sh` then the same with `--to /workspace/lab/duo infra_models\facefusion-3.9.2\MANIFEST.sha256 infra_models\facefusion-3.9.2\MANIFEST.crc` |
| 5 | Me | Models: `ssh -i $env:USERPROFILE\.ssh\id_ed25519 -p <port> root@<ip> "bash /workspace/lab/fetch_models_sharp.sh /workspace/lab/duo/MANIFEST.sha256 /workspace/lab/duo/MANIFEST.crc"`: the last line must be `FETCH_MODELS_OK 13 files verified into /opt/facefusion/.assets/models`; anything else: stop |
| 6 | Me | `cd web; npm run dev:real -- --set m3`: every gate PASS (it runs the Pod preflight itself and needs `READY`), then the worker (Pod mode), the API and the frontend start in one terminal |
| 7 | You | http://localhost:5173, register or sign in, the card **"Private test: close-up scene (one person, square)"**, choose `img_rohit.jpg` (the exact file), tick the 18+ box, **Create my video**. The page is the REAL mode (no "Demo mode" note). Wait about 1 to 2 minutes, play, press Download |
| 8 | Me | Verify: `out\pod_m3\storage\outputs\<job_id>.mp4` with `ffprobe -v error -show_entries stream=codec_name,width,height,r_frame_rate,nb_read_frames -count_frames -of csv=p=0` (expect h264, 496x496, 30/1, 138 frames); `out\pod_session\ledger.jsonl` has `job_start` then `job_done` and no `cleanup_failed` or `kill_failed`; the job row is `completed`; and `py -3.12 scripts/face_quality_report.py` numbers |
| 9 | You | **Press Stop** in the RunPod console; send the stop time and the billed amount. If anything hangs or fails: press Stop first, then tell me |
| 10 | Me | Stop the three local processes (Ctrl+C), move the approval file to `approval.used.json`, set the allowlist EXPIRED, write the report |

**What is ready today (checked just now):** the M3 set `out/pod_m3` (hash = registry = file, active, no enhancer, mask box, label region [307, 425, 174, 56]); the 13 local models (13/13 match the manifest); the image (local id equals the recorded digest); the SSH key pair; the helper scripts; the real command with its gates; ports 8787 and 8899 free. **What remains (all yours):** the approval and the Pod, the consent statement and its activation, the model download OK, and stopping your Vite on 5173. **Not verified until the Pod exists:** SSH to the Pod, the model fetch, the Pod preflight, FaceFusion on a real M3 job (the earlier M3 test ran with a different photo through older scripts), the transfer speed, and the billed amount.
