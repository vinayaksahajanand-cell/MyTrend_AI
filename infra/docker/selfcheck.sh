#!/usr/bin/env bash
# Read-only self-check. usage: selfcheck.sh [quick|full]
FF=${FF:-/opt/facefusion}; VENV=${VENV:-/opt/ffenv}
echo "python:    $($VENV/bin/python --version 2>&1)"
echo "facefusion commit: $(git -C $FF rev-parse HEAD 2>&1)"
echo "onnxruntime: $($VENV/bin/python -c "import onnxruntime as o; print(o.__version__, o.get_available_providers())" 2>&1 | tail -1)"
echo "ffmpeg:    $(ffmpeg -version 2>&1 | head -1)"
echo "gpu:       $(nvidia-smi --query-gpu=name,driver_version --format=csv,noheader 2>/dev/null | head -1 || true)"; command -v nvidia-smi >/dev/null || echo "gpu:       nvidia-smi not available (no GPU attached)"
echo "models present: $(ls $FF/.assets/models/*.onnx 2>/dev/null | wc -l) of 13"
[ "$1" = "full" ] && (cd $FF && timeout 90 $VENV/bin/python facefusion.py headless-run --help 2>&1 | head -1)
exit 0
