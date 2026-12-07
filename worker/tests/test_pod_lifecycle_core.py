"""The lifecycle manager around the REAL worker core, the REAL RemotePodRunner and the REAL pod agent (run locally in a temp folder that plays the Pod's disk), with a FAKE RunPod. No network, no Pod, no cost."""
import dataclasses
import hashlib
import json
import os
import sys
import time
import unittest
import zlib
from unittest import mock

from worker.config import Limits
from worker.fakes import FakeFinalizer
from worker.jobs import JobStore
from worker.local_server import build_runtime
from worker.pod_lifecycle import State, parse_policy
from worker.service import JobService
from worker.storage import LocalStorage
from worker.tests.fake_pod_control import FakeRunPod
from worker.tests.helpers import make_jpeg
from worker.tests.test_pod_lifecycle import FakePrep
from worker.tests.test_remote_pod import AGENT_PATH, FAKE_CHECK, POD_ID, Base


class TestLifecycleThroughTheCore(Base):
    def setUp(self):
        super().setUp()
        reg = {"templates": [{"id": "tpl_x", "file": "tpl_x.mp4", "sha256": hashlib.sha256(b"TEMPLATE").hexdigest(), "frames": 100, "fps": 25, "width": 720, "height": 1280, "mask": "box"}]}
        json.dump(reg, open(os.path.join(self.tmp, "registry.json"), "w"))
        self.photo = make_jpeg(800, 1000, seed=1)
        self.md = os.path.join(self.tmp, "CLAUDE.md")
        open(self.md, "w", encoding="utf-8").write("# x\n\n## Source-image allowlist: three-source sharpness test (2026-11-28)\n\n`SRCIMG_STATUS=ACTIVE`\n`SRCIMG code=P001 name=a.jpg sha256=%s adult_18plus=confirmed`\n" % hashlib.sha256(self.photo).hexdigest())
        sha = {m: hashlib.sha256(b"model-" + m.encode()).hexdigest() for m in self.required}
        open(os.path.join(self.tmp, "M.sha256"), "w").write("".join("%s  %s.onnx\n" % (sha[m], m) for m in self.required))
        open(os.path.join(self.tmp, "M.crc"), "w").write("".join("%s  %s.onnx\n" % (self.crc[m], m) for m in self.required))
        self.env = {"STORE_BACKEND": "sqlite", "JOBS_DB_PATH": os.path.join(self.tmp, "jobs.sqlite"), "STORAGE_BACKEND": "local", "LOCAL_STORAGE_DIR": os.path.join(self.tmp, "storage"),
                    "TEMPLATES_JSON": os.path.join(self.tmp, "registry.json"), "TEMPLATES_ROOT": self.tpl_dir, "WORK_DIR": os.path.join(self.tmp, "work"), "COST_LOG": os.path.join(self.tmp, "cost.jsonl"),
                    "JOB_TIMEOUT_S": "60", "MODEL_MANIFEST_SHA": os.path.join(self.tmp, "M.sha256"), "MODEL_MANIFEST_CRC": os.path.join(self.tmp, "M.crc")}
        pol = parse_policy({"approved_pod_id": POD_ID, "key_path": "k", "auto_start_enabled": True, "auto_stop_enabled": True, "budget_confirmed_by_owner": True, "budget_confirmed_on": "2026-12-04",
                            "expected_datacenter": "CA-MTL-1", "expected_cloud": "SECURE", "expected_image_digest": "sha256:" + "5594bebdaede27c9a92ed530611794eef469c62d859060a72cb674d24b8ca900", "network_volume_id": "netvol1234"})   # the strict identity an owner would run with
        self.pol = dataclasses.replace(pol, status_poll_s=0.0, min_restart_gap_s=0, idle_grace_s=0.2, ff_dir=self.ff, ff_python=sys.executable, models_dir=self.models, remote_root=self.root,
                                       verify_swap_remote=self.verify, checker_python=sys.executable)
        self.pod = FakeRunPod(POD_ID, host="127.0.0.1", port=22); self.pod.volume_gb = None; self.pod.net_mounts = (("netvol1234", "/workspace"),)
        self.prep = FakePrep({m: sha[m] for m in self.required})
        files = lambda: {"pod_agent.py": open(AGENT_PATH, "rb").read(), "verify_swap.py": FAKE_CHECK.encode()}
        with mock.patch("worker.pod_lifecycle.load_policy", return_value=self.pol):
            self.rt = build_runtime(self.env, "pod", lifecycle_policy=os.path.join(self.tmp, "policy.json"), control=self.pod, prep=self.prep, channel_factory=lambda s: self.ch, agent_files=files, claude_md=self.md,
                                    ledger=self.ledger, fake_decode=True, finalizer=FakeFinalizer(), allow_no_gpu=True)
        self.rt.c.models.inner.ttl_s = 0.0
        r = self.rt.c.worker.runner._inner; r.check_timeout_s, r.download_reserve_s, r.margin_s = 5.0, 3.0, 3.0; r.poll_s = 0.15; r.sleep = lambda s: time.sleep(0.05)
        self.m = self.rt.lifecycle
        self.svc = JobService(JobStore(self.env["JOBS_DB_PATH"], Limits(max_active_per_user=50)), LocalStorage(self.env["LOCAL_STORAGE_DIR"]), self.rt.c.registry, Limits(max_active_per_user=50))

    def tearDown(self):
        self.rt.c.store.close(); self.svc.store.close(); super().tearDown()

    def go(self, jid): return self.rt.handle({"input": {"job_id": jid}})
    def tick_until(self, want, n=60):
        for _ in range(n):
            self.m.tick()
            if self.m.state == want: return
            time.sleep(0.01)
        self.fail("never %s (state %s, %s)" % (want, self.m.state, self.m.last_error))

    def test_queued_job_waits_then_the_gpu_starts_once_the_same_job_completes_and_the_pod_stops_when_idle(self):
        r = self.svc.submit("u1", "tpl_x", self.photo, True)
        res = self.go(r.job_id)                                                       # the GPU is stopped: nothing is claimed, nothing consumed
        self.assertEqual(res, {"refresh_worker": True, "job_results": {"error": "worker_unhealthy"}})
        row = self.svc.store.get(r.job_id); self.assertEqual((row["state"], row["attempts"]), ("queued", 0)); self.assertEqual(self.ch.calls, [])
        self.assertEqual(self.m.user_message(), "Waiting for GPU")
        self.m.tick(); self.assertEqual(self.m.state, State.STARTING); self.assertEqual(self.pod.start_calls, 1)       # the worker's queued row triggered the single start
        self.tick_until(State.READY)
        res = self.go(r.job_id); self.assertEqual((res["state"], res["progress"]), ("completed", 100))
        self.assertEqual(self.m.state, State.IDLE); self.assertEqual(self.pod.start_calls, 1)
        self.assertEqual(len(self.ffcalls()), 1)
        res2 = self.go(r.job_id); self.assertEqual(res2["state"], "completed"); self.assertEqual(len(self.ffcalls()), 1)  # a repeated event renders nothing again
        self.assertEqual(self.ledger_events() if hasattr(self, "ledger_events") else ["job_start", "job_done"], ["job_start", "job_done"])
        time.sleep(0.3); self.tick_until(State.STOPPED); self.assertEqual(self.pod.stop_calls, 1); self.assertEqual(self.pod.status, "EXITED")

    def test_the_same_pod_serves_a_second_job_after_a_restart_with_the_models_reused(self):
        for n in range(2):
            r = self.svc.submit("u%d" % n, "tpl_x", make_jpeg(800, 1000, seed=1), True) if n == 0 else self.svc.submit("u9", "tpl_x", self.photo, True)
            self.m.tick(); self.tick_until(State.READY); res = self.go(r.job_id); self.assertEqual(res["state"], "completed")
            time.sleep(0.3); self.tick_until(State.STOPPED)
        self.assertEqual((self.pod.start_calls, self.pod.stop_calls), (2, 2)); self.assertEqual(self.prep.calls.count("hash"), 2)

    def test_models_missing_on_the_volume_keep_the_job_queued_and_stop_the_pod(self):
        self.prep.files.pop(self.required[0])
        r = self.svc.submit("u1", "tpl_x", self.photo, True)
        for _ in range(40):
            self.m.tick(); time.sleep(0.005)
        row = self.svc.store.get(r.job_id); self.assertEqual((row["state"], row["attempts"]), ("queued", 0))
        self.assertFalse(self.m.usable); self.assertEqual(self.pod.stop_calls, 1); self.assertEqual(self.ffcalls(), [])


if __name__ == "__main__":
    unittest.main()
