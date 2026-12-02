"""GPU memory/utilisation peak sampler (nvidia-smi), as the Pod scripts did (CLAUDE.md: record GPU memory peak per video). The query function is
injectable; without nvidia-smi the sampler reports None instead of inventing numbers."""
from __future__ import annotations

import subprocess
import threading
from typing import Callable, List, Optional, Tuple

Sample = Tuple[float, float]       # (memory used MiB, utilisation %)


def nvidia_smi_query() -> Optional[List[Sample]]:
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,utilization.gpu", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    out = []
    for line in r.stdout.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        try:
            out.append((float(parts[0]), float(parts[1])))
        except (ValueError, IndexError):
            return None
    return out or None


class GpuSampler:
    def __init__(self, query_fn: Callable[[], Optional[List[Sample]]] = nvidia_smi_query, interval_s: float = 0.5) -> None:
        self.query_fn, self.interval = query_fn, interval_s
        self.peak_mem: Optional[float] = None
        self.peak_util: Optional[float] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def _sample(self) -> bool:
        try:
            samples = self.query_fn()
        except Exception:
            samples = None
        if not samples:
            return False
        mem = max(s[0] for s in samples); util = max(s[1] for s in samples)
        self.peak_mem = mem if self.peak_mem is None else max(self.peak_mem, mem)
        self.peak_util = util if self.peak_util is None else max(self.peak_util, util)
        return True

    def _loop(self) -> None:
        if not self._sample():
            return                                   # no GPU tooling: stay silent, report None
        while not self._stop.wait(self.interval):
            self._sample()

    def start(self) -> "GpuSampler":
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> Tuple[Optional[float], Optional[float]]:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        self._sample()                               # one last reading
        return self.peak_mem, self.peak_util
