#!/usr/bin/env bash
# CPU-only fake-environment tests for run_diag.sh and diag_batch.sh (docs/DIAG_EXPERIMENT_PLAN.md).
# Run from Windows:  wsl -d Ubuntu bash /mnt/c/Users/DREAMWORLD/Downloads/myprojects/mytrend_AI/scripts/tests/test_diag_pod.sh
# Uses real flock, real GNU timeout and real process groups under WSL. NO Pod, NO ssh/scp, NO GPU, NO network, NO FaceFusion, NO real selfie:
# a fake `python` (fake FaceFusion), a fake `nvidia-smi`, dummy model files and dummy videos made of a few bytes.
REPO=${REPO:-/mnt/c/Users/DREAMWORLD/Downloads/myprojects/mytrend_AI}; S=$REPO/scripts/pod_experiments
ROOT=/tmp/diagtest; rm -rf "$ROOT"; mkdir -p "$ROOT"; export PATH=/usr/bin:/bin:$PATH
PASS=0; FAILN=0
check() { if [ "$2" = "0" ]; then echo "  PASS: $1"; PASS=$((PASS + 1)); else echo "  FAIL: $1"; FAILN=$((FAILN + 1)); fi; }
MODELNAMES="2dfan4 arcface_w600k_r50 bisenet_resnet_34 fairface fan_68_5 gfpgan_1.4 hyperswap_1a_256 kim_vocal_2 nsfw_1 nsfw_2 nsfw_3 xseg_1 yoloface_8n codeformer gpen_bfr_512 gpen_bfr_1024 restoreformer_plus_plus"

mkcase() {   # mkcase <name> [pod id the identity stub reports]
  C=$ROOT/$1; LAB=$C/lab; FF=$C/ff; VENV=$C/venv; MODELS=$FF/.assets/models
  mkdir -p "$LAB/templates" "$LAB/selfies" "$LAB/diag" "$MODELS" "$VENV/bin"
  cp "$S"/run_diag.sh "$S"/diag_batch.sh "$S"/model_manifest.sh "$LAB/"; touch "$FF/facefusion.py"
  for n in $MODELNAMES; do echo "model $n" > "$MODELS/$n.onnx"; printf 'c%07x' ${#n} > "$MODELS/$n.hash"; done
  ( cd "$MODELS" && for n in $MODELNAMES; do echo "$(sha256sum $n.onnx | cut -d' ' -f1)  $n.onnx"; done > "$LAB/diag/MANIFEST.sha256"; for n in $MODELNAMES; do echo "$(cat $n.hash)  $n.onnx"; done > "$LAB/diag/MANIFEST.crc" )
  echo "selfie three" > "$LAB/selfies/P003_rohit.jpg"; echo "selfie one" > "$LAB/selfies/P001_front.jpg"
  for t in male02_1080 male02_seg150-230_1080; do echo "template $t" > "$LAB/templates/$t.mp4"; done
  ( cd "$LAB" && { sha256sum selfies/P003_rohit.jpg | awk '{print $1"  P003_rohit.jpg"}'; sha256sum templates/male02_1080.mp4 | awk '{print $1"  male02_1080.mp4"}'; } > diag/expected_sha256.txt )
  printf '#!/usr/bin/env bash\necho "stub preflight"\n' > "$LAB/verify_pod.sh"
  printf '#!/usr/bin/env bash\necho "POD_ID=%s"\n' "${2:-podok}" > "$LAB/pod_identity.sh"
  printf 'export PATH="%s/bin:$PATH"\n' "$VENV" > "$VENV/bin/activate"
  cat > "$VENV/bin/python" <<'PYEOF'
#!/usr/bin/env bash
# fake FaceFusion: logs the command; FAKE_FAIL_ON / FAKE_HANG_ON / FAKE_DL_ON = substring of the output file name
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
  env LAB="$LAB" FF="$FF" VENV="$VENV" MODELS_DIR="$MODELS" FAKE_LOG="$C/fake.log" "$@" bash "$LAB/diag_batch.sh" > "$C/$log" 2>&1; RC=$?; }
runone() { local log=$1; shift
  env LAB="$LAB" FF="$FF" VENV="$VENV" MODELS_DIR="$MODELS" FAKE_LOG="$C/fake.log" "$@" > "$C/$log" 2>&1; RC=$?; }
B=(EXPECTED_POD_ID=podok SELFIE=P003_rohit.jpg SEG=male02_1080.mp4 RUNS="X0 X1 X2")
nmp4() { ls "$LAB/out_diag" 2>/dev/null | grep -c '\.mp4$'; }
last() { tail -1 "$C/$1" | cut -c1-190; }
nowrite() { [ ! -d "$LAB/logs_diag" ] && [ ! -d "$LAB/out_diag" ]; }

echo "################ D  DRY_RUN: the exact commands (X0 = Config B, X1 adds the occlusion mask, X2 adds the detector score)"
mkcase d
for r in X0 X1 X2; do env LAB="$LAB" FF="$FF" SELFIE=P003_rohit.jpg SEG=male02_1080.mp4 DRY_RUN=1 bash "$LAB/run_diag.sh" $r > "$C/d_$r.txt" 2>/dev/null; done
norm() { sed -e 's/ -o [^ ]*//' -e 's/^cd [^ ]* && //' "$1"; }
base_cmd="python facefusion.py headless-run -s $LAB/selfies/P003_rohit.jpg -t $LAB/templates/male02_1080.mp4 --processors face_swapper face_enhancer --face-swapper-model hyperswap_1a_256 --face-enhancer-model gfpgan_1.4 --face-enhancer-blend 80 --face-selector-mode one --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90"
check "X0 equals Config B exactly (the same flags as Sessions 5/6 and the sharpness test R0)" "$([ "$(norm $C/d_X0.txt)" = "$base_cmd" ]; echo $?)"
check "X1 = X0 plus --face-mask-types box occlusion --face-occluder-model xseg_1 only (same flags as Session 6 E1)" "$([ "$(norm $C/d_X1.txt)" = "$base_cmd --face-mask-types box occlusion --face-occluder-model xseg_1" ]; echo $?)"
check "X2 = X1 plus --face-detector-score 0.3 only" "$([ "$(norm $C/d_X2.txt)" = "$base_cmd --face-mask-types box occlusion --face-occluder-model xseg_1 --face-detector-score 0.3" ]; echo $?)"
check "X0 has no mask, occluder or detector flag (it is the control)" "$([ -z "$(norm $C/d_X0.txt | grep -E 'mask|occluder|detector')" ]; echo $?)"

echo; echo "################ U  run_diag.sh refusals and guards"
mkcase u
runone u1.log SELFIE=selfie2.jpg SEG=male02_1080.mp4 bash "$LAB/run_diag.sh" X0; check "stock selfie name REFUSED (exit 2)" "$([ $RC = 2 ] && [ ! -s $C/fake.log ]; echo $?)"
runone u2.log SELFIE=img_rohit.jpg SEG=male02_1080.mp4 bash "$LAB/run_diag.sh" X0; check "original-style file name img_rohit.jpg REFUSED (exit 2)" "$([ $RC = 2 ]; echo $?)"
runone u3.log SELFIE=P003_rohit.jpg SEG=male02_seg150-230_1080.mp4 bash "$LAB/run_diag.sh" X0; check "any other segment REFUSED (exit 2)" "$([ $RC = 2 ] && grep -q 'not the approved diagnosis template' $C/u3.log; echo $?)"
runone u4.log SELFIE=P003_rohit.jpg SEG=male02_1080.mp4 bash "$LAB/run_diag.sh" R0; check "a sharpness-test run id (R0) REFUSED (exit 2)" "$([ $RC = 2 ]; echo $?)"
runone u5.log SELFIE=P003_rohit.jpg SEG=male02_1080.mp4 RENDER_TIMEOUT=0 bash "$LAB/run_diag.sh" X0; check "RENDER_TIMEOUT=0 REFUSED" "$([ $RC = 2 ]; echo $?)"
runone u6.log SELFIE=P003_rohit.jpg SEG=male02_1080.mp4 bash "$LAB/run_diag.sh" X0
check "valid run: exit 0, one mp4 in out_diag, metrics row with 13 columns and status OK" "$([ $RC = 0 ] && [ "$(nmp4)" = 1 ] && awk -F, '{exit !(NF==13 && $12=="OK" && $11=="0")}' $LAB/logs_diag/metrics_X0_P003_rohit_male02_1080.csv; echo $?)"
runone u7.log SELFIE=P003_rohit.jpg SEG=male02_1080.mp4 bash "$LAB/run_diag.sh" X0; check "re-run SKIPs the existing output (never overwrites)" "$([ $RC = 0 ] && grep -q SKIP $C/u7.log; echo $?)"
mkcase u2; rm -f "$MODELS/xseg_1.onnx"
runone v1.log SELFIE=P003_rohit.jpg SEG=male02_1080.mp4 bash "$LAB/run_diag.sh" X1
check "X1 without xseg_1 on the Pod: REFUSED exit 3, no render started (FaceFusion never gets to download it)" "$([ $RC = 3 ] && grep -q 'required model xseg_1.onnx is not on the Pod' $C/v1.log && [ ! -s $C/fake.log ]; echo $?)"
runone v1b.log SELFIE=P003_rohit.jpg SEG=male02_1080.mp4 bash "$LAB/run_diag.sh" X0
check "X0 does not need xseg_1 and still runs (the control is independent of the occluder model)" "$([ $RC = 0 ] && [ "$(wc -l < $C/fake.log)" = 1 ]; echo $?)"
mkcase u3; echo tampered >> "$LAB/selfies/P003_rohit.jpg"; runone v2.log SELFIE=P003_rohit.jpg SEG=male02_1080.mp4 bash "$LAB/run_diag.sh" X0
check "selfie changed after upload: REFUSED exit 3, no render" "$([ $RC = 3 ] && grep -q 'does not match its recorded SHA-256' $C/v2.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase u4; rm "$LAB/diag/expected_sha256.txt"; runone v3.log SELFIE=P003_rohit.jpg SEG=male02_1080.mp4 bash "$LAB/run_diag.sh" X0
check "no input-hash record: REFUSED exit 3" "$([ $RC = 3 ]; echo $?)"
mkcase u5; sed -i 's/$/\r/' "$LAB/diag/expected_sha256.txt"; runone v4.log SELFIE=P003_rohit.jpg SEG=male02_1080.mp4 bash "$LAB/run_diag.sh" X0
check "hash record with CRLF line endings (the real-session bug): REFUSED exit 3 with a clear message, no render" "$([ $RC = 3 ] && grep -q 'CR (Windows) line endings' $C/v4.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase u6; runone v5.log SELFIE=P003_rohit.jpg SEG=male02_1080.mp4 RENDER_TIMEOUT=2 FAKE_HANG_ON=X0_ bash "$LAB/run_diag.sh" X0
check "hung render is killed at the timeout: exit 124, status TIMEOUT, output renamed to *.partial" "$([ $RC = 124 ] && grep -q ',124,TIMEOUT,' $LAB/logs_diag/metrics_X0_P003_rohit_male02_1080.csv && ls $LAB/out_diag | grep -q 'TIMEOUT.*partial' && [ ! -e $LAB/out_diag/X0_P003_rohit_male02_1080.mp4 ]; echo $?)"
mkcase u7; runone v6.log SELFIE=P003_rohit.jpg SEG=male02_1080.mp4 FAKE_FAIL_ON=X0_ bash "$LAB/run_diag.sh" X0
check "failed render: exit 1, status FAIL, no finished output" "$([ $RC = 1 ] && grep -q ',FAIL,' $LAB/logs_diag/metrics_X0_P003_rohit_male02_1080.csv && [ "$(nmp4)" = 0 ]; echo $?)"

echo; echo "################ B  diag_batch.sh: X0 X1 X2 in one session"
mkcase b1; runbatch b.log "${B[@]}"
check "DIAG_BATCH_SUCCESS runs_succeeded=3 of 3, exit 0, status file, 3 mp4" "$([ $RC = 0 ] && [ "$(last b.log)" = 'DIAG_BATCH_SUCCESS runs_succeeded=3 of 3' ] && [ "$(cat $LAB/logs_diag/batch_status.txt)" = 'DIAG_BATCH_SUCCESS runs_succeeded=3 of 3' ] && [ "$(nmp4)" = 3 ]; echo $?)"
check "FaceFusion was called exactly 3 times, in the order X0, X1, X2" "$([ "$(wc -l < $C/fake.log)" = 3 ] && [ "$(grep -o 'X[0-2]_P003' $C/fake.log | tr '\n' ' ')" = 'X0_P003 X1_P003 X2_P003 ' ]; echo $?)"
check "first run timeout 300 s, the other two 240 s" "$([ "$(grep -c 'run 1 of 3.*timeout 300s' $C/b.log)" = 1 ] && [ "$(grep -c 'run [23] of 3.*timeout 240s' $C/b.log)" = 2 ]; echo $?)"
check "models verified before the renders and none downloaded this session" "$(grep -q 'models verified: 17 files' $C/b.log && [ ! -s $LAB/logs_diag/models_downloaded_this_session.txt ]; echo $?)"
check "the checksum list names all 3 outputs" "$([ "$(grep -c mp4 $LAB/logs_diag/outputs_sha256.txt)" = 3 ]; echo $?)"
check "only X1 and X2 carry the mask flags; only X2 carries the detector score" "$([ "$(grep -c 'face-mask-types' $C/fake.log)" = 2 ] && [ "$(grep -c 'face-detector-score 0.3' $C/fake.log)" = 1 ] && [ "$(grep X0_P003 $C/fake.log | grep -c -E 'mask|detector')" = 0 ]; echo $?)"

echo; echo "################ A  arguments, identity, lock"
mkcase a1; runbatch b.log SELFIE=P003_rohit.jpg SEG=male02_1080.mp4 RUNS="X0"
check "no EXPECTED_POD_ID: ABORTED exit 4, nothing written or run" "$([ $RC = 4 ] && grep -q 'EXPECTED_POD_ID is not set' $C/b.log && [ ! -s $C/fake.log ] && nowrite; echo $?)"
mkcase a2 other; runbatch b.log "${B[@]}"; check "wrong Pod id: ABORTED exit 4, no render" "$([ $RC = 4 ] && grep -q 'Pod id is .other.' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase a3; runbatch b.log EXPECTED_POD_ID=podok SELFIE=P003_rohit.jpg SEG=male02_1080.mp4
check "RUNS not set (no default): ABORTED exit 2 with a clear reason, nothing written, nothing rendered" "$([ $RC = 2 ] && grep -q 'RUNS is not set or is empty' $C/b.log && [ ! -s $C/fake.log ] && nowrite; echo $?)"
mkcase a4; runbatch b.log "${B[@]}" RUNS=""; check "RUNS set but empty: ABORTED exit 2, nothing written" "$([ $RC = 2 ] && grep -q 'RUNS is not set or is empty' $C/b.log && [ ! -s $C/fake.log ] && nowrite; echo $?)"
mkcase a5; runbatch b.log "${B[@]}" RUNS="   "; check "RUNS only blanks: ABORTED exit 2, nothing written" "$([ $RC = 2 ] && grep -q 'RUNS is not set or is empty' $C/b.log && [ ! -s $C/fake.log ] && nowrite; echo $?)"
mkcase a6; runbatch b.log "${B[@]}" RUNS="X0 X3"; check "unknown run id: ABORTED exit 2" "$([ $RC = 2 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase a7; runbatch b.log "${B[@]}" RUNS="X0 R0"; check "a sharpness-test run id in RUNS: ABORTED exit 2" "$([ $RC = 2 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase a8; runbatch b.log "${B[@]}" RUNS="X1 X1"; check "duplicate run id: ABORTED exit 2" "$([ $RC = 2 ]; echo $?)"
mkcase a9; runbatch b.log EXPECTED_POD_ID=podok SELFIE=selfie2.jpg SEG=male02_1080.mp4 RUNS="X0"; check "stock selfie name: ABORTED exit 2, no render" "$([ $RC = 2 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase a10; runbatch b.log EXPECTED_POD_ID=podok SELFIE=P003_rohit.jpg SEG=male02_seg150-230_1080.mp4 RUNS="X0"; check "any other segment: ABORTED exit 2, no render" "$([ $RC = 2 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase a11
( env LAB="$LAB" FF="$FF" VENV="$VENV" MODELS_DIR="$MODELS" FAKE_LOG="$C/fake.log" FAKE_SLEEP=2 "${B[@]}" RUNS="X0 X1" bash "$LAB/diag_batch.sh" > "$C/A.log" 2>&1 ) & sleep 1
runbatch B.log "${B[@]}" RUNS="X0 X1"; wait
check "a second batch while one holds the lock: ABORTED exit 5, no extra render" "$([ $RC = 5 ] && grep -q 'holds the lock' $C/B.log && [ "$(wc -l < $C/fake.log)" = 2 ]; echo $?)"

echo; echo "################ I  inputs and models"
mkcase i1; rm "$LAB/selfies/P003_rohit.jpg"; runbatch b.log "${B[@]}"; check "source file missing on the Pod: ABORTED exit 3, no render" "$([ $RC = 3 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase i2; sed -i 's/$/\r/' "$LAB/diag/expected_sha256.txt"; runbatch b.log "${B[@]}"
check "hash record with CRLF (the real-session bug): ABORTED exit 3 naming the line endings, no render" "$([ $RC = 3 ] && grep -q 'CR (Windows) line endings' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase i3; grep -v 'P003_rohit' "$LAB/diag/expected_sha256.txt" > "$C/e" && cp "$C/e" "$LAB/diag/expected_sha256.txt"; runbatch b.log "${B[@]}"
check "source not in the hash record: ABORTED exit 3, no render" "$([ $RC = 3 ] && grep -q 'not in the recorded input hashes' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase i4; rm -f "$MODELS/xseg_1.onnx"; runbatch b.log "${B[@]}"; check "missing model: ABORTED exit 8, no render" "$([ $RC = 8 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase i5; echo x >> "$MODELS/gfpgan_1.4.onnx"; runbatch b.log "${B[@]}"; check "tampered model: ABORTED exit 8, no render" "$([ $RC = 8 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase i6; printf 'deadbeef' > "$MODELS/gfpgan_1.4.hash"; runbatch b.log "${B[@]}"; check "CRC mismatch: ABORTED exit 8, no render" "$([ $RC = 8 ] && grep -q 'CRC' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase i7; grep -v xseg_1 "$LAB/diag/MANIFEST.sha256" > "$C/m" && cp "$C/m" "$LAB/diag/MANIFEST.sha256"; runbatch b.log "${B[@]}"
check "manifest does not cover xseg_1 but X1 needs it: ABORTED exit 8, no render" "$([ $RC = 8 ] && grep -q 'xseg_1 needed by X1' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase i8; grep -v xseg_1 "$LAB/diag/MANIFEST.sha256" > "$C/m" && cp "$C/m" "$LAB/diag/MANIFEST.sha256"; runbatch b.log "${B[@]}" RUNS="X0"
check "the same manifest is fine for X0 alone (the control does not need the occluder)" "$([ $RC = 0 ] && [ "$(last b.log)" = 'DIAG_BATCH_SUCCESS runs_succeeded=1 of 1' ]; echo $?)"

echo; echo "################ F  failures, timeouts, clock guards"
mkcase f1; runbatch b.log "${B[@]}" FAKE_FAIL_ON=X1_
check "X1 fails: ABORTED runs_succeeded=1 of 3, exit 1, X2 never started (2 FaceFusion calls)" "$([ $RC = 1 ] && grep -q 'DIAG_BATCH_ABORTED runs_succeeded=1 of 3 reason="run X1 failed' $C/b.log && [ "$(wc -l < $C/fake.log)" = 2 ]; echo $?)"
mkcase f2; runbatch b.log "${B[@]}" FIRST_TIMEOUT=5 NEXT_TIMEOUT=2 FAKE_HANG_ON=X1_
check "X1 hangs: killed at the timeout, ABORTED runs_succeeded=1 of 3, X2 not started" "$([ $RC = 1 ] && grep -q 'run X1 timed out' $C/b.log && [ "$(wc -l < $C/fake.log)" = 2 ]; echo $?)"
mkcase f3; runbatch b.log "${B[@]}" FAKE_DL_ON=X2_
check "FaceFusion downloads a model by itself: detected afterwards, batch ABORTED (not SUCCESS)" "$([ $RC = 1 ] && grep -q 'downloaded model files by itself' $C/b.log && ! grep -q 'DIAG_BATCH_SUCCESS' $C/b.log; echo $?)"
mkcase f4; runbatch b.log "${B[@]}" FAKE_UPTIME=900; check "clock 900 s (past T+14): no run started, ABORTED time guard" "$([ $RC = 1 ] && grep -q 'time guard' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase f5; runbatch b.log "${B[@]}" FAKE_UPTIME=1080; check "clock 1080 s: hard stop, no run started" "$([ $RC = 1 ] && grep -q 'hard stop' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase f6; runbatch b.log "${B[@]}" FAKE_UPTIME=830; check "clock 830 s (before T+14): the first run still starts" "$([ "$(wc -l < $C/fake.log)" -ge 1 ]; echo $?)"
mkcase f7; runbatch b.log "${B[@]}" RUNS="X0" FAKE_UPTIME=830; check "clock 830 s: the first-run timeout (300 s) is capped to the 250 s left before the hard stop" "$([ $RC = 0 ] && grep -q 'run 1 of 1.*timeout 250s' $C/b.log; echo $?)"
mkcase f8; runbatch b.log "${B[@]}" RUNS="X0" FAKE_UPTIME=1065 NO_NEW_RUN_AFTER_S=1070; check "only 15 s left before the hard stop: no run is started" "$([ $RC = 1 ] && grep -q 'only 15s left' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase f9; runbatch b.log "${B[@]}" DEPLOY_EPOCH=$(( $(date +%s) - 900 )); check "DEPLOY_EPOCH is honoured (Deploy 900 s ago: no new run)" "$([ $RC = 1 ] && grep -q 'time guard' $C/b.log; echo $?)"

echo; echo "=== TOTAL: $PASS passed, $FAILN failed"
[ "$FAILN" = 0 ]
