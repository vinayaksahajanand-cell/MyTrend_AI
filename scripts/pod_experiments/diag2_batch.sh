#!/usr/bin/env bash
# Distortion-diagnosis batch (docs/DIAG2_EXPERIMENT_PLAN.md). NOT RUN YET: building and fake-testing only.
# Run ON THE POD after upload and model fetch, detached, with >> so a second launch cannot truncate the first log:
#   EXPECTED_POD_ID=<id the owner approved> SELFIE=<P###_label.jpg> SEG=male02_1080.mp4 RUNS="Y1 Y2 Y3" [DEPLOY_EPOCH=<unix seconds of Deploy>] \
#   nohup bash /workspace/lab/diag2_batch.sh >> /workspace/lab/logs_diag2_batch.txt 2>&1 < /dev/null &
# RUNS is MANDATORY (no default; unset, empty or blank aborts with exit 2 before anything is written): the runs the owner approved.
# FINAL STATUS (last log line and the only content of $LAB/logs_diag2/batch_status.txt when finished):
#   DIAG2_BATCH_SUCCESS runs_succeeded=N of N                 only when every requested run is OK, hashes listed, no model was fetched by FaceFusion
#   DIAG2_BATCH_ABORTED runs_succeeded=N of M reason="..."    on ANY failure, timeout, time-guard stop, lock conflict, identity or model problem
# Guards: EXPECTED_POD_ID has NO default; one batch at a time (flock); every model in the uploaded manifest must already be on the Pod and
# verify by SHA-256 and CRC (this script downloads nothing); the models every requested run needs (xseg_1 always, gfpgan_1.4 except for Y2)
# must be covered by that manifest; the input hash record must have LF endings; per-run timeout (first 300 s, then 240 s, never beyond the hard stop);
# clock guards (seconds since Deploy via DEPLOY_EPOCH, else container uptime): no new run after NO_NEW_RUN_AFTER_S (840 = T+14 min),
# everything stops at HARD_STOP_S (1080 = T+18 min); abort on the first failed run; FaceFusion downloading a model by itself aborts.
# Installs nothing, deletes nothing, never touches a Pod setting.
LAB=${LAB:-/workspace/lab}; FF=${FF:-/workspace/facefusion}; VENV=${VENV:-/workspace/ffenv}; export LAB FF VENV
MODELS=${MODELS_DIR:-$FF/.assets/models}; export MODELS_DIR=$MODELS
RUNS=${RUNS-}   # NO default: the owner's approval names the runs, so the caller must name them too (checked below)
FIRST_TIMEOUT=${FIRST_TIMEOUT:-300}; NEXT_TIMEOUT=${NEXT_TIMEOUT:-240}
NO_NEW_RUN_AFTER_S=${NO_NEW_RUN_AFTER_S:-840}; HARD_STOP_S=${HARD_STOP_S:-1080}
TOTAL=$(echo $RUNS | wc -w); OK_COUNT=0; ABORT_REASON=""; LOCK_HELD=0; STATUS_PRINTED=0
record_status() { [ "$LOCK_HELD" = "1" ] && echo "$1" > "$LAB/logs_diag2/batch_status.txt"; return 0; }
abort_batch() { STATUS_PRINTED=1; local l="DIAG2_BATCH_ABORTED runs_succeeded=$OK_COUNT of $TOTAL reason=\"$1\""; echo "$l"; record_status "$l"; exit "${2:-1}"; }
trap 'echo "signal received"; exit 143' INT TERM HUP
trap '[ "$STATUS_PRINTED" = "1" ] || { l="DIAG2_BATCH_ABORTED runs_succeeded=$OK_COUNT of $TOTAL reason=\"script ended unexpectedly\""; echo "$l"; record_status "$l"; }' EXIT
uptime_s() {
  if [ -n "$FAKE_UPTIME" ]; then echo "$FAKE_UPTIME"; elif [ -n "$DEPLOY_EPOCH" ]; then echo $(( $(date +%s) - DEPLOY_EPOCH )); else ps -o etimes= -p 1 2>/dev/null | tr -d ' '; fi
}
needs_for() { case "$1" in Y2) echo "xseg_1" ;; *) echo "gfpgan_1.4 xseg_1" ;; esac; }

# ---- argument checks (before anything is written)
[ -n "$EXPECTED_POD_ID" ] || abort_batch "EXPECTED_POD_ID is not set (the owner's approval must name the Pod)" 4
[ -n "${RUNS//[[:space:]]/}" ] || abort_batch "RUNS is not set or is empty: there is no default; name exactly the runs the owner approved (for example RUNS=\"Y1 Y2 Y3\")" 2
[ -n "$SELFIE" ] || abort_batch "SELFIE is not set" 2
[[ "$SELFIE" =~ ^P[0-9]{3}_[A-Za-z0-9]+\.(jpg|jpeg|png)$ ]] || abort_batch "source '$SELFIE' is not a participant-style file (P###_<label>.jpg|jpeg|png)" 2
STEM=${SEG%.mp4}
[ "$STEM" = "male02_1080" ] || abort_batch "SEG '$SEG' is not the approved diagnosis template (male02_1080.mp4)" 2
seen=" "; for r in $RUNS; do
  case "$r" in Y0|Y1|Y2|Y3) ;; *) abort_batch "'$r' is not an approved run id (Y0, Y1, Y2, Y3)" 2 ;; esac
  case "$seen" in *" $r "*) abort_batch "run $r is listed twice" 2 ;; esac; seen="$seen$r "
done
[ "$TOTAL" -ge 1 ] || abort_batch "RUNS is empty" 2

# ---- one batch at a time: take the lock BEFORE writing anything
mkdir -p "$LAB"
command -v flock >/dev/null 2>&1 || abort_batch "flock is not available; refusing to run without the batch lock" 5
exec 9>"${LOCKFILE:-$LAB/.diag2_batch.lock}" || abort_batch "cannot open the lock file" 5
flock -n 9 || abort_batch "another diagnosis batch holds the lock; no run was started" 5
LOCK_HELD=1
mkdir -p "$LAB/out_diag2" "$LAB/logs_diag2"; LOGD=$LAB/logs_diag2
echo "DIAG2_BATCH_RUNNING since $(date -u +%FT%TZ)" > "$LOGD/batch_status.txt"
T0=$(date +%s); echo "== DIAG BATCH START $(date -u +%FT%TZ), runs: $RUNS, source: $SELFIE =="

echo "== Pod identity =="
bash "$LAB/pod_identity.sh" | tee "$LOGD/pod_identity.txt"
pid=$(grep '^POD_ID=' "$LOGD/pod_identity.txt" | cut -d= -f2-)
[ "$pid" = "$EXPECTED_POD_ID" ] || { echo "ABORT: Pod id is '$pid', expected '$EXPECTED_POD_ID'. Nothing was run."; abort_batch "Pod id is '$pid', expected '$EXPECTED_POD_ID'" 4; }

echo "== pre-flight (read-only) =="
bash "$LAB/verify_pod.sh" 2>&1 | tee "$LOGD/preflight.txt" | head -40
{ [ -f "$FF/facefusion.py" ] && [ -f "$VENV/bin/activate" ]; } || abort_batch "FaceFusion is not installed on this Pod" 3
for f in templates/$SEG selfies/$SELFIE diag2/expected_sha256.txt diag2/MANIFEST.sha256 diag2/MANIFEST.crc; do [ -f "$LAB/$f" ] || abort_batch "missing input $LAB/$f" 3; done
grep -q $'\r' "$LAB/diag2/expected_sha256.txt" && abort_batch "the input hash record has CR (Windows) line endings; re-upload it with LF endings" 3
for f in $SELFIE $SEG; do grep -q " $f\$" "$LAB/diag2/expected_sha256.txt" || abort_batch "$f is not in the recorded input hashes" 3; done

echo "== models: all must be present and verified BEFORE any render (this script downloads nothing) =="
( cd "$MODELS" 2>/dev/null && sha256sum -c "$LAB/diag2/MANIFEST.sha256" > "$LOGD/models_sha256_check.txt" 2>&1 ) || abort_batch "a model is missing or fails the SHA-256 check (see models_sha256_check.txt); fetch and verify the models first" 8
while read -r crc file; do [ -n "$file" ] || continue
  [ "$(tr -d '\n' < "$MODELS/${file%.onnx}.hash" 2>/dev/null)" = "$crc" ] || abort_batch "CRC (.hash) mismatch or missing for $file" 8
done < "$LAB/diag2/MANIFEST.crc"
for r in $RUNS; do for m in $(needs_for "$r"); do grep -q " $m.onnx\$" "$LAB/diag2/MANIFEST.sha256" || abort_batch "the model $m needed by $r is not covered by the verified manifest" 8; done; done
echo "models verified: $(grep -c onnx "$LAB/diag2/MANIFEST.sha256") files (SHA-256 and CRC)"
bash "$LAB/model_manifest.sh" > "$LOGD/models_before.txt"

i=0
for r in $RUNS; do
  i=$((i + 1)); up=$(uptime_s); up=${up:-0}
  if [ "$up" -ge "$HARD_STOP_S" ]; then ABORT_REASON="hard stop: clock ${up}s is at the ${HARD_STOP_S}s limit before run $r"; echo "ABORT (hard stop)"; break; fi
  if [ "$up" -gt "$NO_NEW_RUN_AFTER_S" ]; then ABORT_REASON="time guard: clock ${up}s is past ${NO_NEW_RUN_AFTER_S}s, run $r not started"; echo "ABORT (time guard)"; break; fi
  if [ "$i" -eq 1 ]; then t=$FIRST_TIMEOUT; else t=$NEXT_TIMEOUT; fi
  rem=$(( HARD_STOP_S - up ))
  if [ "$rem" -lt 20 ]; then ABORT_REASON="only ${rem}s left before the hard stop, run $r not started"; echo "ABORT (no time left)"; break; fi
  [ "$t" -gt "$rem" ] && t=$rem
  echo "== run $i of $TOTAL: $r  (clock ${up}s, timeout ${t}s) =="
  RENDER_TIMEOUT="$t" SELFIE="$SELFIE" SEG="$SEG" bash "$LAB/run_diag2.sh" "$r"; rrc=$?
  name="${r}_${SELFIE%.*}_${STEM}"
  mst=$(awk -F, 'NR==1 {print $11 "," $12}' "$LOGD/metrics_${name}.csv" 2>/dev/null)
  if [ "$rrc" -eq 124 ]; then ABORT_REASON="run $r timed out after ${t}s"; echo "ABORT: $r TIMED OUT after ${t}s"; break
  elif [ "$rrc" -ne 0 ]; then ABORT_REASON="run $r failed with exit code $rrc"; echo "ABORT: run $r failed"; break
  elif [ "$mst" != "0,OK" ]; then ABORT_REASON="run $r has no OK metrics row"; echo "ABORT: run $r left no OK metrics row"; break; fi
  OK_COUNT=$((OK_COUNT + 1))
done

SHA=1 bash "$LAB/model_manifest.sh" > "$LOGD/models_after.txt"
comm -13 <(cut -d'|' -f1 "$LOGD/models_before.txt" | sort) <(cut -d'|' -f1 "$LOGD/models_after.txt" | sort) > "$LOGD/models_downloaded_this_session.txt"
{ echo "run,selfie,segment,start_utc,end_utc,seconds_total,seconds_processing_logged,output_bytes,gpu_mem_peak_mib,gpu_util_peak_pct,rc,status,sha256"
  cat "$LOGD"/metrics_*.csv 2>/dev/null | sort -t, -k4,4; } > "$LOGD/metrics_ALL.csv"
cat "$LOGD/metrics_ALL.csv"
( cd "$LAB/out_diag2" && sha256sum *.mp4 > "$LOGD/outputs_sha256.txt" 2>/dev/null ); cat "$LOGD/outputs_sha256.txt"
echo "== DIAG BATCH WRAP-UP COMPLETE $(date -u +%FT%TZ), elapsed $(( $(date +%s) - T0 ))s (the final status line follows) =="
grep -q . "$LOGD/models_downloaded_this_session.txt" && [ -z "$ABORT_REASON" ] && ABORT_REASON="FaceFusion downloaded model files by itself: $(tr '\n' ' ' < "$LOGD/models_downloaded_this_session.txt")"
ok_rows=$(awk -F, 'NR>1 && $11=="0" && $12=="OK"' "$LOGD/metrics_ALL.csv" | wc -l); n_sha=$(grep -c '\.mp4$' "$LOGD/outputs_sha256.txt" 2>/dev/null)
if [ -z "$ABORT_REASON" ] && [ "$OK_COUNT" -eq "$TOTAL" ] && [ "${ok_rows:-0}" -eq "$TOTAL" ] && [ "${n_sha:-0}" -eq "$TOTAL" ]; then
  STATUS_PRINTED=1; l="DIAG2_BATCH_SUCCESS runs_succeeded=$OK_COUNT of $TOTAL"; echo "$l"; record_status "$l"; exit 0
fi
[ -z "$ABORT_REASON" ] && ABORT_REASON="not all runs are confirmed OK (loop=$OK_COUNT, OK rows=${ok_rows:-0}, checksums=${n_sha:-0})"
abort_batch "$ABORT_REASON" 1
