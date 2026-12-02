#!/usr/bin/env bash
# CPU-only fake-environment tests for run_sharp.sh, sharp_batch.sh and fetch_models_sharp.sh (docs/SHARPNESS_TEST_PLAN.md).
# Run from Windows:  wsl -d Ubuntu bash /mnt/c/Users/DREAMWORLD/Downloads/myprojects/mytrend_AI/scripts/tests/test_sharp_pod.sh
# Uses real flock, real GNU timeout and real process groups under WSL. NO Pod, NO ssh/scp, NO GPU, NO network, NO FaceFusion, NO real selfie:
# a fake `python` (fake FaceFusion), a fake `nvidia-smi`, a fake `curl`, dummy model files and dummy videos made of a few bytes.
REPO=${REPO:-/mnt/c/Users/DREAMWORLD/Downloads/myprojects/mytrend_AI}; S=$REPO/scripts/pod_experiments
ROOT=/tmp/sharptest; rm -rf "$ROOT"; mkdir -p "$ROOT"; export PATH=/usr/bin:/bin:$PATH
PASS=0; FAILN=0
check() { if [ "$2" = "0" ]; then echo "  PASS: $1"; PASS=$((PASS + 1)); else echo "  FAIL: $1"; FAILN=$((FAILN + 1)); fi; }
has()   { grep -q -- "$2" "$1"; echo $?; }
lacks() { grep -q -- "$2" "$1"; [ $? -ne 0 ]; echo $?; }
MODELNAMES="2dfan4 arcface_w600k_r50 bisenet_resnet_34 fairface fan_68_5 gfpgan_1.4 hyperswap_1a_256 kim_vocal_2 nsfw_1 nsfw_2 nsfw_3 xseg_1 yoloface_8n codeformer gpen_bfr_512 gpen_bfr_1024 restoreformer_plus_plus"

mkcase() {   # mkcase <name> [pod id the identity stub reports]
  C=$ROOT/$1; LAB=$C/lab; FF=$C/ff; VENV=$C/venv; MODELS=$FF/.assets/models; SRC=$C/release
  mkdir -p "$LAB/templates" "$LAB/selfies" "$LAB/sharp" "$MODELS" "$VENV/bin" "$SRC"
  cp "$S"/run_sharp.sh "$S"/sharp_batch.sh "$S"/model_manifest.sh "$LAB/"; touch "$FF/facefusion.py"
  for n in $MODELNAMES; do echo "model $n" > "$MODELS/$n.onnx"; printf 'c%07x' ${#n} > "$MODELS/$n.hash"; cp "$MODELS/$n.onnx" "$MODELS/$n.hash" "$SRC/"; done
  ( cd "$MODELS" && for n in $MODELNAMES; do echo "$(sha256sum $n.onnx | cut -d' ' -f1)  $n.onnx"; done > "$LAB/sharp/MANIFEST.sha256"; for n in $MODELNAMES; do echo "$(cat $n.hash)  $n.onnx"; done > "$LAB/sharp/MANIFEST.crc" )
  echo selfie > "$LAB/selfies/P001_front.jpg"; echo "selfie two" > "$LAB/selfies/P002_virat.jpg"; echo "selfie three" > "$LAB/selfies/P003_rohit.jpg"
  for t in male02_seg150-230_1080 female02_seg030-095_1080 male02_seg150-230_1080_small; do echo "seg $t" > "$LAB/templates/$t.mp4"; done
  ( cd "$LAB" && { for sf in P001_front P002_virat P003_rohit; do sha256sum selfies/$sf.jpg | awk -v n=$sf.jpg '{print $1"  "n}'; done; for t in male02_seg150-230_1080 female02_seg030-095_1080 male02_seg150-230_1080_small; do sha256sum templates/$t.mp4 | awk -v n=$t.mp4 '{print $1"  "n}'; done; } > sharp/expected_sha256.txt )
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
  env LAB="$LAB" FF="$FF" VENV="$VENV" MODELS_DIR="$MODELS" FAKE_LOG="$C/fake.log" "$@" bash "$LAB/sharp_batch.sh" > "$C/$log" 2>&1; RC=$?; }
runone() { local log=$1; shift
  env LAB="$LAB" FF="$FF" VENV="$VENV" MODELS_DIR="$MODELS" FAKE_LOG="$C/fake.log" "$@" > "$C/$log" 2>&1; RC=$?; }
B=(EXPECTED_POD_ID=podok SELFIE=P001_front.jpg SEG=male02_seg150-230_1080.mp4 RUNS="R0 R1 R2 R3 R4 R5 R6 R7")   # RUNS has no default any more: the full 8-run matrix is named explicitly here; tests that need other runs append RUNS= (the last assignment wins)
nmp4() { ls "$LAB/out_sharp" 2>/dev/null | grep -c '\.mp4$'; }
last() { tail -1 "$C/$1" | cut -c1-190; }

echo "################ D  DRY_RUN: the exact commands, one setting changed at a time"
mkcase d; exp=""
for r in R0 R1 R2 R3 R4 R5 R6 R7 O1; do
  env LAB="$LAB" FF="$FF" SELFIE=P001_front.jpg SEG=male02_seg150-230_1080.mp4 DRY_RUN=1 bash "$LAB/run_sharp.sh" $r > "$C/d_$r.txt" 2>/dev/null; done
env LAB="$LAB" FF="$FF" SELFIE=P001_front.jpg SEG=male02_seg150-230_1080_small.mp4 DRY_RUN=1 bash "$LAB/run_sharp.sh" O2 > "$C/d_O2.txt" 2>/dev/null
norm() { sed -e 's/ -o [^ ]*//' -e 's/^cd [^ ]* && //' "$1"; }
base_cmd="python facefusion.py headless-run -s $LAB/selfies/P001_front.jpg -t $LAB/templates/male02_seg150-230_1080.mp4 --processors face_swapper face_enhancer --face-swapper-model hyperswap_1a_256 --face-enhancer-model gfpgan_1.4 --face-enhancer-blend 80 --face-selector-mode one --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90"
check "R0 equals Config B exactly (no pixel-boost flag)" "$([ "$(norm $C/d_R0.txt)" = "$base_cmd" ]; echo $?)"
for pair in "R1|--face-enhancer-blend 80|--face-enhancer-blend 100" "R2|--face-enhancer-model gfpgan_1.4|--face-enhancer-model codeformer" "R3|--face-enhancer-model gfpgan_1.4|--face-enhancer-model gpen_bfr_512" \
            "R4|--face-enhancer-model gfpgan_1.4|--face-enhancer-model gpen_bfr_1024" "R5|--face-enhancer-model gfpgan_1.4|--face-enhancer-model restoreformer_plus_plus"; do
  IFS='|' read -r r from to <<< "$pair"; want="${base_cmd/"$from"/$to}"
  check "$r = R0 with exactly one change ($to)" "$([ "$(norm $C/d_$r.txt)" = "$want" ]; echo $?)"; done
for pair in "R6|512x512" "R7|768x768" "O1|1024x1024"; do IFS='|' read -r r pb <<< "$pair"
  check "$r = R0 plus --face-swapper-pixel-boost $pb only" "$([ "$(norm $C/d_$r.txt)" = "$base_cmd --face-swapper-pixel-boost $pb" ]; echo $?)"; done
check "O2 = R0 settings on the _small segment only" "$([ "$(norm $C/d_O2.txt)" = "${base_cmd/male02_seg150-230_1080.mp4/male02_seg150-230_1080_small.mp4}" ]; echo $?)"

echo; echo "################ U  run_sharp.sh refusals and guards"
mkcase u
runone u1.log SELFIE=selfie2.jpg SEG=male02_seg150-230_1080.mp4 bash "$LAB/run_sharp.sh" R0; check "stock selfie name selfie2.jpg REFUSED (exit 2)" "$([ $RC = 2 ] && grep -q 'not a consenting participant' $C/u1.log; echo $?)"
runone u2.log SELFIE=img_rohit.jpg SEG=male02_seg150-230_1080.mp4 bash "$LAB/run_sharp.sh" R0; check "celebrity-style file name REFUSED (exit 2)" "$([ $RC = 2 ]; echo $?)"
runone u3.log SELFIE=P001_front.jpg SEG=deseart_car_sample.mp4 bash "$LAB/run_sharp.sh" R0; check "unapproved segment (the extra1 car sample) REFUSED" "$([ $RC = 2 ] && grep -q 'not an approved' $C/u3.log; echo $?)"
runone u4.log SELFIE=P001_front.jpg SEG=male02_seg150-230_1080.mp4 bash "$LAB/run_sharp.sh" R9; check "unknown run id REFUSED" "$([ $RC = 2 ]; echo $?)"
runone u5.log SELFIE=P001_front.jpg SEG=male02_seg150-230_1080.mp4 bash "$LAB/run_sharp.sh" O2; check "O2 on a non-small segment REFUSED" "$([ $RC = 2 ]; echo $?)"
runone u6.log SELFIE=P001_front.jpg SEG=male02_seg150-230_1080_small.mp4 bash "$LAB/run_sharp.sh" R0; check "R0 on a _small segment REFUSED" "$([ $RC = 2 ]; echo $?)"
runone u7.log SELFIE=P001_front.jpg SEG=male02_seg150-230_1080.mp4 RENDER_TIMEOUT=0 bash "$LAB/run_sharp.sh" R0; check "RENDER_TIMEOUT=0 REFUSED" "$([ $RC = 2 ]; echo $?)"
runone u8.log SELFIE=P001_front.jpg SEG=male02_seg150-230_1080.mp4 bash "$LAB/run_sharp.sh" R0
check "valid run succeeds: exit 0, one mp4, metrics row with 13 columns and status OK" "$([ $RC = 0 ] && [ "$(nmp4)" = 1 ] && awk -F, '{exit !(NF==13 && $12=="OK" && $11=="0")}' $LAB/logs_sharp/metrics_R0_P001_front_male02_seg150-230_1080.csv; echo $?)"
runone u9.log SELFIE=P001_front.jpg SEG=male02_seg150-230_1080.mp4 bash "$LAB/run_sharp.sh" R0; check "re-run SKIPs the existing output (never overwrites)" "$([ $RC = 0 ] && grep -q SKIP $C/u9.log; echo $?)"
mkcase u2; rm -f "$MODELS/gpen_bfr_512.onnx"; runone v1.log SELFIE=P001_front.jpg SEG=male02_seg150-230_1080.mp4 bash "$LAB/run_sharp.sh" R3
check "missing enhancer model: REFUSED exit 3, no render started (FaceFusion never gets to download it)" "$([ $RC = 3 ] && grep -q 'required model gpen_bfr_512.onnx is not on the Pod' $C/v1.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase u3; echo tampered >> "$LAB/selfies/P001_front.jpg"; runone v2.log SELFIE=P001_front.jpg SEG=male02_seg150-230_1080.mp4 bash "$LAB/run_sharp.sh" R0
check "selfie changed after upload: REFUSED exit 3, no render" "$([ $RC = 3 ] && grep -q 'does not match its recorded SHA-256' $C/v2.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase u4; rm "$LAB/sharp/expected_sha256.txt"; runone v3.log SELFIE=P001_front.jpg SEG=male02_seg150-230_1080.mp4 bash "$LAB/run_sharp.sh" R0
check "no input-hash record: REFUSED exit 3" "$([ $RC = 3 ]; echo $?)"
mkcase u5; runone v4.log SELFIE=P001_front.jpg SEG=male02_seg150-230_1080.mp4 RENDER_TIMEOUT=2 FAKE_HANG_ON=R0_ bash "$LAB/run_sharp.sh" R0
check "hung render is killed at the timeout: exit 124, status TIMEOUT, output renamed to *.partial" "$([ $RC = 124 ] && grep -q ',124,TIMEOUT,' $LAB/logs_sharp/metrics_R0_P001_front_male02_seg150-230_1080.csv && ls $LAB/out_sharp | grep -q 'TIMEOUT.*partial' && [ ! -e $LAB/out_sharp/R0_P001_front_male02_seg150-230_1080.mp4 ]; echo $?)"
mkcase u6; runone v5.log SELFIE=P001_front.jpg SEG=male02_seg150-230_1080.mp4 FAKE_FAIL_ON=R0_ bash "$LAB/run_sharp.sh" R0
check "failed render: exit 1, status FAIL, no finished output" "$([ $RC = 1 ] && grep -q ',FAIL,' $LAB/logs_sharp/metrics_R0_P001_front_male02_seg150-230_1080.csv && [ "$(nmp4)" = 0 ]; echo $?)"

echo; echo "################ B1  full batch, default timeouts"
mkcase b1; runbatch b.log "${B[@]}"
check "SHARP_BATCH_SUCCESS runs_succeeded=8 of 8, exit 0, status file, 8 mp4" "$([ $RC = 0 ] && [ "$(last b.log)" = 'SHARP_BATCH_SUCCESS runs_succeeded=8 of 8' ] && [ "$(cat $LAB/logs_sharp/batch_status.txt)" = 'SHARP_BATCH_SUCCESS runs_succeeded=8 of 8' ] && [ "$(nmp4)" = 8 ]; echo $?)"
check "first run timeout 420 s, runs 2-8 timeout 240 s" "$([ "$(grep -c 'run 1 of 8.*timeout 420s' $C/b.log)" = 1 ] && [ "$(grep -c 'run [2-8] of 8.*timeout 240s' $C/b.log)" = 7 ]; echo $?)"
check "FaceFusion was called exactly 8 times, in the plan's order" "$([ "$(wc -l < $C/fake.log)" = 8 ] && [ "$(grep -o 'R[0-7]_P001' $C/fake.log | tr '\n' ' ')" = 'R0_P001 R1_P001 R2_P001 R3_P001 R4_P001 R5_P001 R6_P001 R7_P001 ' ]; echo $?)"
check "models verified before the renders and none downloaded this session" "$(grep -q 'models verified: 17 files' $C/b.log && [ ! -s $LAB/logs_sharp/models_downloaded_this_session.txt ]; echo $?)"
check "outputs checksum list has 8 files" "$([ "$(grep -c mp4 $LAB/logs_sharp/outputs_sha256.txt)" = 8 ]; echo $?)"

echo; echo "################ B2  identity, arguments, lock"
mkcase b2; runbatch b.log SELFIE=P001_front.jpg SEG=male02_seg150-230_1080.mp4
check "no EXPECTED_POD_ID: ABORTED exit 4, nothing written or run" "$([ $RC = 4 ] && grep -q 'EXPECTED_POD_ID is not set' $C/b.log && [ ! -s $C/fake.log ] && [ ! -d $LAB/logs_sharp ]; echo $?)"
mkcase b2b other; runbatch b.log "${B[@]}"; check "wrong Pod id: ABORTED exit 4, no render" "$([ $RC = 4 ] && grep -q 'Pod id is .other.' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase b2c; runbatch b.log EXPECTED_POD_ID=podok SELFIE=selfie2.jpg SEG=male02_seg150-230_1080.mp4 RUNS="R0"; check "stock selfie name: ABORTED exit 2" "$([ $RC = 2 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase b2d; runbatch b.log "${B[@]}" RUNS="R0 R9"; check "unknown run id: ABORTED exit 2" "$([ $RC = 2 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase b2e; runbatch b.log "${B[@]}" RUNS="R0 R0"; check "duplicate run id: ABORTED exit 2" "$([ $RC = 2 ]; echo $?)"
mkcase b2f; runbatch b.log EXPECTED_POD_ID=podok SELFIE=P001_front.jpg SEG=deseart_car_sample.mp4 RUNS="R0"; check "unapproved base segment: ABORTED exit 2" "$([ $RC = 2 ]; echo $?)"
mkcase b2h; runbatch b.log EXPECTED_POD_ID=podok SELFIE=P001_front.jpg SEG=male02_seg150-230_1080.mp4
check "RUNS not set (it has no default): ABORTED exit 2 with a clear reason, nothing written, nothing rendered" "$([ $RC = 2 ] && grep -q 'RUNS is not set or is empty' $C/b.log && grep -q 'runs_succeeded=0 of 0' $C/b.log && [ ! -s $C/fake.log ] && [ ! -d $LAB/logs_sharp ]; echo $?)"
mkcase b2i; runbatch b.log "${B[@]}" RUNS=""
check "RUNS set but empty: ABORTED exit 2, nothing written, nothing rendered" "$([ $RC = 2 ] && grep -q 'RUNS is not set or is empty' $C/b.log && [ ! -s $C/fake.log ] && [ ! -d $LAB/logs_sharp ]; echo $?)"
mkcase b2j; runbatch b.log "${B[@]}" RUNS="   "
check "RUNS only blanks: ABORTED exit 2, nothing written, nothing rendered" "$([ $RC = 2 ] && grep -q 'RUNS is not set or is empty' $C/b.log && [ ! -s $C/fake.log ] && [ ! -d $LAB/logs_sharp ]; echo $?)"
mkcase b2k; runbatch b.log EXPECTED_POD_ID=podok SELFIE=P001_front.jpg SEG=male02_seg150-230_1080.mp4 RUNS="R0"
check "one explicitly named run is enough: exactly one render, SHARP_BATCH_SUCCESS runs_succeeded=1 of 1" "$([ $RC = 0 ] && [ "$(wc -l < $C/fake.log)" = 1 ] && [ "$(last b.log)" = 'SHARP_BATCH_SUCCESS runs_succeeded=1 of 1' ]; echo $?)"
mkcase b2g
( env LAB="$LAB" FF="$FF" VENV="$VENV" MODELS_DIR="$MODELS" FAKE_LOG="$C/fake.log" FAKE_SLEEP=2 "${B[@]}" RUNS="R0 R1" bash "$LAB/sharp_batch.sh" > "$C/A.log" 2>&1 ) & sleep 1
runbatch B.log "${B[@]}" RUNS="R0 R1"; wait
check "second simultaneous batch refused by the lock (exit 5) and the first still ends SUCCESS" "$([ $RC = 5 ] && grep -q 'holds the lock' $C/B.log && tail -1 $C/A.log | grep -q '^SHARP_BATCH_SUCCESS'; echo $?)"

echo; echo "################ B3  models must be present and verified BEFORE any render"
mkcase b3a; rm -f "$MODELS/gpen_bfr_512.onnx"; runbatch b.log "${B[@]}"; check "missing model: ABORTED exit 8, no render" "$([ $RC = 8 ] && [ ! -s $C/fake.log ] && last b.log | grep -q 'SHA-256 check'; echo $?)"
mkcase b3b; echo x >> "$MODELS/codeformer.onnx"; runbatch b.log "${B[@]}"; check "tampered model: ABORTED exit 8, no render" "$([ $RC = 8 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase b3c; printf 'deadbeef' > "$MODELS/gfpgan_1.4.hash"; runbatch b.log "${B[@]}"; check "CRC mismatch: ABORTED exit 8, no render" "$([ $RC = 8 ] && last b.log | grep -q 'CRC' && [ ! -s $C/fake.log ]; echo $?)"
mkcase b3d; grep -v codeformer "$LAB/sharp/MANIFEST.sha256" > "$C/m" && cp "$C/m" "$LAB/sharp/MANIFEST.sha256"; runbatch b.log "${B[@]}" RUNS="R0 R2"; check "enhancer not covered by the verified manifest: ABORTED exit 8" "$([ $RC = 8 ] && last b.log | grep -q 'codeformer needed by R2' && [ ! -s $C/fake.log ]; echo $?)"

echo; echo "################ B4  failure, timeout, silent model download"
mkcase b4a; runbatch b.log "${B[@]}" FAKE_FAIL_ON=R3_
check "failed run R3: ABORTED runs_succeeded=3 of 8, exit 1, later runs not started, no SUCCESS" "$([ $RC = 1 ] && grep -q 'SHARP_BATCH_ABORTED runs_succeeded=3 of 8 reason="run R3 failed with exit code 1' $C/b.log && [ "$(wc -l < $C/fake.log)" = 4 ] && [ "$(grep -c SHARP_BATCH_SUCCESS $C/b.log)" = 0 ]; echo $?)"
mkcase b4b; runbatch b.log "${B[@]}" FIRST_TIMEOUT=5 NEXT_TIMEOUT=2 FAKE_HANG_ON=R2_
check "hung run R2 killed at 2 s: ABORTED reason names the timeout, partial renamed, no sleep left, lock free" "$([ $RC = 1 ] && grep -q 'run R2 timed out after 2s' $C/b.log && ls $LAB/out_sharp | grep -q 'TIMEOUT.*partial' && ! pgrep -f 'sleep 600' >/dev/null && flock -n $LAB/.sharp_batch.lock true; echo $?)"
mkcase b4c; runbatch b.log "${B[@]}" FAKE_DL_ON=R4_
check "FaceFusion fetching a model by itself is detected: ABORTED (not SUCCESS) naming the file" "$([ $RC = 1 ] && grep -q 'downloaded model files by itself: surprise_model.onnx' $C/b.log && [ "$(grep -c SHARP_BATCH_SUCCESS $C/b.log)" = 0 ]; echo $?)"

echo; echo "################ B5  clock guards (T+14 optional, T+16 no new run, T+20 hard stop)"
mkcase b5a; runbatch b.log "${B[@]}" FAKE_UPTIME=1000; check "clock 1000 s (past T+16): no run started, ABORTED time guard" "$([ $RC = 1 ] && grep -q 'time guard' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase b5b; runbatch b.log "${B[@]}" FAKE_UPTIME=1200; check "clock 1200 s: hard stop, no run started" "$([ $RC = 1 ] && grep -q 'hard stop' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase b5c; runbatch b.log "${B[@]}" RUNS="R0 O1" FAKE_UPTIME=900; check "clock 900 s: R0 runs but optional O1 is refused (past T+14)" "$([ $RC = 1 ] && grep -q 'optional run O1 not started' $C/b.log && [ "$(wc -l < $C/fake.log)" = 1 ]; echo $?)"
mkcase b5d; runbatch b.log "${B[@]}" RUNS="R0" FAKE_UPTIME=950; check "clock 950 s: the first-run timeout (420 s) is capped to the 250 s left before the hard stop" "$([ $RC = 0 ] && grep -q 'run 1 of 1.*timeout 250s' $C/b.log; echo $?)"
mkcase b5d2; runbatch b.log "${B[@]}" RUNS="R0" FAKE_UPTIME=1185 NO_NEW_RUN_AFTER_S=1190; check "only 15 s left before the hard stop: no run is started (ABORTED, no render)" "$([ $RC = 1 ] && grep -q 'only 15s left' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase b5d3; runbatch b.log "${B[@]}" RUNS="R0" FIRST_TIMEOUT=5; check "a short configured timeout is NOT mistaken for 'no time left' (R0 runs normally)" "$([ $RC = 0 ] && grep -q 'run 1 of 1.*timeout 5s' $C/b.log; echo $?)"
mkcase b5e; runbatch b.log "${B[@]}" RUNS="R0" FAKE_UPTIME=940; check "clock 940 s (before T+16): a core run still starts" "$([ $RC = 0 ]; echo $?)"
mkcase b5f; runbatch b.log "${B[@]}" RUNS="R0" DEPLOY_EPOCH=$(( $(date +%s) - 1000 )); check "DEPLOY_EPOCH is honoured (Deploy 1000 s ago: no new run)" "$([ $RC = 1 ] && grep -q 'time guard' $C/b.log; echo $?)"
mkcase b5g; runbatch b.log "${B[@]}" RUNS="R0 O2"
check "O2 runs on the _small copy and the batch ends SUCCESS" "$([ $RC = 0 ] && grep -q 'male02_seg150-230_1080_small.mp4' $C/fake.log && [ "$(last b.log)" = 'SHARP_BATCH_SUCCESS runs_succeeded=2 of 2' ]; echo $?)"
mkcase b5h; rm "$LAB/templates/male02_seg150-230_1080_small.mp4"; runbatch b.log "${B[@]}" RUNS="R0 O2"; check "O2 without its _small copy: ABORTED exit 3, nothing run" "$([ $RC = 3 ] && [ ! -s $C/fake.log ]; echo $?)"

echo; echo "################ M  three sources, run-major order (the approved real session: 3 sources x R0 R1 R6 R7)"
S3="P001_front.jpg P002_virat.jpg P003_rohit.jpg"; R4="R0 R1 R6 R7"
mkcase m1; runbatch b.log EXPECTED_POD_ID=podok SELFIES="$S3" SEG=male02_seg150-230_1080.mp4 RUNS="$R4"
check "12 renders: SHARP_BATCH_SUCCESS runs_succeeded=12 of 12, exit 0, 12 mp4" "$([ $RC = 0 ] && [ "$(last b.log)" = 'SHARP_BATCH_SUCCESS runs_succeeded=12 of 12' ] && [ "$(nmp4)" = 12 ]; echo $?)"
exp=""; for r in R0 R1 R6 R7; do for sf in P001 P002 P003; do exp="$exp${r}_${sf} "; done; done
check "RUN-MAJOR order: R0 for all three sources, then R1, then R6, then R7" "$([ "$(grep -o 'R[0-7]_P00[0-9]' $C/fake.log | tr '
' ' ')" = "$exp" ]; echo $?)"
check "FaceFusion was called exactly 12 times" "$([ "$(wc -l < $C/fake.log)" = 12 ]; echo $?)"
check "the models are verified ONCE for the whole batch (not once per source)" "$([ "$(grep -c 'models verified:' $C/b.log)" = 1 ]; echo $?)"
check "first run timeout 420 s, the other 11 runs 240 s" "$([ "$(grep -c 'run 1 of 12.*timeout 420s' $C/b.log)" = 1 ] && [ "$(grep -c 'run [0-9]* of 12.*timeout 240s' $C/b.log)" = 11 ]; echo $?)"
check "each source has its own output names (no overwrite between sources)" "$([ "$(ls $LAB/out_sharp | grep -c '^R0_P00[123]_')" = 3 ] && [ "$(ls $LAB/out_sharp/*.mp4 | sort -u | wc -l)" = 12 ]; echo $?)"
check "the checksum list names all 12 outputs" "$([ "$(grep -c mp4 $LAB/logs_sharp/outputs_sha256.txt)" = 12 ]; echo $?)"
mkcase m2; runbatch b.log EXPECTED_POD_ID=podok SELFIES="$S3" SEG=male02_seg150-230_1080.mp4 RUNS="$R4" FAKE_FAIL_ON=R1_P002
check "R1 fails for the 2nd source: ABORTED runs_succeeded=4 of 12 (R0 x3 + R1 first source), reason names the run and the source" "$([ $RC = 1 ] && grep -q 'SHARP_BATCH_ABORTED runs_succeeded=4 of 12 reason="run R1 failed with exit code 1 (P002_virat.jpg)' $C/b.log; echo $?)"
check "the remaining runs were not started (5 calls only) and the already finished sources keep equal progress" "$([ "$(wc -l < $C/fake.log)" = 5 ] && [ "$(grep -c 'R0_P00' $C/fake.log)" = 3 ]; echo $?)"
mkcase m3; runbatch b.log EXPECTED_POD_ID=podok SELFIES="P001_front.jpg P004_nobody.jpg" SEG=male02_seg150-230_1080.mp4 RUNS="R0"
check "a source with no recorded hash: ABORTED exit 3 before any render" "$([ $RC = 3 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase m4; runbatch b.log EXPECTED_POD_ID=podok SELFIES="P001_front.jpg selfie2.jpg" SEG=male02_seg150-230_1080.mp4 RUNS="R0"
check "a non-participant file name in the list: ABORTED exit 2 before any render" "$([ $RC = 2 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase m5; runbatch b.log EXPECTED_POD_ID=podok SELFIES="P001_front.jpg P001_front.jpg" SEG=male02_seg150-230_1080.mp4 RUNS="R0"
check "the same source listed twice: ABORTED exit 2" "$([ $RC = 2 ] && grep -q 'listed twice' $C/b.log; echo $?)"
mkcase m6; rm "$LAB/selfies/P003_rohit.jpg"; runbatch b.log EXPECTED_POD_ID=podok SELFIES="$S3" SEG=male02_seg150-230_1080.mp4 RUNS="R0"
check "a source file missing on the Pod: ABORTED exit 3 before any render" "$([ $RC = 3 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase m7; echo tampered >> "$LAB/selfies/P003_rohit.jpg"; runbatch b.log EXPECTED_POD_ID=podok SELFIES="$S3" SEG=male02_seg150-230_1080.mp4 RUNS="R0 R1"
check "a source changed after upload: its first run is refused (hash), batch ABORTED with 2 of 6 done, nothing rendered for it" "$([ $RC = 1 ] && grep -q 'runs_succeeded=2 of 6 reason="run R0 failed with exit code 3 (P003_rohit.jpg)' $C/b.log && [ "$(wc -l < $C/fake.log)" = 2 ]; echo $?)"
mkcase m8; runbatch b.log EXPECTED_POD_ID=podok SELFIES="$S3" SEG=male02_seg150-230_1080.mp4 RUNS="R0 R1 R2 R3"
check "R2 and R3 are not added by the batch itself: only the runs named in RUNS execute (this call named four)" "$([ $RC = 0 ] && [ "$(wc -l < $C/fake.log)" = 12 ]; echo $?)"
mkcase m9; runbatch b.log EXPECTED_POD_ID=podok SELFIES="$S3" SEG=male02_seg150-230_1080.mp4 RUNS="R0 R1 R6 R7" FAKE_UPTIME=1000
check "the clock guards still apply with three sources (clock 1000 s: no run starts)" "$([ $RC = 1 ] && grep -q 'time guard' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase m10; runbatch b.log EXPECTED_POD_ID=podok SELFIES="$S3" SEG=male02_seg150-230_1080.mp4
check "three sources and RUNS left out: ABORTED exit 2 before anything is written, so a 24-render default can never start" "$([ $RC = 2 ] && grep -q 'RUNS is not set or is empty' $C/b.log && [ ! -s $C/fake.log ] && [ ! -d $LAB/logs_sharp ]; echo $?)"

echo; echo "################ F  fetch_models_sharp.sh (fake curl: no network)"
mkfetch() { C=$ROOT/$1; mkdir -p "$C/bin" "$C/dest" "$C/rel" "$C/p"; : > "$C/curl.log"
  for n in codeformer gpen_bfr_512; do echo "payload $n" > "$C/rel/$n.onnx"; printf 'ab%06x' ${#n} > "$C/rel/$n.hash"; done
  ( cd "$C/rel" && for n in codeformer gpen_bfr_512; do echo "$(sha256sum $n.onnx | cut -d' ' -f1)  $n.onnx"; done > "$C/p/M.sha256"; for n in codeformer gpen_bfr_512; do echo "$(cat $n.hash)  $n.onnx"; done > "$C/p/M.crc" )
  cat > "$C/bin/curl" <<'CEOF'
#!/usr/bin/env bash
# fake curl: logs the URL, copies the file named in the URL from $REL (optionally corrupted); never touches the network
url=""; out=""; while [ $# -gt 0 ]; do case "$1" in -o) out=$2; shift ;; http*) url=$1 ;; esac; shift; done
echo "$url" >> "$CURL_LOG"; f=$(basename "$url")
[ -f "$REL/$f" ] || exit 22
cp "$REL/$f" "$out"; [ -n "$CORRUPT" ] && [[ "$f" == $CORRUPT* ]] && echo corrupted >> "$out"; exit 0
CEOF
  chmod +x "$C/bin/curl"; }
runfetch() { local script=$1 man=$2; shift 2; env PATH="$C/bin:$PATH" CURL_LOG="$C/curl.log" REL="$C/rel" MODELS_DIR="$C/dest" "$@" bash "$script" "$C/p/$man.sha256" "$C/p/$man.crc" > "$C/f.log" 2>&1; RC=$?; }
mkfetch f1; runfetch "$S/fetch_models_sharp.sh" M
check "the 4 new enhancer names are accepted: verified and placed (exit 0)" "$([ $RC = 0 ] && grep -q 'FETCH_MODELS_OK 2 files' $C/f.log && [ -f $C/dest/codeformer.onnx ] && [ -f $C/dest/gpen_bfr_512.hash ]; echo $?)"
check "URLs requested use release models-3.0.0 and the public GitHub assets host" "$(grep -q 'github.com/facefusion/facefusion-assets/releases/download/models-3.0.0/codeformer.onnx' $C/curl.log; echo $?)"
mkfetch f2; runfetch "$S/fetch_models_sharp.sh" M CORRUPT=gpen_bfr_512.onnx
check "a corrupted download is rejected: exit 5, kept as .BAD, never placed" "$([ $RC = 5 ] && grep -q 'HASH MISMATCH' $C/f.log && [ -f $C/dest/gpen_bfr_512.onnx.BAD ] && [ ! -f $C/dest/gpen_bfr_512.onnx ]; echo $?)"
mkfetch f3; echo "x" > "$C/rel/evil_model.onnx"; echo "11111111" > "$C/rel/evil_model.hash"; ( cd "$C/rel" && echo "$(sha256sum evil_model.onnx | cut -d' ' -f1)  evil_model.onnx" > "$C/p/E.sha256"; echo "11111111  evil_model.onnx" > "$C/p/E.crc" )
runfetch "$S/fetch_models_sharp.sh" E; check "an unknown model name is REFUSED (exit 3) before any download" "$([ $RC = 3 ] && grep -q 'not a known FaceFusion model' $C/f.log && [ ! -s $C/curl.log ]; echo $?)"
mkfetch f4; runfetch "$REPO/infra/docker/fetch_models.sh" M; check "the image's own copy refuses these names (exit 3): why the sharpness copy is needed" "$([ $RC = 3 ]; echo $?)"
mkfetch f5; runfetch "$S/fetch_models_sharp.sh" M; runfetch "$S/fetch_models_sharp.sh" M
check "a second run finds both verified files and downloads nothing" "$([ $RC = 0 ] && grep -c 'already present' $C/f.log | grep -q 2 && [ "$(wc -l < $C/curl.log)" = 4 ]; echo $?)"

echo; echo "################ H  hygiene"
check "none of the new Pod scripts names the historical extra1 assets" "$([ "$(grep -l -E 'img_rohit|img_Virat|PRIVATE_TEST_ONLY|deseart' $S/run_sharp.sh $S/sharp_batch.sh $S/fetch_models_sharp.sh | grep -vc zzz)" = 0 ] && ! grep -q -E 'img_rohit|img_Virat|PRIVATE_TEST_ONLY' $S/run_sharp.sh $S/sharp_batch.sh $S/fetch_models_sharp.sh; echo $?)"
check "the Pod scripts contain no network call of their own except the fetch copy's curl" "$(! grep -n -E '\b(wget|scp|rsync|ssh)\b' $S/run_sharp.sh $S/sharp_batch.sh | grep -v '^.*:#' | grep -q .; echo $?)"
echo; echo "=== TOTAL: $PASS passed, $FAILN failed"; rm -rf "$ROOT"
