"""Durable GPU budget / session / controller-lease ledger (Stage C2.1 + C2.2). Design and limits: docs/GPU_LEDGER.md. Schema: infra/sql/010_gpu_controller.sql.

Two implementations of ONE contract (the shared tests in worker/tests/test_gpu_ledger.py run against both):
  MemoryGpuLedger    in-process, fake clock; for tests and development. Not durable, one process only.
  PostgresGpuLedger  calls the SECURITY DEFINER functions of migration 010 as role `mytrend_controller`. Time is the DATABASE clock.

Rules that hold for both:
  * Every mutating call carries (holder, fencing token) and is rejected with reason `stale_lease` when that pair is not the CURRENT, UNEXPIRED lease. A stale controller cannot change durable state.
  * Results are plain dicts: {"ok": True, ...} or {"ok": False, "reason": "<code>"}. A refusal is a normal result, not an exception.
  * A database failure raises GpuLedgerError. Mutating calls are NEVER retried automatically (the first attempt may have committed); the caller must fail closed and, for a provider action, treat the outcome as UNKNOWN.
  * Limits are only ever read here. Nothing in this module inserts, raises or clamps a limit: a request above the owner's ceiling is refused.
  * No secret, URL or provider key passes through this module.
"""
from __future__ import annotations

import abc
import re
import threading
import time
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional

DAY_S = 86400.0
_POD = re.compile(r"^[a-z0-9]{6,32}$")
_HOLDER = re.compile(r"^[A-Za-z0-9_.:-]{8,64}$")
_KIND = re.compile(r"^[a-z_]{1,40}$")
OPEN_STATES = ("starting", "initializing", "active", "draining", "stopping")
CLOSED_STATES = ("ended", "abandoned")
UNRESOLVED = ("intended", "authorized", "unknown")


class GpuLedgerError(Exception):
    """The ledger database could not be used. The message never contains a URL, user or database text."""


def utc_day_start(t: float) -> float:
    return (t // DAY_S) * DAY_S


class GpuLedger(abc.ABC):
    """The contract. All times are epoch seconds on the ledger's own clock."""

    @abc.abstractmethod
    def acquire_lease(self, holder: str, ttl_s: float) -> Dict[str, Any]: ...
    @abc.abstractmethod
    def renew_lease(self, holder: str, fencing: int, ttl_s: float) -> Dict[str, Any]: ...
    @abc.abstractmethod
    def release_lease(self, holder: str, fencing: int) -> Dict[str, Any]: ...
    @abc.abstractmethod
    def mark_recovered(self, holder: str, fencing: int) -> Dict[str, Any]: ...
    @abc.abstractmethod
    def budget_status(self) -> Dict[str, Any]: ...
    @abc.abstractmethod
    def open_session(self, holder: str, fencing: int, pod_id: str, rate: float, req_session_cap: float, req_daily_cap: float, req_max_starts: int,
                     expected_job_s: float, margin_usd: float) -> Dict[str, Any]: ...
    @abc.abstractmethod
    def set_session_state(self, holder: str, fencing: int, session_id: int, new_state: str, reason: str = "") -> Dict[str, Any]: ...
    @abc.abstractmethod
    def adopt_session(self, holder: str, fencing: int, session_id: int) -> Dict[str, Any]: ...
    @abc.abstractmethod
    def note_job(self, holder: str, fencing: int, session_id: int, kind: str) -> Dict[str, Any]: ...
    @abc.abstractmethod
    def record_event(self, holder: str, fencing: int, session_id: Optional[int], kind: str, detail: str = "") -> Dict[str, Any]: ...
    @abc.abstractmethod
    def begin_drain(self, holder: str, fencing: int, session_id: int, ttl_s: float) -> Dict[str, Any]: ...
    @abc.abstractmethod
    def hold_gate(self, holder: str, fencing: int, ttl_s: float) -> Dict[str, Any]: ...
    @abc.abstractmethod
    def stop_if_idle(self, holder: str, fencing: int, session_id: int, reason: str = "") -> Dict[str, Any]: ...
    @abc.abstractmethod
    def claims_blocked(self) -> bool: ...
    @abc.abstractmethod
    def intend_action(self, holder: str, fencing: int, session_id: Optional[int], pod_id: str, kind: str, ttl_s: float = 60.0) -> Dict[str, Any]: ...
    @abc.abstractmethod
    def authorize_action(self, holder: str, fencing: int, action_id: int, call_timeout_s: float, margin_s: float) -> Dict[str, Any]: ...
    @abc.abstractmethod
    def resolve_action(self, holder: str, fencing: int, action_id: int, outcome: str, detail: str = "") -> Dict[str, Any]: ...
    @abc.abstractmethod
    def reconcile_action(self, holder: str, fencing: int, action_id: int, verdict: str, detail: str = "") -> Dict[str, Any]: ...
    @abc.abstractmethod
    def recover_actions(self, holder: str, fencing: int) -> Dict[str, Any]: ...
    # -- C2.5 (migrations 013 and 014)
    @abc.abstractmethod
    def pause_state(self) -> Dict[str, Any]: ...                      # {"paused", "kind", "reason", "set_at", "session_id", "consecutive_unready"}; raises GpuLedgerError when unreadable
    @abc.abstractmethod
    def set_pause(self, holder: str, fencing: int, session_id: Optional[int], kind: str, reason: str = "") -> Dict[str, Any]: ...
    @abc.abstractmethod
    def mark_ready(self, holder: str, fencing: int, session_id: int, evidence: Dict[str, Any]) -> Dict[str, Any]: ...    # the ONLY route from initializing to active
    @abc.abstractmethod
    def gate_guard_ok(self) -> bool: ...


PAUSE_KINDS = ("readiness_fatal", "readiness_persistent", "start_failures")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_FP = re.compile(r"^SHA256:[A-Za-z0-9+/]{43}$")
_BOOT = re.compile(r"^[A-Za-z0-9:._-]{8,128}$")


def evidence_shape_ok(ev: Any) -> bool:
    """The SHAPE the database accepts (migration 014). Not proof of anything: the controller derives the values itself."""
    try:
        return (isinstance(ev, dict) and len(str(ev)) <= 1500 and bool(_SHA.match(str(ev.get("manifest_sha256", "")))) and bool(_SHA.match(str(ev.get("agent_sha256", ""))))
                and bool(_FP.match(str(ev.get("host_key_fingerprint", "")))) and bool(_BOOT.match(str(ev.get("pod_boot", "")))) and isinstance(ev.get("models_checked"), int)
                and not isinstance(ev.get("models_checked"), bool) and 1 <= ev["models_checked"] <= 999)
    except Exception:
        return False


# ====================================================================== in-memory implementation
class MemoryGpuLedger(GpuLedger):
    """Same rules as the SQL functions, line for line. `clock` is a callable returning epoch seconds (tests pass a fake). Thread-safe through one lock, like the
    row lock of the database."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._lock = threading.RLock()
        self.limits: Optional[Dict[str, float]] = None
        self.lease: Dict[str, Any] = {"holder": None, "fencing": 0, "until": None, "recovered": 0}
        self.sessions: List[Dict[str, Any]] = []
        self.actions: List[Dict[str, Any]] = []
        self.events: List[Dict[str, Any]] = []
        self.attempts: List[Dict[str, Any]] = []
        self.gate: Dict[str, Any] = {"holder": None, "fencing": 0, "until": None}      # claim gate (migration 012)
        self.demand_source: Optional[Callable[[], Optional[tuple]]] = None              # stands in for the jobs table: (queued, processing) or None = unknown
        self.pause: Dict[str, Any] = {"paused": False, "kind": None, "reason": None, "set_at": None, "session_id": None, "baseline": 0}     # durable pause (migration 013)
        self.pause_row_present = True                                                    # tests: a missing row counts as paused (fail closed)
        self.guard_installed = True                                                      # tests: the database claim guard (migration 014) is installed and enabled

    # -- owner/admin side (the database equivalent is an INSERT with an admin connection)
    def set_limits(self, rate_ceiling_per_hour: float, session_cap_usd: float, daily_cap_usd: float, max_starts_per_day: int) -> None:
        if min(rate_ceiling_per_hour, session_cap_usd, daily_cap_usd, max_starts_per_day) <= 0 or session_cap_usd > daily_cap_usd:
            raise ValueError("invalid limits")
        with self._lock:
            self.limits = dict(rate_ceiling_per_hour=rate_ceiling_per_hour, session_cap_usd=session_cap_usd, daily_cap_usd=daily_cap_usd, max_starts_per_day=max_starts_per_day)
            self._log(None, "limits_changed", None, None, "limits set")

    # -- helpers
    def _now(self) -> float:
        return float(self._clock())

    def _log(self, sid, kind, holder, fencing, detail) -> None:
        self.events.append({"id": len(self.events) + 1, "ts": self._now(), "session_id": sid, "kind": kind, "holder": holder, "fencing": fencing, "detail": (detail or "")[:300]})

    def _lease_ok(self, holder: str, fencing: int, min_remaining: float = 0.0) -> bool:
        l = self.lease
        return l["holder"] is not None and l["holder"] == holder and l["fencing"] == fencing and l["until"] is not None and l["until"] - self._now() > min_remaining

    def _open_session(self) -> Optional[Dict[str, Any]]:
        return next((s for s in self.sessions if s["state"] not in CLOSED_STATES), None)

    def _spend(self, d0: float, now: float) -> float:
        total = 0.0
        for s in self.sessions:
            end = s["ended_at"] if s["ended_at"] is not None else now
            total += max(0.0, min(end, d0 + DAY_S) - max(s["started_at"], d0)) / 3600.0 * s["rate"]
        return total

    def _find_action(self, aid):
        return next((a for a in self.actions if a["id"] == aid), None)

    # -- lease
    def acquire_lease(self, holder, ttl_s):
        with self._lock:
            t, l = self._now(), self.lease
            if not isinstance(holder, str) or not _HOLDER.match(holder) or not isinstance(ttl_s, (int, float)) or ttl_s < 1 or ttl_s > 3600:
                return {"ok": False, "reason": "bad_argument"}
            if l["holder"] == holder and l["until"] is not None and l["until"] > t:
                l["until"] = t + ttl_s
                return {"ok": True, "fencing": l["fencing"], "lease_until": l["until"], "takeover": False}
            if l["until"] is None or l["until"] <= t:
                first = l["holder"] is None
                l.update(holder=holder, fencing=l["fencing"] + 1, until=t + ttl_s)
                self._log(None, "lease_acquired", holder, l["fencing"], "first holder" if first else "takeover")
                return {"ok": True, "fencing": l["fencing"], "lease_until": l["until"], "takeover": not first}
            return {"ok": False, "reason": "held", "retry_after_s": round(l["until"] - t, 1)}

    def renew_lease(self, holder, fencing, ttl_s):
        with self._lock:
            if not isinstance(ttl_s, (int, float)) or ttl_s < 1 or ttl_s > 3600:
                return {"ok": False, "reason": "bad_argument"}
            if not self._lease_ok(holder, fencing):
                return {"ok": False, "reason": "stale_lease"}
            self.lease["until"] = self._now() + ttl_s
            return {"ok": True, "lease_until": self.lease["until"]}

    def release_lease(self, holder, fencing):
        with self._lock:
            if not self._lease_ok(holder, fencing):
                return {"ok": False, "reason": "stale_lease"}
            self.lease["until"] = self._now()
            self._log(None, "lease_released", holder, fencing, None)
            return {"ok": True}

    def mark_recovered(self, holder, fencing):
        with self._lock:
            if not self._lease_ok(holder, fencing):
                return {"ok": False, "reason": "stale_lease"}
            if any(a["state"] in UNRESOLVED for a in self.actions):
                return {"ok": False, "reason": "actions_pending"}
            if any(s["state"] not in CLOSED_STATES and s["fencing"] != fencing for s in self.sessions):
                return {"ok": False, "reason": "sessions_unadopted"}
            self.lease["recovered"] = fencing
            self._log(None, "recovery_done", holder, fencing, None)
            return {"ok": True}

    def budget_status(self):
        with self._lock:
            t = self._now()
            d0 = utc_day_start(t)
            l, s = self.lease, self._open_session()
            starts = sum(1 for x in self.sessions if d0 <= x["started_at"] < d0 + DAY_S)
            return {"now": t, "day_start": d0, "spent_usd": self._spend(d0, t), "starts_today": starts, "limits": dict(self.limits) if self.limits else None,
                    "lease": {"fencing": l["fencing"], "held": l["until"] is not None and l["until"] > t, "remaining_s": None if l["until"] is None else round(l["until"] - t, 1),
                              "recovered_fencing": l["recovered"]},
                    "open_session": None if s is None else {"id": s["id"], "pod_id": s["pod_id"], "state": s["state"], "fencing": s["fencing"], "rate": s["rate"],
                                                            "reserved_usd": s["reserved_usd"], "started_at": s["started_at"]}}

    # -- sessions and the reservation
    def open_session(self, holder, fencing, pod_id, rate, req_session_cap, req_daily_cap, req_max_starts, expected_job_s, margin_usd):
        with self._lock:
            if not self._lease_ok(holder, fencing):
                return {"ok": False, "reason": "stale_lease"}
            if self.lease["recovered"] != fencing:
                return {"ok": False, "reason": "recovery_pending"}
            if not self.pause_row_present or self.pause["paused"]:
                return {"ok": False, "reason": "paused"}
            if not self.guard_installed:
                return {"ok": False, "reason": "guard_missing"}
            nums = (rate, req_session_cap, req_daily_cap, req_max_starts)
            if (not isinstance(pod_id, str) or not _POD.match(pod_id) or any(not isinstance(x, (int, float)) or isinstance(x, bool) or x <= 0 for x in nums)
                    or not isinstance(expected_job_s, (int, float)) or expected_job_s < 0 or not isinstance(margin_usd, (int, float)) or margin_usd < 0):
                return {"ok": False, "reason": "bad_argument"}
            lim = self.limits
            if lim is None:
                return {"ok": False, "reason": "no_limits"}
            if rate > lim["rate_ceiling_per_hour"]:
                return {"ok": False, "reason": "rate_above_ceiling"}
            if req_session_cap > lim["session_cap_usd"] or req_daily_cap > lim["daily_cap_usd"] or req_max_starts > lim["max_starts_per_day"]:
                return {"ok": False, "reason": "policy_above_ceiling"}
            if self._open_session() is not None:
                return {"ok": False, "reason": "session_open"}
            t = self._now()
            d0 = utc_day_start(t)
            starts = sum(1 for x in self.sessions if d0 <= x["started_at"] < d0 + DAY_S)
            if starts >= req_max_starts:
                return {"ok": False, "reason": "daily_start_limit", "starts_today": starts}
            spent = self._spend(d0, t)
            need = expected_job_s / 3600.0 * rate + margin_usd
            room = req_daily_cap - spent
            if room < need:
                return {"ok": False, "reason": "daily_budget", "spent_usd": spent}
            reserved = min(req_session_cap, room)
            if reserved < need:
                return {"ok": False, "reason": "session_budget", "spent_usd": spent}
            sid = len(self.sessions) + 1
            self.sessions.append({"id": sid, "pod_id": pod_id, "controller": holder, "fencing": fencing, "state": "starting", "rate": float(rate), "reserved_usd": round(reserved, 4),
                                  "started_at": t, "ready_at": None, "ready_evidence": None, "stop_requested_at": None, "ended_at": None, "end_reason": None, "jobs_started": 0, "jobs_done": 0,
                                  "est_cost_usd": None})
            self._log(sid, "session_opened", holder, fencing, "reserved %.4f of room %.4f, spent %.4f" % (reserved, room, spent))
            return {"ok": True, "session_id": sid, "reserved_usd": round(reserved, 4), "spent_usd": round(spent, 4), "starts_today": starts + 1}

    _ALLOWED = {"starting": ("initializing", "stopping", "ended", "abandoned"), "initializing": ("active", "stopping", "ended", "abandoned"),
                "active": ("draining", "stopping", "ended", "abandoned"), "draining": ("active", "stopping", "ended", "abandoned"), "stopping": ("ended", "abandoned")}

    def _session(self, sid):
        return next((s for s in self.sessions if s["id"] == sid), None)

    def set_session_state(self, holder, fencing, session_id, new_state, reason=""):
        with self._lock:
            if not self._lease_ok(holder, fencing):
                return {"ok": False, "reason": "stale_lease"}
            s = self._session(session_id)
            if s is None:
                return {"ok": False, "reason": "no_session"}
            if s["fencing"] != fencing:
                return {"ok": False, "reason": "not_owner"}
            if new_state not in self._ALLOWED.get(s["state"], ()):
                return {"ok": False, "reason": "bad_transition", "from": s["state"]}
            if new_state == "active" and s["ready_at"] is None:
                return {"ok": False, "reason": "use_mark_ready"}                          # migration 014: the first activation only through mark_ready
            terminal = new_state in CLOSED_STATES
            if terminal and any(a["session_id"] == s["id"] and a["state"] in UNRESOLVED for a in self.actions):
                return {"ok": False, "reason": "action_pending"}
            t = self._now()
            if new_state == "stopping" and s["stop_requested_at"] is None:
                s["stop_requested_at"] = t
            if terminal:
                s["ended_at"], s["end_reason"] = t, (reason or "")[:200]
                s["est_cost_usd"] = round((t - s["started_at"]) / 3600.0 * s["rate"], 4)
            s["state"] = new_state
            self._log(s["id"], "session_" + new_state, holder, fencing, reason)
            return {"ok": True, "state": new_state}

    def adopt_session(self, holder, fencing, session_id):
        with self._lock:
            if not self._lease_ok(holder, fencing):
                return {"ok": False, "reason": "stale_lease"}
            s = self._session(session_id)
            if s is None:
                return {"ok": False, "reason": "no_session"}
            if s["state"] in CLOSED_STATES:
                return {"ok": False, "reason": "session_closed"}
            if s["fencing"] >= fencing:
                return {"ok": False, "reason": "not_older"}
            old = s["fencing"]
            s["controller"], s["fencing"] = holder, fencing
            self._log(s["id"], "session_adopted", holder, fencing, "from token %s" % old)
            return {"ok": True, "state": s["state"]}

    def note_job(self, holder, fencing, session_id, kind):
        with self._lock:
            if kind not in ("started", "done"):
                return {"ok": False, "reason": "bad_argument"}
            if not self._lease_ok(holder, fencing):
                return {"ok": False, "reason": "stale_lease"}
            s = self._session(session_id)
            if s is None:
                return {"ok": False, "reason": "no_session"}
            if s["fencing"] != fencing or s["state"] in CLOSED_STATES:
                return {"ok": False, "reason": "not_owner"}
            s["jobs_" + kind] += 1
            return {"ok": True}

    def record_event(self, holder, fencing, session_id, kind, detail=""):
        with self._lock:
            if not isinstance(kind, str) or not _KIND.match(kind):
                return {"ok": False, "reason": "bad_argument"}
            if not self._lease_ok(holder, fencing):
                return {"ok": False, "reason": "stale_lease"}
            if session_id is not None and self._session(session_id) is None:
                return {"ok": False, "reason": "no_session"}
            self._log(session_id, kind, holder, fencing, detail)
            return {"ok": True}

    # -- claim gate (migration 012)
    def claims_blocked(self):
        with self._lock:
            t, g, l = self._now(), self.gate, self.lease
            if any(x["state"] not in CLOSED_STATES and x["ready_at"] is None for x in self.sessions):      # migration 014: a session that never became active blocks, no TTL, no lease condition
                return True
            return bool(g["holder"] is not None and l["holder"] == g["holder"] and l["fencing"] == g["fencing"] and g["until"] is not None and g["until"] > t
                        and l["until"] is not None and l["until"] > t and any(x["state"] in ("draining", "stopping") and x["fencing"] == g["fencing"] for x in self.sessions))

    def begin_drain(self, holder, fencing, session_id, ttl_s):
        with self._lock:
            if not isinstance(ttl_s, (int, float)) or ttl_s < 5 or ttl_s > 300:
                return {"ok": False, "reason": "bad_argument"}
            if not self._lease_ok(holder, fencing):
                return {"ok": False, "reason": "stale_lease"}
            s = self._session(session_id)
            if s is None:
                return {"ok": False, "reason": "no_session"}
            if s["fencing"] != fencing:
                return {"ok": False, "reason": "not_owner"}
            if s["state"] not in ("active", "draining"):
                return {"ok": False, "reason": "bad_transition", "from": s["state"]}
            t = self._now()
            self.gate.update(holder=holder, fencing=fencing, until=t + ttl_s)
            if s["state"] == "active":
                s["state"] = "draining"
                self._log(s["id"], "session_draining", holder, fencing, "claims blocked")
            return {"ok": True, "blocked_until": t + ttl_s}

    def hold_gate(self, holder, fencing, ttl_s):
        with self._lock:
            if not isinstance(ttl_s, (int, float)) or ttl_s < 5 or ttl_s > 300:
                return {"ok": False, "reason": "bad_argument"}
            if not self._lease_ok(holder, fencing):
                return {"ok": False, "reason": "stale_lease"}
            if not any(x["state"] in ("draining", "stopping") and x["fencing"] == fencing for x in self.sessions):
                return {"ok": False, "reason": "no_drain"}
            t = self._now()
            self.gate.update(holder=holder, fencing=fencing, until=t + ttl_s)
            return {"ok": True, "blocked_until": t + ttl_s}

    def stop_if_idle(self, holder, fencing, session_id, reason=""):
        with self._lock:
            if not self._lease_ok(holder, fencing):
                return {"ok": False, "reason": "stale_lease"}
            s = self._session(session_id)
            if s is None:
                return {"ok": False, "reason": "no_session"}
            if s["fencing"] != fencing:
                return {"ok": False, "reason": "not_owner"}
            if s["state"] != "draining":
                return {"ok": False, "reason": "bad_transition", "from": s["state"]}
            t, g = self._now(), self.gate
            if g["holder"] != holder or g["fencing"] != fencing or g["until"] is None or g["until"] <= t:
                return {"ok": False, "reason": "gate_not_held"}
            d = self.demand_source() if self.demand_source else None
            if d is None or d[0] > 0 or d[1] > 0:                                       # unknown is busy
                return {"ok": False, "reason": "busy", "queued": None if d is None else d[0], "processing": None if d is None else d[1]}
            s["state"], s["stop_requested_at"] = "stopping", s["stop_requested_at"] or t
            g["until"] = max(g["until"], t + 60)
            self._log(s["id"], "session_stopping", holder, fencing, (reason or "idle after drain")[:200])
            return {"ok": True, "state": "stopping"}

    # -- actions
    def intend_action(self, holder, fencing, session_id, pod_id, kind, ttl_s=60.0):
        with self._lock:
            if kind not in ("start", "stop") or not isinstance(pod_id, str) or not _POD.match(pod_id) or not isinstance(ttl_s, (int, float)) or ttl_s < 1 or ttl_s > 600:
                return {"ok": False, "reason": "bad_argument"}
            if not self._lease_ok(holder, fencing):
                return {"ok": False, "reason": "stale_lease"}
            if kind == "start" and self.lease["recovered"] != fencing:
                return {"ok": False, "reason": "recovery_pending"}
            a = next((x for x in self.actions if x["pod_id"] == pod_id and x["state"] in UNRESOLVED), None)
            if a is not None:
                return {"ok": False, "reason": "action_pending", "action_id": a["id"], "kind": a["kind"], "state": a["state"]}
            if session_id is not None:
                s = self._session(session_id)
                if s is None:
                    return {"ok": False, "reason": "no_session"}
                if s["pod_id"] != pod_id or s["fencing"] != fencing or s["state"] in CLOSED_STATES:
                    return {"ok": False, "reason": "bad_session_state"}
                if (kind == "start" and s["state"] != "starting") or (kind == "stop" and s["state"] != "stopping"):
                    return {"ok": False, "reason": "bad_session_state"}
            else:
                if kind == "start":
                    return {"ok": False, "reason": "bad_session_state"}
                if self._open_session() is not None:
                    return {"ok": False, "reason": "session_open"}
            t = self._now()
            aid = len(self.actions) + 1
            self.actions.append({"id": aid, "session_id": session_id, "pod_id": pod_id, "kind": kind, "holder": holder, "fencing": fencing, "state": "intended", "created_at": t,
                                 "not_after": t + ttl_s, "authorized_at": None, "deadline": None, "resolved_at": None, "detail": None})
            self._log(session_id, "action_intended", holder, fencing, "%s #%s" % (kind, aid))
            return {"ok": True, "action_id": aid, "not_after": t + ttl_s}

    def authorize_action(self, holder, fencing, action_id, call_timeout_s, margin_s):
        with self._lock:
            if (not isinstance(call_timeout_s, (int, float)) or call_timeout_s < 1 or call_timeout_s > 120 or not isinstance(margin_s, (int, float)) or margin_s < 0 or margin_s > 120):
                return {"ok": False, "reason": "bad_argument"}
            if not self._lease_ok(holder, fencing):
                return {"ok": False, "reason": "stale_lease"}
            if not self._lease_ok(holder, fencing, call_timeout_s + margin_s):
                return {"ok": False, "reason": "lease_too_short"}
            a = self._find_action(action_id)
            if a is None:
                return {"ok": False, "reason": "no_action"}
            if a["fencing"] != fencing or a["state"] != "intended":
                return {"ok": False, "reason": "bad_state", "state": a["state"]}
            t = self._now()
            if t > a["not_after"]:
                a.update(state="expired", resolved_at=t, detail="intent not authorized in time")
                self._log(a["session_id"], "action_expired", holder, fencing, "%s #%s" % (a["kind"], a["id"]))
                return {"ok": False, "reason": "expired"}
            if a["session_id"] is not None:
                s = self._session(a["session_id"])
                if s["state"] in CLOSED_STATES or (a["kind"] == "start" and s["state"] != "starting") or (a["kind"] == "stop" and s["state"] != "stopping"):
                    a.update(state="expired", resolved_at=t, detail="session changed before authorization")
                    return {"ok": False, "reason": "session_changed"}
            a.update(state="authorized", authorized_at=t, deadline=t + call_timeout_s)
            if a["kind"] == "start":
                self.attempts.append({"session_id": a["session_id"], "action_id": a["id"], "pod_id": a["pod_id"], "outcome": "authorized", "reason": None})
            self._log(a["session_id"], "action_authorized", holder, fencing, "%s #%s" % (a["kind"], a["id"]))
            return {"ok": True, "deadline": t + call_timeout_s, "lease_remaining_s": round(self.lease["until"] - t, 1)}

    def resolve_action(self, holder, fencing, action_id, outcome, detail=""):
        with self._lock:
            if outcome not in ("confirmed", "failed", "unknown"):
                return {"ok": False, "reason": "bad_argument"}
            if not self._lease_ok(holder, fencing):
                return {"ok": False, "reason": "stale_lease"}
            a = self._find_action(action_id)
            if a is None:
                return {"ok": False, "reason": "no_action"}
            if a["fencing"] != fencing or a["state"] != "authorized":
                return {"ok": False, "reason": "bad_state", "state": a["state"]}
            a.update(state=outcome, resolved_at=None if outcome == "unknown" else self._now(), detail=(detail or "")[:300])
            if a["kind"] == "start":
                self.attempts.append({"session_id": a["session_id"], "action_id": a["id"], "pod_id": a["pod_id"], "outcome": "refused" if outcome == "failed" else outcome, "reason": (detail or "")[:200]})
            self._log(a["session_id"], "action_" + outcome, holder, fencing, "%s #%s" % (a["kind"], a["id"]))
            return {"ok": True, "state": outcome}

    def reconcile_action(self, holder, fencing, action_id, verdict, detail=""):
        with self._lock:
            if verdict not in ("applied", "not_applied", "pending"):
                return {"ok": False, "reason": "bad_argument"}
            if not self._lease_ok(holder, fencing):
                return {"ok": False, "reason": "stale_lease"}
            a = self._find_action(action_id)
            if a is None:
                return {"ok": False, "reason": "no_action"}
            if a["state"] != "unknown":
                return {"ok": False, "reason": "bad_state", "state": a["state"]}
            if verdict == "pending":
                self._log(a["session_id"], "reconcile_pending", holder, fencing, "%s #%s %s" % (a["kind"], a["id"], detail or ""))
                return {"ok": True, "state": "unknown"}
            a.update(state=verdict, resolved_at=self._now(), detail=(detail or "")[:300])
            if a["kind"] == "start":
                self.attempts.append({"session_id": a["session_id"], "action_id": a["id"], "pod_id": a["pod_id"], "outcome": verdict, "reason": (detail or "")[:200]})
            self._log(a["session_id"], "action_" + verdict, holder, fencing, "%s #%s" % (a["kind"], a["id"]))
            return {"ok": True, "state": verdict}

    def recover_actions(self, holder, fencing):
        with self._lock:
            if not self._lease_ok(holder, fencing):
                return {"ok": False, "reason": "stale_lease"}
            t = self._now()
            changed = 0
            for a in self.actions:
                if a["state"] == "authorized" and (a["deadline"] < t or a["fencing"] < fencing):
                    a.update(state="unknown", detail="authorized by an earlier owner and never reported"); changed += 1
                elif a["state"] == "intended" and (a["not_after"] < t or a["fencing"] < fencing):
                    a.update(state="expired", resolved_at=t, detail="intent never authorized"); changed += 1
            unknown = [{"id": a["id"], "kind": a["kind"], "pod_id": a["pod_id"], "session_id": a["session_id"], "authorized_at": a["authorized_at"]} for a in self.actions if a["state"] == "unknown"]
            if changed:                                                                  # logged only when something changed: the controller calls this every tick
                self._log(None, "actions_recovered", holder, fencing, "%d changed, %d unknown" % (changed, len(unknown)))
            return {"ok": True, "unknown": unknown}


# ====================================================================== PostgreSQL implementation
    # -- C2.5: durable pause (013), mark_ready and the guard (014)
    def pause_state(self):
        with self._lock:
            if not self.pause_row_present:
                return {"paused": True, "kind": None, "reason": "no pause row", "set_at": None, "session_id": None, "consecutive_unready": 0}
            last_ready = max([x["id"] for x in self.sessions if x["ready_at"] is not None] or [0])
            unready = sum(1 for x in self.sessions if x["state"] in CLOSED_STATES and x["id"] > max(last_ready, self.pause["baseline"]))
            p = self.pause
            return {"paused": bool(p["paused"]), "kind": p["kind"], "reason": p["reason"], "set_at": p["set_at"], "session_id": p["session_id"], "consecutive_unready": unready}

    def set_pause(self, holder, fencing, session_id, kind, reason=""):
        with self._lock:
            if kind not in PAUSE_KINDS:
                return {"ok": False, "reason": "bad_argument"}
            if not self._lease_ok(holder, fencing):
                return {"ok": False, "reason": "stale_lease"}
            if session_id is not None and self._session(session_id) is None:
                return {"ok": False, "reason": "no_session"}
            if not self.pause_row_present:
                return {"ok": False, "reason": "no_pause_row"}
            if self.pause["paused"]:
                return {"ok": True, "already": True, "kind": self.pause["kind"]}
            self.pause.update(paused=True, kind=kind, reason=(reason or "")[:200], set_at=self._now(), session_id=session_id)
            self._log(session_id, "gpu_paused", holder, fencing, "%s: %s" % (kind, (reason or "")[:200]))
            return {"ok": True, "already": False, "kind": kind}

    def clear_pause(self, note):
        """OWNER/ADMIN ONLY (tests): the database equivalent is gpu_clear_pause, which no application role may execute. NOT part of the GpuLedger contract the controller sees."""
        with self._lock:
            if not isinstance(note, str) or len(note.strip()) < 10 or len(note) > 300:
                return {"ok": False, "reason": "note_required"}
            if not self.pause["paused"]:
                return {"ok": False, "reason": "not_paused"}
            if self._open_session() is not None:
                return {"ok": False, "reason": "session_open"}
            top = max([x["id"] for x in self.sessions] or [0])
            self.pause.update(paused=False, kind=None, reason=None, set_at=None, session_id=None, baseline=top)
            self._log(None, "gpu_pause_cleared", "owner", None, note.strip()[:200])
            return {"ok": True, "baseline_session_id": top}

    def gate_guard_ok(self):
        return bool(self.guard_installed)

    def mark_ready(self, holder, fencing, session_id, evidence):
        with self._lock:
            if not self._lease_ok(holder, fencing):
                return {"ok": False, "reason": "stale_lease"}
            if self.lease["recovered"] != fencing:
                return {"ok": False, "reason": "recovery_pending"}
            if not self.guard_installed:
                return {"ok": False, "reason": "guard_missing"}
            if not self.pause_row_present or self.pause["paused"]:
                return {"ok": False, "reason": "paused"}
            s = self._session(session_id)
            if s is None:
                return {"ok": False, "reason": "no_session"}
            if s["fencing"] != fencing:
                return {"ok": False, "reason": "not_owner"}
            if s["state"] != "initializing" or s["ready_at"] is not None:
                return {"ok": False, "reason": "bad_transition", "from": s["state"]}
            if any(a["session_id"] == s["id"] and a["state"] in UNRESOLVED for a in self.actions):
                return {"ok": False, "reason": "action_pending"}
            if not evidence_shape_ok(evidence):
                return {"ok": False, "reason": "bad_evidence"}
            s["state"], s["ready_at"], s["ready_evidence"] = "active", self._now(), dict(evidence)
            self._log(s["id"], "session_active", holder, fencing, "verified: %s models, boot %s" % (evidence["models_checked"], str(evidence["pod_boot"])[:40]))
            return {"ok": True, "state": "active"}


class PostgresGpuLedger(GpuLedger):
    """Calls the migration-010 functions. One connection, serialised, autocommit; EVERY call is a single statement = a single transaction in the database.
    No automatic retry: after a connection error the connection is dropped and GpuLedgerError is raised (the caller fails closed)."""

    def __init__(self, dsn: str, *, connect=None, connect_timeout_s: int = 10, statement_timeout_ms: int = 10000, lock_timeout_ms: int = 5000) -> None:
        if not isinstance(dsn, str) or not dsn.startswith(("postgresql://", "postgres://")):
            raise ValueError("database URL must start with postgresql://")           # the value is never echoed
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError:
            raise GpuLedgerError("the 'psycopg' package is not installed in this environment") from None
        self._pg, self._dict_row, self._dsn = psycopg, dict_row, dsn
        self._connect = connect or psycopg.connect
        self._timeouts = (int(statement_timeout_ms), int(lock_timeout_ms), int(connect_timeout_s))
        self._lock = threading.RLock()
        self._conn = None

    def __repr__(self) -> str:
        return type(self).__name__ + "()"

    def close(self) -> None:
        with self._lock:
            self._drop()

    def _drop(self) -> None:
        c, self._conn = self._conn, None
        if c is not None:
            try:
                c.close()
            except Exception:
                pass

    def _call(self, fn_name: str, *args) -> Dict[str, Any]:
        with self._lock:
            try:
                if self._conn is None or self._conn.closed:
                    conn = self._connect(self._dsn, autocommit=True, connect_timeout=self._timeouts[2], prepare_threshold=None, row_factory=self._dict_row,
                                         application_name="mytrend-gpu-controller")
                    conn.execute("SET statement_timeout = %d" % self._timeouts[0])
                    conn.execute("SET lock_timeout = %d" % self._timeouts[1])
                    self._conn = conn
                row = self._conn.execute("SELECT public.%s(%s) AS r" % (fn_name, ", ".join(["%s"] * len(args))), args).fetchone()
                return row["r"]
            except self._pg.Error:
                self._drop()                                                             # no retry: the statement may or may not have committed
                raise GpuLedgerError("the GPU ledger database is unavailable or rejected the request") from None

    def demand(self):
        """(queued, processing) job counts from migration 011. Raises GpuLedgerError when unavailable; use `postgres_demand` for the unknown-means-busy wrapper."""
        r = self._call("gpu_demand")
        return int(r["queued"]), int(r["processing"])

    def begin_drain(self, holder, fencing, session_id, ttl_s):
        return self._call("gpu_begin_drain", holder, int(fencing), int(session_id), float(ttl_s))

    def hold_gate(self, holder, fencing, ttl_s):
        return self._call("gpu_hold_gate", holder, int(fencing), float(ttl_s))

    def stop_if_idle(self, holder, fencing, session_id, reason=""):
        return self._call("gpu_stop_if_idle", holder, int(fencing), int(session_id), reason)

    def claims_blocked(self):
        return bool(self._call("gpu_claims_blocked"))

    def acquire_lease(self, holder, ttl_s):
        return self._call("gpu_acquire_lease", holder, float(ttl_s))

    def renew_lease(self, holder, fencing, ttl_s):
        return self._call("gpu_renew_lease", holder, int(fencing), float(ttl_s))

    def release_lease(self, holder, fencing):
        return self._call("gpu_release_lease", holder, int(fencing))

    def mark_recovered(self, holder, fencing):
        return self._call("gpu_mark_recovered", holder, int(fencing))

    def budget_status(self):
        return self._call("gpu_budget_status")

    def open_session(self, holder, fencing, pod_id, rate, req_session_cap, req_daily_cap, req_max_starts, expected_job_s, margin_usd):
        d = lambda x: Decimal(str(x))                                                   # numeric parameters must travel as numeric, not float8
        return self._call("gpu_open_session", holder, int(fencing), pod_id, d(rate), d(req_session_cap), d(req_daily_cap), int(req_max_starts), float(expected_job_s), d(margin_usd))

    def set_session_state(self, holder, fencing, session_id, new_state, reason=""):
        return self._call("gpu_set_session_state", holder, int(fencing), int(session_id), new_state, reason)

    def adopt_session(self, holder, fencing, session_id):
        return self._call("gpu_adopt_session", holder, int(fencing), int(session_id))

    def note_job(self, holder, fencing, session_id, kind):
        return self._call("gpu_note_job", holder, int(fencing), int(session_id), kind)

    def record_event(self, holder, fencing, session_id, kind, detail=""):
        return self._call("gpu_record_event", holder, int(fencing), session_id, kind, detail)

    def intend_action(self, holder, fencing, session_id, pod_id, kind, ttl_s=60.0):
        return self._call("gpu_intend_action", holder, int(fencing), session_id, pod_id, kind, float(ttl_s))

    def authorize_action(self, holder, fencing, action_id, call_timeout_s, margin_s):
        return self._call("gpu_authorize_action", holder, int(fencing), int(action_id), float(call_timeout_s), float(margin_s))

    def resolve_action(self, holder, fencing, action_id, outcome, detail=""):
        return self._call("gpu_resolve_action", holder, int(fencing), int(action_id), outcome, detail)

    def reconcile_action(self, holder, fencing, action_id, verdict, detail=""):
        return self._call("gpu_reconcile_action", holder, int(fencing), int(action_id), verdict, detail)

    def recover_actions(self, holder, fencing):
        return self._call("gpu_recover_actions", holder, int(fencing))

    def pause_state(self):
        r = self._call("gpu_pause_state")
        if not isinstance(r, dict) or "paused" not in r:
            raise GpuLedgerError("the GPU ledger database is unavailable or rejected the request")
        return r

    def set_pause(self, holder, fencing, session_id, kind, reason=""):
        return self._call("gpu_set_pause", holder, int(fencing), None if session_id is None else int(session_id), kind, reason)

    def mark_ready(self, holder, fencing, session_id, evidence):
        from psycopg.types.json import Jsonb                                              # the evidence travels as jsonb
        return self._call("gpu_mark_ready", holder, int(fencing), int(session_id), Jsonb(dict(evidence)) if isinstance(evidence, dict) else None)       # not an object: the database answers bad_evidence

    def gate_guard_ok(self):
        return bool(self._call("gpu_gate_guard_ok"))


def postgres_demand(ledger: "PostgresGpuLedger") -> Callable[[], Optional[tuple]]:
    """A demand probe for the controller: returns (queued, processing), or None when the answer is missing or malformed. None means UNKNOWN, which the controller treats as BUSY:
    it never starts a Pod on it and never stops one for idleness on it."""
    def probe():
        try:
            q, p = ledger.demand()
            return (q, p) if q >= 0 and p >= 0 else None
        except (GpuLedgerError, KeyError, TypeError, ValueError):
            return None
    return probe
