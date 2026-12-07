"""Hosted Pod worker against a real PostgreSQL (migrations 001-014) and a loopback fake S3 server: a job inserted exactly as the API inserts it (role mytrend_api) is started for by the real
controller + ledger (fake RunPod, fake readiness evidence), claimed by the worker through the real PostgresJobStore (claim gate + ready guard), rendered by a FAKE renderer, stored in S3 and seen
as completed; then the idle Pod is drained and stopped. Skipped without the throwaway database (scripts/run_pg_tests.py). No network beyond 127.0.0.1, no RunPod, no GPU, no spending."""
import hashlib
import json
import os
import shutil
import tempfile
import threading
import unittest

from worker.fakes import FakeChecker, FakeDecoder, FakeFinalizer, FakeModelPreflight, FakeRunner
from worker.gpu_controller import HostedGpuController
from worker.gpu_ledger import postgres_demand
from worker.hosted_pod_worker import HostedPodBridge, PodInfoRecorder, build_hosted_runtime
from worker.pod_lifecycle import LifecyclePolicy
from worker.runner import RunResult
from worker.tests.fake_pod_control import FakeRunPod
from worker.tests.fake_readiness import FakeReadiness
from worker.tests.helpers import make_jpeg
from worker.tests.test_gpu_ledger import A, POD, PgHarness
from worker.tests.test_s3 import AK, BUCKET, SK, FakeS3

NEEDED = ("MYTREND_TEST_PG_ADMIN_DSN", "MYTREND_TEST_PG_CONTROLLER_DSN", "MYTREND_TEST_PG_WORKER_DSN", "MYTREND_TEST_PG_API_DSN")
USER = "pa1b2c3d4_" + "0123456789abcdef" * 2                   # shape of a partner-derived user id
JID = "%024x" % 0xface01


@unittest.skipUnless(all(os.environ.get(k) for k in NEEDED), "needs the throwaway PostgreSQL (scripts/run_pg_tests.py)")
class TestHostedPodWorkerPg(unittest.TestCase):
    def setUp(self):
        import psycopg
        self.psycopg = psycopg
        self.h = PgHarness(); self.addCleanup(self.h.close); self.h.set_limits(); self.L = self.h.ledger
        self.h.admin.execute("TRUNCATE public.photo_consent")
        self.srv = FakeS3(); th = threading.Thread(target=self.srv.serve_forever, daemon=True); th.start()
        self.addCleanup(lambda: (self.srv.shutdown(), self.srv.server_close(), th.join(5)))
        self.dir = tempfile.mkdtemp(prefix="hpw_pg_"); self.addCleanup(shutil.rmtree, self.dir, True)
        files = os.path.join(self.dir, "templates"); os.makedirs(files); data = b"template-t_box" * 50
        open(os.path.join(files, "t_box.mp4"), "wb").write(data)
        json.dump({"templates": [{"id": "t_box", "file": "t_box.mp4", "sha256": hashlib.sha256(data).hexdigest(), "frames": 100, "fps": 25, "width": 720, "height": 1280, "mask": "box"}]},
                  open(os.path.join(self.dir, "registry.json"), "w"))
        env = {"MYTREND_ENV": "production", "STORE_BACKEND": "postgres", "DATABASE_URL": os.environ["MYTREND_TEST_PG_WORKER_DSN"], "GPU_CLAIM_GATE_ENABLED": "1", "CONSENT_WORDING_VERSIONS": "test-wording-v0", "STORAGE_BACKEND": "s3",
               "S3_ENDPOINT": "http://127.0.0.1:%d" % self.srv.server_address[1], "S3_BUCKET": BUCKET, "S3_ACCESS_KEY_ID": AK, "S3_SECRET_ACCESS_KEY": SK,
               "TEMPLATES_JSON": os.path.join(self.dir, "registry.json"), "TEMPLATES_ROOT": files, "WORK_DIR": os.path.join(self.dir, "work"), "JOB_TIMEOUT_S": "10"}
        self.pol = LifecyclePolicy(approved_pod_id=POD, key_path="k", auto_start_enabled=True, auto_stop_enabled=True, idle_grace_s=60, start_timeout_s=120, init_timeout_s=60,
                                   stop_verify_timeout_s=30, min_restart_gap_s=0, max_starts_per_day=3, budget_confirmed_by_owner=True, budget_confirmed_on="2026-12-07")
        self.pod = FakeRunPod(POD); self.rec = PodInfoRecorder(self.pod)
        self.renders = []
        def render(spec):
            self.renders.append(spec.job_id)
            open(spec.output_path, "wb").write(b"FAKEMP4" + spec.job_id.encode())
            return RunResult(1.0, "ok")
        self.rt = build_hosted_runtime(env, self.pol, lambda g: HostedPodBridge(self.pol, self.L, self.rec, g), readiness_inner=FakeModelPreflight(),
                                       runner=FakeRunner(render), checker=FakeChecker(True), finalizer=FakeFinalizer(), decoder=FakeDecoder())
        self.addCleanup(self.rt.c.store.close)
        self.t = [1000.0]
        self.ctl = HostedGpuController(self.pol, self.L, self.rec, postgres_demand(self.L), FakeReadiness(), holder=A, clock=lambda: self.t[0], drain_s=15, allow_auto_start=True)
        self.s3 = self.rt.c.storage

    def api_submit(self):
        """What PgJobStore.create does (web/lib/db_pg.ts), as the API role, after the API stored the photo in the bucket."""
        photo = make_jpeg(640, 480, 0, 1)
        self.s3.put_bytes("uploads/%s.jpg" % JID, photo)
        with self.psycopg.connect(os.environ["MYTREND_TEST_PG_API_DSN"]) as c:
            c.execute("SELECT set_config('app.user_id', %s, true)", (USER,))
            now = c.execute("SELECT public.mytrend_now()").fetchone()[0]
            c.execute("INSERT INTO public.jobs (id, user_id, template_id, idem_key, state, progress, attempts, input_key, input_key_2, created_at, updated_at) "
                      "VALUES (%s, %s, 't_box', %s, 'queued', 0, 0, %s, NULL, %s, %s)", (JID, USER, "hpw-1", "uploads/%s.jpg" % JID, now, now))
            c.execute("INSERT INTO public.photo_consent (job_id, slot, user_id, photo_sha256, adult_confirmed, rights_confirmed, wording_version, attested_at) "
                      "VALUES (%s, 1, %s, %s, true, true, 'test-wording-v0', %s)", (JID, USER, hashlib.sha256(photo).hexdigest(), now))     # the same transaction as the job (web/lib/db_pg.ts)

    def state(self):
        return self.h.admin.execute("SELECT state, output_key FROM public.jobs WHERE id = %s", (JID,)).fetchone()

    def tick(self, n, step=2):
        for _ in range(n):
            self.t[0] += step; self.ctl.tick()

    def test_api_job_to_pod_worker_to_s3_to_completed_and_the_idle_pod_stops(self):
        self.api_submit()
        self.assertEqual(self.L.demand(), (1, 0))                                       # the controller sees the API's job
        self.rt.handle({"input": {"job_id": JID}})
        self.assertEqual((self.state()[0], self.renders), ("queued", []))               # no GPU session: nothing is claimed
        self.tick(1); self.assertEqual(self.pod.start_calls, 1)                         # queued demand starts the approved Pod, once
        self.rt.handle({"input": {"job_id": JID}}); self.assertEqual(self.state()[0], "queued")      # starting / initializing: still unclaimed (ready guard)
        self.tick(4)
        self.assertEqual(self.L.budget_status()["open_session"]["state"], "active")
        self.rt.handle({"input": {"job_id": JID}})
        state, out = self.state()
        self.assertEqual((state, self.renders), ("completed", [JID]))
        self.assertEqual(out, "outputs/%s.mp4" % JID)
        self.assertTrue(self.s3.exists(out))                                            # the MP4 is in the (fake) bucket
        self.assertFalse(self.s3.exists("uploads/%s.jpg" % JID))                       # the user's photo was deleted after the job (the worker's janitor/finish path)
        with self.psycopg.connect(os.environ["MYTREND_TEST_PG_API_DSN"]) as c:         # the API role (what the public API reads) sees the finished job for ITS user only
            c.execute("SELECT set_config('app.user_id', %s, true)", (USER,))
            self.assertEqual(c.execute("SELECT state, output_key FROM public.jobs WHERE id = %s", (JID,)).fetchone(), ("completed", out))
            c.execute("SELECT set_config('app.user_id', %s, true)", ("someone-else",))
            self.assertIsNone(c.execute("SELECT 1 FROM public.jobs WHERE id = %s", (JID,)).fetchone())
        for _ in range(14):
            self.t[0] += 10; self.ctl.tick()
        self.assertEqual(self.pod.stop_calls, 1)                                         # idle: drained, then ONE stop, session ended
        self.assertEqual(self.L.budget_status().get("open_session"), None)

    def test_a_draining_gpu_never_lets_the_worker_claim(self):
        self.api_submit(); self.tick(1); self.tick(4)
        self.assertEqual(self.L.budget_status()["open_session"]["state"], "active")
        sess = self.L.budget_status()["open_session"]
        self.assertTrue(self.L.begin_drain(A, self.ctl.lease.fencing, int(sess["id"]), 60)["ok"])
        self.rt.handle({"input": {"job_id": JID}})
        self.assertEqual((self.state()[0], self.renders), ("queued", []))               # drain / ready guard: left queued, no attempt burnt


if __name__ == "__main__":
    unittest.main()
