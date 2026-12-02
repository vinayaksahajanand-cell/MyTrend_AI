#!/usr/bin/env bash
# Distortion-diagnosis single render (docs/DIAG2_EXPERIMENT_PLAN.md). NOT RUN YET: building and fake-testing only.
# usage: SELFIE=<participant file name> SEG=male02_1080.mp4 run_diag2.sh <RUN_ID>
#   Every run starts from the diagnosis run X1 (Config B + occlusion mask) and changes ONE thing:
#   Y0  X1 itself (hyperswap_1a_256 + gfpgan_1.4 blend 80 + --face-mask-types box occlusion --face-occluder-model xseg_1): optional same-session control
#   Y1  enhancer blend 40 instead of 80                    (does less enhancement reduce the crisp-face-on-blurred-head mismatch?)
#   Y2  --processors face_swapper only (no enhancer)       (what does the enhancer cause: texture, rim line, time?)
#   Y3  --execution-thread-count 16                        (speed only; the output should match X1)
# SELFIE must be a P###_<label>.jpg|jpeg|png file (the PC upload gate decides which images may be uploaded at all).
# SEG must be male02_1080.mp4 (the full 10 s, 300-frame template). Inputs are checked against $LAB/diag2/expected_sha256.txt (written by the
# PC upload script, LF line endings). The models a run needs must ALREADY be on the Pod (fetched and verified beforehand): this script
# never lets FaceFusion download one by itself (it refuses with exit 3 instead). DRY_RUN=1 prints the exact command and exits.
# Output: $LAB/out_diag2/<RUN>_<selfie stem>_<segment stem>.mp4 ; metrics: $LAB/logs_diag2/metrics_<name>.csv. Never overwrites, never deletes.
# The FaceFusion command runs under `timeout --signal=TERM --kill-after=10 $RENDER_TIMEOUT` (default 240 s, 1-600). A render that
# times out or fails never leaves a file under the finished-output name: it is RENAMED to *.TIMEOUT.<time>.partial or *.FAIL.<time>.partial.
RUN=$1
[ -n "$RUN" ] || { echo "usage: SELFIE=<file> SEG=male02_1080.mp4 run_diag2.sh <Y0|Y1|Y2|Y3>"; exit 2; }
LAB=${LAB:-/workspace/lab}; FF=${FF:-/workspace/facefusion}; VENV=${VENV:-/workspace/ffenv}
MODELS=${MODELS_DIR:-$FF/.assets/models}
SELFIE=${SELFIE:?SELFIE is not set}; SEG=${SEG:?SEG is not set}; STEM=${SEG%.mp4}

# ---- the experiment matrix: the defaults below ARE the diagnosis run X1; each run changes one thing
PROC=(face_swapper face_enhancer); ENHARGS=(--face-enhancer-model gfpgan_1.4 --face-enhancer-blend 80)
EXTRA=(--face-mask-types box occlusion --face-occluder-model xseg_1); NEED=(gfpgan_1.4 xseg_1)
case "$RUN" in
  Y0) ;;
  Y1) ENHARGS=(--face-enhancer-model gfpgan_1.4 --face-enhancer-blend 40) ;;
  Y2) PROC=(face_swapper); ENHARGS=(); NEED=(xseg_1) ;;
  Y3) EXTRA+=(--execution-thread-count 16) ;;
  *) echo "REFUSED: '$RUN' is not one of Y0, Y1, Y2, Y3."; exit 2 ;;
esac
[[ "$SELFIE" =~ ^P[0-9]{3}_[A-Za-z0-9]+\.(jpg|jpeg|png)$ ]] || { echo "REFUSED: '$SELFIE' is not a participant-style file (P###_<label>.jpg|jpeg|png)."; exit 2; }
[ "$STEM" = "male02_1080" ] || { echo "REFUSED: segment '$SEG' is not the approved diagnosis template (male02_1080.mp4)."; exit 2; }
TMO=${RENDER_TIMEOUT:-240}
case "$TMO" in ''|*[!0-9]*) echo "REFUSED: RENDER_TIMEOUT must be whole seconds, got '$TMO'."; exit 2 ;; esac
if [ "$TMO" -lt 1 ] || [ "$TMO" -gt 600 ]; then echo "REFUSED: RENDER_TIMEOUT must be between 1 and 600 seconds, got $TMO."; exit 2; fi

OUTD=$LAB/out_diag2; LOGD=$LAB/logs_diag2
NAME=${RUN}_${SELFIE%.*}_${STEM}; o=$OUTD/${NAME}.mp4
CMD=(python facefusion.py headless-run -s "$LAB/selfies/$SELFIE" -t "$LAB/templates/$SEG" -o "$o" --processors "${PROC[@]}" --face-swapper-model hyperswap_1a_256
     "${ENHARGS[@]}" --face-selector-mode one --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90 "${EXTRA[@]}")
if [ -n "$DRY_RUN" ]; then echo "cd $FF && ${CMD[*]}"; echo "# would run under: timeout --signal=TERM --kill-after=10 ${TMO}" >&2; exit 0; fi

# ---- inputs, hash record, models
for f in "$LAB/selfies/$SELFIE" "$LAB/templates/$SEG"; do [ -f "$f" ] || { echo "MISSING INPUT: $f"; exit 3; }; done
REC=$LAB/diag2/expected_sha256.txt
[ -f "$REC" ] || { echo "REFUSED: $REC (input hash record) is missing"; exit 3; }
grep -q $'\r' "$REC" && { echo "REFUSED: $REC has CR (Windows) line endings; re-upload it with LF endings"; exit 3; }
check_hash() {   # check_hash <file name> <full path>: must equal the hash recorded by the PC upload script
  local want have
  want=$(awk -v n="$1" '$2==n {print $1}' "$REC" | head -1); have=$(sha256sum "$2" | awk '{print $1}')
  [ -n "$want" ] && [ "$want" = "$have" ] || { echo "REFUSED: $1 does not match its recorded SHA-256"; exit 3; }
}
check_hash "$SELFIE" "$LAB/selfies/$SELFIE"; check_hash "$SEG" "$LAB/templates/$SEG"
for m in "${NEED[@]}"; do for ext in onnx hash; do [ -f "$MODELS/$m.$ext" ] || { echo "REFUSED: required model $m.$ext is not on the Pod (fetch and verify it first; FaceFusion must not download it by itself)"; exit 3; }; done; done
[ -f "$VENV/bin/activate" ] && [ -f "$FF/facefusion.py" ] || { echo "FaceFusion or venv missing (rebuild needs the user's approval)"; exit 3; }
source "$VENV/bin/activate"; cd "$FF" || exit 3
mkdir -p "$OUTD" "$LOGD"
if [ -f "$o" ]; then echo "SKIP (output exists): $o"; exit 0; fi

L=$LOGD/log_${NAME}.txt; G=$LOGD/gpu_${NAME}.txt
{ echo "${CMD[*]}"; echo "# run under: timeout --signal=TERM --kill-after=10 ${TMO}"; } > "$LOGD/cmd_${NAME}.txt"
# 9>&- : the GPU sampler must not inherit the batch lock (file descriptor 9)
nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader,nounits -lms 500 > "$G" 9>&- &
GP=$!
t0=$(date -u +%FT%TZ); s=$(date +%s%N)
timeout --signal=TERM --kill-after=10 "$TMO" "${CMD[@]}" > "$L" 2>&1
rc=$?
e=$(date +%s%N); t1=$(date -u +%FT%TZ); kill $GP 2>/dev/null
ms=$(( (e - s) / 1000000 ))
p=$(tr '\r' '\n' < "$L" | grep -o 'succeeded in [0-9.]* seconds' | tail -1 | grep -o '[0-9.]*')
maxmem=$(sort -t, -k1 -n "$G" | tail -1 | cut -d, -f1); maxutil=$(sort -t, -k2 -n "$G" | tail -1 | cut -d, -f2)
if [ "$rc" = "124" ] || [ "$rc" = "137" ]; then st=TIMEOUT
elif [ "$rc" = "0" ] && [ -f "$o" ]; then st=OK
else st=FAIL; fi
if [ "$st" != "OK" ] && [ -f "$o" ]; then mv -n "$o" "${o%.mp4}.${st}.$(date -u +%H%M%S).partial" 2>/dev/null; fi
if [ "$st" = "OK" ]; then sz=$(stat -c%s "$o"); sha=$(sha256sum "$o" | cut -d' ' -f1); else sz=0; sha=NA; fi
# columns: run,selfie,segment,start_utc,end_utc,seconds_total,seconds_processing_logged,output_bytes,gpu_mem_peak_mib,gpu_util_peak_pct,rc,status,sha256
echo "${RUN},${SELFIE},${SEG},${t0},${t1},$(( ms / 1000 )).$(( (ms % 1000) / 100 )),${p:-NA},$sz,${maxmem// /},${maxutil// /},${rc},${st},${sha}" > "$LOGD/metrics_${NAME}.csv"
cat "$LOGD/metrics_${NAME}.csv"
case "$st" in OK) exit 0 ;; TIMEOUT) echo "TIMEOUT: the render was killed after ${TMO}s"; exit 124 ;; *) exit 1 ;; esac
