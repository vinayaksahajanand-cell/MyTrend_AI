#!/usr/bin/env bash
# Session 6 batch: the 8 approved renders ONLY (E1 occlusion mask + E3 pixel boost 512, each with its baseline).
# Run ON THE POD after upload, detached so an SSH drop does not stop it. Use >> (append) so that an accidental second
# launch cannot truncate the first batch's log:
#   nohup bash /workspace/lab/session6_batch.sh >> /workspace/lab/logs6_batch.txt 2>&1 &
# NOT in scope: E2 (expression restorer, LivePortrait), E4 (ghost_3_256), any other experiment.
#
# FINAL STATUS (last line of the log, and the only content of $LAB/logs6/batch_status.txt when finished):
#   SESSION6_BATCH_SUCCESS renders_succeeded=8 of 8
#       printed ONLY when all eight renders succeeded and the metrics and checksum lists confirm eight OK files.
#   SESSION6_BATCH_ABORTED renders_succeeded=N of 8 reason="..."
#       printed on ANY failure, per-render timeout, time-guard stop, lock conflict, Pod identity problem, missing input
#       or unexpected end. The earlier "finished" message, which was also printed after a failure, no longer exists.
#
# Guards: one batch at a time (flock lock, taken before anything is written); Pod id must match EXPECTED_POD_ID;
# per-render timeout (first render 420 s because it may download models, later renders 240 s); the batch time guard is
# checked before each render; abort on the first failed or timed-out render. Installs nothing; deletes nothing; does not
# start, stop or modify any Pod. FaceFusion itself auto-downloads its helper models on the first run on an empty Pod
# (see docs/MODEL_LICENSE_LEDGER.md manifest); this script downloads nothing by itself.
LAB=${LAB:-/workspace/lab}
FF=${FF:-/workspace/facefusion}
VENV=${VENV:-/workspace/ffenv}
export LAB FF VENV
EXPECTED_POD_ID=${EXPECTED_POD_ID:-ps5kgq72hxzyo1}
MAX_BATCH_SECONDS=${MAX_BATCH_SECONDS:-900}          # 15 min: no new render is started after this (the whole Pod budget is 30 min)
FIRST_RENDER_TIMEOUT=${FIRST_RENDER_TIMEOUT:-420}    # seconds, render 1 (may download models on an empty Pod)
RENDER_TIMEOUT=${RENDER_TIMEOUT:-240}                # seconds, renders 2-8 (passed to run6.sh per render, not exported)
TOTAL=8; OK_COUNT=0; ABORT_REASON=""; LOCK_HELD=0; STATUS_PRINTED=0

record_status() { [ "$LOCK_HELD" = "1" ] && echo "$1" > "$LAB/logs6/batch_status.txt"; return 0; }
abort_batch() {   # abort_batch "<reason>" <exit code>
  STATUS_PRINTED=1
  local line="SESSION6_BATCH_ABORTED renders_succeeded=$OK_COUNT of $TOTAL reason=\"$1\""
  echo "$line"; record_status "$line"; exit "${2:-1}"
}
trap 'echo "signal received"; exit 143' INT TERM HUP
trap '[ "$STATUS_PRINTED" = "1" ] || { l="SESSION6_BATCH_ABORTED renders_succeeded=$OK_COUNT of $TOTAL reason=\"script ended unexpectedly\""; echo "$l"; record_status "$l"; }' EXIT

# ---- one batch at a time: take the lock BEFORE writing anything (a second batch must not touch the first one's files)
mkdir -p "$LAB"
command -v flock >/dev/null 2>&1 || abort_batch "flock is not available; refusing to run without the batch lock" 5
LOCKFILE=${LOCKFILE:-$LAB/.session6_batch.lock}
exec 9>"$LOCKFILE" || abort_batch "cannot open the lock file $LOCKFILE" 5
flock -n 9 || abort_batch "another Session 6 batch holds the lock ($LOCKFILE); no render was started" 5
LOCK_HELD=1
mkdir -p "$LAB/out6" "$LAB/logs6"
echo "SESSION6_BATCH_RUNNING since $(date -u +%FT%TZ)" > "$LAB/logs6/batch_status.txt"
T0=$(date +%s)
echo "== SESSION 6 START $(date -u +%FT%TZ) =="

echo "== Pod identity =="
bash "$LAB/pod_identity.sh" | tee "$LAB/logs6/pod_identity.txt"
pid=$(grep '^POD_ID=' "$LAB/logs6/pod_identity.txt" | cut -d= -f2-)
if [ "$pid" != "$EXPECTED_POD_ID" ]; then
  if [ "$pid" = "unreadable" ] && [ "$ALLOW_UNVERIFIED_POD_ID" = "1" ]; then
    echo "WARNING: Pod id unreadable; continuing only because ALLOW_UNVERIFIED_POD_ID=1 (user confirmed the id in the RunPod console)"
  else
    echo "ABORT: Pod id is '$pid', expected '$EXPECTED_POD_ID'. Nothing was run."
    abort_batch "Pod id is '$pid', expected '$EXPECTED_POD_ID'" 4
  fi
fi

echo "== pre-flight (read-only) =="
bash "$LAB/verify_pod.sh" 2>&1 | tee "$LAB/logs6/preflight.txt" | head -60
for f in templates/male02_seg150-230_1080.mp4 templates/female02_seg030-095_1080.mp4 \
         selfies/selfie2.jpg selfies/selfie28.jpg selfies/selfie6.jpg selfies/selfie17.jpg; do
  [ -f "$LAB/$f" ] || { echo "ABORT: missing $LAB/$f"; abort_batch "missing input $LAB/$f" 3; }
done
if [ ! -f "$FF/facefusion.py" ] || [ ! -f "$VENV/bin/activate" ]; then
  echo "ABORT: FaceFusion is not installed on this Pod. The rebuild (scripts/pod_setup.sh) needs the user's separate approval."
  abort_batch "FaceFusion is not installed on this Pod" 3
fi
df -h /workspace | tail -1

echo "== model files before =="
bash "$LAB/model_manifest.sh" > "$LAB/logs6/models_before.txt"; cat "$LAB/logs6/models_before.txt"

# interleaved baseline/variant pairs; the FIRST render is cold (first-use model load): its timing is flagged in the report
RUNS=("2 male02_seg150-230_1080.mp4 B" "2 male02_seg150-230_1080.mp4 E1"
      "28 male02_seg150-230_1080.mp4 B" "28 male02_seg150-230_1080.mp4 E1"
      "6 female02_seg030-095_1080.mp4 B" "6 female02_seg030-095_1080.mp4 E3"
      "17 female02_seg030-095_1080.mp4 B" "17 female02_seg030-095_1080.mp4 E3")
i=0
for r in "${RUNS[@]}"; do
  i=$((i + 1))
  el=$(( $(date +%s) - T0 ))
  if [ "$el" -gt "$MAX_BATCH_SECONDS" ]; then
    ABORT_REASON="time guard: ${el}s elapsed (limit ${MAX_BATCH_SECONDS}s) before render $i"
    echo "ABORT (time guard): ${el}s elapsed, limit ${MAX_BATCH_SECONDS}s. Remaining renders NOT run."; break
  fi
  if [ "$i" -eq 1 ]; then t=$FIRST_RENDER_TIMEOUT; else t=$RENDER_TIMEOUT; fi
  echo "== render $i of 8: $r  (elapsed ${el}s, timeout ${t}s) =="
  set -- $r
  name="s${1}_${3}_${2%.mp4}"
  RENDER_TIMEOUT="$t" bash "$LAB/run6.sh" "$1" "$2" "$3"; rrc=$?
  mst=$(awk -F, 'NR==1 {print $11 "," $12}' "$LAB/logs6/metrics_s6_${name}.csv" 2>/dev/null)   # "rc,status" of this render
  if [ "$rrc" -eq 124 ]; then
    ABORT_REASON="render $i timed out after ${t}s ($name)"
    echo "ABORT: render $i TIMED OUT after ${t}s and was killed. Remaining renders NOT run."; break
  elif [ "$rrc" -ne 0 ]; then
    ABORT_REASON="render $i failed with exit code $rrc ($name)"
    echo "ABORT: render $i failed (see $LAB/logs6). Remaining renders NOT run."; break
  elif [ "$mst" != "0,OK" ]; then
    ABORT_REASON="render $i has no OK metrics row ($name)"
    echo "ABORT: render $i left no OK metrics row. Remaining renders NOT run."; break
  fi
  OK_COUNT=$((OK_COUNT + 1))
done

echo "== model files after =="
SHA=1 bash "$LAB/model_manifest.sh" > "$LAB/logs6/models_after.txt"; cat "$LAB/logs6/models_after.txt"
comm -13 <(cut -d'|' -f1 "$LAB/logs6/models_before.txt" | sort) <(cut -d'|' -f1 "$LAB/logs6/models_after.txt" | sort) \
  > "$LAB/logs6/models_downloaded_this_session.txt"
echo "== models downloaded during this session =="; cat "$LAB/logs6/models_downloaded_this_session.txt"

echo "== metrics =="
{ echo "variant,selfie,segment,start_utc,end_utc,seconds_total,seconds_processing_logged,output_bytes,gpu_mem_peak_mib,gpu_util_peak_pct,rc,status,sha256"
  cat "$LAB"/logs6/metrics_s6_s*.csv 2>/dev/null | sort -t, -k4,4; } > "$LAB/logs6/metrics_s6_ALL.csv"   # sorted by start time = run order
cat "$LAB/logs6/metrics_s6_ALL.csv"
( cd "$LAB/out6" && sha256sum *.mp4 > "$LAB/logs6/outputs_sha256.txt" 2>/dev/null ); cat "$LAB/logs6/outputs_sha256.txt"
ls -l "$LAB/out6"
echo "== SESSION 6 WRAP-UP COMPLETE $(date -u +%FT%TZ), elapsed $(( $(date +%s) - T0 ))s (the final status line follows) =="

# ---- final status: SUCCESS only if every check agrees that all eight renders are OK
ok_rows=$(awk -F, 'NR>1 && $11=="0" && $12=="OK"' "$LAB/logs6/metrics_s6_ALL.csv" | wc -l)
n_sha=$(grep -c '\.mp4$' "$LAB/logs6/outputs_sha256.txt" 2>/dev/null)
if [ -z "$ABORT_REASON" ] && [ "$OK_COUNT" -eq "$TOTAL" ] && [ "${ok_rows:-0}" -eq "$TOTAL" ] && [ "${n_sha:-0}" -eq "$TOTAL" ]; then
  STATUS_PRINTED=1
  line="SESSION6_BATCH_SUCCESS renders_succeeded=$OK_COUNT of $TOTAL"
  echo "$line"; record_status "$line"; exit 0
fi
[ -z "$ABORT_REASON" ] && ABORT_REASON="not all eight renders are confirmed OK (loop=$OK_COUNT, OK metrics rows=${ok_rows:-0}, output checksums=${n_sha:-0})"
abort_batch "$ABORT_REASON" 1
