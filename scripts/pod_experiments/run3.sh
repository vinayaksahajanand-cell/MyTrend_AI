#!/usr/bin/env bash
# usage: run3.sh <selfie number>   -> Config B at 1080p with GPU sampling and a temp-frame size probe
n=$1
source /workspace/ffenv/bin/activate
cd /workspace/facefusion
OUTD=/workspace/lab/out3; mkdir -p $OUTD
o=$OUTD/s${n}_B_1080.mp4; rm -f $o
L=/workspace/lab/s3log_selfie$n.txt; G=/workspace/lab/gpu_s3_selfie$n.txt; F=/workspace/lab/frameprobe_s3_selfie$n.txt
: > $F
nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader,nounits -lms 500 > $G &
GP=$!
s=$(date +%s%N)
python facefusion.py headless-run \
  -s /workspace/lab/selfies/selfie$n.jpg -t /workspace/lab/templates/clip01_1080.mp4 -o $o \
  --processors face_swapper face_enhancer --face-swapper-model hyperswap_1a_256 \
  --face-enhancer-model gfpgan_1.4 --face-enhancer-blend 80 \
  --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90 \
  > $L 2>&1 &
FP=$!
# probe the size of a temporary working frame while FaceFusion runs
for i in $(seq 1 120); do
  f=$(find /tmp -type f \( -name '*.png' -o -name '*.jpg' -o -name '*.bmp' -o -name '*.tiff' \) -path '*facefusion*' 2>/dev/null | head -1)
  if [ -n "$f" ]; then echo "frame: $f" >> $F; ffprobe -v error -show_entries stream=width,height -of csv=p=0 "$f" >> $F 2>&1; break; fi
  kill -0 $FP 2>/dev/null || break
  sleep 0.5
done
wait $FP; rc=$?
e=$(date +%s%N); kill $GP 2>/dev/null; ms=$(( (e - s) / 1000000 ))
p=$(tr '\r' '\n' < $L | grep -o 'succeeded in [0-9.]* seconds' | tail -1 | grep -o '[0-9.]*')
maxmem=$(sort -t, -k1 -n $G | tail -1 | cut -d, -f1); maxutil=$(sort -t, -k2 -n $G | tail -1 | cut -d, -f2)
if [ -f $o ]; then sz=$(stat -c%s $o); st=OK; else sz=0; st=FAIL; fi
echo "selfie$n,$(( ms / 1000 )).$(( (ms % 1000) / 100 )),${p:-NA},$sz,${maxmem// /},${maxutil// /},rc=$rc,$st" > /workspace/lab/metrics_s3_selfie$n.csv
cat /workspace/lab/metrics_s3_selfie$n.csv
