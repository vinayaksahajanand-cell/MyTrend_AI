"""The job-database interface. The worker, service and janitor depend on THIS, not on SQLite: the local SQLite JobStore implements it now, and a Postgres
(or other) implementation can replace it later without touching them. No database host is chosen or integrated yet.

A replacement must keep the guarantees documented in jobs.py: duplicate prevention for live idempotency keys, at most one live lease per worker, fencing
(every worker write only succeeds while the job is 'processing' AND owned by that worker_id), attempt limits, and crash recovery by lease expiry."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Dict, List, Optional, Tuple

from .errors import Code


class JobStoreError(Exception):
    """The job database could not be used (unreachable, timed out, rejected). The message is generic on purpose: no connection string, host or SQL text."""


class JobStoreBase(ABC):
    limits: object                                   # worker.config.Limits
    backend: str = "local"                           # short name shown in `health` ("local" = the SQLite file, "postgres" = the shared database)

    def ping(self) -> bool:
        """Cheap liveness check for `health`; a remote store overrides it. Never raises."""
        return True

    @abstractmethod
    def close(self) -> None: ...
    @abstractmethod
    def create(self, job_id: str, user_id: str, template_id: str, idem_key: str, input_key: str, input_key_2: Optional[str] = None) -> Tuple[str, bool]: ...
    @abstractmethod
    def get(self, job_id: str) -> Optional[Dict]: ...
    @abstractmethod
    def get_for_user(self, job_id: str, user_id: str) -> Optional[Dict]: ...
    @abstractmethod
    def counts(self) -> Dict[str, int]: ...
    @abstractmethod
    def claim(self, worker_id: str) -> Optional[Dict]: ...
    @abstractmethod
    def claim_job(self, job_id: str, worker_id: str) -> Tuple[str, Optional[Dict]]: ...
    @abstractmethod
    def heartbeat(self, job_id: str, worker_id: str) -> bool: ...
    @abstractmethod
    def set_progress(self, job_id: str, worker_id: str, pct: int) -> bool: ...
    @abstractmethod
    def complete(self, job_id: str, worker_id: str, output_key: str) -> bool: ...
    @abstractmethod
    def fail(self, job_id: str, worker_id: str, code: Code, detail: str, retryable: bool) -> Optional[str]: ...
    @abstractmethod
    def recover_stale(self) -> Dict[str, int]: ...
    @abstractmethod
    def expire_old(self) -> int: ...
    @abstractmethod
    def terminal_with_input(self) -> List[Dict]: ...
    @abstractmethod
    def mark_input_deleted(self, job_id: str) -> None: ...
    @abstractmethod
    def referenced_input_keys(self) -> set: ...
    @abstractmethod
    def live_job_ids(self) -> set: ...
