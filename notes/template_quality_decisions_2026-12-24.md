# Template quality system: plan decisions 3 to 6 (recorded 2026-12-24)

Source: the plan `notes/template_intelligence_quality_system_v1.md`, section 12. The owner's instruction on 2026-12-24 was "Do plan decisions 3 to 6 with your recommendations", so each decision below takes the recommendation written in the plan. Decisions 1 and 2 were answered on 2026-12-23 ("Approve Phase 1, port Session 1 logic with tests").
This note records decisions and the one choice that needed evidence (decision 5). It changes no worker code, setting, registry entry or production file, and it starts no GPU, Pod, upload or spend.

## Summary

| # | Decision | Answer | What it changes today |
|---|---|---|---|
| 3 | Policy | Observe first. Enforce per template only after a measured false-alarm rate. | Nothing runs differently. Every profile is `observe`, flags are recorded, no job is blocked. |
| 4 | Where quality reports live | Numbers-only JSON beside each output in the existing bucket, in phase 3. | Nothing is built. Phase 3 is a worker change and gets its own approval. |
| 5 | An easy solo control | `helloween` (the same video is also registered as `ugtuhgyu`). | A sixth profile `helloween.json` and tests, in the Session 4 worktree. No render. |
| 6 | Fix the acceptance criteria first | Confirmed, as a standing rule. | Already done for Phase 1. The same rule applies to every later phase. |

## Decision 3: observe first, enforce later

What is accepted: quality checks record and report. A check may block or flag a job for one template only after a false-alarm rate has been measured for that check on that template.

What is not decided and is UNKNOWN:
- The numeric entry bar for "enforce" (how many human-rated clean frames, what false-alarm ceiling). Phase 1 cannot set it: every calibrated number rests on one clip and no human has rated any frame. I will propose a bar in the next plan file, written before measuring, once human labels exist.
- Whether a WARN on a known defect should ever block a job (still open, see below).

Until then, all six profiles carry `policy: observe`, `on_flag: record`, `on_unsupported: record`, and every threshold stays tagged `calibration: single-clip`, `enforcement: not_allowed`.

## Decision 4: reports beside each output (phase 3)

What is accepted: in phase 3, the worker writes a small numbers-only JSON next to each output in the existing bucket. No new service, model or database change.

Proposed content, to be confirmed at phase 3 (not yet decided): template id and SHA-256, checker version, profile hash, per-check status with frame numbers and values, machine verdict, seconds. It would hold no images, no frames and no photo names or hashes.

Not done: nothing is implemented. Writing to the production bucket is a worker change, so phase 3 needs its own approval, a staging run and a rollback plan first.

## Decision 5: the easy solo control is `helloween`

`taekwondo` stays what the plan called it: a stress case and negative control (small face, fast motion), not an easy baseline.

How it was chosen: a filter, then a judgment. The filter used Benchmark v1's per-template CPU records (read-only) over the 25 solo templates: CPU preflight PASS, no scene cuts, no missed or extra faces, no landmark fallback, no turned frames. Ten templates passed it. The choice among those ten was a judgment that weighed frontality, slow movement, face size, an audio track (so the audio check is exercised) and an evenly lit face. It is not one sort key: sorting by face size alone would pick `action`, which I excluded for the reasons below.

| | `helloween` | `action` | `birthday_queen` | `taekwondo` (reference) |
|---|---|---|---|---|
| Face width, median (share of frame) | 0.271 | 0.557 | 0.278 | 0.160 |
| Movement p95 | 2.59 (lowest of the 16 solo templates that passed CPU preflight) | 3.33 | 9.78 | 20.77 |
| Yaw proxy p95, turned frames | 0.056, 0 | 0.024, 0 | 0.037, 0 | 0.157, 0 |
| Audio | AAC | none | AAC | AAC |
| Size, fps, frames | 1080x1920, 30, 155 | 1080x1920, 30, 166 | 720x1280, 24, 240 | 1080x1920, 30, 176 |

Why `helloween`: frontal, the slowest of the 16, a face much larger than `taekwondo`'s, no cuts, no missed or extra faces, an audio track, and a short clip (155 frames; among the ten only `btrbgbf` is shorter, at 152), which keeps a later GPU run short. A look at four frames from the template (an AI look, not a human rating) shows a frontal, evenly lit, unobstructed face.
Why not `action`: the largest face and the most frontal, but it has no audio track, so the audio check could not be tested, and a look at four frames shows strong red and teal lighting changes and wet hair across the forehead. `birthday_queen` (720p, 24 fps) is the natural second control later because it differs in resolution and frame rate.

Caveats:
- **"Easy" is a prediction** from template-side measurements. There is no GPU render of `helloween`. Benchmark v1 holds one Session 2 Phase 2 CPU stand-in render used for a mask test, never rated.
- The template has visible fangs and dark eye makeup. They are template details, not occlusion. Session 2 Phase 2 kept the box mask (the registered setting) because the region mask keeps the fangs by design. The control tests the setting production runs today, which is `RUNNING_UNVALIDATED`.
- The same video is registered twice (`helloween` and `ugtuhgyu`, identical registry hash). The control is the video. Registry entries are untouched.
- Being the control does not release it: its tier stays Unverified and its benchmark label NOT TESTED.
- Using it as a control needs one capped GPU render with a consented photo. That needs your approval of the Pod, the cap and a consent statement for the photo. It has not been requested.

Done in the Session 4 worktree: `scripts/template_quality/data/profiles_v0/helloween.json` (SOLO, no modifiers, no difficult ranges, observe policy, bound to the registry file hash `d7d5b353...`), built by the existing generator. The five existing profiles rebuild byte-identical. Tests: 140 pass, 6 skipped locally because they need OpenCV.

## Decision 6: criteria in writing before measuring

Confirmed as a standing rule. Phase 1 already did it: Q1 to Q8 were written to `notes/template_quality_phase1_plan_2026-12-23.md` and hashed before the first run, and the hashes still match.
For every later phase: the acceptance criteria go into a dated plan file with a recorded SHA-256 before any measurement. A change after seeing results is a dated amendment, listed as a deviation, not an edit.

## Still open (unchanged by this note)

1. A named human reviewer for the provisional labels (the blank review sheet is ready).
2. Whether a WARN on a known defect should ever block a job.
3. ~~Whether to approve a default-off option in the runner to keep the pass-1 file.~~ Approved 2026-12-24 ("Approve keep_pass1 option as default-off") and implemented in the Session 4 worktree only: env `OUTPUT_KEEP_PASS1`, off unless exactly `1`. It is uncommitted, not built into an image and not deployed. Nothing reads the kept file yet, so switching it on later changes nothing until the phase 3 checker hook exists. Details in the hand-over message and `docs/FEATURE_FLAGS.md` of the worktree.
4. The next GPU step (one capped session on `rk_sunset_hug`, and now optionally one solo render of `helloween`) needs your approval of the Pod and cap, and fresh agreement and 18+ statements from each person in the photos.
