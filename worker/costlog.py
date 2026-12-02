"""Per-attempt cost log (append-only JSONL), following the GPU cost-tracking rules of CLAUDE.md.
processing-only cost = processing_seconds / 3600 x hourly rate (estimate of pure GPU work); worker-time cost = wall_seconds / 3600 x rate (includes copy,
checks, labelling; still NOT the allocated Pod/endpoint bill, which includes idle and cold-start time and must come from the provider's billing).
If no rate is configured, cost fields are null: missing numbers are never invented. Every record is labelled estimate=true."""
from __future__ import annotations

import json
import os
import threading
from typing import Dict, Optional

_LOCK = threading.Lock()


class CostLog:
    def __init__(self, path: str, rate_per_hour: Optional[float]) -> None:
        if rate_per_hour is not None and rate_per_hour < 0:
            raise ValueError("rate must not be negative")
        self.path, self.rate = path, rate_per_hour
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)

    def record(self, job_id: str, attempt: int, worker_id: str, outcome: str, wall_s: float, processing_s: Optional[float], timestamp: float,
               extra: Optional[Dict] = None) -> Dict:
        rec = {"ts": round(timestamp, 3), "job_id": job_id, "attempt": attempt, "worker_id": worker_id, "outcome": outcome,
               "wall_seconds": round(wall_s, 3), "processing_seconds": None if processing_s is None else round(processing_s, 3),
               "rate_per_hour": self.rate, "estimate": True,
               "processing_cost": None if (self.rate is None or processing_s is None) else round(processing_s / 3600 * self.rate, 6),
               "worker_time_cost": None if self.rate is None else round(wall_s / 3600 * self.rate, 6)}
        for k, v in (extra or {}).items():
            rec.setdefault(k, v)                       # per-video facts (GPU memory peak, output size, resolution, frames, step times); None stays null
        with _LOCK, open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
        return rec


def summarize(path: str) -> Dict:
    """Totals over the log: attempts, successful jobs, failed attempts, seconds, estimated cost (null parts are skipped and counted as unknown)."""
    recs = []
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as fh:
            recs = [json.loads(l) for l in fh if l.strip()]
    ok = [r for r in recs if r["outcome"] == "completed"]
    proc = [r["processing_cost"] for r in recs if r["processing_cost"] is not None]
    wall = [r["worker_time_cost"] for r in recs if r["worker_time_cost"] is not None]
    total_wall_cost = sum(wall) if wall else None
    return {"attempts": len(recs), "successful_jobs": len(ok), "failed_or_retried_attempts": len(recs) - len(ok),
            "processing_cost_total": round(sum(proc), 6) if proc else None, "worker_time_cost_total": None if total_wall_cost is None else round(total_wall_cost, 6),
            "worker_time_cost_per_successful_job": (round(total_wall_cost / len(ok), 6) if (ok and total_wall_cost is not None) else None),
            "attempts_with_unknown_cost": sum(1 for r in recs if r["worker_time_cost"] is None), "estimate": True}
