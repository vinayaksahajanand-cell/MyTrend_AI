"""Hosted GPU controller (Stage C2.3): one tick loop on top of the durable ledger (gpu_ledger) and the fenced action gate (gpu_actions). Design and limits: docs/GPU_LEDGER.md.

What one tick does, in order: hold or acquire the lease (fail closed on any ledger problem) -> crash recovery once per lease generation -> reconcile unknown actions (read-only) ->
read the approved Pod (read-only) -> decide. It sends at most start or stop, only through the gate, and never create/terminate/delete/restart.

Rules that are easy to lose:
  * UNKNOWN demand (probe failed) is BUSY: it never starts a Pod and never stops one for idleness. Budget exhaustion still stops.
  * An unowned running or starting approved Pod (no open session in the ledger) is STOPPED, never adopted. Only the one approved Pod id is known to the controller; other Pods are not looked at (UNKNOWN).
  * Idle stop goes through DRAINING: idle -> begin_drain (session `draining` + claim gate, one transaction) -> wait drain_s -> fresh probe -> stop_if_idle (the DATABASE counts queued and processing
    jobs and moves the session to `stopping` in one transaction, gate held). Any work or unknown answer returns to `active` and lifts the gate. Workers honour the gate only when configured (migration 012).
  * A session ends only after the provider shows the Pod STOPPED (never on a stop request alone) and no provider action is unresolved.
  * Starting needs policy.auto_start_enabled AND the explicit constructor flag allow_auto_start (the entry point never sets it): in this stage no paid start can be made by running the entry point.
  * Spending is an ESTIMATE from elapsed time x rate. The reservation is an accounting limit, not a hard stop (docs/GPU_LEDGER.md).
Timers for idle/drain/stop throttling use this process's clock; budget uses the ledger's clock. A restart resets the idle timer (it errs towards more idle time, bounded by the session budget).
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from worker.gpu_actions import ControllerLease, GpuActionGate
from worker.gpu_ledger import GpuLedger, GpuLedgerError
from worker.gpu_readiness import ReadyKey, Result
from worker.pod_control import PodControl, PodControlAuthError, PodControlError, PodInfo
from worker.pod_lifecycle import BLOCKING, LifecyclePolicy, identity_checks

log = logging.getLogger("worker.gpu_controller")

Demand = Callable[[], Optional[Tuple[int, int]]]            # (queued, processing) or None = unknown (= busy)
# The readiness PORT (worker.gpu_readiness.GpuReadiness): start_problems() -> List[str] (offline: can a started Pod ever become ready?), poll(key, info) -> Result (never blocks),
# verify(result, key) -> List[str] (the controller's own re-derivation of the evidence), cancel(), shutdown().
ReadyCheck = Any


class HostedGpuController:
    def __init__(self, policy: LifecyclePolicy, ledger: GpuLedger, control: PodControl, demand: Demand, ready_check: ReadyCheck, *, holder: str,
                 clock: Callable[[], float] = time.time, allow_auto_start: bool = False, lease_ttl_s: float = 60.0, call_timeout_s: float = 20.0, margin_s: float = 10.0,
                 settle_s: float = 30.0, drain_s: float = 15.0, overrun_factor: float = 1.25, margin_usd: float = 0.05, gate_ttl_s: float = 60.0) -> None:
        self.policy, self.ledger, self.control, self.demand, self.readiness, self.clock = policy, ledger, control, demand, ready_check, clock
        self.allow_auto_start, self.drain_s, self.overrun_factor, self.margin_usd = allow_auto_start, float(drain_s), float(overrun_factor), float(margin_usd)
        self.gate_ttl_s = float(gate_ttl_s)
        self.lease = ControllerLease(ledger, holder, lease_ttl_s)
        self.gate = GpuActionGate(ledger, self.lease, control, call_timeout_s=call_timeout_s, margin_s=margin_s, settle_s=settle_s)
        self._tick_lock = threading.Lock()
        self._recovered = False
        self._start_sent = False; self._last_activity = clock(); self._drain_started: Optional[float] = None
        self._stop_attempts = 0; self._last_stop_at: Optional[float] = None
        self._unowned_attempts = 0; self._last_unowned_at: Optional[float] = None
        self.failures = 0; self._backoff_until = 0.0; self._last_start_at = -1e9
        self._mem_paused = False                                                 # set with every durable pause; cleared only by reset() AFTER the owner cleared the durable one
        self._durable: Optional[Dict[str, Any]] = None                           # last pause_state() from the ledger; None = unreadable = treated as paused
        self._pause_unwritten: Optional[Tuple[str, str, Optional[int]]] = None   # a pause that could not be written yet: retried every tick
        self._event_key: Optional[str] = None
        self.phase = "idle"; self.last_error: Optional[str] = None; self.needs_attention: Optional[str] = None

    @property
    def paused(self) -> bool:
        """Automatic start is paused: in this process, or in the database, or the database state cannot be read (fail closed). Cleared only by the owner (gpu_clear_pause) and then reset()."""
        return self._mem_paused or self._durable is None or bool(self._durable.get("paused"))

    def close(self) -> None:
        """Stop the background readiness thread (cooperatively; a thread that does not stop is reported as stuck by the readiness object, never claimed to be cancelled)."""
        fn = getattr(self.readiness, "shutdown", None)
        if fn:
            fn()

    def _drop_readiness(self) -> None:
        fn = getattr(self.readiness, "cancel", None)
        if fn:
            fn()

    # ------------------------------------------------------------------ helpers
    def _note(self, kind: str, detail: str = "", session_id: Optional[int] = None) -> None:
        """Ledger event, written only when it differs from the previous one (an append-only log must not be flooded by a tick loop)."""
        key = "%s|%s|%s" % (kind, detail, session_id)
        if key == self._event_key or self.lease.fencing is None:
            return
        self._event_key = key
        try:
            self.ledger.record_event(self.lease.holder, self.lease.fencing, session_id, kind, detail[:250])
        except GpuLedgerError:
            pass

    def _fail(self, why: str, min_backoff_s: float = 0.0) -> None:
        """Count a failed or doubtful start and back off (exponential; at least min_backoff_s). After max_start_attempts failures automatic start is paused until reset()."""
        self.failures += 1
        self.last_error = why
        delay = min(self.policy.max_backoff_s, self.policy.base_backoff_s * (2 ** max(0, self.failures - 1)))
        self._backoff_until = self.clock() + max(delay, min_backoff_s)
        if self.failures >= self.policy.max_start_attempts:
            self._pause_durable("start_failures", "repeated failures: " + why[:100])
        self._note("start_failed", why[:200])

    def _pause_durable(self, kind: str, reason: str, sid: Optional[int] = None) -> None:
        """Pause automatic start IN THE DATABASE (migration 013) and in memory, before anything else is done about the failure. If the write cannot be made now it is retried every tick; the
        in-memory pause holds meanwhile. Only the owner can clear it (gpu_clear_pause)."""
        self._mem_paused = True
        self.needs_attention = ("Automatic start is PAUSED (%s: %s). The owner must check the cause, then clear the pause in the database (gpu_clear_pause with a note) and call reset()." % (kind, reason[:120]))
        self._pause_unwritten = (kind, reason[:200], sid)
        self._write_pause()

    def _write_pause(self) -> None:
        if self._pause_unwritten is None or self.lease.fencing is None:
            return
        kind, reason, sid = self._pause_unwritten
        try:
            r = self.ledger.set_pause(self.lease.holder, self.lease.fencing, sid, kind, reason)
        except GpuLedgerError:
            return
        if r.get("ok"):
            self._pause_unwritten = None
            self._durable = {"paused": True, "kind": kind, "reason": reason, "consecutive_unready": (self._durable or {}).get("consecutive_unready", 0)}

    def _refresh_pause(self) -> None:
        try:
            self._durable = self.ledger.pause_state()
        except GpuLedgerError:
            self._durable = None                                                 # unreadable: automatic start stays refused
            return
        self._write_pause()
        if self._durable.get("paused") and not self._mem_paused:                 # paused by an earlier controller (or before a restart): this one respects it
            self._mem_paused = True
            self.needs_attention = ("Automatic start is PAUSED in the database (%s: %s). The owner must check the cause, then clear the pause (gpu_clear_pause with a note) and call reset()."
                                    % (self._durable.get("kind"), str(self._durable.get("reason"))[:120]))

    def reset(self) -> None:
        """Owner action AFTER fixing the cause and clearing the database pause with gpu_clear_pause. It never clears a durable pause itself: while the database says paused (or cannot be read)
        the controller stays paused."""
        with self._tick_lock:
            self.failures = 0; self._backoff_until = 0.0; self.last_error = None
            try:
                d = self.ledger.pause_state()
            except GpuLedgerError:
                return
            self._durable = d
            if not d.get("paused") and self._pause_unwritten is None:
                self._mem_paused = False; self.needs_attention = None

    def _set_state(self, sid: int, new: str, reason: str) -> bool:
        r = self.ledger.set_session_state(self.lease.holder, self.lease.fencing, sid, new, reason)
        return bool(r.get("ok"))

    # ------------------------------------------------------------------ the loop step
    def tick(self) -> Dict[str, Any]:
        """One step. Never raises; safe to call every few seconds (shorter than the lease TTL minus call timeout minus margin)."""
        with self._tick_lock:
            try:
                self._tick()
            except GpuLedgerError:
                self.phase = "ledger_unavailable"                              # fail closed: nothing was sent in this tick after the failure
            except Exception as e:
                self.phase = "internal_error"; self.last_error = "internal error: %s" % type(e).__name__
                log.exception("gpu controller tick failed")
            return self.snapshot()

    def _tick(self) -> None:
        p, now = self.policy, self.clock()
        if self.lease.fencing is None:
            self._recovered = False; self._drain_started = None                  # a new lease generation never inherits a drain timer from the old one
            self._drop_readiness()                                               # ... nor a readiness result or a running check
            if not self.lease.acquire():
                self.phase = "standby"                                         # another controller holds the lease
                return
        elif not self.lease.renew():
            self._recovered = False; self._drain_started = None
            self._drop_readiness()
            self.phase = "lease_lost" if self.lease.fencing is None else "ledger_unavailable"
            return
        if not self._recovered:
            rec = self.gate.recover()
            if not rec["recovered"]:
                self.phase = "recovering"
                if rec.get("reason") == "actions_pending":
                    self.needs_attention = "A start or stop request has an unknown result and the Pod status does not decide it. Check the Pod in the RunPod console."
                return
            self._recovered = True; self.needs_attention = None
            self._note("controller_recovered", "")
        self._refresh_pause()
        pending = [r for r in self.gate.reconcile() if r["verdict"] == "pending"]
        try:
            info: Optional[PodInfo] = self.control.get(p.approved_pod_id)
        except PodControlAuthError:
            info = None; self.last_error = "RunPod authentication failed"; self._note("provider_auth_failed", "")
        except PodControlError:
            info = None; self.last_error = "RunPod status could not be read"; self._note("provider_unreachable", "")
        st = self.ledger.budget_status()
        sess = st.get("open_session")
        if sess is None or sess.get("state") != "initializing":
            self._drop_readiness()                                               # no check runs for a session that is not initializing
        if sess is None:
            self._no_session(info, now)
        else:
            self._session(sess, st, info, now, bool(pending))

    # ------------------------------------------------------------------ no open session
    def _no_session(self, info: Optional[PodInfo], now: float) -> None:
        p = self.policy
        self._drain_started = None; self._start_sent = False
        if info is None:
            self.phase = "no_status"
            return
        if info.status in ("RUNNING", "STARTING", "PROVISIONING"):
            self.phase = "unowned_pod"
            return self._stop_unowned(info, now)
        self._unowned_attempts = 0; self._last_unowned_at = None
        self.phase = "stopped"
        dem = self.demand()
        if dem is None or dem[0] <= 0:
            if dem is not None:
                self._last_activity = now
            return
        refuse = self._start_refusal(info, now)
        if refuse:
            self.last_error = refuse; self._note("start_refused", refuse)
            return
        fencing = self.lease.fencing
        r = self.ledger.open_session(self.lease.holder, fencing, p.approved_pod_id, float(info.cost_per_hr), p.session_cap_usd, p.daily_cap_usd, p.max_starts_per_day, p.expected_job_s, self.margin_usd)
        if not r.get("ok"):
            self.last_error = "start refused by the ledger: %s" % r.get("reason"); self._note("start_refused", str(r.get("reason")))
            return
        sid = int(r["session_id"]); self._last_start_at = now; self._last_activity = now
        res = self.gate.start(sid, p.approved_pod_id)
        if res.outcome == "confirmed":
            self._start_sent = True; self.phase = "starting"; self.last_error = None
        elif res.outcome == "failed":
            self._fail("the provider refused the start (%s)" % res.reason)      # the gate already abandoned the session
        elif res.outcome == "unknown":
            self._start_sent = True; self.phase = "starting"                       # a request may have been sent: reconciliation decides, never a second start
            self._fail("the start request had no definite answer", 2 * self.gate.settle_s)   # and the next start waits at least until that decision
        else:
            if res.reason != "action_pending":
                self._set_state(sid, "abandoned", "start not sent: %s" % res.reason)
            self.last_error = "start not sent: %s" % res.reason

    def _start_refusal(self, info: PodInfo, now: float) -> Optional[str]:
        p = self.policy
        if not (p.auto_start_enabled and self.allow_auto_start):
            return "automatic start is not enabled"
        if self._durable is None:
            return "the durable pause state could not be read"
        if self.paused:
            return "automatic start is paused"
        if int(self._durable.get("consecutive_unready") or 0) >= p.max_start_attempts:          # the failure count survives a restart (closed sessions that never became active)
            self._pause_durable("start_failures", "%d starts in a row never became ready" % int(self._durable["consecutive_unready"]))
            return "automatic start is paused"
        rp = self.readiness.start_problems()
        if rp:
            return "a started Pod could not become ready: " + "; ".join(rp)[:200]
        if info.status not in ("EXITED", "STOPPED"):
            return "the Pod is not in a stopped state (status %s)" % info.status[:20]
        idp = ["identity check failed (%s): %s" % (n, d) for n, s, d in identity_checks(p, info) if s in BLOCKING]
        if idp:
            return "; ".join(idp)[:240]
        if info.cost_per_hr is None:
            return "the Pod's hourly price could not be read"
        if info.cost_per_hr > p.rate_ceiling_per_hour + 1e-9:
            return "the Pod's hourly price is above the approved ceiling"
        if now < self._backoff_until:
            return "waiting before the next start attempt"
        if now - self._last_start_at < p.min_restart_gap_s:
            return "restart gap not over"
        return None

    def _stop_unowned(self, info: PodInfo, now: float) -> None:
        p = self.policy
        if not p.auto_stop_enabled:
            self.needs_attention = "The approved Pod is running without an owner session and automatic stop is off. Stop it in the RunPod console: it is billing."
            self._note("unowned_pod", "automatic stop is off")
            return
        if self._last_unowned_at is not None and now - self._last_unowned_at < p.stop_verify_timeout_s:
            return
        if self._unowned_attempts >= p.max_stop_attempts:
            self.needs_attention = "The Pod could NOT be confirmed stopped after %d attempts. It may still be billing: stop it in the RunPod console (Pod %s)." % (self._unowned_attempts, p.approved_pod_id)
            self._note("stop_not_confirmed", "unowned pod")
            return
        self._note("unowned_pod_stop", "stopping a running Pod that no session owns")
        res = self.gate.stop(None, p.approved_pod_id)
        if res.outcome != "refused" or res.reason != "action_pending":
            self._unowned_attempts += 1; self._last_unowned_at = now

    # ------------------------------------------------------------------ open session
    def _session(self, sess: Dict[str, Any], st: Dict[str, Any], info: Optional[PodInfo], now: float, pending: bool) -> None:
        p = self.policy
        state, sid, now_l = sess["state"], int(sess["id"]), float(st["now"])
        age = now_l - float(sess["started_at"])
        self.phase = state
        if state == "stopping":
            return self._stopping(sid, info, now)
        if info is None:
            return                                                              # cannot see the Pod: change nothing (a stop is retried above only in `stopping`)
        if state == "starting":
            if info.running and info.host and info.ssh_port:
                self._set_state(sid, "initializing", "pod running"); return
            if age > p.start_timeout_s:
                self._fail("the Pod did not become reachable in time")
                return self._begin_stop(sid, "the Pod did not become reachable in time")
            if not self._start_sent and not pending and age > self.gate.settle_s and info.status in ("EXITED", "STOPPED"):
                self._set_state(sid, "abandoned", "start was never sent")        # a crash between reservation and send: the Pod is stopped, nothing runs
            return
        if not info.running:                                                    # initializing / active / draining but the Pod is gone
            if self._set_state(sid, "ended", "the Pod stopped outside the controller"):
                self._note("external_stop", "", sid)
            return
        if state == "initializing":
            return self._initializing(sid, info, age, now)
        self._running(sess, st, state, sid, now_l, now)

    def _readiness_stop(self, sid: int, kind: str, reason: str, note: str) -> None:
        """Persistent or fatal readiness failure: the pause is written FIRST (durable), then the Pod is stopped. Claims stay blocked: the session never became active (migration 014)."""
        self.last_error = reason[:240]
        self._pause_durable(kind, reason, sid)
        self._note(note, reason[:200], sid)
        self._begin_stop(sid, "not usable: " + reason[:120])

    def _initializing(self, sid: int, info: PodInfo, age: float, now: float) -> None:
        p = self.policy
        idp = ["identity check failed (%s): %s" % (n, d) for n, s, d in identity_checks(p, info) if s in BLOCKING]
        if idp:
            return self._readiness_stop(sid, "readiness_persistent", "; ".join(idp), "readiness_persistent")
        if self._durable is not None and self._durable.get("paused"):             # e.g. a session adopted after a crash while the database says paused: never use this Pod
            return self._begin_stop(sid, "automatic start is paused")
        key = ReadyKey(sid, int(self.lease.fencing), p.approved_pod_id, info.boot_id, info.host, int(info.ssh_port) if info.ssh_port else None)
        try:
            res = self.readiness.poll(key, info)
        except Exception as e:                                                   # a bug in the readiness object is a "not ready" problem, never a crash of the loop
            res = Result("transient", ("the readiness check failed (%s)" % type(e).__name__,))
        if res.status == "fatal":
            return self._readiness_stop(sid, "readiness_fatal", "; ".join(res.problems) or "readiness failed fatally", "readiness_fatal")
        if res.status == "persistent":
            return self._readiness_stop(sid, "readiness_persistent", "; ".join(res.problems) or "readiness failed", "readiness_persistent")
        if res.status == "ready":
            bad = self.readiness.verify(res, key)                                # the controller re-derives manifest digest, agent hash, pin fingerprint and model digests ITSELF
            if bad:
                return self._readiness_stop(sid, "readiness_persistent", "evidence rejected: " + "; ".join(bad), "readiness_persistent")
            r = self.ledger.mark_ready(self.lease.holder, self.lease.fencing, sid, res.evidence)
            if r.get("ok"):
                self.failures = 0; self.last_error = None; self._last_activity = now
                return
            why = str(r.get("reason"))
            if why == "stale_lease":
                return
            if why in ("paused", "guard_missing", "bad_evidence"):
                return self._readiness_stop(sid, "readiness_persistent", "the database refused to activate the session: " + why, "readiness_persistent")
            self.last_error = "activation refused: " + why                       # recovery_pending, action_pending ...: stays initializing (and blocked), retried next tick, bounded by the init timeout
        elif res.problems:
            self.last_error = "; ".join(res.problems)[:240]
        if age > p.init_timeout_s:
            self._fail("the Pod did not become ready: " + (self.last_error or "the readiness check did not finish")[:100])
            self._begin_stop(sid, "not usable: " + (self.last_error or "readiness check did not finish")[:120])

    def _running(self, sess: Dict[str, Any], st: Dict[str, Any], state: str, sid: int, now_l: float, now: float) -> None:
        p = self.policy
        dem = self.demand()                                                      # fresh answer every tick, also during the drain
        busy = dem is None or dem[0] > 0 or dem[1] > 0
        est = (now_l - float(sess["started_at"])) / 3600.0 * float(sess["rate"])
        reserved = float(sess["reserved_usd"]); spent = float(st["spent_usd"])
        budget_gone = est >= reserved or spent >= p.daily_cap_usd
        hard_over = est >= reserved * self.overrun_factor or spent >= p.daily_cap_usd * self.overrun_factor
        if budget_gone and (hard_over or (dem is not None and dem[1] == 0)):
            if not p.auto_stop_enabled:
                self.needs_attention = "The session budget is used and automatic stop is off. Stop the Pod in the RunPod console: it is billing."; return
            return self._begin_stop(sid, "budget used (estimated %.2f of %.2f reserved)" % (est, reserved))
        if busy:
            self._last_activity = now; self._drain_started = None
            if state == "draining":
                self._set_state(sid, "active", "work appeared" if dem is not None else "demand unknown")
            return
        if state == "active" and now - self._last_activity < p.idle_grace_s:
            return                                                               # (a draining session, e.g. adopted after a crash, has already had its idle time: it continues straight away)
        if not p.auto_stop_enabled:
            self.needs_attention = "The Pod is idle and automatic stop is off. Stop it in the RunPod console: it is billing."; return
        # begin_drain moves active -> draining AND blocks new job claims in one transaction; called again while draining it renews the claim gate (it lapses by itself within gate_ttl_s
        # when this controller stops renewing, loses the lease, or the session leaves draining/stopping)
        r = self.ledger.begin_drain(self.lease.holder, self.lease.fencing, sid, self.gate_ttl_s)
        if not r.get("ok"):
            self._drain_started = None
            return
        if state == "active" or self._drain_started is None:
            self._drain_started = now                                            # a fresh drain, also after a restart or a lapsed gate
            return
        if now - self._drain_started >= self.drain_s:
            # The decision to stop is made by the DATABASE: it counts queued and processing jobs in the same transaction that moves the session to stopping, while the gate is held.
            r = self.ledger.stop_if_idle(self.lease.holder, self.lease.fencing, sid, "idle after drain")
            if r.get("ok"):
                self._stop_attempts = 0; self._last_stop_at = None; self._drain_started = None; self.phase = "stopping"
                self._stopping(sid, None, now)
            elif r.get("reason") == "busy":
                self._last_activity = now; self._drain_started = None             # work appeared (or the answer is unknown): back to active, the gate lapses at once
                self._set_state(sid, "active", "work appeared at the stop check")
            else:
                self._drain_started = None                                        # gate not held, lease problem ...: restart the drain; nothing was stopped

    def _begin_stop(self, sid: int, reason: str) -> None:
        if self._set_state(sid, "stopping", reason[:180]):
            self._stop_attempts = 0; self._last_stop_at = None; self._drain_started = None
            self.phase = "stopping"
            self._stopping(sid, None, self.clock())

    def _hold_gate(self) -> None:
        """Keep new claims blocked while the Pod is being stopped. A failure is tolerated: the gate then lapses after its TTL and claims resume (a job claimed on a stopping Pod is requeued by lease expiry)."""
        try:
            self.ledger.hold_gate(self.lease.holder, self.lease.fencing, self.gate_ttl_s)
        except GpuLedgerError:
            pass

    def _stopping(self, sid: int, info: Optional[PodInfo], now: float) -> None:
        p = self.policy
        self._hold_gate()
        if info is not None and not info.running and info.status not in ("STARTING", "PROVISIONING"):
            if self._set_state(sid, "ended", "stopped (provider status %s)" % info.status[:20]):   # refused while a provider action is unresolved
                self._stop_attempts = 0
                if not self.paused:                                               # a pause (host-key mismatch, repeated failures) keeps its alert until reset()
                    self.needs_attention = None
            return
        if not p.auto_stop_enabled:
            self.needs_attention = "A stop is needed and automatic stop is off. Stop the Pod in the RunPod console: it is billing."; return
        if self._last_stop_at is not None and now - self._last_stop_at < p.stop_verify_timeout_s:
            return
        if self._stop_attempts >= p.max_stop_attempts:
            self.needs_attention = "The Pod could NOT be confirmed stopped after %d attempts. It may still be billing: stop it in the RunPod console (Pod %s)." % (self._stop_attempts, p.approved_pod_id)
            self._note("stop_not_confirmed", "", sid); return
        res = self.gate.stop(sid, p.approved_pod_id)
        if not (res.outcome == "refused" and res.reason == "action_pending"):
            self._stop_attempts += 1; self._last_stop_at = now

    # ------------------------------------------------------------------ status (no secret in it)
    def snapshot(self) -> Dict[str, Any]:
        return {"phase": self.phase, "holder_has_lease": self.lease.fencing is not None, "fencing": self.lease.fencing, "recovered": self._recovered, "pod_id": self.policy.approved_pod_id,
                "auto_start_enabled": bool(self.policy.auto_start_enabled and self.allow_auto_start), "auto_stop_enabled": self.policy.auto_stop_enabled, "paused": self.paused,
                "failures": self.failures, "last_error": self.last_error, "needs_attention": self.needs_attention}
