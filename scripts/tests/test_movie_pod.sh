#!/usr/bin/env bash
# CPU-only fake-environment tests for run_movie.sh and movie_batch.sh (notes/movie_template_tests/test_manifest_v2.json): runs M1, M2, M3 and, since 2026-12-01, the owner's quick test Q1.
# Run from Windows:  wsl -d Ubuntu bash /mnt/c/Users/DREAMWORLD/Downloads/myprojects/mytrend_AI/scripts/tests/test_movie_pod.sh
# Real flock, real GNU timeout. NO Pod, NO ssh/scp, NO GPU, NO network, NO FaceFusion, NO real image: fake `python`, fake `nvidia-smi`, dummy files.
REPO=${REPO:-/mnt/c/Users/DREAMWORLD/Downloads/myprojects/mytrend_AI}; S=$REPO/scripts/pod_experiments
ROOT=/tmp/movietest; rm -rf "$ROOT"; mkdir -p "$ROOT"; export PATH=/usr/bin:/bin:$PATH
PASS=0; FAILN=0
check() { if [ "$2" = "0" ]; then echo "  PASS: $1"; PASS=$((PASS + 1)); else echo "  FAIL: $1"; FAILN=$((FAILN + 1)); fi; }
MODELNAMES="2dfan4 arcface_w600k_r50 bisenet_resnet_34 fairface fan_68_5 gfpgan_1.4 hyperswap_1a_256 kim_vocal_2 nsfw_1 nsfw_2 nsfw_3 xseg_1 yoloface_8n"
SEGS="M1_dangal_seg5.0-9.9.mp4 M2_nana_seg0.0-5.4.mp4 M3_ironman_seg0.6-5.2_sq496.mp4"

mkcase() {   # mkcase <name> [pod id the identity stub reports]
  C=$ROOT/$1; LAB=$C/lab; FF=$C/ff; VENV=$C/venv; MODELS=$FF/.assets/models
  mkdir -p "$LAB/templates" "$LAB/selfies" "$LAB/movie" "$MODELS" "$VENV/bin"
  cp "$S"/run_movie.sh "$S"/movie_batch.sh "$S"/model_manifest.sh "$LAB/"; touch "$FF/facefusion.py"
  for n in $MODELNAMES; do echo "model $n" > "$MODELS/$n.onnx"; printf 'c%07x' ${#n} > "$MODELS/$n.hash"; done
  ( cd "$MODELS" && for n in $MODELNAMES; do echo "$(sha256sum $n.onnx | cut -d' ' -f1)  $n.onnx"; done > "$LAB/movie/MANIFEST.sha256"; for n in $MODELNAMES; do echo "$(cat $n.hash)  $n.onnx"; done > "$LAB/movie/MANIFEST.crc" )
  echo "image three" > "$LAB/selfies/P003_rohit.jpg"
  for t in $SEGS; do echo "template $t" > "$LAB/templates/$t"; done
  ( cd "$LAB" && { sha256sum selfies/P003_rohit.jpg | awk '{print $1"  P003_rohit.jpg"}'; for t in $SEGS; do sha256sum templates/$t | awk -v n=$t '{print $1"  "n}'; done; } > movie/expected_sha256.txt )
  printf '#!/usr/bin/env bash\necho "stub preflight"\n' > "$LAB/verify_pod.sh"
  printf '#!/usr/bin/env bash\necho "POD_ID=%s"\n' "${2:-podok}" > "$LAB/pod_identity.sh"
  printf 'export PATH="%s/bin:$PATH"\n' "$VENV" > "$VENV/bin/activate"
  cat > "$VENV/bin/python" <<'PYEOF'
#!/usr/bin/env bash
a=("$@"); out=""; for ((k = 0; k < ${#a[@]}; k++)); do [ "${a[$k]}" = "-o" ] && out=${a[$((k + 1))]}; done
echo "$*" >> "$FAKE_LOG"; name=$(basename "$out")
[ -n "$FAKE_FAIL_ON" ] && [[ "$name" == *"$FAKE_FAIL_ON"* ]] && { echo "fake FaceFusion failure" >&2; exit 1; }
[ -n "$FAKE_HANG_ON" ] && [[ "$name" == *"$FAKE_HANG_ON"* ]] && { echo partial > "$out"; exec sleep 600; }
[ -n "$FAKE_DL_ON" ] && [[ "$name" == *"$FAKE_DL_ON"* ]] && echo downloaded > "$MODELS_DIR/surprise_model.onnx"
[ -n "$FAKE_SLEEP" ] && sleep "$FAKE_SLEEP"
mkdir -p "$(dirname "$out")"; head -c 4000 /dev/zero > "$out"; echo "processing succeeded in 1.50 seconds"
PYEOF
  printf '#!/usr/bin/env bash\nwhile true; do echo "1234, 55"; sleep 0.5; done\n' > "$VENV/bin/nvidia-smi"
  chmod +x "$VENV/bin/python" "$VENV/bin/nvidia-smi" "$LAB"/*.sh; : > "$C/fake.log"
}
runbatch() { local log=$1; shift
  env LAB="$LAB" FF="$FF" VENV="$VENV" MODELS_DIR="$MODELS" FAKE_LOG="$C/fake.log" "$@" bash "$LAB/movie_batch.sh" > "$C/$log" 2>&1; RC=$?; }
runone() { local log=$1; shift
  env LAB="$LAB" FF="$FF" VENV="$VENV" MODELS_DIR="$MODELS" FAKE_LOG="$C/fake.log" "$@" > "$C/$log" 2>&1; RC=$?; }
B=(EXPECTED_POD_ID=podok SELFIE=P003_rohit.jpg RUNS="M1 M2 M3")
nmp4() { ls "$LAB/out_movie" 2>/dev/null | grep -c '\.mp4$'; }
last() { tail -1 "$C/$1" | cut -c1-190; }
nowrite() { [ ! -d "$LAB/logs_movie" ] && [ ! -d "$LAB/out_movie" ]; }
ONE="run_movie.sh"

echo "################ D  DRY_RUN: one command shape for all three cuts"
mkcase d
for r in M1 M2 M3; do env LAB="$LAB" FF="$FF" SELFIE=P003_rohit.jpg DRY_RUN=1 bash "$LAB/run_movie.sh" $r > "$C/d_$r.txt" 2>/dev/null; done
norm() { sed -e 's/ -o [^ ]*//' -e 's/^cd [^ ]* && //' "$1"; }
base() { echo "python facefusion.py headless-run -s $LAB/selfies/P003_rohit.jpg -t $LAB/templates/$1 --processors face_swapper --face-swapper-model hyperswap_1a_256 --face-selector-mode one --face-selector-order large-small --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90 $2"; }
OCCF="--face-mask-types box occlusion --face-occluder-model xseg_1"; NOOCC="--face-mask-types box"
check "M1 command is exactly the approved one (swapper only, occlusion, large-small)" "$([ "$(norm $C/d_M1.txt)" = "$(base M1_dangal_seg5.0-9.9.mp4 "$OCCF")" ]; echo $?)"
check "M2 command is exactly the approved one" "$([ "$(norm $C/d_M2.txt)" = "$(base M2_nana_seg0.0-5.4.mp4 "$OCCF")" ]; echo $?)"
check "M3 command is exactly the approved one: NO occlusion mask, no occluder flag (box mask only)" "$([ "$(norm $C/d_M3.txt)" = "$(base M3_ironman_seg0.6-5.2_sq496.mp4 "$NOOCC")" ] && ! grep -q "occlusion" $C/d_M3.txt && ! grep -q "xseg" $C/d_M3.txt; echo $?)"
check "no enhancer anywhere in the dry-run commands" "$([ "$(cat $C/d_M*.txt | grep -c 'face_enhancer')" = 0 ]; echo $?)"
check "output names are <RUN>_<selfie stem>.mp4 under out_movie" "$([ "$(cat $C/d_M*.txt | grep -c 'out_movie/M[123]_P003_rohit.mp4')" = 3 ]; echo $?)"

echo; echo "################ U  run_movie.sh refusals and guards"
mkcase u
runone u1.log SELFIE=selfie2.jpg bash "$LAB/$ONE" M1; check "stock selfie name REFUSED (exit 2)" "$([ $RC = 2 ] && [ ! -s $C/fake.log ]; echo $?)"
runone u2.log SELFIE=img_rohit.jpg bash "$LAB/$ONE" M1; check "original-style file name REFUSED (exit 2)" "$([ $RC = 2 ]; echo $?)"
runone u3.log SELFIE=P003_rohit.jpg bash "$LAB/$ONE" Y1; check "unknown run id Y1 REFUSED (exit 2)" "$([ $RC = 2 ] && grep -q 'not one of M1, M2, M3' $C/u3.log; echo $?)"
runone u4.log SELFIE=P003_rohit.jpg RENDER_TIMEOUT=0 bash "$LAB/$ONE" M1; check "RENDER_TIMEOUT=0 REFUSED" "$([ $RC = 2 ]; echo $?)"
runone u4b.log SELFIE=P003_rohit.jpg RENDER_TIMEOUT=601 bash "$LAB/$ONE" M1; check "RENDER_TIMEOUT=601 REFUSED" "$([ $RC = 2 ]; echo $?)"
runone u5.log SELFIE=P003_rohit.jpg bash "$LAB/$ONE" M1
check "valid run: exit 0, one mp4, metrics row with 13 columns and status OK" "$([ $RC = 0 ] && [ "$(nmp4)" = 1 ] && awk -F, '{exit !(NF==13 && $12=="OK" && $11=="0")}' $LAB/logs_movie/metrics_M1_P003_rohit.csv; echo $?)"
runone u6.log SELFIE=P003_rohit.jpg bash "$LAB/$ONE" M1; check "re-run SKIPs the existing output (never overwrites)" "$([ $RC = 0 ] && grep -q SKIP $C/u6.log; echo $?)"
mkcase u2; rm -f "$MODELS/xseg_1.onnx"
for r in M1 M2 M3; do runone v_$r.log SELFIE=P003_rohit.jpg bash "$LAB/$ONE" $r; echo "$r:$RC" >> "$C/rcs"; done
check "without xseg_1: M1 and M2 (occlusion) REFUSED exit 3, M3 (no occlusion) still runs (exit 0)" "$([ "$(tr '
' ' ' < $C/rcs)" = 'M1:3 M2:3 M3:0 ' ] && [ "$(wc -l < $C/fake.log)" = 1 ] && grep -q M3_ironman $C/fake.log; echo $?)"
mkcase u3; rm -f "$MODELS/xseg_1.hash"; runone w1.log SELFIE=P003_rohit.jpg bash "$LAB/$ONE" M2; check "missing xseg_1.hash REFUSED exit 3" "$([ $RC = 3 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase u4; echo tampered >> "$LAB/selfies/P003_rohit.jpg"; runone x1.log SELFIE=P003_rohit.jpg bash "$LAB/$ONE" M1
check "image changed after upload: REFUSED exit 3" "$([ $RC = 3 ] && grep -q 'does not match its recorded SHA-256' $C/x1.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase u4b; echo tampered >> "$LAB/templates/M2_nana_seg0.0-5.4.mp4"; runone x1b.log SELFIE=P003_rohit.jpg bash "$LAB/$ONE" M2
check "cut changed after upload: REFUSED exit 3" "$([ $RC = 3 ] && grep -q 'does not match its recorded SHA-256' $C/x1b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase u5; rm "$LAB/movie/expected_sha256.txt"; runone x2.log SELFIE=P003_rohit.jpg bash "$LAB/$ONE" M1; check "no input-hash record: REFUSED exit 3" "$([ $RC = 3 ]; echo $?)"
mkcase u6; sed -i 's/$/\r/' "$LAB/movie/expected_sha256.txt"; runone x3.log SELFIE=P003_rohit.jpg bash "$LAB/$ONE" M1
check "hash record with CRLF: REFUSED exit 3 with a clear message" "$([ $RC = 3 ] && grep -q 'CR (Windows) line endings' $C/x3.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase u6b; rm "$LAB/templates/M3_ironman_seg0.6-5.2_sq496.mp4"; runone x3b.log SELFIE=P003_rohit.jpg bash "$LAB/$ONE" M3; check "cut missing: exit 3 MISSING INPUT" "$([ $RC = 3 ] && grep -q 'MISSING INPUT' $C/x3b.log; echo $?)"
mkcase u7; runone x4.log SELFIE=P003_rohit.jpg RENDER_TIMEOUT=2 FAKE_HANG_ON=M1_ bash "$LAB/$ONE" M1
check "hung render is killed at the timeout: exit 124, status TIMEOUT, output renamed to *.partial" "$([ $RC = 124 ] && grep -q ',124,TIMEOUT,' $LAB/logs_movie/metrics_M1_P003_rohit.csv && ls $LAB/out_movie | grep -q 'TIMEOUT.*partial' && [ ! -e $LAB/out_movie/M1_P003_rohit.mp4 ]; echo $?)"
mkcase u8; runone x5.log SELFIE=P003_rohit.jpg FAKE_FAIL_ON=M1_ bash "$LAB/$ONE" M1
check "failed render: exit 1, status FAIL, no finished output" "$([ $RC = 1 ] && grep -q ',FAIL,' $LAB/logs_movie/metrics_M1_P003_rohit.csv && [ "$(nmp4)" = 0 ]; echo $?)"

echo; echo "################ B  movie_batch.sh: M1 M2 M3 in one session"
mkcase b1; runbatch b.log "${B[@]}"
check "MOVIE_BATCH_SUCCESS runs_succeeded=3 of 3, exit 0, status file, 3 mp4" "$([ $RC = 0 ] && [ "$(last b.log)" = 'MOVIE_BATCH_SUCCESS runs_succeeded=3 of 3' ] && [ "$(cat $LAB/logs_movie/batch_status.txt)" = 'MOVIE_BATCH_SUCCESS runs_succeeded=3 of 3' ] && [ "$(nmp4)" = 3 ]; echo $?)"
check "FaceFusion called exactly 3 times, in the order M1, M2, M3" "$([ "$(wc -l < $C/fake.log)" = 3 ] && [ "$(grep -o 'M[0-9]_P003' $C/fake.log | tr '\n' ' ')" = 'M1_P003 M2_P003 M3_P003 ' ]; echo $?)"
check "each call uses its own cut" "$([ "$(sed -n 1p $C/fake.log | grep -c M1_dangal)" = 1 ] && [ "$(sed -n 2p $C/fake.log | grep -c M2_nana)" = 1 ] && [ "$(sed -n 3p $C/fake.log | grep -c M3_ironman)" = 1 ]; echo $?)"
check "first run timeout 300 s, the other two 240 s" "$([ "$(grep -c 'run 1 of 3.*timeout 300s' $C/b.log)" = 1 ] && [ "$(grep -c 'run [23] of 3.*timeout 240s' $C/b.log)" = 2 ]; echo $?)"
check "models verified before the renders and none downloaded this session" "$(grep -q 'models verified: 13 files' $C/b.log && [ ! -s $LAB/logs_movie/models_downloaded_this_session.txt ]; echo $?)"
check "the checksum list names all 3 outputs" "$([ "$(grep -c mp4 $LAB/logs_movie/outputs_sha256.txt)" = 3 ]; echo $?)"
check "calls: M1 and M2 carry the occlusion mask, M3 does not; all large-small, no enhancer" "$([ "$(grep -c 'face-occluder-model xseg_1' $C/fake.log)" = 2 ] && [ "$(sed -n 3p $C/fake.log | grep -c occlusion)" = 0 ] && [ "$(sed -n 2p $C/fake.log | grep -c occlusion)" = 1 ] && [ "$(grep -c 'large-small' $C/fake.log)" = 3 ] && [ "$(grep -c 'face_enhancer' $C/fake.log)" = 0 ]; echo $?)"
mkcase b2; runbatch b.log "${B[@]}" RUNS="M3 M1"; check "a subset in a chosen order is honoured (M3 then M1)" "$([ $RC = 0 ] && [ "$(grep -o 'M[0-9]_P003' $C/fake.log | tr '\n' ' ')" = 'M3_P003 M1_P003 ' ]; echo $?)"

echo; echo "################ A  arguments, identity, lock"
mkcase a1; runbatch b.log SELFIE=P003_rohit.jpg RUNS="M1"
check "no EXPECTED_POD_ID: ABORTED exit 4, nothing written or run" "$([ $RC = 4 ] && grep -q 'EXPECTED_POD_ID is not set' $C/b.log && [ ! -s $C/fake.log ] && nowrite; echo $?)"
mkcase a2 other; runbatch b.log "${B[@]}"; check "wrong Pod id: ABORTED exit 4, no render" "$([ $RC = 4 ] && grep -q 'Pod id is .other.' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase a3; runbatch b.log EXPECTED_POD_ID=podok SELFIE=P003_rohit.jpg
check "RUNS not set (no default): ABORTED exit 2, nothing written, nothing rendered" "$([ $RC = 2 ] && grep -q 'RUNS is not set or is empty' $C/b.log && [ ! -s $C/fake.log ] && nowrite; echo $?)"
mkcase a4; runbatch b.log "${B[@]}" RUNS=""; check "RUNS empty: ABORTED exit 2, nothing written" "$([ $RC = 2 ] && [ ! -s $C/fake.log ] && nowrite; echo $?)"
mkcase a5; runbatch b.log "${B[@]}" RUNS="   "; check "RUNS only blanks: ABORTED exit 2, nothing written" "$([ $RC = 2 ] && [ ! -s $C/fake.log ] && nowrite; echo $?)"
mkcase a6; runbatch b.log "${B[@]}" RUNS="M1 M4"; check "unknown run id: ABORTED exit 2" "$([ $RC = 2 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase a7; runbatch b.log "${B[@]}" RUNS="Y1"; check "the previous experiment's run id: ABORTED exit 2" "$([ $RC = 2 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase a8; runbatch b.log "${B[@]}" RUNS="M2 M2"; check "duplicate run id: ABORTED exit 2" "$([ $RC = 2 ]; echo $?)"
mkcase a9; runbatch b.log EXPECTED_POD_ID=podok SELFIE=selfie2.jpg RUNS="M1"; check "stock selfie name: ABORTED exit 2, no render" "$([ $RC = 2 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase a10; runbatch b.log EXPECTED_POD_ID=podok RUNS="M1"; check "SELFIE not set: ABORTED exit 2" "$([ $RC = 2 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase a11
( env LAB="$LAB" FF="$FF" VENV="$VENV" MODELS_DIR="$MODELS" FAKE_LOG="$C/fake.log" FAKE_SLEEP=2 "${B[@]}" RUNS="M1 M2" bash "$LAB/movie_batch.sh" > "$C/A.log" 2>&1 ) & sleep 1
runbatch B.log "${B[@]}" RUNS="M1 M2"; wait
check "a second batch while one holds the lock: ABORTED exit 5, no extra render" "$([ $RC = 5 ] && grep -q 'holds the lock' $C/B.log && [ "$(wc -l < $C/fake.log)" = 2 ]; echo $?)"

echo; echo "################ I  inputs and models"
mkcase i1; rm "$LAB/selfies/P003_rohit.jpg"; runbatch b.log "${B[@]}"; check "image missing on the Pod: ABORTED exit 3, no render" "$([ $RC = 3 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase i1b; rm "$LAB/templates/M2_nana_seg0.0-5.4.mp4"; runbatch b.log "${B[@]}"; check "a cut missing on the Pod: ABORTED exit 3, no render at all" "$([ $RC = 3 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase i2; sed -i 's/$/\r/' "$LAB/movie/expected_sha256.txt"; runbatch b.log "${B[@]}"
check "hash record with CRLF: ABORTED exit 3 naming the line endings, no render" "$([ $RC = 3 ] && grep -q 'CR (Windows) line endings' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase i3; grep -v 'P003_rohit' "$LAB/movie/expected_sha256.txt" > "$C/e" && cp "$C/e" "$LAB/movie/expected_sha256.txt"; runbatch b.log "${B[@]}"
check "image not in the hash record: ABORTED exit 3, no render" "$([ $RC = 3 ] && grep -q 'not in the recorded input hashes' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase i3b; grep -v 'M3_ironman' "$LAB/movie/expected_sha256.txt" > "$C/e" && cp "$C/e" "$LAB/movie/expected_sha256.txt"; runbatch b.log "${B[@]}"
check "a cut not in the hash record: ABORTED exit 3, no render" "$([ $RC = 3 ] && grep -q 'not in the recorded input hashes' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase i4; rm -f "$MODELS/xseg_1.onnx"; runbatch b.log "${B[@]}"; check "missing model: ABORTED exit 8, no render" "$([ $RC = 8 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase i5; echo x >> "$MODELS/xseg_1.onnx"; runbatch b.log "${B[@]}"; check "tampered model: ABORTED exit 8, no render" "$([ $RC = 8 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase i6; printf 'deadbeef' > "$MODELS/xseg_1.hash"; runbatch b.log "${B[@]}"; check "CRC mismatch: ABORTED exit 8, no render" "$([ $RC = 8 ] && grep -q 'CRC' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase i7b; grep -v xseg_1 "$LAB/movie/MANIFEST.sha256" > "$C/m" && cp "$C/m" "$LAB/movie/MANIFEST.sha256"; runbatch b.log "${B[@]}" RUNS="M3"
check "manifest without xseg_1 is fine for M3 alone (no occlusion mask)" "$([ $RC = 0 ] && [ "$(last b.log)" = 'MOVIE_BATCH_SUCCESS runs_succeeded=1 of 1' ]; echo $?)"
mkcase i7; grep -v xseg_1 "$LAB/movie/MANIFEST.sha256" > "$C/m" && cp "$C/m" "$LAB/movie/MANIFEST.sha256"; runbatch b.log "${B[@]}" RUNS="M2"
check "manifest does not cover xseg_1: ABORTED exit 8, no render" "$([ $RC = 8 ] && grep -q 'xseg_1 needed by every run' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"

echo; echo "################ F  failures, timeouts, clock guards"
mkcase f1; runbatch b.log "${B[@]}" FAKE_FAIL_ON=M2_
check "M2 fails: ABORTED runs_succeeded=1 of 3, exit 1, M3 never started (2 calls)" "$([ $RC = 1 ] && grep -q 'MOVIE_BATCH_ABORTED runs_succeeded=1 of 3 reason="run M2 failed' $C/b.log && [ "$(wc -l < $C/fake.log)" = 2 ]; echo $?)"
mkcase f2; runbatch b.log "${B[@]}" FIRST_TIMEOUT=5 NEXT_TIMEOUT=2 FAKE_HANG_ON=M2_
check "M2 hangs: killed at the timeout, ABORTED runs_succeeded=1 of 3, M3 not started" "$([ $RC = 1 ] && grep -q 'run M2 timed out' $C/b.log && [ "$(wc -l < $C/fake.log)" = 2 ]; echo $?)"
mkcase f3; runbatch b.log "${B[@]}" FAKE_DL_ON=M3_
check "FaceFusion downloads a model by itself: detected, batch ABORTED (not SUCCESS)" "$([ $RC = 1 ] && grep -q 'downloaded model files by itself' $C/b.log && ! grep -q 'MOVIE_BATCH_SUCCESS' $C/b.log; echo $?)"
mkcase f4; runbatch b.log "${B[@]}" FAKE_UPTIME=1501; check "clock 1501 s (past T+25): no run started, ABORTED time guard" "$([ $RC = 1 ] && grep -q 'time guard' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase f4b; runbatch b.log "${B[@]}" FAKE_UPTIME=1500; check "clock exactly 1500 s: a run still starts (the limit is 'after T+25')" "$([ "$(wc -l < $C/fake.log)" -ge 1 ]; echo $?)"
mkcase f5; runbatch b.log "${B[@]}" FAKE_UPTIME=1680; check "clock 1680 s (T+28): hard stop, no run started" "$([ $RC = 1 ] && grep -q 'hard stop' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase f7; runbatch b.log "${B[@]}" RUNS="M1" FAKE_UPTIME=1480; check "clock 1480 s: the first-run timeout (300 s) is capped to the 200 s left before the hard stop" "$([ $RC = 0 ] && grep -q 'run 1 of 1.*timeout 200s' $C/b.log; echo $?)"
mkcase f8; runbatch b.log "${B[@]}" RUNS="M1" FAKE_UPTIME=1665 NO_NEW_RUN_AFTER_S=1670; check "only 15 s left before the hard stop: no run is started" "$([ $RC = 1 ] && grep -q 'only 15s left' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase f9; runbatch b.log "${B[@]}" DEPLOY_EPOCH=$(( $(date +%s) - 1600 )); check "DEPLOY_EPOCH is honoured (Deploy 1600 s ago: no new run)" "$([ $RC = 1 ] && grep -q 'time guard' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"

mkcase f10; runbatch b.log "${B[@]}" FAKE_UPTIME=1000; check "clock 1000 s (T+16.7): the old T+15 guard no longer stops the batch; all 3 runs complete" "$([ $RC = 0 ] && [ "$(wc -l < $C/fake.log)" = 3 ]; echo $?)"
mkcase f11; runbatch b.log "${B[@]}" FAKE_UPTIME=1400; check "clock 1400 s (T+23.3): past the old T+18 stop, a run still starts; first timeout is 280 s (capped to the time left)" "$([ "$(wc -l < $C/fake.log)" -ge 1 ] && grep -q 'run 1 of 3.*timeout 280s' $C/b.log; echo $?)"
mkcase f12; runbatch b.log "${B[@]}" RUNS="M2" FAKE_UPTIME=1000; check "separate batch 1 (M2 alone): success 1 of 1" "$([ $RC = 0 ] && [ "$(last b.log)" = 'MOVIE_BATCH_SUCCESS runs_succeeded=1 of 1' ]; echo $?)"
mkcase f13; runbatch b.log EXPECTED_POD_ID=podok SELFIE=P002_virat.jpg RUNS="M3"; check "separate batch 2 (M3 alone, other image) refuses when that image is not on the Pod / in the hash record" "$([ $RC = 3 ] && [ ! -s $C/fake.log ]; echo $?)"
echo; echo "################ Q  the quick test (run id Q1: the owner's own image and template)"
QSEL=P004_sourceimg.jpg; QTPL=mysample.mp4
mkq() { mkcase "$1"; echo "template quick test" > "$LAB/templates/$QTPL"; echo "image four" > "$LAB/selfies/$QSEL"
  ( cd "$LAB" && { sha256sum selfies/$QSEL | awk -v n=$QSEL '{print $1"  "n}'; sha256sum templates/$QTPL | awk -v n=$QTPL '{print $1"  "n}'; } >> movie/expected_sha256.txt ); }
QB=(EXPECTED_POD_ID=podok SELFIE=$QSEL RUNS="Q1" QUICK_TEMPLATE=$QTPL)

mkq q0
env LAB="$LAB" FF="$FF" SELFIE=$QSEL QUICK_TEMPLATE=$QTPL DRY_RUN=1 bash "$LAB/run_movie.sh" Q1 > "$C/q_d1.txt" 2>/dev/null
env LAB="$LAB" FF="$FF" SELFIE=$QSEL QUICK_TEMPLATE=$QTPL QUICK_OCC=1 DRY_RUN=1 bash "$LAB/run_movie.sh" Q1 > "$C/q_d2.txt" 2>/dev/null
qbase() { echo "python facefusion.py headless-run -s $LAB/selfies/$QSEL -t $LAB/templates/$QTPL --processors face_swapper --face-swapper-model hyperswap_1a_256 --face-selector-mode one --face-selector-order large-small --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90 $1"; }
check "Q1 default command: swapper only, largest face first, BOX mask only (no occluder flag), the owner's two files" "$([ "$(norm $C/q_d1.txt)" = "$(qbase "$NOOCC")" ] && ! grep -q occlusion $C/q_d1.txt; echo $?)"
check "Q1 with QUICK_OCC=1: box + occlusion + xseg_1, everything else identical" "$([ "$(norm $C/q_d2.txt)" = "$(qbase "$OCCF")" ]; echo $?)"
check "Q1 has no enhancer and the output is out_movie/Q1_<image stem>.mp4" "$([ "$(cat $C/q_d1.txt $C/q_d2.txt | grep -c face_enhancer)" = 0 ] && [ "$(cat $C/q_d1.txt $C/q_d2.txt | grep -c 'out_movie/Q1_P004_sourceimg.mp4')" = 2 ]; echo $?)"

mkq q1
for bad in "../evil.mp4" "a b.mp4" "x.mov" ".hidden.mp4" "dir/x.mp4" "x.mp4;rm" ""; do
  runone q1.log SELFIE=$QSEL QUICK_TEMPLATE="$bad" bash "$LAB/$ONE" Q1; echo "$RC" >> "$C/qrc"
done
check "bad QUICK_TEMPLATE values (path, space, wrong type, hidden, directory, shell characters, empty) are all REFUSED exit 2; FaceFusion never called" "$([ "$(sort -u $C/qrc | tr '\n' ' ')" = '2 ' ] && [ ! -s $C/fake.log ]; echo $?)"
runone q2.log SELFIE=$QSEL QUICK_TEMPLATE=$QTPL QUICK_OCC=2 bash "$LAB/$ONE" Q1; check "QUICK_OCC=2 REFUSED exit 2" "$([ $RC = 2 ] && [ ! -s $C/fake.log ]; echo $?)"
runone q3.log SELFIE=$QSEL QUICK_TEMPLATE=$QTPL bash "$LAB/$ONE" Q1
check "valid Q1 run: exit 0, one mp4, metrics row with 13 columns, status OK, FaceFusion called once without the occlusion mask" "$([ $RC = 0 ] && [ "$(nmp4)" = 1 ] && awk -F, '{exit !(NF==13 && $12=="OK" && $11=="0")}' $LAB/logs_movie/metrics_Q1_P004_sourceimg.csv && [ "$(wc -l < $C/fake.log)" = 1 ] && ! grep -q occlusion $C/fake.log; echo $?)"

mkq q4; echo tampered >> "$LAB/templates/$QTPL"; runone q4.log SELFIE=$QSEL QUICK_TEMPLATE=$QTPL bash "$LAB/$ONE" Q1
check "template changed after upload: REFUSED exit 3, FaceFusion never called" "$([ $RC = 3 ] && grep -q 'does not match its recorded SHA-256' $C/q4.log && [ ! -s $C/fake.log ]; echo $?)"
mkq q5; echo tampered >> "$LAB/selfies/$QSEL"; runone q5.log SELFIE=$QSEL QUICK_TEMPLATE=$QTPL bash "$LAB/$ONE" Q1
check "image changed after upload: REFUSED exit 3" "$([ $RC = 3 ] && [ ! -s $C/fake.log ]; echo $?)"
mkq q6; rm "$LAB/templates/$QTPL"; runone q6.log SELFIE=$QSEL QUICK_TEMPLATE=$QTPL bash "$LAB/$ONE" Q1; check "template missing on the Pod: exit 3 MISSING INPUT" "$([ $RC = 3 ] && grep -q 'MISSING INPUT' $C/q6.log; echo $?)"
mkq q7b; rm -f "$MODELS/xseg_1.onnx"; runone q7b.log SELFIE=$QSEL QUICK_TEMPLATE=$QTPL QUICK_OCC=1 bash "$LAB/$ONE" Q1; check "QUICK_OCC=1 without xseg_1 on the Pod: REFUSED exit 3; without QUICK_OCC the same Pod renders fine" "$([ $RC = 3 ] && [ ! -s $C/fake.log ] && { runone q7c.log SELFIE=$QSEL QUICK_TEMPLATE=$QTPL bash "$LAB/$ONE" Q1; [ $RC = 0 ]; }; echo $?)"

mkq q8; runbatch qb.log "${QB[@]}" HARD_STOP_S=1200 NO_NEW_RUN_AFTER_S=1080
check "quick batch: MOVIE_BATCH_SUCCESS runs_succeeded=1 of 1, one FaceFusion call, box mask only, the owner's template, output checksum listed" "$([ $RC = 0 ] && [ "$(last qb.log)" = 'MOVIE_BATCH_SUCCESS runs_succeeded=1 of 1' ] && [ "$(wc -l < $C/fake.log)" = 1 ] && grep -q "$QTPL" $C/fake.log && ! grep -q occlusion $C/fake.log && grep -q 'Q1_P004_sourceimg.mp4' $LAB/logs_movie/outputs_sha256.txt; echo $?)"
check "quick batch verified all 13 models first and downloaded none" "$(grep -q 'models verified: 13 files' $C/qb.log && [ ! -s $LAB/logs_movie/models_downloaded_this_session.txt ]; echo $?)"
mkq q9; grep -v xseg_1 "$LAB/movie/MANIFEST.sha256" > "$C/m" && cp "$C/m" "$LAB/movie/MANIFEST.sha256"; runbatch qb.log "${QB[@]}"
check "quick batch with the box mask works with a manifest that does not list xseg_1" "$([ $RC = 0 ] && [ "$(last qb.log)" = 'MOVIE_BATCH_SUCCESS runs_succeeded=1 of 1' ]; echo $?)"
mkq q10; grep -v xseg_1 "$LAB/movie/MANIFEST.sha256" > "$C/m" && cp "$C/m" "$LAB/movie/MANIFEST.sha256"; runbatch qb.log "${QB[@]}" QUICK_OCC=1
check "quick batch with QUICK_OCC=1 and a manifest without xseg_1: ABORTED exit 8, no render" "$([ $RC = 8 ] && grep -q 'xseg_1 needed' $C/qb.log && [ ! -s $C/fake.log ]; echo $?)"
mkq q11; runbatch qb.log "${QB[@]}" QUICK_OCC=1; check "quick batch with QUICK_OCC=1 and xseg_1 present: occlusion flags are used" "$([ $RC = 0 ] && grep -q 'face-occluder-model xseg_1' $C/fake.log; echo $?)"
mkq q12; runbatch qb.log EXPECTED_POD_ID=podok SELFIE=$QSEL RUNS="Q1"; check "quick batch without QUICK_TEMPLATE: ABORTED exit 2, nothing written or run" "$([ $RC = 2 ] && grep -q 'QUICK_TEMPLATE' $C/qb.log && [ ! -s $C/fake.log ] && nowrite; echo $?)"
mkq q13; runbatch qb.log EXPECTED_POD_ID=podok SELFIE=$QSEL RUNS="Q1" QUICK_TEMPLATE="../x.mp4"; check "quick batch with a path in QUICK_TEMPLATE: ABORTED exit 2, nothing written or run" "$([ $RC = 2 ] && [ ! -s $C/fake.log ] && nowrite; echo $?)"
mkq q14; runbatch qb.log "${QB[@]}" QUICK_OCC=2; check "quick batch with QUICK_OCC=2: ABORTED exit 2" "$([ $RC = 2 ] && [ ! -s $C/fake.log ]; echo $?)"
mkq q15; runbatch qb.log "${QB[@]}" RUNS="Q1 Q1"; check "Q1 listed twice: ABORTED exit 2" "$([ $RC = 2 ]; echo $?)"
mkq q16; runbatch qb.log EXPECTED_POD_ID=podok SELFIE=$QSEL QUICK_TEMPLATE=$QTPL; check "quick batch without RUNS: ABORTED exit 2 (no default)" "$([ $RC = 2 ] && [ ! -s $C/fake.log ]; echo $?)"
mkq q17; runbatch qb.log "${QB[@]}" EXPECTED_POD_ID=wrong; check "quick batch on the wrong Pod: ABORTED exit 4, no render" "$([ $RC = 4 ] && [ ! -s $C/fake.log ]; echo $?)"
mkq q18; runbatch qb.log "${QB[@]}" FAKE_FAIL_ON=Q1_; check "quick render fails: ABORTED runs_succeeded=0 of 1, exit 1, no finished output" "$([ $RC = 1 ] && grep -q 'MOVIE_BATCH_ABORTED runs_succeeded=0 of 1' $C/qb.log && [ "$(nmp4)" = 0 ]; echo $?)"
mkq q19; runbatch qb.log "${QB[@]}" FIRST_TIMEOUT=2 FAKE_HANG_ON=Q1_; check "quick render hangs: killed at the timeout, ABORTED, output renamed to *.partial" "$([ $RC = 1 ] && grep -q 'timed out' $C/qb.log && ls $LAB/out_movie | grep -q partial; echo $?)"
echo "-- quick clock limits (the cost cap: T+18 no new run, T+20 hard stop)"
mkq q20; runbatch qb.log "${QB[@]}" HARD_STOP_S=1200 NO_NEW_RUN_AFTER_S=1080 FAKE_UPTIME=1081; check "clock 1081 s: no run started (ABORTED time guard)" "$([ $RC = 1 ] && grep -q 'time guard' $C/qb.log && [ ! -s $C/fake.log ]; echo $?)"
mkq q21; runbatch qb.log "${QB[@]}" HARD_STOP_S=1200 NO_NEW_RUN_AFTER_S=1080 FAKE_UPTIME=1080; check "clock exactly 1080 s: the run still starts, its timeout is capped to the 120 s left" "$([ $RC = 0 ] && grep -q 'timeout 120s' $C/qb.log; echo $?)"
mkq q22; runbatch qb.log "${QB[@]}" HARD_STOP_S=1200 NO_NEW_RUN_AFTER_S=1080 FAKE_UPTIME=1200; check "clock 1200 s: hard stop, no run" "$([ $RC = 1 ] && grep -q 'hard stop' $C/qb.log && [ ! -s $C/fake.log ]; echo $?)"
mkq q23; runbatch qb.log "${QB[@]}" HARD_STOP_S=1200 NO_NEW_RUN_AFTER_S=1080 FAKE_UPTIME=1000; check "clock 1000 s: runs, the first-run timeout (300 s) is capped to the 200 s left" "$([ $RC = 0 ] && grep -q 'timeout 200s' $C/qb.log; echo $?)"
mkq q24; runbatch qb.log "${QB[@]}" HARD_STOP_S=1200 NO_NEW_RUN_AFTER_S=1190 FAKE_UPTIME=1185; check "only 15 s left before the hard stop: no run is started" "$([ $RC = 1 ] && grep -q 'only 15s left' $C/qb.log && [ ! -s $C/fake.log ]; echo $?)"
echo; echo "################ D  the two-person test (run id D1: two different photos, two passes)"
DSEL2=P005_other.jpg
mkd() { mkq "$1"; P1=$LAB/out_movie/pass1/D1_P004_sourceimg_pass1.mp4; FIN=$LAB/out_movie/D1_P004_sourceimg.mp4; M=$LAB/logs_movie/metrics_D1_P004_sourceimg.csv; echo "image five" > "$LAB/selfies/$DSEL2"; ( cd "$LAB" && sha256sum selfies/$DSEL2 | awk -v n=$DSEL2 '{print $1"  "n}' >> movie/expected_sha256.txt ); }
DB=(EXPECTED_POD_ID=podok SELFIE=$QSEL SELFIE2=$DSEL2 RUNS="D1" QUICK_TEMPLATE=$QTPL)
dcmd() { echo "python facefusion.py headless-run -s $LAB/selfies/$1 -t $2 -o $3 --processors face_swapper --face-swapper-model hyperswap_1a_256 --face-selector-mode reference --face-selector-order $4 --reference-face-position $5 --reference-frame-number $6 --reference-face-distance $7 --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90 $8"; }
mkd d0
env LAB="$LAB" FF="$FF" SELFIE=$QSEL SELFIE2=$DSEL2 QUICK_TEMPLATE=$QTPL DRY_RUN=1 bash "$LAB/run_movie.sh" D1 2>/dev/null | sed 's/^cd [^ ]* && //' > "$C/d_dry.txt"
check "D1 default: two commands, pass 1 = photo 1 onto the template (left dancer, position 0) into out_movie/pass1, pass 2 = photo 2 onto the pass 1 video (position 1) into the final file, box mask, no enhancer" "$([ "$(wc -l < $C/d_dry.txt)" = 2 ] && [ "$(sed -n 1p $C/d_dry.txt)" = "$(dcmd $QSEL $LAB/templates/$QTPL $P1 left-right 0 0 0.3 '--face-mask-types box')" ] && [ "$(sed -n 2p $C/d_dry.txt)" = "$(dcmd $DSEL2 $P1 $FIN left-right 1 0 0.3 '--face-mask-types box')" ] && ! grep -q 'face_enhancer\|occlusion' $C/d_dry.txt; echo $?)"
env LAB="$LAB" FF="$FF" SELFIE=$QSEL SELFIE2=$DSEL2 QUICK_TEMPLATE=$QTPL QUICK_OCC=1 DUO_ORDER2=right-left DUO_POS2=0 DUO_FRAME=12 DUO_DIST=0.25 DRY_RUN=1 bash "$LAB/run_movie.sh" D1 2>/dev/null | sed 's/^cd [^ ]* && //' > "$C/d_dry2.txt"
check "D1 with custom slots (right-left/0, frame 12, distance 0.25) and QUICK_OCC=1: slot 2 and the occlusion mask appear exactly, slot 1 keeps its default" "$([ "$(sed -n 1p $C/d_dry2.txt)" = "$(dcmd $QSEL $LAB/templates/$QTPL $P1 left-right 0 12 0.25 '--face-mask-types box occlusion --face-occluder-model xseg_1')" ] && [ "$(sed -n 2p $C/d_dry2.txt)" = "$(dcmd $DSEL2 $P1 $FIN right-left 0 12 0.25 '--face-mask-types box occlusion --face-occluder-model xseg_1')" ]; echo $?)"
echo "-- refusals (exit 2, FaceFusion never called)"
mkd d1; : > "$C/drc"
for v in "SELFIE2=" "SELFIE2=$QSEL" "SELFIE2=selfie2.jpg" "SELFIE2=$DSEL2 DUO_ORDER1=diagonal" "SELFIE2=$DSEL2 DUO_POS2=10" "SELFIE2=$DSEL2 DUO_FRAME=x1" "SELFIE2=$DSEL2 DUO_DIST=1.5" "SELFIE2=$DSEL2 DUO_DIST=-0.1" "SELFIE2=$DSEL2 DUO_POS2=0" ; do
  env LAB="$LAB" FF="$FF" FAKE_LOG="$C/fake.log" SELFIE=$QSEL QUICK_TEMPLATE=$QTPL $v bash "$LAB/run_movie.sh" D1 > "$C/d_ref.log" 2>&1; echo $? >> "$C/drc"; done
check "no second photo / same photo twice / stock name / bad order / position 10 / bad frame / distance 1.5 / distance -0.1 / both dancers in the same slot: all REFUSED exit 2, FaceFusion never called" "$([ "$(sort -u $C/drc | tr '\n' ' ')" = '2 ' ] && [ "$(wc -l < $C/drc)" = 9 ] && [ ! -s $C/fake.log ]; echo $?)"
runone d_q.log SELFIE=$QSEL SELFIE2=$DSEL2 QUICK_TEMPLATE=$QTPL bash "$LAB/$ONE" Q1; check "a second photo on the one-person run Q1 is REFUSED exit 2" "$([ $RC = 2 ] && grep -q 'only for the two-person run D1' $C/d_q.log && [ ! -s $C/fake.log ]; echo $?)"
echo "-- a normal two-person run"
mkd d2; runone d2.log SELFIE=$QSEL SELFIE2=$DSEL2 QUICK_TEMPLATE=$QTPL bash "$LAB/$ONE" D1
check "valid D1: exit 0, FaceFusion called twice (photo 1 then photo 2), one finished mp4 in out_movie, the intermediate kept under out_movie/pass1" "$([ $RC = 0 ] && [ "$(wc -l < $C/fake.log)" = 2 ] && sed -n 1p $C/fake.log | grep -q "selfies/$QSEL" && sed -n 2p $C/fake.log | grep -q "selfies/$DSEL2" && [ "$(nmp4)" = 1 ] && [ -s $FIN ] && [ -s $P1 ]; echo $?)"
check "D1 metrics: one row, 13 columns, status OK, rc 0, both photos named, processing seconds are the SUM of both passes (1.50 + 1.50 = 3.00)" "$(awk -F, '{exit !(NF==13 && $12=="OK" && $11=="0" && $2 ~ /P004_sourceimg.jpg\+P005_other.jpg/ && $7=="3.00")}' $M; echo $?)"
runone d2b.log SELFIE=$QSEL SELFIE2=$DSEL2 QUICK_TEMPLATE=$QTPL bash "$LAB/$ONE" D1; check "re-running D1 SKIPs the finished output (never overwrites)" "$([ $RC = 0 ] && grep -q SKIP $C/d2b.log && [ "$(wc -l < $C/fake.log)" = 2 ]; echo $?)"
echo "-- input guards"
mkd d3; cp "$LAB/selfies/$QSEL" "$LAB/selfies/$DSEL2"; ( cd "$LAB" && sed -i "/$DSEL2/d" movie/expected_sha256.txt && sha256sum selfies/$DSEL2 | awk -v n=$DSEL2 '{print $1"  "n}' >> movie/expected_sha256.txt )
runone d3.log SELFIE=$QSEL SELFIE2=$DSEL2 QUICK_TEMPLATE=$QTPL bash "$LAB/$ONE" D1; check "two different file names with byte-identical content: REFUSED exit 3, FaceFusion never called" "$([ $RC = 3 ] && grep -q 'byte-identical' $C/d3.log && [ ! -s $C/fake.log ]; echo $?)"
mkd d4; echo tampered >> "$LAB/selfies/$DSEL2"; runone d4.log SELFIE=$QSEL SELFIE2=$DSEL2 QUICK_TEMPLATE=$QTPL bash "$LAB/$ONE" D1; check "second photo changed after upload: REFUSED exit 3 (hash record), FaceFusion never called" "$([ $RC = 3 ] && grep -q 'does not match its recorded SHA-256' $C/d4.log && [ ! -s $C/fake.log ]; echo $?)"
mkd d5; rm "$LAB/selfies/$DSEL2"; runone d5.log SELFIE=$QSEL SELFIE2=$DSEL2 QUICK_TEMPLATE=$QTPL bash "$LAB/$ONE" D1; check "second photo missing on the Pod: exit 3 MISSING INPUT" "$([ $RC = 3 ] && grep -q 'MISSING INPUT' $C/d5.log && [ ! -s $C/fake.log ]; echo $?)"
mkd d5b; sed -i "/$DSEL2/d" "$LAB/movie/expected_sha256.txt"; runone d5b.log SELFIE=$QSEL SELFIE2=$DSEL2 QUICK_TEMPLATE=$QTPL bash "$LAB/$ONE" D1; check "second photo not in the hash record: REFUSED exit 3" "$([ $RC = 3 ] && [ ! -s $C/fake.log ]; echo $?)"
mkd d5c; mkdir -p "$LAB/out_movie/pass1"; echo old > "$P1"; runone d5c.log SELFIE=$QSEL SELFIE2=$DSEL2 QUICK_TEMPLATE=$QTPL bash "$LAB/$ONE" D1; check "an old intermediate video exists: REFUSED exit 3, nothing overwritten, FaceFusion never called" "$([ $RC = 3 ] && [ "$(cat $P1)" = old ] && [ ! -s $C/fake.log ]; echo $?)"
echo "-- failures and time"
mkd d6; runone d6.log SELFIE=$QSEL SELFIE2=$DSEL2 QUICK_TEMPLATE=$QTPL FAKE_FAIL_ON=_pass1 bash "$LAB/$ONE" D1
check "pass 1 fails: exit 1, pass 2 NEVER started (one call), no finished mp4, metrics status FAIL" "$([ $RC = 1 ] && [ "$(wc -l < $C/fake.log)" = 1 ] && [ "$(nmp4)" = 0 ] && awk -F, '{exit !($12=="FAIL" && $8==0)}' $M && grep -q 'stopped in pass 1' $C/d6.log; echo $?)"
mkd d7; runone d7.log SELFIE=$QSEL SELFIE2=$DSEL2 QUICK_TEMPLATE=$QTPL FAKE_FAIL_ON=sourceimg.mp4 bash "$LAB/$ONE" D1
check "pass 2 fails: exit 1, two calls, no finished mp4, the intermediate is renamed to *.partial (not left looking finished), status FAIL" "$([ $RC = 1 ] && [ "$(wc -l < $C/fake.log)" = 2 ] && [ "$(nmp4)" = 0 ] && [ ! -e $P1 ] && ls $LAB/out_movie/pass1 | grep -q partial && awk -F, '{exit !($12=="FAIL")}' $M && grep -q 'stopped in pass 2' $C/d7.log; echo $?)"
mkd d8; runone d8.log SELFIE=$QSEL SELFIE2=$DSEL2 QUICK_TEMPLATE=$QTPL RENDER_TIMEOUT=2 FAKE_HANG_ON=_pass1 bash "$LAB/$ONE" D1
check "pass 1 hangs: killed at the time limit, exit 124, one call, status TIMEOUT" "$([ $RC = 124 ] && [ "$(wc -l < $C/fake.log)" = 1 ] && awk -F, '{exit !($12=="TIMEOUT")}' $M; echo $?)"
mkd d9; runone d9.log SELFIE=$QSEL SELFIE2=$DSEL2 QUICK_TEMPLATE=$QTPL RENDER_TIMEOUT=3 FAKE_SLEEP=2 bash "$LAB/$ONE" D1
check "ONE shared time limit: with 3 s in total and 2 s per pass, pass 2 gets only the 1 s left and is killed (exit 124, two calls), not given a fresh 3 s" "$([ $RC = 124 ] && [ "$(wc -l < $C/fake.log)" = 2 ] && [ "$(nmp4)" = 0 ]; echo $?)"
echo "-- the batch with D1"
mkd db1; runbatch db1.log "${DB[@]}"
check "D1 batch: MOVIE_BATCH_SUCCESS runs_succeeded=1 of 1, two FaceFusion calls, exactly one output checksum (the final video, not the intermediate)" "$([ $RC = 0 ] && [ "$(last db1.log)" = 'MOVIE_BATCH_SUCCESS runs_succeeded=1 of 1' ] && [ "$(wc -l < $C/fake.log)" = 2 ] && [ "$(grep -c mp4 $LAB/logs_movie/outputs_sha256.txt)" = 1 ] && grep -q 'D1_P004_sourceimg.mp4' $LAB/logs_movie/outputs_sha256.txt && ! grep -q pass1 $LAB/logs_movie/outputs_sha256.txt; echo $?)"
mkd db2; runbatch db2.log EXPECTED_POD_ID=podok SELFIE=$QSEL RUNS="D1" QUICK_TEMPLATE=$QTPL; check "D1 batch without SELFIE2: ABORTED exit 2, nothing written or run" "$([ $RC = 2 ] && grep -q 'SELFIE2' $C/db2.log && [ ! -s $C/fake.log ] && nowrite; echo $?)"
mkd db3; runbatch db3.log EXPECTED_POD_ID=podok SELFIE=$QSEL SELFIE2=$QSEL RUNS="D1" QUICK_TEMPLATE=$QTPL; check "D1 batch with the same photo twice: ABORTED exit 2, nothing written or run" "$([ $RC = 2 ] && [ ! -s $C/fake.log ] && nowrite; echo $?)"
mkd db4; runbatch db4.log "${QB[@]}" SELFIE2=$DSEL2; check "SELFIE2 given but only Q1 requested: ABORTED exit 2 (a stray second photo is never ignored)" "$([ $RC = 2 ] && [ ! -s $C/fake.log ] && nowrite; echo $?)"
mkd db5; sed -i "/$DSEL2/d" "$LAB/movie/expected_sha256.txt"; runbatch db5.log "${DB[@]}"; check "D1 batch with the second photo missing from the hash record: ABORTED exit 3, no render" "$([ $RC = 3 ] && grep -q 'not in the recorded input hashes' $C/db5.log && [ ! -s $C/fake.log ]; echo $?)"
mkd db6; rm "$LAB/selfies/$DSEL2"; runbatch db6.log "${DB[@]}"; check "D1 batch with the second photo not uploaded: ABORTED exit 3, no render" "$([ $RC = 3 ] && [ ! -s $C/fake.log ]; echo $?)"
mkd db7; runbatch db7.log "${DB[@]}" FAKE_FAIL_ON=sourceimg.mp4; check "D1 batch, pass 2 fails: ABORTED runs_succeeded=0 of 1, exit 1" "$([ $RC = 1 ] && grep -q 'MOVIE_BATCH_ABORTED runs_succeeded=0 of 1' $C/db7.log && [ "$(nmp4)" = 0 ]; echo $?)"
mkd db8; rm -f "$MODELS/xseg_1.onnx"; runbatch db8.log "${DB[@]}" QUICK_OCC=1; check "D1 batch with QUICK_OCC=1 but xseg_1 missing: ABORTED before any render (model check)" "$([ $RC != 0 ] && [ ! -s $C/fake.log ]; echo $?)"
mkd db9; runbatch db9.log "${DB[@]}" HARD_STOP_S=1200 NO_NEW_RUN_AFTER_S=1080 FAKE_UPTIME=1081; check "D1 batch past the T+18 min guard: no run started" "$([ $RC = 1 ] && grep -q 'time guard' $C/db9.log && [ ! -s $C/fake.log ]; echo $?)"
echo "-- the one-person command is untouched by the duo code"
check "run_movie.sh still has the one-person command array exactly once (the 91 checks above pin its exact text)" "$([ "$(grep -c 'CMD=(python facefusion.py headless-run -s "$LAB/selfies/$SELFIE"' $S/run_movie.sh)" = 1 ]; echo $?)"
echo; echo "=== TOTAL: $PASS passed, $FAILN failed"
[ "$FAILN" = 0 ]
