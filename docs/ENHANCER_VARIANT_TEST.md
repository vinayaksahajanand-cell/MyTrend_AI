# Solo enhancer variant test (prepared 2026-12-03)

Why: the first real GPU test passed, but the SOLO video (P002 on `drishyam_solo_01`) was below the quality mark. Measured on that output (numbers only, `scripts/face_quality_report.py`): the template face is about 389 x 526 px, far above the swapper's native 256 px; the output keeps 0.97 of the template's edge energy but only **0.88 of its fine detail** (detail ratio, per-frame range 0.79 to 0.94; verdict SOFT), while the background control is 1.02 (the encode is not the cause). The duo faces (about 169 x 235 px) keep 1.00. So the swapper-only pipeline loses detail on a large face.

Fix under test: an optional per-template face enhancer (`gfpgan_1.4`, already one of the 13 verified models) with a blend strength. **Nothing in this document has been run on a Pod.** No Pod, SSH, photo, consent activation or spend happened while preparing it.

## 1. What was built (local, free)

| Piece | Where |
|---|---|
| Registry key `"enhancer": {"model": "gfpgan_1.4", "blend": 1-100}` on a ONE-person template (two-person templates refuse it: never run on a Pod); absent = swapper only, the command is byte-for-byte the old one | `worker/config.py` (`Enhancer`), `worker/templates.py`, `worker/runner.py` (`RunSpec.enhancer`), `worker/core.py` |
| The proven FaceFusion flags, added only when set: `--processors face_swapper face_enhancer ... --face-enhancer-model gfpgan_1.4 --face-enhancer-blend N` (the ones used on the Pod in the earlier sessions, blend 80 then) | `worker/runner.py` |
| `gfpgan_1.4` (and its `.hash`) becomes a required model when any active template uses an enhancer; readiness, the Pod check and `pod_session.py preflight` (with its CRC comparison) all follow | `worker/models.py` (`required_for(..., enhancer_models)`, `required_for_registry`), `worker/remote_pod.py`, `worker/serverless.py` (one line), `scripts/pod_session.py` |
| Variant configuration: baseline `drishyam_solo_01` plus `drishyam_solo_01_e50`, `_e75`, `_e100`, all on the SAME video file; own job queue and storage; titles "Private test: movie scene, enhancer N%" | `scripts/pod_variants_prepare.py` -> `out/pod_variants/` (git-ignored) |
| Driver for several solo variants in one session (`SOLO_IDS`, `SKIP_DUO=1`) | `frontend/test/e2e_gpu_run.mjs` |
| Numbers per variant: detail ratio (target about 1.00), edge ratio (not above 1.10), background control, per-frame min to max, verdict SOFT / CLOSE / OVER-SHARP | `scripts/face_quality_report.py` |
| Blind A/B/C/D videos and a rating sheet (key kept apart) | existing `scripts/sharp_measure.py ratesheet` |

Verified locally: 16 new tests (`worker/tests/test_enhancer.py`: validation, exact commands with and without the enhancer, registry, model requirements, the worker core, the Pod runner and readiness), 3 for the measurement script, 3 web tests (the API ignores the key and lists the variants; the strict review withholds them), the driver loop on the stand-in chain, and `pod_variants_prepare.py` (all checks PASS).

## 2. Approvals needed at the start (one message)

1. **Consent, solo only:** "Use `P002_virat.jpg` for the solo enhancer test. The person shown is 18 or older and has agreed to this private technical test. Not for sharing, publishing, promotion or training." Claude then sets the allowlist ACTIVE for P002 alone (the P003 line is removed for this activation) and checks it with the gate. The duo is not part of this test.
2. **The Pod** (a new deploy per `docs/POD_DEPLOY_CHECKLIST.md`, or the stopped Pod resumed: its models are then probably still there, the readiness check decides): SSH line, Pod ID, start time, rate (at most $0.59/h).
3. **Limits:** cap $0.25, hard stop 25 minutes, at most 5 render attempts (3 variants + 2 retries). The models are already verified on a resumed Pod; on a new Pod the 13-model download (1.68 GiB) is part of this approval.
4. **Servers:** ports 8787 / 5173 / 8899 must be free (nothing is running now).
5. **Stopping:** you press Stop (the API key answers 401).

## 3. Steps and commands (PowerShell, repo root; T+ from the Pod start)

| T+ | Step | Command |
|---|---|---|
| 0 | Owner starts the Pod and sends the values of section 2 | |
| 4 | Approval file for this session (limits as in section 2, `max_jobs` 5, `no_new_job_after_s` 1200, `hard_stop_s` 1500, `remote_cleanup` true) | write `out\pod_variants\approval.json`; `py -3.12 scripts/pod_session.py check out\pod_variants\approval.json` |
| 4 | New Pod only: helper files and the model fetch (as in `docs/FIRST_GPU_TEST_CHECKLIST.md` section 4) | `pod_transfer.py up ...` (3 files), then `ssh ... fetch_models_sharp.sh ...` -> `FETCH_MODELS_OK 13` |
| 6 | Readiness (includes the CRC of `gfpgan_1.4`) | `$env:TEMPLATES_JSON="out/pod_variants/registry.json"; $env:TEMPLATES_ROOT="out/pod_session/templates"; py -3.12 scripts/pod_session.py preflight out\pod_variants\approval.json` -> `READY` |
| 7 | Worker (terminal 1) | `py -3.12 -m worker.local_server --pod --pod-config out/pod_variants/approval.json --env-file out/pod_variants/worker.variants.env` |
| 7 | API (terminal 2) | `cd web; npm run dev:chain -- --env ../out/pod_variants/api.variants.env` |
| 7 | Frontend (terminal 3) | `cd frontend; $env:VITE_GENERATION_MODE="real"; npm run dev` |
| 8 | The three variants, one after the other, through the real frontend (about 1.5 to 2 min each) | `cd frontend; $env:SOLO_IDS="drishyam_solo_01_e50,drishyam_solo_01_e75,drishyam_solo_01_e100"; $env:SKIP_DUO="1"; $env:RESULT_DIR="C:/Users/DREAMWORLD/Downloads/myprojects/mytrend_AI/out/pod_variants/results"; node test/e2e_gpu_run.mjs` |
| 15 | Owner presses **Stop** | |
| after | Numbers (CPU, free) | `.venv_identity\Scripts\python.exe -I scripts\face_quality_report.py --template out\pod_session\templates\drishyam_solo_01_s1_labelled.mp4 --csv out\pod_variants\quality.csv BASELINE=out\pod_session\results\solo_drishyam_solo_01.mp4 E50=out\pod_variants\results\solo_drishyam_solo_01_e50.mp4 E75=out\pod_variants\results\solo_drishyam_solo_01_e75.mp4 E100=out\pod_variants\results\solo_drishyam_solo_01_e100.mp4` |
| after | Blind videos for the owner (letters shuffled, key apart) | `py -3.12 -I scripts/sharp_measure.py ratesheet --out-dir out\pod_variants\blind BASELINE=out\pod_session\results\solo_drishyam_solo_01.mp4 E50=... E75=... E100=...` |
| after | Close: stop my processes, `Move-Item out\pod_variants\approval.json out\pod_variants\approval.used.json`, allowlist EXPIRED, report, STATUS | |

## 4. What decides the winner

* **Numbers:** detail ratio closest to 1.00 and inside about 0.95 to 1.10, edge ratio not above 1.10, background control near 1.0; a variant whose per-frame detail maximum is far above 1.15 is over-sharpening some frames (the earlier diagnosis found the enhancer over-sharpens blurred frames: if every variant does, the next step is the per-frame adaptive blend already built in `scripts/adaptive_blend.py`).
* **Your eyes:** rate the blind videos A to D (sharpness, natural look, likeness, stability). The numbers do not replace this.
* **Adopt:** put `"enhancer": {"blend": N}` on the large-face template in the real registry (no code change); small-face templates and the duo stay swapper-only.

## 5. Estimated cost (ESTIMATES, A40 at $0.59/h = $0.00983 per minute)

Processing with the enhancer is expected at roughly twice the swapper-only time (earlier sessions: about 2x; the solo took 26.5 s processing and 69.9 s job wall without it, of which 41 s was start-up, transfer and check), so about 55 s processing and 100 to 110 s per variant (UNKNOWN until run).

| Phase | Minutes |
|---|---|
| Start / boot to SSH ready | 3 to 4 |
| Helper files, model fetch (new Pod only; about 0 to 2 on a resumed Pod), readiness | 2 to 3 |
| Three variants | 5.5 to 6.5 |
| Review and Stop | 1 to 2 |
| **Total** | **about 13 to 16, about $0.13 to $0.16 (range $0.12 to $0.22)** |

Bounded by the cap $0.25, no new job after T+20 min, hard stop T+25 min, at most 5 render attempts. The billed amount is UNKNOWN until the console shows it.

## 6. Open points

* The enhancer inside the RemotePodRunner has never run on a real Pod; the FaceFusion flags have (earlier sessions).
* A two-person enhancer is not supported and not tested.
* Shared code changed in Session 1's tree only (`config.py`, `templates.py`, `runner.py`, `core.py`, `models.py`, one line of `serverless.py`); Session 2's worktree holds identical copies of all but `serverless.py` and `template_sync.py`, so merging Session 2 later should need at most a trivial resolution at that one `serverless.py` line.
* Consent: the allowlist is EXPIRED; nothing can run until the owner's statement of section 2.
