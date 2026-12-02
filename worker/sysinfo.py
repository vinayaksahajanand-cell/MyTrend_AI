"""GPU / driver / ONNX Runtime information for the health output (Gate 2B). Read-only, never raises, never returns a path or a host name.

Why: the worker image is built for CUDA 13.2 and was validated only on an A40 Pod (driver 595). On another host a too-old driver can make ONNX Runtime fall back
to the CPU silently, and a CPU render would burn the job timeout (and money) for nothing. So `health` states what is really there:
  gpu          list of {name, driver, memory_mib} from nvidia-smi, or null when nvidia-smi is missing or fails (a machine with no NVIDIA GPU).
  onnxruntime  {version, available_providers, active_providers, cuda_active}, measured in the FaceFusion venv (that is where onnxruntime lives): "available" is what
               the library offers, "active" is what a small real model session actually got when CUDA was requested (so a silent CPU fallback shows up as
               cuda_active=false). null when the venv or the library cannot be used.
The probe runs once (start-up / first health call) and is cached by the caller; it uses one small baked model only to open a session, nothing is rendered."""
from __future__ import annotations

import json
import os
import subprocess
from typing import Callable, Dict, List, Optional

PROBE = r"""
import json, sys
try:
    import onnxruntime as o
except Exception:
    print(json.dumps({"error": "import_failed"})); sys.exit(0)
out = {"version": str(o.__version__), "available_providers": [str(p) for p in o.get_available_providers()]}
m = sys.argv[1] if len(sys.argv) > 1 else ""
if m:
    try:
        so = o.SessionOptions(); so.log_severity_level = 4
        s = o.InferenceSession(m, sess_options=so, providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
        out["active_providers"] = [str(p) for p in s.get_providers()]
    except Exception:
        out["active_providers"] = None
print(json.dumps(out))
"""

Runner = Callable[..., "subprocess.CompletedProcess"]


def _clean(s: str, limit: int = 80) -> str:
    return "".join(ch for ch in str(s) if ch.isprintable())[:limit].strip()


def gpu_info(run: Runner = subprocess.run, timeout_s: float = 10.0) -> Optional[List[Dict]]:
    try:
        r = run(["nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=timeout_s)
    except (OSError, subprocess.SubprocessError):
        return None
    if getattr(r, "returncode", 1) != 0:
        return None
    out = []
    for line in str(r.stdout).strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 3:
            return None
        try:
            mem = int(float(parts[2]))
        except ValueError:
            return None
        out.append({"name": _clean(parts[0]), "driver": _clean(parts[1], 32), "memory_mib": mem})
    return out or None


def onnx_info(ff_python: Optional[str], model_path: Optional[str] = None, run: Runner = subprocess.run, timeout_s: float = 90.0) -> Optional[Dict]:
    if not ff_python:
        return None
    cmd = [ff_python, "-c", PROBE] + ([model_path] if model_path and os.path.isfile(model_path) else [])
    try:
        r = run(cmd, capture_output=True, text=True, timeout=timeout_s)
    except (OSError, subprocess.SubprocessError):
        return None
    if getattr(r, "returncode", 1) != 0:
        return None
    doc = None
    for line in reversed(str(r.stdout).strip().splitlines()):             # warnings may precede the JSON line
        if line.startswith("{"):
            try:
                doc = json.loads(line)
            except ValueError:
                return None
            break
    if not isinstance(doc, dict) or "error" in doc or not isinstance(doc.get("available_providers"), list):
        return None
    active = doc.get("active_providers")
    active = [_clean(p, 40) for p in active] if isinstance(active, list) else None
    return {"version": _clean(doc.get("version", ""), 32), "available_providers": [_clean(p, 40) for p in doc["available_providers"]][:12],
            "active_providers": active, "cuda_active": bool(active and active[0] == "CUDAExecutionProvider")}


def collect_sysinfo(ff_python: Optional[str], model_path: Optional[str] = None, run: Runner = subprocess.run) -> Dict:
    return {"gpu": gpu_info(run), "onnxruntime": onnx_info(ff_python, model_path, run)}
