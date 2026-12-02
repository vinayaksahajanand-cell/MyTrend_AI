#!/usr/bin/env bash
# Session 6 single render. APPROVED SCOPE ONLY (2026-11-27): E1 occlusion mask and E3 pixel boost 512.
# usage: run6.sh <selfie n> <segment file name in $LAB/templates> <variant B|E1|E3>
#   B  = Session 5 Config B, unchanged: hyperswap_1a_256 + gfpgan_1.4 blend 80, --face-selector-mode one, libx264 q90
#   E1 = B + --face-mask-types box occlusion --face-occluder-model xseg_1        (male02 segment only)
#   E3 = B + --face-swapper-pixel-boost 512x512                                  (female02 segment only)
# Only the 8 approved combinations are allowed (see APPROVED below); anything else exits with code 2.
# E2 (expression restorer / LivePortrait) and E4 (ghost_3_256) are NOT allowed here.
# DRY_RUN=1 prints the exact command and exits (no GPU, no input files needed).
# Output: $LAB/out6/s<n>_<variant>_<segment stem>.mp4 ; metrics: $LAB/logs6/metrics_s6_*.csv
# Never overwrites (skips if the output exists). Never deletes anything.
# Timeout: the FaceFusion command runs under `timeout --signal=TERM --kill-after=10 $RENDER_TIMEOUT` (default 240 s; the
# batch passes 420 s for the first render). A render that times out is killed (with its child processes), its metrics
# status is TIMEOUT and this script exits 124. A failed or timed-out render never leaves a file named like a finished
# output: if a partial output exists it is RENAMED to *.TIMEOUT.<time>.partial or *.FAIL.<time>.partial (never deleted),
# so a re-run cannot mistake it for a finished render.
n=$1; SEG=$2; VAR=$3
if [ -z "$n" ] || [ -z "$SEG" ] || [ -z "$VAR" ]; then echo "usage: run6.sh <selfie n> <segment file> <B|E1|E3>"; exit 2; fi
LAB=${LAB:-/workspace/lab}
FF=${FF:-/workspace/facefusion}
VENV=${VENV:-/workspace/ffenv}
STEM=${SEG%.mp4}

# ---- approved matrix: variant|segment stem|selfie
APPROVED="B|male02_seg150-230_1080|2 B|male02_seg150-230_1080|28 E1|male02_seg150-230_1080|2 E1|male02_seg150-230_1080|28 B|female02_seg030-095_1080|6 B|female02_seg030-095_1080|17 E3|female02_seg030-095_1080|6 E3|female02_seg030-095_1080|17"
case " $APPROVED " in
  *" $VAR|$STEM|$n "*) ;;
  *) echo "REFUSED: $VAR / $STEM / selfie$n is not one of the 8 approved Session 6 renders."; exit 2 ;;
esac

# ---- per-render timeout (whole seconds, 1-600; 0 would mean "no timeout" in GNU timeout, so it is refused)
TMO=${RENDER_TIMEOUT:-240}
case "$TMO" in ''|*[!0-9]*) echo "REFUSED: RENDER_TIMEOUT must be a whole number of seconds, got '$TMO'."; exit 2 ;; esac
if [ "$TMO" -lt 1 ] || [ "$TMO" -gt 600 ]; then echo "REFUSED: RENDER_TIMEOUT must be between 1 and 600 seconds, got $TMO."; exit 2; fi

COMMON=(--processors face_swapper face_enhancer --face-swapper-model hyperswap_1a_256
        --face-enhancer-model gfpgan_1.4 --face-enhancer-blend 80 --face-selector-mode one
        --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90)
case "$VAR" in
  B)  EXTRA=() ;;
  E1) EXTRA=(--face-mask-types box occlusion --face-occluder-model xseg_1) ;;
  E3) EXTRA=(--face-swapper-pixel-boost 512x512) ;;
esac

OUTD=$LAB/out6; LOGD=$LAB/logs6
NAME=s${n}_${VAR}_${STEM}
o=$OUTD/${NAME}.mp4
CMD=(python facefusion.py headless-run -s "$LAB/selfies/selfie${n}.jpg" -t "$LAB/templates/$SEG" -o "$o" "${COMMON[@]}" "${EXTRA[@]}")

if [ -n "$DRY_RUN" ]; then echo "cd $FF && ${CMD[*]}"; echo "# would run under: timeout --signal=TERM --kill-after=10 ${TMO}" >&2; exit 0; fi

for f in "$LAB/selfies/selfie${n}.jpg" "$LAB/templates/$SEG"; do [ -f "$f" ] || { echo "MISSING INPUT: $f"; exit 3; }; done
[ -f "$VENV/bin/activate" ] && [ -f "$FF/facefusion.py" ] || { echo "FaceFusion or venv missing (rebuild needs the user's approval)"; exit 3; }
source "$VENV/bin/activate"
cd "$FF" || exit 3
mkdir -p "$OUTD" "$LOGD"
if [ -f "$o" ]; then echo "SKIP (output exists): $o"; exit 0; fi

L=$LOGD/s6log_${NAME}.txt; G=$LOGD/gpu_s6_${NAME}.txt
{ echo "${CMD[*]}"; echo "# run under: timeout --signal=TERM --kill-after=10 ${TMO}"; } > "$LOGD/cmd_s6_${NAME}.txt"
# 9>&- : the GPU sampler must not inherit the batch lock (file descriptor 9), or an orphaned sampler could block later batches
nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader,nounits -lms 500 > "$G" 9>&- &
GP=$!
t0=$(date -u +%FT%TZ); s=$(date +%s%N)
timeout --signal=TERM --kill-after=10 "$TMO" "${CMD[@]}" > "$L" 2>&1
rc=$?
e=$(date +%s%N); t1=$(date -u +%FT%TZ); kill $GP 2>/dev/null
ms=$(( (e - s) / 1000000 ))
p=$(tr '\r' '\n' < "$L" | grep -o 'succeeded in [0-9.]* seconds' | tail -1 | grep -o '[0-9.]*')
maxmem=$(sort -t, -k1 -n "$G" | tail -1 | cut -d, -f1); maxutil=$(sort -t, -k2 -n "$G" | tail -1 | cut -d, -f2)
if [ "$rc" = "124" ] || [ "$rc" = "137" ]; then st=TIMEOUT      # 124 = timed out after TERM; 137 = needed the KILL signal
elif [ "$rc" = "0" ] && [ -f "$o" ]; then st=OK
else st=FAIL; fi
if [ "$st" != "OK" ] && [ -f "$o" ]; then
  # never leave a bad or partial file under the finished-output name (a re-run would skip it as "exists"): rename, never delete
  mv -n "$o" "${o%.mp4}.${st}.$(date -u +%H%M%S).partial" 2>/dev/null
fi
if [ "$st" = "OK" ]; then sz=$(stat -c%s "$o"); sha=$(sha256sum "$o" | cut -d' ' -f1); else sz=0; sha=NA; fi
# columns: variant,selfie,segment,start_utc,end_utc,seconds_total,seconds_processing_logged,output_bytes,gpu_mem_peak_mib,gpu_util_peak_pct,rc,status,sha256
echo "${VAR},selfie${n},${SEG},${t0},${t1},$(( ms / 1000 )).$(( (ms % 1000) / 100 )),${p:-NA},$sz,${maxmem// /},${maxutil// /},${rc},${st},${sha}" > "$LOGD/metrics_s6_${NAME}.csv"
cat "$LOGD/metrics_s6_${NAME}.csv"
case "$st" in
  OK) exit 0 ;;
  TIMEOUT) echo "TIMEOUT: the render was killed after ${TMO}s"; exit 124 ;;
  *) exit 1 ;;
esac
