"""A LOCAL stand-in for the RunPod Serverless platform, for tests only. It reproduces the documented behaviour that matters to the handler (RunPod public docs, read
2026-11-30, second-hand; the real platform is NOT contacted and no endpoint exists):
- event = {"id": <platform job id>, "input": {...}}; /run input limit 10 MB; output must be JSON-serializable (otherwise the job FAILS);
- an exception escaping the handler => status FAILED and the exception details end up in the result (so the handler must never let one escape);
- a returned dict {"refresh_worker": True, "job_results": {...}} => the flag is stripped, the output is job_results, the worker is "restarted" (counted);
- an execution timeout marks the job TIMED_OUT (the real platform stops the worker; a Python thread cannot be killed, so the handler thread is left to finish and can
  be joined by the test);
- the platform can deliver the same job again (no exactly-once guarantee): redeliver();
- a returned dict with an "error" key is a FAILED job (status FAILED, error = that string, no output); OBSERVED with the real SDK 2.2.1 in its local test mode on 2026-11-30
  ("Job failed with error: job_not_found"). Other keys of that dict (for example `retry`) are not delivered. Not observed: the same check inside refresh_worker job_results;
- status objects: {"id", "status", "output" | "error", "delayTime", "executionTime"} (milliseconds)."""
from __future__ import annotations

import copy
import json
import threading
import time
from typing import Callable, Dict, List, Optional

MAX_RUN_INPUT = 10 * 1024 * 1024


class MockRunPod:
    def __init__(self, handler: Callable[[dict], object], execution_timeout_s: Optional[float] = None) -> None:
        self.handler, self.execution_timeout_s = handler, execution_timeout_s
        self.jobs: Dict[str, dict] = {}; self.queue: List[str] = []; self.refresh_count = 0; self.threads: List[threading.Thread] = []; self._n = 0

    # ----------------------------------------------------------- client side
    def run(self, payload: dict) -> dict:
        raw = json.dumps(payload)
        if len(raw.encode()) > MAX_RUN_INPUT:
            raise ValueError("input exceeds the 10 MB /run limit")
        self._n += 1; jid = "mock-%04d" % self._n
        self.jobs[jid] = {"status": "IN_QUEUE", "input": json.loads(raw)["input"], "created": time.time()}; self.queue.append(jid)
        return {"id": jid, "status": "IN_QUEUE"}

    def work_one(self) -> Optional[str]:
        if not self.queue:
            return None
        jid = self.queue.pop(0); self._execute(jid); return jid

    def runsync(self, payload: dict) -> dict:
        jid = self.run(payload)["id"]; self.queue.remove(jid); self._execute(jid); return self.status(jid)

    def redeliver(self, jid: str) -> dict:
        """The platform hands the same job to a worker again (duplicate delivery / retry)."""
        self._execute(jid); return self.status(jid)

    def status(self, jid: str) -> dict:
        j = self.jobs[jid]; out = {"id": jid, "status": j["status"]}
        for k in ("output", "error", "delayTime", "executionTime"):
            if k in j:
                out[k] = copy.deepcopy(j[k])
        return out

    # ----------------------------------------------------------- worker side
    def _execute(self, jid: str) -> None:
        j = self.jobs[jid]; j["status"] = "IN_PROGRESS"; j["delayTime"] = int((time.time() - j["created"]) * 1000)
        event = {"id": jid, "input": copy.deepcopy(j["input"])}; box: dict = {}
        def target() -> None:
            try:
                box["result"] = self.handler(event)
            except BaseException as exc:                      # the SDK catches exceptions; BaseException = the worker process died
                box["exc"] = exc
        t0 = time.time(); th = threading.Thread(target=target, daemon=True); th.start(); self.threads.append(th)
        th.join(self.execution_timeout_s)
        j["executionTime"] = int((time.time() - t0) * 1000)
        if th.is_alive():
            j["status"] = "TIMED_OUT"; j.pop("output", None); return
        j.pop("output", None); j.pop("error", None)
        if "exc" in box:
            exc = box["exc"]; j["status"] = "FAILED"; j["error"] = "%s: %s" % (type(exc).__name__, exc)       # details are returned to the caller
            if not isinstance(exc, Exception):
                j["worker_died"] = True
            return
        res = box["result"]
        try:
            res = json.loads(json.dumps(res, allow_nan=False))                  # non-serializable or NaN output => FAILED
        except (TypeError, ValueError):
            j["status"] = "FAILED"; j["error"] = "output is not JSON serializable"; return
        was_refresh = False
        if isinstance(res, dict) and res.get("refresh_worker") is True:
            self.refresh_count += 1; res = res.get("job_results"); was_refresh = True
        if isinstance(res, dict) and isinstance(res.get("error"), str) and not was_refresh:
            j["status"] = "FAILED"; j["error"] = res["error"]; return
        j["status"] = "COMPLETED"; j["output"] = res

    def join_threads(self, timeout: float = 30.0) -> None:
        for th in self.threads:
            th.join(timeout)
