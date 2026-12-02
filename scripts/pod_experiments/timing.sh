# wait for the earlier batch to finish
for i in $(seq 1 40); do grep -q ALL_DONE /workspace/lab/results_s1.csv && break; sleep 5; done
grep -c ALL_DONE /workspace/lab/results_s1.csv
source /workspace/ffenv/bin/activate
cd /workspace/facefusion
OUT=/workspace/lab/out; CSV=/workspace/lab/timing_s1.csv
S=/workspace/lab/selfies/selfie2.jpg; T=/workspace/lab/templates/clip01_720.mp4
echo "config,seconds_total,seconds_processing_logged,output_bytes" > $CSV
COMMON="--execution-providers cuda --output-video-encoder libx264 --output-video-quality 90"
run() { name=$1; shift
  o=$OUT/s2_${name}_720_timed.mp4; rm -f $o
  s=$(date +%s%N)
  python facefusion.py headless-run -s $S -t $T -o $o $COMMON "$@" > /workspace/lab/timelog_${name}.txt 2>&1
  e=$(date +%s%N)
  ms=$(( (e - s) / 1000000 ))
  p=$(tr '\r' '\n' < /workspace/lab/timelog_${name}.txt | grep -o 'succeeded in [0-9.]* seconds' | tail -1 | grep -o '[0-9.]*')
  sz=$(stat -c%s $o 2>/dev/null || echo FAIL)
  echo "$name,$(( ms / 1000 )).$(( (ms % 1000) / 100 )),${p:-NA},$sz" >> $CSV
}
A="--processors face_swapper --face-swapper-model hyperswap_1a_256"
B="--processors face_swapper face_enhancer --face-swapper-model hyperswap_1a_256 --face-enhancer-model gfpgan_1.4 --face-enhancer-blend 80"
C="--processors face_swapper expression_restorer face_enhancer --face-swapper-model hyperswap_1a_256 --expression-restorer-model live_portrait --expression-restorer-factor 80 --face-enhancer-model gfpgan_1.4 --face-enhancer-blend 80"
D="$C --face-swapper-pixel-boost 512x512"
for cfg in A B C D; do eval "args=\$$cfg"; run $cfg $args; done
echo TIMING_DONE >> $CSV
