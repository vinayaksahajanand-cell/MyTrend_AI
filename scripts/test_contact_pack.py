"""Tests of the PURE parts of scripts/contact_pack.py (tracking, contact timeline, mattes, keyframe corrections). They need numpy + cv2 but NOT FaceFusion's models, so run them inside the
worker image (the host python of the project has no cv2):

  docker run --rm -v "<repo>/scripts:/repo:ro" --entrypoint /opt/ffenv/bin/python mytrend-worker:<tag> /repo/test_contact_pack.py
"""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import contact_pack as cp  # noqa: E402

H, W = 400, 640
FW = 150.0                                                       # face width of the fake faces


def unit(i, n=8):
    v = np.zeros(n)
    v[i] = 1.0
    return v.tolist()


def fake_lm(cx, cy, w=FW):
    """68 plausible landmarks of a face centred at (cx, cy): jaw 0-16, brows 17-26, nose 27-35, eyes 36-47, outer mouth 48-59 (48 = left corner, 54 = right), inner mouth 60-67."""
    rx = w / 2
    pts = []
    for k in range(17):
        a = np.pi * k / 16
        pts.append((cx - rx * np.cos(a), cy + 0.1 * w + 0.48 * w * np.sin(a)))
    for k in range(10):
        pts.append((cx - 0.8 * rx + 1.6 * rx * k / 9, cy - 0.35 * w))
    for k in range(9):
        pts.append((cx, cy - 0.2 * w + 0.35 * w * k / 8))
    for k in range(12):
        pts.append((cx + (-1 if k < 6 else 1) * 0.25 * w + 0.05 * w * (k % 6), cy - 0.2 * w))
    my = cy + 0.3 * w
    for k in range(12):
        a = np.pi + 2 * np.pi * k / 12
        pts.append((cx + 0.2 * w * np.cos(a), my + 0.06 * w * np.sin(a)))
    for k in range(8):
        a = np.pi + 2 * np.pi * k / 8
        pts.append((cx + 0.12 * w * np.cos(a), my + 0.03 * w * np.sin(a)))
    return np.array(pts, float)


def det(cx, cy, emb, w=FW):
    lm = fake_lm(cx, cy, w)
    return {"bbox": [cx - w / 2, cy - 0.45 * w, cx + w / 2, cy + 0.85 * w], "lm68": lm.tolist(), "emb": emb, "score": 0.9}


def entry(cx, cy, w=FW, state="seen"):
    d = det(cx, cy, unit(0), w)
    return {"bbox": d["bbox"], "lm68": d["lm68"], "state": state}


class TestTracking(unittest.TestCase):
    def test_when_two_faces_are_almost_in_one_place_the_embedding_decides(self):
        ta = cp.Track("A", det(290, 200, unit(0))["bbox"], fake_lm(290, 200), unit(0))
        tb = cp.Track("B", det(310, 200, unit(1))["bbox"], fake_lm(310, 200), unit(1))
        dets = [det(292, 200, unit(1)), det(308, 200, unit(0))]          # by position A would take the first, by identity it is the second
        self.assertEqual(cp.assign([ta, tb], dets), {"A": 1, "B": 0})

    def test_a_clearly_closer_face_wins_over_the_embedding(self):
        ta = cp.Track("A", det(200, 200, unit(0))["bbox"], fake_lm(200, 200), unit(0))
        tb = cp.Track("B", det(420, 200, unit(1))["bbox"], fake_lm(420, 200), unit(1))
        self.assertEqual(cp.assign([ta, tb], [det(205, 200, unit(0)), det(415, 200, unit(1))]), {"A": 0, "B": 1})

    def test_a_track_without_a_fitting_detection_is_left_out(self):
        a, b = det(200, 200, unit(0)), det(420, 200, unit(1))
        ta, tb = cp.Track("A", a["bbox"], a["lm68"], a["emb"]), cp.Track("B", b["bbox"], b["lm68"], b["emb"])
        self.assertEqual(cp.assign([ta, tb], [det(205, 200, unit(0))]), {"A": 0})
        self.assertEqual(cp.assign([ta, tb], []), {})

    def test_a_false_face_is_ignored(self):
        a, b = det(200, 200, unit(0)), det(420, 200, unit(1))
        ta, tb = cp.Track("A", a["bbox"], a["lm68"], a["emb"]), cp.Track("B", b["bbox"], b["lm68"], b["emb"])
        far = det(40, 40, unit(5), w=30)
        self.assertEqual(cp.assign([ta, tb], [det(205, 200, unit(0)), det(415, 200, unit(1)), far]), {"A": 0, "B": 1})

    def test_the_identity_survives_a_hidden_face(self):
        # frames 0-5 apart; 6-9 only A is detected (B hidden); 10-14 the faces have swapped sides: the embeddings must still say who is who
        dets = []
        for f in range(15):
            if f < 6:
                dets.append([det(200, 200, unit(0)), det(420, 200, unit(1))])
            elif f < 10:
                dets.append([det(200 + 60 * (f - 5), 200, unit(0))])                 # A walks across, B is hidden
            else:
                dets.append([det(440, 200, unit(0)), det(300, 200, unit(1))])
        out = cp.track_range(dets, 0, "left-right", False, 30, 0, 15)
        self.assertEqual({out["B"][f]["state"] for f in range(6, 10)}, {"coast"})
        self.assertEqual({out["A"][f]["state"] for f in range(15)}, {"seen"})
        cxa = lambda f: (out["A"][f]["bbox"][0] + out["A"][f]["bbox"][2]) / 2
        cxb = lambda f: (out["B"][f]["bbox"][0] + out["B"][f]["bbox"][2]) / 2
        self.assertAlmostEqual(cxa(12), 440, delta=3)                    # A is still the person with the embedding of A, now on the right
        self.assertAlmostEqual(cxb(12), 300, delta=3)

    def test_swap_ab_makes_the_right_face_person_a(self):
        dets = [[det(200, 200, unit(0)), det(420, 200, unit(1))]] * 3
        out = cp.track_range(dets, 0, "left-right", True, 30, 0, 3)
        self.assertAlmostEqual((out["A"][0]["bbox"][0] + out["A"][0]["bbox"][2]) / 2, 420, delta=1)

    def test_the_anchor_needs_two_faces(self):
        with self.assertRaises(SystemExit):
            cp.track_range([[det(200, 200, unit(0))]], 0, "left-right", False, 30, 0, 1)

    def test_a_long_hidden_face_is_marked_lost_after_max_coast(self):
        dets = [[det(200, 200, unit(0)), det(420, 200, unit(1))]] + [[det(200, 200, unit(0))]] * 6
        out = cp.track_range(dets, 0, "left-right", False, 3, 0, 7)
        self.assertEqual([out["B"][f]["state"] for f in range(1, 7)], ["coast", "coast", "coast", "lost", "lost", "lost"])


class TestTimeline(unittest.TestCase):
    def test_contact_has_hysteresis(self):
        gaps = [1.0, 0.7, 0.55, 0.65, 0.7, 0.8, 0.9, 0.4]            # on below 0.6, off only above 0.6 * 1.25 = 0.75
        flags = cp.contact_flags({i: {"gap": g} for i, g in enumerate(gaps)}, 0, len(gaps), 0.6)
        self.assertEqual([flags[i] for i in range(len(gaps))], [False, False, True, True, True, False, False, True])

    def test_a_frame_without_metrics_is_not_contact(self):
        self.assertEqual(cp.contact_flags({}, 0, 2, 0.6), {0: False, 1: False})

    def test_the_front_person_changes_only_when_the_other_is_clearly_larger(self):
        def bb(w):
            return {"bbox": [0, 0, w, w]}
        wa, wb = {}, {}
        for f in range(24):
            wa[f] = 104
            wb[f] = 100 if f < 8 else (108 if f < 16 else 130)       # areas: B is 7.8 % larger than A from frame 8 (inside the 10 % margin), 56 % larger from frame 16
        tracks = {"A": {f: bb(wa[f]) for f in range(24)}, "B": {f: bb(wb[f]) for f in range(24)}}
        front = cp.front_person(tracks, 0, 24)
        self.assertEqual((front[2], front[12]), ("A", "A"))
        self.assertEqual(front[21], "B")

    def test_a_single_odd_frame_does_not_flip_the_front_person(self):
        tracks = {"A": {f: {"bbox": [0, 0, 100, 100]} for f in range(15)}, "B": {f: {"bbox": [0, 0, 160, 160]} for f in range(15)}}
        tracks["A"][7] = {"bbox": [0, 0, 400, 400]}                      # a glitch
        self.assertEqual(set(cp.front_person(tracks, 0, 15).values()), {"B"})


OPT = {"protect_lips": True, "protect_boundary": True, "keep_foreground": False, "lip_margin": 0.6, "boundary_margin": 0.04, "face_scale": 1.3, "feather": 0.012}


def mattes(front="B", in_contact=True, opt=None, keep=None, ax=250, bx=330):
    tr = {"A": {0: entry(ax, 200)}, "B": {0: entry(bx, 200)}}
    frame = np.zeros((H, W, 3), np.uint8)
    m, layers = cp.build_frame_mattes(frame, tr, 0, in_contact, front, opt or OPT, None, keep)
    return m, layers


class TestMattes(unittest.TestCase):
    def test_the_lips_and_the_contact_area_are_protected_for_both_people(self):
        m, layers = mattes()
        my = 200 + 0.3 * FW
        for p, x in (("A", 250), ("B", 330)):
            self.assertLess(m[p][int(my), x], 0.05, p)                   # a person's own lips: original pixel stays
        self.assertGreater(layers["protect"].sum(), 0)

    def test_no_protection_when_the_faces_are_not_in_contact(self):
        m, layers = mattes(in_contact=False, ax=150, bx=480)
        self.assertEqual(float(layers["protect"].sum()), 0.0)
        my = int(200 + 0.3 * FW)
        self.assertGreater(m["A"][my, 150], 0.9)                         # lips of A are swapped normally
        self.assertGreater(m["B"][my, 480], 0.9)

    def test_nothing_outside_the_face_areas_is_swapped(self):
        m, _ = mattes()
        for p in "AB":
            self.assertEqual(float(m[p][5:60, 5:60].max()), 0.0)

    def test_the_two_mattes_are_independent_and_may_both_cover_a_pixel_when_apart_in_depth(self):
        m, _ = mattes(in_contact=False, ax=250, bx=330)                 # overlapping faces but NOT in contact: each person keeps their own area
        x, y = 290, int(200 - 0.2 * FW)
        self.assertGreater(m["A"][y, x], 0.9)
        self.assertGreater(m["B"][y, x], 0.9)

    def test_the_face_in_front_is_not_covered_by_the_swap_of_the_face_behind(self):
        x, y = 335, int(200 - 0.2 * FW)                                  # inside B's face, in A's reach, away from the lips and the shared area
        behind, _ = mattes(front="B")
        self.assertLess(behind["A"][y, x], 0.05)                         # B is in front: A's swap must not paint over B
        front, _ = mattes(front="A")
        self.assertGreater(front["A"][y, x], 0.5)                        # A in front: it may

    def test_a_marked_shape_keeps_the_original_pixel_for_the_chosen_person_only(self):
        x, y = 190, int(200 + 0.05 * FW)                                 # A's far cheek: swapped without the mark
        free, _ = mattes()
        self.assertGreater(free["A"][y, x], 0.8)
        mask = np.zeros((H, W), np.float32)
        mask[y - 20:y + 20, x - 20:x + 20] = 1.0
        marked, _ = mattes(keep={"A": mask, "B": None})
        self.assertLess(marked["A"][y, x], 0.05)
        both, _ = mattes(keep={"A": None, "B": mask})
        self.assertGreater(both["A"][y, x], 0.8)                         # a mark for B does not touch A

    def test_options_can_switch_each_protection_off(self):
        on, l_on = mattes()
        off, l_off = mattes(opt={**OPT, "protect_lips": False, "protect_boundary": False})
        self.assertEqual(float(l_off["protect"].sum()), 0.0)
        self.assertGreater(l_on["protect"].sum(), 0)


class TestKeyframes(unittest.TestCase):
    @staticmethod
    def moving_square(n=21, dx=3.0, dy=1.0):
        """A textured patch drifting over a textured background: {frame: gray image}, and the exact position of the patch's top-left corner per frame."""
        rng = np.random.default_rng(7)
        bg = cv2_blur(rng.integers(0, 255, (H, W)).astype(np.uint8))
        patch = cv2_blur(rng.integers(0, 255, (80, 80)).astype(np.uint8))
        frames, pos = {}, {}
        for f in range(n):
            img = bg.copy()
            x, y = int(round(100 + dx * f)), int(round(120 + dy * f))
            img[y:y + 80, x:x + 80] = patch
            frames[f], pos[f] = img, (x, y)
        return frames, pos

    @staticmethod
    def square_at(x, y, s=80):
        return [[x, y], [x + s, y], [x + s, y + s], [x, y + s]]

    def test_between_two_marked_frames_the_shape_follows_the_object(self):
        gray, pos = self.moving_square()
        item = cp.parse_keep_items({"keep": [{"label": "hand", "keys": {"0": self.square_at(*pos[0]), "20": self.square_at(*pos[20])}}]})[0]
        poly = cp.propagate_item(gray, item)
        for f in (5, 10, 15):
            want = np.array(self.square_at(*pos[f]), float)
            self.assertLess(float(np.abs(poly[f] - want).max()), 2.0, "frame %d" % f)
        self.assertTrue(np.allclose(poly[0], self.square_at(*pos[0])))   # exact on a marked frame

    def test_after_the_last_mark_the_shape_goes_on_following(self):
        gray, pos = self.moving_square()
        item = cp.parse_keep_items({"keep": [{"keys": {"0": self.square_at(*pos[0])}, "span": [0, 21]}]})[0]
        poly = cp.propagate_item(gray, item)
        self.assertLess(float(np.abs(poly[20] - np.array(self.square_at(*pos[20]), float)).max()), 3.0)

    def test_before_the_first_mark_the_shape_is_followed_backward(self):
        gray, pos = self.moving_square()
        item = cp.parse_keep_items({"keep": [{"keys": {"20": self.square_at(*pos[20])}, "span": [0, 21]}]})[0]
        poly = cp.propagate_item(gray, item)
        self.assertLess(float(np.abs(poly[0] - np.array(self.square_at(*pos[0]), float)).max()), 3.0)

    def test_an_empty_key_ends_the_item(self):
        gray, pos = self.moving_square()
        item = cp.parse_keep_items({"keep": [{"keys": {"0": self.square_at(*pos[0]), "10": []}, "span": [0, 21]}]})[0]
        poly = cp.propagate_item(gray, item)
        self.assertIsNotNone(poly[5])
        self.assertIsNone(poly[10])
        self.assertIsNone(poly[15])

    def test_an_empty_key_before_a_mark_starts_the_item_there(self):
        gray, pos = self.moving_square()
        item = cp.parse_keep_items({"keep": [{"keys": {"0": [], "10": self.square_at(*pos[10])}, "span": [0, 21]}]})[0]
        poly = cp.propagate_item(gray, item)
        self.assertIsNone(poly[0])
        self.assertLess(float(np.abs(poly[5] - np.array(self.square_at(*pos[5]), float)).max()), 2.5)   # followed backward from the mark

    def test_the_keep_masks_go_to_the_chosen_person(self):
        item = cp.parse_keep_items({"keep": [{"applies_to": "A", "keys": {"3": self.square_at(10, 10)}}]})[0]
        masks = cp.keep_masks((H, W), [(item, {3: item["keys"][3]})], 3)
        self.assertIsNotNone(masks["A"])
        self.assertIsNone(masks["B"])
        self.assertEqual(float(masks["A"][50, 50]), 1.0)
        self.assertEqual(float(masks["A"][300, 300]), 0.0)
        self.assertEqual(cp.keep_masks((H, W), [(item, {3: item["keys"][3]})], 4), {"A": None, "B": None})

    def test_bad_keyframe_files_are_refused(self):
        sq = self.square_at(10, 10)
        for why, doc in {
            "not an object": [],
            "extra key": {"keep": [], "x": 1},
            "keys missing": {"keep": [{"label": "a"}]},
            "two points": {"keep": [{"keys": {"1": [[0, 0], [1, 1]]}}]},
            "other number of points": {"keep": [{"keys": {"1": sq, "2": sq + [[5, 5]]}}]},
            "bad applies_to": {"keep": [{"keys": {"1": sq}, "applies_to": "C"}]},
            "bad span": {"keep": [{"keys": {"1": sq}, "span": [5, 5]}]},
            "extra item key": {"keep": [{"keys": {"1": sq}, "colour": "red"}]},
        }.items():
            with self.subTest(why), self.assertRaises(ValueError):
                cp.parse_keep_items(doc)


def cv2_blur(img):
    import cv2
    return cv2.GaussianBlur(img, (0, 0), 1.2)


if __name__ == "__main__":
    unittest.main(verbosity=1)
