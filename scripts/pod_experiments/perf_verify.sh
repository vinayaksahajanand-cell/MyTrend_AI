#!/usr/bin/env bash
# GPU performance validation: OUTPUT VERIFICATION AND CHECKER TIMING, CPU only, on the Pod after perf_batch.sh (docs/GPU_BENCHMARK_RUNSHEET.md). NOT RUN YET.
#   EXPECTED_POD_ID=<id> RATE=<$/h> [DEPLOY_EPOCH=...] bash /workspace/lab/perf_verify.sh
# 1. every OK output of out_perf/ is checked EXACTLY like the production worker checks it: verify_swap.py <template> <output> --label <id> --fast --expect-frames <template frames>
#    (the verdict line is recorded; a FAIL here is information about the render, not a script error; the face-visibility rule of the v1 checker is strict, see STATUS);
# 2. checker timing: verify_swap.py default vs --fast, CHECKER_REPEATS (default 3) runs each, on the output of B1 (else the first OK 1080p output): proves or refutes the
#    PC measurement (15.9 s -> 8.7 s) on THIS Pod's CPU; the verdict lines must be identical;
# 3. frame comparison (PSNR, ffmpeg) of the pairs C1/B1, C2/B2 (threads 16 vs 8), E1/D1 (720p threads) and B1/A1 (Pixel Boost on vs off): "average" PSNR over all frames;
#    above 40 dB means no visible difference, "inf" means identical frames.
# Time guard: nothing starts past HARD_STOP_S (default 2400 = T+40 min from Deploy). Writes $LAB/logs_perf/{verify_perf.csv,checker_timing.csv,psnr.csv} and ends with
# PERF_VERIFY_SUCCESS or PERF_VERIFY_ABORTED reason="...". Reads files, writes only below $LAB/logs_perf, deletes nothing.
LAB=${LAB:-/workspace/lab}; LOGD=$LAB/logs_perf; OUTD=$LAB/out_perf
CHECKER_REPEATS=${CHECKER_REPEATS:-3}; HARD_STOP_S=${HARD_STOP_S:-2400}; RATE=${RATE-}
PY=${CHECKER_PYTHON:-python3}; FRAMES=${EXPECT_FRAMES:-300}
finish() { local l="$1"; echo "$l"; echo "$l" > "$LOGD/verify_status.txt"; exit "${2:-0}"; }
uptime_s() { if [ -n "$FAKE_UPTIME" ]; then echo "$FAKE_UPTIME"; elif [ -n "$DEPLOY_EPOCH" ]; then echo $(( $(date +%s) - DEPLOY_EPOCH )); else ps -o etimes= -p 1 2>/dev/null | tr -d ' '; fi; }
[ -n "$EXPECTED_POD_ID" ] || { echo "PERF_VERIFY_ABORTED reason=\"EXPECTED_POD_ID is not set\""; exit 4; }
[[ "$RATE" =~ ^[0-9]+(\.[0-9]+)?$ ]] || { echo "PERF_VERIFY_ABORTED reason=\"RATE is not set or not a number\""; exit 2; }
[ -d "$OUTD" ] && [ -f "$LAB/verify_swap.py" ] || { echo "PERF_VERIFY_ABORTED reason=\"no out_perf folder or no verify_swap.py\""; exit 3; }
mkdir -p "$LOGD"
pid=$(bash "$LAB/pod_identity.sh" | grep '^POD_ID=' | cut -d= -f2-)
[ "$pid" = "$EXPECTED_POD_ID" ] || finish "PERF_VERIFY_ABORTED reason=\"Pod id is '$pid', expected '$EXPECTED_POD_ID'\"" 4
guard() { local up; up=$(uptime_s); up=${up:-0}; [ "$up" -lt "$HARD_STOP_S" ] || finish "PERF_VERIFY_ABORTED reason=\"hard stop: clock ${up}s at the ${HARD_STOP_S}s limit\"" 1; }
tpl_for() { case "$1" in *_male02_720.mp4) echo "$LAB/templates/male02_720.mp4" ;; *) echo "$LAB/templates/male02_1080.mp4" ;; esac; }
ms() { echo $(( ($2 - $1) / 1000000 )); }

echo "run,output,seconds,exit_code,verdict_line" > "$LOGD/verify_perf.csv"
n=0; bad=0
for f in "$OUTD"/*.mp4; do
  [ -f "$f" ] || continue; guard
  b=$(basename "$f"); run=${b%%_*}; t=$(tpl_for "$b"); n=$((n + 1))
  s=$(date +%s%N); out=$($PY -I "$LAB/verify_swap.py" "$t" "$f" --label "perf_$run" --fast --expect-frames "$FRAMES" 2>&1); rc=$?; e=$(date +%s%N)
  line=$(echo "$out" | grep -m1 'status=' | tr ',' ';' | cut -c1-200)
  echo "$run,$b,$(ms $s $e | awk '{printf "%.1f", $1/1000}'),$rc,${line:-NO_VERDICT}" >> "$LOGD/verify_perf.csv"
  [ -n "$line" ] || bad=$((bad + 1))
done
cat "$LOGD/verify_perf.csv"
[ "$n" -ge 1 ] || finish "PERF_VERIFY_ABORTED reason=\"no output files in out_perf\"" 3

echo "mode,repeat,seconds,verdict_line" > "$LOGD/checker_timing.csv"
ref=$(ls "$OUTD"/B1_*male02_1080.mp4 2>/dev/null | head -1); [ -n "$ref" ] || ref=$(ls "$OUTD"/*male02_1080.mp4 2>/dev/null | head -1)
if [ -n "$ref" ]; then
  echo "checker timing on $(basename "$ref"), nproc=$(nproc 2>/dev/null)"
  for mode in default fast; do for r in $(seq 1 "$CHECKER_REPEATS"); do
    guard; a=(); [ "$mode" = fast ] && a=(--fast --expect-frames "$FRAMES")
    s=$(date +%s%N); out=$($PY -I "$LAB/verify_swap.py" "$(tpl_for "$ref")" "$ref" --label perf_timing "${a[@]}" 2>&1); e=$(date +%s%N)
    echo "$mode,$r,$(ms $s $e | awk '{printf "%.1f", $1/1000}'),$(echo "$out" | grep -m1 'status=' | tr ',' ';' | cut -c1-200)" >> "$LOGD/checker_timing.csv"
  done; done
  cat "$LOGD/checker_timing.csv"
fi

echo "pair,compared,psnr_average_db" > "$LOGD/psnr.csv"
psnr() {  # psnr <label> <runA> <runB>
  local a b; a=$(ls "$OUTD"/${2}_*.mp4 2>/dev/null | head -1); b=$(ls "$OUTD"/${3}_*.mp4 2>/dev/null | head -1)
  [ -n "$a" ] && [ -n "$b" ] || { echo "$1,$2 vs $3,MISSING" >> "$LOGD/psnr.csv"; return; }
  guard; local v; v=$(ffmpeg -hide_banner -i "$a" -i "$b" -lavfi psnr -f null - 2>&1 | grep -o 'average:[0-9.a-z]*' | tail -1 | cut -d: -f2)
  echo "$1,$2 vs $3,${v:-NA}" >> "$LOGD/psnr.csv"
}
psnr threads16_vs_8_1080_a C1 B1; psnr threads16_vs_8_1080_b C2 B2; psnr threads16_vs_8_720 E1 D1; psnr pixelboost_on_vs_off B1 A1; psnr repeat_B1_vs_B2 B1 B2
cat "$LOGD/psnr.csv"
[ "$bad" -eq 0 ] || finish "PERF_VERIFY_ABORTED reason=\"$bad output(s) produced no verdict line from the checker\"" 1
finish "PERF_VERIFY_SUCCESS outputs_checked=$n"
