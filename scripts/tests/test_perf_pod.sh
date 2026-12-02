#!/usr/bin/env bash
# CPU-only fake-environment tests for run_perf.sh, perf_batch.sh and perf_verify.sh (docs/GPU_BENCHMARK_PLAN.md).
# Run from Windows:  wsl -d Ubuntu bash /mnt/c/Users/DREAMWORLD/Downloads/myprojects/mytrend_AI/scripts/tests/test_perf_pod.sh
# Real flock, real GNU timeout, real process groups under WSL. NO Pod, NO ssh/scp, NO GPU, NO network, NO FaceFusion, NO real image: a fake `python` (fake FaceFusion),
# a fake `nvidia-smi`, a fake checker, a fake ffmpeg, dummy model files and dummy videos made of a few bytes.
REPO=${REPO:-/mnt/c/Users/DREAMWORLD/Downloads/myprojects/mytrend_AI}; S=$REPO/scripts/pod_experiments
ROOT=/tmp/perftest; rm -rf "$ROOT"; mkdir -p "$ROOT"; export PATH=/usr/bin:/bin:$PATH
PASS=0; FAILN=0
check() { if [ "$2" = "0" ]; then echo "  PASS: $1"; PASS=$((PASS + 1)); else echo "  FAIL: $1"; FAILN=$((FAILN + 1)); fi; }
MODELNAMES="2dfan4 arcface_w600k_r50 bisenet_resnet_34 fairface fan_68_5 gfpgan_1.4 hyperswap_1a_256 kim_vocal_2 nsfw_1 nsfw_2 nsfw_3 xseg_1 yoloface_8n"

mkcase() {   # mkcase <name> [pod id the identity stub reports]
  C=$ROOT/$1; LAB=$C/lab; FF=$C/ff; VENV=$C/venv; MODELS=$FF/.assets/models
  mkdir -p "$LAB/templates" "$LAB/selfies" "$LAB/perf" "$MODELS" "$VENV/bin"
  cp "$S"/run_perf.sh "$S"/perf_batch.sh "$S"/perf_verify.sh "$S"/model_manifest.sh "$LAB/"; touch "$FF/facefusion.py"
  for n in $MODELNAMES; do echo "model $n" > "$MODELS/$n.onnx"; printf 'c%07x' ${#n} > "$MODELS/$n.hash"; done
  ( cd "$MODELS" && for n in $MODELNAMES; do echo "$(sha256sum $n.onnx | cut -d' ' -f1)  $n.onnx"; done > "$LAB/perf/MANIFEST.sha256"; for n in $MODELNAMES; do echo "$(cat $n.hash)  $n.onnx"; done > "$LAB/perf/MANIFEST.crc" )
  echo "image three" > "$LAB/selfies/P003_rohit.jpg"
  for t in male02_1080 male02_720; do echo "template $t" > "$LAB/templates/$t.mp4"; done
  ( cd "$LAB" && { sha256sum selfies/P003_rohit.jpg | awk '{print $1"  P003_rohit.jpg"}'; for t in male02_1080 male02_720; do sha256sum templates/$t.mp4 | awk -v t=$t '{print $1"  "t".mp4"}'; done; } > perf/expected_sha256.txt )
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
  printf '#!/usr/bin/env bash\nwhile true; do echo "%s, 55"; sleep 0.5; done\n' '9000' > "$VENV/bin/nvidia-smi"
  chmod +x "$VENV/bin/python" "$VENV/bin/nvidia-smi" "$LAB"/*.sh; : > "$C/fake.log"
}
runbatch() { local log=$1; shift
  env LAB="$LAB" FF="$FF" VENV="$VENV" MODELS_DIR="$MODELS" FAKE_LOG="$C/fake.log" "$@" bash "$LAB/perf_batch.sh" > "$C/$log" 2>&1; RC=$?; }
runone() { local log=$1; shift
  env LAB="$LAB" FF="$FF" VENV="$VENV" MODELS_DIR="$MODELS" FAKE_LOG="$C/fake.log" "$@" > "$C/$log" 2>&1; RC=$?; }
B=(EXPECTED_POD_ID=podok SELFIE=P003_rohit.jpg RATE=0.59 RUNS="W A1 B1 C1")
nmp4() { ls "$LAB/out_perf" 2>/dev/null | grep -c '\.mp4$'; }
last() { tail -1 "$C/$1" | cut -c1-200; }
nowrite() { [ ! -d "$LAB/logs_perf" ] && [ ! -d "$LAB/out_perf" ]; }

echo "################ D  DRY_RUN: the commands (B1 must equal the PRODUCTION worker command)"
mkcase d
for r in W A1 A2 B1 B2 C1 C2 D1 E1 O1 O2; do env LAB="$LAB" FF="$FF" SELFIE=P003_rohit.jpg DRY_RUN=1 bash "$LAB/run_perf.sh" $r > "$C/d_$r.txt" 2>/dev/null; done
norm() { sed -e 's/ -o [^ ]*//' -e 's/^cd [^ ]* && //' "$1"; }
WORKER_B="python facefusion.py headless-run -s $LAB/selfies/P003_rohit.jpg -t $LAB/templates/male02_1080.mp4 --processors face_swapper --face-swapper-model hyperswap_1a_256 --face-swapper-pixel-boost 512x512 --face-selector-mode one --face-selector-order large-small --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90 --face-mask-types box"
check "B1 equals the production worker command (worker/runner.py, Pixel Boost 512, box mask, default threads), apart from paths" "$([ "$(norm $C/d_B1.txt)" = "$WORKER_B" ]; echo $?)"
check "W and B2 are the same command as B1" "$([ "$(norm $C/d_W.txt)" = "$WORKER_B" ] && [ "$(norm $C/d_B2.txt)" = "$WORKER_B" ]; echo $?)"
check "A1/A2 = B1 without the Pixel Boost flag and nothing else (the worker command before Pixel Boost)" "$([ "$(norm $C/d_A1.txt)" = "${WORKER_B/ --face-swapper-pixel-boost 512x512/}" ] && [ "$(norm $C/d_A2.txt)" = "${WORKER_B/ --face-swapper-pixel-boost 512x512/}" ]; echo $?)"
check "C1/C2 = B1 plus --execution-thread-count 16 and nothing else" "$([ "$(norm $C/d_C1.txt)" = "$WORKER_B --execution-thread-count 16" ] && [ "$(norm $C/d_C2.txt)" = "$WORKER_B --execution-thread-count 16" ]; echo $?)"
check "D1 / E1 use the 720p template, E1 adds the 16 threads" "$([ "$(norm $C/d_D1.txt)" = "${WORKER_B/male02_1080/male02_720}" ] && [ "$(norm $C/d_E1.txt)" = "${WORKER_B/male02_1080/male02_720} --execution-thread-count 16" ]; echo $?)"
check "O1/O2 add the occlusion mask exactly as the worker does" "$([ "$(norm $C/d_O1.txt)" = "${WORKER_B/--face-mask-types box/--face-mask-types box occlusion --face-occluder-model xseg_1}" ] && [ "$(norm $C/d_O2.txt)" = "${WORKER_B/--face-mask-types box/--face-mask-types box occlusion --face-occluder-model xseg_1} --execution-thread-count 16" ]; echo $?)"
check "no run carries an enhancer, a swapper weight or any other tuning flag" "$([ "$(cat $C/d_*.txt | grep -c -e 'face_enhancer' -e 'swapper-weight' -e 'frame-enhancer' -e 'expression')" = 0 ]; echo $?)"
check "exactly one Pixel Boost flag in every run except A1/A2 (none)" "$([ "$(for r in W B1 B2 C1 C2 D1 E1 O1 O2; do grep -o 'pixel-boost' $C/d_$r.txt | wc -l; done | sort -u | tr -d '\n')" = 1 ] && [ "$(cat $C/d_A1.txt $C/d_A2.txt | grep -c pixel-boost)" = 0 ]; echo $?)"

echo; echo "################ U  run_perf.sh refusals and guards"
mkcase u
runone u1.log SELFIE=selfie2.jpg bash "$LAB/run_perf.sh" B1; check "stock selfie name REFUSED (exit 2)" "$([ $RC = 2 ] && [ ! -s $C/fake.log ]; echo $?)"
runone u2.log SELFIE=P003_rohit.jpg bash "$LAB/run_perf.sh" Y1; check "unknown run id REFUSED (exit 2)" "$([ $RC = 2 ]; echo $?)"
runone u3.log SELFIE=P003_rohit.jpg RENDER_TIMEOUT=0 bash "$LAB/run_perf.sh" B1; check "RENDER_TIMEOUT=0 REFUSED" "$([ $RC = 2 ]; echo $?)"
runone u6.log SELFIE=P003_rohit.jpg bash "$LAB/run_perf.sh" B1
check "valid run: exit 0, one mp4, metrics row with 18 columns, status OK, mem peak 9000, mem avg" "$([ $RC = 0 ] && [ "$(nmp4)" = 1 ] && awk -F, '{exit !(NF==18 && $17=="OK" && $16=="0" && $13=="9000" && $14!="NA" && $11=="1.50")}' $LAB/logs_perf/metrics_B1_P003_rohit_male02_1080.csv; echo $?)"
runone u7.log SELFIE=P003_rohit.jpg bash "$LAB/run_perf.sh" B1; check "re-run SKIPs the existing output (never overwrites)" "$([ $RC = 0 ] && grep -q SKIP $C/u7.log; echo $?)"
mkcase u2; rm -f "$MODELS/xseg_1.onnx"
runone v1.log SELFIE=P003_rohit.jpg bash "$LAB/run_perf.sh" O1; check "O1 needs xseg_1: REFUSED exit 3, no render" "$([ $RC = 3 ] && [ ! -s $C/fake.log ]; echo $?)"
runone v2.log SELFIE=P003_rohit.jpg bash "$LAB/run_perf.sh" B1; check "B1 does not need xseg_1 and runs" "$([ $RC = 0 ]; echo $?)"
mkcase u4; echo tampered >> "$LAB/selfies/P003_rohit.jpg"; runone v3.log SELFIE=P003_rohit.jpg bash "$LAB/run_perf.sh" B1
check "image changed after upload: REFUSED exit 3, no render" "$([ $RC = 3 ] && grep -q 'does not match its recorded SHA-256' $C/v3.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase u5; echo tampered >> "$LAB/templates/male02_720.mp4"; runone v4.log SELFIE=P003_rohit.jpg bash "$LAB/run_perf.sh" D1
check "template changed after upload: REFUSED exit 3, no render" "$([ $RC = 3 ] && grep -q 'male02_720.mp4 does not match' $C/v4.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase u6b; sed -i 's/$/\r/' "$LAB/perf/expected_sha256.txt"; runone v5.log SELFIE=P003_rohit.jpg bash "$LAB/run_perf.sh" B1
check "hash record with CRLF: REFUSED exit 3 with a clear message" "$([ $RC = 3 ] && grep -q 'CR (Windows) line endings' $C/v5.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase u7; runone v6.log SELFIE=P003_rohit.jpg RENDER_TIMEOUT=2 FAKE_HANG_ON=B1_ bash "$LAB/run_perf.sh" B1
check "hung render killed at the timeout: exit 124, status TIMEOUT, output renamed to *.partial" "$([ $RC = 124 ] && grep -q ',124,TIMEOUT,' $LAB/logs_perf/metrics_B1_P003_rohit_male02_1080.csv && ls $LAB/out_perf | grep -q 'TIMEOUT.*partial' && [ "$(nmp4)" = 0 ]; echo $?)"
mkcase u8; runone v7.log SELFIE=P003_rohit.jpg FAKE_FAIL_ON=B1_ bash "$LAB/run_perf.sh" B1
check "failed render: exit 1, status FAIL, no finished output" "$([ $RC = 1 ] && grep -q ',FAIL,' $LAB/logs_perf/metrics_B1_P003_rohit_male02_1080.csv && [ "$(nmp4)" = 0 ]; echo $?)"

echo; echo "################ B  perf_batch.sh: W A1 B1 C1 in one session"
mkcase b1; runbatch b.log "${B[@]}"
check "PERF_BATCH_SUCCESS runs_succeeded=4 of 4, exit 0, status file, 4 mp4" "$([ $RC = 0 ] && [ "$(last b.log)" = 'PERF_BATCH_SUCCESS runs_succeeded=4 of 4' ] && [ "$(cat $LAB/logs_perf/batch_status.txt)" = 'PERF_BATCH_SUCCESS runs_succeeded=4 of 4' ] && [ "$(nmp4)" = 4 ]; echo $?)"
check "FaceFusion was called 4 times in the order W, A1, B1, C1" "$([ "$(wc -l < $C/fake.log)" = 4 ] && [ "$(grep -o '/[WABC][0-9]*_P003' $C/fake.log | tr -d '/' | tr '\n' ' ')" = 'W_P003 A1_P003 B1_P003 C1_P003 ' ]; echo $?)"
check "first run timeout 300 s, the others 240 s" "$([ "$(grep -c 'run 1 of 4.*timeout 300s' $C/b.log)" = 1 ] && [ "$(grep -c 'run [234] of 4.*timeout 240s' $C/b.log)" = 3 ]; echo $?)"
check "models verified before the renders and none downloaded this session" "$(grep -q 'models verified: 13 files' $C/b.log && [ ! -s $LAB/logs_perf/models_downloaded_this_session.txt ]; echo $?)"
check "the checksum list names all 4 outputs; metrics_ALL has a header and 4 rows" "$([ "$(grep -c mp4 $LAB/logs_perf/outputs_sha256.txt)" = 4 ] && [ "$(wc -l < $LAB/logs_perf/metrics_ALL.csv)" = 5 ]; echo $?)"
check "cost lines are labelled ESTIMATE and name the rate; a cost_estimate.txt exists" "$(grep -q '\[cost\] clock' $C/b.log && grep -q 'ESTIMATE (not the bill)' $LAB/logs_perf/cost_estimate.txt && grep -q '0.59' $LAB/logs_perf/cost_estimate.txt; echo $?)"
check "hardware.txt recorded" "$([ -s $LAB/logs_perf/hardware.txt ]; echo $?)"

echo; echo "################ A  arguments, identity, lock"
mkcase a1; runbatch b.log SELFIE=P003_rohit.jpg RATE=0.59 RUNS="B1"
check "no EXPECTED_POD_ID: ABORTED exit 4, nothing written or run" "$([ $RC = 4 ] && grep -q 'EXPECTED_POD_ID is not set' $C/b.log && [ ! -s $C/fake.log ] && nowrite; echo $?)"
mkcase a2 other; runbatch b.log "${B[@]}"; check "wrong Pod id: ABORTED exit 4, no render" "$([ $RC = 4 ] && grep -q 'Pod id is .other.' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase a3; runbatch b.log EXPECTED_POD_ID=podok SELFIE=P003_rohit.jpg RATE=0.59
check "RUNS not set (no default): ABORTED exit 2, nothing written, nothing rendered" "$([ $RC = 2 ] && grep -q 'RUNS is not set or is empty' $C/b.log && [ ! -s $C/fake.log ] && nowrite; echo $?)"
mkcase a4; runbatch b.log EXPECTED_POD_ID=podok SELFIE=P003_rohit.jpg RUNS="B1"
check "RATE not set (no default): ABORTED exit 2, nothing written" "$([ $RC = 2 ] && grep -q 'RATE is not set' $C/b.log && [ ! -s $C/fake.log ] && nowrite; echo $?)"
mkcase a5; runbatch b.log "${B[@]}" RATE=abc; check "RATE not a number: ABORTED exit 2" "$([ $RC = 2 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase a6; runbatch b.log "${B[@]}" RUNS="B1 Q9"; check "unknown run id: ABORTED exit 2" "$([ $RC = 2 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase a7; runbatch b.log "${B[@]}" RUNS="B1 B1"; check "duplicate run id: ABORTED exit 2" "$([ $RC = 2 ]; echo $?)"
mkcase a8; runbatch b.log EXPECTED_POD_ID=podok SELFIE=selfie2.jpg RATE=0.59 RUNS="B1"; check "stock selfie name: ABORTED exit 2, no render" "$([ $RC = 2 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase a9
( env LAB="$LAB" FF="$FF" VENV="$VENV" MODELS_DIR="$MODELS" FAKE_LOG="$C/fake.log" FAKE_SLEEP=2 "${B[@]}" RUNS="A1 B1" bash "$LAB/perf_batch.sh" > "$C/A.log" 2>&1 ) & sleep 1
runbatch B.log "${B[@]}" RUNS="A1 B1"; wait
check "a second batch while one holds the lock: ABORTED exit 5, no extra render" "$([ $RC = 5 ] && grep -q 'holds the lock' $C/B.log && [ "$(wc -l < $C/fake.log)" = 2 ]; echo $?)"

echo; echo "################ I  inputs and models"
mkcase i1; rm "$LAB/selfies/P003_rohit.jpg"; runbatch b.log "${B[@]}"; check "image file missing on the Pod: ABORTED exit 3, no render" "$([ $RC = 3 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase i2; rm "$LAB/templates/male02_720.mp4"; runbatch b.log "${B[@]}" RUNS="B1 D1"; check "a run needs the 720p template that is missing: ABORTED exit 3 BEFORE any render" "$([ $RC = 3 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase i3; sed -i 's/$/\r/' "$LAB/perf/expected_sha256.txt"; runbatch b.log "${B[@]}"
check "hash record with CRLF: ABORTED exit 3 naming the line endings, no render" "$([ $RC = 3 ] && grep -q 'CR (Windows) line endings' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase i4; rm -f "$MODELS/xseg_1.onnx"; runbatch b.log "${B[@]}"; check "missing model (any of the 13): ABORTED exit 8, no render" "$([ $RC = 8 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase i5; echo x >> "$MODELS/hyperswap_1a_256.onnx"; runbatch b.log "${B[@]}"; check "tampered model: ABORTED exit 8, no render" "$([ $RC = 8 ] && [ ! -s $C/fake.log ]; echo $?)"
mkcase i6; printf 'deadbeef' > "$MODELS/hyperswap_1a_256.hash"; runbatch b.log "${B[@]}"; check "CRC mismatch: ABORTED exit 8, no render" "$([ $RC = 8 ] && grep -q 'CRC' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase i7; grep -v xseg_1 "$LAB/perf/MANIFEST.sha256" > "$C/m" && cp "$C/m" "$LAB/perf/MANIFEST.sha256"; runbatch b.log "${B[@]}" RUNS="B1 O1"
check "manifest does not cover xseg_1 but O1 needs it: ABORTED exit 8, no render" "$([ $RC = 8 ] && grep -q 'xseg_1 needed by O1' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"

echo; echo "################ F  failures, timeouts, clock and cost guards"
mkcase f1; runbatch b.log "${B[@]}" FAKE_FAIL_ON=A1_
check "A1 fails: ABORTED runs_succeeded=1 of 4, exit 1, B1 never started (2 FaceFusion calls)" "$([ $RC = 1 ] && grep -q 'PERF_BATCH_ABORTED runs_succeeded=1 of 4 reason="run A1 failed' $C/b.log && [ "$(wc -l < $C/fake.log)" = 2 ]; echo $?)"
mkcase f2; runbatch b.log "${B[@]}" FIRST_TIMEOUT=5 NEXT_TIMEOUT=2 FAKE_HANG_ON=A1_
check "A1 hangs: killed at the timeout, ABORTED runs_succeeded=1 of 4" "$([ $RC = 1 ] && grep -q 'run A1 timed out' $C/b.log && [ "$(wc -l < $C/fake.log)" = 2 ]; echo $?)"
mkcase f3; runbatch b.log "${B[@]}" FAKE_DL_ON=C1_
check "FaceFusion downloads a model by itself: detected afterwards, batch ABORTED (not SUCCESS)" "$([ $RC = 1 ] && grep -q 'downloaded model files by itself' $C/b.log && ! grep -q 'PERF_BATCH_SUCCESS' $C/b.log; echo $?)"
mkcase f4; runbatch b.log "${B[@]}" FAKE_UPTIME=1930; check "clock 1930 s (past T+32): no run started, ABORTED time guard" "$([ $RC = 1 ] && grep -q 'time guard' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase f5; runbatch b.log "${B[@]}" FAKE_UPTIME=2400; check "clock 2400 s: hard stop, no run started" "$([ $RC = 1 ] && grep -q 'hard stop' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase f6; runbatch b.log "${B[@]}" RUNS="B1" FAKE_UPTIME=1900; check "clock 1900 s: the first-run timeout is capped to the 500 s left (300 s stays 300 s)" "$([ $RC = 0 ] && grep -q 'run 1 of 1.*timeout 300s' $C/b.log; echo $?)"
mkcase f7; runbatch b.log "${B[@]}" RUNS="B1" FAKE_UPTIME=2300 NO_NEW_RUN_AFTER_S=2350; check "only 100 s left before the hard stop: the first-run timeout (300 s) is capped to 100 s" "$([ $RC = 0 ] && grep -q 'run 1 of 1.*timeout 100s' $C/b.log; echo $?)"
mkcase f8; runbatch b.log "${B[@]}" RUNS="B1" FAKE_UPTIME=2385 NO_NEW_RUN_AFTER_S=2399; check "only 15 s left before the hard stop: no run is started" "$([ $RC = 1 ] && grep -q 'only 15s left' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase f9; runbatch b.log "${B[@]}" FAKE_UPTIME=1200 RATE=2.50; check "COST GUARD: at 1200 s and \$2.50/h the estimate (\$0.8333) is over the \$0.40 cap: no run started" "$([ $RC = 1 ] && grep -q 'cost guard' $C/b.log && [ ! -s $C/fake.log ]; echo $?)"
mkcase f10; runbatch b.log "${B[@]}" RUNS="B1" FAKE_UPTIME=1200 RATE=0.59; check "at 1200 s and \$0.59/h the estimate (\$0.1967) is under the cap: the run starts" "$([ $RC = 0 ] && grep -q '0.1967' $C/b.log; echo $?)"
mkcase f11; runbatch b.log "${B[@]}" DEPLOY_EPOCH=$(( $(date +%s) - 2000 )); check "DEPLOY_EPOCH is honoured (Deploy 2000 s ago: no new run)" "$([ $RC = 1 ] && grep -q 'time guard' $C/b.log; echo $?)"

echo; echo "################ V  perf_verify.sh (fake checker and ffmpeg)"
mkverify() {   # mkverify <name>: a finished batch + fake checker/ffmpeg
  mkcase "$1"; runbatch b.log EXPECTED_POD_ID=podok SELFIE=P003_rohit.jpg RATE=0.59 RUNS="A1 B1 B2 C1 C2 D1 E1"; cp "$S"/perf_verify.sh "$LAB/"
  printf '#!/usr/bin/env bash\n# fake verify_swap.py runner: args after -I are the script, template, output ...\nshift; shift\necho "$*" >> "$CHECKER_LOG"; echo "label=$* status=PASS frames=300 counted=300"\n[ -n "$FAKE_SLOW" ] && [ "${*#*--fast}" = "$*" ] && sleep "$FAKE_SLOW"\nexit 0\n' > "$C/checker"
  printf '#!/usr/bin/env bash\necho "[Parsed_psnr_0] PSNR y:45.1 average:44.80 min:40.1 max:99.0" >&2\n' > "$C/ffmpeg"
  touch "$LAB/verify_swap.py"; chmod +x "$C/checker" "$C/ffmpeg"
}
runverify() { local log=$1; shift; env LAB="$LAB" PATH="$C:$PATH" CHECKER_PYTHON="$C/checker" CHECKER_LOG="$C/checker.log" "$@" bash "$LAB/perf_verify.sh" > "$C/$log" 2>&1; RC=$?; }
mkverify v1; runverify v.log EXPECTED_POD_ID=podok RATE=0.59 CHECKER_REPEATS=2 FAKE_SLOW=1
check "PERF_VERIFY_SUCCESS, one verdict row per output, exit 0" "$([ $RC = 0 ] && [ "$(last v.log)" = 'PERF_VERIFY_SUCCESS outputs_checked=7' ] && [ "$(grep -c 'status=PASS' $LAB/logs_perf/verify_perf.csv)" = 7 ]; echo $?)"
check "checker timing recorded: default and fast, 2 repeats each, default slower than fast" "$([ "$(grep -c '^default' $LAB/logs_perf/checker_timing.csv)" = 2 ] && [ "$(grep -c '^fast' $LAB/logs_perf/checker_timing.csv)" = 2 ] && awk -F, '$1=="default" {d+=$3} $1=="fast" {f+=$3} END {exit !(d > f)}' $LAB/logs_perf/checker_timing.csv; echo $?)"
check "the production checker form is used for every output (--fast --expect-frames 300: 7 outputs + 2 timing runs) and the 2 default timing runs have no --fast" "$([ "$(grep -c -e '--fast --expect-frames 300' $C/checker.log)" = 9 ] && [ "$(grep -c -v -e '--fast' $C/checker.log)" = 2 ] && grep -q 'perf_timing' $C/checker.log; echo $?)"
check "PSNR pairs recorded (threads 1080 x2, threads 720, pixel boost, repeat)" "$([ "$(grep -c 'average\|44.80' $LAB/logs_perf/psnr.csv)" -ge 5 ] && grep -q 'threads16_vs_8_720,E1 vs D1,44.80' $LAB/logs_perf/psnr.csv && grep -q 'pixelboost_on_vs_off,B1 vs A1,44.80' $LAB/logs_perf/psnr.csv; echo $?)"
mkverify v2; runverify v2.log RATE=0.59; check "no EXPECTED_POD_ID: ABORTED exit 4" "$([ $RC = 4 ]; echo $?)"
mkverify v3; runverify v3.log EXPECTED_POD_ID=wrong RATE=0.59; check "wrong Pod id: ABORTED exit 4" "$([ $RC = 4 ] && grep -q 'PERF_VERIFY_ABORTED' $C/v3.log; echo $?)"
mkverify v4; runverify v4.log EXPECTED_POD_ID=podok RATE=0.59 FAKE_UPTIME=2400; check "hard stop reached: ABORTED, nothing checked" "$([ $RC = 1 ] && grep -q 'hard stop' $C/v4.log; echo $?)"
mkverify v5; rm "$LAB/out_perf/"*.mp4; runverify v5.log EXPECTED_POD_ID=podok RATE=0.59; check "no outputs: ABORTED exit 3" "$([ $RC = 3 ] && grep -q 'no output files' $C/v5.log; echo $?)"

echo; echo "=== TOTAL: $PASS passed, $FAILN failed"
[ "$FAILN" = 0 ]
