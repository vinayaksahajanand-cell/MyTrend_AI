# Phase 0 baseline: identity similarity and landmark geometry of the M2/M3 outputs (2026-11-30)

CPU only, local. No Pod, GPU, upload, model download or render. No video, source image, model file, pipeline setting, allowlist or `CLAUDE.md` entry was changed; no politician image was used. The two source photos were only READ locally (nothing uploaded, so the upload gate was not involved); the allowlist stays EXPIRED. The script writes numbers only, never face crops. (For one sanity check I drew the detected points on six frames in the scratchpad folder, outside the project, to confirm the detector and landmarks sit on the faces; they do.)

## What was installed (isolated)
- Virtual environment `.venv_identity/` in the project root (Python 3.12.10; added to `.gitignore`). Nothing was installed into any other Python environment or any project dependency file.
- Packages (`pip list`): `numpy 2.5.5`, `onnxruntime 1.32.0` (CPU build), plus the dependencies pip pulled in: `flatbuffers 25.12.19`, `packaging 26.4`, `protobuf 7.36.2`; `pip 25.0.1` came with the venv. No other package (no OpenCV, Pillow or insightface); ffmpeg (already installed) decodes pixels.
- Models used (already on this PC in `infra_models/facefusion-3.9.2/`, not downloaded): `yoloface_8n` (face box + 5 landmarks), `arcface_w600k_r50` (identity embedding), `2dfan4` (68 landmarks).
- Code: `scripts/identity_measure.py` (new; self-test 11/11 passes). Pre-processing follows FaceFusion 3.9.2 as read from its source at the pinned commit by a helper agent (second-hand reading), re-implemented in numpy: 640x640 detector with bottom/right padding, ArcFace 112x112 crop from the 5-point `arcface_112_v2` template, 2dfan4 crop scale 195/box size.

## What was measured
Same inputs as the last session, nothing re-rendered: M2 = template `M2_nana_seg0.0-5.4.mp4` vs output `M2_P003_rohit.mp4` vs source `selfies/consent/P003_rohit.jpg` (byte copy of `img_rohit.jpg`); M3 = template `M3_ironman_seg0.6-5.2_sq496.mp4` vs output `M3_P002_virat.mp4` vs source P002 (`img_Virat_Kohli.jpg`). 14 frames per clip, evenly spaced (frames 2 to 135); every frame had a detected face in both template and output. Raw numbers: `out/identity_baseline/M2.json|csv`, `M3.json|csv`.

## Result 1: ArcFace identity similarity (means over 14 frames)
| | out ~ source | out ~ template | source ~ template | dominance S = out~src - out~tpl | frames where output is closer to the source |
|---|---|---|---|---|---|
| M2 Nana Patekar (P003) | **0.708** (0.695-0.737) | 0.231 (0.18-0.27) | -0.004 | **0.478** | 14 of 14 |
| M3 Iron Man (P002) | **0.813** (0.801-0.821) | 0.067 (0.02-0.09) | -0.030 | **0.746** | 14 of 14 |
Checks that the pipeline behaves sensibly: source and movie actor are unrelated in embedding space (about 0), output frames agree with each other strongly (0.949 and 0.978, so the swapped identity is stable over time), template frames agree with each other 0.922 and 0.946 (adjacent frames of one shot).
Reading: as the ArcFace encoder sees it, the output is already clearly the source person, not the movie actor.

## Result 2: landmark geometry (frontal-ish frames only: |yaw proxy| below 0.12; 11 of 14 frames for M2, 14 of 14 for M3)
Only ratios whose source-vs-template gap exceeds twice the template's own frame-to-frame spread and 3% are scored ("position": 0 = same as the movie face, 1 = same as the source photo).
| | M2 | M3 |
|---|---|---|
| ratios that differ enough to score | 5 of 9 | 3 of 9 |
| position per scored ratio | eye-span/face-width 0.38, nose width 0.63, mouth width 0.35, eye-to-chin/face-width 0.04, nose length 0.23 | mouth width -1.42, eye-to-chin/face-width 0.17, nose length 0.56 |
| mean position (clipped to -0.5..1.5) | **0.33** | **0.08** |
| 68-point shape distance (Procrustes, in eye spans): out~template / out~source / source~template | **0.018** / 0.055 / 0.064 | **0.021** / 0.115 / 0.124 |
Reading: the output's face proportions stay close to the movie face; they moved roughly 0 to 40% of the way toward the source photo (the shape distance to the template is only about 17-28% of the template-to-source distance). Face height (eye-to-chin), jaw and chin widths barely moved. This agrees with the audit's top-ranked cause (the swapper transfers an identity signature, not the skull and jaw geometry).

## Result 3: expression preservation (output vs template landmarks, over the sampled frames)
Mouth-opening correlation 0.95 (M2) and 0.72 (M3); eyebrow-height correlation 0.43 (M2) and 0.97 (M3). Mouth and brow correlations are only meaningful when that feature actually moves in the shot; M3's mouth stays mostly closed and M2's brow hardly moves, so the two lower values mostly reflect low variation, not lost expression.

## The two numbers disagree, and that matters
ArcFace says the identity is already strongly the source (0.71, 0.81); geometry says the face still has the movie character's proportions. ArcFace similarity is therefore close to saturated, and an increase of `--face-swapper-weight` (which only moves the embedding the swapper receives) may raise the ArcFace score a little without moving geometry much. I earlier recommended weight as the first test; this baseline lowers my expectation for how much it can do for the geometry, though it is still the cheapest experiment and the only identity-strength flag of the existing model. Geometry (not ArcFace) is the metric that can still improve and so decides Phase A.

## Limitations and biases
ArcFace similarity
- **Circular:** the swapper is steered by this same encoder (`arcface_w600k_r50`), so the score measures what the model optimises. High values do not prove a person would see the output as that person. No independent recogniser is available locally; adding one means a new model download.
- **Saturates:** once the embedding is close, more weight cannot show up as a bigger number; it also does not see geometry, texture, skin tone, hair or head shape.
- **Uncalibrated:** cosine values from this model were not calibrated on this data; there is no validated "same person" threshold here. The template-vs-template 0.92-0.95 comes from adjacent frames in one shot, so it is not a same-person benchmark.
- **One source photo each:** the source embedding depends on that photo's pose, light and expression.
- **Small and dependent sample:** 14 frames from one continuous shot per clip, 2 clips, 2 people; no confidence intervals; frames are strongly correlated.
- **Re-implemented preprocessing:** numpy bilinear/area sampling and a least-squares similarity fit instead of FaceFusion's cv2 and RANSAC, no CLAHE, no rotation search; small numeric differences from FaceFusion's own embeddings are likely.
Landmark geometry
- **Landmarks are model estimates** (2dfan4): typical error of a few percent of face width, larger on soft, blurred or re-encoded frames; the jaw-contour points (0-16) are the least reliable and are exactly the ones that carry face shape.
- **2D ratios depend on pose and expression:** the source photo is one snapshot with its own pose (yaw proxy 0.085 and 0.092) and expression (a smile widens the mouth); template yaw proxy ranges up to 0.19 in M2. The frontal threshold (0.12) is my choice and not validated; ratios that mostly reflect expression (mouth width, eye-to-mouth) are unreliable, e.g. the -1.42 for M3 mouth width is most likely a closed mouth in the shot against a smiling source photo, not a real reversal.
- **"Position" is unstable when a gap is small** (it divides by the gap): only 5 and 3 ratios qualified, so the means (0.33, 0.08) are rough; a single ratio can swing them.
- **The landmarker may follow the target pose** on the swapped face, which can make the output look more like the template than it perceptually is; or the reverse. The metric cannot separate the two.
- **Not measured at all:** hair, hairline, ears and outer head outline (outside the swapped crop), skin tone and texture, eye colour, beard density. A viewer's sense of "who this is" uses them.
- Expression correlations use 14 samples and low-variance features (see Result 3).

## Next (not started)
Phase A (weight 0.75 and 1.0, existing model) and any new render need your separate approval of: fresh source permissions (P002/P003 are EXPIRED; politician images stay excluded), a Pod session, and a cost cap. Before that I suggest we agree what counts as success in geometry terms (for example mean position above 0.5 with ArcFace dominance not lower and naturalness not worse), since the baseline is 0.33 (M2) and 0.08 (M3).
