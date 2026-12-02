# Session 1 log (2026-11-26)

## Pod
RunPod pod, 1x A40 (46 GB), Ubuntu 24.04.5, driver 595.112.07 / CUDA 13.2, Python 3.12.3, ffmpeg 6.1.1, torch 2.8.0+cu129 preinstalled. Price $0.60/hr. Reached over SSH (exposed TCP). Note: `/workspace` was NOT a separate volume (same 50 GB overlay as `/`), so the install may be lost when the pod stops. `scripts/pod_setup.sh` rebuilds it.

## Install (worked first time, about 1 min)
`scripts/pod_setup.sh`: clone FaceFusion (3.9.2, decc6c9), venv `/workspace/ffenv`, `python install.py cuda@13 --skip-conda`. Result: onnxruntime-gpu 1.31.0, providers TensorRT/CUDA/CPU. FaceFusion 3.9.2 installer choices: default, cuda@12, cuda@13, openvino, migraphx, rocm. Real flags saved in `notes/facefusion_flags.txt`.
FaceFusion LICENSE.md says "OpenRAIL-AS license, Copyright (c) 2026 Henry Ruhs".

## Commands that worked (config A)
```
source /workspace/ffenv/bin/activate && cd /workspace/facefusion
python facefusion.py headless-run -s SELFIE.jpg -t clip01_720.mp4 -o OUT.mp4 \
  --processors face_swapper --face-swapper-model hyperswap_1a_256 \
  --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90
```
Config B adds `face_enhancer --face-enhancer-model gfpgan_1.4 --face-enhancer-blend 80`.
Config C adds `expression_restorer --expression-restorer-model live_portrait --expression-restorer-factor 80` (processor order: face_swapper, expression_restorer, face_enhancer).
Config D adds `--face-swapper-pixel-boost 512x512`.

## Timings (warm, 300 frames, 720p, A40, one run each) - see results.csv
A 30.9 s, B 44.6 s, C 71.7 s, D 73.8 s total. Swapper-only processing about 35 fps; with enhancer about 19 fps. About 5-25 s per run is fixed overhead (startup, model load, analysis, encode). First run of a config also downloads models.
Determinism (checked by md5 on 2026-11-26): configs A (swapper only) and B (+ face enhancer) are byte-identical on every repeat, so a plain retry of the same settings will not change a bad result. Configs C and D (with expression_restorer / LivePortrait) are NOT deterministic: three runs gave three different files (md5 differs), so a retry of C/D can change the result slightly. (An earlier version of this note claimed determinism for all configs; that was only verified for A and B.)

## Findings
- Face swap works on first attempt; identity, skin tone and lighting look natural; follows head movement and headphones well.
- Template's beard still shows around the chin (swap replaces the inner face only).
- Motion-blur frames (about 8.6 s) are blurry in both template and output.
- Enhancer (B) visibly sharpens eyes/skin; expression restorer (C) and pixel boost (D) have subtle effect in stills at 720p.
- Not yet judged: flicker over time, other selfies, 1080p, cross-gender swaps.

## Problems hit (fixed)
- PowerShell 5.1 adds a hidden BOM when piping scripts to ssh and strips inner double quotes from remote commands. Fix: write the script with a BOM-free UTF-8 encoder, `scp` it, run `bash script.sh` on the pod.
- `bc` missing on the pod, so my first timing column was wrong. Re-timed with integer milliseconds.
- Outputs are 20+ MB each at `--output-video-quality 90`; fine for tests, lower for production.

## Downloaded
Outputs in `out/session1/` (git-ignored), logs in `notes/session1_logs/`.
