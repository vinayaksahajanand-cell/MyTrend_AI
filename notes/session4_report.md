# Session 4 report - car template (Video-50577.mp4) - 2026-11-26

Verdict: with ONE approved extra flag (`--face-selector-mode one`) the swap works on this template, but the template is NOT suitable for the MVP. Testing of this template stopped as instructed. selfie4 and selfie28 were not run.

## 1. Pod and rebuild
The migrated pod kcf35yr14r9r48 (A40) arrived EMPTY: no FaceFusion, venv, models, inputs or old outputs (migration kept the GPU type, not the disk). Rebuilt with approval via scripts/pod_setup.sh (tag 3.9.2 = commit decc6c9d8f8e..., cuda@13, onnxruntime-gpu 1.31.0). Verified before inference: commit/tag, CUDA provider, `headless-run --help` option list identical to Session 1 (470 lines), models downloaded on first run match the Session 1 set (minus the LivePortrait files, unused by Config B). The pod name could not be read from inside the pod; the supplied connect string contains its ID.

## 2. The template
Video-50577.mp4 (original untouched): 720x1280, 30 fps, 26.87 s, 806 frames, AAC audio, 9 scene cuts. A visible "Veo" watermark appears in a corner, so it looks AI-generated (Google Veo); its terms and licence are unknown. Not a dance video: a rain scene with a man, an umbrella and a Rolls-Royce. Sunglasses in nearly all face shots, dark, rain streaks, longest continuous shot 6.8 s.
Derived copies (audio stripped, window 16.87-26.87 s = 10.0 s, 300 frames): templates/new01_720_10s.mp4 (native) and templates/new01_1080_10s_upscaled.mp4 (720p stretched to 1080p with Lanczos: NOT true 1080p detail). Window = frames 0-9 wide shot (about 100 px face), frames 10-96 lower-face close-up (face cut off by the frame), frames 97-299 frontal umbrella shot.

## 3. Test 1 - Config B unchanged (selfie2, 1080p upscaled)
Ran without error: 61.4 s total (first run, includes model download), 38.13 s processing, 7,779 MiB peak GPU memory (57% peak utilisation), 59.6 MB.
Result: only the first 10 frames (wide shot) were swapped; the close-up and umbrella shots were silently NOT swapped. FaceFusion's log shows nothing. Correction: my first write-up said no face was swapped anywhere; I had not checked the first 0.33 s.

## 4. Diagnosis
A detection-only run (no swap) shows the detector finds the face in the umbrella shot at 4, 6, 8 and 9.5 s despite sunglasses, and boxes the cropped lower face in the close-up (landmarks unreliable). The default `face_selector_mode=reference` builds a reference face from frame 0 (`reference_frame_number=0`, distance 0.3). Frame 0 here is the tiny face in the wide shot, so only that shot matched. Confirmed by test 1 swapping exactly those 10 frames.

## 5. Variant - Config B + `--face-selector-mode one` (approved, selfie2 only)
Verified it was a single flag change (script diff: one added line). Metrics (warm run): 52.7 s total, 45.37 s processing, GPU memory peak 7,705 MiB / average 4,868 MiB, GPU utilisation peak 92%, file 65.6 MB (52.5 Mbps), 1080x1920, 30 fps, 300 frames, 10.0 s. Exactly one run executed.
Swap verification (mean per-frame |output - template|, face region vs untouched control region): umbrella shot 4.63 vs 1.37 (failed run 1.67); close-up 10.94 vs 1.18 (failed run 1.62); wide shot 3.92 vs 1.63 (identical to failed run, i.e. swapped in both). The variant differs from the failed run in 290 of 300 frames, first at frame 10.

Quality (my reading of stills; not a rating by you):
- Umbrella shot (6.8 s, 68% of the video): GOOD. Four moments (4, 6, 8, 9.5 s) show a clearly different lower face (nose, mouth, jaw, stubble), lighter skin tone, natural blending into neck and hair, sunglasses preserved. Face-region frame-to-frame roughness 0.016 (unswapped baseline 0.008): low, no obvious flicker in the inspected frames. Likeness is limited because sunglasses hide the eyes and brows and hair come from the template.
- Close-up (about 2.9 s): BAD, intermittent. At 10 sampled moments, 3 (1.0, 1.3, 2.2 s) show severe distortion: an eye on the cheek and a warped nose; the other 7 look natural. This is the "face cut off by the frame" case.
- Wide shot (0.33 s): swapped on a face about 100 px tall; plausible but tiny.

## 6. Comparison with earlier results
- Versus clip01 (same selfie2, Config B, 1080p, Session 3): clip01 processing 36.3 s, 8,227 MiB peak, 37.7 MB, clean swap everywhere. Car template with the extra flag: 45.4 s processing, 7,705 MiB, 65.6 MB, plus the close-up distortion. Not a like-for-like timing test (different GPU host, different content).
- The car template is not better than clip01 in any way that matters: face blending is good only in its one frontal shot; it adds a new artifact class (distorted partial-face close-ups); and it cannot be used with the default settings.
- selfie4 and selfie28 were not run on this template, so no multi-face comparison exists.

## 7. Suitability for the Mytrend_AI MVP: NO
Reasons: not a dance video; sunglasses; 9 cuts (longest 6.8 s); partial-face close-ups that distort; dark rain scene with high file size; source is apparently AI-generated (Veo watermark) with unknown rights, against the original-or-licensed-templates-only rule; only 720p native.

## 8. What this teaches us
1. Templates must be a single continuous shot with a clear, representative face in every frame (and in frame 0 if reference mode is used), no sunglasses, no partial-face close-ups.
2. For single-dancer templates the pipeline should set the face selector explicitly (`one`) instead of relying on frame 0.
3. FaceFusion fails silently when no face matches. The production pipeline must verify that a swap actually happened (compare face region to the template) and treat "no swap" or distorted frames as a failed render with an automatic refund.
4. Run a detection-only check on every new template before spending GPU on swaps.

## 9. Files
out/session4/s2_B_1080up.mp4 (test 1), out/session4/s2_B_1080up_selectorone.mp4 (variant), out/session4/diagnostics/DIAG_detect_1080up.mp4, out/session4/evidence/ (comparison sheets), results_session4.csv, notes/session4_logs/, scripts/pod_experiments/{run4,run4_selectorone,verify_pod,diag_detect}.sh