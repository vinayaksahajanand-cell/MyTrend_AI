"""Per-template FaceFusion tuning (mask blur, mask padding, detector score): registry parsing and the commands. Default = no flag, so every earlier command is byte for byte unchanged."""
import unittest

from worker.config import Enhancer, FaceSlot
from worker.runner import RunSpec, build_duo_commands, build_facefusion_command
from worker.templates import TemplateRegistry

SHA = "a" * 64


def entry(**over):
    e = {"id": "t_one", "file": "t.mp4", "sha256": SHA, "frames": 150, "fps": 30, "width": 1080, "height": 1920, "mask": "box", "active": True}
    e.update(over)
    return e


def load(**over):
    return TemplateRegistry.from_document({"templates": [entry(**over)]}, "/tmp").get("t_one")


def spec(**kw):
    return RunSpec("a" * 24, "/w/s.jpg", "/w/t.mp4", "/w/o.mp4", kw.pop("mask", "box"), 60, "/w/tmp", **kw)


class TestParsing(unittest.TestCase):
    def test_default_has_no_tuning(self):
        t = load()
        self.assertEqual((t.mask_blur, t.mask_padding, t.detector_score), (None, None, None))

    def test_values_are_parsed(self):
        t = load(mask_blur=0.5, mask_padding=[0, 10, 5, 10], detector_score=0.3, mask="occlusion")
        self.assertEqual((t.mask_blur, t.mask_padding, t.detector_score, t.mask), (0.5, (0, 10, 5, 10), 0.3, "occlusion"))

    def test_bad_values_refuse_the_registry(self):
        for bad in ({"mask_blur": 0.33}, {"mask_blur": 1.5}, {"mask_blur": -0.05}, {"mask_blur": True}, {"mask_blur": "0.3"},
                    {"mask_padding": [1, 2, 3]}, {"mask_padding": [0, 0, 0, 101]}, {"mask_padding": [0, 0, 0, -1]}, {"mask_padding": [0, 0, 0, 1.5]}, {"mask_padding": "0 0 0 0"},
                    {"detector_score": 0.05}, {"detector_score": 0.95}, {"detector_score": 0.33}, {"detector_score": True}):
            with self.assertRaises(ValueError, msg=str(bad)):
                load(**bad)


class TestCommands(unittest.TestCase):
    def test_default_command_has_none_of_the_flags(self):
        c = build_facefusion_command(spec())
        for f in ("--face-mask-blur", "--face-mask-padding", "--face-detector-score"):
            self.assertNotIn(f, c)

    def test_flags_are_added_and_nothing_else_changes(self):
        base = build_facefusion_command(spec())
        c = build_facefusion_command(spec(mask_blur=0.5, mask_padding=(0, 10, 5, 10), detector_score=0.3))
        self.assertEqual(c[c.index("--face-mask-blur") + 1], "0.5")
        i = c.index("--face-mask-padding"); self.assertEqual(c[i:i + 5], ["--face-mask-padding", "0", "10", "5", "10"])
        self.assertEqual(c[c.index("--face-detector-score") + 1], "0.3")
        rest = [x for x in c if x not in {"--face-mask-blur", "0.5", "--face-mask-padding", "0", "10", "5", "--face-detector-score", "0.3"}]
        self.assertEqual(rest, [x for x in base if x not in {"0", "10", "5"}])      # same command otherwise (digits removed on both sides only for the padding values)

    def test_the_occlusion_mask_keeps_its_model_flag_with_tuning(self):
        c = build_facefusion_command(spec(mask="occlusion", mask_blur=0.2))
        self.assertIn("xseg_1", c); self.assertEqual(c[c.index("--face-mask-blur") + 1], "0.2")

    def test_a_duo_carries_the_tuning_in_both_passes(self):
        s = spec(source_path_2="/w/s2.jpg", slots=(FaceSlot(position=0), FaceSlot(position=1)), enhancer=Enhancer(), mask_blur=0.4, mask_padding=(1, 2, 3, 4), detector_score=0.35)
        for c in build_duo_commands(s):
            self.assertEqual(c[c.index("--face-mask-blur") + 1], "0.4")
            self.assertEqual(c[c.index("--face-detector-score") + 1], "0.35")
            self.assertIn("face_enhancer", c)
            self.assertEqual(c[c.index("--face-selector-mode") + 1], "reference")


if __name__ == "__main__":
    unittest.main()
