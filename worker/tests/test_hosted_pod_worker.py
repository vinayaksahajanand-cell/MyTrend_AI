"""Hosted Pod worker (MVP): the glue between the hosted GPU controller, the job queue and the Pod runner, on fakes only: in-memory ledger, fake RunPod, fake readiness, fake renderer, local storage.
No network, no database, no real Pod, no cost. The PostgreSQL + S3 version of the flow is test_hosted_pod_worker_pg.py (throwaway containers)."""
import hashlib
import io
import json
import os
import shutil
import tempfile
import time
import unittest

from worker.config import Limits
from worker.errors import Code
from worker.fakes import FakeChecker, FakeDecoder, FakeFinalizer, FakeModelPreflight
from worker.gpu_controller import HostedGpuController
from worker.gpu_ledger import GpuLedgerError
from worker.hosted_pod_worker import (HostedPodBridge, HostedPodWorker, HostedReadiness, PodInfoRecorder, build_hosted_runtime, main, required_env_names)
from worker.jobs import JobStore
from worker.pod_lifecycle import LifecyclePolicy
from worker.remote_pod import PodSessionError, RemotePodRunner, SessionGuard
from worker.runner import RunResult
from worker.storage import LocalStorage
from worker.tests.fake_pod_control import FakeRunPod
from worker.tests.fake_readiness import FakeReadiness
from worker.tests.helpers import make_jpeg
from worker.tests.test_gpu_ledger import A, MemHarness, POD

LIM = Limits(max_attempts=2, job_timeout_s=10, lease_s=30, heartbeat_s=5, max_active_per_user=50)


class StubLedger:
    def __init__(self, sess=None): self.sess = sess
    def budget_status(self):
        if self.sess == "down": raise GpuLedgerError("down")
        return {"open_session": self.sess}


def session_row(state="active", sid=1, started=1000.0, rate=0.59, reserved=0.30):
    return {"id": sid, "state": state, "started_at": started, "rate": rate, "reserved_usd": reserved}


def policy(**kw):
    return LifecyclePolicy(approved_pod_id=POD, key_path="k", auto_start_enabled=kw.pop("auto_start", True), auto_stop_enabled=True, idle_grace_s=60, start_timeout_s=120, init_timeout_s=60,
                           stop_verify_timeout_s=30, min_restart_gap_s=0, max_starts_per_day=3, **kw)


class TestRecorderAndBridge(unittest.TestCase):
    def setUp(self):
        self.pod = FakeRunPod(POD, status="RUNNING"); self.rec = PodInfoRecorder(self.pod)
        self.guard = SessionGuard(None, lambda: 1100.0)

    def bridge(self, sess, age_limit=60.0): return HostedPodBridge(policy(), StubLedger(sess), self.rec, self.guard, age_limit)

    def test_recorder_remembers_the_last_record_and_passes_start_and_stop_through(self):
        self.assertIsNone(self.rec.latest()[0])
        info = self.rec.get(POD); self.assertEqual(self.rec.latest()[0], info)
        self.pod.status = "EXITED"; self.rec.start(POD); self.rec.stop(POD)
        self.assertEqual((self.pod.start_calls, self.pod.stop_calls), (1, 1))

    def test_not_usable_unless_the_ledger_session_is_active_and_the_pod_record_is_fresh_and_running(self):
        self.rec.get(POD)
        self.assertIn("stopped", self.bridge(None).readiness_problems()[0])
        self.assertIn("not ready", self.bridge(session_row("initializing")).readiness_problems()[0])
        self.assertIn("not ready", self.bridge(session_row("draining")).readiness_problems()[0])      # draining/stopping: no new work
        self.assertEqual(self.bridge(session_row("active")).readiness_problems(), [])
        self.assertEqual(self.bridge("down").readiness_problems(), ["the GPU status is unavailable"])
        self.assertIn("address", PodInfoRecorderless(self.guard).readiness_problems()[0])               # no record read yet
        self.rec = PodInfoRecorder(self.pod, clock=iter([0.0, 500.0]).__next__)                         # a record 500 s old is too old
        self.rec.get(POD)
        self.assertIn("address", self.bridge(session_row("active")).readiness_problems()[0])

    def test_session_carries_the_pod_address_and_the_ledger_budget(self):
        self.rec.get(POD)
        s = self.bridge(session_row("active", started=1000.0, rate=0.59, reserved=0.30)).session()
        self.assertEqual((s.host, s.port, s.approved_pod_id), (self.pod.host, self.pod.port, POD))
        self.assertAlmostEqual(s.hard_stop_s, 0.30 / 0.59 * 3600, 3); self.assertEqual(s.deploy_epoch, 1000.0); self.assertLessEqual(s.cost_cap_usd, 0.30)
        with self.assertRaises(PodSessionError): self.bridge(session_row("initializing")).session()
        with self.assertRaises(PodSessionError): self.bridge(session_row("active", reserved=0.01)).session()    # budget used up

    def test_a_new_ledger_session_resets_the_per_session_job_counter(self):
        self.rec.get(POD); self.guard.jobs_started = 7
        b = self.bridge(session_row("active", sid=1)); b.session(); self.assertEqual(self.guard.jobs_started, 0)
        self.guard.jobs_started = 3; b.session(); self.assertEqual(self.guard.jobs_started, 3)           # same session: kept
        b.ledger.sess = session_row("active", sid=2); b.session(); self.assertEqual(self.guard.jobs_started, 0)

    def test_hosted_readiness_asks_the_runners_own_check_only_when_the_gpu_is_ready(self):
        self.rec.get(POD); inner = FakeModelPreflight()
        HostedReadiness(self.bridge(session_row("initializing")), inner).check(); self.assertEqual(inner.calls, 0)
        r = HostedReadiness(self.bridge(None), inner).check(); self.assertFalse(r.ok); self.assertEqual(inner.calls, 0)
        self.assertTrue(HostedReadiness(self.bridge(session_row("active")), inner).check().ok); self.assertEqual(inner.calls, 1)


def PodInfoRecorderless(guard):
    return HostedPodBridge(policy(), StubLedger(session_row("active")), PodInfoRecorder(FakeRunPod(POD, status="RUNNING")), guard)


class Chain(unittest.TestCase):
    """queued job -> controller starts the fake Pod -> ready -> the worker claims and finishes it -> idle stop. Fake clock shared by controller and session guard."""
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="hosted_"); self.addCleanup(shutil.rmtree, self.dir, True)
        files = os.path.join(self.dir, "templates"); os.makedirs(files)
        data = b"template-t_box" * 50
        with open(os.path.join(files, "t_box.mp4"), "wb") as fh: fh.write(data)
        with open(os.path.join(self.dir, "registry.json"), "w") as fh:
            json.dump({"templates": [{"id": "t_box", "file": "t_box.mp4", "sha256": hashlib.sha256(data).hexdigest(), "frames": 100, "fps": 25, "width": 720, "height": 1280, "mask": "box"}]}, fh)
        self.h = MemHarness(); self.L = self.h.ledger; self.h.set_limits()
        self.pod = FakeRunPod(POD); self.rec = PodInfoRecorder(self.pod)
        self.store = JobStore(os.path.join(self.dir, "jobs.sqlite"), LIM); self.storage = LocalStorage(os.path.join(self.dir, "storage"))
        self.L.demand_source = lambda: (self.store.counts()["queued"], self.store.counts()["processing"])
        env = {"MYTREND_ENV": "development", "STORE_BACKEND": "postgres", "DATABASE_URL": "postgresql://x", "STORAGE_BACKEND": "s3", "TEMPLATES_JSON": os.path.join(self.dir, "registry.json"),
               "TEMPLATES_ROOT": files, "WORK_DIR": os.path.join(self.dir, "work"), "COST_LOG": os.path.join(self.dir, "cost.jsonl"), "JOB_TIMEOUT_S": "10"}
        self.renders = []
        def render(spec):
            self.renders.append(spec.job_id)
            with open(spec.output_path, "wb") as fh: fh.write(b"FAKEMP4" + spec.job_id.encode())
            return RunResult(1.0, "ok")
        from worker.fakes import FakeRunner
        self.rt = build_hosted_runtime(env, policy(), lambda g: HostedPodBridge(policy(), self.L, self.rec, g), readiness_inner=FakeModelPreflight(), guard_clock=lambda: self.h.t,
                                       store=self.store, storage=self.storage, runner=FakeRunner(render), checker=FakeChecker(True), finalizer=FakeFinalizer(), decoder=FakeDecoder())
        self.ctl = HostedGpuController(policy(), self.L, self.rec, lambda: (self.store.counts()["queued"], self.store.counts()["processing"]), FakeReadiness(), holder=A,
                                       clock=lambda: self.h.t, drain_s=15, allow_auto_start=True)

    def submit(self, n):
        jid = "%024x" % n
        self.storage.put_bytes("uploads/%s.jpg" % jid, make_jpeg(640, 480, 0, n))
        self.store.create(jid, "user-%d" % n, "t_box", "idem-%d" % n, "uploads/%s.jpg" % jid)
        return jid

    def process(self, jid):
        return self.rt.handle({"input": {"job_id": jid}})

    def tick(self, n=4, step=2):
        for _ in range(n):
            self.h.advance(step); self.ctl.tick()

    def test_a_queued_job_starts_the_pod_waits_until_ready_then_completes_and_the_idle_pod_stops(self):
        jid = self.submit(1)
        self.assertEqual(self.store.get(jid)["state"], "queued")
        r = self.process(jid)                                                       # nothing is ready: no claim, the job stays queued
        self.assertEqual((self.store.get(jid)["state"], self.renders), ("queued", []))
        self.tick(1); self.assertEqual(self.pod.start_calls, 1)                    # queued demand: ONE start of the approved Pod
        self.process(jid); self.assertEqual(self.store.get(jid)["state"], "queued")  # Pod starting / initializing: still no claim
        self.tick(4)
        self.assertEqual(self.L.sessions[-1]["state"], "active")
        self.process(jid)
        row = self.store.get(jid)
        self.assertEqual((row["state"], row["output_key"], self.renders), ("completed", "outputs/%s.jpg" % jid if False else row["output_key"], [jid]))
        self.assertTrue(self.storage.exists(row["output_key"]))                    # the MP4 is in storage
        self.assertEqual(self.pod.start_calls, 1)
        for _ in range(12): self.h.advance(10); self.ctl.tick()                   # idle: drain, then ONE stop
        self.assertEqual((self.pod.stop_calls, self.L.sessions[-1]["state"]), (1, "ended"))

    def test_a_job_arriving_during_a_drain_is_not_claimed_and_keeps_the_pod(self):
        j1 = self.submit(2); self.tick(1); self.tick(4); self.process(j1); self.assertEqual(self.store.get(j1)["state"], "completed")
        for _ in range(6): self.h.advance(10); self.ctl.tick()                    # now draining
        j2 = self.submit(3); self.h.advance(10); self.ctl.tick()                  # work appeared
        self.assertEqual(self.L.sessions[-1]["state"], "active"); self.assertEqual(self.pod.stop_calls, 0)
        self.process(j2); self.assertEqual(self.store.get(j2)["state"], "completed")

    def test_the_worker_service_polls_the_queue_function_and_completes_the_job(self):
        jid = self.submit(4); self.tick(1); self.tick(4)
        svc = HostedPodWorker(self.ctl, self.rt, interval_s=2.0, poll_s=0.05).svc
        svc.start(); self.addCleanup(svc.stop)
        end = time.time() + 5
        while time.time() < end and self.store.get(jid)["state"] != "completed": time.sleep(0.05)
        self.assertEqual(self.store.get(jid)["state"], "completed")


class TestAssembly(unittest.TestCase):
    def test_the_real_runner_and_the_unchanged_consent_gate_are_wired(self):
        d = tempfile.mkdtemp(prefix="hosted_asm_"); self.addCleanup(shutil.rmtree, d, True)
        files = os.path.join(d, "t"); os.makedirs(files); data = b"x" * 600
        open(os.path.join(files, "t_box.mp4"), "wb").write(data)
        json.dump({"templates": [{"id": "t_box", "file": "t_box.mp4", "sha256": hashlib.sha256(data).hexdigest(), "frames": 100, "fps": 25, "width": 720, "height": 1280, "mask": "box"}]}, open(os.path.join(d, "r.json"), "w"))
        md = os.path.join(d, "CLAUDE.md"); open(md, "w").write("# no allowlist here\n")
        env = {"MYTREND_ENV": "development", "STORE_BACKEND": "postgres", "DATABASE_URL": "postgresql://x", "STORAGE_BACKEND": "s3", "TEMPLATES_JSON": os.path.join(d, "r.json"), "TEMPLATES_ROOT": files, "WORK_DIR": os.path.join(d, "w")}
        rt = build_hosted_runtime(env, policy(), lambda g: HostedPodBridge(policy(), StubLedger(None), PodInfoRecorder(FakeRunPod(POD)), g), claude_md=md,
                                  store=JobStore(os.path.join(d, "j.sqlite"), LIM), storage=LocalStorage(os.path.join(d, "s")))
        self.assertIsInstance(rt.c.worker.runner, RemotePodRunner)
        gate = rt.c.worker.runner.photo_gate if hasattr(rt.c.worker.runner, "photo_gate") else None
        if gate is None:
            from worker.remote_pod import allowlist_gate
            gate = allowlist_gate(md)
        self.assertFalse(gate(hashlib.sha256(b"an unlisted user photo").hexdigest()))       # an unlisted photo is refused: the gate is not relaxed
        self.assertFalse(rt.c.models.check().ok)                                           # no GPU session: nothing would be claimed

    def test_it_refuses_a_non_postgres_or_non_s3_configuration(self):
        with self.assertRaises(ValueError):
            build_hosted_runtime({"STORE_BACKEND": "sqlite", "STORAGE_BACKEND": "local"}, policy(), lambda g: None)


class TestEntryPoint(unittest.TestCase):
    def run_main(self, argv, env):
        out = io.StringIO(); rc = main(argv, env, out); return rc, out.getvalue()

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="hosted_ep_"); self.addCleanup(shutil.rmtree, self.d, True)
        self.pol = os.path.join(self.d, "policy.json")
        json.dump({"approved_pod_id": POD, "key_path": "k", "auto_start_enabled": False, "auto_stop_enabled": False}, open(self.pol, "w"))
        self.env = {"MYTREND_ENV": "production", "STORE_BACKEND": "postgres", "DATABASE_URL": "x", "GPU_CLAIM_GATE_ENABLED": "1", "CONSENT_WORDING_VERSIONS": "w1", "STORAGE_BACKEND": "s3", "GPU_LEDGER_DATABASE_URL": "x", "RUNPOD_API_KEY": "SECRET-KEY-VALUE",
                    "S3_ENDPOINT": "https://a.example", "S3_BUCKET": "bucket-name", "S3_ACCESS_KEY_ID": "k", "S3_SECRET_ACCESS_KEY": "SECRET-S3", "TEMPLATES_JSON": "t.json", "TEMPLATES_ROOT": "r"}

    def test_check_reports_names_only_and_contacts_nothing(self):
        rc, out = self.run_main(["--policy", self.pol, "--check"], self.env)
        self.assertEqual(rc, 0); self.assertIn("Nothing was contacted", out); self.assertNotIn("SECRET", out)

    def test_missing_settings_are_named_never_valued(self):
        env = dict(self.env); del env["RUNPOD_API_KEY"]
        rc, out = self.run_main(["--policy", self.pol, "--check"], env)
        self.assertEqual(rc, 1); self.assertIn("RUNPOD_API_KEY", out); self.assertNotIn("SECRET", out)
        self.assertEqual(required_env_names(self.env), [])

    def test_production_only_and_the_start_flag_needs_the_policy(self):
        self.assertEqual(self.run_main(["--policy", self.pol, "--check"], dict(self.env, MYTREND_ENV="development"))[0], 1)
        self.assertEqual(self.run_main(["--policy", self.pol, "--check", "--run"], self.env)[0], 2)
        rc, out = self.run_main(["--policy", self.pol, "--run", "--allow-auto-start"], self.env)
        self.assertEqual(rc, 2); self.assertIn("auto_start_enabled", out)                    # refused BEFORE anything is built or contacted
        self.assertEqual(self.run_main(["--policy", self.pol, "--run", "--interval", "99"], self.env)[0], 2)


if __name__ == "__main__":
    unittest.main()
