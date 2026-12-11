"""Duo face-slot selection mode "position" and the slot distance rule (2026-12-10). Local, CPU only, fakes only: these tests prove the worker's own logic (slot rules, registry parsing, the two commands,
the path template -> worker -> runner and the Pod plan). They do NOT prove that position selection looks better on a real render: that needs one paid GPU run judged by eye. The CPU measurement that
motivated it is scripts/duo_face_tune.py (docs/DUO_TEMPLATES.md section 7)."""
import dataclasses
import os
import unittest

from worker.config import FACE_ORDERS, FaceSlot
from worker.fakes import FakeRunner
from worker.runner import RunSpec, build_duo_commands, build_facefusion_command
from worker.templates import TemplateRegistry
from worker.tests.helpers import SMALL, make_jpeg
from worker.tests.test_duo import SLOTS, duo_env, tpl_json
from worker.tests.test_remote_pod import Base as RemotePodBase

POS = (FaceSlot(mode="position", order="left-right"), FaceSlot(mode="position", order="right-left"))


def load(doc):
    return TemplateRegistry.from_document(doc, "/nonexistent", SMALL)


def spec(slots, mask="box"):
    return RunSpec("j", "/w/source.jpg", "/t/duo.mp4", "/w/render.mp4", mask, 100, "/w/ff_temp", "/w/source2.jpg", slots)


class TestSlotRules(unittest.TestCase):
    def test_the_default_mode_is_reference_and_nothing_else_about_the_slot_changed(self):
        s = FaceSlot()
        self.assertEqual((s.mode, s.order, s.position, s.reference_frame, s.distance), ("reference", "left-right", 0, 0, 0.3))
        self.assertEqual(FaceSlot(position=1), FaceSlot(position=1, mode="reference"))

    def test_a_position_slot_needs_only_an_order(self):
        for o in FACE_ORDERS:
            self.assertEqual(FaceSlot(mode="position", order=o).mode, "position")

    def test_a_position_slot_refuses_settings_it_would_silently_ignore(self):
        for bad in (dict(position=1), dict(reference_frame=5), dict(distance=0.5), dict(distance=0.25)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                FaceSlot(mode="position", **bad)

    def test_unknown_modes_are_refused(self):
        for bad in ("one", "Position", "", None, True, 1, ["position"]):
            with self.subTest(bad=bad), self.assertRaises((ValueError, TypeError)):
                FaceSlot(mode=bad)


class TestRegistry(unittest.TestCase):
    def test_slots_with_a_mode_are_read_and_the_default_slots_stay_reference(self):
        t = load(tpl_json(face_slots=[{"mode": "position", "order": "left-right"}, {"mode": "position", "order": "right-left"}])).get("duo_a")
        self.assertEqual(t.face_slots, POS)
        d = load(tpl_json()).get("duo_a")
        self.assertEqual([s.mode for s in d.face_slots], ["reference", "reference"])

    def test_modes_may_be_mixed(self):
        t = load(tpl_json(face_slots=[{"mode": "position", "order": "left-right"}, {"position": 1, "reference_frame": 40, "distance": 0.35}])).get("duo_a")
        self.assertEqual([s.mode for s in t.face_slots], ["position", "reference"])

    def test_bad_slot_entries_are_refused_at_load(self):
        for bad in ([{"mode": "nearest"}, {"position": 1}],
                    [{"mode": "position", "order": "left-right"}, {"mode": "position", "order": "left-right"}],        # the same slot twice: both photos would go on the same face
                    [{"mode": "position", "position": 1}, {"mode": "position", "order": "right-left"}],
                    [{"mod": "position"}, {"position": 1}]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                load(tpl_json(face_slots=bad))


class TestCommands(unittest.TestCase):
    def test_a_position_pass_is_the_one_person_command_and_nothing_else_changes(self):
        for mask in ("box", "occlusion"):
            c1, c2 = build_duo_commands(spec(POS, mask), "python", "/w/ff_temp/pass1.mp4")
            one = build_facefusion_command(RunSpec("j", "/w/source.jpg", "/t/duo.mp4", "/w/ff_temp/pass1.mp4", mask, 100, os.path.join("/w/ff_temp", "pass1")))
            two = build_facefusion_command(RunSpec("j", "/w/source2.jpg", "/w/ff_temp/pass1.mp4", "/w/render.mp4", mask, 100, os.path.join("/w/ff_temp", "pass2")))
            # the one-person command already says "--face-selector-mode one --face-selector-order large-small"; a position slot only swaps the order
            for got, base, order in ((c1, one, "left-right"), (c2, two, "right-left")):
                i = base.index("--face-selector-order")
                self.assertEqual(got, base[:i + 1] + [order] + base[i + 2:])

    def test_a_position_pass_has_no_reference_flags_and_the_right_order(self):
        c1, c2 = build_duo_commands(spec(POS), "python")
        for c, order in ((c1, "left-right"), (c2, "right-left")):
            self.assertEqual(c[c.index("--face-selector-mode") + 1], "one")
            self.assertEqual(c[c.index("--face-selector-order") + 1], order)
            for f in ("--reference-face-position", "--reference-frame-number", "--reference-face-distance"):
                self.assertNotIn(f, c)
            self.assertEqual(c[c.index("--face-swapper-pixel-boost") + 1], "512x512")

    def test_mixed_modes_build_one_pass_of_each_kind(self):
        c1, c2 = build_duo_commands(spec((POS[0], FaceSlot(position=1, reference_frame=40, distance=0.35))), "python")
        self.assertEqual(c1[c1.index("--face-selector-mode") + 1], "one")
        self.assertEqual(c2[c2.index("--face-selector-mode") + 1], "reference")
        self.assertEqual(c2[c2.index("--reference-frame-number") + 1], "40")
        self.assertEqual(c2[c2.index("--reference-face-distance") + 1], "0.35")

    def test_the_default_duo_command_is_still_reference_tracking(self):
        for c in build_duo_commands(spec(SLOTS), "python"):
            self.assertEqual(c[c.index("--face-selector-mode") + 1], "reference")
            self.assertEqual(c[c.index("--reference-face-distance") + 1], "0.3")


class TestPath(unittest.TestCase):
    def test_the_worker_hands_the_slots_with_their_mode_to_the_runner(self):
        runner = FakeRunner("ok")
        e = duo_env(runner=runner)
        self.addCleanup(e.close)
        e.registry._t["t_duo"] = dataclasses.replace(e.registry._t["t_duo"], face_slots=POS)
        jid = e.service.submit("u1", "t_duo", make_jpeg(800, 1000, seed=1), True, make_jpeg(800, 1000, seed=2), True).job_id
        self.assertEqual(e.worker.process_job(jid).state, "completed")
        self.assertEqual(runner.calls[0].slots, POS)


class TestRemotePodPlan(RemotePodBase):
    def test_the_pod_plan_uses_the_same_position_commands(self):
        sp = dataclasses.replace(self.spec(b"PHOTO-ONE", b"PHOTO-TWO"), slots=POS)
        passes = self.runner.plan(sp, self.session, "tpl_x.mp4", ["source.jpg", "source2.jpg"], 1.0, 100)["passes"]
        for p, order in zip(passes, ("left-right", "right-left")):
            a = p["argv"]
            self.assertEqual((a[a.index("--face-selector-mode") + 1], a[a.index("--face-selector-order") + 1]), ("one", order))
            self.assertNotIn("--reference-face-distance", a)


class TestSlotDistanceRule(unittest.TestCase):
    """FaceFusion 3.9.2 declares --reference-face-distance with choices = multiples of 0.05 (facefusion/choices.py): any other value is refused by its argument parser and the render fails."""

    def test_multiples_of_005_are_accepted(self):
        for d in (0, 0.05, 0.1, 0.25, 0.3, 0.35, 0.65, 0.95, 1, 1.0):
            self.assertEqual(FaceSlot(distance=d).distance, d)

    def test_other_values_are_refused(self):
        for d in (0.01, 0.12, 0.33, 0.275, 0.999, -0.05, 1.05):
            with self.subTest(d=d), self.assertRaises(ValueError):
                FaceSlot(distance=d)

    def test_a_bad_registry_value_is_refused_at_load(self):
        with self.assertRaises(ValueError):
            load(tpl_json(face_slots=[{"distance": 0.33}, {"position": 1}]))
        self.assertEqual(load(tpl_json(face_slots=[{"distance": 0.35}, {"position": 1}])).get("duo_a").face_slots[0].distance, 0.35)


if __name__ == "__main__":
    unittest.main()
