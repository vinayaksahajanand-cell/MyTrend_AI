"""Templates with PARTS (segments) and the "region" mask (added 2026-12-14).

A clip whose people change sides, turn away or kiss cannot be swapped well with one setting. A template entry may list `segments`: parts that follow each other, each with its own mask, face
slots, enhancer and tuning. The runner cuts each part out, renders it with its own settings (one or two FaceFusion passes), joins the parts and puts the template's sound back.
Local only: real ffmpeg on tiny synthetic clips (skipped when ffmpeg is not installed) and a FAKE FaceFusion that copies its target to its output. No GPU, no real faces."""
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from worker.config import FaceSlot, Limits, Segment
from worker.errors import Code
from worker.fakes import FakeRunner
from worker.models import required_for, required_for_registry
from worker.runner import (REGION_MASK_REGIONS, FaceFusionRunner, RunnerCancelled, RunnerFailure, RunnerTimeout, RunSpec, build_duo_commands, build_facefusion_command,
                           run_command_with_timeout)
from worker.templates import TemplateRegistry

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(REPO, "scripts"))
import verify_swap  # noqa: E402

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
N, FPS = 60, 30
LIM = Limits(max_template_seconds=15.0)


def entry(**over):
    e = {"id": "hug", "file": "hug.mp4", "sha256": "0" * 64, "frames": 243, "fps": 24, "width": 768, "height": 1344, "mask": "occlusion", "faces": 2,
         "face_slots": [{"reference_frame": 4, "position": 1, "distance": 0.4}, {"reference_frame": 4, "position": 0, "distance": 0.4}]}
    e.update(over)
    return e


POS = [{"mode": "position", "order": "left-right"}, {"mode": "position", "order": "right-left"}]


def load(*entries):
    return TemplateRegistry.from_document({"templates": list(entries)}, "/nonexistent", LIM)


class TestParsingParts(unittest.TestCase):
    def test_a_template_without_parts_is_unchanged(self):
        self.assertIsNone(load(entry()).get("hug").segments)

    def test_parts_inherit_what_they_leave_out_and_override_what_they_set(self):
        t = load(entry(enhancer={"model": "gfpgan_1.4", "blend": 50}, mask_blur=0.3,
                       segments=[{"start": 0, "end": 140}, {"start": 140, "end": 243, "mask": "region", "face_slots": POS, "enhancer": None, "detector_score": 0.3}])).get("hug")
        a, b = t.segments
        self.assertEqual((a.start, a.end, a.mask), (0, 140, "occlusion"))                  # inherited
        self.assertEqual(a.face_slots, t.face_slots)
        self.assertEqual((a.enhancer.blend, a.mask_blur, a.detector_score), (50, 0.3, None))
        self.assertEqual((b.start, b.end, b.mask), (140, 243, "region"))
        self.assertEqual([s.mode for s in b.face_slots], ["position", "position"])
        self.assertIsNone(b.enhancer)                                                         # null = none, not inherited
        self.assertEqual((b.mask_blur, b.detector_score), (0.3, 0.3))                        # mask_blur inherited, detector_score set

    def test_the_region_mask_is_accepted_for_a_whole_template_too(self):
        self.assertEqual(load(entry(mask="region")).get("hug").mask, "region")
        with self.assertRaises(ValueError):
            load(entry(mask="lips"))

    def test_parts_must_cover_the_frames_exactly(self):
        bad = {
            "gap": [{"start": 0, "end": 100}, {"start": 110, "end": 243}],
            "overlap": [{"start": 0, "end": 150}, {"start": 140, "end": 243}],
            "short": [{"start": 0, "end": 100}, {"start": 100, "end": 200}],
            "long": [{"start": 0, "end": 100}, {"start": 100, "end": 300}],
            "late start": [{"start": 5, "end": 100}, {"start": 100, "end": 243}],
            "one part": [{"start": 0, "end": 243}],
            "tiny part": [{"start": 0, "end": 3}, {"start": 3, "end": 243}],
            "seven parts": [{"start": i * 30, "end": (i + 1) * 30 if i < 6 else 243} for i in range(7)],
            "not a list": {"start": 0, "end": 243},
            "unknown key": [{"start": 0, "end": 100, "weight": 2}, {"start": 100, "end": 243}],
            "float frame": [{"start": 0, "end": 100.5}, {"start": 100.5, "end": 243}],
            "bool frame": [{"start": 0, "end": True}, {"start": 1, "end": 243}],
            "bad mask": [{"start": 0, "end": 100, "mask": "lips"}, {"start": 100, "end": 243}],
        }
        for name, segs in bad.items():
            with self.subTest(name):
                with self.assertRaises(ValueError):
                    load(entry(segments=segs))

    def test_part_settings_are_checked_like_the_template_ones(self):
        for over in ({"mask_blur": 0.33}, {"detector_score": 0.05}, {"mask_padding": [1, 2, 3]}, {"face_slots": [{"order": "left-right"}]},
                     {"face_slots": [{"order": "left-right"}, {"order": "left-right"}]}, {"enhancer": {"model": "other"}}, {"face_slots": [{"mode": "position", "position": 1}, {"mode": "position"}]}):
            with self.subTest(over):
                with self.assertRaises(ValueError):
                    load(entry(segments=[{"start": 0, "end": 100, **over}, {"start": 100, "end": 243}]))

    def test_a_one_person_template_has_parts_without_face_slots(self):
        e = entry(faces=1)
        del e["face_slots"]
        t = load({**e, "segments": [{"start": 0, "end": 100, "mask": "box"}, {"start": 100, "end": 243, "mask": "region"}]}).get("hug")
        self.assertEqual([(s.mask, s.face_slots) for s in t.segments], [("box", None), ("region", None)])
        with self.assertRaises(ValueError):
            load({**e, "segments": [{"start": 0, "end": 100, "face_slots": POS}, {"start": 100, "end": 243}]})

    def test_a_part_that_cannot_hold_a_template_is_refused_by_the_checked_constructor_too(self):
        t = load(entry(segments=[{"start": 0, "end": 100}, {"start": 100, "end": 243}])).get("hug")
        import dataclasses
        broken = dataclasses.replace(t, segments=(Segment(0, 100, "box", t.face_slots), Segment(120, 243, "box", t.face_slots)))
        with self.assertRaises(ValueError):
            TemplateRegistry({"hug": broken}, "/x", LIM)

    def test_the_models_a_part_needs_are_checked_at_start_up(self):
        reg = load(entry(segments=[{"start": 0, "end": 100}, {"start": 100, "end": 243, "mask": "region", "enhancer": {"model": "gfpgan_1.4", "blend": 50}}]))
        names = required_for_registry(reg)
        self.assertIn("bisenet_resnet_34", names)
        self.assertIn("xseg_1", names)
        self.assertIn("gfpgan_1.4", names)
        self.assertNotIn("bisenet_resnet_34", required_for(["box", "occlusion"]))
        self.assertIn("bisenet_resnet_34", required_for(["region"]))

    def test_an_older_worker_ignores_the_parts_key(self):
        """The old parser only reads the keys it knows, so a registry that has `segments` does not stop it from loading (it renders the whole clip with the entry's own settings)."""
        import re
        with open(os.path.join(REPO, "worker", "templates.py"), encoding="utf-8") as fh:
            src = fh.read()
        self.assertIsNone(re.search(r"set\(e\) - ", src))                                  # no unknown-key check on the entry itself


class TestRegionMaskCommand(unittest.TestCase):
    def spec(self, mask, **kw):
        return RunSpec("j" * 24, "/w/photo.jpg", "/w/t.mp4", "/w/out.mp4", mask, 100.0, **kw)

    def test_the_region_mask_adds_the_parser_and_leaves_the_lips_out(self):
        c = build_facefusion_command(self.spec("region"), "python")
        i = c.index("--face-mask-types")
        self.assertEqual(c[i:i + 3], ["--face-mask-types", "box", "region"])
        self.assertEqual(c[c.index("--face-parser-model") + 1], "bisenet_resnet_34")
        regions = c[c.index("--face-mask-regions") + 1:c.index("--face-mask-regions") + 1 + len(REGION_MASK_REGIONS)]
        self.assertEqual(tuple(regions), ("skin", "left-eyebrow", "right-eyebrow", "left-eye", "right-eye", "nose"))
        for lip in ("mouth", "upper-lip", "lower-lip"):
            self.assertNotIn(lip, c)
        self.assertNotIn("--face-occluder-model", c)
        self.assertIn("512x512", c)                                                        # pixel boost stays mandatory

    def test_the_other_masks_are_unchanged(self):
        box = build_facefusion_command(self.spec("box"), "python")
        self.assertEqual(box[box.index("--face-mask-types") + 1], "box")
        self.assertNotIn("region", box)
        self.assertNotIn("xseg_1", box)
        occ = build_facefusion_command(self.spec("occlusion"), "python")
        self.assertIn("xseg_1", occ)
        self.assertNotIn("--face-parser-model", occ)
        with self.assertRaises(ValueError):
            build_facefusion_command(self.spec("lips"), "python")

    def test_the_region_mask_runs_in_both_passes_of_a_duo(self):
        sp = RunSpec("j" * 24, "/w/a.jpg", "/w/t.mp4", "/w/o.mp4", "region", 100.0, None, "/w/b.jpg", (FaceSlot(mode="position"), FaceSlot(mode="position", order="right-left")))
        for c in build_duo_commands(sp, "python"):
            self.assertIn("region", c)
            self.assertIn("bisenet_resnet_34", c)


def ff(*args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def probe(path, stream="v:0", entries="nb_read_frames,r_frame_rate,width,height"):
    r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", stream, "-show_entries", "stream=" + entries, "-of", "json", path], capture_output=True, text=True)
    s = json.loads(r.stdout or "{}").get("streams", [])
    return s[0] if s else None


class Recorder:
    """exec_fn: real ffmpeg, and a FAKE FaceFusion that copies its target to its output (so the joined result can be compared with the template frame by frame)."""
    def __init__(self, fail_on=None, timeout_on=None, cancel_on=None, ffmpeg_fail=None):
        self.calls, self.fail_on, self.timeout_on, self.cancel_on, self.ffmpeg_fail = [], fail_on, timeout_on, cancel_on, ffmpeg_fail
        self.ff_count = 0

    def __call__(self, cmd, cwd, timeout, cancel=None):
        self.calls.append(list(cmd))
        if os.path.basename(cmd[0]).startswith("ffmpeg"):
            if self.ffmpeg_fail and self.ffmpeg_fail in " ".join(cmd):
                return 1, "Error: fake ffmpeg failure", False
            return run_command_with_timeout(cmd, None, timeout)      # the fake FaceFusion folder does not exist: ffmpeg runs in the current folder
        self.ff_count += 1
        if self.cancel_on == self.ff_count:
            raise RunnerCancelled()
        if self.timeout_on == self.ff_count:
            return -9, "", True
        if self.fail_on == self.ff_count:
            return 1, "fake FaceFusion failure in /secret/path", False
        shutil.copyfile(cmd[cmd.index("-t") + 1], cmd[cmd.index("-o") + 1])
        return 0, "processing succeeded in 1.5 seconds", False

    def ff_cmds(self):
        return [c for c in self.calls if not os.path.basename(c[0]).startswith("ffmpeg")]

    def ffmpeg_cmds(self):
        return [c for c in self.calls if os.path.basename(c[0]).startswith("ffmpeg")]


class NoGpu:
    def start(self):
        return self

    def stop(self):
        return 11.0, 22.0


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe not installed")
class TestRunnerWithParts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp(prefix="wk_seg_")
        P = lambda n: os.path.join(cls.d, n)  # noqa: E731
        cls.tpl, cls.silent, cls.photo1, cls.photo2 = P("t.mp4"), P("silent.mp4"), P("a.jpg"), P("b.jpg")
        enc = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "14", "-movflags", "+faststart"]
        ff("-f", "lavfi", "-i", "testsrc2=size=160x284:rate=%d" % FPS, "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100", "-frames:v", str(N), *enc, "-c:a", "aac", "-shortest", cls.tpl)
        ff("-f", "lavfi", "-i", "testsrc2=size=160x284:rate=%d" % FPS, "-frames:v", str(N), *enc, cls.silent)
        for p in (cls.photo1, cls.photo2):
            with open(p, "wb") as fh:
                fh.write(b"x")
        cls.slots = (FaceSlot(reference_frame=4, position=1, distance=0.4), FaceSlot(reference_frame=4, position=0, distance=0.4))
        cls.pos = (FaceSlot(mode="position"), FaceSlot(mode="position", order="right-left"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    def setUp(self):
        self.work = tempfile.mkdtemp(prefix="wk_seg_job_")
        self.out = os.path.join(self.work, "render.mp4")

    def tearDown(self):
        shutil.rmtree(self.work, ignore_errors=True)

    def runner(self, rec):
        return FaceFusionRunner("/ff", "python", exec_fn=rec, sampler_factory=NoGpu)

    def duo_spec(self, template=None, segments=None, **kw):
        segments = segments or (Segment(0, 25, "occlusion", self.slots), Segment(25, 60, "region", self.pos))
        return RunSpec("j" * 24, self.photo1, template or self.tpl, self.out, "occlusion", 200.0, os.path.join(self.work, "ff_temp"), self.photo2, self.slots, segments=segments, **kw)

    def assert_matches_template(self, template=None):
        o = probe(self.out)
        self.assertEqual((int(o["nb_read_frames"]), o["r_frame_rate"], o["width"], o["height"]), (N, "%d/1" % FPS, 160, 284))
        vals = verify_swap.changed_fractions(template or self.tpl, self.out, 160, 284)
        self.assertEqual(len(vals), N)
        self.assertLess(max(vals), 0.02, "a frame of the joined result is not the template's frame: the parts are not frame-exact")      # an identity copy twice re-encoded: only noise

    def test_a_two_person_template_with_two_parts_is_cut_rendered_and_joined_frame_exact_with_the_sound(self):
        rec = Recorder()
        res = self.runner(rec).run(self.duo_spec())
        self.assertAlmostEqual(res.processing_seconds, 6.0)                              # 4 FaceFusion passes of 1.5 s
        self.assert_matches_template()
        self.assertIsNotNone(probe(self.out, "a:0", "codec_name"), "the template's sound must be in the result")
        # order of work: cut 1, pass 1, pass 2, cut 2, pass 1, pass 2, join
        kinds = ["ffmpeg" if os.path.basename(c[0]).startswith("ffmpeg") else "ff" for c in rec.calls]
        self.assertEqual(kinds, ["ffmpeg", "ff", "ff", "ffmpeg", "ff", "ff", "ffmpeg"])
        # nothing is left behind
        self.assertFalse(os.path.exists(os.path.join(self.work, "ff_temp")))
        self.assertEqual(os.listdir(self.work), ["render.mp4"])

    def test_each_part_gets_its_own_settings_and_the_photos_stay_in_the_same_order(self):
        rec = Recorder()
        self.runner(rec).run(self.duo_spec())
        a1, a2, b1, b2 = rec.ff_cmds()
        val = lambda c, flag: c[c.index(flag) + 1]  # noqa: E731
        # photo 1 in every pass 1, photo 2 in every pass 2
        for c in (a1, b1):
            self.assertEqual(val(c, "-s"), self.photo1)
        for c in (a2, b2):
            self.assertEqual(val(c, "-s"), self.photo2)
        # part 1: occlusion mask, tuned reference (frame 4 of the clip = frame 4 of the template)
        for c in (a1, a2):
            self.assertIn("occlusion", c)
            self.assertNotIn("region", c)
            self.assertEqual(val(c, "--face-selector-mode"), "reference")
            self.assertEqual(val(c, "--reference-frame-number"), "4")
        self.assertEqual((val(a1, "--reference-face-position"), val(a2, "--reference-face-position")), ("1", "0"))
        # part 2: region mask, position selection, left face for photo 1 and right face for photo 2
        for c in (b1, b2):
            self.assertIn("region", c)
            self.assertNotIn("occlusion", c)
            self.assertEqual(val(c, "--face-selector-mode"), "one")
        self.assertEqual((val(b1, "--face-selector-order"), val(b2, "--face-selector-order")), ("left-right", "right-left"))
        # part 2 renders its own cut clip (24 frames long here), not the whole template
        self.assertNotEqual(val(a1, "-t"), self.tpl)
        self.assertNotEqual(val(b1, "-t"), val(a1, "-t"))
        # the join takes the template's sound
        join = rec.ffmpeg_cmds()[-1]
        self.assertEqual(join[join.index("-i", join.index("-i") + 1) + 1], self.tpl)

    def test_a_reference_frame_is_a_number_of_the_whole_template_and_is_moved_into_the_part(self):
        slots = (FaceSlot(reference_frame=30, position=1, distance=0.4), FaceSlot(reference_frame=30, position=0, distance=0.4))
        rec = Recorder()
        self.runner(rec).run(self.duo_spec(segments=(Segment(0, 25, "box", self.pos), Segment(25, 60, "box", slots))))
        _, _, b1, b2 = rec.ff_cmds()
        self.assertEqual(b1[b1.index("--reference-frame-number") + 1], "5")                # 30 - 25
        self.assertEqual(b2[b2.index("--reference-frame-number") + 1], "5")
        # a reference frame outside the part is kept inside it
        out = FaceFusionRunner._slot_in_part(FaceSlot(reference_frame=3, position=0), Segment(25, 60))
        self.assertEqual(out.reference_frame, 0)
        self.assertEqual(FaceFusionRunner._slot_in_part(FaceSlot(reference_frame=99), Segment(25, 60)).reference_frame, 34)

    def test_a_one_person_template_with_parts_runs_one_pass_per_part(self):
        rec = Recorder()
        spec = RunSpec("j" * 24, self.photo1, self.tpl, self.out, "box", 200.0, os.path.join(self.work, "ff_temp"),
                       segments=(Segment(0, 20, "box"), Segment(20, 45, "region"), Segment(45, 60, "occlusion")))
        self.runner(rec).run(spec)
        self.assertEqual(len(rec.ff_cmds()), 3)
        self.assertEqual([("region" in c, "occlusion" in c) for c in rec.ff_cmds()], [(False, False), (True, False), (False, True)])
        self.assert_matches_template()

    def test_a_template_without_sound_gives_a_result_without_sound(self):
        self.runner(Recorder()).run(self.duo_spec(template=self.silent))
        self.assert_matches_template(self.silent)
        self.assertIsNone(probe(self.out, "a:0", "codec_name"))

    def test_the_part_settings_reach_the_command(self):
        segs = (Segment(0, 25, "box", self.slots, None, 0.5, (1, 2, 3, 4), 0.3), Segment(25, 60, "box", self.pos))
        rec = Recorder()
        from worker.config import Enhancer
        segs = (dataclass_replace(segs[0], enhancer=Enhancer("gfpgan_1.4", 50)), segs[1])
        self.runner(rec).run(self.duo_spec(segments=segs))
        a1 = rec.ff_cmds()[0]
        b1 = rec.ff_cmds()[2]
        self.assertEqual(a1[a1.index("--face-mask-blur") + 1], "0.5")
        self.assertEqual(a1[a1.index("--face-mask-padding") + 1:a1.index("--face-mask-padding") + 5], ["1", "2", "3", "4"])
        self.assertEqual(a1[a1.index("--face-detector-score") + 1], "0.3")
        self.assertEqual(a1[a1.index("--face-enhancer-blend") + 1], "50")
        for flag in ("--face-mask-blur", "--face-mask-padding", "--face-detector-score", "--face-enhancer-blend"):
            self.assertNotIn(flag, b1)

    def test_a_failure_in_a_later_part_leaves_no_result_and_no_files(self):
        for fail_on in (1, 3, 4):
            with self.subTest(fail_on=fail_on):
                with self.assertRaises(RunnerFailure) as cm:
                    self.runner(Recorder(fail_on=fail_on)).run(self.duo_spec())
                self.assertEqual(cm.exception.code, Code.RUNNER_FAILED)
                self.assertFalse(os.path.exists(self.out))
                self.assertEqual(os.listdir(self.work), [])

    def test_a_timeout_a_shutdown_and_an_ffmpeg_failure_are_classified(self):
        with self.assertRaises(RunnerTimeout):
            self.runner(Recorder(timeout_on=3)).run(self.duo_spec())
        self.assertEqual(os.listdir(self.work), [])
        with self.assertRaises(RunnerFailure) as cm:
            self.runner(Recorder(cancel_on=2)).run(self.duo_spec())
        self.assertEqual(cm.exception.code, Code.WORKER_LOST)
        with self.assertRaises(RunnerFailure) as cm:
            self.runner(Recorder(ffmpeg_fail="select=")).run(self.duo_spec())
        self.assertEqual((cm.exception.code, os.listdir(self.work)), (Code.RUNNER_FAILED, []))
        self.assertIn("cutting part 1", cm.exception.detail)
        with self.assertRaises(RunnerFailure) as cm:
            self.runner(Recorder(ffmpeg_fail="concat")).run(self.duo_spec())
        self.assertIn("joining the parts", cm.exception.detail)
        self.assertEqual(os.listdir(self.work), [])

    def test_the_time_limit_covers_all_parts(self):
        spec = self.duo_spec()
        spec = RunSpec(**{**spec.__dict__, "timeout_s": 0.0})
        with self.assertRaises(RunnerTimeout):
            self.runner(Recorder()).run(spec)
        self.assertEqual(os.listdir(self.work), [])

    def test_a_render_that_may_not_be_overwritten_is_refused_first(self):
        with open(self.out, "wb") as fh:
            fh.write(b"x")
        with self.assertRaises(RunnerFailure) as cm:
            self.runner(Recorder()).run(self.duo_spec())
        self.assertEqual(cm.exception.code, Code.INTERNAL)

    def test_a_template_without_parts_still_takes_the_old_path_with_no_ffmpeg_call(self):
        rec = Recorder()
        spec = RunSpec("j" * 24, self.photo1, self.tpl, self.out, "box", 200.0, os.path.join(self.work, "ff_temp"))
        self.runner(rec).run(spec)
        self.assertEqual(len(rec.calls), 1)
        self.assertFalse(os.path.basename(rec.calls[0][0]).startswith("ffmpeg"))

    def test_a_two_person_part_without_slots_is_refused(self):
        with self.assertRaises(RunnerFailure) as cm:
            self.runner(Recorder()).run(self.duo_spec(segments=(Segment(0, 25, "box"), Segment(25, 60, "box"))))
        self.assertEqual(cm.exception.code, Code.INTERNAL)
        self.assertEqual(os.listdir(self.work), [])


def dataclass_replace(obj, **kw):
    import dataclasses
    return dataclasses.replace(obj, **kw)


class TestCoreHandsTheParts(unittest.TestCase):
    def test_the_job_core_passes_the_parts_of_the_template_to_the_runner(self):
        with open(os.path.join(REPO, "worker", "core.py"), encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("tpl.detector_score, tpl.segments, contact_paths))", src)
        fr = FakeRunner("ok")
        self.assertTrue(hasattr(RunSpec("j", "a", "t", "o", "box", 1.0), "segments"))
        self.assertIsNone(RunSpec("j", "a", "t", "o", "box", 1.0).segments)
        self.assertEqual(fr.calls, [])


class TestOcclusionManyMask(unittest.TestCase):
    """The optional "occlusion_many" mask (2026-12-16): FaceFusion's occluder "many" = xseg_1 + xseg_2 + xseg_3. Never the default; the other masks must stay byte-identical."""

    def spec(self, mask, **kw):
        return RunSpec("j" * 24, "/w/photo.jpg", "/w/t.mp4", "/w/out.mp4", mask, 100.0, **kw)

    def test_the_command_uses_the_many_occluder_and_nothing_else_changes(self):
        c = build_facefusion_command(self.spec("occlusion_many"), "python")
        i = c.index("--face-mask-types")
        self.assertEqual(c[i:i + 3], ["--face-mask-types", "box", "occlusion"])
        self.assertEqual(c[c.index("--face-occluder-model") + 1], "many")
        self.assertNotIn("xseg_1", c)
        self.assertNotIn("--face-parser-model", c)
        self.assertIn("512x512", c)                                                          # pixel boost stays mandatory
        old = build_facefusion_command(self.spec("occlusion"), "python")
        old[old.index("xseg_1")] = "many"                                                    # the ONLY difference to the plain occlusion command is the model name
        self.assertEqual(c, old)

    def test_the_plain_occlusion_command_is_unchanged(self):
        c = build_facefusion_command(self.spec("occlusion"), "python")
        i = c.index("--face-mask-types")
        self.assertEqual(c[i:i + 5], ["--face-mask-types", "box", "occlusion", "--face-occluder-model", "xseg_1"])
        self.assertNotIn("many", c)

    def test_tuning_flags_still_apply(self):
        c = build_facefusion_command(self.spec("occlusion_many", mask_blur=0.5, mask_padding=(0, 0, 5, 0), detector_score=0.35), "python")
        self.assertEqual(c[c.index("--face-mask-blur") + 1], "0.5")
        self.assertEqual(c[c.index("--face-detector-score") + 1], "0.35")

    def test_it_runs_in_both_passes_of_a_duo(self):
        sp = RunSpec("j" * 24, "/w/a.jpg", "/w/t.mp4", "/w/o.mp4", "occlusion_many", 100.0, None, "/w/b.jpg", (FaceSlot(mode="position"), FaceSlot(mode="position", order="right-left")))
        cmds = build_duo_commands(sp, "python")
        self.assertEqual(len(cmds), 2)
        for c in cmds:
            self.assertEqual(c[c.index("--face-occluder-model") + 1], "many")

    def test_a_template_and_a_part_may_use_it_and_a_part_inherits_it(self):
        self.assertEqual(load(entry(mask="occlusion_many")).get("hug").mask, "occlusion_many")
        t = load(entry(mask="occlusion_many", segments=[{"start": 0, "end": 100}, {"start": 100, "end": 243, "mask": "box"}])).get("hug")
        self.assertEqual([s.mask for s in t.segments], ["occlusion_many", "box"])
        t = load(entry(mask="box", segments=[{"start": 0, "end": 100}, {"start": 100, "end": 243, "mask": "occlusion_many"}])).get("hug")
        self.assertEqual([s.mask for s in t.segments], ["box", "occlusion_many"])
        with self.assertRaises(ValueError):
            load(entry(segments=[{"start": 0, "end": 100}, {"start": 100, "end": 243, "mask": "many"}]))        # only the exact name is accepted
        with self.assertRaises(ValueError):
            load(entry(mask="many"))

    def test_the_three_models_are_required_once_each_and_only_when_used(self):
        names = required_for(["occlusion_many"])
        for n in ("xseg_1", "xseg_2", "xseg_3"):
            self.assertEqual(names.count(n), 1, n)
        both = required_for(["occlusion", "occlusion_many"])
        self.assertEqual(both.count("xseg_1"), 1)
        for masks in (["box"], ["occlusion"], ["region"], ["box", "occlusion", "region"], []):
            got = required_for(masks)
            self.assertNotIn("xseg_2", got)
            self.assertNotIn("xseg_3", got)

    def test_a_part_with_the_mask_adds_the_models_to_the_registry_check(self):
        reg = load(entry(mask="box", segments=[{"start": 0, "end": 100}, {"start": 100, "end": 243, "mask": "occlusion_many"}]))
        names = required_for_registry(reg)
        for n in ("xseg_1", "xseg_2", "xseg_3"):
            self.assertIn(n, names)
        old = required_for_registry(load(entry(mask="occlusion", segments=[{"start": 0, "end": 100}, {"start": 100, "end": 243, "mask": "region"}])))
        self.assertNotIn("xseg_2", old)
        self.assertNotIn("xseg_3", old)

    def test_the_serverless_start_up_check_covers_the_masks_of_the_parts(self):
        """The start-up check used only each template's own mask, so a part with a new mask would not have been checked. It uses the registry-wide list now."""
        with open(os.path.join(REPO, "worker", "serverless.py"), encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("required_for_registry(registry)", src)
        self.assertNotIn("required_for(masks", src)


if __name__ == "__main__":
    unittest.main()
