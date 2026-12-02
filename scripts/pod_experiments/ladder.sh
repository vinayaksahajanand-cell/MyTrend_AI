source /workspace/ffenv/bin/activate
cd /workspace/facefusion
OUT=/workspace/lab/out; CSV=/workspace/lab/results_s1.csv
S=/workspace/lab/selfies/selfie2.jpg; T=/workspace/lab/templates/clip01_720.mp4
echo "config,run,seconds,output_mb" > $CSV
COMMON="--execution-providers cuda --output-video-encoder libx264 --output-video-quality 90"
run() { # name run args...
  name=$1; r=$2; shift 2
  o=$OUT/s2_${name}_720_r${r}.mp4; rm -f $o
  s=$(date +%s.%N)
  python facefusion.py headless-run -s $S -t $T -o $o $COMMON "$@" > /workspace/lab/log_${name}_r${r}.txt 2>&1
  e=$(date +%s.%N)
  mb=$(du -m $o 2>/dev/null | cut -f1)
  printf "%s,%s,%.1f,%s\n" $name $r $(echo "$e - $s" | bc) "${mb:-FAIL}" >> $CSV
}
A="--processors face_swapper --face-swapper-model hyperswap_1a_256"
B="--processors face_swapper face_enhancer --face-swapper-model hyperswap_1a_256 --face-enhancer-model gfpgan_1.4 --face-enhancer-blend 80"
C="--processors face_swapper expression_restorer face_enhancer --face-swapper-model hyperswap_1a_256 --expression-restorer-model live_portrait --expression-restorer-factor 80 --face-enhancer-model gfpgan_1.4 --face-enhancer-blend 80"
D="$C --face-swapper-pixel-boost 512x512"
run A 2 $A
for cfg in B C D; do eval "args=\$$cfg"; run $cfg 1 $args; run $cfg 2 $args; done
echo ALL_DONE >> $CSV
