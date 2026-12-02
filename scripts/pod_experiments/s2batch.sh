source /workspace/ffenv/bin/activate
cd /workspace/facefusion
OUT=/workspace/lab/out2; mkdir -p $OUT
CSV=/workspace/lab/results_s2.csv
T=/workspace/lab/templates/clip01_720.mp4
echo "selfie,seconds_total,seconds_processing_logged,output_bytes,status" > $CSV
for n in 1 4 5 6 8 17 21 26 28; do
  S=/workspace/lab/selfies/selfie$n.jpg; o=$OUT/s${n}_B_720.mp4; rm -f $o
  s=$(date +%s%N)
  python facefusion.py headless-run -s $S -t $T -o $o \
    --processors face_swapper face_enhancer --face-swapper-model hyperswap_1a_256 \
    --face-enhancer-model gfpgan_1.4 --face-enhancer-blend 80 \
    --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90 \
    > /workspace/lab/s2log_selfie$n.txt 2>&1
  e=$(date +%s%N); ms=$(( (e - s) / 1000000 ))
  p=$(tr '\r' '\n' < /workspace/lab/s2log_selfie$n.txt | grep -o 'succeeded in [0-9.]* seconds' | tail -1 | grep -o '[0-9.]*')
  if [ -f $o ]; then sz=$(stat -c%s $o); st=OK; else sz=0; st=FAIL; fi
  echo "selfie$n,$(( ms / 1000 )).$(( (ms % 1000) / 100 )),${p:-NA},$sz,$st" >> $CSV
done
echo BATCH_DONE >> $CSV
