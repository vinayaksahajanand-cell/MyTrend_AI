#!/usr/bin/env bash
# Phase 3 test of the replacement-Pod image (docs/INFRA_PHASE3_PLAN.md). Runs ON the Pod, four stages, stops at the first failure:
#   1 identity  : Pod id must equal EXPECTED_POD_ID (no default), GPU must be an A40 (read-only checks)
#   2 selfcheck : image self-check (commit, onnxruntime CUDA provider, ffmpeg); the image must hold 0 models
#   3 models    : Method A, /opt/mytrend/fetch_models.sh with the PC manifests, then an independent sha256sum -c and CRC check
#   4 render    : ONE Config B render (male02_seg150-230 with selfie2). GATED: runs only if RENDER_APPROVED=selfie2_male02_seg150-230
#                 is set (the owner's explicit approval to reuse selfie2); otherwise the run ends PHASE3_PARTIAL_RENDER_GATED.
# Limits: the container's own uptime must stay under MAX_POD_SECONDS (default 1500 = 25 min) before every stage starts;
# models stage 300 s timeout, render 240 s timeout; one run at a time (flock). Installs nothing, deletes nothing, never touches a Pod setting.
# Final line (also in $LOGD/phase3_status.txt): PHASE3_SUCCESS stages=4 | PHASE3_PARTIAL_RENDER_GATED stages=3 | PHASE3_ABORTED stage=N reason="..."
# usage: EXPECTED_POD_ID=<approved id> [RENDER_APPROVED=selfie2_male02_seg150-230] bash phase3_check.sh
# Test hooks (unset in real use): FETCH_TIMEOUT, RENDER_TIMEOUT, FAKE_UPTIME, PID1_ENVIRON, FETCH, SELFCHK, LAB, FF, VENV, MODELS_DIR, EXPECT_GPU.
LAB=${LAB:-/workspace/lab}; FF=${FF:-/opt/facefusion}; VENV=${VENV:-/opt/ffenv}
FETCH=${FETCH:-/opt/mytrend/fetch_models.sh}; SELFCHK=${SELFCHK:-/opt/mytrend/selfcheck.sh}
MODELS=${MODELS_DIR:-$FF/.assets/models}; EXPECT_GPU=${EXPECT_GPU:-A40}
FF_COMMIT=decc6c9d8f8e014878624452c6e8fe208726b4ec
P=$LAB/phase3; OUTD=$LAB/out_phase3; LOGD=$LAB/logs_phase3
MAX_POD_SECONDS=${MAX_POD_SECONDS:-1500}
STAGE=0; DONE=0; PRINTED=0; HELD=0
status() { [ "$HELD" = 1 ] && echo "$1" > "$LOGD/phase3_status.txt"; return 0; }
abort() { PRINTED=1; local l="PHASE3_ABORTED stage=$STAGE reason=\"$1\""; echo "$l"; status "$l"; exit "${2:-1}"; }
trap 'echo "signal received"; exit 143' INT TERM HUP
trap '[ "$PRINTED" = 1 ] || { l="PHASE3_ABORTED stage=$STAGE reason=\"script ended unexpectedly\""; echo "$l"; status "$l"; }' EXIT
uptime_s() { echo "${FAKE_UPTIME:-$(ps -o etimes= -p 1 2>/dev/null | tr -d ' ')}"; }
guard() { local u; u=$(uptime_s); [ -n "$u" ] && [ "$u" -le "$MAX_POD_SECONDS" ] || abort "Pod uptime ${u}s is over the ${MAX_POD_SECONDS}s limit before stage $1" 6; echo "-- stage $1 start, Pod uptime ${u}s (limit ${MAX_POD_SECONDS}s)"; }

[ -n "$EXPECTED_POD_ID" ] || abort "EXPECTED_POD_ID is not set (the owner's approval must name the Pod)" 4
mkdir -p "$LAB"; command -v flock >/dev/null 2>&1 || abort "flock is not available" 5
exec 9>"$LAB/.phase3.lock" || abort "cannot open the lock file" 5
flock -n 9 || abort "another phase3 run holds the lock" 5
HELD=1; mkdir -p "$LOGD" "$OUTD"; echo "PHASE3_RUNNING since $(date -u +%FT%TZ)" > "$LOGD/phase3_status.txt"; T0=$(date +%s)
echo "== PHASE3 START $(date -u +%FT%TZ) =="

# ---- stage 1: identity (read-only; only RUNPOD_POD_ID is extracted from PID 1)
STAGE=1; guard 1
pid=$(tr '\0' '\n' < "${PID1_ENVIRON:-/proc/1/environ}" 2>/dev/null | grep -m1 '^RUNPOD_POD_ID=' | cut -d= -f2-)
echo "POD_ID=${pid:-unreadable}"
[ "$pid" = "$EXPECTED_POD_ID" ] || abort "Pod id is '${pid:-unreadable}', expected '$EXPECTED_POD_ID'" 4
gpu=$(nvidia-smi --query-gpu=name,driver_version --format=csv,noheader 2>/dev/null | head -1); echo "GPU=$gpu"
case "$gpu" in *"$EXPECT_GPU"*) ;; *) abort "GPU is '$gpu', expected $EXPECT_GPU" 4 ;; esac

# ---- stage 2: self-check of the image
STAGE=2; guard 2
bash "$SELFCHK" full > "$LOGD/selfcheck.txt" 2>&1; cat "$LOGD/selfcheck.txt" | cut -c1-170
grep -q "facefusion commit: $FF_COMMIT" "$LOGD/selfcheck.txt" || abort "FaceFusion commit is not the pinned $FF_COMMIT" 7
grep -q "CUDAExecutionProvider" "$LOGD/selfcheck.txt" || abort "onnxruntime does not list CUDAExecutionProvider" 7
grep -q "models present: 0 of 13" "$LOGD/selfcheck.txt" || abort "the image or Pod already holds models (expected a clean image with 0 of 13)" 7

# ---- stage 3: Method A model fetch and independent verification
STAGE=3; guard 3
[ -f "$P/MANIFEST.sha256" ] && [ -f "$P/MANIFEST.crc" ] || abort "manifests missing in $P (send them from the PC first)" 3
timeout --signal=TERM --kill-after=10 "${FETCH_TIMEOUT:-300}" bash "$FETCH" "$P/MANIFEST.sha256" "$P/MANIFEST.crc" > "$LOGD/fetch_models.txt" 2>&1; rc=$?
tail -3 "$LOGD/fetch_models.txt" | cut -c1-160
[ "$rc" = 0 ] || abort "fetch_models.sh failed (exit $rc)" 8
( cd "$MODELS" && sha256sum -c "$P/MANIFEST.sha256" > "$LOGD/models_sha256_check.txt" 2>&1 ) || abort "independent sha256sum -c failed" 8
n=$(ls "$MODELS"/*.onnx 2>/dev/null | wc -l); [ "$n" = 13 ] || abort "expected 13 models, found $n" 8
while read -r crc file; do [ "$(tr -d '\n' < "$MODELS/${file%.onnx}.hash")" = "$crc" ] || abort "CRC (.hash) mismatch for $file" 8; done < "$P/MANIFEST.crc"
ls "$MODELS" | sort > "$LOGD/models_after_fetch.txt"; echo "models: 13 of 13 verified (SHA-256 and CRC), Pod time $(( $(date +%s) - T0 ))s since start"

# ---- stage 4: gated render
STAGE=4
if [ "$RENDER_APPROVED" != "selfie2_male02_seg150-230" ]; then
  PRINTED=1; l="PHASE3_PARTIAL_RENDER_GATED stages=3 (render NOT run: selfie2 reuse is not approved)"; echo "$l"; status "$l"; exit 0
fi
guard 4
SELFIE=$P/selfie2.jpg; SEG=$P/male02_seg150-230_1080.mp4; OUT=$OUTD/PHASE3_B_s2_male02_seg150-230_1080.mp4
for f in "$SELFIE" "$SEG" "$P/expected_sha256.txt"; do [ -f "$f" ] || abort "render input missing: $f" 3; done
( cd "$P" && sha256sum -c expected_sha256.txt > /dev/null 2>&1 ) || abort "render inputs do not match their recorded SHA-256" 3
[ -f "$OUT" ] && abort "output already exists: $OUT (never overwritten)" 3
source "$VENV/bin/activate" 2>/dev/null; cd "$FF" || abort "cannot enter $FF" 3
CMD=(python facefusion.py headless-run -s "$SELFIE" -t "$SEG" -o "$OUT" --processors face_swapper face_enhancer --face-swapper-model hyperswap_1a_256
     --face-enhancer-model gfpgan_1.4 --face-enhancer-blend 80 --face-selector-mode one --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90)
echo "${CMD[*]}" > "$LOGD/render_cmd.txt"
nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader,nounits -lms 500 > "$LOGD/gpu_render.txt" 9>&- &
GP=$!; s=$(date +%s%N)
timeout --signal=TERM --kill-after=10 "${RENDER_TIMEOUT:-240}" "${CMD[@]}" > "$LOGD/render_log.txt" 2>&1; rc=$?
e=$(date +%s%N); kill $GP 2>/dev/null; ms=$(( (e - s) / 1000000 ))
proc=$(tr '\r' '\n' < "$LOGD/render_log.txt" | grep -o 'succeeded in [0-9.]* seconds' | tail -1 | grep -o '[0-9.]*')
mem=$(sort -t, -k1 -n "$LOGD/gpu_render.txt" | tail -1 | cut -d, -f1)
if [ "$rc" = 124 ] || [ "$rc" = 137 ]; then [ -f "$OUT" ] && mv -n "$OUT" "${OUT%.mp4}.TIMEOUT.partial"; abort "the render timed out" 124; fi
[ "$rc" = 0 ] && [ -f "$OUT" ] || { [ -f "$OUT" ] && mv -n "$OUT" "${OUT%.mp4}.FAIL.partial"; abort "the render failed (exit $rc)" 9; }
sha=$(sha256sum "$OUT" | cut -d' ' -f1); ( cd "$OUTD" && sha256sum PHASE3_*.mp4 > "$LOGD/outputs_sha256.txt" )
echo "render,$(date -u +%FT%TZ),$((ms/1000)).$(((ms%1000)/100)),${proc:-NA},$(stat -c%s "$OUT"),${mem// /},$sha" > "$LOGD/render_metrics.csv"; cat "$LOGD/render_metrics.csv"
# FaceFusion must not have fetched anything itself: the models folder must be exactly what stage 3 left
ls "$MODELS" | sort > "$LOGD/models_after_render.txt"
cmp -s "$LOGD/models_after_fetch.txt" "$LOGD/models_after_render.txt" || abort "FaceFusion downloaded or changed model files by itself during the render" 10
PRINTED=1; l="PHASE3_SUCCESS stages=4 pod_uptime_s=$(uptime_s) elapsed_s=$(( $(date +%s) - T0 ))"; echo "$l"; status "$l"; exit 0
