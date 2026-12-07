"""In-memory fake RunPod for lifecycle tests. No network. Counts every start/stop so tests can prove 'one start only', 'no replacement Pod' (there is no create method at all)."""
from __future__ import annotations

import threading
from typing import List, Optional

from worker.pod_control import PodCapacityError, PodControl, PodControlAuthError, PodControlError, PodInfo


class FakeRunPod(PodControl):
    def __init__(self, pod_id: str = "abc123def456", status: str = "EXITED", cost_per_hr: float = 0.59, host: str = "203.0.113.7", port: int = 22038) -> None:
        self.pod_id, self.status, self.cost_per_hr = pod_id, status, cost_per_hr
        self.host, self.port = host, port
        self.start_calls = 0; self.stop_calls = 0; self.get_calls = 0
        self.log: List[str] = []
        self.fail_auth = False; self.capacity_until_start = 0       # first N start() calls raise PodCapacityError
        self.start_error: Optional[Exception] = None; self.stop_error: Optional[Exception] = None
        self.boot_polls = 0                                          # get() answers EXITED/"starting" for this many polls after start() before RUNNING with an address
        self._boot_left = 0
        self.ignore_stop = False                                     # stop() accepted but the Pod stays RUNNING (to test 'verify STOPPED')
        self.volume_gb, self.mount = 20, "/workspace"
        self.gpu_name, self.gpu_id, self.gpu_count = "NVIDIA A40", "NVIDIA A40", 1             # what the 'Pod record' says; tests change them to prove the exact-match checks
        self.datacenter, self.cloud = "CA-MTL-1", "SECURE"
        self.image_digest = "sha256:5594bebdaede27c9a92ed530611794eef469c62d859060a72cb674d24b8ca900"
        self.image = "ghcr.io/vinayaksahajanand-cell/mytrend-facefusion-runtime:3.9.2-cuda13.2.1@" + self.image_digest
        self.ids: List[str] = []                                     # every Pod id the manager ever asked about (must only ever be the approved one)
        self.net_mounts = ()                                         # e.g. (("netvol123", "/workspace"),) for a Pod with Network Volume(s); then set volume_gb = None
        self._lock = threading.Lock()

    def get(self, pod_id: str) -> PodInfo:
        with self._lock:
            self.get_calls += 1; self.ids.append(pod_id)
            if self.fail_auth:
                raise PodControlAuthError("RunPod refused the API key (HTTP 401)")
            if pod_id != self.pod_id:
                raise PodControlError("the Pod was not found")
            running = self.status == "RUNNING"
            if self.status == "STARTING":
                if self._boot_left > 0:
                    self._boot_left -= 1
                else:
                    self.status = "RUNNING"; running = True
            return PodInfo(self.pod_id, "RUNNING" if running else ("EXITED" if self.status == "EXITED" else "STARTING"), self.host if running else None, self.port if running else None,
                           self.cost_per_hr, self.gpu_name, self.gpu_count, self.volume_gb, self.mount,
                           self.net_mounts[0][0] if self.net_mounts else None, self.net_mounts[0][1] if self.net_mounts else None, tuple(self.net_mounts),
                           gpu_id=self.gpu_id, datacenter=self.datacenter, cloud=self.cloud, image=self.image, image_digest=self.image_digest)

    def start(self, pod_id: str) -> None:
        with self._lock:
            self.start_calls += 1; self.log.append("start"); self.ids.append(pod_id)
            if self.fail_auth:
                raise PodControlAuthError("RunPod refused the API key (HTTP 401)")
            if self.start_error:
                raise self.start_error
            if self.capacity_until_start > 0:
                self.capacity_until_start -= 1
                raise PodCapacityError("the Pod's GPU is not available right now")
            if self.status != "RUNNING":
                self.status = "STARTING"; self._boot_left = self.boot_polls

    def stop(self, pod_id: str) -> None:
        with self._lock:
            self.stop_calls += 1; self.log.append("stop"); self.ids.append(pod_id)
            if self.stop_error:
                raise self.stop_error
            if not self.ignore_stop:
                self.status = "EXITED"

    def get_field_names(self, pod_id: str) -> List[str]:
        with self._lock:
            self.get_calls += 1; self.ids.append(pod_id)
            if self.fail_auth:
                raise PodControlAuthError("RunPod refused the API key (HTTP 401)")
        return ["id", "status", "gpu", "gpu.id", "gpu.count", "cloud", "dataCenterId", "image", "mounts", "mounts.network[]"]
