#!/usr/bin/env bash
# Read-only verification of the migrated pod. Changes nothing.
echo "== host / pod =="; hostname; echo "RUNPOD_POD_ID=${RUNPOD_POD_ID:-unset}"; cat /etc/os-release | sed -n 2p
echo "== gpu =="; nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu,driver_version --format=csv,noheader
echo "== disk =="; df -h / | tail -1
echo "== facefusion install =="; ls -d /workspace/facefusion /workspace/ffenv 2>&1
if [ -d /workspace/facefusion ]; then cd /workspace/facefusion && git log -1 --format='%h %s' 2>&1; fi
if [ -f /workspace/ffenv/bin/activate ]; then source /workspace/ffenv/bin/activate && python -c "import onnxruntime as o; print('onnxruntime', o.__version__, o.get_available_providers())" 2>&1 | tail -1; fi
echo "== models (.assets) =="; ls /workspace/facefusion/.assets/models 2>/dev/null | grep -E 'hyperswap_1a_256.onnx|gfpgan_1.4.onnx|arcface|yoloface|xseg|2dfan4' | tr '\n' ' '; echo; du -sh /workspace/facefusion/.assets 2>/dev/null
echo "== ffmpeg =="; ffmpeg -version 2>&1 | head -1
echo "== inputs =="; ls -l /workspace/lab/templates /workspace/lab/selfies 2>&1 | head -30
echo "== previous outputs present =="; for d in out out2 out3; do echo "$d: $(ls /workspace/lab/$d 2>/dev/null | wc -l) files"; done
echo "== scripts =="; ls /workspace/*.sh 2>&1 | tr '\n' ' '; echo
echo "== anything running =="; ps aux | grep -E "[f]acefusion.py|[r]un[0-9].sh" | head -3
