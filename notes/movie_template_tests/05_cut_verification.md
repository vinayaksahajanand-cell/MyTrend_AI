# Step 1 result: the three test cuts (2026-11-30)

Done locally (ffmpeg only, no GPU, no Pod, no model, nothing uploaded). Originals in `templates/source` were verified unchanged by SHA-256 (the three source files and the plan are in `test_manifest_v2.json`). Cuts are in the NEW folder `templates/movie_tests/` (git-ignored; silent, one re-encode at libx264 crf 12). Private technical test only.

| Cut | Frames / fps / size / length | Scene changes inside | SHA-256, size |
|---|---|---|---|
| `M1_dangal_seg5.0-9.9.mp4` | 147 / 30 / 1080x1786 / 4.90 s (matches the plan) | none | 520d83b381102866dc729f8867b7195ba15602b8d2c30e014675b413e6ec41e5  3.41 MB |
| `M2_nana_seg0.0-5.4.mp4` | 135 / 25 / 720x1280 / 5.40 s (matches the plan) | none | 4a476d22f3215345a4f9652649d2536aa7560602be53158d1e57642c502a5f53  2.14 MB |
| `M3_ironman_seg0.6-5.2_sq496.mp4` | 138 / 30 / 496x496 / 4.60 s (matches the plan) | 4 detections at 0.63, 2.07, 3.47, 3.70 s = the glitch-slice background rectangles; the face is continuous | 9941ce66b21757423584a87c6746c1d76852893dace7ff03afafb893fec509c4  1.11 MB |

## Frames looked at (first, evenly spaced, last)
- **M1 Dangal:** Aamir Khan present and fully in frame all the way to the last frame (his face is near the right edge at the end); slow head turn; no hand across the face; bars removed so the size is 1080x1786 (not exactly 9:16; harmless). Background men (second faces) visible.
- **M2 Nana Patekar:** frontal and expressive throughout. A raised hand sits at the lower left, touching the jaw edge in the first fraction of a second, and later gestures stay below the chin and never cross the face. The Shemaroo logo overlaps only the top of the hair.
- **M3 Iron Man:** Tony Stark continuous; rectangles from other scenes appear behind the head (one touches the hair edge at the top right in the later frames): possible halos at the hair edge, not on the face.

## Remaining risks to carry into the Pod test
Second faces in M1 and M2 (largest-face-first selection to be confirmed); soft, low-bitrate sources (M2 about 1 Mbps, M3 upscaled); M1 and M3 are just under 5 s; M3 is square.

## Next (not started, each needs the owner)
1. Name the source image and confirm in writing that the person shown is an adult (the allowlist is EXPIRED).
2. Approve a Pod and a cost cap; plan in `test_manifest_v2.json` (detection-only pass for face maps, then one swap per cut; about 10-12 minutes, about $0.10-0.12 at an assumed $0.59/hr, estimate).
