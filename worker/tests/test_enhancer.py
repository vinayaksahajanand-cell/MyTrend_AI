"""The optional per-template face enhancer (large-face one-person templates): validation, the FaceFusion command, the registry key, the model checks, the worker core and the Pod runner.
No GPU, no Pod, no network, no real faces. Templates WITHOUT the setting must behave exactly as before (the commands are compared with and without)."""
import dataclasses
import hashlib
import json
import os
import sys
import unittest

from worker.config import ENHANCER_MODELS, Enhancer, FaceSlot, Limits
from worker.errors import Code
from worker.models import required_for, required_for_registry
from worker.runner import RunSpec, build_duo_commands, build_facefusion_command
from worker.templates import Template, TemplateRegistry
from worker.tests.helpers import Env, make_jpeg
from worker.tests.test_remote_pod import AGENT_PATH, FAKE_CHECK, Base, PodReadiness

ENH_FLAGS = {"face_enhancer", "--face-enhancer-model", "gfpgan_1.4", "--face-enhancer-blend"}


def spec(**kw):
    return RunSpec("a" * 24, "/w/source.jpg", "/w/tpl.mp4", "/w/out.mp4", kw.pop("mask", "box"), 60, "/w/tmp", **kw)


def entry(**over):
    d = {"id": "solo_big", "file": "x.mp4", "sha256": "ab" * 32, "frames": 100, "fps": 25, "width": 1080, "height": 1920, "mask": "box"}
    d.update(over)
    return d


class TestEnhancerValue(unittest.TestCase):
    def test_valid_and_default(self):
        self.assertEqual((Enhancer().model, Enhancer().blend), ("gfpgan_1.4", 80))               # the blend used in all earlier sessions
        for b in (1, 50, 100):
            self.assertEqual(Enhancer("gfpgan_1.4", b).blend, b)
        self.assertEqual(ENHANCER_MODELS, ("gfpgan_1.4",))

    def test_invalid_values_are_refused(self):
        for bad in (dict(blend=0), dict(blend=101), dict(blend=-5), dict(blend=True), dict(blend="80"), dict(blend=80.0), dict(model="codeformer"), dict(model="../x"), dict(model="")):
            with self.assertRaises(ValueError, msg=str(bad)):
                Enhancer(**bad)


class TestCommand(unittest.TestCase):
    def test_without_an_enhancer_nothing_changes(self):
        cmd = build_facefusion_command(spec())
        self.assertEqual(cmd[cmd.index("--processors") + 1], "face_swapper")
        self.assertFalse(ENH_FLAGS & set(cmd))
        self.assertEqual(cmd, build_facefusion_command(spec(enhancer=None)))

    def test_with_an_enhancer_exactly_the_proven_flags_are_added(self):
        cmd = build_facefusion_command(spec(enhancer=Enhancer("gfpgan_1.4", 75)))
        i = cmd.index("--processors")
        self.assertEqual(cmd[i:i + 3], ["--processors", "face_swapper", "face_enhancer"])
        j = cmd.index("--face-enhancer-model")
        self.assertEqual(cmd[j:j + 4], ["--face-enhancer-model", "gfpgan_1.4", "--face-enhancer-blend", "75"])
        self.assertEqual(cmd[cmd.index("--face-swapper-pixel-boost") + 1], "512x512")             # Pixel Boost stays mandatory
        base = build_facefusion_command(spec())
        self.assertEqual([x for x in cmd if x not in ENH_FLAGS | {"75"}], base)                   # ... and NOTHING else differs from the unchanged command

    def test_each_blend_value_reaches_the_command_and_the_other_flags_follow_the_template(self):
        for blend in (50, 75, 100):
            cmd = build_facefusion_command(spec(enhancer=Enhancer("gfpgan_1.4", blend)))
            self.assertEqual(cmd[cmd.index("--face-enhancer-blend") + 1], str(blend))
        occ = build_facefusion_command(spec(mask="occlusion", enhancer=Enhancer()))
        self.assertIn("xseg_1", occ); self.assertIn("face_enhancer", occ)

    def test_a_two_person_job_without_an_enhancer_never_gets_enhancer_flags(self):
        s = RunSpec("a" * 24, "/w/s1.jpg", "/w/t.mp4", "/w/o.mp4", "box", 60, "/w/tmp", "/w/s2.jpg", (FaceSlot(position=0), FaceSlot(position=1)))
        for c in build_duo_commands(s):
            self.assertFalse(ENH_FLAGS & set(c))

    def test_a_two_person_job_with_an_enhancer_runs_it_in_both_passes_and_changes_nothing_else(self):
        slots = (FaceSlot(position=0), FaceSlot(position=1))
        plain = build_duo_commands(RunSpec("a" * 24, "/w/s1.jpg", "/w/t.mp4", "/w/o.mp4", "box", 60, "/w/tmp", "/w/s2.jpg", slots))
        enh = build_duo_commands(RunSpec("a" * 24, "/w/s1.jpg", "/w/t.mp4", "/w/o.mp4", "box", 60, "/w/tmp", "/w/s2.jpg", slots, Enhancer("gfpgan_1.4", 70)))
        self.assertEqual(len(enh), 2)
        for e, p in zip(enh, plain):
            self.assertIn("face_enhancer", e); self.assertEqual(e[e.index("--face-enhancer-blend") + 1], "70")
            self.assertEqual([x for x in e if x not in ENH_FLAGS | {"70"}], p)                     # the face selection, paths and everything else are unchanged


class TestRegistry(unittest.TestCase):
    def load(self, **over):
        return TemplateRegistry.from_document({"templates": [entry(**over)]}, "/tmp")

    def test_default_is_no_enhancer(self):
        self.assertIsNone(self.load().get("solo_big").enhancer)

    def test_the_enhancer_key_is_parsed(self):
        t = self.load(enhancer={"model": "gfpgan_1.4", "blend": 60}).get("solo_big")
        self.assertEqual(t.enhancer, Enhancer("gfpgan_1.4", 60))
        self.assertEqual(self.load(enhancer={"blend": 90}).get("solo_big").enhancer, Enhancer("gfpgan_1.4", 90))      # the model defaults to gfpgan_1.4

    def test_bad_entries_are_refused(self):
        for bad in ({"blend": 0}, {"blend": 150}, {"model": "nope"}, {"blend": 60, "extra": 1}, "gfpgan", ["x"], 80, {"blend": True}):
            with self.assertRaises(ValueError, msg=str(bad)):
                self.load(enhancer=bad)
        self.assertEqual(self.load(faces=2, enhancer={"blend": 60}).get("solo_big").enhancer, Enhancer("gfpgan_1.4", 60))      # two-person templates may carry one too (both passes)

    def test_variants_may_share_one_video_file(self):
        doc = {"templates": [entry(id="solo_base"), entry(id="solo_e50", enhancer={"blend": 50}), entry(id="solo_e100", enhancer={"blend": 100})]}
        reg = TemplateRegistry.from_document(doc, "/tmp")
        self.assertEqual([reg.get(t).enhancer for t in ("solo_base", "solo_e50", "solo_e100")], [None, Enhancer("gfpgan_1.4", 50), Enhancer("gfpgan_1.4", 100)])


class TestModels(unittest.TestCase):
    def test_required_models(self):
        base = required_for(["box"])
        self.assertNotIn("gfpgan_1.4", base)
        self.assertEqual(required_for(["box"], ["gfpgan_1.4"]), base + ["gfpgan_1.4"])
        self.assertEqual(required_for(["box"], ["gfpgan_1.4", "gfpgan_1.4"]).count("gfpgan_1.4"), 1)
        self.assertIn("xseg_1", required_for(["occlusion"], ["gfpgan_1.4"]))

    def test_registry_wide_requirements_follow_the_active_templates(self):
        plain = TemplateRegistry.from_document({"templates": [entry()]}, "/tmp")
        enh = TemplateRegistry.from_document({"templates": [entry(), entry(id="solo_e", enhancer={"blend": 70})]}, "/tmp")
        self.assertEqual(required_for_registry(plain), required_for(["box"]))
        self.assertIn("gfpgan_1.4", required_for_registry(enh))
        off = TemplateRegistry.from_document({"templates": [entry(id="solo_e", enhancer={"blend": 70}, active=False)]}, "/tmp")
        self.assertNotIn("gfpgan_1.4", required_for_registry(off))                                  # an inactive template needs nothing

    def test_the_enhancer_model_is_in_the_verified_manifest(self):
        from worker.models import parse_manifest
        d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "infra_models", "facefusion-3.9.2")
        m = parse_manifest(os.path.join(d, "MANIFEST.sha256"), os.path.join(d, "MANIFEST.crc"))
        self.assertIn("gfpgan_1.4", m)                                                              # no new download or manifest entry is needed


class TestThroughTheCore(unittest.TestCase):
    def test_the_templates_enhancer_reaches_the_runner(self):
        env = Env()
        try:
            t = env.registry.get("t_box")
            env.registry._t["t_box"] = dataclasses.replace(t, enhancer=Enhancer("gfpgan_1.4", 65))
            a = env.service.submit("u1", "t_box", make_jpeg(800, 1000, seed=1), True)
            self.assertEqual(env.worker.process_job(a.job_id).state, "completed")
            self.assertEqual(env.runner.calls[-1].enhancer, Enhancer("gfpgan_1.4", 65))
            b = env.service.submit("u2", "t_occ", make_jpeg(800, 1000, seed=2), True)               # a template without the setting
            self.assertEqual(env.worker.process_job(b.job_id).state, "completed")
            self.assertIsNone(env.runner.calls[-1].enhancer)
        finally:
            import shutil
            shutil.rmtree(env.root, ignore_errors=True)


class TestPodPath(Base):
    def run_spec(self, enhancer):
        sp = self.spec()
        return self.runner.run(dataclasses.replace(sp, enhancer=enhancer)), sp

    def test_the_pod_runs_the_enhancer_flags_and_nothing_else_changes(self):
        self.run_spec(None)
        plain = self.ffcalls()[-1]
        self.run_spec(Enhancer("gfpgan_1.4", 55))
        enh = self.ffcalls()[-1]
        self.assertEqual(enh[enh.index("--processors") + 1:enh.index("--processors") + 3], ["face_swapper", "face_enhancer"])
        self.assertEqual(enh[enh.index("--face-enhancer-blend") + 1], "55")
        self.assertFalse(ENH_FLAGS & set(plain))
        strip = lambda c: [x for x in c if x not in ENH_FLAGS | {"55"}]
        self.assertEqual(len(strip(enh)), len(plain))                                               # same command apart from the enhancer flags and the job's own paths

    def test_readiness_needs_the_enhancer_model_only_when_a_template_uses_it(self):
        files = lambda: {"pod_agent.py": open(AGENT_PATH, "rb").read(), "verify_swap.py": FAKE_CHECK.encode()}
        tpl = self.registry.get("tpl_x")
        enh_reg = TemplateRegistry({"tpl_x": dataclasses.replace(tpl, enhancer=Enhancer("gfpgan_1.4", 70))}, self.tpl_dir, Limits())
        ok = PodReadiness(lambda: self.session, lambda s: self.ch, self.guard, self.registry, files, allow_no_gpu=True, ttl_s=0.0).check()
        self.assertTrue(ok.ok)                                                                       # no enhancer template: the 9 base models are enough
        r = PodReadiness(lambda: self.session, lambda s: self.ch, self.guard, enh_reg, files, allow_no_gpu=True, ttl_s=0.0).check()
        self.assertFalse(r.ok); self.assertIn("gfpgan_1.4.onnx", r.problems[0])                      # the Pod would not have the model: not ready, nothing claimed
        with open(os.path.join(self.models, "gfpgan_1.4.onnx"), "wb") as fh:
            fh.write(b"m")
        with open(os.path.join(self.models, "gfpgan_1.4.hash"), "w") as fh:
            fh.write("1a2b3c4d")
        self.assertTrue(PodReadiness(lambda: self.session, lambda s: self.ch, self.guard, enh_reg, files, allow_no_gpu=True, ttl_s=0.0).check().ok)


if __name__ == "__main__":
    unittest.main()
