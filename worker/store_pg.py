"""Shared job store on PostgreSQL (Supabase in production): the same JobStoreBase contract as the SQLite JobStore, usable by many workers at once.
SQLite stays the default and the local/test backend (STORE_BACKEND=sqlite); this module is only imported when STORE_BACKEND=postgres, so the `psycopg` package is
needed only then (it is installed in the worker image's own venv, never in FaceFusion's).

How the guarantees of jobs.py are kept across workers
- Transactions: every multi-statement operation runs in one transaction; the connection is in autocommit mode with explicit transaction blocks.
- Claiming: claim_job locks the job row (SELECT ... FOR UPDATE), so two workers racing for the same job are serialised and the second one sees "in_progress";
  claim() picks the oldest queued job with FOR UPDATE SKIP LOCKED, so concurrent claimers never block each other and never get the same job.
- Ownership (fencing): every worker write (heartbeat, progress, complete, fail) is ONE statement with `WHERE id=... AND state='processing' AND worker_id=...`,
  so a worker that lost its lease (recovered by someone else) cannot overwrite the new owner's result.
- Duplicate prevention: the partial unique index on idem_key (live states) plus ON CONFLICT DO NOTHING; the per-user active-job limit is made race-free with a
  per-user advisory lock held for the transaction.
- Time: leases and timestamps come from the DATABASE clock (public.mytrend_now()), never from a worker's clock, so clock skew between workers cannot shorten or
  extend a lease.
- Recovery and expiry are SQL functions (public.mytrend_recover_stale / mytrend_expire_old) shared with the optional pg_cron job.
Connection handling: one connection per process, serialised by a lock (the heartbeat thread and the handler share it); a broken connection is re-opened and the
operation tried once more (an ambiguous commit is covered by the lease/fencing rules, see docs/SUPABASE_SETUP.md); timeouts are set per session; prepared statements are
disabled (safe behind a transaction pooler). Use a SESSION-mode pooler or a direct connection (the per-session SET timeouts need it). Errors surface as
JobStoreError with a generic message: the connection string (a secret) never appears in a message, a log line or repr()."""
from __future__ import annotations

import logging
import threading
from typing import Dict, List, Optional, Tuple

from .config import Limits
from .errors import Code, JobError
from .store_api import JobStoreBase, JobStoreError

log = logging.getLogger("worker.store_pg")

_T = "WITH t AS (SELECT public.mytrend_now() AS n) "                    # one timestamp per statement


class PgConnection:
    """One serialised, self-healing PostgreSQL connection (autocommit, per-session timeouts, reconnect once, generic errors). Shared by PostgresJobStore (worker role)
    and the dispatcher's store (dispatcher role); see the module docstring for the rules."""

    def __init__(self, dsn: str, *, connect=None, connect_timeout_s: int = 10, statement_timeout_ms: int = 15000,
                 lock_timeout_ms: int = 10000, application_name: str = "mytrend-worker") -> None:
        if not isinstance(dsn, str) or not dsn.startswith(("postgresql://", "postgres://")):
            raise ValueError("database URL must start with postgresql://")           # the value itself is never echoed
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError:
            raise JobStoreError("the 'psycopg' package is not installed in this environment") from None
        self._pg, self._dict_row = psycopg, dict_row
        self._dsn = dsn
        self._connect = connect or psycopg.connect
        self._timeouts = (int(statement_timeout_ms), int(lock_timeout_ms))
        self._connect_timeout, self._app = int(connect_timeout_s), application_name
        self._lock = threading.RLock()
        self._conn = None
        with self._lock:
            self._run(lambda c: None)                                                # fail fast: connect now

    def __repr__(self) -> str:                                                       # never expose the connection string
        return type(self).__name__ + "()"

    # ------------------------------------------------------------------ connection
    def _open(self) -> None:
        conn = self._connect(self._dsn, autocommit=True, connect_timeout=self._connect_timeout, prepare_threshold=None, row_factory=self._dict_row,
                             application_name=self._app)
        conn.execute("SET statement_timeout = %d" % self._timeouts[0])
        conn.execute("SET lock_timeout = %d" % self._timeouts[1])
        conn.execute("SET idle_in_transaction_session_timeout = 30000")
        self._conn = conn

    def _drop(self) -> None:
        c, self._conn = self._conn, None
        if c is not None:
            try:
                c.close()
            except Exception:
                pass

    def _run(self, fn):
        """Run fn(connection) with the lock held. A dropped connection is re-opened and the operation retried ONCE; any other database error becomes a generic JobStoreError.
        JobError (our own rule violations, e.g. too many jobs) passes through unchanged."""
        pg = self._pg
        with self._lock:
            for attempt in (1, 2):
                try:
                    if self._conn is None or self._conn.closed:
                        self._open()
                    return fn(self._conn)
                except (pg.OperationalError, pg.InterfaceError):
                    self._drop()
                    if attempt == 2:
                        raise JobStoreError("the job database is unavailable") from None
                except pg.Error:
                    raise JobStoreError("the job database rejected the request") from None

    def close(self) -> None:
        with self._lock:
            self._drop()

    def ping(self) -> bool:
        try:
            return self._run(lambda c: c.execute("SELECT 1 AS ok").fetchone()["ok"] == 1)
        except JobStoreError:
            return False



class PostgresJobStore(PgConnection, JobStoreBase):
    backend = "postgres"

    def __init__(self, dsn: str, limits: Optional[Limits] = None, claim_gate: bool = False, **kw) -> None:
        self.limits = limits or Limits()
        # claim_gate=True (migration 012 applied): a claim returns nothing while the hosted GPU controller is DRAINING or STOPPING a Pod (public.gpu_claims_blocked()). Off by default: the
        # function does not exist until the owner applies 012. Once on, an error of that check fails the claim (no job is claimed on an unreadable gate).
        self.claim_gate = bool(claim_gate)
        super().__init__(dsn, **kw)

    # ------------------------------------------------------------------ create / read
    def create(self, job_id: str, user_id: str, template_id: str, idem_key: str, input_key: str, input_key_2: Optional[str] = None) -> Tuple[str, bool]:
        """(job_id, True) when created; (id of the existing live job, False) for an identical live idempotency key. JobError(TOO_MANY_JOBS) at the per-user limit."""
        live = "('queued','processing','completed')"

        def fn(c):
            with c.transaction():
                c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (user_id,))      # serialises this user's submissions: the limit check cannot race
                row = c.execute("SELECT id FROM public.jobs WHERE idem_key = %s AND state IN " + live, (idem_key,)).fetchone()
                if row:
                    return row["id"], False
                n = c.execute("SELECT count(*) AS c FROM public.jobs WHERE user_id = %s AND state IN ('queued','processing')", (user_id,)).fetchone()["c"]
                if n >= self.limits.max_active_per_user:
                    raise JobError(Code.TOO_MANY_JOBS, "user has %d active jobs" % n)
                now = c.execute("SELECT public.mytrend_now() AS n").fetchone()["n"]
                got = c.execute("INSERT INTO public.jobs (id, user_id, template_id, idem_key, state, progress, attempts, input_key, input_key_2, created_at, updated_at) "
                                "VALUES (%s, %s, %s, %s, 'queued', 0, 0, %s, %s, %s, %s) "
                                "ON CONFLICT (idem_key) WHERE state IN " + live + " DO NOTHING RETURNING id",
                                (job_id, user_id, template_id, idem_key, input_key, input_key_2, now, now)).fetchone()
                if got is None:                                                   # another user's identical key won the race
                    row = c.execute("SELECT id FROM public.jobs WHERE idem_key = %s AND state IN " + live, (idem_key,)).fetchone()
                    return (row["id"], False) if row else (job_id, False)
                return job_id, True
        return self._run(fn)

    def get(self, job_id: str) -> Optional[Dict]:
        return self._run(lambda c: c.execute("SELECT * FROM public.jobs WHERE id = %s", (job_id,)).fetchone())

    def get_for_user(self, job_id: str, user_id: str) -> Optional[Dict]:
        r = self.get(job_id)
        return r if r and r["user_id"] == user_id else None

    def queued_ids(self, limit: int = 20) -> List[str]:
        """Oldest queued job ids (read-only, no lock, nothing claimed). The hosted Pod worker uses it to know which job to ask for; the claim itself stays `claim_job`."""
        rows = self._run(lambda c: c.execute("SELECT id FROM public.jobs WHERE state = 'queued' ORDER BY created_at, id LIMIT %s", (int(limit),)).fetchall())
        return [r["id"] for r in rows]

    def consents(self, job_id: str) -> List[dict]:
        """The stored photo declarations of one job (worker role: SELECT on public.photo_consent)."""
        return self._run(lambda c: c.execute("SELECT slot, photo_sha256, adult_confirmed, rights_confirmed, wording_version FROM public.photo_consent WHERE job_id = %s ORDER BY slot", (job_id,)).fetchall())

    def counts(self) -> Dict[str, int]:
        rows = self._run(lambda c: c.execute("SELECT state, count(*)::int AS c FROM public.jobs GROUP BY state").fetchall())
        out = {"queued": 0, "processing": 0, "completed": 0, "failed": 0}
        out.update({r["state"]: r["c"] for r in rows})
        return out

    # ------------------------------------------------------------------ worker side
    def _guard_refused(self, exc) -> bool:
        """True for the database claim guard (migration 014, SQLSTATE MT001): a claim was refused because the GPU is not ready or is draining/stopping. The transaction was rolled back:
        nothing was claimed and no attempt was used. Works with or without claim_gate: the guard protects every worker, whatever its configuration."""
        return getattr(exc, "sqlstate", None) == "MT001"

    def claim(self, worker_id: str) -> Optional[Dict]:
        def fn(c):
            try:
                with c.transaction():
                    now = c.execute("SELECT public.mytrend_now() AS n").fetchone()["n"]
                    if self.claim_gate and c.execute("SELECT public.gpu_claims_blocked() AS b").fetchone()["b"]:
                        return None                                               # the GPU is not ready, or draining or stopping: leave the job queued
                    if c.execute("SELECT 1 FROM public.jobs WHERE worker_id = %s AND state = 'processing' AND lease_until > %s LIMIT 1", (worker_id, now)).fetchone():
                        return None                                               # one live lease per worker
                    r = c.execute("SELECT id FROM public.jobs WHERE state = 'queued' ORDER BY created_at, id FOR UPDATE SKIP LOCKED LIMIT 1").fetchone()
                    if not r:
                        return None
                    return c.execute("UPDATE public.jobs SET state = 'processing', attempts = attempts + 1, worker_id = %s, lease_until = %s, started_at = %s, updated_at = %s, "
                                     "progress = 0 WHERE id = %s RETURNING *", (worker_id, now + self.limits.lease_s, now, now, r["id"])).fetchone()
            except self._pg.Error as e:
                if self._guard_refused(e):
                    return None
                raise
        return self._run(fn)

    def claim_job(self, job_id: str, worker_id: str) -> Tuple[str, Optional[Dict]]:
        """Same statuses as the SQLite store: claimed | missing | completed | failed | in_progress | worker_busy | not_ready."""
        def fn(c):
            seen = {}
            try:
                with c.transaction():
                    r = c.execute("SELECT * FROM public.jobs WHERE id = %s FOR UPDATE", (job_id,)).fetchone()      # the row lock serialises racing workers
                    seen["row"] = r
                    if not r:
                        return "missing", None
                    if r["state"] in ("completed", "failed"):
                        return r["state"], r
                    if r["state"] == "processing":
                        return "in_progress", r
                    if r["attempts"] >= self.limits.max_attempts:
                        return "not_ready", r
                    now = c.execute("SELECT public.mytrend_now() AS n").fetchone()["n"]
                    if self.claim_gate and c.execute("SELECT public.gpu_claims_blocked() AS b").fetchone()["b"]:
                        return "not_ready", r                                     # the GPU is not ready, or draining or stopping: the job stays queued
                    if c.execute("SELECT 1 FROM public.jobs WHERE worker_id = %s AND state = 'processing' AND lease_until > %s LIMIT 1", (worker_id, now)).fetchone():
                        return "worker_busy", r
                    row = c.execute("UPDATE public.jobs SET state = 'processing', attempts = attempts + 1, worker_id = %s, lease_until = %s, started_at = %s, updated_at = %s, "
                                    "progress = 0 WHERE id = %s RETURNING *", (worker_id, now + self.limits.lease_s, now, now, job_id)).fetchone()
                    return "claimed", row
            except self._pg.Error as e:
                if self._guard_refused(e):
                    return "not_ready", seen.get("row")
                raise
        return self._run(fn)

    def heartbeat(self, job_id: str, worker_id: str) -> bool:
        return self._run(lambda c: c.execute(_T + "UPDATE public.jobs SET lease_until = t.n + %s, updated_at = t.n FROM t "
                                             "WHERE id = %s AND state = 'processing' AND worker_id = %s RETURNING 1 AS ok",
                                             (self.limits.lease_s, job_id, worker_id)).fetchone() is not None)

    def set_progress(self, job_id: str, worker_id: str, pct: int) -> bool:
        pct = max(0, min(100, int(pct)))
        return self._run(lambda c: c.execute(_T + "UPDATE public.jobs SET progress = GREATEST(progress, %s), updated_at = t.n FROM t "
                                             "WHERE id = %s AND state = 'processing' AND worker_id = %s RETURNING 1 AS ok",
                                             (pct, job_id, worker_id)).fetchone() is not None)

    def complete(self, job_id: str, worker_id: str, output_key: str) -> bool:
        return self._run(lambda c: c.execute(_T + "UPDATE public.jobs SET state = 'completed', progress = 100, output_key = %s, error_code = NULL, internal_detail = NULL, "
                                             "lease_until = NULL, finished_at = t.n, updated_at = t.n FROM t "
                                             "WHERE id = %s AND state = 'processing' AND worker_id = %s RETURNING 1 AS ok",
                                             (output_key, job_id, worker_id)).fetchone() is not None)

    def fail(self, job_id: str, worker_id: str, code: Code, detail: str, retryable: bool) -> Optional[str]:
        """'queued' (retry scheduled), 'failed', or None when this worker no longer owns the job. One statement: the decision and the write cannot be separated."""
        retry = "(%(retry)s::boolean AND attempts < %(maxa)s::integer)"
        sql = (_T + "UPDATE public.jobs SET state = CASE WHEN " + retry + " THEN 'queued' ELSE 'failed' END, "
               "progress = CASE WHEN " + retry + " THEN 0 ELSE progress END, worker_id = CASE WHEN " + retry + " THEN NULL ELSE worker_id END, "
               "lease_until = NULL, error_code = %(code)s, internal_detail = %(detail)s, "
               "finished_at = CASE WHEN " + retry + " THEN finished_at ELSE t.n END, updated_at = t.n FROM t "
               "WHERE id = %(id)s AND state = 'processing' AND worker_id = %(w)s RETURNING state")
        params = {"retry": bool(retryable), "maxa": self.limits.max_attempts, "code": code.value, "detail": detail[:500], "id": job_id, "w": worker_id}
        row = self._run(lambda c: c.execute(sql, params).fetchone())
        return row["state"] if row else None

    # ------------------------------------------------------------------ janitor side
    def recover_stale(self) -> Dict[str, int]:
        r = self._run(lambda c: c.execute("SELECT requeued, failed FROM public.mytrend_recover_stale(%s)", (self.limits.max_attempts,)).fetchone())
        return {"requeued": r["requeued"], "failed": r["failed"]}

    def expire_old(self) -> int:
        return self._run(lambda c: c.execute("SELECT public.mytrend_expire_old(%s) AS n", (float(self.limits.max_job_age_s),)).fetchone()["n"])

    def terminal_with_input(self) -> List[Dict]:
        return self._run(lambda c: c.execute("SELECT id, input_key, input_key_2 FROM public.jobs WHERE state IN ('completed','failed') AND input_deleted = 0 AND (input_key IS NOT NULL OR input_key_2 IS NOT NULL)").fetchall())

    def mark_input_deleted(self, job_id: str) -> None:
        self._run(lambda c: c.execute(_T + "UPDATE public.jobs SET input_deleted = 1, updated_at = t.n FROM t WHERE id = %s", (job_id,)))

    def referenced_input_keys(self) -> set:
        rows = self._run(lambda c: c.execute("SELECT input_key, input_key_2 FROM public.jobs WHERE input_deleted = 0 AND (input_key IS NOT NULL OR input_key_2 IS NOT NULL)").fetchall())
        return {k for r in rows for k in (r["input_key"], r["input_key_2"]) if k}

    def live_job_ids(self) -> set:
        rows = self._run(lambda c: c.execute("SELECT id FROM public.jobs WHERE state = 'processing' AND lease_until >= public.mytrend_now()").fetchall())
        return {r["id"] for r in rows}
