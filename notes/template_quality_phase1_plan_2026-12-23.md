# Template quality system, Phase 1: acceptance rules fixed BEFORE any measurement

Date: 2026-12-23. Session 4. CPU only, no GPU, no Pod, no upload, no production change, no commit.
Approved by the owner: "Approve Phase 1, port Session 1 logic with tests" (plan: `notes/template_intelligence_quality_system_v1.md`, sections 8.1 and 9).
Code lives in the worktree `.worktrees/session4-quality/scripts/template_quality/` (branch `session4/quality-phase1` off `release/stable` 7585b27, uncommitted).

**This file, `scripts/template_quality/data/labels_v0.json` and the SHA-256 values recorded in `scripts/template_quality/data/PRE_REGISTRATION.sha256` are frozen before the first checker run. If a rule has to change after seeing a result, the change is written as a dated "Deviation" in the results report and the original rule stays here.**

## 1. What Phase 1 can and cannot show

- It measures **the checker**, not any generated MP4. No render gets better in Phase 1.
- Every label is **provisional**: no human rating of any file exists. Labels come from earlier recorded K-criteria measurements or from AI sessions looking at thumbnails. They are partly circular (the K-criteria are what Session 1's checker was built from). Results on them are reported as such. The human-labelled set requested by the plan is written down as a review request with the exact files and ranges; it is **not** done until a named reviewer fills it in.
- Every threshold is carried over unchanged from Session 1 (one clip, one photo pair) or from Session 3. Each is tagged `calibration: single-clip`. No enforcement is proposed.

## 2. Definitions fixed here

**Flagged frame.** A frame index listed in the `frames` of a check whose status is not PASS (WARN / NEEDS VISUAL REVIEW or FAIL). A frame listed by a check that is PASS is not flagged. A labelled frame counts as flagged when a flagged frame lies within +-1 frame of it (face metrics run every second frame). "FAIL-flagged" means listed by a check whose status is FAIL.

**One flicker definition (resolves unresolved problem 3 for the verdict).** The verdict uses Session 1's definition unchanged: per frame pair, the mean absolute change of the residual (output minus template) between consecutive frames; a spike is a pair over max(2.0, 4 x the median); a spike or a mean over 1.25 x the baseline render's mean gives WARN, never FAIL. Session 2 gate 7 (ratio at most 1.30) and Session 3 A6 (face-box ratio at most 1.15) are **not** verdict inputs in Phase 1. The Session 3 face-box ratio is computed and printed as a diagnostic only.

**C2 AUDIO (new).** All of: the output has an audio track iff the template has one; |audio duration - video duration| at most one frame period; |start time audio - start time video| at most one frame period; waveform lag against the template audio (mono 8 kHz, first 10 s, cross-correlation, search +-300 ms). Verdict: FAIL if the template has audio and the output has none, or the lag exceeds two frame periods with a normalised correlation of at least 0.5; WARN if the lag is between one and two frame periods, the correlation is under 0.5 (sync cannot be confirmed), or a duration or start difference exceeds one frame period; PASS otherwise; NOT_RUN if either file cannot be read. A file with no audio in both template and output is `N/A`. All limits PROPOSED.

**C6b PARTNER_CHANGE (new, offline, needs the pass-1 file).** Session 3's measure unchanged: for each frame, FaceFusion finds two faces in the template (detector 0.5, then 0.15), person 0 = left, person 1 = right; the hull is the convex hull of the 68 landmarks grown 1.08 about its centre; "changed" = max-channel absolute difference above 20 levels; the value is the share of the person's hull pixels that changed between the template and the pass-1 file. Pass 1 paints the left person (photo 1), so the right person's hull is the partner. Verdict: PASS when the partner hull changed is at most 0.06 on at least 95 % of measured frames, else FAIL (Session 3 A2, PROPOSED for production). Frames without exactly two faces are skipped and counted; fewer than 8 measured frames is NOT_RUN. **Deviation from plan section 5.2:** the plan said overlap pixels are excluded. The 0.06 limit was calibrated on the whole hull, so the verdict uses the whole hull; the overlap-excluded value is printed as a diagnostic.

**Diagnostics, never scored in Phase 1:** face-box flicker ratio (Session 3 A6 definition), seam gradient ratio over a band around the hull boundary (a NEW measure, not Session 3's A7, which needs an OMP matte), partner hull changed with overlap excluded.

**Machine verdict.** Per check: PASS / WARN / FAIL / NOT_RUN / N/A. N/A means the check does not apply by design (for example WRONG_PERSON on a solo). A check that applies but could not be scored (inputs missing, too few measurable frames, Session 1 "not scorable" case) is NOT_RUN. Precedence: any required check FAIL gives `MACHINE_FAIL`; else any required check NOT_RUN gives `INCOMPLETE`; else any WARN gives `MACHINE_REVIEW`; else `MACHINE_PASS`. A machine verdict is never a quality PASS.

**Required checks (profile `checks.required`).** SOLO: STRUCTURE, AUDIO, UNSWAPPED, FACE_COUNT, IDENTITY, CONTAMINATION, FLICKER. DUO_CONTACT: those plus WRONG_PERSON_APART and PARTNER_CHANGE. A profile can list fewer only with a written reason.

**Determinism.** A report has a `timings` block; it is excluded when comparing two reports. Everything else must be byte-identical (sorted keys, fixed float rounding, no wall-clock, no absolute temp paths).

## 3. Acceptance criteria and how each is decided

| # | Rule (fixed) |
|---|---|
| Q1 | Regression against Session 1's seven recorded results (`labels_v0.json` `q1_recorded_session1_results`, files pinned by SHA-256). **Layer A:** feed each recorded `series` and `photos_dark` through the ported grading function: all seven per-check statuses and the Session 1 overall must match exactly. **Layer B:** re-measure the seven renders in the worker image with the ported code (cached template scans allowed): per-check statuses and the Session 1 overall must match. Q1 passes only if A and B both match on all seven. Any difference is listed with the numbers. |
| Q2 | Recall. Pooled over the frame-level bad labels (`gpu_1217_settingC` [172], `gpu_1217_mixed` [171-185], `raining_standin_S1` [1-71]): at least 80 % of the labelled bad frames are flagged, and every labelled bad range contains at least one flagged frame. Render-level bad labels (`cal_pospos_035`, `cal_live_035`, `cal_mixed_ref_015`): each must have at least one flagged frame. Per-item numbers are listed. |
| Q3 | False alarms. Clean-labelled frames: all frames of `cal_pospos_015_clean` and `cal_best_015`; all frames of `gpu_1217_settingC` outside 172 +-1; all frames of `gpu_1218_repair` outside 172-173 +-1. Pooled FAIL-flagged clean frames at most 2 %. Frames flagged by a WARN-level check are counted and listed separately (no limit). `minor_frames` and unlabelled frames are excluded. |
| Q4 | Contact-frame gap. For (a) `gpu_1217_settingC` frame 172 and (b) `raining_standin_S1`: the production check (`scripts/verify_swap.py` with the worker's own settings: `--fast --frame-tolerance 10 --expect-frames <template frames> --max-unswapped-share 0.15 --max-unswapped-run 48`, no face map) exits 0 on the same output, and the new checker flags at least one frame inside the labelled bad range. Pass only if both hold for both cases. (c) `gpu_1217_mixed` is reported the same way and does not decide Q4. |
| Q5 | No silent PASS. On a copy of a clean render run with the clean profile: (a) template audio unreadable or missing in the comparison => AUDIO NOT_RUN => `INCOMPLETE`; (b) no photos given => IDENTITY and WRONG_PERSON_APART NOT_RUN => `INCOMPLETE`; (c) a DUO_CONTACT profile with no pass-1 file => PARTNER_CHANGE NOT_RUN => `INCOMPLETE`. None may give `MACHINE_PASS`. Also reported (not Q5): output with its audio removed while the template has audio gives AUDIO FAIL. |
| Q6 | Two full runs of the same file with the same profile give byte-identical reports once `timings` is removed. Decided on one 41-frame window and one full 245-frame render. |
| Q7 | Recorded only: seconds per scanned frame on this CPU and total seconds per file. GPU seconds and the time budget are Phase 4. Not pass/fail in Phase 1. |
| Q8 | Calibration labelling. Every threshold in every report carries `calibration: single-clip` (one template, one photo pair) and the report states `enforcement: not_allowed`. A unit test fails if a report omits either. Phase 1 has one photo pair (`testing123.jpg` + `hardik.jpg`) and one template for every calibrated number, so no threshold may be labelled otherwise. |

## 4. Labelled set (`labels_v0.json`)

| Item | File | Label | Source of the label |
|---|---|---|---|
| `gpu_1217_settingC` | `out/onfirm_render_015.mp4` | bad: 172; clean: all others | 12-17 real GPU render, K-criteria and thumbnails |
| `gpu_1218_repair` | `out/repair_render_new.mp4` | minor: 172, 173; clean: all others | 12-18 repaired render, thumbnails, Session 1 PASS |
| `gpu_1217_mixed` | `out/mytrend-sunset.mp4` | bad: 171-185; others unlabelled | 12-17 mixed slot, by eye |
| `cal_pospos_015_clean`, `cal_best_015` | Session 1 CPU windows (165-205) | clean | Session 1 PASS and Session 2 K-criteria |
| `cal_pospos_035`, `cal_live_035`, `cal_mixed_ref_015` | Session 1 CPU windows | defect (render level) | CPU 2026-12-17 face loss / beard on her |
| `raining_standin_S1` | Session 3 `S1_p2.mp4` (+ pass 1 `S1_p1.mp4`) | bad: clip frames 1-71 | Session 3 A2 and the 12-frame visual A3 |
| `rain_job`, `we_one_owner` | `out/mytrend-Rain.mp4`, `out/new_template.mp4` | none: numbers only | provenance or ranges not recorded |

Not available: a full-length `taekwondo` render (only 12-frame CPU stand-ins exist), so the fast-motion false-alarm risk named in the plan cannot be measured in Phase 1. This is reported as a gap, not a pass.

## 5. Reporting rules

Every miss (Q2), every false alarm (Q3) and every Q1 difference is listed with frame numbers and values. Anything I could not do is marked NOT_RUN or UNKNOWN. A Q is "met" only if its rule above is met on the evidence available; a Q met on circular labels is stated as met on provisional, partly circular labels.

## 6. Phase 1 exit

Q1 to Q6 and Q8 reported with numbers (Q7 recorded); the labelled set and the human-review request written down; profile v0 (five templates) and strategy catalogue v0 validated by tests; unit tests passing locally and in the worker image. **Not** part of the exit: any claim that a generated MP4 improved, any enforcement threshold, any change to `worker/`.
