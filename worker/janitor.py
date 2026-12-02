"""Janitor: crash recovery and privacy backstops. Safe to run from several processes and repeatedly (every step is idempotent).
1. recover_stale: requeue (or fail WORKER_LOST) jobs whose worker stopped sending heartbeats.
2. expire_old: fail jobs older than max_job_age_s (24 h backstop) so their photos can go.
3. delete the photo of every finished job (completed or failed) that still has one (covers a worker that died between finishing and deleting).
4. delete unreferenced uploads older than orphan_upload_age_s (a crash between 'stored' and 'job created', or a failed delete).
5. remove work folders (which hold a copy of the photo) of jobs that have no live lease.
A photo of a job that is still queued/processing is kept on purpose: it is needed for the retry; it is deleted when the job finishes or at the 24 h backstop."""
from __future__ import annotations

import os
import re
import shutil
import time
from typing import Callable, Dict, Optional

from .config import Limits
from .store_api import JobStoreBase
from .storage import Storage, StorageError

_DIR_RE = re.compile(r"^job_([0-9a-f]{24})_")


class Janitor:
    def __init__(self, store: JobStoreBase, storage: Storage, work_root: str, limits: Optional[Limits] = None, clock: Callable[[], float] = time.time) -> None:
        self.store, self.storage, self.work_root = store, storage, work_root
        self.limits = limits or store.limits
        self.clock = clock

    def run_once(self) -> Dict[str, int]:
        out = {"requeued": 0, "failed_worker_lost": 0, "expired": 0, "inputs_deleted": 0, "orphans_deleted": 0, "workdirs_removed": 0, "delete_errors": 0}
        rec = self.store.recover_stale(); out["requeued"], out["failed_worker_lost"] = rec["requeued"], rec["failed"]
        out["expired"] = self.store.expire_old()
        for j in self.store.terminal_with_input():
            try:
                for k in (j["input_key"], j.get("input_key_2")):                # both photos of a duo
                    if k:
                        self.storage.delete(k)
                self.store.mark_input_deleted(j["id"]); out["inputs_deleted"] += 1
            except StorageError:
                out["delete_errors"] += 1
        referenced = self.store.referenced_input_keys(); now = self.clock()
        for key, mtime in self.storage.list_keys("uploads"):
            if key not in referenced and now - mtime > self.limits.orphan_upload_age_s:
                try:
                    if self.storage.delete(key):
                        out["orphans_deleted"] += 1
                except StorageError:
                    out["delete_errors"] += 1
        out["workdirs_removed"] = self._sweep_workdirs(now)
        return out

    def _sweep_workdirs(self, now: float) -> int:
        if not os.path.isdir(self.work_root):
            return 0
        live = self.store.live_job_ids(); n = 0
        for name in os.listdir(self.work_root):
            m = _DIR_RE.match(name)
            path = os.path.join(self.work_root, name)
            if not m or not os.path.isdir(path) or m.group(1) in live:
                continue
            if now - os.path.getmtime(path) < self.limits.workdir_grace_s:
                continue
            shutil.rmtree(path, ignore_errors=True)
            if not os.path.exists(path):
                n += 1
        return n
