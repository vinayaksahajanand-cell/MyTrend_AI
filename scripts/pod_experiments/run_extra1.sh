#!/usr/bin/env bash
# extra1: PRIVATE TECHNICAL EVALUATION (see CLAUDE.md "Private Technical Evaluation Exception (extra1)").
# usage: run_extra1.sh <DETECT|A|B>
#   DETECT = detection-only run on the target video (face_debugger, Session 5 flags, no swap)
#   A      = source img_rohit.jpg       on the target video, Config B
#   B      = source img_Virat_Kohli.jpg on the target video, Config B
# Only these three operations on these exact files. The input files must match the SHA-256 values in
# $LAB/extra1/expected_sha256.txt (written by session_extra1_upload.ps1 from notes/extra1/authorization.json), otherwise it refuses.
# Outputs: $LAB/out_extra1/PRIVATE_TEST_ONLY_*.mp4 only. Inputs are only read. Never deletes. Never overwrites (skips if the output exists).
# The command runs under timeout (RENDER_TIMEOUT, default 240 s). DRY_RUN=1 prints the exact command and exits.
OP=$1
[ -z "$OP" ] && { echo "usage: run_extra1.sh <DETECT|A|B>"; exit 2; }
LAB=${LAB:-/workspace/lab}; FF=${FF:-/workspace/facefusion}; VENV=${VENV:-/workspace/ffenv}
IN=$LAB/extra1; OUTD=$LAB/out_extra1; LOGD=$LAB/logs_extra1
TARGET=$IN/deseart_car_sample.mp4
CFGB=(--processors face_swapper face_enhancer --face-swapper-model hyperswap_1a_256 --face-enhancer-model gfpgan_1.4
      --face-enhancer-blend 80 --face-selector-mode one --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90)
case "$OP" in
  DETECT) SRC=""; NAME=PRIVATE_TEST_ONLY_detect_deseart_car_sample
          ARGS=(--processors face_debugger --face-debugger-items bounding-box face-landmark-5 --face-selector-mode many
                --execution-providers cuda --output-video-encoder libx264 --output-video-quality 80) ;;
  A) SRC=$IN/img_rohit.jpg;       NAME=PRIVATE_TEST_ONLY_A_img_rohit_on_deseart_car_sample;       ARGS=("${CFGB[@]}") ;;
  B) SRC=$IN/img_Virat_Kohli.jpg; NAME=PRIVATE_TEST_ONLY_B_img_Virat_Kohli_on_deseart_car_sample; ARGS=("${CFGB[@]}") ;;
  *) echo "REFUSED: '$OP' is not one of the three approved extra1 operations (DETECT, A, B)."; exit 2 ;;
esac
TMO=${RENDER_TIMEOUT:-240}
case "$TMO" in ''|*[!0-9]*) echo "REFUSED: RENDER_TIMEOUT must be whole seconds"; exit 2 ;; esac
if [ "$TMO" -lt 1 ] || [ "$TMO" -gt 600 ]; then echo "REFUSED: RENDER_TIMEOUT must be 1-600"; exit 2; fi
o=$OUTD/${NAME}.mp4
if [ -n "$SRC" ]; then CMD=(python facefusion.py headless-run -s "$SRC" -t "$TARGET" -o "$o" "${ARGS[@]}")
else CMD=(python facefusion.py headless-run -t "$TARGET" -o "$o" "${ARGS[@]}"); fi
if [ -n "$DRY_RUN" ]; then echo "cd $FF && ${CMD[*]}"; echo "# would run under: timeout --signal=TERM --kill-after=10 $TMO" >&2; exit 0; fi

# authorization: the exact files must match the recorded hashes
[ -f "$IN/expected_sha256.txt" ] || { echo "REFUSED: $IN/expected_sha256.txt (authorization record) is missing"; exit 3; }
for f in "$TARGET" ${SRC:+"$SRC"}; do
  want=$(grep -F " $(basename "$f")" "$IN/expected_sha256.txt" | awk '{print $1}' | head -1)
  have=$(sha256sum "$f" 2>/dev/null | awk '{print $1}')
  [ -n "$want" ] && [ "$want" = "$have" ] || { echo "REFUSED: $(basename "$f") is missing or does not match the authorized SHA-256"; exit 3; }
done
[ -f "$VENV/bin/activate" ] && [ -f "$FF/facefusion.py" ] || { echo "FaceFusion or venv missing (rebuild needs the user's approval)"; exit 3; }
source "$VENV/bin/activate"; cd "$FF" || exit 3
mkdir -p "$OUTD" "$LOGD"
if [ -f "$o" ]; then echo "SKIP (output exists): $o"; exit 0; fi
L=$LOGD/log_${NAME}.txt; G=$LOGD/gpu_${NAME}.txt
{ echo "${CMD[*]}"; echo "# run under: timeout --signal=TERM --kill-after=10 $TMO"; } > "$LOGD/cmd_${NAME}.txt"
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
# columns: op,start_utc,end_utc,seconds_total,seconds_processing_logged,output_bytes,gpu_mem_peak_mib,gpu_util_peak_pct,rc,status,sha256
echo "${OP},${t0},${t1},$(( ms / 1000 )).$(( (ms % 1000) / 100 )),${p:-NA},$sz,${maxmem// /},${maxutil// /},${rc},${st},${sha}" > "$LOGD/metrics_${OP}.csv"
cat "$LOGD/metrics_${OP}.csv"
case "$st" in OK) exit 0 ;; TIMEOUT) echo "TIMEOUT: killed after ${TMO}s"; exit 124 ;; *) exit 1 ;; esac
