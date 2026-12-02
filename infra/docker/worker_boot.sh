#!/bin/sh
# Worker-mode container entrypoint (Serverless). Replaces nothing: the Pod image keeps infra/docker/boot.sh (SSH, PID 1 loop).
# `exec` makes Python PID 1, so SIGTERM from the platform reaches worker.serverless directly (clean shutdown: render killed, job re-queued).
# Modes:  serve (default, needs the `runpod` package)  |  health  |  event FILE  |  any other command is run as given (for debugging).
# Models are NEVER fetched here: they must already be inside the image (the worker's preflight only verifies them).
# No secret is printed. Nothing is written outside WORK/storage paths given by the environment.
set -eu
cd "${WORKER_HOME:-/opt/mytrend}"
if [ -n "${WORKER_PYTHON:-}" ]; then PY="$WORKER_PYTHON"; elif [ -x /opt/workerenv/bin/python ]; then PY=/opt/workerenv/bin/python; else PY=python3; fi   # /opt/workerenv holds the runpod SDK, apart from the FaceFusion venv
mode="${1:-serve}"
case "$mode" in
  serve)  exec "$PY" -m worker.serverless ;;
  health) exec "$PY" -m worker.serverless --health ;;
  event)  [ $# -ge 2 ] || { echo "usage: event FILE" >&2; exit 2; }; exec "$PY" -m worker.serverless --event-file "$2" ;;
  *)      exec "$@" ;;
esac
