# Face sharpness test plan (PLAN ONLY, 2026-11-28)

**Status: planning only. Nothing is approved to run.** No Pod, no GPU, no upload, no download, no render, no change to the pipeline or any config. (est.) = estimate, not measured. All FaceFusion facts below were read from the pinned source (commit `decc6c9d`), from `notes/facefusion_flags.txt`, or from our own logs.

## 1. Current configuration (checked, not assumed)
Commands that actually ran (`notes/extra1_logs/cmd_*.txt`, `notes/session6_logs/cmd_*.txt`), "Config B":
`--processors face_swapper face_enhancer --face-swapper-model hyperswap_1a_256 --face-enhancer-model gfpgan_1.4 --face-enhancer-blend 80 --face-selector-mode one --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90`

Corrections to what was assumed:
- **Pixel boost is NOT 512 in the baseline.** No `--face-swapper-pixel-boost` flag was passed, so the baseline uses FaceFusion's default (the model's own size, 256x256 for this model). 512x512 was used only in the Session 6 **E3** variants (selfie6, selfie17).
- "Pixel boost 512 gave almost no improvement" rests on **machine metrics only** (sharpness ratio 1.093 to 1.097 and 1.081 to 1.085; time +2 to +3%; GPU memory +1.8 to +2.5 GiB, i.e. +1,796 and +2,566 MiB). **No human rating exists** for E3 or E1 yet.
- Enhancer weight (`--face-enhancer-weight`, default 0.5) and swapper weight were left at their defaults in every run. `configs/` is empty; there is no config file.
- FaceFusion 3.9.2, `hyperswap_1a_256`, `gfpgan_1.4` blend 80 are confirmed as the active settings.

## 2. Findings that shape this plan
1. **The extra1 target face is tiny: about 87x107 px** (median detector box, 716x1274 frame). Our other templates have faces 211 to 346 px wide (`female02` 239x318, `male02` 284x358, `male02_seg150-230` 346x412, `new01` 167x226). A 90 px face cannot look sharp whatever the settings are. This is the leading suspect for the extra1 result, not yet proven.
2. **Pixel boost is tiling, not a higher-resolution swapper.** The crop is cut into (size/256)^2 tiles, each swapped by the same 256-px model: 512 = 4 tiles, 768 = 9, 1024 = 16 per face (pinned source `face_swapper/core.py`). That explains the small effect of 512; tile seams are a possible side effect at higher values.
3. **The source photo does not supply texture.** For the `hyperswap` models the swapper receives only an identity embedding (`prepare_source_embedding`); only `blendswap` and `uniface` use source pixels. So source sharpness matters little for sharpness (it matters for identity). *This corrects my earlier statement that the source photo was "probably the biggest lever".*
4. **The existing sharpness metric cannot see a 90 px face.** On the historical A and B outputs it reads `sharp_face_ratio` 1.007 and 1.009 against a control of 1.008, because its crop (520x262) covers the whole path of the moving face. A per-frame face-box metric is needed (section 7).
5. **Encoding is not the limit:** the body-region control ratio is about 1.00 in every comparison.
6. **Metric caveat:** the metric is Sobel edge energy. GFPGAN-style enhancers add edge energy, so a higher number can mean artificial texture, not sharper-looking skin.

## 3. Historical Extra1 Test Assets
**Historical analysis only. Not used for any new render, not re-uploaded.** The extra1 exception ended with `notes/extra1_report.md`. **Updated 2026-11-28:** the extra1 exception and the celebrity-likeness rule were removed from `CLAUDE.md`, so these images may be used in a future test if the owner decides, provided every person shown is an adult (18+). The upload gate in code (`scripts/consent_validate.py`) was not changed and still blocks them until the owner approves an update.

| | `selfies/img_rohit.jpg` | `selfies/img_Virat_Kohli.jpg` |
|---|---|---|
| File size | 28,501 bytes | 113,936 bytes |
| Dimensions | 524 x 585 px (0.31 MP) | 552 x 742 px (0.41 MP) |
| Format | JPEG baseline, 4:2:0 (`yuvj420p`), JFIF | JPEG baseline, 4:2:0, JFIF + an Exif segment (contents not read) |
| Density | not set (1:1) | 59 dots/cm, about 150 dpi nominal |
| Compression | 0.74 bits per pixel: heavy | 2.23 bits per pixel: moderate |
| SHA-256 | `0abde6a421edce0bdd3a8c33716fcbb4d1a066d76b3bb8a2b8d77f91301341bd` | `00798ba8...(full SHA-256 redacted)` |
| Both match the authorization record | yes | yes |
| Face size (my visual estimate, not a detector) | about 190 x 250 px | about 220 x 280 px |
| Visible quality (my reading) | face soft, shallow depth of field, visible compression smoothing, warm uneven light, mouth open (speaking), head slightly turned, microphone near the chin | sharper and evenly lit, front-facing, closed-mouth smile, flag background; still a small crop |
| Suitable for sharpness testing? | **No** (low resolution, heavy compression, open mouth) | **Marginal** (better, but still a small social-style crop) |

Neither is a high-resolution original. Since the swapper uses only the identity embedding, they were adequate for the extra1 identity test, but they are not good reference portraits.

**Historical output videos (visual references only, 716x1274, 297 frames, in `out/extra1/`):** `PRIVATE_TEST_ONLY_A_img_rohit_on_deseart_car_sample.mp4`, `PRIVATE_TEST_ONLY_B_img_Virat_Kohli_on_deseart_car_sample.mp4`, and the diagnostic `PRIVATE_TEST_ONLY_detect_deseart_car_sample.mp4`. Settings: Config B. Objective numbers (existing coarse metric): sharpness ratio 1.007 (A) and 1.009 (B), flicker ratio 1.011 and 1.010, controls about 1.006 to 1.008. Owner's review: video quality appreciated, face sharpness and swap quality "not at par", hair not transferred.

## 4. Source photo requirements for future tests
Because only the identity embedding is used, the aim is a clean, reliable embedding and a fair identity check:
- original camera file, at least 1500 px on the short side (face at least 400 px wide), not a screenshot or a social-media crop;
- sharp eyes and eyelashes, even soft light, no strong shadow across the face;
- no beauty filter, no heavy JPEG compression (about 2 bits per pixel or better), no sunglasses, mouth closed or a slight smile;
- front-facing or slightly angled (under about 20 degrees), whole face and hairline visible;
- the owner's own selfie, or another adult's (18+). The consent procedure in `docs/CONSENT_AND_SELFIE_SET_PLAN.md` is no longer required (superseded 2026-11-28).

## 5. Test matrix: one setting changed at a time (8 core runs + 2 optional)
**Fixed for all runs:** one adult (18+) source selfie (the same file), one licensed template segment (default `male02_seg150-230_1080`, face about 346 px, 80 frames, or `female02_seg030-095_1080` for 65 frames; the participant chooses), Config B otherwise, same Pod, same session, selector mode one.

Common command (`<SRC>` = the participant file, `<SEG>` = the segment; run under `timeout 240`):
`python facefusion.py headless-run -s <SRC> -t <SEG> -o <OUT> --processors face_swapper face_enhancer --face-swapper-model hyperswap_1a_256 --face-enhancer-model <ENH> --face-enhancer-blend <BLEND> --face-selector-mode one --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90 [--face-swapper-pixel-boost <PB>]`

| ID | Change vs R0 (exact flags) | Why / expected sharpness effect | Possible negatives | Time and GPU memory (est.) | Model |
|---|---|---|---|---|---|
| **R0** | baseline: `--face-enhancer-model gfpgan_1.4 --face-enhancer-blend 80`, no pixel-boost flag | reference, repeated in the same session | n/a | about 29 to 30 s processing, peak 7.5 to 8.0 GiB (7,631 to 8,233 MiB; Session 6, measured) | available (Method A) |
| **R1** | `--face-enhancer-blend 100` | more of the enhanced face is used: modest sharpness gain | plastic skin, over-sharp texture, identity drift toward the enhancer's "average face" | same as R0 | available |
| **R2** | `--face-enhancer-model codeformer` (weight default 0.5) | often more natural detail than GFPGAN, adjustable fidelity | smoother or softer at low weight; identity changes | 1.3 to 2x enhancer cost (unmeasured) | **download** 359.5 MiB |
| **R3** | `--face-enhancer-model gpen_bfr_512` | 512-px restoration, sharp eyes and hair edges | over-sharpening, halo at the face edge | about the same as R0 | **download** 271.2 MiB |
| **R4** | `--face-enhancer-model gpen_bfr_1024` | 1024-px input: most detail on a large face | heaviest texture risk; on small faces the extra size does nothing; slowest | 2 to 3x enhancer cost; memory up (unmeasured) | **download** 272.0 MiB |
| **R5** | `--face-enhancer-model restoreformer_plus_plus` | transformer restorer, tends to keep identity | can look soft or smoothed | 1.3 to 2x (unmeasured) | **download** 280.6 MiB |
| **R6** | `--face-swapper-pixel-boost 512x512` | the comparison point you asked for (E3 on stock showed about +2% time, +2 GiB, almost no metric change) | tile seams, none expected | about +2 to 3%, +1.8 to 2.5 GiB (Session 6, measured) | available (no new model) |
| **R7** | `--face-swapper-pixel-boost 768x768` | 9 tiles: finer sampling of the face before paste-back | visible seams, slight skin-tone mismatch between tiles, more flicker | about +5 to 10% (estimated from the tile count), memory up | available |
| *O1 (optional)* | `--face-swapper-pixel-boost 1024x1024` | run only if R7 beats R6 | as R7, stronger | about +10 to 20%, memory up (est.) | available |
| *O2 (optional, diagnostic)* | R0 settings on a **small-face copy** of the same segment (see note) | isolates how much of the extra1 problem is face size | n/a | about 30 s | available |

*O2 note:* a local, CPU-made copy of the segment scaled so the face is about 90 to 110 px (for example `scale=292:518`, padded back to 1080x1920), to mimic the extra1 target size on a licensed clip. If R0 on this copy looks as soft as the extra1 videos, the template, not the settings, is the main limit.

Not tested on purpose: all combinations; other swapper models (`hyperswap_1b/1c`, `ghost_*`, `simswap_unofficial_512`, `blendswap_256`, `uniface_256`, none downloaded, licences unknown); whole-frame upscalers (`frame_enhancer`, which change the template's background too).

## 6. Blocking prerequisites (none is done)
1. **An adult (18+) source selfie.** The intended input is the owner's `selfies/myselfie.jpg` (the owner confirmed on 2026-11-28 that they are 24 and that it is their own photo; see `CLAUDE.md`); it is technically marginal (section 4). The consent steps (signed form, register row, authorized list) are no longer required by the project rules, **but the upload gate in code still enforces them**: only the owner-selfie path in `scripts/consent_validate.py` lets `myselfie.jpg` (or a byte-identical `selfies/consent/P001_<label>.jpg`) through until the owner approves aligning the gate with the new rules.
2. **Model licences (informational only).** The ledger-before-use requirement was removed on 2026-11-28. For reference, the labels FaceFusion declares in its source (not verified licences): `codeformer` S-Lab-1.0, `gpen_bfr_512` and `gpen_bfr_1024` Non-Commercial, `restoreformer_plus_plus` Apache-2.0, `gfpgan_1.4` Apache-2.0. R2, R3 and R4 can show what quality is possible; declared non-commercial terms would matter if the project ever goes commercial, and removing the rule gives no commercial permission.
3. **Models:** the 13 in the image come from Method A as before. The four enhancers (1.16 GiB, all release `models-3.0.0`) must first be downloaded to the PC to build their SHA-256 and CRC manifest entries (needs your approval; no Pod involved). The baked `fetch_models.sh` exits on unknown names, so the Pod would use an updated copy uploaded to `/workspace/lab` (no image rebuild).
4. **New tooling, CPU only, tested on fakes first** (written after approval): a per-run script and batch (pattern of `run6.sh` / `session6_batch.sh`: timeouts, lock, status token, identity check, abort on first failure, the upload gated by `preflight`), and the measurement script (section 7). The O2 copy is made locally with ffmpeg.
5. **Your approvals:** the budget (section 8), the Pod, and the Pod ID, as in extra1.

## 7. Evaluation
**Objective (CPU, per run, same frames and boxes for every video):**
| Measure | Method | Notes |
|---|---|---|
| Face sharpness | Sobel edge energy inside a **per-frame detector box** (ffmpeg `crop` with per-frame coordinates), reported as Ri/R0 and as output/template | replaces the old wide-crop metric, which cannot resolve small faces |
| Eye band vs cheek band | same energy on the upper-middle band (eyes) and the cheek band | eyes up with cheeks flat = real detail; cheeks up too = artificial texture (a heuristic) |
| Face-to-template sharpness ratio | as above, vs the template at the same boxes | cancels template blur; not a quality score |
| Temporal flicker | mean frame-to-frame luma change inside the box, ratio to the template | existing method, per-frame box |
| Blending and edge quality | edge energy on a thin ring at the mask border vs the template; mean change outside the box (should be about 0) | seams from pixel boost show here |
| Identity consistency | optional: ArcFace (`arcface_w600k_r50.onnx`, already on the PC) cosine similarity of output faces to the source, across frames | needs `onnxruntime` and `numpy` on the PC (not installed; free CPU install, your decision); otherwise human only |
| Frame count and duration | `extra1_verify.py` / checker v2 | segments are silent clips, so no frame padding is expected; any mismatch is reported |
| Audio preservation and sync | `ct_edit_check.py` | **not applicable** to the silent segments; if wanted, a clip with audio is needed (the extra1 frame-padding problem appeared with audio longer than video) |

**Human comparison sheet** (blind: outputs shown as shuffled letters; key opened only after rating, as in Session 6). One row per video; scores 1 to 5 (5 best):
`video_letter,face_sharpness,natural_appearance,identity_likeness,temporal_stability,overall_preference_rank,rated_by,date,notes`
- Look at several frames, zoomed, with the template beside the output; judge eyes, eyelashes, skin texture, hairline edge, and any shimmer between frames.
- A higher sharpness *number* does not mean a better-looking face: prefer natural over crunchy. Overall preference is a rank across the set, not an average of the other columns.

## 8. GPU time, cost, budget and checkpoints (A40 at $0.59/hr, a planning rate; confirm the console price)
- **Render processing (est.):** core 8 runs 4.6 to 6.4 minutes, plus about 7 s model-load overhead each, so 5.6 to 7.4 minutes wall. With O1 and O2, about 1.1 minutes more. Basis: Session 6 baselines at 29 to 30 s each (measured); enhancer and boost ratios are estimates.
- **Whole Pod session (est.):** boot and SSH 1 to 2 min, upload about 1 min, model fetch about 1 min (13 models in about 25 s as measured; 4 more, 1.16 GiB, about 15 to 25 s), renders 6 to 9 min, download about 2 to 3 min (8 to 10 videos of about 17 MB), verification and Stop about 1 to 2 min: **about 12 to 18 minutes** (the high end includes both optional runs).
- **Estimated cost:** about **$0.12 to $0.18**; processing-only about $0.05 to $0.06 for the core 8 runs.
- **Model download time:** on the PC (4 files, 1.16 GiB) depends on your connection; on the Pod about 15 to 25 s.
- **Suggested maximum budget: 25 minutes and $0.25 in total** (25 min is $0.246 at $0.59/hr), covering boot, upload, models, all renders, download and your Stop click; counted from Deploy.
- **Hard stops:** T+8 min log in and checks pass (else Stop); T+12 upload and models verified; T+17 renders finished; **T+20 stop all work, ask you to Stop** (a download already under way may finish by T+23); T+25 absolute limit. No retries: a failed run is reported, not repeated. O1 and O2 run only if the clock is under T+14 when the core 8 finish.

## 9. Limits and risks
- Results come from **one face and one template**: a first sieve, to be confirmed on a second participant before any default changes.
- Edge-energy metrics reward texture; the human sheet decides. Several candidates are non-commercial and cannot ship.
- If R0 on the small-face copy (O2) looks like the extra1 videos, the fix is template choice (larger faces, closer framing), not a setting.
- Hair is not part of this plan: FaceFusion has no hair region, and hair transfer is a separate decision (template-side options, or later research).
- No source of truth for the real console price or Pod availability; the budget assumes $0.59/hr.

## 10. Approvals I will need before anything runs
1. Source selfie: your own `selfies/myselfie.jpg` (adult, 18+ confirmed), and a decision on aligning the upload gate in code with the new rules.
2. The PC-side download of the four models (ledger rows are no longer required).
3. Building and CPU-testing the scripts (no Pod).
4. The Pod session: budget, Pod ID, and the stop-at-20 rule, as in extra1.

## 11. Three-source session (approved 2026-11-28, option C; added after sections 1-10, which are unchanged)
**Scope:** compare three source images on the same `male02` template (`male02_seg150-230_1080`), in one Pod session, with the settings of R0, R1, R6 and R7 exactly as defined in section 5 (R2 to R5 and the optional O1/O2 are NOT part of this session; the four new enhancers stay a P001-only follow-up).
| Code | Source | Status |
|---|---|---|
| P001 | `selfies/consent/P001_front.jpg` (the owner's own selfie, byte copy of `myselfie.jpg`) | passes the preflight (owner-selfie section of `CLAUDE.md`) |
| P002 | `selfies/img_Virat_Kohli.jpg` (552 x 742 px, 113,936 B, SHA-256 `00798ba8...de03`) | allowlisted by exact hash; 18+ confirmed in writing by the owner (2026-11-28) |
| P003 | `selfies/img_rohit.jpg` (524 x 585 px, 28,501 B, SHA-256 `0abde6a4...41bd`) | allowlisted by exact hash; 18+ confirmed in writing by the owner (2026-11-28) |

**Matrix:** 3 sources x {R0, R1, R6, R7} = **12 renders**, run-major: R0 for all three, then R1, R6, R7, so a clock stop leaves every source equally complete. Fairness: same template, same four runs, same Pod, same session; only the source image differs.
**Limits (unchanged):** $0.25 maximum, hard stop T+20 min, no new run after T+16 min.
**Estimate (est.):** render wall time 7.7 to 8.1 min (about 37 s per baseline-speed render), renders end about T+11 to T+13, session total about 14 to 16 min, **about $0.14 to $0.16 at $0.59/hr**, about 4 min of margin. The full 24-render matrix (about 26 to 33 min, $0.25 to $0.32) does not fit.
**Expectation:** the swapper uses only an identity embedding, so sharpness should differ little between sources; the differences most likely show in likeness and robustness (the Rohit image is small and heavily compressed).
**Tools:** `scripts/sharp_upload.ps1` takes several `-SelfiePath` values (one preflight per image); `scripts/pod_experiments/sharp_batch.sh` takes `SELFIES` (run-major order, models verified once) and **requires `RUNS`** (no default: if it is unset, empty or blank the batch aborts with exit 2 before anything is written; this session uses `RUNS="R0 R1 R6 R7"`, so the old 8-run default can never queue 24 renders by accident); `scripts/sharp_measure.py measure --dir`, `combined` (per-source tables against each source's own R0, plus a cross-source table) and `ratesheet --group-by-source` (source visible, run hidden, one sheet, key apart).
**Local preparation done (2026-11-28):** the byte-identical copies `selfies/consent/P002_virat.jpg` and `selfies/consent/P003_rohit.jpg` exist (SHA-256 verified equal to the originals, which are unchanged). The real preflight passes for all three `P###` files, one per call, and `sharp_upload.ps1 -DryRun` with all three passes with 0 network calls; negative cases (original file name, an unlisted stock selfie, a duplicate source, two images in one preflight call) are all stopped.
**EXECUTED 2026-11-28 on Pod `dd06mpgka01bt9` (A40):** 12 of 12 renders succeeded, outputs downloaded and SHA-256-verified, measured and prepared for blind rating. Report with timing, cost, measurements and the one problem found (CRLF in the hash record, fixed): `notes/sharp_logs/SESSION_REPORT_three_source.md`. The live Pod-ID check, upload and hash checks have now run for real. The owner-selfie exception and this allowlist are set to EXPIRED in `CLAUDE.md` (the real preflight blocks all three images again); any further use needs a new owner decision. The blind human rating is still open.
