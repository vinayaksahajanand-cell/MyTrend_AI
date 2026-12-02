#!/usr/bin/env bash
# Movie-template technical test, single render (notes/movie_template_tests/test_manifest_v2.json). NOT RUN YET: building and fake-testing only.
# usage: SELFIE=<P###_label.jpg> run_movie.sh <M1|M2|M3|Q1|D1>
#   D1 = TWO-PERSON test (2026-12-01, built, NOT RUN): photo 1 (SELFIE) on one dancer, photo 2 (SELFIE2, a DIFFERENT image) on the other, same template (QUICK_TEMPLATE, QUICK_OCC as for Q1).
#   Two FaceFusion passes with reference-face tracking, exactly like worker/runner.py build_duo_commands: pass 1 = SELFIE onto the template slot 1 -> $OUTD/pass1/<NAME>_pass1.mp4 (kept for diagnosis),
#   pass 2 = SELFIE2 onto that video, slot 2 -> the final output. Slots (defaults: left dancer = photo 1, right dancer = photo 2): DUO_ORDER1/DUO_ORDER2 (left-right right-left top-bottom
#   bottom-top small-large large-small best-worst worst-best), DUO_POS1 (default 0)/DUO_POS2 (default 1) (0-9), DUO_FRAME (reference frame, default 0), DUO_DIST (0.0-1.0, default 0.3). One time limit for both passes.
#   Q1 = the owner's ONE quick test (2026-12-01): QUICK_TEMPLATE=<file name inside $LAB/templates, letters digits . _ - only, .mp4> and QUICK_OCC=0|1 (default 0 = box mask only,
#   no xseg_1 needed; 1 = box + occlusion, xseg_1 must be on the Pod). Same swapper-only settings as the movie runs.
#   M1 templates/M1_dangal_seg5.0-9.9.mp4        M2 templates/M2_nana_seg0.0-5.4.mp4        M3 templates/M3_ironman_seg0.6-5.2_sq496.mp4
# Same settings for every template: swapper only (no enhancer), the LARGEST face first (the clips have smaller faces behind the lead):
#   --processors face_swapper --face-swapper-model hyperswap_1a_256 --face-selector-mode one --face-selector-order large-small --execution-providers cuda
#   --output-video-encoder libx264 --output-video-quality 90
# Mask (owner decision 2026-11-30): M2 uses the occlusion mask (--face-mask-types box occlusion --face-occluder-model xseg_1, so xseg_1 must be on the Pod);
# M3 starts WITHOUT it (--face-mask-types box only, no occluder flag, xseg_1 not needed). M1 keeps the occlusion mask (skipped for now).
# SELFIE must be a P###_<label>.jpg|jpeg|png file (the PC upload gate decides which image may be uploaded at all). The input hash record
# $LAB/movie/expected_sha256.txt (LF line endings, written by the PC upload script) must list the image and the cut. The model xseg_1 must ALREADY be on
# the Pod: this script never lets FaceFusion download one (exit 3). DRY_RUN=1 prints the exact command and exits.
# Output: $LAB/out_movie/<RUN>_<selfie stem>.mp4 ; metrics: $LAB/logs_movie/metrics_<name>.csv. Never overwrites, never deletes.
# The command runs under `timeout --signal=TERM --kill-after=10 $RENDER_TIMEOUT` (default 240 s, 1-600); a render that times out or fails is RENAMED to *.partial.
RUN=$1
[ -n "$RUN" ] || { echo "usage: SELFIE=<file> run_movie.sh <M1|M2|M3|Q1|D1>"; exit 2; }
LAB=${LAB:-/workspace/lab}; FF=${FF:-/workspace/facefusion}; VENV=${VENV:-/workspace/ffenv}
MODELS=${MODELS_DIR:-$FF/.assets/models}
SELFIE=${SELFIE:?SELFIE is not set}
case "$RUN" in
  M1) SEG=M1_dangal_seg5.0-9.9.mp4; OCC=1 ;;
  M2) SEG=M2_nana_seg0.0-5.4.mp4; OCC=1 ;;
  M3) SEG=M3_ironman_seg0.6-5.2_sq496.mp4; OCC=0 ;;
  Q1) SEG=$QUICK_TEMPLATE; OCC=${QUICK_OCC:-0}
      [[ "$SEG" =~ ^[A-Za-z0-9_.-]+\.mp4$ ]] && [[ "$SEG" != .* ]] || { echo "REFUSED: QUICK_TEMPLATE '$SEG' is not a plain .mp4 file name (letters, digits, . _ - only)."; exit 2; }
      case "$OCC" in 0|1) ;; *) echo "REFUSED: QUICK_OCC must be 0 or 1, got '$OCC'."; exit 2 ;; esac ;;
  D1) SEG=$QUICK_TEMPLATE; OCC=${QUICK_OCC:-0}
      [[ "$SEG" =~ ^[A-Za-z0-9_.-]+\.mp4$ ]] && [[ "$SEG" != .* ]] || { echo "REFUSED: QUICK_TEMPLATE '$SEG' is not a plain .mp4 file name (letters, digits, . _ - only)."; exit 2; }
      case "$OCC" in 0|1) ;; *) echo "REFUSED: QUICK_OCC must be 0 or 1, got '$OCC'."; exit 2 ;; esac ;;
  *) echo "REFUSED: '$RUN' is not one of M1, M2, M3, Q1, D1."; exit 2 ;;
esac
if [ "$RUN" = D1 ]; then
  [ -n "$SELFIE2" ] || { echo "REFUSED: SELFIE2 is not set (the photo of the second person; D1 needs two different images)."; exit 2; }
  [[ "$SELFIE2" =~ ^P[0-9]{3}_[A-Za-z0-9]+\.(jpg|jpeg|png)$ ]] || { echo "REFUSED: '$SELFIE2' is not a participant-style file (P###_<label>.jpg|jpeg|png)."; exit 2; }
  [ "$SELFIE2" != "$SELFIE" ] || { echo "REFUSED: SELFIE2 is the same file as SELFIE; a two-person render needs two different photos."; exit 2; }
  DORD1=${DUO_ORDER1:-left-right}; DORD2=${DUO_ORDER2:-left-right}; DPOS1=${DUO_POS1:-0}; DPOS2=${DUO_POS2:-1}; DFRAME=${DUO_FRAME:-0}; DDIST=${DUO_DIST:-0.3}
  for od in "$DORD1" "$DORD2"; do case "$od" in left-right|right-left|top-bottom|bottom-top|small-large|large-small|best-worst|worst-best) ;; *) echo "REFUSED: face order '$od' is not one FaceFusion knows."; exit 2 ;; esac; done
  for ps in "$DPOS1" "$DPOS2"; do [[ "$ps" =~ ^[0-9]$ ]] || { echo "REFUSED: face position '$ps' must be a single digit 0-9."; exit 2; }; done
  [[ "$DFRAME" =~ ^[0-9]{1,6}$ ]] && [ "$DFRAME" -le 100000 ] || { echo "REFUSED: DUO_FRAME '$DFRAME' must be a whole number 0-100000."; exit 2; }
  [[ "$DDIST" =~ ^(0(\.[0-9]{1,3})?|1(\.0{1,3})?)$ ]] || { echo "REFUSED: DUO_DIST '$DDIST' must be between 0 and 1."; exit 2; }
  [ "$DORD1/$DPOS1" != "$DORD2/$DPOS2" ] || { echo "REFUSED: both dancers use the same slot ($DORD1, position $DPOS1)."; exit 2; }
elif [ -n "$SELFIE2" ]; then echo "REFUSED: SELFIE2 is only for the two-person run D1."; exit 2
fi
[[ "$SELFIE" =~ ^P[0-9]{3}_[A-Za-z0-9]+\.(jpg|jpeg|png)$ ]] || { echo "REFUSED: '$SELFIE' is not a participant-style file (P###_<label>.jpg|jpeg|png)."; exit 2; }
TMO=${RENDER_TIMEOUT:-240}
case "$TMO" in ''|*[!0-9]*) echo "REFUSED: RENDER_TIMEOUT must be whole seconds, got '$TMO'."; exit 2 ;; esac
if [ "$TMO" -lt 1 ] || [ "$TMO" -gt 600 ]; then echo "REFUSED: RENDER_TIMEOUT must be between 1 and 600 seconds, got $TMO."; exit 2; fi

OUTD=$LAB/out_movie; LOGD=$LAB/logs_movie
NAME=${RUN}_${SELFIE%.*}; o=$OUTD/${NAME}.mp4
CMD=(python facefusion.py headless-run -s "$LAB/selfies/$SELFIE" -t "$LAB/templates/$SEG" -o "$o" --processors face_swapper --face-swapper-model hyperswap_1a_256
     --face-selector-mode one --face-selector-order large-small --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90)
if [ "$OCC" = 1 ]; then CMD+=(--face-mask-types box occlusion --face-occluder-model xseg_1); else CMD+=(--face-mask-types box); fi
# ---- D1: two passes, one command per dancer (the same tokens as worker/runner.py build_duo_commands: only the face-selection flags differ from the one-person command)
duo_cmd() {   # duo_cmd <array name> <source> <template/input video> <output> <order> <position>: fills the named array
  local -n _c=$1
  _c=(python facefusion.py headless-run -s "$2" -t "$3" -o "$4" --processors face_swapper --face-swapper-model hyperswap_1a_256
      --face-selector-mode reference --face-selector-order "$5" --reference-face-position "$6" --reference-frame-number "$DFRAME" --reference-face-distance "$DDIST"
      --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90)
  if [ "$OCC" = 1 ]; then _c+=(--face-mask-types box occlusion --face-occluder-model xseg_1); else _c+=(--face-mask-types box); fi
}
if [ "$RUN" = D1 ]; then
  P1=$OUTD/pass1/${NAME}_pass1.mp4
  duo_cmd CMD1 "$LAB/selfies/$SELFIE" "$LAB/templates/$SEG" "$P1" "$DORD1" "$DPOS1"
  duo_cmd CMD2 "$LAB/selfies/$SELFIE2" "$P1" "$o" "$DORD2" "$DPOS2"
fi
if [ -n "$DRY_RUN" ]; then
  if [ "$RUN" = D1 ]; then echo "cd $FF && ${CMD1[*]}"; echo "cd $FF && ${CMD2[*]}"; else echo "cd $FF && ${CMD[*]}"; fi
  echo "# would run under: timeout --signal=TERM --kill-after=10 ${TMO}" >&2; exit 0; fi

# ---- inputs, hash record, model
for f in "$LAB/selfies/$SELFIE" "$LAB/templates/$SEG"; do [ -f "$f" ] || { echo "MISSING INPUT: $f"; exit 3; }; done
if [ "$RUN" = D1 ]; then [ -f "$LAB/selfies/$SELFIE2" ] || { echo "MISSING INPUT: $LAB/selfies/$SELFIE2"; exit 3; }; fi
REC=$LAB/movie/expected_sha256.txt
[ -f "$REC" ] || { echo "REFUSED: $REC (input hash record) is missing"; exit 3; }
grep -q $'\r' "$REC" && { echo "REFUSED: $REC has CR (Windows) line endings; re-upload it with LF endings"; exit 3; }
check_hash() {   # check_hash <file name> <full path>: must equal the hash recorded by the PC upload script
  local want have
  want=$(awk -v n="$1" '$2==n {print $1}' "$REC" | head -1); have=$(sha256sum "$2" | awk '{print $1}')
  [ -n "$want" ] && [ "$want" = "$have" ] || { echo "REFUSED: $1 does not match its recorded SHA-256"; exit 3; }
}
check_hash "$SELFIE" "$LAB/selfies/$SELFIE"; check_hash "$SEG" "$LAB/templates/$SEG"
if [ "$RUN" = D1 ]; then
  check_hash "$SELFIE2" "$LAB/selfies/$SELFIE2"
  [ "$(sha256sum "$LAB/selfies/$SELFIE" | cut -d' ' -f1)" != "$(sha256sum "$LAB/selfies/$SELFIE2" | cut -d' ' -f1)" ] || { echo "REFUSED: the two photos are byte-identical; a two-person render needs two different people."; exit 3; }
fi
[ "$OCC" = 1 ] && for ext in onnx hash; do [ -f "$MODELS/xseg_1.$ext" ] || { echo "REFUSED: required model xseg_1.$ext is not on the Pod (fetch and verify it first; FaceFusion must not download it by itself)"; exit 3; }; done
[ -f "$VENV/bin/activate" ] && [ -f "$FF/facefusion.py" ] || { echo "FaceFusion or venv missing (rebuild needs the user's approval)"; exit 3; }
source "$VENV/bin/activate"; cd "$FF" || exit 3
mkdir -p "$OUTD" "$LOGD"
if [ -f "$o" ]; then echo "SKIP (output exists): $o"; exit 0; fi

if [ "$RUN" = D1 ]; then
  [ ! -e "$P1" ] || { echo "REFUSED: the intermediate video exists already: $P1 (never overwritten; move it away first)"; exit 3; }
  mkdir -p "$OUTD/pass1"
  G=$LOGD/gpu_${NAME}.txt
  { echo "pass 1: ${CMD1[*]}"; echo "pass 2: ${CMD2[*]}"; echo "# both under one budget: timeout --signal=TERM --kill-after=10 ${TMO} (pass 2 gets what pass 1 left)"; } > "$LOGD/cmd_${NAME}.txt"
  nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader,nounits -lms 500 > "$G" 9>&- &
  GP=$!
  t0=$(date -u +%FT%TZ); s=$(date +%s%N); rc=0; failpass=0
  timeout --signal=TERM --kill-after=10 "$TMO" "${CMD1[@]}" > "$LOGD/log_${NAME}_pass1.txt" 2>&1; rc=$?
  if [ "$rc" = 0 ] && [ -f "$P1" ]; then
    left=$(( TMO - (($(date +%s%N) - s) / 1000000000) ))
    if [ "$left" -lt 1 ]; then rc=124; failpass=2
    else timeout --signal=TERM --kill-after=10 "$left" "${CMD2[@]}" > "$LOGD/log_${NAME}_pass2.txt" 2>&1; rc=$?; [ "$rc" = 0 ] || failpass=2; fi
  else failpass=1; [ "$rc" = 0 ] && rc=1; fi
  e=$(date +%s%N); t1=$(date -u +%FT%TZ); kill $GP 2>/dev/null
  ms=$(( (e - s) / 1000000 ))
  p=$(cat "$LOGD/log_${NAME}_pass1.txt" "$LOGD/log_${NAME}_pass2.txt" 2>/dev/null | tr '' '
' | grep -o 'succeeded in [0-9.]* seconds' | grep -o '[0-9.]*' | awk '{t+=$1; n++} END {if (n) printf "%.2f", t}')
  maxmem=$(sort -t, -k1 -n "$G" | tail -1 | cut -d, -f1); maxutil=$(sort -t, -k2 -n "$G" | tail -1 | cut -d, -f2)
  if [ "$rc" = "124" ] || [ "$rc" = "137" ]; then st=TIMEOUT
  elif [ "$rc" = "0" ] && [ -f "$o" ]; then st=OK
  else st=FAIL; fi
  if [ "$st" != "OK" ]; then
    [ -f "$o" ] && mv -n "$o" "${o%.mp4}.${st}.$(date -u +%H%M%S).partial" 2>/dev/null
    [ -f "$P1" ] && mv -n "$P1" "${P1%.mp4}.${st}.$(date -u +%H%M%S).partial" 2>/dev/null
    echo "D1 stopped in pass $failpass (see log_${NAME}_pass$failpass.txt)"
  fi
  if [ "$st" = "OK" ]; then sz=$(stat -c%s "$o"); sha=$(sha256sum "$o" | cut -d' ' -f1); else sz=0; sha=NA; fi
  # same 13 columns as the one-person runs; the selfie column names both photos, seconds_processing_logged is the SUM of both passes
  echo "${RUN},${SELFIE}+${SELFIE2},${SEG},${t0},${t1},$(( ms / 1000 )).$(( (ms % 1000) / 100 )),${p:-NA},$sz,${maxmem// /},${maxutil// /},${rc},${st},${sha}" > "$LOGD/metrics_${NAME}.csv"
  cat "$LOGD/metrics_${NAME}.csv"
  case "$st" in OK) exit 0 ;; TIMEOUT) echo "TIMEOUT: the two-pass render was killed after ${TMO}s in total"; exit 124 ;; *) exit 1 ;; esac
fi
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
