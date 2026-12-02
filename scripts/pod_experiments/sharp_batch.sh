#!/usr/bin/env bash
# Sharpness test batch (docs/SHARPNESS_TEST_PLAN.md). NOT RUN YET: building and fake-testing only.
# Run ON THE POD after upload and model fetch, detached, with >> so a second launch cannot truncate the first log:
#   EXPECTED_POD_ID=<id the owner approved> SELFIES="P001_front.jpg P002_virat.jpg P003_rohit.jpg" SEG=male02_seg150-230_1080.mp4 RUNS="R0 R1 R6 R7" [DEPLOY_EPOCH=<unix seconds of Deploy>] \
#   (SELFIE=<one file> still works for a single source). Order is RUN-MAJOR: run 1 for every source, then run 2 for every source, and so on, so a clock stop leaves every source equally complete.
#   nohup bash /workspace/lab/sharp_batch.sh >> /workspace/lab/logs_sharp_batch.txt 2>&1 &
# RUNS (MANDATORY, no default; unset, empty or blank aborts with exit 2 before anything is written): space-separated run ids from the plan, exactly the
#   runs the owner approved (three-source session: "R0 R1 R6 R7"); O1 and O2 only when named here (O2 uses <segment>_small.mp4).
# FINAL STATUS (last log line and the only content of $LAB/logs_sharp/batch_status.txt when finished):
#   SHARP_BATCH_SUCCESS runs_succeeded=N of N                 only when every requested run is OK, hashes listed, no model was fetched by FaceFusion
#   SHARP_BATCH_ABORTED runs_succeeded=N of M reason="..."    on ANY failure, timeout, time-guard stop, lock conflict, identity or model problem
# Guards: EXPECTED_POD_ID has NO default; one batch at a time (flock); all models in the uploaded manifest must already be on the Pod and
# verify by SHA-256 and CRC (this script downloads nothing; a missing or wrong model aborts BEFORE any render); the enhancer of every
# requested run must be covered by that manifest; per-run timeout (first 420 s, then 240 s, never beyond the hard stop);
# clock guards (seconds since Deploy via DEPLOY_EPOCH, else container uptime): no new run after NO_NEW_RUN_AFTER_S (960 = T+16 min),
# optional runs only before OPTIONAL_BEFORE_S (840 = T+14), everything stops at HARD_STOP_S (1200 = T+20); abort on the first failed run;
# FaceFusion downloading any model file by itself is detected afterwards and aborts. Installs nothing, deletes nothing, never touches a Pod setting.
LAB=${LAB:-/workspace/lab}; FF=${FF:-/workspace/facefusion}; VENV=${VENV:-/workspace/ffenv}; export LAB FF VENV
MODELS=${MODELS_DIR:-$FF/.assets/models}; export MODELS_DIR=$MODELS
RUNS=${RUNS-}   # NO default: the owner's approval names the runs, so the caller must name them too (checked below)
FIRST_TIMEOUT=${FIRST_TIMEOUT:-420}; NEXT_TIMEOUT=${NEXT_TIMEOUT:-240}
NO_NEW_RUN_AFTER_S=${NO_NEW_RUN_AFTER_S:-960}; OPTIONAL_BEFORE_S=${OPTIONAL_BEFORE_S:-840}; HARD_STOP_S=${HARD_STOP_S:-1200}
SELFIES=${SELFIES:-$SELFIE}
TOTAL=$(( $(echo $RUNS | wc -w) * $(echo $SELFIES | wc -w) )); OK_COUNT=0; ABORT_REASON=""; LOCK_HELD=0; STATUS_PRINTED=0
record_status() { [ "$LOCK_HELD" = "1" ] && echo "$1" > "$LAB/logs_sharp/batch_status.txt"; return 0; }
abort_batch() { STATUS_PRINTED=1; local l="SHARP_BATCH_ABORTED runs_succeeded=$OK_COUNT of $TOTAL reason=\"$1\""; echo "$l"; record_status "$l"; exit "${2:-1}"; }
trap 'echo "signal received"; exit 143' INT TERM HUP
trap '[ "$STATUS_PRINTED" = "1" ] || { l="SHARP_BATCH_ABORTED runs_succeeded=$OK_COUNT of $TOTAL reason=\"script ended unexpectedly\""; echo "$l"; record_status "$l"; }' EXIT
uptime_s() {
  if [ -n "$FAKE_UPTIME" ]; then echo "$FAKE_UPTIME"; elif [ -n "$DEPLOY_EPOCH" ]; then echo $(( $(date +%s) - DEPLOY_EPOCH )); else ps -o etimes= -p 1 2>/dev/null | tr -d ' '; fi
}
enh_for() { case "$1" in R2) echo codeformer ;; R3) echo gpen_bfr_512 ;; R4) echo gpen_bfr_1024 ;; R5) echo restoreformer_plus_plus ;; *) echo gfpgan_1.4 ;; esac; }

# ---- argument checks (before anything is written)
[ -n "$EXPECTED_POD_ID" ] || abort_batch "EXPECTED_POD_ID is not set (the owner's approval must name the Pod)" 4
[ -n "${RUNS//[[:space:]]/}" ] || abort_batch "RUNS is not set or is empty: there is no default; name exactly the runs the owner approved (three-source session: RUNS=\"R0 R1 R6 R7\")" 2
[ -n "$SELFIES" ] || abort_batch "neither SELFIES nor SELFIE is set" 2
seen_s=" "; for s in $SELFIES; do
  [[ "$s" =~ ^P[0-9]{3}_[A-Za-z0-9]+\.(jpg|jpeg|png)$ ]] || abort_batch "source '$s' is not a participant-style file (P###_<label>.jpg|jpeg|png)" 2
  case "$seen_s" in *" $s "*) abort_batch "source $s is listed twice" 2 ;; esac; seen_s="$seen_s$s "
done
STEM=${SEG%.mp4}
case "$STEM" in male02_seg150-230_1080|female02_seg030-095_1080) ;; *) abort_batch "SEG '$SEG' is not an approved base segment (the _small copy is derived automatically for O2)" 2 ;; esac
seen=" "; for r in $RUNS; do
  case "$r" in R0|R1|R2|R3|R4|R5|R6|R7|O1|O2) ;; *) abort_batch "'$r' is not an approved run id" 2 ;; esac
  case "$seen" in *" $r "*) abort_batch "run $r is listed twice" 2 ;; esac; seen="$seen$r "
done
[ "$TOTAL" -ge 1 ] || abort_batch "RUNS is empty" 2

# ---- one batch at a time: take the lock BEFORE writing anything
mkdir -p "$LAB"
command -v flock >/dev/null 2>&1 || abort_batch "flock is not available; refusing to run without the batch lock" 5
exec 9>"${LOCKFILE:-$LAB/.sharp_batch.lock}" || abort_batch "cannot open the lock file" 5
flock -n 9 || abort_batch "another sharpness batch holds the lock; no run was started" 5
LOCK_HELD=1
mkdir -p "$LAB/out_sharp" "$LAB/logs_sharp"; LOGD=$LAB/logs_sharp
echo "SHARP_BATCH_RUNNING since $(date -u +%FT%TZ)" > "$LOGD/batch_status.txt"
T0=$(date +%s); echo "== SHARP BATCH START $(date -u +%FT%TZ), runs: $RUNS, sources: $SELFIES =="

echo "== Pod identity =="
bash "$LAB/pod_identity.sh" | tee "$LOGD/pod_identity.txt"
pid=$(grep '^POD_ID=' "$LOGD/pod_identity.txt" | cut -d= -f2-)
[ "$pid" = "$EXPECTED_POD_ID" ] || { echo "ABORT: Pod id is '$pid', expected '$EXPECTED_POD_ID'. Nothing was run."; abort_batch "Pod id is '$pid', expected '$EXPECTED_POD_ID'" 4; }

echo "== pre-flight (read-only) =="
bash "$LAB/verify_pod.sh" 2>&1 | tee "$LOGD/preflight.txt" | head -40
{ [ -f "$FF/facefusion.py" ] && [ -f "$VENV/bin/activate" ]; } || abort_batch "FaceFusion is not installed on this Pod" 3
need="templates/$SEG"; for s in $SELFIES; do need="$need selfies/$s"; done; case " $RUNS " in *" O2 "*) need="$need templates/${STEM}_small.mp4" ;; esac
for f in $need sharp/expected_sha256.txt sharp/MANIFEST.sha256 sharp/MANIFEST.crc; do [ -f "$LAB/$f" ] || abort_batch "missing input $LAB/$f" 3; done
for f in $SELFIES $SEG; do grep -q " $f\$" "$LAB/sharp/expected_sha256.txt" || abort_batch "$f is not in the recorded input hashes" 3; done

echo "== models: all must be present and verified BEFORE any render (this script downloads nothing) =="
( cd "$MODELS" 2>/dev/null && sha256sum -c "$LAB/sharp/MANIFEST.sha256" > "$LOGD/models_sha256_check.txt" 2>&1 ) || abort_batch "a model is missing or fails the SHA-256 check (see models_sha256_check.txt); fetch and verify the models first" 8
while read -r crc file; do [ -n "$file" ] || continue
  [ "$(tr -d '\n' < "$MODELS/${file%.onnx}.hash" 2>/dev/null)" = "$crc" ] || abort_batch "CRC (.hash) mismatch or missing for $file" 8
done < "$LAB/sharp/MANIFEST.crc"
for r in $RUNS; do e=$(enh_for "$r"); grep -q " $e.onnx\$" "$LAB/sharp/MANIFEST.sha256" || abort_batch "the enhancer $e needed by $r is not covered by the verified manifest" 8; done
echo "models verified: $(grep -c onnx "$LAB/sharp/MANIFEST.sha256") files (SHA-256 and CRC)"
bash "$LAB/model_manifest.sh" > "$LOGD/models_before.txt"

PAIRS=(); for r in $RUNS; do for s in $SELFIES; do PAIRS+=("$r $s"); done; done   # run-major order, one flat list (a nested loop would need break 2)
i=0
for pair in "${PAIRS[@]}"; do
  set -- $pair; r=$1; s=$2
  i=$((i + 1)); up=$(uptime_s); up=${up:-0}
  if [ "$up" -ge "$HARD_STOP_S" ]; then ABORT_REASON="hard stop: clock ${up}s is at the ${HARD_STOP_S}s limit before run $r"; echo "ABORT (hard stop)"; break; fi
  if [ "$up" -gt "$NO_NEW_RUN_AFTER_S" ]; then ABORT_REASON="time guard: clock ${up}s is past ${NO_NEW_RUN_AFTER_S}s, run $r not started"; echo "ABORT (time guard)"; break; fi
  case "$r" in O1|O2) if [ "$up" -gt "$OPTIONAL_BEFORE_S" ]; then ABORT_REASON="optional run $r not started: clock ${up}s is past ${OPTIONAL_BEFORE_S}s"; echo "ABORT (optional run too late)"; break; fi ;; esac
  if [ "$i" -eq 1 ]; then t=$FIRST_TIMEOUT; else t=$NEXT_TIMEOUT; fi
  rem=$(( HARD_STOP_S - up ))
  if [ "$rem" -lt 20 ]; then ABORT_REASON="only ${rem}s left before the hard stop, run $r not started"; echo "ABORT (no time left)"; break; fi
  [ "$t" -gt "$rem" ] && t=$rem
  seg=$SEG; [ "$r" = "O2" ] && seg=${STEM}_small.mp4
  echo "== run $i of $TOTAL: $r $s  (clock ${up}s, timeout ${t}s) =="
  RENDER_TIMEOUT="$t" SELFIE="$s" SEG="$seg" bash "$LAB/run_sharp.sh" "$r"; rrc=$?
  name="${r}_${s%.*}_${seg%.mp4}"
  mst=$(awk -F, 'NR==1 {print $11 "," $12}' "$LOGD/metrics_${name}.csv" 2>/dev/null)
  if [ "$rrc" -eq 124 ]; then ABORT_REASON="run $r timed out after ${t}s ($s)"; echo "ABORT: $r TIMED OUT after ${t}s"; break
  elif [ "$rrc" -ne 0 ]; then ABORT_REASON="run $r failed with exit code $rrc ($s)"; echo "ABORT: run $r failed"; break
  elif [ "$mst" != "0,OK" ]; then ABORT_REASON="run $r has no OK metrics row ($s)"; echo "ABORT: run $r left no OK metrics row"; break; fi
  OK_COUNT=$((OK_COUNT + 1))
done

SHA=1 bash "$LAB/model_manifest.sh" > "$LOGD/models_after.txt"
comm -13 <(cut -d'|' -f1 "$LOGD/models_before.txt" | sort) <(cut -d'|' -f1 "$LOGD/models_after.txt" | sort) > "$LOGD/models_downloaded_this_session.txt"
{ echo "run,selfie,segment,start_utc,end_utc,seconds_total,seconds_processing_logged,output_bytes,gpu_mem_peak_mib,gpu_util_peak_pct,rc,status,sha256"
  cat "$LOGD"/metrics_*.csv 2>/dev/null | sort -t, -k4,4; } > "$LOGD/metrics_ALL.csv"
cat "$LOGD/metrics_ALL.csv"
( cd "$LAB/out_sharp" && sha256sum *.mp4 > "$LOGD/outputs_sha256.txt" 2>/dev/null ); cat "$LOGD/outputs_sha256.txt"
echo "== SHARP BATCH WRAP-UP COMPLETE $(date -u +%FT%TZ), elapsed $(( $(date +%s) - T0 ))s (the final status line follows) =="
grep -q . "$LOGD/models_downloaded_this_session.txt" && [ -z "$ABORT_REASON" ] && ABORT_REASON="FaceFusion downloaded model files by itself: $(tr '\n' ' ' < "$LOGD/models_downloaded_this_session.txt")"
ok_rows=$(awk -F, 'NR>1 && $11=="0" && $12=="OK"' "$LOGD/metrics_ALL.csv" | wc -l); n_sha=$(grep -c '\.mp4$' "$LOGD/outputs_sha256.txt" 2>/dev/null)
if [ -z "$ABORT_REASON" ] && [ "$OK_COUNT" -eq "$TOTAL" ] && [ "${ok_rows:-0}" -eq "$TOTAL" ] && [ "${n_sha:-0}" -eq "$TOTAL" ]; then
  STATUS_PRINTED=1; l="SHARP_BATCH_SUCCESS runs_succeeded=$OK_COUNT of $TOTAL"; echo "$l"; record_status "$l"; exit 0
fi
[ -z "$ABORT_REASON" ] && ABORT_REASON="not all runs are confirmed OK (loop=$OK_COUNT, OK rows=${ok_rows:-0}, checksums=${n_sha:-0})"
abort_batch "$ABORT_REASON" 1
