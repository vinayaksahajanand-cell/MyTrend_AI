# Session 6 preflight (CPU only, 2026-11-27)

Status: **PREPARED. NO GPU WORK HAS RUN.** No Pod was started, nothing was installed, no model was downloaded. Scope approved by the user on 2026-11-27: **E1 (occlusion mask) and E3 (pixel boost 512) only**. E2 (expression restorer / LivePortrait) and E4 (ghost_3_256) are deferred. Procedure: `docs/SESSION6_RUNBOOK.md`. Licence facts: `docs/MODEL_LICENSE_LEDGER.md`.
Where this file differs from `docs/SESSION6.md`, this file is newer and wins (section 2).

## 1. Approvals on record (from the user, 2026-11-27)
- Pod: the A40 Pod `kcf35yr14r9r48` only, started manually by the user. No other Pod.
- Limits: at most 30 minutes running time and at most $0.30, assuming a verified hourly rate of $0.60. The user checks the real rate in the RunPod Console before GPU work. If the rate is higher, or more than 30 minutes are needed: stop and ask.
- Private testing only. No production approval. Private testing does not remove licence obligations.
- Not allowed: E2, E4, LivePortrait models, ghost_3_256, any unrelated GPU experiment, API-based Pod management (the API key returns HTTP 401), terminating or deleting the Pod or its storage.
- If the Pod is empty: inspect `pod_setup.sh` first, report what it does, and ask before running it (section 7 of the runbook).
- The user stops the Pod manually after I report that the GPU work is complete.

## 2. Corrections to SESSION6.md
| SESSION6.md said | Verified now |
|---|---|
| E1 needs a "new model" download, xseg_1 about 70 MB | `xseg_1.onnx` (70.3 MB) was ALREADY auto-downloaded on fresh Pods in Sessions 2, 4 and 5: FaceFusion's face masker always fetches it, even when the swap uses only the box mask. E1 is the first time it is executed. Approving "the xseg_1 download" cannot be separated from running FaceFusion on an empty Pod |
| Ledger said hyperswap_1b/1c = "E3", ghost = "E5" | Ledger corrected: E3 is pixel boost with hyperswap_1a_256 (no new model); ghost is E4 and deferred; hyperswap_1b/1c dropped |
| 15 renders, 25-35 min | Approved batch is 8 renders (E1, E3 and 4 baselines); estimate below |
| (not mentioned) | The GFPGAN enhancer pass and the expression restorer also honour the occlusion mask: each runs its own occluder on its own crop (FaceFusion 3.9.2 source). So a hand over the face should not be repainted by the enhancer, and E1 can work as configured |

## 3. What was verified
1. **Inputs.** `templates/male02_seg150-230_1080.mp4` (80 frames) and `templates/female02_seg030-095_1080.mp4` (65 frames): 1080x1920, 30 fps, H.264 yuv420p, no audio, full decode without errors. (`male02_seg040-120_1080.mp4` exists but is E4-only and is NOT uploaded.) Selfies 2 (768x1024), 28 (600x900), 6 and 17 (2048x1365) are valid. Face maps `notes/face_maps/` match the Session 5 no-face frames (male seg 150-230 excludes frames 37, 76, 77; female seg has no excluded frames).
2. **Baseline and checker.** All 8 Session 5 outputs decode fully. Checker v2 on slices of two Session 5 outputs against the segment face maps: both PASS, 100% of face frames swapped, so the face-map slicing is aligned.
3. **Scripts and config.** FaceFusion 3.9.2 (commit decc6c9), venv `/workspace/ffenv`. Baseline B flags are identical to `run5.sh`. E1 and E3 flags are valid in the recorded `--help` and in FaceFusion's own choices (512x512 is a valid pixel boost for hyperswap_1a_256).
4. **Why re-render the baseline.** (a) E1's "run time rise under 20%" needs a same-segment, same-Pod timing: Session 5's 52 s included about 19 s of fixed start-up, so it cannot be scaled to 65-80 frames. (b) The segments are CRF-12 re-encodes of the originals (PSNR 54.5 dB male, 51.3 dB female against the original frames): near-identical but not bit-identical. (c) One change at a time against a baseline from the same session. Cost: about 2 minutes, about $0.02. The sliced Session 5 outputs remain a free extra reference.
5. **E3 mechanics.** Pixel boost 512 runs the swapper on a 2x2 grid of 256-px tiles of a 512-px crop (4x the swapper work), no extra model, no extra download. Detail is still limited by the 256-px model; watch for tile seams. Session 1 only tested pixel boost together with the expression restorer, so this is its first isolated test.
6. **Simulation.** The Pod scripts and the CPU tools were tested end to end on this PC with a fake FaceFusion stub and stand-in videos (wrong Pod id aborts; all 8 renders run in order; metrics, checksums and "models downloaded this session" are produced; the verifier catches a missing and a corrupted file). No GPU was involved, so FaceFusion's real behaviour is still unproven until the run.

## 4. The 8 approved renders (exact commands)
Common flags (the Session 5 baseline, unchanged): `--processors face_swapper face_enhancer --face-swapper-model hyperswap_1a_256 --face-enhancer-model gfpgan_1.4 --face-enhancer-blend 80 --face-selector-mode one --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90`
E1 adds `--face-mask-types box occlusion --face-occluder-model xseg_1`. E3 adds `--face-swapper-pixel-boost 512x512`.

| # | Selfie | Segment | Variant | Output name |
|---|---|---|---|---|
| 1 | 2 | male02_seg150-230_1080 | B (cold first render) | s2_B_male02_seg150-230_1080.mp4 |
| 2 | 2 | male02_seg150-230_1080 | E1 | s2_E1_... |
| 3 | 28 | male02_seg150-230_1080 | B | s28_B_... |
| 4 | 28 | male02_seg150-230_1080 | E1 | s28_E1_... |
| 5 | 6 | female02_seg030-095_1080 | B | s6_B_... |
| 6 | 6 | female02_seg030-095_1080 | E3 | s6_E3_... |
| 7 | 17 | female02_seg030-095_1080 | B | s17_B_... |
| 8 | 17 | female02_seg030-095_1080 | E3 | s17_E3_... |

`scripts/pod_experiments/run6.sh` refuses any other combination (exit 2), so E2, E4 and extra selfies cannot run by accident. Print the exact command lines without a GPU: `DRY_RUN=1 bash scripts/pod_experiments/run6.sh <selfie> <segment.mp4> <B|E1|E3>`.
Expected outputs: 8 MP4s, 1080x1920, 30 fps, 80 frames (male) or 65 (female), roughly 13-16 MB each (extrapolated from Session 5 bitrates), plus logs, metrics, GPU samples, SHA-256 list, model manifest. Expected checker v2 result: male 77 counted face frames and 3 excluded; female 65 counted; all PASS.

## 5. Time and cost estimate (not measured; labelled estimates)
- Per render (Session 5 logs: first frame about 12 s start-up, then about 0.11 s per frame, about 7 s outside processing): 80 frames about 28 s, 65 frames about 26 s. E1 adds the occluder twice per frame (swapper and enhancer): assume +10-20%. E3 adds a few seconds at most. Renders total about 4-5 minutes; processing-only cost about $0.04 (about $0.005 per render).
- Pod time: about 12-15 min if the Pod still has FaceFusion, 16-20 min if it must be rebuilt, plus slack for hand-offs: plan for 20-30 minutes, about $0.20-0.30 at $0.60/hr. The batch script has a 15-minute render time guard; the runbook has checkpoints at 15 and 25 minutes.
- Not covered: storage charges while the Pod is stopped (check RunPod billing).

## 6. Licences: unresolved risks (details and sources in the ledger)
Nothing here is verified from a licence text. FaceFusion's repo has no licence body (LICENSE.md is two lines), the model repos have no model cards, and the ResearchRAIL text could not be found.
1. **hyperswap_1a_256**: FaceFusion's own code declares `ResearchRAIL`. Treat as not commercial. It is the swapper used in every test.
2. **arcface_w600k_r50**: declared `Non-Commercial` (InsightFace); InsightFace's README says its trained models are for non-commercial research only. Used in every render.
3. **xseg_1** (E1): declared `GPL-3.0` (DeepFaceLab). How GPL applies to weights in a hosted service is a lawyer question.
4. **yoloface_8n** (the face detector, used in every render): declared `GPL-3.0` (derronqi), built on Ultralytics YOLOv8 (AGPL-3.0). Weights terms not stated.
5. **gfpgan_1.4**: declared `Apache-2.0`, but only a declaration; the training data (FFHQ) terms were not checked.
6. **Downloaded but not executed**: kim_vocal_2 (declared Non-Commercial) and bisenet_resnet_34 (MIT code, but trained on CelebAMask-HQ, which restricts use to non-commercial research and bars commercial use of "derived data"). They land on the Pod disk anyway; no flag skips them.
7. **Not verified at all**: 2dfan4, fan_68_5 (declared OpenRAIL-M), fairface (declared CC-BY-4.0; predicts race, gender and age, so it has privacy implications), nsfw_1/2/3 (declared Apache-2.0, Apache-2.0, MIT; executed on every video run).
8. **Download integrity**: FaceFusion validates each file with a CRC32 from a `.hash` file fetched from the same host; that detects corruption, not tampering. The Hugging Face provider can fall back to `hf-mirror.com`, a third-party mirror.
9. **FaceFusion itself** is labelled OpenRAIL-AS but the terms were not found: the use restrictions on synthetic faces are unknown to us.
Actions suggested (none taken): ask the FaceFusion author for the OpenRAIL-AS and ResearchRAIL texts and per-model weight licences; use the InsightFace licensing contacts named in its README; lawyer review of GPL/AGPL items; plan a licence-clean swapper, recogniser and detector before Phase 3.
Also open from earlier: Pexels licence position of the two source clips; consent for selfie21/22/23; the selfies used here are stock-style images, so keep all outputs private.

## 7. Success measures (from SESSION6.md; the human part is the user's)
- **E1**: user's blind rating of the segment's artifacts at least +1 over baseline; checker v2 PASS; no new holes in other face frames (visual); processing time rise under 20% (use a warm pair; the first render is cold).
- **E3**: user prefers the variant in at least 4 of 6 face crops; face sharpness ratio at most 1.15; flicker ratio at most baseline + 0.02.
`scripts/session6_compare.py` computes the objective parts and builds blind A/B sheets (shuffled, key stored separately). It never enters a rating.

## 8. Still open
- Real FaceFusion behaviour on the Pod (only the GPU run can show it).
- Whether the Pod is intact or empty (third time running: assume empty until the pre-flight says otherwise).
- RunPod API authentication (HTTP 401): not needed for this plan; the user starts and stops the Pod.
- The user's Session 5 ratings are still PENDING; Session 6's blind A/B does not depend on them.
- `docs/STATUS.md` and `docs/SESSION6.md` were not edited in this preparation.
