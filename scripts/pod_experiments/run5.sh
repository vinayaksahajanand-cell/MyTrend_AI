#!/usr/bin/env bash
# Session 5 single run. Config B + explicit --face-selector-mode one (decided in Session 4; never rely on frame 0).
# usage: run5.sh <selfie number> <template file name in /workspace/lab/templates> <tier label e.g. 1080|720>
# Config B = hyperswap_1a_256 + gfpgan_1.4 blend 80, identical to Sessions 2-4 except the selector flag is explicit.
# Output: /workspace/lab/out5/s<n>_B_<template stem>.mp4  (template stem e.g. female02_1080)
# Records total time, logged processing time, GPU memory/utilisation samples, size. Skips if output exists.
n=$1; TMPL=$2; TIER=$3
[ -z "$n" ] || [ -z "$TMPL" ] || [ -z "$TIER" ] && { echo "usage: run5.sh <selfie n> <template file> <tier>"; exit 2; }
LAB=/workspace/lab
STEM=${TMPL%.mp4}
for f in $LAB/selfies/selfie${n}.jpg $LAB/templates/$TMPL; do [ -f "$f" ] || { echo "MISSING INPUT: $f"; exit 3; }; done
source /workspace/ffenv/bin/activate
cd /workspace/facefusion
OUTD=$LAB/out5; LOGD=$LAB/logs5; mkdir -p $OUTD $LOGD
o=$OUTD/s${n}_B_${STEM}.mp4
if [ -f "$o" ]; then echo "SKIP (output exists): $o"; exit 0; fi
L=$LOGD/s5log_selfie${n}_${STEM}.txt; G=$LOGD/gpu_s5_selfie${n}_${STEM}.txt
nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader,nounits -lms 500 > $G &
GP=$!
s=$(date +%s%N)
python facefusion.py headless-run \
  -s $LAB/selfies/selfie${n}.jpg -t $LAB/templates/$TMPL -o $o \
  --processors face_swapper face_enhancer --face-swapper-model hyperswap_1a_256 \
  --face-enhancer-model gfpgan_1.4 --face-enhancer-blend 80 \
  --face-selector-mode one \
  --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90 \
  > $L 2>&1
rc=$?
e=$(date +%s%N); kill $GP 2>/dev/null; ms=$(( (e - s) / 1000000 ))
p=$(tr '\r' '\n' < $L | grep -o 'succeeded in [0-9.]* seconds' | tail -1 | grep -o '[0-9.]*')
maxmem=$(sort -t, -k1 -n $G | tail -1 | cut -d, -f1); maxutil=$(sort -t, -k2 -n $G | tail -1 | cut -d, -f2)
if [ -f $o ]; then sz=$(stat -c%s $o); st=OK; else sz=0; st=FAIL; fi
echo "selfie${n},${TMPL},${TIER},$(( ms / 1000 )).$(( (ms % 1000) / 100 )),${p:-NA},$sz,${maxmem// /},${maxutil// /},rc=$rc,$st" > $LOGD/metrics_s5_selfie${n}_${STEM}.csv
cat $LOGD/metrics_s5_selfie${n}_${STEM}.csv
