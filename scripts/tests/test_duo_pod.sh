#!/usr/bin/env bash
# CPU-only fake-environment tests for duo_batch.sh (docs/DUO_GPU_TEST_RUNSHEET.md).
# Run from Windows:  wsl -d Ubuntu bash /mnt/c/Users/DREAMWORLD/Downloads/myprojects/mytrend_AI/scripts/tests/test_duo_pod.sh
# Real flock, real GNU timeout. NO Pod, NO ssh, NO GPU, NO network, NO FaceFusion, NO real image: stub duo_worker_job.py / duo_verify.py / nvidia-smi, dummy model files, dummy "photos".
REPO=${REPO:-/mnt/c/Users/DREAMWORLD/Downloads/myprojects/mytrend_AI}; S=$REPO/scripts/pod_experiments
ROOT=/tmp/duotest; rm -rf "$ROOT"; mkdir -p "$ROOT"; export PATH=/usr/bin:/bin:$PATH
PASS=0; FAILN=0
check() { if [ "$2" = "0" ]; then echo "  PASS: $1"; PASS=$((PASS + 1)); else echo "  FAIL: $1"; FAILN=$((FAILN + 1)); fi; }
MODELNAMES="2dfan4 arcface_w600k_r50 bisenet_resnet_34 fairface fan_68_5 gfpgan_1.4 hyperswap_1a_256 kim_vocal_2 nsfw_1 nsfw_2 nsfw_3 xseg_1 yoloface_8n"

mkcase() {   # mkcase <name> [pod id the identity stub reports] [gpu name]
  C=$ROOT/$1; LAB=$C/lab; FF=$C/ff; VENV=$C/venv; MODELS=$FF/.assets/models; BIN=$C/bin
  mkdir -p "$LAB/templates" "$LAB/selfies" "$LAB/duo/pkg/worker" "$LAB/duo/jobs/logs" "$MODELS" "$VENV/bin" "$BIN"
  cp "$S"/duo_batch.sh "$S"/model_manifest.sh "$LAB/"; touch "$VENV/bin/activate" "$FF/facefusion.py" "$LAB/verify_swap.py" "$LAB/duo/pkg/worker/serverless.py"
  for n in $MODELNAMES; do echo "model $n" > "$MODELS/$n.onnx"; printf 'c%07x' ${#n} > "$MODELS/$n.hash"; done
  ( cd "$MODELS" && for n in $MODELNAMES; do echo "$(sha256sum $n.onnx | cut -d' ' -f1)  $n.onnx"; done > "$LAB/duo/MANIFEST.sha256"; for n in $MODELNAMES; do echo "$(cat $n.hash)  $n.onnx"; done > "$LAB/duo/MANIFEST.crc" )
  echo "left photo bytes" > "$LAB/selfies/P001_left.jpg"; echo "right photo bytes" > "$LAB/selfies/P002_right.jpg"; echo "template bytes" > "$LAB/templates/duo_couch_talk_1.mp4"
  ( cd "$LAB" && { sha256sum selfies/P001_left.jpg | awk '{print $1"  P001_left.jpg"}'; sha256sum selfies/P002_right.jpg | awk '{print $1"  P002_right.jpg"}'; sha256sum templates/duo_couch_talk_1.mp4 | awk '{print $1"  duo_couch_talk_1.mp4"}'; } > duo/expected_sha256.txt )
  echo '{"duo_dir": "x"}' > "$LAB/duo/duo_config.json"; echo '{"templates": [{"id": "duo_couch_talk_1", "active": true}]}' > "$LAB/duo/templates_private_duo.json"
  printf '#!/usr/bin/env bash\necho "stub preflight"\n' > "$LAB/verify_pod.sh"; printf '#!/usr/bin/env bash\necho "POD_ID=%s"\n' "${2:-podok}" > "$LAB/pod_identity.sh"
  printf '#!/usr/bin/env bash\necho "%s, 595.112.07, 46068 MiB"\n' "${3:-NVIDIA A40}" > "$BIN/nvidia-smi"
  cat > "$LAB/duo_worker_job.py" <<'PYEOF'
import sys, os, json, time
open(os.environ["FAKE_LOG"], "a").write("harness " + " ".join(sys.argv[1:]) + "\n")
if os.environ.get("FAKE_SLEEP"): time.sleep(float(os.environ["FAKE_SLEEP"]))
if os.environ.get("FAKE_DL"): open(os.path.join(os.environ["MODELS_DIR"], "surprise_model.onnx"), "w").write("x")
lab = os.environ["LAB"]; d = os.path.join(lab, "duo", "jobs"); os.makedirs(d + "/storage/outputs", exist_ok=True); os.makedirs(d + "/keep", exist_ok=True)
open(d + "/storage/outputs/aaaa.mp4", "w").write("final"); open(d + "/keep/pass1_1.mp4", "w").write("pass1")
json.dump({"jobs": [{"kind": "production", "job_id": "bbbb"}, {"kind": "diagnostic", "job_id": "aaaa", "pass1_kept": d + "/keep/pass1_1.mp4"}]}, open(d + "/logs/duo_jobs_report.json", "w"))
if os.environ.get("FAKE_JOBS_FAIL"): print('DUO_JOBS_ABORTED reason="run 1 (production) ended failed (NO_FACE)"'); sys.exit(1)
print("run 1 (production): completed in 70.0 s"); print("run 2 (diagnostic): completed in 71.0 s"); print("DUO_JOBS_SUCCESS jobs=2")
PYEOF
  cat > "$LAB/duo_verify.py" <<'PYEOF'
import sys, os
open(os.environ["FAKE_LOG"], "a").write("verify " + " ".join(sys.argv[1:]) + "\n")
out = sys.argv[sys.argv.index("--out-dir") + 1]; os.makedirs(out, exist_ok=True); open(out + "/duo_verify.txt", "w").write("report")
print("PASS  step 1 changed the LEFT part"); sys.exit(int(os.environ.get("FAKE_VERIFY_RC", "0")))
PYEOF
  chmod +x "$LAB"/*.sh "$BIN/nvidia-smi"; : > "$C/fake.log"
}
runbatch() { local log=$1; shift
  env PATH="$BIN:$PATH" LAB="$LAB" FF="$FF" VENV="$VENV" MODELS_DIR="$MODELS" FAKE_LOG="$C/fake.log" "$@" bash "$LAB/duo_batch.sh" > "$C/$log" 2>&1; RC=$?; }
B=(EXPECTED_POD_ID=podok PHOTO1=P001_left.jpg PHOTO2=P002_right.jpg RATE=0.59)
last() { tail -1 "$C/$1" | cut -c1-200; }
nowrite() { [ ! -d "$LAB/logs_duo" ]; }
nocall() { [ ! -s "$C/fake.log" ]; }

echo "################ S  success path"
mkcase s1; runbatch b.log "${B[@]}"
check "DUO_BATCH_SUCCESS runs_ok=2 of 2 verify=PASS, exit 0, status file written" "$([ $RC = 0 ] && [ "$(last b.log)" = 'DUO_BATCH_SUCCESS runs_ok=2 of 2 verify=PASS' ] && [ "$(cat $LAB/logs_duo/batch_status.txt)" = 'DUO_BATCH_SUCCESS runs_ok=2 of 2 verify=PASS' ]; echo $?)"
check "the harness was called once: both runs in order, the rate, the package folder, the clock limits T+20 / T+25" "$([ "$(grep -c '^harness' $C/fake.log)" = 1 ] && grep '^harness' $C/fake.log | grep -q -e '--runs production,diagnostic' && grep '^harness' $C/fake.log | grep -q -e '--rate 0.59' && grep '^harness' $C/fake.log | grep -q -e "--pkg-dir $LAB/duo/pkg" && grep '^harness' $C/fake.log | grep -q -e '--no-new-after 1200 --hard-stop 1500'; echo $?)"
check "duo_verify.py got the template, the KEPT pass-1 video and the diagnostic run's stored final" "$(grep '^verify' $C/fake.log | grep -q -e "--template $LAB/templates/duo_couch_talk_1.mp4" && grep '^verify' $C/fake.log | grep -q -e "--pass1 $LAB/duo/jobs/keep/pass1_1.mp4" && grep '^verify' $C/fake.log | grep -q -e "--final $LAB/duo/jobs/storage/outputs/aaaa.mp4"; echo $?)"
check "models verified before the jobs, none downloaded this session; cost lines say ESTIMATE; hardware recorded" "$(grep -q 'models verified: 13 files' $C/b.log && [ ! -s $LAB/logs_duo/models_downloaded_this_session.txt ] && grep -q '\[cost\] clock' $C/b.log && grep -q 'ESTIMATE (not the bill)' $LAB/logs_duo/cost_estimate.txt && [ -s $LAB/logs_duo/hardware.txt ]; echo $?)"
mkcase s2; runbatch b.log "${B[@]}" FAKE_VERIFY_RC=1
check "verify FAIL is reported in the status but the batch still succeeded (information about the render)" "$([ $RC = 0 ] && [ "$(last b.log)" = 'DUO_BATCH_SUCCESS runs_ok=2 of 2 verify=FAIL' ]; echo $?)"
mkcase s3; runbatch b.log "${B[@]}" FAKE_VERIFY_RC=2
check "verify could not run (exit 2): ABORTED, not SUCCESS" "$([ $RC = 1 ] && grep -q 'DUO_BATCH_ABORTED reason="the jobs completed but duo_verify.py could not run' $C/b.log && ! grep -q DUO_BATCH_SUCCESS $C/b.log; echo $?)"

echo; echo "################ A  arguments, identity, GPU, lock"
mkcase a1; runbatch b.log PHOTO1=P001_left.jpg PHOTO2=P002_right.jpg RATE=0.59; check "no EXPECTED_POD_ID: exit 4, nothing written or run" "$([ $RC = 4 ] && nowrite && nocall; echo $?)"
mkcase a2; runbatch b.log EXPECTED_POD_ID=podok PHOTO1=P001_left.jpg PHOTO2=P002_right.jpg; check "no RATE (no default): exit 2, nothing written" "$([ $RC = 2 ] && grep -q 'RATE is not set' $C/b.log && nowrite && nocall; echo $?)"
mkcase a3; runbatch b.log "${B[@]}" RATE=abc; check "RATE not a number: exit 2" "$([ $RC = 2 ] && nocall; echo $?)"
mkcase a4; runbatch b.log EXPECTED_POD_ID=podok RATE=0.59 PHOTO2=P002_right.jpg; check "no PHOTO1 (no default): exit 2, nothing written" "$([ $RC = 2 ] && nowrite && nocall; echo $?)"
mkcase a5; runbatch b.log EXPECTED_POD_ID=podok RATE=0.59 PHOTO1=selfie2.jpg PHOTO2=P002_right.jpg; check "stock selfie name REFUSED: exit 2" "$([ $RC = 2 ] && nocall; echo $?)"
mkcase a6; runbatch b.log EXPECTED_POD_ID=podok RATE=0.59 PHOTO1=P001_left.jpg PHOTO2=P001_left.jpg; check "the same photo twice REFUSED: exit 2" "$([ $RC = 2 ] && grep -q 'same file' $C/b.log && nowrite; echo $?)"
mkcase a7 other; runbatch b.log "${B[@]}"; check "wrong Pod id: exit 4, no job" "$([ $RC = 4 ] && grep -q "Pod id is 'other'" $C/b.log && nocall; echo $?)"
mkcase a8 podok "NVIDIA RTX 4090"; runbatch b.log "${B[@]}"; check "GPU is not an A40: exit 6, no job" "$([ $RC = 6 ] && nocall; echo $?)"
mkcase a9
( env PATH="$BIN:$PATH" LAB="$LAB" FF="$FF" VENV="$VENV" MODELS_DIR="$MODELS" FAKE_LOG="$C/fake.log" FAKE_SLEEP=2 "${B[@]}" bash "$LAB/duo_batch.sh" > "$C/A.log" 2>&1 ) & sleep 1
runbatch B.log "${B[@]}"; wait
check "a second batch while one holds the lock: exit 5, the harness ran only once" "$([ $RC = 5 ] && grep -q 'holds the lock' $C/B.log && [ "$(grep -c '^harness' $C/fake.log)" = 1 ]; echo $?)"

echo; echo "################ I  inputs and models"
mkcase i1; rm "$LAB/selfies/P002_right.jpg"; runbatch b.log "${B[@]}"; check "photo 2 missing on the Pod: exit 3, no job" "$([ $RC = 3 ] && nocall; echo $?)"
mkcase i2; sed -i 's/$/\r/' "$LAB/duo/expected_sha256.txt"; runbatch b.log "${B[@]}"; check "hash record with CRLF: exit 3 naming the line endings" "$([ $RC = 3 ] && grep -q 'CR (Windows) line endings' $C/b.log && nocall; echo $?)"
mkcase i3; grep -v P002_right "$LAB/duo/expected_sha256.txt" > "$C/e" && cp "$C/e" "$LAB/duo/expected_sha256.txt"; runbatch b.log "${B[@]}"; check "photo 2 not in the hash record: exit 3" "$([ $RC = 3 ] && grep -q 'not in the recorded input hashes' $C/b.log && nocall; echo $?)"
mkcase i4; echo tampered >> "$LAB/selfies/P001_left.jpg"; runbatch b.log "${B[@]}"; check "photo 1 changed after upload: exit 3" "$([ $RC = 3 ] && grep -q 'does not match its recorded SHA-256' $C/b.log && nocall; echo $?)"
mkcase i5; echo tampered >> "$LAB/templates/duo_couch_talk_1.mp4"; runbatch b.log "${B[@]}"; check "template changed after upload: exit 3" "$([ $RC = 3 ] && nocall; echo $?)"
mkcase i6; cp "$LAB/selfies/P001_left.jpg" "$LAB/selfies/P002_right.jpg"; ( cd "$LAB" && { sha256sum selfies/P001_left.jpg | awk '{print $1"  P001_left.jpg"}'; sha256sum selfies/P002_right.jpg | awk '{print $1"  P002_right.jpg"}'; sha256sum templates/duo_couch_talk_1.mp4 | awk '{print $1"  duo_couch_talk_1.mp4"}'; } > duo/expected_sha256.txt ); runbatch b.log "${B[@]}"
check "two photos with identical content (different names): exit 3" "$([ $RC = 3 ] && grep -q 'identical content' $C/b.log && nocall; echo $?)"
mkcase i7; echo '{"templates": [{"id": "duo_couch_talk_1", "active": false}]}' > "$LAB/duo/templates_private_duo.json"; runbatch b.log "${B[@]}"; check "registry copy not active: exit 3, no job" "$([ $RC = 3 ] && grep -q 'not active' $C/b.log && nocall; echo $?)"
mkcase i8; rm "$LAB/duo/pkg/worker/serverless.py"; runbatch b.log "${B[@]}"; check "worker package not extracted: exit 3" "$([ $RC = 3 ] && nocall; echo $?)"
mkcase i9; rm -f "$MODELS/hyperswap_1a_256.onnx"; runbatch b.log "${B[@]}"; check "a model missing: exit 8, no job" "$([ $RC = 8 ] && nocall; echo $?)"
mkcase i10; echo x >> "$MODELS/2dfan4.onnx"; runbatch b.log "${B[@]}"; check "a tampered model: exit 8" "$([ $RC = 8 ] && nocall; echo $?)"
mkcase i11; printf 'deadbeef' > "$MODELS/2dfan4.hash"; runbatch b.log "${B[@]}"; check "a CRC mismatch: exit 8" "$([ $RC = 8 ] && grep -q CRC $C/b.log && nocall; echo $?)"
mkcase i12; grep -v hyperswap_1a_256 "$LAB/duo/MANIFEST.sha256" > "$C/m" && cp "$C/m" "$LAB/duo/MANIFEST.sha256"; runbatch b.log "${B[@]}"; check "manifest does not cover hyperswap_1a_256: exit 8" "$([ $RC = 8 ] && nocall; echo $?)"

echo; echo "################ G  clock and cost guards, failing jobs"
mkcase g1; runbatch b.log "${B[@]}" FAKE_UPTIME=1250; check "clock 1250 s (past T+20): time guard, no job" "$([ $RC = 1 ] && grep -q 'time guard' $C/b.log && nocall; echo $?)"
mkcase g2; runbatch b.log "${B[@]}" FAKE_UPTIME=1500; check "clock 1500 s: hard stop, no job" "$([ $RC = 1 ] && grep -q 'hard stop' $C/b.log && nocall; echo $?)"
mkcase g3; runbatch b.log "${B[@]}" FAKE_UPTIME=1460 NO_NEW_RUN_AFTER_S=1490; check "only 40 s before the hard stop: no job" "$([ $RC = 1 ] && grep -q 'only 40s left' $C/b.log && nocall; echo $?)"
mkcase g4; runbatch b.log "${B[@]}" FAKE_UPTIME=600 RATE=2.50; check "COST GUARD: 600 s at \$2.50/h = \$0.4167 over the \$0.25 cap: no job" "$([ $RC = 1 ] && grep -q 'cost guard' $C/b.log && nocall; echo $?)"
mkcase g5; runbatch b.log "${B[@]}" FAKE_UPTIME=900; check "900 s at \$0.59/h = \$0.1475 is under the cap: the jobs run" "$([ $RC = 0 ] && grep -q '0.1475' $C/b.log; echo $?)"
mkcase g6; runbatch b.log "${B[@]}" DEPLOY_EPOCH=$(( $(date +%s) - 1300 )); check "DEPLOY_EPOCH is honoured (Deploy 1300 s ago: time guard)" "$([ $RC = 1 ] && grep -q 'time guard' $C/b.log; echo $?)"
mkcase g7; runbatch b.log "${B[@]}" FAKE_JOBS_FAIL=1; check "a job fails (e.g. NO_FACE): ABORTED with the harness's reason, verify not run" "$([ $RC = 1 ] && grep -q 'DUO_BATCH_ABORTED reason="the duo jobs did not complete' $C/b.log && ! grep -q '^verify' $C/fake.log; echo $?)"
mkcase g8; runbatch b.log "${B[@]}" FAKE_DL=1; check "FaceFusion downloads a model by itself: detected afterwards, ABORTED (not SUCCESS)" "$([ $RC = 1 ] && grep -q 'downloaded model files by itself' $C/b.log && ! grep -q DUO_BATCH_SUCCESS $C/b.log; echo $?)"

echo; echo "################ R  one-run mode: RUNS=diagnostic (added 2026-12-15; the default stays the two runs)"
mkcase r1
cat > "$LAB/duo_worker_job.py" <<'PYEOF'
import sys, os, json
open(os.environ["FAKE_LOG"], "a").write("harness " + " ".join(sys.argv[1:]) + "\n")
lab = os.environ["LAB"]; d = os.path.join(lab, "duo", "jobs"); os.makedirs(d + "/storage/outputs", exist_ok=True); os.makedirs(d + "/keep", exist_ok=True)
open(d + "/storage/outputs/aaaa.mp4", "w").write("final"); open(d + "/keep/pass1_1.mp4", "w").write("pass1")
json.dump({"jobs": [{"kind": "diagnostic", "job_id": "aaaa", "pass1_kept": d + "/keep/pass1_1.mp4"}]}, open(d + "/logs/duo_jobs_report.json", "w"))
print("run 1 (diagnostic): completed in 71.0 s"); print("DUO_JOBS_SUCCESS jobs=1")
PYEOF
runbatch b.log "${B[@]}" RUNS=diagnostic
check "RUNS=diagnostic: ONE run, status 'runs_ok=1 of 1 verify=PASS', exit 0" "$([ $RC = 0 ] && [ "$(last b.log)" = 'DUO_BATCH_SUCCESS runs_ok=1 of 1 verify=PASS' ] && [ "$(cat $LAB/logs_duo/batch_status.txt)" = 'DUO_BATCH_SUCCESS runs_ok=1 of 1 verify=PASS' ]; echo $?)"
check "the harness was called once with --runs diagnostic only (never production,diagnostic)" "$([ "$(grep -c '^harness' $C/fake.log)" = 1 ] && grep '^harness' $C/fake.log | grep -q -e '--runs diagnostic --deploy-epoch' && ! grep '^harness' $C/fake.log | grep -q 'production'; echo $?)"
check "duo_verify.py still got the template, the KEPT pass-1 video and the final" "$(grep '^verify' $C/fake.log | grep -q -e "--template $LAB/templates/duo_couch_talk_1.mp4" && grep '^verify' $C/fake.log | grep -q 'pass1_1.mp4' && grep '^verify' $C/fake.log | grep -q 'aaaa.mp4'; echo $?)"
mkcase r2; runbatch b.log "${B[@]}" RUNS=production
check "RUNS=production alone REFUSED: exit 2, nothing written or run" "$([ $RC = 2 ] && grep -q 'RUNS must be' $C/b.log && nowrite && nocall; echo $?)"
mkcase r3; runbatch b.log "${B[@]}" RUNS=diagnostic
check "RUNS=diagnostic but the harness reports two jobs: ABORTED (the job count must match), not SUCCESS" "$([ $RC = 1 ] && grep -q 'DUO_BATCH_ABORTED reason="the duo jobs did not complete' $C/b.log && ! grep -q DUO_BATCH_SUCCESS $C/b.log; echo $?)"

echo; echo "=== TOTAL: $PASS passed, $FAILN failed"
[ "$FAILN" = 0 ]
