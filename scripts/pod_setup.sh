#!/usr/bin/env bash
# Pod setup for FaceFusion 3.9.x on a RunPod PyTorch (Ubuntu 24.04, CUDA 13.x) pod.
# Re-runnable. Installs everything under /workspace. No secrets in this file.
set -euo pipefail
cd /workspace
# Pinned to the tested release (tag 3.9.2 = commit decc6c9d8f8e014878624452c6e8fe208726b4ec) so results stay comparable.
[ -d facefusion ] || git clone --depth 1 --branch 3.9.2 https://github.com/facefusion/facefusion
if [ ! -d /workspace/ffenv ]; then
  python3 -m venv /workspace/ffenv || { apt-get update -qq && apt-get install -y -qq python3.12-venv && python3 -m venv /workspace/ffenv; }
fi
source /workspace/ffenv/bin/activate
pip install --upgrade pip -q
cd /workspace/facefusion
# cuda@13 -> onnxruntime-gpu 1.31.0 (matches CUDA 13.2 + cuDNN 9 on this pod)
python install.py cuda@13 --skip-conda
python -c "import onnxruntime as o; print('onnxruntime', o.__version__, o.get_available_providers())"
echo SETUP_DONE
