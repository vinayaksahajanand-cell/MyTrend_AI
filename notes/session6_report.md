# Session 6 report: E1 (occlusion mask) and E3 (pixel boost), run 2026-11-27

Written 2026-11-28 from the saved logs and CSVs (`results_session6*.csv`, `notes/session6_logs/`). Private technical testing only; no model in the pipeline has a verified commercial licence (`docs/MODEL_LICENSE_LEDGER.md`). **No human ratings exist yet**: everything below about quality is a machine metric, not a judgement.

## 1. What was run
- Pod `ps5kgq72hxzyo1`, A40, driver 595.112.07, rebuilt with `pod_setup.sh` after approval; container start about 08:37:19 UTC (proxy value), batch 08:47:32 to 08:53:48 UTC.
- 8 renders, Config B baselines and variants in the same session: E1 (`--face-mask-types box occlusion --face-occluder-model xseg_1`) x2 on male02 seg 150-230 (selfie2, selfie28); E3 (`--face-swapper-pixel-boost 512x512`) x2 on female02 seg 030-095 (selfie6, selfie17); 4 baselines. All 1080p.
- Batch token: `SESSION6_BATCH_SUCCESS renders_succeeded=8 of 8`.
- Helper-model downloads (approved, 13 files, about 1.68 GiB) are listed in `notes/session6_logs/models_downloaded_this_session.txt`.
- E2 (expression restorer) and E4 (ghost_3_256) were deferred and not run.

## 2. Results (from `results_session6.csv`)
| # | Selfie | Variant | Total s | Processing s | GPU peak MiB | Output MB | Checker v2 |
|---|---|---|---|---|---|---|---|
| 1 | selfie2 | B | 51.8 (cold: model load) | 29.9 | 8233 | 13.3 | PASS |
| 2 | selfie2 | E1 | 73.4 | 65.2 | 9313 | 11.7 | PASS |
| 3 | selfie28 | B | 37.3 | 30.3 | 7755 | 13.2 | PASS |
| 4 | selfie28 | E1 | 67.8 | 60.5 | 8893 | 11.6 | PASS |
| 5 | selfie6 | B | 35.6 | 28.7 | 7631 | 17.3 | PASS |
| 6 | selfie6 | E3 | 36.3 | 29.4 | 10197 | 17.1 | PASS |
| 7 | selfie17 | B | 36.0 | 29.1 | 8141 | 17.1 | PASS |
| 8 | selfie17 | E3 | 37.2 | 29.8 | 9937 | 17.1 | PASS |

- All 8 PASS the face-map-aware checker v2; all 8 downloaded and SHA-256 matched the Pod's list (`results_session6_verify.csv`, `notes/session6_logs/download_verify.txt`). A second local copy is in `out/session6_backup/`.
- Render 1 was the cold first render (model load); its timing is not comparable. Baseline processing without it: about 28.7 to 30.3 s.

## 3. Comparison with the same-session baselines (`results_session6_compare.csv`)
| Pair | Processing time vs baseline | GPU peak vs baseline | Face sharpness ratio (baseline to variant; template = 1.00) | Face flicker ratio (baseline to variant) |
|---|---|---|---|---|
| E1 selfie2 | +118% (29.9 to 65.2 s; the baseline was the cold render, so this overstates it) | +1080 MiB | 1.13 to 1.05 | 1.008 to 1.001 |
| E1 selfie28 | +100% (30.3 to 60.5 s) | +1138 MiB | 1.14 to 1.04 | 1.014 to 1.003 |
| E3 selfie6 | +2.2% | +2566 MiB | 1.094 to 1.098 | 1.032 to 1.036 |
| E3 selfie17 | +2.7% | +1796 MiB | 1.082 to 1.086 | 1.021 to 1.024 |

Machine reading, not a verdict:
- **E1** roughly doubles processing time (about 60 to 65 s against about 30 s). Its face sharpness and flicker move closer to the template. The metric cannot tell whether the hand-over-mouth artefact (male02 frames about 165 to 205, seen in Session 5) improved; that needs your eyes.
- **E3** costs about 2 to 3% more time and 1.8 to 2.6 GiB more GPU memory, and the sharpness and flicker metrics barely move. It is cheap, but the metrics show no gain; whether it looks better is unknown.
- A 4090-class card or a 24 GB card would still fit both (peak about 10.0 GiB), a point for the later cost model.

## 4. Cost (processing-only and allocated, as CLAUDE.md requires)
- Rate used: $0.60/hr (you confirmed $0.59 earlier; the cap used $0.60).
- Processing-only cost of the 8 renders: about $0.045 (sum of `processing_only_cost_usd`), about $0.0057 per video.
- Render wall-time cost (about 375 s in total): about $0.063.
- Pod total, from the Session 6 cost report written during the run: **28.4 minutes, about $0.284 against the $0.30 / 30-minute cap**. That gives an **allocated average of about $0.036 per successful video** (8 of 8 succeeded, 0 failed), including rebuild, downloads and idle time. The Pod's Stop timestamp is not stored in this repo, so the 28.4-minute figure is taken from that report and is not independently re-derivable here.
- Setup and rebuild, not rendering, dominated the cost. A render is about $0.005 of GPU time; the Pod time around it is the real price, which is the case for the persistent image (Phase 3).
- One avoidable loss: a polling command of mine overran the tool limit and left the Pod idle for about 4 minutes (about $0.04).

## 5. Not established
- Any human quality judgement: the blind A/B pairs `notes/session6_review/blind_E1_s2.jpg`, `blind_E1_s28.jpg`, `blind_E3_s6.jpg`, `blind_E3_s17.jpg` are waiting for your rating; the answer key is in `notes/session6_review/KEY_open_after_rating` (open it only after rating).
- Whether E1 fixes the mouth-occlusion artefact; whether E3 improves skin or detail.
- Whether the checker's PASS means a good face: it catches missing swaps, not distorted faces.
- Licence status: `hyperswap_1a_256` (ResearchRAIL), `arcface_w600k_r50` (non-commercial), `xseg_1` and `yoloface_8n` (GPL-3.0) are used in these renders; all labels are as declared in FaceFusion's source and unverified.
- The two selfies used here (selfie2, selfie28) and selfie6 / selfie17 are stock previews or unconfirmed; none is an authorized, consenting selfie (`notes/ct_eval/authorized_selfies.json` is empty).

## 6. Recommendation
Keep Config B as the default. Decide E1 and E3 after your ratings: if E1 clearly fixes the hand-over-mouth artefact it may be worth doubling the render time for templates that have such moments; E3 is cheap enough to enable by default only if you see a visible gain. Re-run the decision on the consenting-selfie set, not on stock previews.
