#!/usr/bin/env bash
# Sharpness test single render (docs/SHARPNESS_TEST_PLAN.md section 5). NOT RUN YET: building and fake-testing only.
# usage: SELFIE=<participant file name> SEG=<segment file name> run_sharp.sh <RUN_ID>
#   RUN_ID (exactly one setting differs from R0, which is Config B with FaceFusion's default pixel boost):
#     R0 gfpgan_1.4 blend 80 | R1 gfpgan_1.4 blend 100 | R2 codeformer | R3 gpen_bfr_512 | R4 gpen_bfr_1024 | R5 restoreformer_plus_plus
#     R6 pixel boost 512x512 | R7 pixel boost 768x768 | O1 (optional) pixel boost 1024x1024 | O2 (optional) R0 on the *_small copy
# SELFIE must be a consenting participant's file (P###_<label>.jpg|jpeg|png), never a stock or celebrity file: anything else is REFUSED.
# SEG must be an approved licensed segment stem (male02_seg150-230_1080 or female02_seg030-095_1080); O2 requires its "_small" copy and
# every other run forbids it. Inputs are checked against $LAB/sharp/expected_sha256.txt (written by the PC upload script).
# The enhancer model the run needs must ALREADY be on the Pod (fetched and verified beforehand): this script never lets FaceFusion
# download one by itself (it refuses with exit 3 instead). DRY_RUN=1 prints the exact command and exits (no files needed).
# Output: $LAB/out_sharp/<RUN>_<selfie stem>_<segment stem>.mp4 ; metrics: $LAB/logs_sharp/metrics_<name>.csv. Never overwrites, never deletes.
# The FaceFusion command runs under `timeout --signal=TERM --kill-after=10 $RENDER_TIMEOUT` (default 240 s, 1-600). A render that
# times out or fails never leaves a file under the finished-output name: it is RENAMED to *.TIMEOUT.<time>.partial or *.FAIL.<time>.partial.
RUN=$1
[ -n "$RUN" ] || { echo "usage: SELFIE=<file> SEG=<file> run_sharp.sh <R0..R7|O1|O2>"; exit 2; }
LAB=${LAB:-/workspace/lab}; FF=${FF:-/workspace/facefusion}; VENV=${VENV:-/workspace/ffenv}
MODELS=${MODELS_DIR:-$FF/.assets/models}
SELFIE=${SELFIE:?SELFIE is not set}; SEG=${SEG:?SEG is not set}; STEM=${SEG%.mp4}

# ---- approved matrix: run -> enhancer, blend, pixel boost ("" = FaceFusion default)
case "$RUN" in
  R0|O2) ENH=gfpgan_1.4;              BLEND=80;  PB="" ;;
  R1)    ENH=gfpgan_1.4;              BLEND=100; PB="" ;;
  R2)    ENH=codeformer;              BLEND=80;  PB="" ;;
  R3)    ENH=gpen_bfr_512;            BLEND=80;  PB="" ;;
  R4)    ENH=gpen_bfr_1024;           BLEND=80;  PB="" ;;
  R5)    ENH=restoreformer_plus_plus; BLEND=80;  PB="" ;;
  R6)    ENH=gfpgan_1.4;              BLEND=80;  PB=512x512 ;;
  R7)    ENH=gfpgan_1.4;              BLEND=80;  PB=768x768 ;;
  O1)    ENH=gfpgan_1.4;              BLEND=80;  PB=1024x1024 ;;
  *) echo "REFUSED: '$RUN' is not one of R0-R7, O1, O2."; exit 2 ;;
esac
# ---- consenting participant file names only
[[ "$SELFIE" =~ ^P[0-9]{3}_[A-Za-z0-9]+\.(jpg|jpeg|png)$ ]] || { echo "REFUSED: '$SELFIE' is not a consenting participant file (P###_<label>.jpg|jpeg|png)."; exit 2; }
# ---- approved segments; the _small copy only for O2
BASE=${STEM%_small}
case "$BASE" in male02_seg150-230_1080|female02_seg030-095_1080) ;; *) echo "REFUSED: segment '$SEG' is not an approved sharpness-test segment."; exit 2 ;; esac
if [ "$RUN" = "O2" ]; then [ "$STEM" != "$BASE" ] || { echo "REFUSED: O2 needs the *_small copy of the segment."; exit 2; }
else [ "$STEM" = "$BASE" ] || { echo "REFUSED: only O2 may use a *_small segment."; exit 2; }; fi
# ---- per-render timeout (whole seconds 1-600; GNU timeout treats 0 as "no limit", so it is refused)
TMO=${RENDER_TIMEOUT:-240}
case "$TMO" in ''|*[!0-9]*) echo "REFUSED: RENDER_TIMEOUT must be whole seconds, got '$TMO'."; exit 2 ;; esac
if [ "$TMO" -lt 1 ] || [ "$TMO" -gt 600 ]; then echo "REFUSED: RENDER_TIMEOUT must be between 1 and 600 seconds, got $TMO."; exit 2; fi

COMMON=(--processors face_swapper face_enhancer --face-swapper-model hyperswap_1a_256 --face-enhancer-model "$ENH"
        --face-enhancer-blend "$BLEND" --face-selector-mode one --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90)
EXTRA=(); [ -n "$PB" ] && EXTRA=(--face-swapper-pixel-boost "$PB")
OUTD=$LAB/out_sharp; LOGD=$LAB/logs_sharp
NAME=${RUN}_${SELFIE%.*}_${STEM}; o=$OUTD/${NAME}.mp4
CMD=(python facefusion.py headless-run -s "$LAB/selfies/$SELFIE" -t "$LAB/templates/$SEG" -o "$o" "${COMMON[@]}" "${EXTRA[@]}")
if [ -n "$DRY_RUN" ]; then echo "cd $FF && ${CMD[*]}"; echo "# would run under: timeout --signal=TERM --kill-after=10 ${TMO}" >&2; exit 0; fi

# ---- inputs, authorization record, models
for f in "$LAB/selfies/$SELFIE" "$LAB/templates/$SEG"; do [ -f "$f" ] || { echo "MISSING INPUT: $f"; exit 3; }; done
[ -f "$LAB/sharp/expected_sha256.txt" ] || { echo "REFUSED: $LAB/sharp/expected_sha256.txt (input hash record) is missing"; exit 3; }
check_hash() {   # check_hash <file name> <full path>: must equal the hash recorded by the PC upload script
  local want have
  want=$(awk -v n="$1" '$2==n {print $1}' "$LAB/sharp/expected_sha256.txt" | head -1); have=$(sha256sum "$2" | awk '{print $1}')
  [ -n "$want" ] && [ "$want" = "$have" ] || { echo "REFUSED: $1 does not match its recorded SHA-256"; exit 3; }
}
check_hash "$SELFIE" "$LAB/selfies/$SELFIE"; check_hash "$SEG" "$LAB/templates/$SEG"
for ext in onnx hash; do [ -f "$MODELS/$ENH.$ext" ] || { echo "REFUSED: required model $ENH.$ext is not on the Pod (fetch and verify it first; FaceFusion must not download it by itself)"; exit 3; }; done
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
