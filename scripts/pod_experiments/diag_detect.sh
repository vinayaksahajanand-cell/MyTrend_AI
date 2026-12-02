#!/usr/bin/env bash
# DIAGNOSTIC ONLY (no swap): draw detection boxes and 5-point landmarks on every detected face.
# selector mode 'many' so the reference-frame rule cannot hide faces.
source /workspace/ffenv/bin/activate
cd /workspace/facefusion
python facefusion.py headless-run \
  -t /workspace/lab/templates/new01_1080_10s_upscaled.mp4 -o /workspace/lab/out4/DIAG_detect_1080up.mp4 \
  --processors face_debugger --face-debugger-items bounding-box face-landmark-5 \
  --face-selector-mode many --execution-providers cuda --output-video-encoder libx264 --output-video-quality 80
