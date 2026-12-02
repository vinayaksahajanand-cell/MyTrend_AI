# Casual & Trending Video Evaluation: plan with the user's defaults (2026-11-27)

Status: **CPU preparation done. GPU NOT started.** Sequencing set by the user: complete Session 6 first, review its results, then run this evaluation. Nothing here changes Session 6 or its eight approved renders. Internal technical test only: no product claim, no customer-facing pricing.

## 1. Defaults chosen by the user
Existing footage we control or synthetic test footage; generated test audio; no stock-licence, performer-release or music-licence research; **Option A** (5 renders + 3 detection-only runs); rate **$0.59/hr**; selfies only if the user's own or authorized, otherwise synthetic identities.

## 2. Two separate questions, scored separately
- **Face-swap compatibility:** does FaceFusion Config B keep the identity across poses, angles, expressions, light, motion and cuts?
- **Video-edit compatibility:** do the cuts, transitions, timing, effects, audio and style survive?

## 3. What exists (all built on this PC, CPU only, nothing downloaded)
| Item | File | Notes |
|---|---|---|
| CT3 synthetic multi-cut template | `templates/ct3_synth_multicut_1080.mp4` | 1080x1920, 30 fps, 300 frames, H.264 + AAC stereo 44.1 kHz. Built from the female02 source: 8 shots, 7 cuts on a 120 BPM beat (frames 45, 75, 105, 135, 165, 195, 240), punch-in zoom cuts (1.5x, 1.6x), an animated zoom punch, a white-flash transition (frames 193-197), a step speed change (1x to 0.5x at frame 260), a yellow sticker overlapping the face edge (frames 105-134) and a caption bar (frames 135-194). Face height 285-501 px. Loudness -14.2 LUFS |
| Generated audio | inside CT1/CT2/CT3 | synthetic kick, hat and drone, plus a 2.5 kHz 24 ms click at each cut (CT3) or at 2, 4, 6, 8 s (CT1/CT2) for objective sync checks. No licence issue |
| CT1 single-shot control | `templates/ct1_female02_audio_1080.mp4` | female02 + generated audio. Video stream bit-identical to `female02_1080.mp4` (same MD5), so it is comparable with Session 5. Same performer and footage as CT3, so **CT1 vs CT3 isolates the effect of the edit** |
| CT2 single-shot control | `templates/ct2_male02_audio_1080.mp4` | male02 + generated audio, video bit-identical. Its hand-across-the-mouth stretch is the closest stand-in we have for a cup at the mouth |
| Ground truth and expected face map | `notes/ct_eval/ct{1,2,3}_ground_truth.json`, `ct3_expected_face_map.json` | the CT3 map is DERIVED from the female02 map through the edit geometry (expected, not detected): validate it with the detection-only run |
| Builders | `scripts/ct_make_template.py`, `scripts/ct_make_single_shot.py` | refuse to overwrite |
| Edit checker | `scripts/ct_edit_check.py` | tested on 8 stand-in outputs (below) |
| Authorization gate | `notes/ct_eval/authorized_selfies.json` | EMPTY (section 5) |

**Coverage limits, stated plainly.** The project has no casual-street or cafe footage and local tools cannot generate realistic people. CT1/CT2 are stand-ins, so the evaluation does NOT cover the street-walk or cafe categories; it covers single-shot vs multi-cut, audio and edit survival. Real casual footage needs an original shoot later. Fashion, vlog, cinematic and reaction categories are not covered either.

## 4. Option A matrix (5 renders + 3 detection-only), Config B
Config B = hyperswap_1a_256 + gfpgan_1.4 blend 80, `--face-selector-mode one`, libx264 q90, 1080p native, FaceFusion's default audio handling (no audio flags: tests what it does by default). No cross-gender mixing. No E1/E2/E3 variants here.

| # | Template | Selfie role |
|---|---|---|
| 1 | CT1 (female02 single shot + audio) | F1 |
| 2 | CT1 | F2 |
| 3 | CT2 (male02 single shot + audio) | M1 |
| 4 | CT3 (synthetic multi-cut) | F1 |
| 5 | CT3 | F2 |
| D1-D3 | detection-only on CT1, CT2, CT3 | none |

Note: D1 and D2 duplicate Session 5 detection (identical video streams, maps already in `notes/face_maps/`). They cost about 80 s together (about $0.013) and serve as a same-Pod consistency check; dropping them is optional. D3 is the one that validates the derived CT3 map. Conditional extras, only if the baseline fails a specific criterion and only with approval: selector-mode variants for CT3 (about 3 renders), E1 occlusion, E2 expression restorer.

## 5. Gates
- **Faces (BLOCKING for the GPU run).** *[Updated 2026-11-28: the consent and authorization requirement was removed from the project rules; every person whose face is used must still be an adult (18+). The run scripts and `notes/ct_eval/authorized_selfies.json` still enforce the old gate until the owner approves an update; the owner's own `selfies/myselfie.jpg` is the input that passes it today.]* Original note: None of the available selfies is verified as the user's own or authorized for this test: they are stock previews or have unconfirmed consent. Synthetic identities would need a face generator, which is not installed. The run scripts will refuse any selfie not listed in `notes/ct_eval/authorized_selfies.json`. This does not delay anything yet: the evaluation cannot start before Session 6 is reviewed.
- **Session 6 first.** Ready to run (runbook synced, rate confirmed). It waits for the user to start the Pod and send the SSH host and port.
- **Footage and audio.** Existing project footage and generated audio only; internal test, never shipped.

## 6. Method (after Session 6 review)
1. New Pod scripts (names `ct_*`) copied from the corrected Session 6 pattern: identity check before upload, flock lock, per-render timeouts (420 s then 240 s), SUCCESS/ABORTED status, approved-matrix guard (only these 5 renders), SHA-256 verification, local backup. Tested with fakes first, as for Session 6. No new models: Config B only.
2. The user starts the Pod; cap 30 min = $0.295 at $0.59/hr; the user stops it manually (the API returns 401).
3. CPU analysis, no Pod needed: `verify_swap.py` v2 per render (explicit face-map paths), `analyze_quality.py` proxies, `ct_edit_check.py` per render, audio alternative test (FFmpeg re-mux of the original audio onto the swapped video), review sheets, blind ratings.

## 7. Scoring and PASS/FAIL
Human ratings are blind, 1-5, bar 4 or higher (PLAN.md). WARN is not a pass.

**Face swap:** identity median at least 4 and no moment under 3; blending and skin tone at least 4; expression matches the performer in at least 4 of 5 sampled moments; checker v2 PASS and no distortion up to 3/4 view; per shot at least 95% of face frames swapped and the same person in every shot; face flicker ratio at most 1.10 (FAIL above 1.20; Session 5 measured 1.01-1.05); artifacts at least 4 and sharpness ratio 0.85-1.20.
**Edit (`ct_edit_check.py`):** cuts identical to the template (threshold 0.15); timing exact (frames, fps, duration, timestamps within 1 ms); brightness-curve correlation at least 0.995; caption bar changed at most 0.5% (the sticker is information only); audio present, duration within 40 ms, loudness within 1 LU, clicks shifted at most 20 ms and within one frame of a cut, waveform correlation at least 0.98. Human: transitions, effects and "feels like the original edit" at least 4.
**Verdict per template:** Ready / Edit OK but swap weak / Swap OK but edit damaged / Reject.
If FaceFusion's audio path fails, the FFmpeg re-mux becomes the product path.

## 8. Edit checker validation (stand-in outputs, no GPU)
| Stand-in | Expected | Result |
|---|---|---|
| clean re-encode | PASS | PASS |
| face-area change only (swap-like) | PASS | PASS |
| audio shifted 100 ms | FAIL | FAIL (audio timing + A/V sync) |
| no audio | FAIL | FAIL |
| 3 frames dropped | FAIL | FAIL (timing, cuts, brightness curve, audio duration, sync) |
| 24 fps | FAIL | FAIL |
| +6 dB louder | FAIL | FAIL (loudness, waveform) |
| caption bar corrupted | FAIL | FAIL (caption bar) |
Exit codes confirmed: 0 pass, 1 fail, 2 error. Detector finding for real templates: same-location jump cuts score only about 0.19-0.26, so the default scene threshold (0.3-0.4) misses them; 0.15 found all constructed cuts (plus the two flash frames 194 and 196 around the cut at 195, whose one-frame displacement is why the A/V sync tolerance is one frame).

## 9. Cost at $0.59/hr (estimates; formula minutes / 60 x rate)
| | Processing | Processing-only cost | Pod time | Allocated cost |
|---|---|---|---|---|
| Option A | 5 renders x about 55 s + 3 detection runs x about 40 s = about 395 s (6.6 min) | about $0.065 (about $0.009 per render) | 20-30 min | **$0.20-0.30** (20 min = $0.197, 30 min = $0.295) |
| Optional CT3 selector contingency | about 3 renders | about +$0.03 | +3-4 min | +$0.03-0.04 |
Storage (estimates): masters 40-80 MB each (the multi-cut with flashes may be larger), so 5 renders about 0.2-0.4 GB; detection videos 21-34 MB each; delivery copies about 10 MB each; templates CT1/CT2/CT3 about 20 MB each. Local total about 0.5-0.8 GB.
Not measured: Pod boot, transfer speeds, whether FaceFusion preserves audio by default (never tested: all earlier templates were silent), and CT3's real render time. Multi-cut does need its own experiment: CT3 is it.

## 10. Risks
Faces gate unresolved; derived CT3 face map is expected, not detected; stand-in footage does not cover casual/cafe; the synthetic sticker and flash are harsher than most real edits (good for stress, not representative); FaceFusion's NSFW filter or an unreadable audio stream could abort a run; model licences unchanged (private test only, see the ledger); same Pod budget risks as Session 6 (empty Pod, no API stop).
