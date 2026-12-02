#!/usr/bin/env bash
# Session 5 batch: pre-flight, detection-only check of both new templates, then Config B runs.
# Run ON THE POD (after files are uploaded), preferably detached:
#   nohup bash /workspace/lab/session5_batch.sh > /workspace/lab/logs5_batch.txt 2>&1 &
# Female selfies (6, 17, 8) run only on female02; male selfies (2, 4, 28) only on male02 (no cross-gender mixing).
# selfie22/selfie23 are intentionally NOT used (consent unconfirmed).
# Order: cheapest-to-fail first. Stops early if pre-flight fails. Does not install anything or download models
# by itself (FaceFusion itself may download its own missing model files on the first run: that is expected
# on a rebuilt pod, see docs/SESSION5.md).
LAB=/workspace/lab
mkdir -p $LAB/out5 $LAB/logs5
echo "== SESSION 5 START $(date -u +%FT%TZ) =="
echo "== pre-flight =="
bash /workspace/lab/verify_pod.sh 2>&1 | tee $LAB/logs5/preflight.txt | head -60
for f in templates/female02_1080.mp4 templates/male02_1080.mp4 templates/female02_720.mp4 templates/male02_720.mp4 \
         selfies/selfie6.jpg selfies/selfie17.jpg selfies/selfie8.jpg selfies/selfie2.jpg selfies/selfie4.jpg selfies/selfie28.jpg; do
  [ -f "$LAB/$f" ] || { echo "ABORT: missing $LAB/$f"; exit 3; }
done
[ -f /workspace/facefusion/facefusion.py ] && [ -f /workspace/ffenv/bin/activate ] || { echo "ABORT: FaceFusion not installed (see docs/SESSION5.md: needs approval to run pod_setup.sh)"; exit 3; }

echo "== detection-only check (no swap) on both 1080p templates =="
source /workspace/ffenv/bin/activate
cd /workspace/facefusion
for t in female02_1080 male02_1080; do
  o=$LAB/out5/DIAG_detect_${t}.mp4
  [ -f "$o" ] && { echo "SKIP (exists) $o"; continue; }
  python facefusion.py headless-run -t $LAB/templates/$t.mp4 -o $o \
    --processors face_debugger --face-debugger-items bounding-box face-landmark-5 \
    --face-selector-mode many --execution-providers cuda --output-video-encoder libx264 --output-video-quality 80 \
    > $LAB/logs5/diag_${t}.txt 2>&1
  echo "diag $t rc=$? size=$(stat -c%s $o 2>/dev/null)"
done

echo "== Config B runs, 1080p =="
for n in 6 17 8; do bash $LAB/run5.sh $n female02_1080.mp4 1080; done
for n in 2 4 28; do bash $LAB/run5.sh $n male02_1080.mp4 1080; done
echo "== Config B runs, 720p (one per template, tier comparison) =="
bash $LAB/run5.sh 6 female02_720.mp4 720
bash $LAB/run5.sh 2 male02_720.mp4 720

echo "== SESSION 5 DONE $(date -u +%FT%TZ) =="
cat $LAB/logs5/metrics_s5_*.csv > $LAB/logs5/metrics_s5_ALL.csv 2>/dev/null
cat $LAB/logs5/metrics_s5_ALL.csv
ls -l $LAB/out5
echo "SESSION5_BATCH_FINISHED"
