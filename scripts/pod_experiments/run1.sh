source /workspace/ffenv/bin/activate
cd /workspace/facefusion
echo "processors available:"; ls facefusion/processors/modules | grep -v __ | sed 's/\.py//' | tr '\n' ' '; echo
rm -f /workspace/lab/out/s2_A_hyp1a_720.mp4
nohup bash -c '( time python facefusion.py headless-run \
  -s /workspace/lab/selfies/selfie2.jpg \
  -t /workspace/lab/templates/clip01_720.mp4 \
  -o /workspace/lab/out/s2_A_hyp1a_720.mp4 \
  --processors face_swapper \
  --face-swapper-model hyperswap_1a_256 \
  --execution-providers cuda \
  --output-video-encoder libx264 --output-video-quality 90 ) > /workspace/lab/run_s2_A.log 2>&1' > /dev/null 2>&1 &
sleep 3; echo "started"
