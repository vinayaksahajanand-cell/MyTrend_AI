#!/usr/bin/env bash
# GPU performance validation: ONE render (docs/GPU_BENCHMARK_PLAN.md, docs/GPU_BENCHMARK_RUNSHEET.md). NOT RUN YET: building and fake-testing only.
# usage: SELFIE=<P###_label.jpg> run_perf.sh <RUN_ID>
# Every run uses the PRODUCTION worker command (worker/runner.py build_facefusion_command): swapper only, hyperswap_1a_256, --face-selector-mode one,
# --face-selector-order large-small, cuda, libx264 quality 90, box mask. What changes per run is only: the template tier, Pixel Boost 512 on/off, the thread count
# (8 = FaceFusion's default, the flag is then OMITTED, exactly like the worker; 16 = --execution-thread-count 16) and (O runs) the occlusion mask.
#   RUN  tier   pixel boost  threads  mask
#   W    1080   512          8        box        warm-up, its numbers are discarded
#   A1 A2 1080  OFF          8        box        in-session control (the worker command as it was BEFORE Pixel Boost)
#   B1 B2 1080  512          8        box        production configuration
#   C1 C2 1080  512          16       box        thread-count test
#   D1    720   512          8        box
#   E1    720   512          16       box
#   O1    1080  512          8        box+occlusion   OPTIONAL
#   O2    1080  512          16       box+occlusion   OPTIONAL
# SELFIE must be a participant file P###_<label>.jpg|jpeg|png (the PC upload gate decides which image may be uploaded at all). Inputs are checked against
# $LAB/perf/expected_sha256.txt (LF line endings, written by the PC upload script). Models a run needs must ALREADY be on the Pod: FaceFusion never downloads one here.
# DRY_RUN=1 prints the exact command and exits. Output: $LAB/out_perf/<RUN>_<selfie stem>_<segment stem>.mp4 ; metrics: $LAB/logs_perf/metrics_<name>.csv (+ GPU samples).
# Never overwrites (skips if the output exists), never deletes. A failed or timed-out render is renamed to *.FAIL|TIMEOUT.<time>.partial, never left under the finished name.
RUN=$1
[ -n "$RUN" ] || { echo "usage: SELFIE=<file> run_perf.sh <W|A1|A2|B1|B2|C1|C2|D1|E1|O1|O2>"; exit 2; }
LAB=${LAB:-/workspace/lab}; FF=${FF:-/workspace/facefusion}; VENV=${VENV:-/workspace/ffenv}
MODELS=${MODELS_DIR:-$FF/.assets/models}
SELFIE=${SELFIE:?SELFIE is not set}

# ---- the run matrix
TIER=1080; PB=on; THR=8; MASK=box
case "$RUN" in
  W|B1|B2) ;;
  A1|A2)   PB=off ;;
  C1|C2)   THR=16 ;;
  D1)      TIER=720 ;;
  E1)      TIER=720; THR=16 ;;
  O1)      MASK=occlusion ;;
  O2)      MASK=occlusion; THR=16 ;;
  *) echo "REFUSED: '$RUN' is not one of W A1 A2 B1 B2 C1 C2 D1 E1 O1 O2."; exit 2 ;;
esac
SEG=male02_${TIER}.mp4; STEM=${SEG%.mp4}
[[ "$SELFIE" =~ ^P[0-9]{3}_[A-Za-z0-9]+\.(jpg|jpeg|png)$ ]] || { echo "REFUSED: '$SELFIE' is not a participant-style file (P###_<label>.jpg|jpeg|png)."; exit 2; }
TMO=${RENDER_TIMEOUT:-240}
case "$TMO" in ''|*[!0-9]*) echo "REFUSED: RENDER_TIMEOUT must be whole seconds, got '$TMO'."; exit 2 ;; esac
if [ "$TMO" -lt 1 ] || [ "$TMO" -gt 600 ]; then echo "REFUSED: RENDER_TIMEOUT must be between 1 and 600 seconds, got $TMO."; exit 2; fi

NEED=(hyperswap_1a_256); [ "$MASK" = occlusion ] && NEED+=(xseg_1)
OUTD=$LAB/out_perf; LOGD=$LAB/logs_perf
NAME=${RUN}_${SELFIE%.*}_${STEM}; o=$OUTD/${NAME}.mp4
CMD=(python facefusion.py headless-run -s "$LAB/selfies/$SELFIE" -t "$LAB/templates/$SEG" -o "$o" --processors face_swapper --face-swapper-model hyperswap_1a_256)
[ "$PB" = on ] && CMD+=(--face-swapper-pixel-boost 512x512)
CMD+=(--face-selector-mode one --face-selector-order large-small --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90)
if [ "$MASK" = occlusion ]; then CMD+=(--face-mask-types box occlusion --face-occluder-model xseg_1); else CMD+=(--face-mask-types box); fi
[ "$THR" = 16 ] && CMD+=(--execution-thread-count 16)
if [ -n "$DRY_RUN" ]; then echo "cd $FF && ${CMD[*]}"; echo "# would run under: timeout --signal=TERM --kill-after=10 ${TMO}" >&2; exit 0; fi

# ---- inputs, hash record, models
for f in "$LAB/selfies/$SELFIE" "$LAB/templates/$SEG"; do [ -f "$f" ] || { echo "MISSING INPUT: $f"; exit 3; }; done
REC=$LAB/perf/expected_sha256.txt
[ -f "$REC" ] || { echo "MISSING INPUT HASH RECORD: $REC"; exit 3; }
grep -q $'\r' "$REC" && { echo "REFUSED: the input hash record has CR (Windows) line endings; re-upload it with LF endings."; exit 3; }
for pair in "selfies/$SELFIE|$SELFIE" "templates/$SEG|$SEG"; do
  path=${pair%%|*}; nm=${pair##*|}
  want=$(awk -v n="$nm" '$2==n {print $1}' "$REC"); [ -n "$want" ] || { echo "REFUSED: $nm is not in the recorded input hashes."; exit 3; }
  [ "$(sha256sum "$LAB/$path" | cut -d' ' -f1)" = "$want" ] || { echo "REFUSED: $nm does not match its recorded SHA-256."; exit 3; }
done
for m in "${NEED[@]}"; do [ -f "$MODELS/$m.onnx" ] || { echo "REFUSED: the required model $m.onnx is not on the Pod ($MODELS); fetch and verify the models first (this script never downloads)."; exit 3; }; done
[ -f "$VENV/bin/activate" ] && [ -f "$FF/facefusion.py" ] || { echo "FaceFusion or venv missing (rebuild needs the user's approval)"; exit 3; }
source "$VENV/bin/activate"
cd "$FF" || exit 3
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
avgmem=$(awk -F, '{s+=$1; n++} END {if (n) printf "%d", s/n}' "$G")
if [ "$rc" = "124" ] || [ "$rc" = "137" ]; then st=TIMEOUT
elif [ "$rc" = "0" ] && [ -f "$o" ]; then st=OK
else st=FAIL; fi
if [ "$st" != "OK" ] && [ -f "$o" ]; then mv -n "$o" "${o%.mp4}.${st}.$(date -u +%H%M%S).partial" 2>/dev/null; fi
if [ "$st" = "OK" ]; then sz=$(stat -c%s "$o"); sha=$(sha256sum "$o" | cut -d' ' -f1); else sz=0; sha=NA; fi
# columns (18): run,tier,pixel_boost,threads,mask,selfie,segment,start_utc,end_utc,seconds_total,seconds_processing_logged,output_bytes,gpu_mem_peak_mib,gpu_mem_avg_mib,gpu_util_peak_pct,rc,status,sha256
echo "${RUN},${TIER},${PB},${THR},${MASK},${SELFIE},${SEG},${t0},${t1},$(( ms / 1000 )).$(( (ms % 1000) / 100 )),${p:-NA},$sz,${maxmem// /},${avgmem:-NA},${maxutil// /},${rc},${st},${sha}" > "$LOGD/metrics_${NAME}.csv"
cat "$LOGD/metrics_${NAME}.csv"
case "$st" in
  OK) exit 0 ;;
  TIMEOUT) echo "TIMEOUT: the render was killed after ${TMO}s"; exit 124 ;;
  *) exit 1 ;;
esac
