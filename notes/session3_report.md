# Session 3 report - 1080p validation (2026-11-26)

Question: can Config B (hyperswap_1a_256 + gfpgan_1.4 blend 80) make good 10 s, 1080x1920, 30 fps videos?
Answer: **Yes. 3 of 3 runs passed technically; quality looks good on these three faces.** No reinstall, no model change, no new pod, pod not stopped.

## Setup
Same A40 pod and FaceFusion 3.9.2 install. Template: `clip01_1080.mp4` (1080x1920, 300 frames, cut from the native 1080p source, same clip and window as `clip01_720`). Selfies: selfie2 (light skin, stubble), selfie4 (dark skin, tilted wide-angle), selfie28 (round glasses + beard); all male stock. Same flags as Sessions 1-2; no resolution flag is needed (see below).

## Measurements (results_session3.csv)
| Selfie | Total s | Processing s | GPU mem peak | GPU mem avg | GPU util peak | File | 720p total s (same selfie) |
|---|---|---|---|---|---|---|---|
| selfie2 | 45.4 | 36.29 | 8,227 MiB | 4,793 MiB | 96% | 37.7 MB | 44.6 |
| selfie4 | 47.8 | 40.35 | 9,075 MiB | 4,734 MiB | 89% | 37.4 MB | 41.7 |
| selfie28 | 48.9 | 40.09 | 8,759 MiB | 4,824 MiB | 92% | 37.7 MB | 45.7 |

- 1080p costs about +3 s (+8%) over 720p on average; peak GPU memory 8.2-9.1 GB of 46 GB (fits a 16 GB card, likely even less).
- Output on all three: H.264 High, 1080x1920, 30 fps, 10.000 s, 300 frames, about 31.5 Mbps, 37-38 MB (720p files were about 21 MB).
- Cost on this pod: about 48 s at $0.60/hr is roughly $0.008 (about Rs 0.7) per video. Warm, one GPU, no cold start, no retries.

## Was it really processed at 1080p (not a resized 720p)?
Evidence that it is native:
1. FaceFusion 3.9.2 code: there is no output-resolution flag, only `--output-video-scale` (default 1.0). The writer is created with `temp_video_resolution` (the template's own resolution) and `output_video_resolution` (that times the scale), and frames are streamed into an ffmpeg writer. So a 1080x1920 template is processed at 1080x1920.
2. Body-region test (bottom 600 rows, no face) vs the original 1080p template: native 1080p output = **44.96 dB PSNR**; the 720p output stretched to 1080p = **42.01 dB**. About 3 dB more real detail. (A re-encode of the template alone scored 49.7 dB, so some loss is normal re-encoding.)
3. My temp-frame probe found nothing because frames are not saved as temp images (they are piped). The first whole-frame PSNR test (40.65 vs 39.24 dB) was dominated by the face change and could not separate the cases; the body-region test is the meaningful one.

## Quality (my reading of 100% crops, 2 moments x 3 selfies; needs your own rating)
- Face blending: clean at 1080p, no visible seam; dark skin tone (selfie4) blends well; glasses (selfie28) keep their rims.
- Versus 720p stretched up: native 1080p is crisper at the hand, headphones and hair edges; the swapped face itself is about as detailed as at 720p because it is generated at 256 px and enhanced at 512 px.
- At 100% the face looks slightly smoother than the sharp body. This is the main limit and the reason 2K/4K would not hold up without a better face pipeline.
- Template jaw/beard line still shows; head-down/motion-blur frames stay blurry (template issue, same as 720p).

## Motion consistency / flicker (proxy)
Temporal roughness of the per-frame change vs the template (lower = smoother): selfie2 0.0753 (720) vs 0.0784 (1080); selfie4 0.0768 vs 0.0800; selfie28 0.0800 vs 0.0830. About 4% higher at 1080p, essentially the same, with near-identical worst-case frame jumps (0.76-0.81). So no extra flicker at 1080p by this measure. This is a proxy; it does not replace watching the videos.

## What went wrong along the way
- My first launch of the remaining two runs failed silently (PowerShell mangled the quoting); I found nothing running, relaunched via a script file, and cleaned up the stray local ssh process. No results were affected.

## Recommendations
1. Config B at 1080p is fine as the paid tier. Keep 720p as the default/cheap tier.
2. 37 MB is too big to share (WhatsApp limit is about 16 MB). Add a final FFmpeg delivery pass (about 6-10 Mbps) for downloads; keep the 31 Mbps file only as the master.
3. Do not offer 2K/4K yet. The face is the bottleneck.
4. Still open: you rate the videos; female-dancer template; more selfies at 1080p; cold-start cost on Serverless.

## Files
Videos `out/session3/`; metrics `results_session3.csv`; logs, GPU samples `notes/session3_logs/`.
