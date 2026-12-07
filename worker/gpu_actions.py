"""Controller lease handling and fenced, durable GPU actions (Stage C2.2). Design and the limits of what it can guarantee: docs/GPU_LEDGER.md.

Flow of one provider action (start or stop), always in this order:
  1. intend      durable row; refused while any other action on that Pod is unresolved (so an UNKNOWN result blocks every further start/stop)
  2. authorize   succeeds only if this controller STILL owns the lease with at least (call timeout + margin) seconds left, so the call is over before a successor could exist
  3. send        exactly ONE provider call, never retried
  4. resolve     confirmed (the provider accepted), failed (a definite refusal: auth, capacity, not found) or UNKNOWN (anything else: timeout, network, 5xx, 409 ...)
An UNKNOWN action is resolved only by a read-only status check (`reconcile`), never by sending the action again. If the process dies after step 2, the row stays `authorized`;
the next owner's `recover` turns it into UNKNOWN and reconciles it the same way.

What this does NOT do: RunPod has no conditional or idempotent start/stop, so a controller that is paused (GC, VM freeze) AFTER authorize can still send a late request. The lease margin,
the client timeout and reconciliation shrink that window; they do not close it. Nothing here claims spending is bounded; see docs/GPU_LEDGER.md.
No call in this module reaches the network by itself: the provider is the injected `PodControl`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from worker.gpu_ledger import GpuLedger, GpuLedgerError
from worker.pod_control import PodCapacityError, PodControl, PodControlAuthError, PodNotFoundError


class ControllerLease:
    """Holds (holder, fencing token) for one controller process. `fencing` is None whenever the lease is not held or was lost: every action then refuses."""

    def __init__(self, ledger: GpuLedger, holder: str, ttl_s: float = 30.0) -> None:
        self.ledger, self.holder, self.ttl_s = ledger, holder, float(ttl_s)
        self.fencing: Optional[int] = None

    def acquire(self) -> bool:
        r = self.ledger.acquire_lease(self.holder, self.ttl_s)
        self.fencing = int(r["fencing"]) if r.get("ok") else None
        return self.fencing is not None

    def renew(self) -> bool:
        if self.fencing is None:
            return False
        try:
            r = self.ledger.renew_lease(self.holder, self.fencing, self.ttl_s)
        except GpuLedgerError:
            return False                                      # unknown: keep the token (the database decides) but report not-renewed so the caller stops acting
        if not r.get("ok"):
            self.fencing = None                               # lost: this controller must stop acting and recover from scratch
            return False
        return True

    def release(self) -> bool:
        if self.fencing is None:
            return False
        try:
            ok = bool(self.ledger.release_lease(self.holder, self.fencing).get("ok"))
        except GpuLedgerError:
            ok = False
        self.fencing = None
        return ok


@dataclass
class ActionResult:
    ok: bool                                   # True only when the provider accepted the call (confirmed)
    outcome: str                               # confirmed | failed | unknown | refused
    reason: str = ""
    action_id: Optional[int] = None


def verdict_for(kind: str, status: Optional[str], age_s: float, settle_s: float) -> str:
    """Read-only verdict from a provider status (None = the Pod does not exist). 'not_applied' is only concluded once `age_s` (time since authorization) exceeds `settle_s`,
    because a request that timed out on our side may still be in flight at the provider. Anything unclear stays 'pending' (a human or a later check decides)."""
    s = (status or "").upper() or None
    if kind == "start":
        if s in ("RUNNING", "STARTING", "PROVISIONING"):
            return "applied"
        if s in ("EXITED", None, "TERMINATED"):
            return "not_applied" if age_s >= settle_s else "pending"
        return "pending"                                       # ERROR or an unknown status
    if s in ("EXITED", "TERMINATED", None):
        return "applied"
    if s == "RUNNING":
        return "not_applied" if age_s >= settle_s else "pending"
    return "pending"


class GpuActionGate:
    def __init__(self, ledger: GpuLedger, lease: ControllerLease, pods: PodControl, *, call_timeout_s: float = 20.0, margin_s: float = 10.0,
                 settle_s: float = 30.0, intent_ttl_s: float = 60.0) -> None:
        self.ledger, self.lease, self.pods = ledger, lease, pods
        self.call_timeout_s, self.margin_s, self.settle_s, self.intent_ttl_s = float(call_timeout_s), float(margin_s), float(settle_s), float(intent_ttl_s)

    # ------------------------------------------------------------------ the two actions
    def start(self, session_id: int, pod_id: str) -> ActionResult:
        r = self._send("start", session_id, pod_id)
        if r.outcome == "failed" and session_id is not None:
            self._abandon(session_id, "start refused by the provider")
        return r

    def stop(self, session_id: Optional[int], pod_id: str) -> ActionResult:
        return self._send("stop", session_id, pod_id)

    def _send(self, kind: str, session_id: Optional[int], pod_id: str) -> ActionResult:
        fencing = self.lease.fencing
        if fencing is None:
            return ActionResult(False, "refused", "no_lease")
        timeout = getattr(self.pods, "timeout_s", None)
        if isinstance(timeout, (int, float)) and timeout > self.call_timeout_s:
            return ActionResult(False, "refused", "client_timeout_too_long")             # the authorization assumes the call ends within call_timeout_s
        h = self.lease.holder
        try:
            i = self.ledger.intend_action(h, fencing, session_id, pod_id, kind, self.intent_ttl_s)
            if not i.get("ok"):
                return ActionResult(False, "refused", str(i.get("reason")), i.get("action_id"))
            aid = int(i["action_id"])
            a = self.ledger.authorize_action(h, fencing, aid, self.call_timeout_s, self.margin_s)
            if not a.get("ok"):
                return ActionResult(False, "refused", str(a.get("reason")), aid)
        except GpuLedgerError:
            return ActionResult(False, "refused", "ledger_unavailable")                  # nothing was sent
        try:
            (self.pods.start if kind == "start" else self.pods.stop)(pod_id)             # exactly one call, never retried
            outcome, detail = "confirmed", "accepted"
        except (PodControlAuthError, PodCapacityError, PodNotFoundError) as e:
            outcome, detail = "failed", getattr(e, "kind", "refused")
        except Exception:
            outcome, detail = "unknown", "no definite answer"
        try:
            self.ledger.resolve_action(h, fencing, aid, outcome, detail)
        except GpuLedgerError:
            return ActionResult(outcome == "confirmed", "unknown" if outcome != "failed" else "failed", "ledger_unavailable_after_send", aid)   # row stays `authorized`; recovery reconciles it
        return ActionResult(outcome == "confirmed", outcome, detail, aid)

    def _abandon(self, session_id: int, reason: str) -> None:
        try:
            self.ledger.set_session_state(self.lease.holder, self.lease.fencing, session_id, "abandoned", reason)
        except GpuLedgerError:
            pass

    # ------------------------------------------------------------------ reconciliation (read-only provider calls only)
    def reconcile(self) -> List[Dict[str, Any]]:
        """Turn stale authorized actions into UNKNOWN and decide every UNKNOWN one from a read-only status check. Safe to call every tick. Never sends start or stop."""
        fencing = self.lease.fencing
        if fencing is None:
            return []
        h = self.lease.holder
        rec = self.ledger.recover_actions(h, fencing)
        if not rec.get("ok"):
            return []
        now = float(self.ledger.budget_status()["now"])
        out: List[Dict[str, Any]] = []
        for u in rec["unknown"]:
            try:
                status: Optional[str] = self.pods.get(u["pod_id"]).status
            except PodNotFoundError:
                status = None
            except Exception:
                out.append({"action_id": u["id"], "verdict": "pending", "why": "status check failed"})
                continue
            age = now - float(u["authorized_at"] or now)
            v = verdict_for(u["kind"], status, age, self.settle_s)
            r = self.ledger.reconcile_action(h, fencing, int(u["id"]), v, "status %s" % status)
            if r.get("ok") and v == "not_applied" and u["kind"] == "start" and u.get("session_id") is not None:
                self._abandon(int(u["session_id"]), "start never reached the provider")
            out.append({"action_id": u["id"], "verdict": v, "status": status})
        return out

    # ------------------------------------------------------------------ crash recovery of a new owner
    def recover(self) -> Dict[str, Any]:
        """Run once after every acquire (new token). Order: adopt the open session of an earlier owner, reconcile unresolved actions, then mark recovery done.
        A session opens only after this returns {'recovered': True}. Stopping an unowned running Pod is the manager's job (C2.3), not done here."""
        fencing = self.lease.fencing
        if fencing is None:
            return {"recovered": False, "reason": "no_lease"}
        h = self.lease.holder
        try:
            s = self.ledger.budget_status().get("open_session")
            if s is not None and int(s["fencing"]) < fencing:                                # adopt first: only the owner of a session may close it
                self.ledger.adopt_session(h, fencing, int(s["id"]))
            results = self.reconcile()
            m =self.ledger.mark_recovered(h, fencing)
        except GpuLedgerError:
            return {"recovered": False, "reason": "ledger_unavailable"}
        return {"recovered": bool(m.get("ok")), "reason": m.get("reason", ""), "reconciled": results}
