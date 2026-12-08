"""Job store: state machine, duplicate prevention, per-user limit, leases, crash recovery, retry limits. SQLite (standard library) now; the SQL is kept
portable (plain statements, a partial unique index) for the planned Postgres jobs table.

States: queued -> processing -> completed | failed   (a retryable infrastructure failure sends processing back to queued, at most max_attempts runs).
Guarantees
- Duplicate prevention: a UNIQUE partial index on idem_key (queued/processing/completed rows), so concurrent identical submissions cannot both be created.
- A worker holds at most one live lease (one active job per GPU worker).
- Fencing: every write by a worker (heartbeat, progress, complete, fail) only succeeds while the job is still 'processing' AND owned by that worker_id, so a
  worker that lost its lease (recovered by the janitor, or re-claimed) cannot overwrite the new owner's result.
- Crash recovery: recover_stale() requeues expired leases, or fails them with WORKER_LOST once max_attempts is reached.
"""
from __future__ import annotations

import contextlib
import secrets
import sqlite3
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

from .config import Limits
from .errors import Code, JobError, category, user_message
from .store_api import JobStoreBase

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  template_id TEXT NOT NULL,
  idem_key TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('queued','processing','completed','failed')),
  progress INTEGER NOT NULL DEFAULT 0,
  attempts INTEGER NOT NULL DEFAULT 0,
  input_key TEXT,
  input_key_2 TEXT,
  output_key TEXT,
  error_code TEXT,
  internal_detail TEXT,
  worker_id TEXT,
  lease_until REAL,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL,
  started_at REAL,
  finished_at REAL,
  input_deleted INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_jobs_idem_live ON jobs (idem_key) WHERE state IN ('queued','processing','completed');
CREATE INDEX IF NOT EXISTS ix_jobs_state_created ON jobs (state, created_at);
CREATE INDEX IF NOT EXISTS ix_jobs_user_state ON jobs (user_id, state);
CREATE TABLE IF NOT EXISTS photo_consent (
  job_id TEXT NOT NULL, slot INTEGER NOT NULL CHECK (slot IN (1,2)), user_id TEXT NOT NULL, photo_sha256 TEXT NOT NULL,
  adult_confirmed INTEGER NOT NULL CHECK (adult_confirmed = 1), rights_confirmed INTEGER NOT NULL CHECK (rights_confirmed = 1),
  wording_version TEXT NOT NULL, attested_at REAL NOT NULL,
  PRIMARY KEY (job_id, slot)
);
"""

TERMINAL = ("completed", "failed")


def new_job_id() -> str:
    return secrets.token_hex(12)


class JobStore(JobStoreBase):
    backend = "local"

    def __init__(self, path: str = ":memory:", limits: Optional[Limits] = None, clock: Callable[[], float] = time.time) -> None:
        self.limits = limits or Limits()
        self.clock = clock
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=30)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.executescript(SCHEMA)
            if "input_key_2" not in {r["name"] for r in self._db.execute("PRAGMA table_info(jobs)").fetchall()}:      # a database file made before two-person templates
                self._db.execute("ALTER TABLE jobs ADD COLUMN input_key_2 TEXT")

    def consents(self, job_id: str) -> List[dict]:
        """The stored photo declarations of one job (the local twin of PostgresJobStore.consents; the API writes them with the job)."""
        with self._lock:
            rows = self._db.execute("SELECT slot, photo_sha256, adult_confirmed, rights_confirmed, wording_version FROM photo_consent WHERE job_id = ? ORDER BY slot", (job_id,)).fetchall()
        return [{"slot": r["slot"], "photo_sha256": r["photo_sha256"], "adult_confirmed": bool(r["adult_confirmed"]), "rights_confirmed": bool(r["rights_confirmed"]),
                 "wording_version": r["wording_version"]} for r in rows]

    def close(self) -> None:
        with self._lock:
            self._db.close()

    @contextlib.contextmanager
    def _txn(self):
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            else:
                self._db.execute("COMMIT")

    @staticmethod
    def _fenced(db, job_id: str, worker_id: str):
        return db.execute("SELECT * FROM jobs WHERE id=? AND state='processing' AND worker_id=?", (job_id, worker_id)).fetchone()

    # ------------------------------------------------------------------ create / read
    def create(self, job_id: str, user_id: str, template_id: str, idem_key: str, input_key: str, input_key_2: Optional[str] = None) -> Tuple[str, bool]:
        """Return (job_id, created). If an identical live job exists, return ITS id and created=False (the caller discards its duplicate upload).
        Raises JobError(TOO_MANY_JOBS) when the user already has max_active_per_user queued/processing jobs."""
        now = self.clock()
        with self._txn() as db:
            row = db.execute("SELECT id FROM jobs WHERE idem_key=? AND state IN ('queued','processing','completed')", (idem_key,)).fetchone()
            if row:
                return row["id"], False
            n = db.execute("SELECT COUNT(*) AS c FROM jobs WHERE user_id=? AND state IN ('queued','processing')", (user_id,)).fetchone()["c"]
            if n >= self.limits.max_active_per_user:
                raise JobError(Code.TOO_MANY_JOBS, "user has %d active jobs" % n)
            db.execute("INSERT INTO jobs (id,user_id,template_id,idem_key,state,progress,attempts,input_key,input_key_2,created_at,updated_at) VALUES (?,?,?,?,'queued',0,0,?,?,?,?)",
                       (job_id, user_id, template_id, idem_key, input_key, input_key_2, now, now))
        return job_id, True

    def get(self, job_id: str) -> Optional[Dict]:
        with self._lock:
            r = self._db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return dict(r) if r else None

    def get_for_user(self, job_id: str, user_id: str) -> Optional[Dict]:
        """Owner-only read. Someone else's job id looks exactly like a missing id."""
        r = self.get(job_id)
        return r if r and r["user_id"] == user_id else None

    def queued_ids(self, limit: int = 20) -> List[str]:
        """Oldest queued job ids (read-only; same contract as PostgresJobStore.queued_ids)."""
        with self._lock:
            return [r["id"] for r in self._db.execute("SELECT id FROM jobs WHERE state='queued' ORDER BY created_at, rowid LIMIT ?", (int(limit),)).fetchall()]

    def counts(self) -> Dict[str, int]:
        with self._lock:
            rows = self._db.execute("SELECT state, COUNT(*) AS c FROM jobs GROUP BY state").fetchall()
        out = {"queued": 0, "processing": 0, "completed": 0, "failed": 0}
        out.update({r["state"]: r["c"] for r in rows})
        return out

    # ------------------------------------------------------------------ worker side
    def claim(self, worker_id: str) -> Optional[Dict]:
        """Oldest queued job -> processing for this worker. A worker with a live lease gets nothing (one active job per GPU worker)."""
        now = self.clock()
        with self._txn() as db:
            if db.execute("SELECT 1 FROM jobs WHERE worker_id=? AND state='processing' AND lease_until>?", (worker_id, now)).fetchone():
                return None
            r = db.execute("SELECT id FROM jobs WHERE state='queued' ORDER BY created_at, rowid LIMIT 1").fetchone()
            if not r:
                return None
            db.execute("UPDATE jobs SET state='processing', attempts=attempts+1, worker_id=?, lease_until=?, started_at=?, updated_at=?, progress=0 WHERE id=?",
                       (worker_id, now + self.limits.lease_s, now, now, r["id"]))
            row = db.execute("SELECT * FROM jobs WHERE id=?", (r["id"],)).fetchone()
        return dict(row)

    def claim_job(self, job_id: str, worker_id: str) -> Tuple[str, Optional[Dict]]:
        """Claim THIS job (the Serverless platform tells us which one). Returns (status, row):
        claimed | missing | completed | failed (already finished: duplicate delivery, nothing to do) | in_progress (someone else holds a live lease, or a stale
        lease the janitor has not recovered yet) | worker_busy (this worker already holds another live lease) | not_ready (queued but attempts exhausted).
        Only a queued job is ever claimed; the one-live-lease-per-worker and attempt rules are the same as claim()."""
        now = self.clock()
        with self._txn() as db:
            r = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not r:
                return "missing", None
            if r["state"] in ("completed", "failed"):
                return r["state"], dict(r)
            if r["state"] == "processing":
                return "in_progress", dict(r)
            if r["attempts"] >= self.limits.max_attempts:
                return "not_ready", dict(r)
            if db.execute("SELECT 1 FROM jobs WHERE worker_id=? AND state='processing' AND lease_until>?", (worker_id, now)).fetchone():
                return "worker_busy", dict(r)
            db.execute("UPDATE jobs SET state='processing', attempts=attempts+1, worker_id=?, lease_until=?, started_at=?, updated_at=?, progress=0 WHERE id=?",
                       (worker_id, now + self.limits.lease_s, now, now, job_id))
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return "claimed", dict(row)

    def heartbeat(self, job_id: str, worker_id: str) -> bool:
        now = self.clock()
        with self._txn() as db:
            if not self._fenced(db, job_id, worker_id):
                return False
            db.execute("UPDATE jobs SET lease_until=?, updated_at=? WHERE id=?", (now + self.limits.lease_s, now, job_id))
        return True

    def set_progress(self, job_id: str, worker_id: str, pct: int) -> bool:
        now = self.clock(); pct = max(0, min(100, int(pct)))
        with self._txn() as db:
            if not self._fenced(db, job_id, worker_id):
                return False
            db.execute("UPDATE jobs SET progress=MAX(progress, ?), updated_at=? WHERE id=?", (pct, now, job_id))
        return True

    def complete(self, job_id: str, worker_id: str, output_key: str) -> bool:
        now = self.clock()
        with self._txn() as db:
            if not self._fenced(db, job_id, worker_id):
                return False
            db.execute("UPDATE jobs SET state='completed', progress=100, output_key=?, error_code=NULL, internal_detail=NULL, lease_until=NULL, finished_at=?, updated_at=? WHERE id=?",
                       (output_key, now, now, job_id))
        return True

    def fail(self, job_id: str, worker_id: str, code: Code, detail: str, retryable: bool) -> Optional[str]:
        """Return 'queued' (retry scheduled), 'failed', or None when this worker no longer owns the job."""
        now = self.clock()
        with self._txn() as db:
            row = self._fenced(db, job_id, worker_id)
            if not row:
                return None
            if retryable and row["attempts"] < self.limits.max_attempts:
                db.execute("UPDATE jobs SET state='queued', progress=0, worker_id=NULL, lease_until=NULL, error_code=?, internal_detail=?, updated_at=? WHERE id=?",
                           (code.value, detail[:500], now, job_id))
                return "queued"
            db.execute("UPDATE jobs SET state='failed', error_code=?, internal_detail=?, lease_until=NULL, finished_at=?, updated_at=? WHERE id=?",
                       (code.value, detail[:500], now, now, job_id))
            return "failed"

    # ------------------------------------------------------------------ janitor side
    def recover_stale(self) -> Dict[str, int]:
        """Jobs whose worker stopped sending heartbeats: requeue (attempts left) or fail with WORKER_LOST."""
        now = self.clock(); out = {"requeued": 0, "failed": 0}
        with self._txn() as db:
            for r in db.execute("SELECT id, attempts FROM jobs WHERE state='processing' AND lease_until<?", (now,)).fetchall():
                if r["attempts"] >= self.limits.max_attempts:
                    db.execute("UPDATE jobs SET state='failed', error_code=?, internal_detail='worker stopped (lease expired)', lease_until=NULL, finished_at=?, updated_at=? WHERE id=?",
                               (Code.WORKER_LOST.value, now, now, r["id"])); out["failed"] += 1
                else:
                    db.execute("UPDATE jobs SET state='queued', progress=0, worker_id=NULL, lease_until=NULL, error_code=?, internal_detail='worker stopped (lease expired)', updated_at=? WHERE id=?",
                               (Code.WORKER_LOST.value, now, r["id"])); out["requeued"] += 1
        return out

    def expire_old(self) -> int:
        """Backstop: a job that is still queued/processing after max_job_age_s is failed (EXPIRED) so its photo can be deleted."""
        now = self.clock(); cutoff = now - self.limits.max_job_age_s
        with self._txn() as db:
            ids = [r["id"] for r in db.execute("SELECT id FROM jobs WHERE state IN ('queued','processing') AND created_at<?", (cutoff,)).fetchall()]
            for i in ids:
                db.execute("UPDATE jobs SET state='failed', error_code=?, internal_detail='job exceeded maximum age', worker_id=NULL, lease_until=NULL, finished_at=?, updated_at=? WHERE id=?",
                           (Code.EXPIRED.value, now, now, i))
        return len(ids)

    def terminal_with_input(self) -> List[Dict]:
        with self._lock:
            rows = self._db.execute("SELECT id, input_key, input_key_2 FROM jobs WHERE state IN ('completed','failed') AND input_deleted=0 AND (input_key IS NOT NULL OR input_key_2 IS NOT NULL)").fetchall()
        return [dict(r) for r in rows]

    def mark_input_deleted(self, job_id: str) -> None:
        with self._txn() as db:
            db.execute("UPDATE jobs SET input_deleted=1, updated_at=? WHERE id=?", (self.clock(), job_id))

    def referenced_input_keys(self) -> set:
        with self._lock:
            rows = self._db.execute("SELECT input_key, input_key_2 FROM jobs WHERE input_deleted=0 AND (input_key IS NOT NULL OR input_key_2 IS NOT NULL)").fetchall()
        return {k for r in rows for k in (r["input_key"], r["input_key_2"]) if k}

    def live_job_ids(self) -> set:
        """Jobs with a live lease (a work folder of such a job must not be removed)."""
        now = self.clock()
        with self._lock:
            rows = self._db.execute("SELECT id FROM jobs WHERE state='processing' AND lease_until>=?", (now,)).fetchall()
        return {r["id"] for r in rows}


def public_view(row: Dict) -> Dict:
    """What an end user may see: whitelisted fields only. No keys, paths, worker ids, attempt counts, internal details or raw error codes."""
    state = row["state"]
    if state == "queued":
        msg = "Your video is waiting in line."
    elif state == "processing":
        msg = "Creating your video."
    elif state == "completed":
        msg = "Your video is ready."
    else:
        try:
            code = Code(row["error_code"])
        except (ValueError, TypeError):
            code = Code.INTERNAL
        msg = user_message(code)
    view = {"job_id": row["id"], "template_id": row["template_id"], "state": state, "progress": int(row["progress"]), "message": msg,
            "created_at": row["created_at"], "finished_at": row["finished_at"]}
    if state == "failed":
        try:
            view["category"] = category(Code(row["error_code"]))
        except (ValueError, TypeError):
            view["category"] = "service"
        view["can_retry"] = True
    return view
