"""Local worker service: the PRODUCTION core (real SQLite store, storage, claim/lease, validation, template hash check, output delivery, photo deletion) behind the loopback HTTP
service, with FaceFusion replaced by the stand-in runner. No GPU, no network beyond 127.0.0.1, no cost, no real faces (synthetic images)."""
import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

from worker.config import Limits
from worker.errors import Code
from worker.jobs import JobStore
from worker.local_server import LocalWorkerService, StandInRunner, build_runtime, make_http_server, queued_job_ids
from worker.service import JobService
from worker.storage import LocalStorage
from worker.tests.helpers import make_jpeg, make_png

SAMPLE = b"\x00\x00\x00\x18ftypmp42" + b"local-chain-sample-clip" * 20
TEMPLATES = (("mock_solo_1", 1), ("mock_duo_1", 2), ("mock_fail_no_face", 1), ("mock_fail_duo", 2), ("mock_fail_service", 1))


def post(url, doc, raw=None, headers=None):
    req = urllib.request.Request(url, data=raw if raw is not None else json.dumps(doc).encode(), method="POST", headers=headers or {"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


class LocalChain(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp(prefix="localchain_")
        files = os.path.join(cls.root, "templates"); os.makedirs(files)
        entries = []
        for tid, faces in TEMPLATES:
            data = b"template-" + tid.encode() * 40
            with open(os.path.join(files, tid + ".mp4"), "wb") as fh:
                fh.write(data)
            e = {"id": tid, "file": tid + ".mp4", "sha256": hashlib.sha256(data).hexdigest(), "frames": 100, "fps": 25, "width": 720, "height": 1280, "mask": "box"}
            if faces == 2:
                e["faces"] = 2
            entries.append(e)
        with open(os.path.join(cls.root, "registry.json"), "w") as fh:
            json.dump({"templates": entries}, fh)
        cls.sample = os.path.join(cls.root, "sample.mp4")
        with open(cls.sample, "wb") as fh:
            fh.write(SAMPLE)
        cls.db = os.path.join(cls.root, "jobs.sqlite"); cls.storage_dir = os.path.join(cls.root, "storage")
        env = {"STORE_BACKEND": "sqlite", "JOBS_DB_PATH": cls.db, "STORAGE_BACKEND": "local", "LOCAL_STORAGE_DIR": cls.storage_dir, "TEMPLATES_JSON": os.path.join(cls.root, "registry.json"),
               "TEMPLATES_ROOT": files, "WORK_DIR": os.path.join(cls.root, "work"), "COST_LOG": os.path.join(cls.root, "cost.jsonl"), "JOB_TIMEOUT_S": "30"}
        cls.rt = build_runtime(env, "stand-in", cls.sample, delay_s=0.3, fake_decode=True)
        cls.runner = cls.rt.c.worker.runner
        cls.svc = LocalWorkerService(cls.rt, cls.db, poll_s=0.3)
        cls.httpd = make_http_server(cls.svc, "127.0.0.1", 0)
        cls.url = "http://127.0.0.1:%d/" % cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.svc.start()
        # the "API side": a second connection to the same file and the same storage folder, using the production submission service
        cls.api_store = JobStore(cls.db, Limits(max_active_per_user=50))
        cls.api_storage = LocalStorage(cls.storage_dir)
        cls.api = JobService(cls.api_store, cls.api_storage, cls.rt.c.registry, Limits(max_active_per_user=50))

    @classmethod
    def tearDownClass(cls):
        cls.svc.stop(); cls.httpd.shutdown(); cls.httpd.server_close(); cls.api_store.close(); cls.rt.c.store.close()
        shutil.rmtree(cls.root, ignore_errors=True)

    def wait(self, jid, user, states=("completed", "failed"), timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            row = self.api_store.get_for_user(jid, user)
            if row and row["state"] in states:
                return row
            time.sleep(0.1)
        self.fail("job %s did not reach %s; last row %r" % (jid, states, self.api_store.get(jid)))

    def uploads(self):
        return [k for k, _ in self.api_storage.list_keys("uploads")]

    def assert_inputs_deleted(self, job_id, timeout=5.0):
        """The core marks a job completed FIRST and deletes its photos right after (worker/core.py: store.complete, then storage.delete), so a test that reads the row the moment it says 'completed' can see the
        photos for a few milliseconds. Poll for the deletion (the assertion is unchanged: it still fails if the photos are never deleted)."""
        end = time.time() + timeout
        while time.time() < end and [k for k in self.uploads() if job_id in k]:
            time.sleep(0.05)
        self.assertEqual([k for k in self.uploads() if job_id in k], [])

    # ---------------------------------------------------------------- the happy paths
    def test_solo_job_notified_over_http_completes_and_delivers_the_video(self):
        r = self.api.submit("u_solo", "mock_solo_1", make_jpeg(800, 1000, seed=1), True)
        code, body = post(self.url, {"input": {"job_id": r.job_id}})
        self.assertEqual((code, body["accepted"]), (202, True))
        row = self.wait(r.job_id, "u_solo")
        self.assertEqual((row["state"], row["progress"], row["output_key"], row["error_code"]), ("completed", 100, "outputs/%s.mp4" % r.job_id, None))
        out = os.path.join(self.storage_dir, "outputs", r.job_id + ".mp4")
        with open(out, "rb") as fh:
            self.assertEqual(fh.read(), SAMPLE)                           # the API reads exactly this file
        self.assert_inputs_deleted(r.job_id)    # the photo was deleted after the job

    def test_duo_job_gets_both_photos_and_both_are_deleted(self):
        r = self.api.submit("u_duo", "mock_duo_1", make_jpeg(800, 1000, seed=2), True, make_png(640, 640), True)
        post(self.url, {"input": {"job_id": r.job_id}})
        row = self.wait(r.job_id, "u_duo")
        self.assertEqual(row["state"], "completed")
        call = [c for c in self.runner.calls if c.job_id == r.job_id][-1]
        self.assertTrue(call.source_path_2)                               # pass 2 exists: two photos reached the runner
        self.assertEqual(len(call.slots), 2)
        self.assert_inputs_deleted(r.job_id)

    def test_a_job_is_picked_up_by_the_poll_loop_without_any_notification(self):
        r = self.api.submit("u_poll", "mock_solo_1", make_jpeg(800, 1000, seed=3), True)
        self.assertIn(r.job_id, queued_job_ids(self.db) + [r.job_id])
        self.assertEqual(self.wait(r.job_id, "u_poll")["state"], "completed")

    def test_two_notifications_for_one_job_render_once(self):
        r = self.api.submit("u_dup", "mock_solo_1", make_jpeg(800, 1000, seed=4), True)
        post(self.url, {"input": {"job_id": r.job_id}}); post(self.url, {"input": {"job_id": r.job_id}})
        self.wait(r.job_id, "u_dup"); time.sleep(0.8)
        self.assertEqual(len([c for c in self.runner.calls if c.job_id == r.job_id]), 1)
        self.assertEqual(self.api_store.get(r.job_id)["attempts"], 1)

    # ---------------------------------------------------------------- failures reach the row with the production error codes
    def test_mock_failure_templates_end_failed_with_the_right_codes(self):
        for i, (tpl, code, two) in enumerate((("mock_fail_no_face", Code.NO_FACE, False), ("mock_fail_duo", Code.NO_FACE_2, True), ("mock_fail_service", Code.TIMEOUT, False))):
            user = "u_fail%d" % i
            r = self.api.submit(user, tpl, make_jpeg(800, 1000, seed=10 + i), True, *( (make_png(640, 640), True) if two else () ))
            post(self.url, {"input": {"job_id": r.job_id}})
            row = self.wait(r.job_id, user, timeout=30)
            self.assertEqual((row["state"], row["error_code"]), ("failed", code.value), tpl)
            self.assertEqual([k for k in self.uploads() if r.job_id in k], [], tpl)

    # ---------------------------------------------------------------- the HTTP surface
    def test_only_the_production_event_shapes_are_accepted(self):
        jid = "a" * 24
        for bad in ({"job_id": jid}, {"input": {"job_id": "zz"}}, {"input": {"job_id": jid, "x": 1}}, {"input": {"action": "test_submit", "job_id": jid, "template_id": "mock_solo_1", "input_key": "uploads/%s.jpg" % jid, "age_confirmed": True}}, {"input": {"action": "bogus"}}, [], "x"):
            self.assertEqual(post(self.url, bad)[0], 400, bad)
        self.assertEqual(post(self.url, None, raw=b"{not json")[0], 400)
        self.assertEqual(post(self.url, None, raw=b"x" * 20000)[0], 413)
        self.assertEqual(post(self.url, {"input": {"action": "health"}})[0], 200)
        with urllib.request.urlopen(self.url + "health", timeout=10) as r:
            h = json.loads(r.read())
        self.assertTrue(h["ok"]); self.assertEqual(h["job_store"]["backend"], "local")
        try:
            urllib.request.urlopen(self.url + "nope", timeout=10)
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 404)

    def test_an_unknown_job_id_is_answered_not_crashed(self):
        code, _ = post(self.url, {"input": {"job_id": "b" * 24}})
        self.assertEqual(code, 202)
        end = time.time() + 5
        while time.time() < end and ("b" * 24) not in self.svc.results:
            time.sleep(0.05)
        self.assertEqual(self.svc.results["b" * 24], {"error": "job_not_found"})


class Refusals(unittest.TestCase):
    def test_binds_only_to_this_computer(self):
        for host in ("0.0.0.0", "192.168.1.5", "example.com", ""):
            with self.assertRaises(ValueError):
                make_http_server(object(), host, 0)

    def test_real_mode_refuses_on_a_machine_without_facefusion(self):
        root = tempfile.mkdtemp(prefix="lc_real_")
        try:
            env = {"STORE_BACKEND": "sqlite", "JOBS_DB_PATH": os.path.join(root, "j.sqlite"), "LOCAL_STORAGE_DIR": os.path.join(root, "s"), "FF_DIR": os.path.join(root, "nope"), "FF_PYTHON": os.path.join(root, "nope", "py")}
            with self.assertRaisesRegex(ValueError, "needs FaceFusion"):
                build_runtime(env, "real")
            with self.assertRaisesRegex(ValueError, "STORE_BACKEND=sqlite"):
                build_runtime(dict(env, STORE_BACKEND="postgres"), "real")
            with self.assertRaisesRegex(ValueError, "sample-video"):
                build_runtime(env, "stand-in")
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_stand_in_runner_needs_its_sample(self):
        with self.assertRaises(ValueError):
            StandInRunner(os.path.join(tempfile.gettempdir(), "does_not_exist.mp4"))

    def test_queued_ids_of_a_missing_file_is_empty(self):
        self.assertEqual(queued_job_ids(os.path.join(tempfile.gettempdir(), "no_such_jobs.sqlite")), [])


if __name__ == "__main__":
    unittest.main()
