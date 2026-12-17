"""Event re-dispatch (Gate 2B): makes sure every QUEUED job has a Serverless event on its way, including jobs that were queued again after a worker died, a retry, or
a shutdown. The platform delivers an event once and never redelivers a normal return, so something has to notice 'queued' jobs and send the event again. Design and
cost bounds: docs/DISPATCH_DESIGN.md. Database side (selection, bookkeeping, caps, backoff): infra/sql/003_dispatch.sql.

One sweep (Dispatcher.sweep):
  1. maintenance (in the database): expired leases requeued or failed with WORKER_LOST, over-age jobs failed, jobs that used every dispatch failed with DISPATCH_FAILED;
  2. pick the jobs that are DUE (queued, not yet sent, or last sent longer ago than the doubling backoff, and under the lifetime cap), marking them as sent atomically;
  3. send ONE event per picked job through a Transport; the event is only {"input": {"job_id": ...}} (no photo, no personal data);
  4. a successful send records the platform's request id; a failed send (network, 429, 5xx) GIVES THE DISPATCH BACK, so it is not counted against the job.
At-least-once: an event may arrive twice (a lost answer, a re-send after a slow cold start); that is harmless because a worker claims a job atomically and a duplicate
event only reports the job's state. Several dispatchers may run at once (the pick uses FOR UPDATE SKIP LOCKED).
Safety: a circuit breaker stops a sweep after `breaker_failures` consecutive retryable failures (the run loop then waits longer); a FATAL answer (bad API key, unknown
endpoint, bad request) stops the dispatcher for good instead of looping and spending; the API key is never logged, printed, put in an exception or shown by repr().
The dispatcher uses its own database role (EXECUTE on the dispatch functions only, no access to the jobs table)."""
from __future__ import annotations

import http.client
import json
import logging
import re
import threading
import time
import urllib.parse
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from .store_api import JobStoreError
from .store_pg import PgConnection

log = logging.getLogger("worker.dispatch")
JOB_ID_RE = re.compile(r"[0-9a-f]{24}")
REQ_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,100}")
ENDPOINT_RE = re.compile(r"[A-Za-z0-9]{6,40}")
MAX_RESPONSE_BYTES = 64 * 1024


@dataclass(frozen=True)
class DispatchLimits:
    base_delay_s: float = 120.0        # wait before the first re-send; doubles each time (a cold start of the big image can take minutes)
    max_dispatches: int = 4            # events per job in its whole life; then the job is failed with DISPATCH_FAILED (120+240+480+960 s = 30 min at most)
    per_sweep: int = 20                # at most this many events per sweep
    max_attempts: int = 2              # must equal worker Limits.max_attempts
    max_job_age_s: float = 86400.0     # must equal worker Limits.max_job_age_s
    breaker_failures: int = 3          # consecutive retryable failures that end a sweep early

    def __post_init__(self) -> None:
        if self.base_delay_s < 1 or self.max_dispatches < 1 or self.per_sweep < 1 or self.max_attempts < 1 or self.max_job_age_s < 1 or self.breaker_failures < 1:
            raise ValueError("dispatch limits must be positive (base_delay_s at least 1)")


@dataclass
class SendResult:
    outcome: str                        # "ok" | "retry" | "fatal"
    request_id: Optional[str] = None
    reason: str = ""                    # a fixed word, never a response body


class Transport(ABC):
    @abstractmethod
    def send(self, job_id: str) -> SendResult: ...


class RunPodTransport(Transport):
    """POST <base>/<endpoint>/run with {"input": {"job_id": ...}} and a Bearer key. The URL shape and the answer {"id", "status"} are from RunPod's public docs, read
    second-hand (UNVERIFIED). Built and tested only against a LOCAL stand-in server: this class has never contacted RunPod."""

    def __init__(self, endpoint_id: str, api_key: str, *, base_url: str = "https://api.runpod.ai/v2", timeout_s: float = 15.0) -> None:
        if not isinstance(endpoint_id, str) or not ENDPOINT_RE.fullmatch(endpoint_id):
            raise ValueError("invalid endpoint id")
        if not isinstance(api_key, str) or not api_key or any(c in api_key for c in "\r\n"):
            raise ValueError("invalid API key")                                   # the value is never echoed
        u = urllib.parse.urlparse(base_url)
        if u.scheme not in ("http", "https") or not u.hostname or u.query or u.fragment:
            raise ValueError("base_url must look like https://host[:port][/path]")
        self._scheme, self._host, self._port, self._base = u.scheme, u.hostname, u.port, u.path.rstrip("/")
        self._endpoint, self._key, self._timeout = endpoint_id, api_key, float(timeout_s)

    def __repr__(self) -> str:
        return "RunPodTransport()"                                                # no endpoint, no key

    @property
    def host(self) -> str:
        return self._host

    def send(self, job_id: str) -> SendResult:
        if not isinstance(job_id, str) or not JOB_ID_RE.fullmatch(job_id):
            return SendResult("fatal", reason="bad_job_id")
        body = json.dumps({"input": {"job_id": job_id}}).encode("utf-8")
        path = "%s/%s/run" % (self._base, self._endpoint)
        try:
            conn = (http.client.HTTPSConnection if self._scheme == "https" else http.client.HTTPConnection)(self._host, self._port, timeout=self._timeout)
            try:
                conn.request("POST", path, body=body, headers={"Authorization": "Bearer " + self._key, "Content-Type": "application/json",
                                                               "Content-Length": str(len(body)), "Accept": "application/json"})
                resp = conn.getresponse()
                status, data = resp.status, resp.read(MAX_RESPONSE_BYTES + 1)
            finally:
                conn.close()
        except (OSError, http.client.HTTPException):                               # includes timeouts and refused connections
            return SendResult("retry", reason="network")
        if status == 200:
            try:
                doc = json.loads(data[:MAX_RESPONSE_BYTES].decode("utf-8"))
                rid = doc.get("id") if isinstance(doc, dict) else None
            except (ValueError, UnicodeDecodeError):
                rid = None
            if isinstance(rid, str) and REQ_ID_RE.fullmatch(rid):
                return SendResult("ok", request_id=rid)
            return SendResult("retry", reason="bad_response")
        if status in (401, 403):
            return SendResult("fatal", reason="unauthorized")
        if status == 404:
            return SendResult("fatal", reason="endpoint_not_found")
        if status in (400, 422):
            return SendResult("fatal", reason="bad_request")
        if status == 409:                                                            # RunPod: ENDPOINT_PAUSED (max workers is 0); an operator setting, so stop and say so
            return SendResult("fatal", reason="endpoint_paused")
        if status in (408, 425, 429) or 500 <= status <= 599:
            return SendResult("retry", reason="http_%d" % status)
        return SendResult("fatal", reason="unexpected_status")


class PostgresDispatchStore(PgConnection):
    """The dispatcher's view of the database: five SECURITY DEFINER functions, nothing else (the role has no table privileges)."""

    def __init__(self, dsn: str, **kw) -> None:
        kw.setdefault("application_name", "mytrend-dispatcher")
        super().__init__(dsn, **kw)

    def maintenance(self, lim: DispatchLimits) -> Dict[str, int]:
        r = self._run(lambda c: c.execute("SELECT requeued, failed, expired, exhausted FROM public.mytrend_dispatch_maintenance(%s, %s, %s, %s)",
                                          (lim.max_attempts, float(lim.max_job_age_s), float(lim.base_delay_s), lim.max_dispatches)).fetchone())
        return {"requeued": r["requeued"], "failed": r["failed"], "expired": r["expired"], "exhausted": r["exhausted"]}

    def sweep(self, lim: DispatchLimits) -> List[Tuple[str, int]]:
        rows = self._run(lambda c: c.execute("SELECT job_id, dispatch_no FROM public.mytrend_dispatch_sweep(%s, %s, %s)",
                                             (lim.per_sweep, float(lim.base_delay_s), lim.max_dispatches)).fetchall())
        return [(r["job_id"], r["dispatch_no"]) for r in rows]

    def record(self, job_id: str, request_id: str) -> bool:
        return bool(self._run(lambda c: c.execute("SELECT public.mytrend_dispatch_record(%s, %s) AS ok", (job_id, request_id)).fetchone()["ok"]))

    def release(self, job_id: str) -> bool:
        return bool(self._run(lambda c: c.execute("SELECT public.mytrend_dispatch_release(%s) AS ok", (job_id,)).fetchone()["ok"]))

    def stats(self) -> Dict:
        r = self._run(lambda c: c.execute("SELECT queued, processing, oldest_queued_age_s, dispatch_failed FROM public.mytrend_dispatch_stats()").fetchone())
        return dict(r)


@dataclass
class SweepReport:
    maintenance: Dict[str, int] = field(default_factory=dict)
    sent: List[str] = field(default_factory=list)
    released: List[str] = field(default_factory=list)       # picked but not sent (failed send, breaker, fatal): their dispatch was given back
    breaker_tripped: bool = False
    fatal: Optional[str] = None                              # fixed reason word when the dispatcher must stop

    def summary(self) -> Dict:
        return {"maintenance": self.maintenance, "sent": len(self.sent), "released": len(self.released), "breaker_tripped": self.breaker_tripped, "fatal": self.fatal}


class Dispatcher:
    def __init__(self, store, transport: Transport, limits: Optional[DispatchLimits] = None) -> None:
        self.store, self.transport, self.lim = store, transport, limits or DispatchLimits()
        self.fatal: Optional[str] = None

    def _release(self, job_id: str, rep: SweepReport) -> None:
        rep.released.append(job_id)
        try:
            self.store.release(job_id)
        except JobStoreError:
            log.warning("could not give a dispatch back", extra={"event": "dispatch_release_error", "job_id": job_id})   # the backoff covers it

    def sweep(self) -> SweepReport:
        """One round. A sweep after a fatal answer is refused. Raises JobStoreError when the database is unavailable (the run loop backs off)."""
        if self.fatal:
            raise RuntimeError("the dispatcher stopped after a fatal answer: " + self.fatal)
        rep = SweepReport()
        rep.maintenance = self.store.maintenance(self.lim)
        picked = self.store.sweep(self.lim)
        consecutive = 0
        for i, (job_id, no) in enumerate(picked):
            try:
                res = self.transport.send(job_id)
            except Exception:                                                      # a transport bug must not lose the pick or crash the loop
                res = SendResult("retry", reason="exception")
            if res.outcome == "ok":
                consecutive = 0
                rep.sent.append(job_id)
                log.info("event sent job=%s dispatch_no=%s", job_id, no, extra={"event": "dispatch_sent", "job_id": job_id, "dispatch_no": no})      # in the message text: the run script prints only the message
                try:
                    if res.request_id:
                        self.store.record(job_id, res.request_id)
                except JobStoreError:
                    pass
                continue
            self._release(job_id, rep)
            if res.outcome == "fatal":
                for rest, _n in picked[i + 1:]:
                    self._release(rest, rep)
                rep.fatal = self.fatal = res.reason or "fatal"
                log.error("fatal answer, the dispatcher stops job=%s reason=%s", job_id, rep.fatal, extra={"event": "dispatch_fatal", "reason": rep.fatal})   # the reason is a short code (never the key)
                break
            consecutive += 1
            log.warning("event not sent, will retry job=%s reason=%s", job_id, res.reason, extra={"event": "dispatch_retry", "job_id": job_id, "reason": res.reason})
            if consecutive >= self.lim.breaker_failures:
                for rest, _n in picked[i + 1:]:
                    self._release(rest, rep)
                rep.breaker_tripped = True
                break
        return rep

    def run_forever(self, interval_s: float = 30.0, stop: Optional[threading.Event] = None, sleep: Callable[[float], None] = time.sleep, max_backoff_s: float = 300.0) -> str:
        """Sweep until `stop` is set ('stopped') or a fatal answer arrives ('fatal'). After a tripped breaker or a database outage the wait grows (60 s, 120 s, ... up to
        max_backoff_s) and resets after a clean sweep."""
        backoff = 0.0
        while not (stop and stop.is_set()):
            delay = interval_s
            try:
                rep = self.sweep()
                if rep.fatal:
                    return "fatal"
                if rep.breaker_tripped:
                    backoff = min(max_backoff_s, max(60.0, backoff * 2))
                    delay = backoff
                else:
                    backoff = 0.0
            except JobStoreError:
                backoff = min(max_backoff_s, max(60.0, backoff * 2))
                delay = backoff
                log.error("database unavailable, backing off", extra={"event": "dispatch_store_error", "wait_s": delay})
            if stop is not None and sleep is time.sleep:
                stop.wait(delay)
            else:
                sleep(delay)
        return "stopped"
