# Template quality system, Phase 1 results (CPU only)

Date: 2026-12-23. Session 4. Plan: `notes/template_intelligence_quality_system_v1.md`. Frozen acceptance rules: `notes/template_quality_phase1_plan_2026-12-23.md`.
Code and data: worktree `.worktrees/session4-quality`, branch `session4/quality-phase1` (uncommitted, nothing committed or pushed).
Raw measurements and reports: `out/session4_phase1/` (`phase1_results.json`, `reports/*.json`, `partner/*.json`, `diag/*.json`, `timings.json`).

## 1. Bottom line

- The ported checker reproduces Session 1's recorded results exactly, is deterministic, and never turns missing input into a pass.
- On the labelled set it flagged every labelled bad frame (87 of 87) and flagged none of 565 clean frames as FAIL.
- **That result is weak evidence.** The labels are provisional (no human rated any file) and partly circular, and the clean frames come from one clip that Session 1's thresholds were calibrated on. It shows the port works. It does not show the checker will be right on other templates.
- **No MP4 was improved by anything in Phase 1.** Phase 1 only measures existing renders. No threshold is enforced and no worker code changed.
- **Every real GPU render ends INCOMPLETE, never MACHINE_PASS,** because the runner deletes the pass-1 file before the output check, so PARTNER_CHANGE cannot run in production.

## 2. Q1 to Q8 against the frozen rules

| Q | Rule (frozen before any run) | Result | Met |
|---|---|---|---|
| Q1 | Reproduces Session 1's 7 recorded verdicts, from the recorded series (layer A) and by re-measuring in the worker image (layer B) | 7 of 7 on both layers. Statuses, frame lists and value strings match, and all 7 re-measured series are identical to Session 1's | yes |
| Q2 | Pooled recall of labelled bad frames at least 80 %, every bad range hit, each render-level defect window has at least one flagged frame | 87 of 87 (100 %). Every range hit. 3 of 3 defect windows flagged | yes |
| Q3 | FAIL-flagged clean frames at most 2 % | 0 of 565 (0 %). WARN-flagged clean frames: 0 | yes |
| Q4 | On `gpu_1217_settingC` and `raining_standin_S1`, the production `verify_swap` exits 0 and the new checker flags a labelled bad frame | Both: production check PASS (exit 0), new checker flags the labelled frames. `gpu_1217_mixed` reported only: same gap | yes |
| Q5 | Removed input gives INCOMPLETE, never MACHINE_PASS | Audio unreadable, no photos, no pass-1 file: all INCOMPLETE | yes |
| Q6 | Two runs give identical output apart from timings | 2 of 2 in-image pairs identical (14,598 and 63,306 bytes). The host-side report was also identical across two builds | yes |
| Q7 | Seconds recorded only | 20 in-image jobs, 3,579.5 s (59.7 min) in total on a shared machine. Details in 3.7 | recorded |
| Q8 | Every threshold tagged `calibration: single-clip`, `enforcement: not_allowed` | 10 of 10 reports | yes |

"Met" means the frozen rule was satisfied. It is not a quality verdict on any template.

## 3. Detail and caveats per criterion

### 3.1 Q1 reproduction
Seven windows and renders: PASS for `cal_pospos_015_clean`, `cal_best_015`, `gpu_1218_repair`; FAIL for `cal_pospos_035`, `cal_live_035`, `cal_mixed_ref_015`; NEEDS VISUAL REVIEW for `gpu_1217_settingC`. The ported grading code is Session 1's, copied with attribution and not changed. This shows the port is faithful. It does not test whether Session 1's rules are right.

### 3.2 Q2 recall, with what the labels are
| Item | Labelled bad | Flagged | Checks that flagged |
|---|---|---|---|
| `gpu_1217_settingC` | frame 172 | 172 | CONTAMINATION, **as WARN (needs visual review), not FAIL** |
| `gpu_1217_mixed` | 171 to 185 (15) | 15 of 15 | CONTAMINATION FAIL, FACE_COUNT FAIL, IDENTITY and UNSWAPPED WARN |
| `raining_standin_S1` | 1 to 71 (71) | 71 of 71 | UNSWAPPED FAIL, PARTNER_CHANGE FAIL |
| Defect windows `cal_live_035`, `cal_pospos_035` | frames not labelled individually | 11 frames each (170-174, 178, 197-200, 203) | UNSWAPPED FAIL, others WARN |
| Defect window `cal_mixed_ref_015` | frames not labelled individually | 16 frames (165, 169-173, 175-184) | CONTAMINATION FAIL, others WARN |

Caveats that matter:
- **Circular labels.** The `gpu_1217_settingC` label (frame 172) comes from the K10/K11 measurements that Session 1's checker was built from. The `raining_standin_S1` label comes from Session 3's A2 hull measure, which PARTNER_CHANGE reuses, plus a 12-frame visual look by an AI session. The UNSWAPPED flag on the same 71 frames is a separate pixel check, so it is the less circular signal there.
- **In-sample.** The CONTAMINATION and IDENTITY thresholds were calibrated on the `gpu_1217_settingC` / `gpu_1218_repair` pair and the CPU windows. Recall on those is not an independent test.
- **The known one-frame defect is only a WARN.** Frame 172 on `gpu_1217_settingC` is flagged but the check does not FAIL. A pipeline that blocks only on FAIL would let it through. Whether it should block is the owner's decision, not something this measurement settles.
- **Seven extra frames flagged on `gpu_1217_mixed` outside the labelled range:** 146, 168, 169, 170, 198, 199, 203. They are unlabelled, so they count neither as hits nor as false alarms. They may be real defects (168 to 170 sit right next to the labelled range, and 198, 199 and 203 are the same frames the 0.35 windows flag) or false alarms. Only human review can say.

### 3.3 Q3 false alarms
Clean frames: `cal_pospos_015_clean` 41, `cal_best_015` 41, `gpu_1217_settingC` 242 (outside frame 172 plus or minus 1), `gpu_1218_repair` 241 (outside 171 to 174). **All come from one clip** (the stand-in template, SHA-256 `9cb01f37...`), which is the clip the thresholds were calibrated on. The false-alarm rate on any other template is **UNKNOWN**. The fast-motion case (`taekwondo`) is untested because no full-length render of it exists on this PC.

### 3.4 Q4 the gap with the production check
`verify_swap` with the worker's own parameters (`--fast --frame-tolerance 10 --expect-frames N --max-unswapped-share 0.15 --max-unswapped-run 48`, no face map) returned PASS on all three renders:
- `gpu_1217_settingC`: 0.0 % unswapped, mean changed 0.96 %.
- `gpu_1217_mixed`: 0.0 % unswapped, mean changed 0.99 %.
- `raining_standin_S1`: 0.0 % unswapped, mean changed 0.48 %.

The new checker flags the labelled frames on all three. This is the concrete difference from today's output check, which sees structure and changed-pixel share and cannot see wrong-person paint. It is a statement about these three files, not a measured improvement in delivered MP4 quality.

### 3.5 Q5 missing input
- No template audio readable: AUDIO is NOT_RUN, verdict INCOMPLETE.
- No photos: IDENTITY and WRONG_PERSON are NOT_RUN, INCOMPLETE.
- No pass-1 file: PARTNER_CHANGE is NOT_RUN, INCOMPLETE.
- Reported but not part of Q5: output audio removed while the template has audio gives AUDIO FAIL, MACHINE_FAIL.
- **As actually measured, every real GPU render ends INCOMPLETE** because PARTNER_CHANGE is NOT_RUN. With a clean pass-1 file supplied it would reach MACHINE_PASS (hypothetical case). Excerpts (the 41-frame windows) can never be MACHINE_PASS by design, so `cal_best_015` and `cal_pospos_015_clean` are INCOMPLETE too.
- Making PARTNER_CHANGE runnable in production needs a small default-off `keep_pass1` option in the runner. That is a worker change and was out of scope here.

### 3.6 Q6 determinism
Identical bytes across two runs of `cal_pospos_015_clean` (14,598 B) and `gpu_1218_repair` (63,306 B), with the `timings` block excluded.

### 3.7 Q7 time (seconds only)
- 20 jobs, 3,579.5 s (59.7 min): 12 check jobs 3,184.9 s, 5 partner jobs 53.9 to 87.4 s each, 3 diagnostics about 6 s each.
- Per scanned frame, layer B measured 1.08 to 22.84 s against Session 1's 0.77 to 1.08 s recorded on a quiet machine. The machine was shared with other sessions' containers (up to 322 % CPU seen), so these figures overstate the cost of the checker. I did not measure it on a quiet machine, and no GPU-time or latency estimate is made here.

### 3.8 Q8 calibration tags
All 10 reports carry the single-clip and not-allowed tags. Exactly one template and one photo pair stand behind every calibrated number.

## 4. PARTNER_CHANGE measurements (C6b)

Definition used for the verdict: 68-landmark hull grown by 1.08, a pixel counts as changed above a max-channel difference of 20. PASS when the partner's hull changed at most 0.06 on at least 95 % of at least 8 measured frames.

| Run | Pass-1 file | Frames | Partner median | Frames over 0.06 | Verdict |
|---|---|---|---|---|---|
| `p_S1`, `p_S2`, `p_S3` | `S1_p1`, `S2_p1`, `S3_p1` | 72 each | 0.1885 | 71 of 72 | FAIL |
| `p_pp140_clean` | CPU position + 0.15 | 31 | 0.0034 | 0 of 31 | PASS |
| `p_ref_s015` | tight-reference slot | 41 | 0.0653 | 23 of 41 | FAIL |

- **`S1_p1`, `S2_p1` and `S3_p1` are the same file** (identical size and SHA-256 `942a4858...`), so `p_S2` and `p_S3` are repeats of `p_S1`, not independent evidence. The positive control is n = 1.
- The negative control is also n = 1 (`p_pp140_clean`). The clean case did not false-alarm even though the two hulls overlap by a median 13 %.
- My `S1` median 0.1885 is close to Session 3's recorded 0.193 (same measure family, not the same code), which fits but does not independently confirm it.
- **`p_ref_s015` is a possible false-alarm source.** With the overlap between the two hulls excluded its median falls to 0.0425, below the 0.06 limit, so part of that FAIL may be the faces touching and not paint on the partner. It is unlabelled, so this is a flag for review, not a measured false-alarm rate. The overlap-excluded value is stored per frame as a diagnostic only.
- The face-box flicker ratio (Session 3 style, diagnostic only): `gpu_1217_settingC` 1.048, `gpu_1218_repair` 1.039, `gpu_1217_mixed` 1.066, each over 244 frame pairs.

## 5. Other findings

- **`rk_we_one` owner render (`out/new_template.mp4`): numbers only, no label.** UNSWAPPED FAIL on 217 frames (a person keeps the original face). IDENTITY, CONTAMINATION and WRONG_PERSON could not be run without photos. In three thumbnail pairs I looked at (frames 30, 100, 160) the man's face looks close to the template while the woman's face shows a man's lower face, which fits the flag. This was one AI look at thumbnails, not a human rating.
- **Contact measures disagree on `rk_sunset_hug`:** 64 frames by Session 2's measure, 84 by Session 1's. The profile records both and uses the union.
- **Not measurable in Phase 1:** deep-profile ranges (the head-pose measure saturates on `rk_london_kiss` and `rk_we_one`), any `rk_london_kiss` render, `rain_job` (the baked `rk_raining` template is not on this PC), and any full-length `taekwondo` render.

## 6. Deviations from the frozen plan

1. PARTNER_CHANGE uses the whole-hull definition for the verdict (recorded before measuring).
2. The `rk_raining` stand-in check ran at stride 2, not 1. The plan did not fix it, and I chose it on CPU-cost grounds before that job ran.
3. Seven jobs on the 244-frame stand-in template (the two GPU renders in layer B, `gpu_1217_mixed`, the second determinism run and the three diagnostics) used Session 1's cached template scan at stride 2, validated by version, stride and score. For the two GPU renders, layer B therefore re-measured the output side only. The 41-frame windows were scanned by the port itself.
4. The measurement run was stopped once because the machine was contended. I stopped only the container I had started, and `b_cal_pospos_035` was rerun from scratch.
5. `p_S1` failed on its first attempt because of an import-order bug in my own `cmd_partner`. I fixed it and reran. No other result was affected.
6. Job order was changed. It does not affect results.

The frozen plan file and `labels_v0.json` were re-hashed after the runs and still match the hashes recorded before the first run.

## 7. What these results do not show

- That any template's MP4 quality improved or would pass a premium review.
- That the thresholds are right for any template other than the one they were calibrated on.
- That the 0 % false-alarm figure holds beyond that clip, or on fast motion.
- Any production latency, cost or GPU-time figure.

## 8. Human review request (not done)

No human has rated any of these files. Request, per the plan's section 8.4: a named reviewer rates each range clean, minor or defect with the defect type, blind to the machine flags first, and records name, date and file SHA-256.
Files and ranges: `gpu_1217_settingC` (170 to 174), `gpu_1218_repair` (170 to 175), `gpu_1217_mixed` (146, 165 to 187, 196 to 204), `raining_standin_S1` (frames 0 to 71), `we_one_owner` (any 20 frames across 15 to 219), `rain_job` (once the baked template is available).
Until then every label stays provisional.
Prepared 2026-12-24: a blank blind rating sheet, `out/session4_phase1/human_review/review_sheet.csv` (31 ranges over 5 files, with file and template SHA-256, shuffled, 3 control ranges that no check flagged, no imagery, no machine flags), and a separate `review_key.json` that the reviewer must not see before the blind pass. The file names and some ranges still hint at where the checker looked, so a control range is only a partial blind. Nothing in the sheet is a rating until a named reviewer fills it in. Generator: `scripts/template_quality/make_review_sheet.py`.

## 9. Open decisions for the owner

1. A named human reviewer for section 8, so the provisional labels can become human labels.
2. Plan decisions 3 to 6 were answered on 2026-12-24 with my recommendations (observe-first, numbers-only reports in phase 3, `helloween` as the easy solo control, criteria written before measuring): see `notes/template_quality_decisions_2026-12-24.md`.
3. Whether a WARN on a known defect (frame 172) should ever block a job. Phase 1 enforces nothing.
4. `keep_pass1` (a small default-off runner option so PARTNER_CHANGE can run on real renders): approved 2026-12-24 and implemented in the Session 4 worktree only (env `OUTPUT_KEEP_PASS1`, off unless exactly 1; uncommitted, not built, not deployed). The sentence "Nothing was changed in the worker" above describes the state when Phase 1 ended.
5. The next milestone (plan step 1b, one capped GPU session on `rk_sunset_hug`) needs your explicit approvals plus fresh agreement and 18+ statements from each person in the photos.

## 10. Files

Created in the worktree `.worktrees/session4-quality` (uncommitted): `scripts/template_quality/` (`core.py`, `grading.py`, `qc_image.py`, `newchecks.py`, `profile.py`, `build_profiles_v0.py`, `run_phase1.py`, `evaluate_phase1.py`, `tests_ported.py`, `README.md`, `data/` with five profiles v0, the strategy catalogue v0, `labels_v0.json` and `PRE_REGISTRATION.sha256`) and `scripts/test_template_quality.py` (139 tests, 6 skipped locally because they need OpenCV and run in the worker image).
Created in the main checkout: `notes/template_quality_phase1_plan_2026-12-23.md`, this note, and `out/session4_phase1/`.
Changed outside Session 4's own files: none.
