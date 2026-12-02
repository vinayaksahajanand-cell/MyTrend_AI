#!/usr/bin/env bash
# Read-only Pod identity check. Prints ONLY: the Pod id, the container start time (a proxy for when billing began),
# GPU name and the current UTC time.
# Why PID 1: RunPod sets RUNPOD_POD_ID in the container's main process; SSH sessions usually do not inherit it
# (Session 5 showed RUNPOD_POD_ID=unset in a plain SSH shell).
# SAFETY: PID 1's environment can also contain secrets (for example a Pod-scoped API key). This script extracts
# ONE variable by exact name and never prints the rest. Do not replace it with `cat /proc/1/environ` or `env`.
id=$(tr '\0' '\n' < /proc/1/environ 2>/dev/null | grep -m1 '^RUNPOD_POD_ID=' | cut -d= -f2-)
[ -z "$id" ] && id=${RUNPOD_POD_ID:-}
echo "POD_ID=${id:-unreadable}"
echo "CONTAINER_START_PROXY_UTC=$(date -u -d "@$(( $(date +%s) - $(ps -o etimes= -p 1 | tr -d ' ') ))" +%FT%TZ 2>/dev/null || echo unknown)"
echo "CONTAINER_UPTIME_S=$(ps -o etimes= -p 1 2>/dev/null | tr -d ' ')"
echo "GPU=$(nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | head -1)"
echo "NOW_UTC=$(date -u +%FT%TZ)"
