"""Session clock guard (R8): the paid-time limits of one Pod session, counted from the Pod's start (DEPLOY_EPOCH = container start minus 60 s, the same
convention as scripts/pod_experiments/movie_batch.sh). No new job after no_new_job_after_s (T+15 min); nothing runs past hard_stop_s (T+18 min); a job's
timeout is capped to the time left before the hard stop."""
from __future__ import annotations

import time
from typing import Callable, Optional


class SessionClock:
    def __init__(self, deploy_epoch: float, no_new_job_after_s: float = 900, hard_stop_s: float = 1080, now_fn: Callable[[], float] = time.time,
                 min_useful_s: float = 20) -> None:
        if not (0 < no_new_job_after_s < hard_stop_s):
            raise ValueError("need 0 < no_new_job_after_s < hard_stop_s")
        self.deploy_epoch, self.no_new, self.hard, self.now_fn, self.min_useful = deploy_epoch, no_new_job_after_s, hard_stop_s, now_fn, min_useful_s

    def elapsed(self) -> float:
        return self.now_fn() - self.deploy_epoch

    def remaining(self) -> float:
        return self.hard - self.elapsed()

    def allow_new_job(self) -> bool:
        """False once elapsed is past no_new (strictly: exactly T+15 min still allows a job) or fewer than min_useful_s remain before the hard stop."""
        return self.elapsed() <= self.no_new and self.remaining() >= self.min_useful

    def cap_timeout(self, wanted_s: float) -> float:
        return max(0.0, min(wanted_s, self.remaining()))

    def reason_blocked(self) -> Optional[str]:
        if self.elapsed() > self.no_new:
            return "time guard: %.0f s is past %.0f s (no new job)" % (self.elapsed(), self.no_new)
        if self.remaining() < self.min_useful:
            return "only %.0f s left before the hard stop" % max(0.0, self.remaining())
        return None
