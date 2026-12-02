#!/usr/bin/env bash
# extra1 batch: the three approved private-test operations ONLY (DETECT, A, B). See CLAUDE.md "Private Technical Evaluation Exception (extra1)".
# Run ON THE POD after upload:   EXPECTED_POD_ID=<id the owner approved> nohup bash /workspace/lab/extra1_batch.sh >> /workspace/lab/logs_extra1_batch.txt 2>&1 &
# EXPECTED_POD_ID has NO default: the owner's approval of this session names the Pod, and the batch refuses to run without it.
# Final line (also in $LAB/logs_extra1/batch_status.txt): EXTRA1_BATCH_SUCCESS ops_succeeded=3 of 3  |  EXTRA1_BATCH_ABORTED ops_succeeded=N of 3 reason="..."
# Guards: flock (one batch at a time), Pod id check, per-operation timeout (first 420 s, then 240 s), 10-minute time guard,
# abort on the first failed or timed-out operation. Installs nothing, deletes nothing, never touches any Pod setting.
LAB=${LAB:-/workspace/lab}; FF=${FF:-/workspace/facefusion}; VENV=${VENV:-/workspace/ffenv}
export LAB FF VENV
MAX_BATCH_SECONDS=${MAX_BATCH_SECONDS:-600}
FIRST_TIMEOUT=${FIRST_TIMEOUT:-420}; NEXT_TIMEOUT=${NEXT_TIMEOUT:-240}
TOTAL=3; OK_COUNT=0; ABORT_REASON=""; LOCK_HELD=0; STATUS_PRINTED=0
record_status() { [ "$LOCK_HELD" = "1" ] && echo "$1" > "$LAB/logs_extra1/batch_status.txt"; return 0; }
abort_batch() { STATUS_PRINTED=1; local line="EXTRA1_BATCH_ABORTED ops_succeeded=$OK_COUNT of $TOTAL reason=\"$1\""; echo "$line"; record_status "$line"; exit "${2:-1}"; }
trap 'echo "signal received"; exit 143' INT TERM HUP
trap '[ "$STATUS_PRINTED" = "1" ] || { l="EXTRA1_BATCH_ABORTED ops_succeeded=$OK_COUNT of $TOTAL reason=\"script ended unexpectedly\""; echo "$l"; record_status "$l"; }' EXIT

[ -n "$EXPECTED_POD_ID" ] || abort_batch "EXPECTED_POD_ID is not set (the owner's approval must name the Pod)" 4
mkdir -p "$LAB"
command -v flock >/dev/null 2>&1 || abort_batch "flock is not available" 5
exec 9>"$LAB/.extra1_batch.lock" || abort_batch "cannot open the lock file" 5
flock -n 9 || abort_batch "another extra1 batch holds the lock; nothing was started" 5
LOCK_HELD=1
mkdir -p "$LAB/out_extra1" "$LAB/logs_extra1"
echo "EXTRA1_BATCH_RUNNING since $(date -u +%FT%TZ)" > "$LAB/logs_extra1/batch_status.txt"
T0=$(date +%s); echo "== EXTRA1 START $(date -u +%FT%TZ) =="

bash "$LAB/pod_identity.sh" | tee "$LAB/logs_extra1/pod_identity.txt"
pid=$(grep '^POD_ID=' "$LAB/logs_extra1/pod_identity.txt" | cut -d= -f2-)
[ "$pid" = "$EXPECTED_POD_ID" ] || { echo "ABORT: Pod id '$pid' is not '$EXPECTED_POD_ID'. Nothing was run."; abort_batch "Pod id is '$pid', expected '$EXPECTED_POD_ID'" 4; }
bash "$LAB/verify_pod.sh" 2>&1 | tee "$LAB/logs_extra1/preflight.txt" | head -40
for f in extra1/deseart_car_sample.mp4 extra1/img_rohit.jpg extra1/img_Virat_Kohli.jpg extra1/expected_sha256.txt; do
  [ -f "$LAB/$f" ] || abort_batch "missing input $LAB/$f" 3
done
{ [ -f "$FF/facefusion.py" ] && [ -f "$VENV/bin/activate" ]; } || abort_batch "FaceFusion is not installed (a rebuild needs the owner's approval)" 3
( cd "$LAB/extra1" && sha256sum -c expected_sha256.txt >/dev/null 2>&1 ) || abort_batch "an input file does not match its authorized SHA-256" 3
bash "$LAB/model_manifest.sh" > "$LAB/logs_extra1/models_before.txt"

i=0
for op in DETECT A B; do
  i=$((i + 1)); el=$(( $(date +%s) - T0 ))
  if [ "$el" -gt "$MAX_BATCH_SECONDS" ]; then ABORT_REASON="time guard: ${el}s elapsed before operation $i"; echo "ABORT (time guard)"; break; fi
  if [ "$i" -eq 1 ]; then t=$FIRST_TIMEOUT; else t=$NEXT_TIMEOUT; fi
  echo "== operation $i of 3: $op (elapsed ${el}s, timeout ${t}s) =="
  RENDER_TIMEOUT="$t" bash "$LAB/run_extra1.sh" "$op"; rrc=$?
  mst=$(awk -F, 'NR==1 {print $9 "," $10}' "$LAB/logs_extra1/metrics_${op}.csv" 2>/dev/null)
  if [ "$rrc" -eq 124 ]; then ABORT_REASON="operation $i ($op) timed out after ${t}s"; break
  elif [ "$rrc" -ne 0 ]; then ABORT_REASON="operation $i ($op) failed with exit code $rrc"; break
  elif [ "$mst" != "0,OK" ]; then ABORT_REASON="operation $i ($op) has no OK metrics row"; break; fi
  OK_COUNT=$((OK_COUNT + 1))
done

SHA=1 bash "$LAB/model_manifest.sh" > "$LAB/logs_extra1/models_after.txt"
comm -13 <(cut -d'|' -f1 "$LAB/logs_extra1/models_before.txt" | sort) <(cut -d'|' -f1 "$LAB/logs_extra1/models_after.txt" | sort) > "$LAB/logs_extra1/models_downloaded_this_session.txt"
{ echo "op,start_utc,end_utc,seconds_total,seconds_processing_logged,output_bytes,gpu_mem_peak_mib,gpu_util_peak_pct,rc,status,sha256"
  cat "$LAB"/logs_extra1/metrics_*.csv 2>/dev/null | sort -t, -k2,2; } > "$LAB/logs_extra1/metrics_ALL.csv"
cat "$LAB/logs_extra1/metrics_ALL.csv"
( cd "$LAB/out_extra1" && sha256sum PRIVATE_TEST_ONLY_*.mp4 > "$LAB/logs_extra1/outputs_sha256.txt" 2>/dev/null ); cat "$LAB/logs_extra1/outputs_sha256.txt"
echo "== EXTRA1 WRAP-UP COMPLETE $(date -u +%FT%TZ), elapsed $(( $(date +%s) - T0 ))s =="
ok_rows=$(awk -F, 'NR>1 && $9=="0" && $10=="OK"' "$LAB/logs_extra1/metrics_ALL.csv" | wc -l)
n_sha=$(grep -c '\.mp4$' "$LAB/logs_extra1/outputs_sha256.txt" 2>/dev/null)
if [ -z "$ABORT_REASON" ] && [ "$OK_COUNT" -eq "$TOTAL" ] && [ "${ok_rows:-0}" -eq "$TOTAL" ] && [ "${n_sha:-0}" -eq "$TOTAL" ]; then
  STATUS_PRINTED=1; line="EXTRA1_BATCH_SUCCESS ops_succeeded=$OK_COUNT of $TOTAL"; echo "$line"; record_status "$line"; exit 0
fi
[ -z "$ABORT_REASON" ] && ABORT_REASON="not all three operations are confirmed OK (loop=$OK_COUNT, rows=${ok_rows:-0}, checksums=${n_sha:-0})"
abort_batch "$ABORT_REASON" 1
