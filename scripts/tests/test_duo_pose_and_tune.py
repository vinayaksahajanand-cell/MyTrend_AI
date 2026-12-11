"""Duo side-face tooling (2026-12-10): the probe's advisory "duo_pose" check and the pure logic of scripts/duo_face_tune.py. Synthetic faces only: no video, no model, no photo, no GPU.
Run from the repo root:  python -m unittest scripts.tests.test_duo_pose_and_tune"""
import os
import sys
import unittest
from unittest import mock

try:
    import numpy as np
except ImportError:                                                  # the tuner needs numpy; the probe part would still run, but keep the module simple
    raise unittest.SkipTest("numpy is not installed")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))                          # scripts/
sys.path.insert(0, os.path.join(HERE, "..", ".."))                    # repo root (worker.config)
import catalogue_probe as P  # noqa: E402
import duo_face_tune as T  # noqa: E402
from worker.config import FaceSlot  # noqa: E402

FRONT = [[40, 40], [60, 40], [50, 50], [43, 60], [57, 60]]            # left eye, right eye, nose, left mouth, right mouth: nose centred between the eyes
TURNED = [[44, 40], [56, 40], [64, 50], [48, 60], [58, 60]]           # eyes close together, nose far to the side: a profile-like head


def f2(lm, x=0.0, score=0.9):
    return {"box": [x, 0.0, x + 100.0, 100.0], "score": score, "lm5": lm}


class TestPoseHelpers(unittest.TestCase):
    def test_yaw_proxy(self):
        self.assertAlmostEqual(P.face_yaw(FRONT), 0.0)
        self.assertGreater(P.face_yaw(TURNED), P.FRONTAL_YAW)
        self.assertGreaterEqual(P.face_yaw([[5, 5], [5, 5], [9, 5], [0, 0], [0, 0]]), 0)         # zero eye distance never divides by zero

    def test_box_overlap_is_relative_to_the_smaller_box(self):
        self.assertEqual(P.box_overlap([0, 0, 10, 10], [20, 0, 30, 10]), 0.0)
        self.assertEqual(P.box_overlap([0, 0, 10, 10], [0, 0, 10, 10]), 1.0)
        self.assertEqual(P.box_overlap([0, 0, 10, 10], [0, 0, 40, 40]), 1.0)                      # small face fully inside a big box
        self.assertAlmostEqual(P.box_overlap([0, 0, 10, 10], [5, 0, 15, 10]), 0.5)


class TestAdvisoryCheck(unittest.TestCase):
    def frames(self, turned_frames, total=12):
        return [[f2(TURNED if i < turned_frames else FRONT, 0), f2(TURNED if i < turned_frames else FRONT, 200)] for i in range(total)]

    def test_front_facing_duo_passes(self):
        (c,) = P.evaluate_duo_pose(self.frames(0))
        self.assertEqual((c["name"], c["status"]), ("duo_pose", "pass"))

    def test_mostly_turned_duo_warns_and_points_to_the_tool(self):
        (c,) = P.evaluate_duo_pose(self.frames(12))
        self.assertEqual(c["status"], "warn")
        self.assertIn("duo_face_tune.py", c["detail"])
        self.assertIn("100%", c["detail"])

    def test_the_boundary_is_half_of_the_faces(self):
        self.assertEqual(P.evaluate_duo_pose(self.frames(5))[0]["status"], "pass")       # 5 of 12 frames turned
        self.assertEqual(P.evaluate_duo_pose(self.frames(6))[0]["status"], "warn")       # 6 of 12

    def test_only_two_face_frames_count_and_no_landmarks_means_no_check(self):
        mixed = [[f2(TURNED, 0)]] * 8 + self.frames(0, 4)                                 # eight one-face frames are ignored
        self.assertEqual(P.evaluate_duo_pose(mixed)[0]["status"], "pass")
        self.assertEqual(P.evaluate_duo_pose([[f2(None, 0), f2(None, 200)]] * 12), [])
        self.assertEqual(P.evaluate_duo_pose([]), [])

    def test_face_report_keeps_the_faces_verdict_and_only_adds_the_advisory_for_two_people(self):
        turned = [[f2(TURNED, 0), f2(TURNED, 200)] for _ in range(12)]
        with mock.patch.object(P, "refuse_reason", return_value=None), mock.patch.object(P, "sample_faces", return_value=turned):
            two = P.face_report("clip.mp4", 2, None, 720, 12, detector=object())
            one = P.face_report("clip.mp4", 1, None, 720, 12, detector=object())
        self.assertEqual(two["faces"], "pass")                                             # a warning never turns a pass into a fail
        self.assertEqual([c["status"] for c in two["checks"] if c["name"] == "duo_pose"], ["warn"])
        self.assertEqual(one["faces"], "fail")                                             # one face expected, two found: the old rule is untouched
        self.assertFalse([c for c in one["checks"] if c["name"] == "duo_pose"])

    def test_sample_boxes_still_returns_plain_boxes(self):
        class Det:
            def detect(self, img):
                return [{"box": [1, 2, 3, 4], "score": 0.9, "lm5": np.array(FRONT, float)}]

        class Im:
            @staticmethod
            def read_frames(path, idxs):
                return [object()] * len(idxs)
        with mock.patch.object(P, "decode_integrity", return_value={"frames": 30}):
            self.assertEqual(P.sample_boxes("c.mp4", 3, (Det(), Im)), [[[1.0, 2.0, 3.0, 4.0]]] * 3)


# ---------------------------------------------------------------------------------------------- the tuner
def unit(*v):
    a = np.array(v, float)
    return a / np.linalg.norm(a)


def person_emb(who, drift):
    """Two persons far apart in embedding space; `drift` rotates person `who` away from its own start (a face turning away)."""
    base = {0: np.array([1.0, 0, 0, 0]), 1: np.array([0, 1.0, 0, 0])}[who]
    return unit(*(base + drift * np.array([0, 0, 1.0, 0] if who == 0 else [0, 0, 0, 1.0])))


def frame(idx, drift0=0.0, drift1=0.0, only=None, x0=0.0, x1=300.0, s0=0.9, s1=0.9):
    faces = []
    if only != 1:
        faces.append({"box": [x0, 0, x0 + 100, 100], "score": s0, "lm5": np.array(FRONT, float), "emb": person_emb(0, drift0)})
    if only != 0:
        faces.append({"box": [x1, 0, x1 + 100, 100], "score": s1, "lm5": np.array(FRONT, float), "emb": person_emb(1, drift1)})
    return {"idx": idx, "faces": faces}


class TestDistanceScale(unittest.TestCase):
    def test_it_is_facefusions_halved_cosine_distance(self):
        a, b = unit(1, 0), unit(0, 1)
        self.assertAlmostEqual(T.dist(a, a), 0.0)
        self.assertAlmostEqual(T.dist(a, b), 0.5)                  # orthogonal embeddings: (1 - 0) / 2
        self.assertAlmostEqual(T.dist(a, -a), 1.0)


class TestTracking(unittest.TestCase):
    def test_persons_are_left_and_right_of_the_reference_frame_and_followed_both_ways(self):
        frames = [frame(i * 3, drift0=0.1 * i) for i in range(6)]
        for r in (0, 3, 5):
            a = T.track(frames, r)
            for fi, fr in enumerate(frames):
                left = [j for j, f in enumerate(fr["faces"]) if f["box"][0] == 0.0][0]
                right = [j for j, f in enumerate(fr["faces"]) if f["box"][0] == 300.0][0]
                self.assertEqual(a[fi], (left, right), (r, fi))

    def test_two_persons_who_swap_sides_keep_their_identity_through_the_embedding(self):
        frames = [frame(i * 3, x0=50 * i, x1=300 - 50 * i) for i in range(7)]       # they walk through each other: at i = 3 both boxes coincide, then person 0 is on the right
        a = T.track(frames, 0)
        # person 0 (left at the reference) is the face with embedding 0, wherever it stands later
        for fi, fr in enumerate(frames):
            self.assertTrue(np.allclose(fr["faces"][a[fi][0]]["emb"], person_emb(0, 0.0)))

    def test_a_missing_face_leaves_that_person_unassigned(self):
        frames = [frame(0), frame(3, only=0), frame(6)]
        a = T.track(frames, 0)
        self.assertIsNone(a[1][1])
        self.assertIsNotNone(a[1][0])


class TestSelectionStats(unittest.TestCase):
    def setUp(self):
        # person 0 turns away over time (its embedding drifts); person 1 stays put
        self.frames = [frame(i * 3, drift0=0.3 * i) for i in range(10)]
        self.a = T.track(self.frames, 0)

    def test_a_tight_distance_loses_the_turning_face_and_a_looser_one_keeps_it(self):
        kept_tight, leak_tight = T.slot_stats(self.frames, self.a, 0, 0, 0.15, 0.5)
        kept_loose, leak_loose = T.slot_stats(self.frames, self.a, 0, 0, 0.35, 0.5)
        self.assertLess(kept_tight, 0.6)
        self.assertEqual(kept_loose, 1.0)
        self.assertEqual((leak_tight, leak_loose), (0.0, 0.0))

    def test_too_loose_a_distance_swaps_the_other_person_too(self):
        kept, leak = T.slot_stats(self.frames, self.a, 0, 0, 0.55, 0.5)        # orthogonal persons sit at 0.5
        self.assertEqual((kept, leak), (1.0, 1.0))

    def test_a_face_below_the_detector_score_is_not_selected(self):
        frames = [frame(0), frame(3, s0=0.4), frame(6)]
        a = T.track(frames, 0)
        self.assertAlmostEqual(T.slot_stats(frames, a, 0, 0, 0.3, 0.5)[0], 2 / 3)
        self.assertEqual(T.slot_stats(frames, a, 0, 0, 0.3, 0.3)[0], 1.0)

    def test_position_selection_ignores_the_turn_but_picks_the_wrong_person_when_one_face_is_missing(self):
        frames = [frame(i * 3, drift0=0.5 * i) for i in range(6)] + [frame(18, only=1)]
        a = T.track(frames, 0)
        kept0, leak0 = T.positional_stats(frames, a, 0, 0.5)     # leftmost face, whatever its embedding
        kept1, leak1 = T.positional_stats(frames, a, 1, 0.5)     # rightmost face
        self.assertAlmostEqual(kept0, 6 / 7)
        self.assertAlmostEqual(leak0, 1 / 7)                      # in the frame with only the right person, "leftmost" is the right person
        self.assertEqual((kept1, leak1), (1.0, 0.0))

    def test_choose_finds_the_loosest_safe_distance_on_the_facefusion_grid(self):
        frames = [frame(i * 3, drift0=0.3 * i) for i in range(10)]
        best = T.choose(frames)
        self.assertEqual(best["kept"], [1.0, 1.0])
        self.assertEqual(best["leak"], [0.0, 0.0])
        self.assertIn(best["distance"], T.GRID)
        self.assertLess(best["distance"], 0.5)

    def test_every_grid_value_is_a_multiple_of_005(self):
        for d in T.GRID:
            self.assertAlmostEqual(d * 20, round(d * 20))


class TestReport(unittest.TestCase):
    def test_the_suggested_face_slots_are_accepted_by_the_worker_registry_rules(self):
        rep = T.analyse([frame(i * 3, drift0=0.3 * i) for i in range(10)])
        self.assertIn("face_slots", rep)
        slots = [FaceSlot(**s) for s in rep["face_slots"]]                      # raises if the tool ever suggests a value FaceFusion or the worker would refuse
        self.assertEqual([s.position for s in slots], [0, 1])
        self.assertNotEqual(slots[0], slots[1])

    def test_no_two_face_frame_gives_an_error_not_a_guess(self):
        rep = T.analyse([frame(0, only=0), frame(3, only=1)])
        self.assertIn("error", rep)
        self.assertNotIn("face_slots", rep)

    def test_frame_zero_without_two_faces_is_reported_as_unusable_for_the_defaults(self):
        rep = T.analyse([frame(0, only=0)] + [frame(i * 3) for i in range(1, 6)])
        self.assertIn("error", rep["A_defaults"])
        self.assertIn("face_slots", rep)


class TestRecommendation(unittest.TestCase):
    def parses(self, slots):
        return [FaceSlot(**x) for x in slots]                 # raises if the worker would refuse what the tool suggests

    def test_a_template_the_defaults_already_handle_keeps_them(self):
        rep = T.analyse([frame(i * 3, drift0=0.02 * i) for i in range(10)])
        self.assertEqual(rep["recommended"]["mode"], "defaults")
        self.assertIsNone(rep["recommended"]["face_slots"])

    def test_a_turning_face_the_defaults_lose_gets_a_slot_recommendation_the_worker_accepts(self):
        rep = T.analyse([frame(i * 3, drift0=0.3 * i) for i in range(10)])
        r = rep["recommended"]
        self.assertNotEqual(r["mode"], "defaults")
        self.assertLess(r["objective"]["defaults"], max(r["objective"]["reference"], r["objective"]["position"]) - T.TOLERANCE)
        self.assertEqual(len(self.parses(r["face_slots"])), 2)

    def test_when_the_embeddings_cannot_tell_the_two_people_apart_position_wins(self):
        frames = []
        for i in range(10):
            fr = frame(i * 3)
            fr["faces"][1]["emb"] = fr["faces"][0]["emb"]       # both people look alike to the recogniser: reference selection swaps both faces in every pass
            frames.append(fr)
        r = T.analyse(frames)["recommended"]
        self.assertEqual(r["mode"], "position")
        slots = self.parses(r["face_slots"])
        self.assertEqual([(s.mode, s.order) for s in slots], [("position", "left-right"), ("position", "right-left")])

    def test_the_position_slots_are_a_valid_distinct_pair(self):
        a, b = self.parses(T.POSITION_SLOTS)
        self.assertNotEqual(a, b)


class TestPrivacyGuard(unittest.TestCase):
    def test_the_tuner_refuses_personal_photos_and_non_videos_before_loading_any_model(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            sel = os.path.join(d, "selfies", "consent")
            os.makedirs(sel)
            bad = [os.path.join(sel, "clip.mp4"), os.path.join(d, "photo.jpg"), os.path.join(d, "rohit_clip.mp4")]
            for p in bad:
                open(p, "wb").write(b"x")
            for p in bad:
                with self.subTest(p=os.path.basename(p)), mock.patch.object(T.im, "Models", side_effect=AssertionError("model loaded")) as m:
                    with mock.patch("builtins.print"):
                        self.assertEqual(T.main(["x=" + p]), 2)


if __name__ == "__main__":
    unittest.main()
