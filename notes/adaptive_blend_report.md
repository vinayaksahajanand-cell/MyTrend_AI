# Per-frame sharpness-matched enhancer blend: build and CPU test (2026-11-30)

CPU only. No Pod, no GPU, no new model render, no upload; nothing existing was modified. Tool: `scripts/adaptive_blend.py` (self-test 25/25, 14 deliberate breaks all caught). Inputs: existing experiment-2 renders of `templates/male02_1080.mp4` with source P002: PLAIN = Y2 (swapper only), ENHANCED = Y0 (swapper + gfpgan_1.4 blend 80), both with the occlusion mask. Outputs (git-ignored): `out/adaptive_blend/` (face-matched) and `out/adaptive_blend_cheek/` (cheek-matched): `analysis.csv`, `weights.csv`, `blended_exact.mp4`, `evaluation_exact.csv`, sheets `sheet_*.png`. Do NOT use `out/adaptive_blend/blended_fast.mp4` (made with an earlier, inexact blend) or `out/adaptive_blend/blended.mp4` (a partial file from a killed run).

## What it does
out(N) = (1 - w(N)) * PLAIN(N) + w(N) * ENHANCED(N). w(N) = clamp((k * S_template - S_plain) / (S_enhanced - S_plain), 0, 1) from the Sobel edge energy of one tracked band (--region face, eye or cheek), median(5) then mean(5) smoothed; frames where the two renders barely differ take their neighbours' weight.

## Bugs found by the tests while building it
1. In ffmpeg 9.1 the blend filter's N starts at 1, which would have given every frame its neighbour's weight; the frame index now comes from the timestamp.
2. ffmpeg's maskedmerge is not exact even with a constant mask (about 54 dB, which skewed edge-energy readings by +3.5% / -6.5%); alphamerge + overlay is bit-exact at weights 0 and 1 (tested with identical frame MD5s).
3. A per-pixel expression took over ten minutes on 1080p; the weight now goes through a 16x16 mask video (24 s for 300 frames at 1080p).
4. A long sum-of-terms formula made ffmpeg fail ("Cannot allocate memory") on realistic weights; it is now a balanced decision tree (regression test: 300 frames, a different weight on almost every frame).
5. `-filter_complex_script` no longer exists in ffmpeg 9.1 (`-/filter_complex` is used, with the old form as a fallback).

## Measurements (edge energy relative to the template, mean of the tracked face frames; a PROXY)
| Render | face mean (mean abs ln) | eye mean (abs ln) | cheek mean (abs ln) | cheek f30 | cheek f44 |
|---|---|---|---|---|---|
| PLAIN (Y2) | 1.004 (0.025) | 1.037 (0.044) | 0.999 (0.052) | 0.913 | 0.902 |
| ENHANCED (Y0) | 1.145 (0.131) | 1.184 (0.164) | 1.221 (0.189) | 1.136 | 1.434 |
| face-matched blend | 1.008 (0.021) | 1.044 (0.048) | 1.006 (0.045) | 0.917 | 0.908 |
| cheek-matched blend | 1.013 (0.021) | 1.051 (0.054) | 1.013 (0.039) | 0.939 | 0.952 |
Weights: face-matched mean 0.117 (25 frames above 0.5; w = 0.12 at frame 30, 0.02 at frame 44); cheek-matched mean 0.169 (37 frames above 0.5; 0.30 at frame 30, 0.17 at frame 44); both 0.00 at the hand-entry frames 72, 73 and 223.

## Frames compared (template / plain / enhanced / blends)
- Frame 44 (soft template): both blends are soft like the plain render and sit naturally on the blurred head; the enhanced render is crisp on a soft head.
- Frame 30 (sharp template): the face-matched blend is as soft as plain; the cheek-matched blend is slightly crisper (between plain and enhanced); the enhanced render still looks closest to the template's crispness in the eyes and beard.
- Frames 72-73: the rim line is faint in both blends (weight 0 there), crisp in the enhanced render. Frame 223: the floating eye is softer than in the enhanced render, but the peeled shape remains (it comes from the mask and geometry, not the enhancer).

## Honest reading
- The blend removes the over-sharp-on-blur problem and softens the enhancer's artifacts, but on this clip the swapper-only render is already at the template's average sharpness, so the gain over simply dropping the enhancer is modest by the numbers (cheek band 0.039 against 0.052, face band 0.021 against 0.025). Its clear gain is against always using the enhancer (cheek 0.189).
- Cost: it needs BOTH renders of each clip (here 80 s + 119 s of processing against 119 s for the enhanced render alone, about +67%), or an in-pipeline implementation that reuses the swapped frames (not built).
- Not established: frames viewed were 30, 44, 71-74 and 221-224 only; edge energy is a proxy that rewards texture; no human ratings; one template and one source image.
