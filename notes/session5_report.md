# Session 5 report - Config B on female02 and male02 (2026-11-27)

Question: does Config B (hyperswap_1a_256 + gfpgan_1.4 blend 80) with an explicit `--face-selector-mode one` give clean swaps on a female Indian-style dancer (female02) and a male street dancer (male02)?
Answer: **Yes technically: 8 of 8 renders succeeded (rc=0), and in every frame where a face is visible the swap happened.** The automatic checker flagged every video as FAIL, but only because each template has stretches where no face is visible (see section 3). Quality is my reading of crops; **your 1-5 ratings are still needed** (columns empty in `results_session5.csv`).

## 1. Pod and setup
Pod A40 (46 GB), reached over direct SSH. It arrived EMPTY (no FaceFusion, venv, models or inputs), like Session 4. Rebuilt with `scripts/pod_setup.sh` (about 2 min): tag 3.9.2 = commit decc6c9d8f8e014878624452c6e8fe208726b4ec, onnxruntime-gpu 1.31.0 with CUDAExecutionProvider, `headless-run --help` 470 lines, identical to Sessions 1 and 4. Models were downloaded by FaceFusion on the first run (so the first run's total includes that). Inputs were 4 templates, 6 selfies; selfie22/23 not used.
Flags used for every run (run5.sh): `--processors face_swapper face_enhancer --face-swapper-model hyperswap_1a_256 --face-enhancer-model gfpgan_1.4 --face-enhancer-blend 80 --face-selector-mode one --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90`.

## 2. Measurements (`results_session5.csv`, `notes/session5_logs/`)
| Selfie | Template | Tier | Total s | Processing s | GPU mem peak MiB | GPU util peak % | Output MB |
|---|---|---|---|---|---|---|---|
| selfie6 | female02 | 1080 | 59.1 (first run, includes model download) | 47.37 | 8,651 | 92 | 76.0 |
| selfie17 | female02 | 1080 | 54.0 | 46.99 | 8,023 | 84 | 76.1 |
| selfie8 | female02 | 1080 | 52.7 | 45.90 | 8,231 | 91 | 76.1 |
| selfie2 | male02 | 1080 | 52.0 | 44.84 | 8,903 | 92 | 49.0 |
| selfie4 | male02 | 1080 | 53.1 | 46.35 | 8,583 | 92 | 49.1 |
| selfie28 | male02 | 1080 | 52.9 | 46.03 | 8,127 | 93 | 49.1 |
| selfie6 | female02 | 720 | 45.1 | 37.81 | 8,587 | 94 | 33.3 |
| selfie2 | male02 | 720 | 44.2 | 37.30 | 8,111 | 96 | 26.1 |

- Warm 1080p about 52-54 s per 10 s video (Session 3 on clip01: 45-49 s), 720p about 44-45 s. The A40 was a different host from Session 3, so this is not a strict like-for-like.
- Cost at $0.60/hr: about $0.009 (about Rs 0.8) per 1080p video of pure render time, excluding cold start and setup.
- GPU memory peak 8.0-8.9 GB, so a 16 GB card still fits.
- **File sizes are too big to deliver:** 76 MB (female02 1080p), 49 MB (male02 1080p). Quality 90 on a clean, detailed source gives very high bitrates. The delivery encode (6-10 Mbps) from Session 3 recommendations is still not built.

## 3. Swap verification (`results_session5_verify.csv`, `scripts/verify_swap.py`)
All 8 outputs: right size, 300 frames, 30 fps, 10.0 s. The checker marks a frame "unswapped" when almost no pixels differ from the template.
- female02: 32 of 300 frames unswapped (10.7%), two runs: frames 14-29 and 95-110 (0.47-1.0 s and 3.17-3.70 s).
- male02: 22 of 300 frames unswapped (7.3%): frames 74-76, 78-79, 187, 226-227 and 286-299 (last 0.47 s).
- The unswapped frames are **identical for all three selfies on each template**, so the cause is the template, not the selfie.
- I looked at those frames and at the detection-only diagnostics (`out/session5/DIAG_detect_*.mp4`). In female02 the dancer faces away with the veil over her head, so there is no face to swap. In male02 the face is hidden behind a hand, or his head is bowed at the end. The detector draws a box on every frame where a face is visible (including a partly hand-covered face at frame 77, which was swapped) and none on these frames.
- Verdict: no swap failure. But the checker's automatic FAIL is a false alarm for "no face in the template". For production the right rule is: "frames where the template has no detectable face are expected to stay unchanged". See recommendations.

## 4. Quality (my reading of 100% crops at 4 moments per template, 3 selfies each; not your rating)
female02 (Kathak):
- Swapped faces are clean and sharp, clearly different people, with natural skin blending into the veil and neck. The forehead jewellery (maang tikka), earrings and veil edge are preserved, with no visible seam.
- The dancer's raised hand and the jewellery chain above the forehead did not break the swap.
- Dark-skinned selfie8 (extreme high angle) transferred well, though it reads a little flatter/smoother than the template.
male02:
- Clean at the close-up, mid and far shots, with identity clearly changed and the beard and hair transferred in plausible ways. Glasses selfie28: the glasses rim does not clearly transfer into the output at these crops; I did not inspect more frames.
- Weak spot: frame about 190 (hand moving across the mouth). The hand blur overlaps the lower face; selfie4 and selfie28 show a slightly odd chin/mouth edge there. Short, but a rater may mark it.
- Hair is the template's hair; the dancer's tilting head makes the swapped face look slightly large relative to the head in a few frames.
Both: a 0.5-1 s stretch of the original (unswapped) head turned away is fine because no face shows.

## 5. Recommendations
1. female02 is a good template. Use `--face-selector-mode one` as the default for every single-dancer template.
2. male02 is usable for tests, but the dancer is not Indian and the stretch with the hand across the mouth is the weak spot. For the product, shoot your own templates and keep hands away from the mouth.
3. Fix the checker's rule before production: pass if every frame with a detected face in the template is changed in the output; frames with no detected face in the template are skipped. That needs a detection pass on the template (the `face_debugger` run you already have) or a stored per-template "face frames" list.
4. Build the delivery encode (6-10 Mbps, H.264, 9:16) and measure its cost. Masters of 49-76 MB cannot be shared.
5. Only 3 selfies per gender were tested here, all stock images. Phase 2 still needs 50 consenting selfies including Indian faces, glasses, older faces, and ratings by 3 raters.
6. Do not offer 2K/4K (same conclusion as Session 3).

## 6. Still open
- Your ratings of the 8 videos (identity and artifacts, 1-5).
- Licence and consent items: Pexels licence/release position for both clips (not verified), selfie21/22/23 consent.
- Serverless cold-start cost, delivery encode, a Phase 2 consenting-selfie set.

## 7. Files
Videos `out/session5/` (8 swaps, 2 detection diagnostics); metrics and logs `notes/session5_logs/`; `results_session5.csv`; `results_session5_verify.csv`; scripts `scripts/pod_experiments/{run5,session5_batch}.sh`, `scripts/{verify_swap.py,session5_verify_all.py,session5_upload.ps1,session5_download.ps1}`; plan `docs/SESSION5.md`.

## 8. Addendum (closeout, 2026-11-27) - corrections and results
- Section 3 above is the ORIGINAL v1 checker output and is kept as it was. The FAIL verdicts there were a checker flaw (no-face frames counted as unswapped), not swap failures. With the face-map-aware v2 checker all 8 outputs PASS (`results_session5_verify_v2.csv`); details in `docs/SESSION5.md` (closeout) and the 12-case self-test in `notes/session5_review/checker_v2_selftest.txt`.
- Delivery encodes made (8 Mbps 1080p about 9.9 MB, 6 Mbps 720p about 7.4 MB; VMAF 96.7-98.6 vs masters): `out/session5/delivery/`, `results_session5_delivery.csv`.
- Objective proxies (`notes/session5_review/quality_metrics.csv`): face sharpness 1.05-1.10x the template, face flicker 1.01-1.05x. These do not measure identity.
- Refinement to section 4: for selfie28 the larger sheet shows only a faint ghost of the round rim in a few frontal frames, so glasses are not reliably carried over. In the female02 profile frames the output shows a parted-lip smile where the template's mouth is closed (selfie expression leaking).
- Ratings: still PENDING from you (`notes/session5_review/RATING_SHEET.csv`).
- Licence note: a third-party source labels hyperswap_1a_256 "ResearchRAIL" (not confirmed from an official source); see `docs/MODEL_LICENSE_LEDGER.md`.
