"""A scripted readiness PORT for the controller tests (the real one is worker.gpu_readiness.GpuReadiness). No network, no process."""
from worker.gpu_readiness import ReadinessFatal, Result

GOOD_EVIDENCE = {"manifest_sha256": "a" * 64, "agent_sha256": "b" * 64, "host_key_fingerprint": "SHA256:" + "A" * 43, "pod_boot": "c" * 64, "models_checked": 13}


class FakeReadiness:
    """fn(info) -> a list of problems (transient; [] = ready), or ("persistent" | "fatal" | "transient", [problems]); it may raise ReadinessFatal (= fatal) or any other exception."""

    def __init__(self, fn=None, start_problems=None, verify_problems=None, evidence=None):
        self.fn, self._sp, self.verify_problems, self.evidence = fn, list(start_problems or []), list(verify_problems or []), dict(GOOD_EVIDENCE if evidence is None else evidence)
        self.keys, self.polls, self.cancels, self.shutdowns, self.verified = [], 0, 0, 0, []

    def start_problems(self):
        return list(self._sp)

    def poll(self, key, info):
        self.keys.append(key); self.polls += 1
        try:
            r = self.fn(info) if self.fn else []
        except ReadinessFatal as e:
            return Result("fatal", (str(e),), key=key)
        if isinstance(r, tuple):
            return Result(r[0], tuple(r[1]), key=key)
        if r:
            return Result("transient", tuple(r), key=key)
        return Result("ready", (), dict(self.evidence), {"m1": "d" * 64}, key, "tok", 0.0, 0.0)

    def verify(self, res, key):
        self.verified.append((res, key))
        return list(self.verify_problems)

    def cancel(self):
        self.cancels += 1

    def shutdown(self, join_s=5.0):
        self.shutdowns += 1
        return True
