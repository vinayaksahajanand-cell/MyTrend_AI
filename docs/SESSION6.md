# Session 6 - quality optimization (PLAN ONLY, written 2026-11-27)

Status: **PLANNED. NOT STARTED. NO GPU USED. Waiting for the user's explicit approval** (a Pod, model downloads and any install each need a separate yes). Do not mark this session completed until its experiments and your quality review are finished.

## 1. Baseline (Session 5, Config B + `--face-selector-mode one`)
All numbers are from existing files; nothing new was rendered. Evidence: `notes/session5_review/`.
- Swap coverage: corrected checker v2 passes all 8 outputs (every face frame swapped).
- Objective proxies (`quality_metrics.csv`; ratios against the same template frames; the control-region columns stay at 1.00-1.02, so the metric is stable):

| Video | Face sharpness vs template | Face flicker vs template |
|---|---|---|
| female02 1080p (selfie6 / 17 / 8) | 1.08 / 1.07 / 1.07 | 1.05 / 1.04 / 1.03 |
| female02 720p (selfie6) | 1.05 | 1.05 |
| male02 1080p (selfie2 / 4 / 28) | 1.09 / 1.10 / 1.09 | 1.01 / 1.02 / 1.02 |
| male02 720p (selfie2) | 1.06 | 1.01 |

  Reading: swapped faces carry 5-10% MORE edge energy than the template (enhancer crispness, not blur) and 1-5% more frame-to-frame change. Neither is large. 720p has slightly less edge energy than 1080p; the side-by-side crops look near-identical (the face is generated at 256 px either way). These metrics cannot judge identity: that is your rating.
- What I saw in the crops (my reading, NOT a rating; please confirm with the sheets):
  1. Glasses (selfie28): only a faint ghost of the round rim in a few frontal frames; glasses are not reliably carried over.
  2. Hand across the mouth (male02 frames about 165-205): softness/ghosting at the lip-chin edge.
  3. Expression leakage: in the female02 side-profile frames the output shows a parted-lip smile where the dancer's mouth is closed (looks like the selfie's expression).
  4. Possible slight skin-tone difference between swapped face and neck/hands on female02 (to confirm by eye).
  5. Template-limited, not defects: no swap where the dancer faces away or the face is hidden (female02 frames 14-29 and 95-110; male02 frames 74-76, 78-79, 187, 226-227, 286-299).
- Delivery encodes (8 Mbps 1080p, 6 Mbps 720p): VMAF 96.7-98.6 vs the masters, 9.9 MB / 7.4 MB files. Details in `docs/SESSION5.md`.

## 2. Licensing gate that shapes this plan
`docs/MODEL_LICENSE_LEDGER.md` was updated 2026-11-27. A third-party mirror labels hyperswap_1a_256 "ResearchRAIL" (not confirmed from an official source). Unknown counts as NO. If that is right, the swapper used in all tests cannot ship commercially, so tuning hyperswap-specific options has limited value. Therefore the plan favours experiments whose lessons carry over (masking, expression, pixel boost) and adds ONE test of a possibly licence-clean swapper family. Every new model below is a private test only, and every download needs your approval first.

## 3. Proposed experiments (priority order, one change at a time vs a re-rendered baseline)
Segments were cut locally (frame-exact, CPU) with matching face maps: `templates/male02_seg150-230_1080.mp4` (80 frames, hand-across-mouth), `templates/male02_seg040-120_1080.mp4` (80 frames, frontal faces), `templates/female02_seg030-095_1080.mp4` (65 frames, profile then frontal), maps in `notes/face_maps/`. `scripts/make_segments.py` rebuilds them.
Every run uses the Session 5 flags (hyperswap_1a_256 + gfpgan_1.4 blend 80, selector `one`, libx264 q90) except the one change.

| # | Issue | Proposed change | Test pairs | Expected improvement | Trade-offs / risks | Success measure |
|---|---|---|---|---|---|---|
| E1 | Hand across the mouth, lip/chin edge softness | add occlusion mask: `--face-mask-types box occlusion --face-occluder-model xseg_1` (new model, about 70 MB; ledger: unknown) | male02 seg 150-230 with selfie2 and selfie28 (+ 2 baseline renders) | hand stays on top of the swapped face with a clean edge | occluder can punch holes in beard/hair/glasses; adds some time | you rate the segment's artifacts at least +1 over baseline; v2 checker PASS; no new holes in the other face frames; run time rise under 20% |
| E2 | Selfie expression leaks into the dancer (smile on closed mouth), side profile | add `expression_restorer` (LivePortrait, `--expression-restorer-factor 80`, order swapper, restorer, enhancer; new model set, ledger: unknown) | female02 seg 30-095 with selfie6 and selfie17 (+ 2 baselines) | mouth/eyes follow the dancer's performance | about +60% time (Session 1: +27 s per 300 frames at 720p); NOT deterministic (a retry can differ); may soften or alter identity | blind A/B on 5 frames: variant matches the dancer's mouth in at least 4 of 5; identity rating not lower than baseline by more than 0.5; face flicker ratio at most 1.05 |
| E3 | Skin-tone / detail at 1080p (also helps face sharpness) | `--face-swapper-pixel-boost 512x512` (parameter only, no new model) | female02 seg 030-095 with selfie6 and selfie17 (baselines shared with E2) | finer facial detail at 1080p; Session 1 saw only a subtle effect at 720p | small time rise (Session 1: about +2 s); possible ringing/over-sharpening | you prefer the variant in at least 4 of 6 face crops; face sharpness ratio stays at most 1.15; flicker ratio at most baseline + 0.02 |
| E4 | Glasses and licence-clean path | swap `--face-swapper-model hyperswap_1a_256` for `ghost_3_256` (new model; reported Apache-2.0 by a third party only, UNVERIFIED) | male02 seg 040-120 with selfie28 (glasses) and selfie2 (+ 2 baselines); female02 seg 030-095 with selfie6 (baseline shared) | learn how much quality a different swapper family loses or gains, and whether glasses survive | probably lower identity fidelity than hyperswap; dependency on an identity encoder with its own licence | v2 checker PASS; your identity and artifact ratings within 0.5 of baseline would justify pursuing the clean path; note glasses visible yes/no |

Dropped on purpose (low value or wrong time):
- hyperswap_1b/1c and other hyperswap variants: same licence family and same open question as 1a; unlikely to solve glasses.
- CodeFormer and other enhancers: licence concerns (CodeFormer believed non-commercial) and identity-drift risk; blend/weight tuning only after the swapper question is settled.
- Face-detector tuning: the unswapped frames are faces genuinely not visible, nothing to gain.
- 2K/4K: face is generated at 256 px, so higher output resolution does not add facial detail.

Zero-GPU mitigation for glasses (product side, not a model fix): add a selfie quality check/hint at upload ("remove glasses for best likeness"). Worth deciding whatever E4 shows.

## 4. GPU plan and estimate (unconfirmed)
- Renders: E1 4 runs, F1 baselines 2, E2 2, E3 2, M2 baselines 2, E4 3 = 15 short runs of 65-80 frames, about 25-35 s each, so about 8-10 min of pure render.
- New model downloads (FaceFusion fetches them on first use): xseg_1 about 70 MB, the LivePortrait set, ghost_3_256. Sizes of the last two not checked; allow 3-8 min in total.
- If the Session 5 Pod was stopped or migrated, expect the same empty state as Sessions 4-5: rebuild with `scripts/pod_setup.sh` (about 2 min) plus upload (2-3 min). Pod status is unknown to me; I will only use what you tell me.
- Total Pod time about 25-35 min, which is about $0.25-0.35 at the A40 rate seen so far ($0.60/hr). Estimate only.
- Dropping E4 saves about 5 min. Dropping E2 saves about 8 min (its download is the biggest unknown).

## 5. Timeline to finish Session 6 (estimate)
CPU prep after approval (run script, per-experiment configs, ledger rows, checks) 1-1.5 h; GPU session 30-40 min; downloads and objective metrics 30 min; your blind A/B and ratings 30-45 min; final report 30 min. About half a working day end to end, of which about 40 min is billed GPU time.

## 6. Approvals needed from you
1. Approve a Pod for Session 6 (which Pod, and whether to rebuild it if empty).
2. Approve the model downloads: xseg_1, LivePortrait set (E2), ghost_3_256 (E4). Each stays a private test until its ledger row is verified.
3. Choose the experiment set. Recommended: E1, E3, E2, E4. Fallback if you want the cheapest useful run: E1 + E3 only.
4. Confirm the lifecycle rule in `CLAUDE.md` applies to this Pod (stop only, never terminate) or tell me to leave stopping to you.

## 7. After the GPU run (CPU)
Download everything to new folders `out/session6/` and `notes/session6_logs/`, run checker v2 with the sliced face maps, `scripts/analyze_quality.py` metrics for the variants, build side-by-side sheets (baseline vs variant, same frames), give you a blind A/B sheet with shuffled labels, then write `notes/session6_report.md`. No ratings will be invented.
