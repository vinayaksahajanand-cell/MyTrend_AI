# Duo failure diagnosis: the uploaded 245-frame video, 2026-12-23

Session 3, read-only. The video was only read (ffprobe/ffmpeg decode, sha256); it was not changed, moved or re-encoded.
No photo was available to me. **I make no identity claim, I did not identify anyone, and I cannot say whether either face matches its reference photo.**
Labels: **MEASURED** (a number from a tool run, command in section 7), **VISUAL** (my own judgement of thumbnails, not a metric), **HYPOTHESIS**, **UNKNOWN**.

## 1. The subject

| Item | Value |
|---|---|
| File | `C:\Users\DREAMWORLD\Downloads\mytrend-f32c0b1452da74ff86e34530.mp4` (30,198,148 bytes, written 2026-12-23 11:15) |
| SHA-256 | `14343d0f592fba5c6447cdc88c6e992b465505c9754e0345549b3cdc3e3a4f40` |
| Format | h264, 768x1344, 24 fps, **245 frames**, 10.208 s, yuv420p, bt709/tv, AAC audio |
| Embedded provenance | `source_template = rk_raining`, `job_id = f32c0b1452da74ff86e34530`, `created_utc = 2026-12-23T05:42:23Z`, `ai_generated = true`, `generator = Mytrend_AI` (no image revision, no repair info) |
| Template match | MEASURED: SSIM 0.903 over the first 60 frames against the local source `out/dev_admin_originals/rk_duo_slow_dance_kiss.mp4` (sha `ed8015d14bbd…`); every other local candidate is 0.17 or lower. This SHA is the live registry id **`rk_raining`** ("Raining"). |
| Live registry entry (snapshot 2026-12-18 12:09, `out/batch_quality/in/registry_live.json`, 5 days old) | `frames 245` (labelled copy; the source has 243), 768x1344, 24 fps, `mask: occlusion`, `faces: 2`, `active: true`, label region `[477,1237,268,84]`; **no `face_slots`, no `detector_score`, no enhancer, no parts**. Current live values: UNVERIFIED. |

**Name trap.** Two different clips are named "slow_dance_kiss" locally: sha `ed8015d1…` (768x1344, 24 fps, 243 frames = this template) and sha `cbb856de…` / `dc290f09…` (720x1280, 30 fps, 294 frames). The earlier measurements called "slow_dance_kiss" (`docs/DUO_TEMPLATES.md` §7.1: right person kept 50 %, 5 % wrong swaps; `out/slot_check/shot_plan`: 11 % "safe", crop offset) were made on the **294-frame clip**. **They do not transfer to this video.**

## 2. What I measured

| # | Measurement | Result |
|---|---|---|
| M1 | FaceFusion's own face counter (`/opt/mytrend/count_faces.py` in image `proud-nod-test-20261223a`, CPU, `--network=none`, video mounted read-only, score 0.5 = the default the worker uses for a template without `detector_score`), **every frame** | **245 of 245 frames have exactly 2 faces.** 0 frames with fewer, 0 with more. |
| M2 | Same counter, independent run on every 8th frame (31 frames) | 2 faces on all 31; **0 disagreements** with M1 |
| M3 | Frame-to-frame change of the render divided by the template's own (192x336 gray, aligned offset 0) | median ratio **1.01**; only frames 1-2 exceed 2x. **No flicker, no spike, no jump.** |
| M4 | Template count for the same score | not obtained (stopped after 40 min under CPU contention); not needed for the result, because no output frame has fewer than 2 faces |

## 3. What I saw (VISUAL; thumbnails about 330 px wide, my judgement, no dark-pixel metric computed)

Sheets are in the session scratchpad (temporary; commands in section 7): `…\scratchpad\diag\render_A_0_88.png`, `render_zoom_96_156.png`, `template_zoom_96_156.png`, `render_B_160_237.png`.

| Frames (sampled) | Her face in the render | The template at the same frames |
|---|---|---|
| 0-88, every 8th (12) | no visible defect (frame 48 looks a little pale) | clean |
| 96-156, every 4th (16) | **male-type facial hair on her face on most of them**: dark moustache and chin stubble, a grey patch on the chin, heavier brows. **Strong on 112-140** (8 sampled frames), milder on 96-108 and 144-156. | **clean, no facial hair on her** |
| 160-237, every 7th (12) | intermittent: heavy dark brow or lip shadow at about 174, 181, 223 and a clear moustache at about 209; the other sampled frames look clean | clean |

So the defect is a **block of at least about 60 consecutive frames (96-156) inside the kiss, plus intermittent patches afterwards**. It is not one frame.

## 4. Classification

| Failure type | Verdict | Evidence |
|---|---|---|
| **Isolated frame corruption** | **No** | defect persists across 96-156; M3 shows no spike |
| **Face loss / detection failure** (the thing the repair looks for) | **No** | M1, M2: 2 faces on every frame |
| **Temporal failure** (flicker, jump, lag) | **No** | M3 |
| **Identity-selection failure** (a photo placed on the wrong person) | **UNDETERMINED** | needs the two photographs and the intermediate pass-1 video (the worker does not keep it). What the video does show: where the template woman has no facial hair, the render puts male-type hair on her. That has to come from a male face or its texture landing on her, but **which pass, and whose photo, I cannot tell**. |
| **Crop contamination** (the swapper's crop straddles both faces, so the paste lands on the partner) | **Most consistent (HYPOTHESIS)** | the Session 2 CPU preflight for this template (`TEMPLATE_TEST_MATRIX.csv`, row `rk_raining`): mouth contact on 201 frames, landmark coincidence below 0.25 on 71 scanned frames, hand occlusion not measured. Landmark coincidence below 0.25 is the same condition that, on `rk_we_one` and `rk_london_kiss`, made the swap crop cover the other face (we_one: crop centre +0.43 box widths toward the partner, 0.86 of the paste footprint on her; london frame 8: 22 px, 0.14 face widths). **Not measured on this clip.** |
| **Mask / compositing failure** | **Contributing, cannot be separated from the previous row** | the live mask is `occlusion` (xseg_1 + box). FaceFusion 3.9.2 does not clip the paste to the target face's own box (`paste_back` clips only to the frame), and the occlusion model removes obstructions, it does not keep a paste inside one person. The grey chin patch with a hard edge fits a pasted crop. |

**Conclusion: a sustained duo-contact failure during the kiss, with both faces detected and a smooth timeline. Not an isolated corrupt frame.**

## 5. Why users may not see an improvement from the repair

1. The repair only fixes isolated frames whose **face count drops** (`docs/FRAME_REPAIR.md` line 13 says it does not help runs or whole-kiss problems). Here the count never drops (M1).
2. Even with both flags on, `repair()` would count 0 candidates and end as `clean`, which is silent in the log.
3. This template has **no recorded GPU validation**: Session 2's matrix says `baseline_render_evidence: none`, `assessment_status: GPU VALIDATION PENDING`, `gpu_priority 4`, while the registry snapshot shows it active.
4. The settings that improved `rk_sunset_hug` (position selection, detector 0.15, occlusion, the repair) were applied to that template only; this one shows default selection (no slots) and the default detector score in the snapshot.
5. Whether the repair flags are even on is UNKNOWN (see `REPAIR_DEPLOYMENT_AUDIT.md`).

## 6. Recommended solution for sustained duo close-ups (separate from the repair)

**Step 0, free, CPU, no photos, needs your go-ahead (I stopped as instructed):** replay this template with the worker's own two-pass command and **template-derived stand-in faces** (the method already used for `rk_we_one` and `rk_london_kiss` in `out/slot_check/`), on the kiss window 90-160, comparing three settings: (a) as published (reference, defaults), (b) position left/right, (c) position + detector 0.15. Measure where the paste lands (share of the footprint on the partner) and the face count. This decides, with numbers, between the two cases below, without touching a photo or a GPU.

- **Case A, the selection is the cause** (settings (b) or (c) remove the contamination): fix it per template in the admin (slots, detector score), no new image, then **one** confirming GPU render under a cap. This is the cheap path and the one that worked for `rk_sunset_hug`.
- **Case B, the geometry is the cause** (the paste lands on her under every setting, as on `rk_we_one`): no setting will fix it, and earlier tests ruled out the shortcuts (own-face clipping alone, box clipping, other masks, the contact pack, one-frame repair, cutting around bad frames; see `out/slot_check/*_report.md` and `docs/FRAME_REPAIR.md`). The structural answer is the one in my previous report: an **offline two-person tracker** (identity kept through contact), **each person rendered independently** on the original clip with the crop re-centred on their own face, and a **matte clipped to their own tracked face** when composited. That is a new component in a new directory and does not touch Sessions 1 or 2.
- **Until one of them is proven:** treat `rk_raining` as "not validated for sale" (a product decision for you: hide it or keep it knowingly), because the defect is visible to any customer in the middle third of the clip.

**Consent note (CLAUDE.md):** this is a kissing template. Any new render with real photos needs each depicted person's own adult and agreement statement for that specific render; the existing P008/P009 statements cover only the 2026-12-15 `rk_duo_sunset_hug_kiss` test. The stand-in test in Step 0 uses no photo.

## 7. Reproduce (read-only)

```
ffprobe -v error -count_frames -select_streams v:0 -show_entries stream=width,height,r_frame_rate,nb_read_frames <video>
ffprobe -v error -show_entries format_tags -of json <video>
docker run --rm --pull=never --network=none -w /opt/facefusion -v <video>:/in/render.mp4:ro -v <outdir>:/out \
  --entrypoint /opt/ffenv/bin/python ghcr.io/vinayaksahajanand-cell/mytrend-worker:proud-nod-test-20261223a \
  /opt/mytrend/count_faces.py /in/render.mp4 --out /out/render_050.json --score 0.5 --providers cpu
ffmpeg -i <video> -vf "select='between(n,96,159)*not(mod(n-96,4))',crop=560:420:208:330,scale=336:252,tile=4x4" -frames:v 1 sheet.png
```
Count results: `…\scratchpad\diag\counts\render_050.json` (all 245 frames) and `render_050_s8.json`.

## 8. Limits

- No photos: identity, "wrong person" and photo-to-person assignment are not assessed.
- The visual findings are from about 40 sampled frames at thumbnail scale, judged by me; no per-frame leak metric was computed.
- Render frame n corresponds to source frame about n-2 (labelled copy 245 vs source 243; inferred from the frame counts, not checked).
- The registry snapshot is 5 days old; the template's current live settings are UNVERIFIED.
- The full CPU count was slowed by other containers on this PC (not mine); I stopped only my own two containers (`s3_count_*`).
