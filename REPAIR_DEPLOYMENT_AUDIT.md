# Repair deployment audit (read-only), 2026-12-23

Session 3. Nothing was changed, built, pushed, deployed, started or paid. Sessions 1 and 2 were not touched.
Labels used below: **VERIFIED** (I checked it myself, evidence named), **RECORD** (taken from a project note or owner statement; I could not re-check it), **UNVERIFIED / UNKNOWN** (not checkable from here).

## 0. Short answer

| Question | Answer |
|---|---|
| Is the two-frame (pad) repair in the code? | **VERIFIED yes**, commit `4b18806`, on `release/stable`. **Not on `main`.** |
| Is it inside the deployed image? | **VERIFIED yes** in `proud-nod-test-20261223a` and in the previous `serverless-assets-20261222` (same `repair.py` bytes). |
| Is it switched on at runtime? | **UNKNOWN.** No image bakes the flags, `health` does not show them, and I have no read access to the RunPod console. |
| Did a real generation ever confirm it? | One-frame repair: **yes** (2026-12-18, image `…20261218a`). Two-frame pad: **no record of it ever running on a GPU.** |
| Is it relevant to the duo failure you uploaded? | **No** (see section 5 and `DUO_FAILURE_DIAGNOSIS.md`): all 245 frames have 2 faces, so the repair finds nothing to repair even if it is on. |

## 1. Terms (do not mix them up)

| Name | What it is | Default | Notes |
|---|---|---|---|
| `OUTPUT_REPAIR_FRAMES` | **Master switch** of the repair. Replaces ONE isolated frame that lost a face by the motion-compensated middle of its neighbours (ffmpeg `minterpolate`). | off (only exactly `1` turns it on) | Hook in `worker/core.py` before the output check. |
| `OUTPUT_REPAIR_PAD_AFTER` | **Sub-option = the "two-frame" repair.** After a repair fired on frame k, also replace frame k+1, built as a pair from k-1 and k+2. | off (only exactly `1`) | **Read only when `OUTPUT_REPAIR_FRAMES=1`**; with the master switch off it is ignored. It never repairs on its own. |
| `OUTPUT_REPAIR_MAX_FRAMES` | most frames one job may repair | 3 (range 1-5) | padded frames count against it |
| `COUNT_FACES_PROVIDERS` / `COUNT_FACES_SCRIPT` | the face counter the repair uses | `cuda` / `/opt/mytrend/count_faces.py` | |

Source: `git show 7585b27:worker/serverless.py` lines 148-152 and `docs/FEATURE_FLAGS.md` lines 24-28. A wrong value (for example `yes`) makes the config loader raise (tests `worker/tests/test_repair.py` lines 716-722), it is not silently ignored.

**What triggers a repair (this is why it often does nothing):** the FaceFusion face counter counts faces in every output frame; a frame is "bad" only if the output has **fewer faces than the template on that frame**. Only **isolated** bad frames are fixed (not a run of 2+, not the first/last frame); more than 3 fixes, or more than 12 suspicious frames, and it touches nothing; and it is skipped when less than 45 s of the job time is left (`worker/repair.py` header, `docs/FRAME_REPAIR.md` lines 13 and 21).

## 2. Check 1, the code (VERIFIED)

| Item | Evidence |
|---|---|
| Implementation | `worker/repair.py` (482 lines), `scripts/count_faces.py` (101 lines), hook in `worker/core.py`, config in `worker/serverless.py`, 778 lines of tests |
| Commit | **`4b18806`**, 2026-12-21 17:15 IST, "Worker: optional one-frame repair of an isolated bad frame (off by default)". It already contains `pad_after` (`git log -S"OUTPUT_REPAIR_PAD_AFTER"` finds only this commit). |
| Docs commit | `b8aa4c5` "Docs: FRAME_REPAIR.md" (branch `feature/frame-repair`) |
| Branches containing `4b18806` | `feature/frame-repair`, `release/stable`, `feature/build-script-stages`, `feature/lazy-fetch-on-stable`, `feature/model-layer-xseg-many`, `feature/stage2-quality` |
| Reached `release/stable` by | merge `f5852db` (feature/frame-repair), later `7585b27` (lazy fetch merge) = current head |
| `main` (`7e58837`) | **does NOT contain it** (`git grep PAD_AFTER HEAD -- worker/` is empty). The main checkout has an uncommitted/untracked copy of `worker/repair.py`, `scripts/count_faces.py`, `worker/tests/test_repair.py`; images are not built from it. **Any image built from `main` would silently drop the repair.** |
| Where the pad logic is | `plan_pads()` and `FfmpegSplicer.splice(... pads=)` in `worker/repair.py`; `RepairConfig.pad_after` default `0` |

## 3. Check 2, image and deployment

### 3.1 Images (VERIFIED: `docker image inspect`, `sha256sum`/`grep` inside a local copy with `--network=none`, registry digests read with `docker buildx imagetools inspect`)

| Tag (ghcr.io/vinayaksahajanand-cell/mytrend-worker:…) | Digest | Revision label | repair.py | `OUTPUT_REPAIR_PAD_AFTER` in serverless.py | lazy fetch |
|---|---|---|---|---|---|
| `proud-nod-test-20261216a` | `sha256:78b1ed15bac1…` (local id) | none | **absent** | no | no |
| `proud-nod-test-20261218b` | `sha256:3257c02612c7d9c66191c0f887067412af59359121815fc9ae47588bfa0e88c2` | none | present | yes | no |
| `proud-nod-test-20261218c` | `sha256:2464a13105be7bed782efd479964c4486a20ea806992428c5dabd0be9115344e` | none | present (older LF copy) | yes | yes |
| `serverless-assets-20261222` | `sha256:5cb218e9793982fb9b133505ec98668ab2a6155e95dba5683847b6fcb3e6b3d5` | none | present, **same bytes as 20261223a** | yes | **no** |
| **`proud-nod-test-20261223a`** | **`sha256:d1acd0f40a9728cf8a03ceedbd405b9fa5be7aa38b0ecb0535c2749a93e07513`** | `7585b270b023e975b953bb077f74730a25f8963f` | present | yes | yes |

- The registry digests of `20261223a` and `serverless-assets-20261222` equal the local image ids (read from GHCR today).
- **Image = commit:** the files in `20261223a` (`repair.py`, `serverless.py`, `core.py`, `template_sync.py`, `count_faces.py`) equal the blobs of `7585b27` **after removing carriage returns**. Every line in the image copies has a CR (Windows checkout, `repair.py` 482 CR bytes). Python accepts this and the health check passed; I only record it. The counter script sits at `/opt/mytrend/count_faces.py`, which is where the code looks (`COUNT_FACES_SCRIPT` default); ffmpeg 6.1.1 with the `minterpolate` filter is present.
- **Environment baked into the images: none** of the four images defines any `OUTPUT_REPAIR_*`, `COUNT_FACES_*` or `TEMPLATES_FETCH` variable (`Config.Env` inspected). So at runtime the flags exist **only if they are set on the RunPod endpoint**. A selected image does not prove the flags.

### 3.2 What the endpoint runs and with which values

| Item | Status | Basis |
|---|---|---|
| Current endpoint image | **UNVERIFIED.** RECORD: owner screenshot 2026-12-23 shows `proud-nod-test-20261223a`; a health check then returned `template_sync.mode = lazy`, which only this image can produce. Previous image per owner: `serverless-assets-20261222`. | project notes (not re-checkable here) |
| Which image processed the job you uploaded | **UNKNOWN.** The file's metadata has `created_utc 2026-12-23T05:42:23Z`, `job_id f32c0b1452da74ff86e34530`, `source_template rk_raining`, and **no image revision**. Both candidate images contain identical repair code. | `ffprobe` |
| `OUTPUT_REPAIR_FRAMES` value | **UNKNOWN.** | not exposed (see below) |
| `OUTPUT_REPAIR_PAD_AFTER` value | **UNKNOWN.** | same |
| Last recorded values | RECORD: owner set both to `1` in Release #29 on 2026-12-18 (image 18b); Release #30 changed only image + added `TEMPLATES_FETCH=lazy` and "before #30 the endpoint ran 18b with both flags". | `out/repair_gpu_test/RUNSHEET.md` §14a, project notes |
| Did variables survive later image changes? | **Probably, not proven.** `TEMPLATES_FETCH=lazy` (added 12-18) was still present on 12-23 when the image changed (the old image ignored it), so variables did survive at least two image switches. The repair variables were not looked at after 12-18. | project notes |

**Why I cannot read the values:** `Worker.health()` returns `ok`, `job_store`, `templates`, `models_checked`, `job_counts`, `template_sync`, `gpu`, `onnxruntime`, `startup_seconds` and nothing about repair (`git show 7585b27:worker/serverless.py` lines 338-357; 0 mentions of repair). The RunPod console is the only source, and reading it through the API would expose database and storage secrets, so I did not try.

**The runtime log is not proof of "off" either.** The worker logs `frame repair status=…` only for `repaired`, `reverted` and `error`; `clean` and `skipped` are silent (`worker/core.py` lines 196-206). The status summary goes into the per-job cost log, which lives inside the container and is lost when the worker stops. So **no log line does not mean the flag is off.**

### 3.3 Has a real generation confirmed it?

| Path | Evidence | Verdict |
|---|---|---|
| One-frame repair | 2026-12-18, one real GPU render of `rk_sunset_hug` on image `…20261218a` with `OUTPUT_REPAIR_FRAMES=1`: worker log `frame repair status=repaired frames=[172]` seen in the owner's screenshots; frame 172 differs by 40.7 dB, the other 244 frames 51.3 dB; cost $0.09 (balance 3.89 → 3.80); about +27.5 s upper bound. | RECORD: **confirmed on a GPU, one template, one glitch** |
| Pad (two-frame) | Local CPU test only (`out/facefusion_quality_v12/`: option off = byte-identical to the one-frame repair, option on = frames 172 and 173 both clean by eye). The GPU confirming render was prepared (`RUNSHEET.md` §14) with "GO: NOT YET GIVEN"; I found **no result file** for it (`out/repair_render_pad.mp4` does not exist) | **no record of it ever running on a GPU** |
| Image `20261223a` | Health check only (no render recorded in the project files) | **repair never exercised on this image** |

## 4. Exact missing integration or configuration

1. **Code integration: nothing missing for the image.** `release/stable` has it and both recent images contain it.
2. **`main` is missing it.** Anything built from `main` loses the repair. (Not a bug today; a trap.)
3. **Configuration: cannot be confirmed.** What must be true on the endpoint for the pad repair to act: `OUTPUT_REPAIR_FRAMES=1` **and** `OUTPUT_REPAIR_PAD_AFTER=1`, `COUNT_FACES_PROVIDERS` unset or `cuda`, and a job timeout with at least 45 s spare (the repair is skipped otherwise; the 2026-12-14 notes say the timeout was raised to 420 s).
4. **No visibility.** There is no way to see the flags without the console. A cheap fix would be to add the repair settings to the `health` output (code change + new image + approvals; **proposal only**).

## 5. Is the two-frame repair relevant to the failure you uploaded?

**No.** Measured on the uploaded file (details in `DUO_FAILURE_DIAGNOSIS.md`): the image's own face counter finds **exactly 2 faces on all 245 frames** (full count, score 0.5, plus an independent every-8th-frame run with 0 disagreements). The repair acts only on frames with fewer faces than the template, so it finds zero candidates and reports `clean`, whether it is on or off. The visible defect is a sustained stretch of male facial hair on her face with both faces detected, which the repair documentation itself lists as outside its scope (`docs/FRAME_REPAIR.md` line 13: "does not help a run of bad frames … and does not fix a problem that affects the whole kiss").

## 6. Smallest safe next step (free, read-only, no paid action)

You open the RunPod endpoint **Manage → Edit endpoint → Environment variables** and **Releases** and send me only: the container image tag, and the **names and values** of `OUTPUT_REPAIR_FRAMES`, `OUTPUT_REPAIR_PAD_AFTER`, `COUNT_FACES_PROVIDERS` and `JOB_TIMEOUT_S` (or "not present"). Do not send any other variable (database and storage keys are in the same list). That closes the one open item of this audit without any change.

## 7. Could not be verified

- Endpoint image and every environment value (no console access; not exposed by `health`).
- Which image produced the uploaded job.
- Whether the pad option has ever run on a GPU (only a missing record, not proof of absence).
- Whether the current live registry still matches the 2026-12-18 snapshot used in `DUO_FAILURE_DIAGNOSIS.md`.
- The GPU time cost of the repair on a clean job (`UNKNOWN` in the project notes).

## 8. Commands used (all read-only)

```
git branch -a --contains 4b18806 ; git grep -n PAD_AFTER 7585b27 -- worker/ ; git show --stat 4b18806
docker image inspect <tag> ; docker run --rm --pull=never --network=none --entrypoint sh <image> -c 'sha256sum …; tr -d "\r" < f | sha256sum'
docker buildx imagetools inspect ghcr.io/vinayaksahajanand-cell/mytrend-worker:<tag>
ffprobe -show_entries format_tags <the uploaded video>
```
