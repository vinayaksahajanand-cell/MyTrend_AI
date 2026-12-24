# Session 3: Wan full-head replacement evaluation (research + test proposal)

Date: 2026-12-18. Status: **RESEARCH ONLY. No API call, upload, GPU, build, commit or pipeline change was made. The test below is a PROPOSAL waiting for the owner's approval.**

Goal: replace the whole head (face, hair, hairstyle, head shape) of a person in a template video with the customer's photo identity, keeping the template's body, clothes, pose, motion, camera, background, audio and timing. Not FaceFusion.

Evidence tags: **[DOC]** official Alibaba/Wan page read by a fetch agent (quotes from the part read verbatim); **[DOC-S]** official page, but that part was only a model-made summary, so less certain; **[3P]** third-party blog/reseller; **[INF]** my inference; **UNKNOWN** nobody documents it. Fetch agents are second-hand readers: re-check any number that decides money in the Alibaba console before paying.

## 1. Headline finding

**No model documents a "swap only the head, keep everything else" mode.** Every candidate either (a) edits a video by text instruction, or (b) replaces the WHOLE character. Whether a customer photo's hair/face can be moved onto the template body without bringing the photo's clothes is UNKNOWN for all of them and is exactly what the test must measure. Also: no independent identity/quality benchmark was found for any candidate, so "quality" and "identity consistency" cells below are UNKNOWN until tested.

## 1b. CORRECTION (2026-12-18, found during Stage 0): prior reports I missed in the first draft

`out/wan22_animate/REPORT.md` (2026-12-15, code read, nothing run) already reviewed Wan2.2-Animate for the HUG kiss and gave **NO-GO**. `out/joyai_test/REPORT.md` did the same for JoyAI-Video-Edit 1.1 (NO-GO, one identity per run). Facts from the Animate report that I had only guessed or missed (CONFIRMED in the repo code, open model; the hosted `wan2.2-animate-mix` is presumed to behave the same, UNVERIFIED):
- Replace mode regenerates the **whole masked person** (body, clothes, hair), not the head. The default mask is one **filled rectangle** around the body keypoints, so in a scene where another person overlaps the target, the rectangle contains part of that other person.
- **Single person only**: preprocessing keeps one detection per frame (largest box, no tracking); its own guide warns it can "fail in multi-person videos".
- The mandatory `yolov10m` pose detector is **AGPL-3.0**; several other parts are unchecked: **not clear for commercial self-hosting** (my first draft said "Apache 2.0" only).
- Output is **silent** (audio must be re-attached); download about 57.6 GB; weights about 42.7 GB before activations, so an A40 leaves about 5 GB: tight; an OOM on an A100 40 GB was reported (issue #447); community timing about 21 minutes for a 15 s clip at 480P on an A800 (REPORTED).

Effect on this plan: `kling_solo_01` is NOT a clean solo scene (target in a brown suit shakes hands with an older man who overlaps his side; four to six people behind them). The Animate rectangle would contain the older man, so Animate Mix is expected to fail body preservation there. Candidate 2 is therefore downgraded (section 4) and the Stage 1 calls are re-planned (section 5).

## 2. Comparison (5-10 s, 9:16)

| | Wan 2.7 Video Edit | Wan 2.7 R2V | Wan 3.0 Video | Wan 2.2 Animate / Mix |
|---|---|---|---|---|
| Id | `wan2.7-videoedit` | `wan2.7-r2v` | `wan3.0-video` (+ `-prime`) | hosted `wan2.2-animate-mix`; open `Wan2.2-Animate-14B` |
| Takes an existing video + photo(s)? | YES: exactly 1 video (2-10 s) + up to 4 reference images [DOC] | Video is only a SUBJECT reference (1-30 s, single character), not a base to edit [DOC] | YES: input video as `reference_video` + `reference_image` (up to 10) + prompt [DOC] | YES: person image + video (2-30 s) [DOC] |
| Keeps body motion/camera/background? | Not stated as a guarantee; examples say "Keep everything else the same" [DOC] | NO: generates a new video [DOC] | "parts not specified remain unchanged" [DOC-S]; guarantee NOT STATED | Hosted: keeps "motions, facial expressions, environment", lighting and colour tone [DOC] |
| Head/face/hair swap documented? | NOT STATED. Alibaba's own guide says: "To replace a character in a video with one from a source image, use wan2.2-animate-mix" [DOC]. Reference images are shown for clothing/props | n/a | Official example: "replace the female character in Video 1 with the male character from Image 1" [DOC]: whole character, no safeguard stated | Replaces the protagonist with the photo's person; whether hair/clothes/body are replaced: NOT STATED [DOC]. [INF] likely the whole person incl. clothes |
| Solo + duo / overlap | Not stated | Single character per asset | Not stated | Hosted: single/multi NOT STATED; 3P sources say single-person trained, mask extraction built for one person |
| Output | 720P/1080P, 9:16 = 720x1280 / 1080x1920, 30 fps, same length as input by default [DOC] | 720P/1080P, 2-10 s with a video ref [DOC] | 480P/720P/1080P, 9:16, 30 fps, 2-30 s (input+output <= 30 s) [DOC] | Hosted: resolution/fps NOT STATED. Open model native ~16 fps (77 frames ~ 4.8 s per segment) [INF from ComfyUI doc] |
| Original audio | `audio_setting=origin` keeps it [DOC] | NOT STATED | Audio is generated by default (`audio=true`); keeping the original NOT STATED | NOT STATED |
| Speed | typically 1-5 min [DOC] | 1-5 min [DOC] | not read; async | ~2 min 41 s for a 5.2 s sample [DOC] |
| Price (Singapore, USD per second) | $0.10 (720P) / $0.15 (1080P), billed on input + output seconds [DOC-S] | $0.10 / $0.15, input video (up to 5 s) + output [DOC-S] | $0.05 / $0.10 / $0.20 (480/720/1080P); `prime` $0.068 / $0.14 / $0.28; first 30 s free (3P: 90 days) [DOC-S] | `wan-std` $0.18, `wan-pro` $0.26, output seconds only [DOC-S] |
| 5 s clip, 720P | **$1.00** (10 billed s) | $1.00 | **$1.00** (10 billed s) | **$0.90 std / $1.30 pro** |
| 10 s clip, 720P | $2.00 | $1.50 | $2.00 | $1.80 / $2.60 |
| Licence / hosting | Hosted only. Terms of use NOT read | Hosted only | Hosted only, closed weights, status "preview" [DOC] | Weights + code Apache 2.0 [DOC]; README has an acceptable-use paragraph, LICENSE.txt NOT read |
| Real-person / moderation | NOT STATED | NOT STATED | NOT STATED | "input and output ... subject to content safety review"; failures `IPInfringementSuspect` / `DataInspectionFailed` [DOC] |
| Self-host | No | No | No (no weights anywhere official) | Yes, see section 3 |

Prices are from a model-made summary of Alibaba's pricing page (the Wan rows could not be read verbatim) and match third-party numbers only roughly. **Treat as estimates until checked in the Alibaba console.** Cost per 1080P 5 s clip: 2.7 edit $1.50, Wan 3.0 $2.00.

## 3. Self-hosting on a RunPod A40 (48 GB)

- **Wan2.2-Animate-14B (open; code and weights Apache 2.0, but the mandatory pose detector is AGPL-3.0):** see section 1b. Official VRAM figure NOT STATED; weights about 42.7 GB before activations (diffusion 34.55 GB, CLIP 4.77 GB, LoRA 2.87 GB, VAE 0.51 GB; T5 11.36 GB can sit on CPU) leave about 5 GB on a 48 GB A40: unproven; quantised builds (fp8/GGUF, 3P: 11.4 GB peak at 480x864, 81 frames) might fit. Minimum download about 57.6 GB. Speed per clip on an A40 UNKNOWN. Native output about 16 fps vs our 25 fps templates (retiming risk). Replaces the whole person, so it cannot keep the template's clothes by design.
- **Wan-Animate-2 (open, Apache 2.0, released 2026-08-07):** animation ONLY (reference image driven by a motion video); no replacement mode described; background comes from the image/prompt; optional viewpoint control changes the camera. Defaults tuned for 8x A800; no single-GPU/VRAM figure; no ComfyUI yet. **Not a candidate** for template-preserving replacement. Track only.
- Wan 2.7 / 3.0: not self-hostable.

## 4. Recommendation (revised after section 1b)

Question to answer: can a prompt + photo EDIT of the whole video change only the head? Only whole-video editors can do that; person-replacement models regenerate the body.

1. **Wan 3.0 Video, edit mode** (`wan3.0-video`): only hosted model whose docs show person replacement from a photo inside an edit of an existing video; 9:16, 30 fps, up to 30 s. Risks: "preview", closed, may import the photo's clothes, prices unverified.
2. **Wan 2.7 Video Edit** (`wan2.7-videoedit`): promoted from reserve. Strongest preservation controls (same length by default, `audio_setting=origin`, "keep everything else the same" examples) and it edits the whole video, so overlapping people are not cut out by a mask. Risk: Alibaba's guide sends character replacement to Animate Mix, and its photo input is documented for clothes/props, so identity transfer may be weak.
3. **Wan 2.2 Animate Mix**: DOWNGRADED to one cheap probe on a single-person clip (`solo_closeup_talk_1`) to see whether the hosted model really regenerates the body, as the open code does. Self-hosting is blocked for now by the AGPL detector, the 57.6 GB download and the unproven A40 fit.

Not selected: **Wan 2.7 R2V** (makes a new video), **Wan-Animate-2** (animation only), **JoyAI-Video-Edit** (prior NO-GO). Not in the owner's list and not researched this session, but named in the 2026-12-15 report: **VACE** (open, mask-based video editing: you supply the head mask, so pixels outside it can be kept by design); it needs a GPU, so it is a separate research item if the API probe fails.

## 5. Proposed validation (API-first, CPU scoring, needs owner approval)

Stage 0 (DONE 2026-12-18, see 6b): cut 5 s clips from templates; build the scoring harness from existing assets (`.venv_identity` ArcFace `arcface_w600k_r50` + `yoloface_8n` + `2dfan4`, BiSeNet `bisenet_resnet_34` for hair/face parts, `scripts/identity_measure.py`); add `opencv-python-headless` to an isolated venv for SSIM/optical flow; compute the noise floor (template re-encoded through the same resize/codec vs the template) and the FaceFusion reference for the same pair if an output exists. Optional: make a "head-on-template" reference frame locally with the GHOST 2.0 CPU setup (`experiments/ghost2/`, 32-40 s per frame).

Stage 1 (4 paid calls maximum, solo person, one photo):
| Call | Model | Input | Variant |
|---|---|---|---|
| 1 | Wan 3.0 (720P) | 5 s cut of `kling_solo_01` + photo | prompt: replace only the head, hair and face of the man in the brown suit with the person in Image 1; keep his body, suit, tie, motion, the other people, camera and background unchanged |
| 2 | Wan 2.7 Video Edit (720P) | same | same prompt |
| 3 | the better of 1 and 2 | same | one prompt revision based on the scored result |
| 4 | Animate Mix `wan-pro` | 5 s cut of `solo_closeup_talk_1` + photo | probe only: single person, its best case |

Worst case at the estimated prices: $1.00 + $1.00 + $1.00 + $1.30 = **$4.30; proposed cap $5.00**, no retry beyond the 4 calls. Each call is 1-5 min. Every local template has the burned-in "AI GENERATED / MYTREND AI" label (bottom right) and `solo_closeup_talk_1` also has burned-in subtitles: the scorer masks these, and the label must be re-applied after any model regenerates the pixels. Stage 1 clips are silent (`kling_solo_01`, `duo_couch_talk_1`, `solo_closeup_talk_1` have no audio stream), so audio is tested by muxing a known tone into the local copy first.

Stage 2 (separate approvals, only if a candidate passes Stage 1): duo/overlap clip (non-intimate; kiss/hug templates need each depicted person's explicit agreement and are likely to trigger moderation), then, only if a candidate passes, a GPU feasibility run (separate approval with rate, cost and time cap).

Candidate templates (all 1080x1920, 25 fps, no audio, labelled): `kling_solo_01_labelled.mp4` (8.04 s; target in a brown suit, handshake with an older man who overlaps his side, a crowd behind: the real product case and a partial overlap test), `solo_closeup_talk_1.mp4` (7.28 s; one person, close-up, burned-in subtitles), `duo_couch_talk_1.mp4` (5.8 s; two people side by side, NO overlap). No unlabelled kling source exists locally. A non-intimate template with true face/body overlap: UNKNOWN.

## 6. Pass / fail criteria (FROZEN 2026-12-18 in `experiments/wan_eval/thresholds.json`, sha256 `0d59edc9...79343ac`, before any API output exists)

Sampling: every template frame (25 fps) is matched by timestamp to the output (resized to the template size); faces are tracked on every frame, the face parser runs every 5th frame. The target person is followed from a seed point; everything else in the frame (other people, background) counts as "body/background" and must stay unchanged. The burned-in label and subtitles are excluded.

| Gate | Check | Pass (marginal/fail rules where stated) |
|---|---|---|
| **G1 Identity** | I1 median ArcFace cos(output face, photo); 10th percentile | >= 0.40; >= 0.25 |
| | I2 dominance S = cos(out, photo) - cos(out, template actor), median | >= 0.30 |
| | I3 face found where the template has one | >= 90 % |
| | I4 out-vs-out cos median (stability); worst 1 s median of I1 | >= 0.85 x the template's own value (fallback 0.70); >= 0.25 |
| **G2 Head replacement** | H1 output hair colour closer to the photo's than to the template's (Lab) | >= 65 % of frames; N/A when photo hair and template hair differ by dE < 12 (then H3 decides) |
| | H2x share of template hair pixels changed beyond the surrounding pixels | >= 0.30 (HUMAN review if H1 is N/A) |
| | H4 head outline overlap with the template | info only (also falls on a mere shift) |
| | H3 owner blind rating (1-5) of hair, hairstyle, head shape on 3 frozen frames per clip | >= 4 on >= 2 of 3 attributes, no 1-2 (never auto-passed) |
| **G3 Body preservation** (outside the head box and the ignored label/subtitle boxes) | B1 SSIM at 270x480 | PASS >= 0.79 (the mild control), FAIL < 0.55, between = MARGINAL |
| | B2 optical-flow error, % of width | PASS <= 0.03, FAIL > 0.05 (flow correlation is info only: it is 0.83 even on a perfect copy of the low-texture close-up) |
| | B3 mean colour dE | PASS <= 3.7, FAIL > 6.5 |
| | B4 face count equals the template's (+/-1) | >= 95 % |
| **G4 Temporal** | T1 head luminance flicker vs template | 0.5-1.5 x |
| | T2 flash frames (one-frame identity drop > 0.15) | 0 |
| | T3 landmark jitter vs template; mouth-opening correlation (if the template mouth moves) | 0.5-1.5 x; >= 0.80 |
| | T4 background temporal high-pass vs template | 0.70-1.5 x |
| **G5 Timing/audio** | A1 duration | within 0.1 s |
| | A2 motion-energy lag; correlation | <= 1 frame; >= 0.90 |
| | A3 original audio, if both sides have it: waveform corr; lag; length diff | >= 0.98; <= 40 ms; <= 40 ms. If the model drops audio but A1+A2 pass, the original track is re-muxed in post (counts as pass) |
| **G6 Operational** | not blocked by moderation; latency; billed cost vs estimate; output >= 720x1280 MP4 | 4/4 accepted, <= 10 min, cost <= cap |

**Verdict per candidate:** PASS = G1, G2, G3 pass on the solo clip AND owner blind review says "usable" AND G4/G5 pass or are fixable by post-processing (re-mux audio, retime). Any failure of G1 or G3 = REJECT. One model cannot be rejected for G6 moderation alone: report it separately (it may block real faces).

Known weaknesses of the scoring: ArcFace is uncalibrated here (no same-person threshold, one photo per person), it saturates (the paste control reads 0.98; real outputs will be lower) and sees no hair/outline, so G2 relies on H3 human review. For Wan outputs ArcFace is NOT circular (FaceFusion optimises on that same encoder, so its 0.71-0.81 is not a fair bar); the identity thresholds are judgement values between the negative controls (about 0.1) and the paste control.

## 6b. Stage 0 result (2026-12-18, local CPU, nothing uploaded or paid)

Built in `experiments/wan_eval/` (git-excluded; own venv with numpy, onnxruntime, opencv-python-headless): `prep_clips.sh` (5 s / 125-frame cuts of `kling_solo_01`, `solo_closeup_talk_1`, `duo_couch_talk_1`, tone-audio variants, noise-floor re-encodes, `clips/MANIFEST.txt`), `wan_score.py` (scorer), `evaluate_gates.py` (gate table), `thresholds.json` + `FROZEN.txt`, `make_controls.py`. Reuses `scripts/identity_measure.py` (yoloface, ArcFace, 2dfan4) and the local `bisenet_resnet_34` parser (class 17 = hair checked visually on both templates). Scoring takes about 3 minutes per 5 s clip.

Controls on `kling_5s` (all behave as designed): noise floor (resize 720x1280, 30 fps, crf 23) = body PASS, identity FAIL (it is still the original actor, cos to the actor 0.95); mild shift+blur = body PASS, heavy shift+blur = body FAIL (SSIM 0.50, dE 7.0); head pasted from `hardik.jpg` (local only) = identity PASS (cos 0.98), hair PASS (H2x 0.64 vs 0.00 floor), body PASS, temporal FAIL (jitter 0.49, mouth corr 0.20). The close-up floor passes body and fails identity, so the scorer also works on the second Stage 1 template. The audio check was tested separately: identical audio corr 1.00; a 60 ms delay detected as -60 ms; different audio corr 0.00.

Limits: (1) controls are synthetic, there is no real Wan output yet, and no continuous real FaceFusion render of these clips exists locally (the 16-frame `out/facefusion_quality_v4/outB_hardik.mp4` is a head-turn sample, not a clip), so there is no real-swap positive control. (2) For `kling_solo_01` + `hardik.jpg` the photo and template hair colours are too close (dE 10.6) for H1, so hair is judged by H2x and the owner's H3 rating. (3) The scorer follows ONE target person per run; a duo clip needs one run per person (not exercised yet), and true overlap cannot be tested on any non-intimate local template. (4) Review sheets (`review/*_sheet.jpg`) and debug images contain real faces and stay local.

## 7. Approvals the proposal needs (Stage 0 was approved and is done; the rest is NOT approved)

1. The Stage 0 + Stage 1 plan and the **$5.00 / 4-call cap** (estimated worst case $4.30).
2. **External upload** to Alibaba Cloud Model Studio (Singapore): 5 s cuts of two private templates (`kling_solo_01`, `solo_closeup_talk_1`) and one customer photo (owner to name the photo; the owner's own selfie avoids third-party-likeness questions). Photos and footage of real people go to a third party in another jurisdiction: a production-data question, UNKNOWN until Alibaba's data terms are read.
3. Owner action: a Model Studio account, a Singapore API key set as an environment variable (never pasted into chat or files), and checking the live price and free quota in the console before call 1.

## 7b. Stage 1 status (2026-12-18): approved by the owner, NOT started, blocked on three inputs

Owner approved the 4-call API test ($5.00 cap). The runner `experiments/wan_eval/run_api_test.py` is ready (dry-run by default; offline self-test passes; guards enforced in code and counted across runs: each call once, 4 accepted tasks, 2 rejected requests, estimate <= $5.00, STOP file, no URLs or key in the ledger). It has made NO network request. Still needed before call 1: (1) the Alibaba Singapore API key and workspace ID, set by the owner in `experiments/wan_eval/alibaba.env` (git-ignored) or as environment variables; (2) the owner naming the photo (default proposal: `selfies/hardik.jpg`, P008); (3) the owner confirming the per-second prices in the Alibaba console (the runner needs `--confirm-prices`). API facts used: endpoints `https://{WorkspaceId}.ap-southeast-1.maas.aliyuncs.com/...`; video input must be a public URL or a private `oss://` temporary upload (kept 48 h, auto-deleted); whether the Wan endpoints accept `oss://` is NOT STATED, so a rejected request is possible (costs nothing); the only fallback is a public URL, which needs a new approval. Alibaba's docs say nothing about using inputs for training (NOT STATED).

## Sources
- Wan 2.7 reference-to-video API (Alibaba): https://www.alibabacloud.com/help/en/model-studio/wan-video-to-video-api-reference
- Wan 2.7 video editing API and guide: https://www.alibabacloud.com/help/en/model-studio/wan-video-editing-api-reference , https://www.alibabacloud.com/help/en/model-studio/wan-video-editing-guide
- Wan 3.0 guide and API reference: https://www.alibabacloud.com/help/en/model-studio/wan3-video-generation-guide , https://www.alibabacloud.com/help/en/model-studio/wan3-video-generation-api-reference
- Animate Mix API: https://www.alibabacloud.com/help/en/model-studio/wan-animate-mix-api
- Model pricing (Wan rows only summarised): https://www.alibabacloud.com/help/en/model-studio/model-pricing
- Wan2.2-Animate: https://huggingface.co/Wan-AI/Wan2.2-Animate-14B , https://github.com/Wan-Video/Wan2.2 , https://docs.comfy.org/tutorials/video/wan/wan2-2-animate
- Wan-Animate-2: https://github.com/Wan-Video/Wan-Animate-2 , https://huggingface.co/Wan-AI/Wan2.2-Animate-2-14B , https://arxiv.org/abs/2608.06009
- Third-party (weak): https://morphic.com/resources/models/wan-3-0 , https://youart.ai/blog/wan-3-0-release-date , https://evolink.ai/blog/wan-api-pricing-guide
- Local prior work: `out/wan22_animate/REPORT.md` (2026-12-15), `out/joyai_test/REPORT.md`, `out/visomaster_test/report/REPORT.md`, `notes/identity_baseline_report_2026-11-30.md`
