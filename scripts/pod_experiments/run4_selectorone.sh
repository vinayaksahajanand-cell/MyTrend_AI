#!/usr/bin/env bash
# usage: run4.sh <selfie number> <template file name in /workspace/lab/templates> <label>
# VARIANT: Config B + ONE extra flag (--face-selector-mode one). Everything else identical to run4.sh. Records time, GPU memory samples, size.
n=$1; TMPL=$2; LBL=$3
source /workspace/ffenv/bin/activate
cd /workspace/facefusion
OUTD=/workspace/lab/out4; mkdir -p $OUTD
o=$OUTD/s${n}_B_${LBL}.mp4; rm -f $o
L=/workspace/lab/s4log_selfie${n}_${LBL}.txt; G=/workspace/lab/gpu_s4_selfie${n}_${LBL}.txt
nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader,nounits -lms 500 > $G &
GP=$!
s=$(date +%s%N)
python facefusion.py headless-run \
  -s /workspace/lab/selfies/selfie${n}.jpg -t /workspace/lab/templates/$TMPL -o $o \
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
echo "selfie${n},${TMPL},${LBL},$(( ms / 1000 )).$(( (ms % 1000) / 100 )),${p:-NA},$sz,${maxmem// /},${maxutil// /},rc=$rc,$st" > /workspace/lab/metrics_s4_selfie${n}_${LBL}.csv
cat /workspace/lab/metrics_s4_selfie${n}_${LBL}.csv
