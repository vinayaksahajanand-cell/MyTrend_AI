"""The two PRIVATE real templates prepared for the first real GPU test (scripts/pod_templates_prepare.py -> out/pod_session/), exercised through the real worker core against the LOCAL fake Pod
(no SSH, no Pod, no GPU, no cost): registry facts, hash check, solo and duo plumbing with the real template files and synthetic photos (no personal photo). Skipped when the prepared files are absent."""
import hashlib
import json
import os
import unittest

from worker.config import Limits
from worker.local_server import build_runtime
from worker.remote_pod import AGENT_PATH
from worker.templates import TemplateRegistry
from worker.tests.test_remote_pod import FAKE_CHECK, Base, LocalAgentChannel  # noqa: F401  (Base has no tests of its own)

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
POD = os.path.join(REPO, "out", "pod_session")
READY = os.path.isfile(os.path.join(POD, "registry.json")) and os.path.isfile(os.path.join(POD, "worker.pod.env"))


def read_env(path):
    out = {}
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1); out[k.strip()] = v.strip()
    return out


@unittest.skipUnless(READY, "run scripts/pod_templates_prepare.py first")
class TestRealTemplates(unittest.TestCase):
    def setUp(self):
        self.env = read_env(os.path.join(POD, "worker.pod.env"))
        self.reg = TemplateRegistry.load(self.env["TEMPLATES_JSON"], self.env["TEMPLATES_ROOT"], Limits())

    def test_registry_has_the_two_real_templates_with_the_right_facts(self):
        self.assertEqual(self.reg.ids(), ["drishyam_solo_01", "duo_couch_talk_1", "kling_solo_01"])     # kling_solo_01 added 2026-12-07 (one person, 8.04 s, label baked in)
        k = self.reg.get("kling_solo_01")
        self.assertEqual((k.faces, k.frames, k.fps, k.width, k.height, k.mask, k.label_region), (1, 201, 25.0, 1080, 1920, "box", (670, 1768, 378, 120)))
        self.assertLessEqual(k.duration_s, 10.0)
        solo, duo = self.reg.get("drishyam_solo_01"), self.reg.get("duo_couch_talk_1")
        self.assertEqual((solo.faces, solo.frames, solo.fps, solo.width, solo.height, solo.mask, solo.label_region), (1, 182, 25.0, 1080, 1920, "box", (670, 1768, 378, 120)))
        self.assertEqual((duo.faces, duo.frames, duo.fps, duo.width, duo.height, duo.mask, duo.label_region), (2, 145, 25.0, 1080, 1920, "box", (670, 1768, 378, 120)))
        self.assertEqual([(s.order, s.position, s.reference_frame, s.distance) for s in duo.face_slots], [("left-right", 0, 45, 0.3), ("left-right", 1, 45, 0.3)])
        self.assertIsNone(solo.face_slots)
        self.assertLessEqual(max(solo.duration_s, duo.duration_s), 10.0)

    def test_the_worker_hash_check_accepts_the_real_files_and_refuses_a_changed_one(self):
        for tid in self.reg.ids():
            t = self.reg.get(tid)
            self.assertEqual(hashlib.sha256(open(self.reg.path(t), "rb").read()).hexdigest(), t.sha256)
            self.assertEqual(self.reg.verify(t), self.reg.path(t))
        bad = json.load(open(self.env["TEMPLATES_JSON"], encoding="utf-8")); bad["templates"][0]["sha256"] = "0" * 63 + "1"
        from worker.errors import JobError
        reg2 = TemplateRegistry.from_document(bad, self.env["TEMPLATES_ROOT"], Limits())
        with self.assertRaises(JobError):
            reg2.verify(reg2.get(bad["templates"][0]["id"]))

    def test_the_api_registry_and_the_worker_registry_agree(self):
        a = json.load(open(os.path.join(POD, "api_registry.json"), encoding="utf-8"))["templates"]
        w = json.load(open(self.env["TEMPLATES_JSON"], encoding="utf-8"))["templates"]
        facts = lambda doc: sorted((e["id"], e["frames"], e["fps"], e["width"], e["height"], e.get("faces", 1), e["active"], e["sha256"]) for e in doc)
        self.assertEqual(facts(a), facts(w))                                              # the API can never disagree with the worker about solo / duo

    def test_the_repository_drafts_stay_inactive(self):
        duo = json.load(open(os.path.join(REPO, "templates", "private_test", "duo", "templates_private_duo.json"), encoding="utf-8"))["templates"][0]
        self.assertIs(duo["active"], False)
        solo_draft = os.path.join(REPO, ".worktrees", "gpu-optimization", "templates", "prep", "drishyam_solo_01", "registry_entry.draft.json")
        if os.path.isfile(solo_draft):
            self.assertIs(json.load(open(solo_draft, encoding="utf-8"))["templates"][0]["active"], False)


@unittest.skipUnless(READY, "run scripts/pod_templates_prepare.py first")
class TestRealTemplatesThroughTheCore(Base):
    """Solo and duo jobs on the REAL template files through the worker core and the pod runner, rendered by the fake FaceFusion on a local folder that plays the Pod's disk."""

    def setUp(self):
        super().setUp()
        from worker.fakes import FakeFinalizer
        from worker.jobs import JobStore
        from worker.service import JobService
        from worker.storage import LocalStorage
        from worker.tests.helpers import make_jpeg
        from worker.models import parse_manifest
        self.manifest = parse_manifest(read_env(os.path.join(POD, "worker.pod.env"))["MODEL_MANIFEST_SHA"], read_env(os.path.join(POD, "worker.pod.env"))["MODEL_MANIFEST_CRC"])
        for m in self.required:                                                              # the fake Pod's model files carry the REAL verified CRCs of the repository manifest
            with open(os.path.join(self.models, m + ".hash"), "w") as fh:
                fh.write(self.manifest[m][1])
        self.photos = [make_jpeg(800, 1000, seed=s) for s in (31, 32, 33)]
        md = os.path.join(self.tmp, "CLAUDE.md")
        lines = "".join("`SRCIMG code=P%03d name=img_%d.jpg sha256=%s adult_18plus=confirmed`\n" % (i + 1, i, hashlib.sha256(p).hexdigest()) for i, p in enumerate(self.photos))
        open(md, "w", encoding="utf-8").write("# x\n\n## Source-image allowlist: three-source sharpness test (2026-11-28)\n\n`SRCIMG_STATUS=ACTIVE`\n" + lines)
        env = read_env(os.path.join(POD, "worker.pod.env"))
        env.update(JOBS_DB_PATH=os.path.join(self.tmp, "jobs.sqlite"), LOCAL_STORAGE_DIR=os.path.join(self.tmp, "storage"), WORK_DIR=os.path.join(self.tmp, "work"), COST_LOG=os.path.join(self.tmp, "cost.jsonl"))
        files = lambda: {"pod_agent.py": open(AGENT_PATH, "rb").read(), "verify_swap.py": FAKE_CHECK.encode()}
        self.rt = build_runtime(env, "pod", pod_config=os.path.join(self.tmp, "none.json"), claude_md=md, channel_factory=lambda s: self.ch, agent_files=files, ledger=self.ledger, fake_decode=True,
                                finalizer=FakeFinalizer(), allow_no_gpu=True, session_loader=lambda: self.session)
        r = self.rt.c.worker.runner; r.check_timeout_s, r.download_reserve_s, r.margin_s = 5.0, 3.0, 3.0; r.poll_s = 0.15; r.sleep = lambda s: time.sleep(0.05)
        self.rt.c.models.ttl_s = 0.0
        lim = Limits(max_active_per_user=50)
        self.svc = JobService(JobStore(env["JOBS_DB_PATH"], lim), LocalStorage(env["LOCAL_STORAGE_DIR"]), self.rt.c.registry, lim)

    def tearDown(self):
        self.rt.c.store.close(); self.svc.store.close()
        super().tearDown()

    def test_the_readiness_check_uses_the_verified_manifest(self):
        self.assertEqual(len(self.manifest), 13)
        self.assertEqual(len(self.rt.c.models.manifest), 13)                                 # build_runtime loaded MODEL_MANIFEST_SHA / MODEL_MANIFEST_CRC from the prepared env
        self.assertTrue(self.rt.c.models.check().ok)
        with open(os.path.join(self.models, self.required[0] + ".hash"), "w") as fh:
            fh.write("deadbeef")                                                             # a Pod whose model does not match the verified manifest is not ready
        res = self.rt.c.models.check()
        self.assertFalse(res.ok); self.assertIn("differ from the verified manifest", res.problems[0])
        r = self.svc.submit("u9", "drishyam_solo_01", self.photos[0], True)
        out = self.rt.handle({"input": {"job_id": r.job_id}})
        self.assertEqual(out, {"refresh_worker": True, "job_results": {"error": "worker_unhealthy"}})
        row = self.svc.store.get(r.job_id)
        self.assertEqual((row["state"], row["attempts"]), ("queued", 0))                    # nothing claimed, nothing sent
        self.assertEqual(self.ch.calls.count("receive"), 0)

    def test_solo_job_on_the_real_solo_template(self):
        r = self.svc.submit("u1", "drishyam_solo_01", self.photos[0], True)
        res = self.rt.handle({"input": {"job_id": r.job_id}})
        self.assertEqual((res["state"], res["output_ready"]), ("completed", True))
        calls = self.ffcalls(); self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0][calls[0].index("-t") + 1].endswith("/in/drishyam_solo_01_s1_labelled.mp4"))
        self.assertEqual(calls[0][calls[0].index("--face-selector-mode") + 1], "one")        # one person: the unchanged one-person command
        self.assertEqual(self.remote_job_dirs(), [])

    def test_duo_job_on_the_real_duo_template_uses_the_registered_face_slots(self):
        r = self.svc.submit("u2", "duo_couch_talk_1", self.photos[1], True, self.photos[2], True)
        res = self.rt.handle({"input": {"job_id": r.job_id}})
        self.assertEqual(res["state"], "completed")
        c = self.ffcalls(); self.assertEqual(len(c), 2)
        for n, call in enumerate(c):
            self.assertEqual(call[call.index("--face-selector-mode") + 1], "reference")
            self.assertEqual(call[call.index("--reference-frame-number") + 1], "45")
            self.assertEqual(call[call.index("--reference-face-position") + 1], str(n))        # photo 1 -> left person (slot 0), photo 2 -> right person (slot 1)
        self.assertTrue(c[0][c[0].index("-t") + 1].endswith("/in/duo_couch_talk_1.mp4"))
        self.assertTrue(c[1][c[1].index("-t") + 1].endswith("/out/pass1.mp4"))
        self.assertEqual(self.remote_job_dirs(), [])

    def test_a_template_with_the_wrong_number_of_photos_is_refused_before_anything_is_sent(self):
        from worker.errors import JobError
        with self.assertRaises(JobError):
            self.svc.submit("u3", "duo_couch_talk_1", self.photos[0], True)
        with self.assertRaises(JobError):
            self.svc.submit("u3", "drishyam_solo_01", self.photos[0], True, self.photos[1], True)
        self.assertEqual(self.ch.calls, [])


import time  # noqa: E402  (used by setUp above)

if __name__ == "__main__":
    unittest.main()
