#!/usr/bin/env bash
# First TWO-PERSON GPU test batch (docs/DUO_GPU_TEST_RUNSHEET.md). NOT RUN YET: building and fake-testing only.
# Run ON THE POD after upload and model fetch, detached, with >> so a second launch cannot truncate the first log:
#   EXPECTED_POD_ID=<id the owner approved> PHOTO1=<P###_label.jpg: LEFT person> PHOTO2=<P###_label.jpg: RIGHT person> RATE=<$/hour shown in the console> \
#   [DEPLOY_EPOCH=<unix seconds of Deploy>] nohup bash /workspace/lab/duo_batch.sh >> /workspace/lab/logs_duo_batch.txt 2>&1 < /dev/null &
# What it does, in order: Pod identity; read-only pre-flight; the inputs (two photos, the template, the activated private registry copy, the config, the LF hash record with all three
# files, the worker package); the 13 models verified by SHA-256 and CRC; then duo_worker_job.py (run 1 "production" = the worker exactly as it is, run 2 "diagnostic" = the same code
# keeping the pass-1 video); then duo_verify.py on the diagnostic pair (per face region: pass 1 may only change the LEFT person, pass 2 only the RIGHT one); a cost estimate.
# FINAL STATUS (last log line, and the only content of $LAB/logs_duo/batch_status.txt when finished):
#   DUO_BATCH_SUCCESS runs_ok=2 of 2 verify=PASS|FAIL        both jobs completed; verify= is the per-region check (FAIL is information about the render, not a script error)
#   DUO_BATCH_ABORTED reason="..."                            any failed guard or job
# Guards: EXPECTED_POD_ID, RATE and both photo names have NO defaults; one batch at a time (flock); the two photos must differ in name; every model in the uploaded manifest must already
# be on the Pod and verify; clock guards counted from Deploy (DEPLOY_EPOCH, else container uptime): no new run after NO_NEW_RUN_AFTER_S (1200 = T+20 min), hard stop HARD_STOP_S
# (1500 = T+25 min); COST guard: the running estimate (elapsed seconds / 3600 x RATE) must be under CAP_USD (default 0.25) before the jobs start. Cost lines are ESTIMATES, never the bill.
# Installs nothing, downloads nothing (the model fetch is a separate, approved step), deletes nothing.
LAB=${LAB:-/workspace/lab}; FF=${FF:-/workspace/facefusion}; VENV=${VENV:-/workspace/ffenv}; export LAB FF VENV
MODELS=${MODELS_DIR:-$FF/.assets/models}; export MODELS_DIR=$MODELS
TEMPLATE_FILE=${TEMPLATE_FILE:-duo_couch_talk_1.mp4}; PY=${PY:-python3}
# RUNS (added 2026-12-15): default "production,diagnostic" = the two runs, unchanged. "diagnostic" = ONE run (the same production code path, the pass-1 video kept) for a single-render confirmation test.
RUNS=${RUNS:-production,diagnostic}; NRUNS=$(echo "$RUNS" | awk -F, '{print NF}')
NO_NEW_RUN_AFTER_S=${NO_NEW_RUN_AFTER_S:-1200}; HARD_STOP_S=${HARD_STOP_S:-1500}; CAP_USD=${CAP_USD:-0.25}
PHOTO1=${PHOTO1-}; PHOTO2=${PHOTO2-}; RATE=${RATE-}
OK_COUNT=0; ABORT_REASON=""; LOCK_HELD=0; STATUS_PRINTED=0; VERIFY=SKIPPED
record_status() { [ "$LOCK_HELD" = "1" ] && echo "$1" > "$LAB/logs_duo/batch_status.txt"; return 0; }
abort_batch() { STATUS_PRINTED=1; local l="DUO_BATCH_ABORTED reason=\"$1\""; echo "$l"; record_status "$l"; exit "${2:-1}"; }
trap 'echo "signal received"; exit 143' INT TERM HUP
trap '[ "$STATUS_PRINTED" = "1" ] || { l="DUO_BATCH_ABORTED reason=\"script ended unexpectedly\""; echo "$l"; record_status "$l"; }' EXIT
uptime_s() { if [ -n "$FAKE_UPTIME" ]; then echo "$FAKE_UPTIME"; elif [ -n "$DEPLOY_EPOCH" ]; then echo $(( $(date +%s) - DEPLOY_EPOCH )); else ps -o etimes= -p 1 2>/dev/null | tr -d ' '; fi; }
cost_est() { awk -v s="${1:-0}" -v r="$RATE" 'BEGIN { printf "%.4f", s / 3600 * r }'; }

# ---- argument checks (before anything is written)
[ -n "$EXPECTED_POD_ID" ] || abort_batch "EXPECTED_POD_ID is not set (the owner's approval must name the Pod)" 4
[[ "$RATE" =~ ^[0-9]+(\.[0-9]+)?$ ]] || abort_batch "RATE is not set or not a number: give the \$/hour shown in the console (for example RATE=0.59); there is no default" 2
for p in "$PHOTO1" "$PHOTO2"; do [[ "$p" =~ ^P[0-9]{3}_[A-Za-z0-9]+\.(jpg|jpeg|png)$ ]] || abort_batch "photo '$p' is not a participant-style file (P###_<label>.jpg|jpeg|png); PHOTO1 and PHOTO2 have no defaults" 2; done
[ "$PHOTO1" != "$PHOTO2" ] || abort_batch "PHOTO1 and PHOTO2 are the same file: a two-person job needs two different photos" 2
[[ "$TEMPLATE_FILE" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*\.mp4$ ]] || abort_batch "bad TEMPLATE_FILE" 2
[ "$RUNS" = "production,diagnostic" ] || [ "$RUNS" = "diagnostic" ] || abort_batch "RUNS must be 'production,diagnostic' (default) or 'diagnostic' (one run)" 2

# ---- one batch at a time: take the lock BEFORE writing anything
mkdir -p "$LAB"
command -v flock >/dev/null 2>&1 || abort_batch "flock is not available; refusing to run without the batch lock" 5
exec 9>"${LOCKFILE:-$LAB/.duo_batch.lock}" || abort_batch "cannot open the lock file" 5
flock -n 9 || abort_batch "another duo batch holds the lock; nothing was started" 5
LOCK_HELD=1
mkdir -p "$LAB/logs_duo"; LOGD=$LAB/logs_duo
echo "DUO_BATCH_RUNNING since $(date -u +%FT%TZ)" > "$LOGD/batch_status.txt"
T0=$(date +%s); echo "== DUO BATCH START $(date -u +%FT%TZ), photos: $PHOTO1 (left) + $PHOTO2 (right), template $TEMPLATE_FILE, rate \$$RATE/h, cap \$$CAP_USD =="

echo "== Pod identity =="
bash "$LAB/pod_identity.sh" | tee "$LOGD/pod_identity.txt"
pid=$(grep '^POD_ID=' "$LOGD/pod_identity.txt" | cut -d= -f2-)
[ "$pid" = "$EXPECTED_POD_ID" ] || { echo "ABORT: Pod id is '$pid', expected '$EXPECTED_POD_ID'. Nothing was run."; abort_batch "Pod id is '$pid', expected '$EXPECTED_POD_ID'" 4; }
echo "== pre-flight (read-only) =="
bash "$LAB/verify_pod.sh" 2>&1 | tee "$LOGD/preflight.txt" | head -40
{ echo "nproc=$(nproc 2>/dev/null)"; nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader 2>/dev/null; } > "$LOGD/hardware.txt"; cat "$LOGD/hardware.txt"
grep -qi "A40" "$LOGD/hardware.txt" || abort_batch "the GPU is not an A40 (the approval names an A40); see hardware.txt" 6
{ [ -f "$FF/facefusion.py" ] && [ -f "$VENV/bin/activate" ]; } || abort_batch "FaceFusion is not installed on this Pod" 3

echo "== inputs =="
for f in selfies/$PHOTO1 selfies/$PHOTO2 templates/$TEMPLATE_FILE duo/expected_sha256.txt duo/MANIFEST.sha256 duo/MANIFEST.crc duo/duo_config.json duo/templates_private_duo.json duo/pkg/worker/serverless.py duo_worker_job.py duo_verify.py verify_swap.py; do
  [ -f "$LAB/$f" ] || abort_batch "missing input $LAB/$f" 3
done
REC=$LAB/duo/expected_sha256.txt
grep -q $'\r' "$REC" && abort_batch "the input hash record has CR (Windows) line endings; re-upload it with LF endings" 3
for pair in "selfies/$PHOTO1|$PHOTO1" "selfies/$PHOTO2|$PHOTO2" "templates/$TEMPLATE_FILE|$TEMPLATE_FILE"; do
  path=${pair%%|*}; nm=${pair##*|}; want=$(awk -v n="$nm" '$2==n {print $1}' "$REC")
  [ -n "$want" ] || abort_batch "$nm is not in the recorded input hashes" 3
  [ "$(sha256sum "$LAB/$path" | cut -d' ' -f1)" = "$want" ] || abort_batch "$nm does not match its recorded SHA-256" 3
done
[ "$(sha256sum "$LAB/selfies/$PHOTO1" | cut -d' ' -f1)" != "$(sha256sum "$LAB/selfies/$PHOTO2" | cut -d' ' -f1)" ] || abort_batch "the two photos have identical content" 3
grep -q '"active": *true' "$LAB/duo/templates_private_duo.json" || abort_batch "the uploaded registry copy is not active (the upload script writes an activated private copy; the draft on the PC stays inactive)" 3

echo "== models: all must be present and verified BEFORE any job (this script downloads nothing) =="
( cd "$MODELS" 2>/dev/null && sha256sum -c "$LAB/duo/MANIFEST.sha256" > "$LOGD/models_sha256_check.txt" 2>&1 ) || abort_batch "a model is missing or fails the SHA-256 check (see models_sha256_check.txt); fetch and verify the models first" 8
while read -r crc file; do [ -n "$file" ] || continue
  [ "$(tr -d '\n' < "$MODELS/${file%.onnx}.hash" 2>/dev/null)" = "$crc" ] || abort_batch "CRC (.hash) mismatch or missing for $file" 8
done < "$LAB/duo/MANIFEST.crc"
grep -q " hyperswap_1a_256.onnx\$" "$LAB/duo/MANIFEST.sha256" || abort_batch "the model hyperswap_1a_256 is not covered by the verified manifest" 8
echo "models verified: $(grep -c onnx "$LAB/duo/MANIFEST.sha256") files (SHA-256 and CRC)"
bash "$LAB/model_manifest.sh" > "$LOGD/models_before.txt"

up=$(uptime_s); up=${up:-0}; echo "   [cost] clock ${up}s, estimate so far \$$(cost_est "$up") at \$$RATE/h (cap \$$CAP_USD)"
[ "$up" -lt "$HARD_STOP_S" ] || abort_batch "hard stop: clock ${up}s is at the ${HARD_STOP_S}s limit before the jobs" 1
[ "$up" -le "$NO_NEW_RUN_AFTER_S" ] || abort_batch "time guard: clock ${up}s is past ${NO_NEW_RUN_AFTER_S}s, nothing started" 1
awk -v c="$(cost_est "$up")" -v cap="$CAP_USD" 'BEGIN { exit !(c >= cap) }' && abort_batch "cost guard: the estimate \$$(cost_est "$up") reached the cap \$$CAP_USD before the jobs" 1
rem=$(( HARD_STOP_S - up )); [ "$rem" -ge 60 ] || abort_batch "only ${rem}s left before the hard stop" 1

echo "== jobs: production, then diagnostic (clock ${up}s) =="
DE=${DEPLOY_EPOCH:-$(( $(date +%s) - up ))}
timeout --signal=TERM --kill-after=10 "$rem" $PY "$LAB/duo_worker_job.py" --config "$LAB/duo/duo_config.json" --runs "$RUNS" --deploy-epoch "$DE" --rate "$RATE" \
  --pkg-dir "$LAB/duo/pkg" --no-new-after "$NO_NEW_RUN_AFTER_S" --hard-stop "$HARD_STOP_S" 2>&1 | tee "$LOGD/duo_jobs.txt"
jrc=${PIPESTATUS[0]}
tail -1 "$LOGD/duo_jobs.txt" | grep -q "^DUO_JOBS_SUCCESS jobs=$NRUNS" || abort_batch "the duo jobs did not complete (exit $jrc): $(tail -1 "$LOGD/duo_jobs.txt" | cut -c1-200)" 1
OK_COUNT=$NRUNS

echo "== per-face check on the diagnostic pair (duo_verify.py, CPU) =="
REPORT=$LAB/duo/jobs/logs/duo_jobs_report.json
read -r FINAL PASS1 < <($PY - "$REPORT" "$LAB/duo/jobs/storage" <<'PYEOF'
import json, sys, os
r = json.load(open(sys.argv[1])); d = [j for j in r["jobs"] if j["kind"] == "diagnostic"][0]
print(os.path.join(sys.argv[2], "outputs", d["job_id"] + ".mp4"), d["pass1_kept"])
PYEOF
)
if [ -f "$FINAL" ] && [ -f "$PASS1" ]; then
  $PY "$LAB/duo_verify.py" --template "$LAB/templates/$TEMPLATE_FILE" --pass1 "$PASS1" --final "$FINAL" --out-dir "$LOGD/verify" > "$LOGD/duo_verify_stdout.txt" 2>&1; vrc=$?
  cat "$LOGD/duo_verify_stdout.txt" | head -30
  case "$vrc" in 0) VERIFY=PASS ;; 1) VERIFY=FAIL ;; *) VERIFY=ERROR ;; esac
else
  echo "no diagnostic pair found (final: $FINAL, pass1: $PASS1)"; VERIFY=ERROR
fi

SHA=1 bash "$LAB/model_manifest.sh" > "$LOGD/models_after.txt"
comm -13 <(cut -d'|' -f1 "$LOGD/models_before.txt" | sort) <(cut -d'|' -f1 "$LOGD/models_after.txt" | sort) > "$LOGD/models_downloaded_this_session.txt"
end_up=$(uptime_s); end_up=${end_up:-0}
{ echo "ESTIMATE (not the bill): Pod clock ${end_up}s at the end of the batch, \$$(cost_est "$end_up") at \$$RATE/h; the billed amount comes from the RunPod billing page after you press Stop."; } | tee "$LOGD/cost_estimate.txt"
echo "== DUO BATCH WRAP-UP COMPLETE $(date -u +%FT%TZ), elapsed $(( $(date +%s) - T0 ))s (the final status line follows) =="
grep -q . "$LOGD/models_downloaded_this_session.txt" && abort_batch "FaceFusion downloaded model files by itself: $(tr '\n' ' ' < "$LOGD/models_downloaded_this_session.txt")" 1
[ "$VERIFY" != "ERROR" ] || abort_batch "the jobs completed but duo_verify.py could not run (see duo_verify_stdout.txt)" 1
STATUS_PRINTED=1; l="DUO_BATCH_SUCCESS runs_ok=$OK_COUNT of $NRUNS verify=$VERIFY"; echo "$l"; record_status "$l"; exit 0
