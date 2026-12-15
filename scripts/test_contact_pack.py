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


def mattes(front="B", in_contact=True, opt=None, keep=None, ax=250, bx=330, gap=None):
    tr = {"A": {0: entry(ax, 200)}, "B": {0: entry(bx, 200)}}
    frame = np.zeros((H, W, 3), np.uint8)
    m, layers = cp.build_frame_mattes(frame, tr, 0, in_contact, front, opt or OPT, None, keep, gap=gap)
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


MZ = {"persons": ["A"], "strength": 0.75, "reach": 0.55, "up": 0.08, "down": 0.08, "gap_on": 0.6, "gap_full": 0.3, "feather": 0.07}


class TestMouthZone(unittest.TestCase):
    """The optional per-person mouth zone: softens ONE person's swap in a band around their mouth while the faces are in contact. Off unless asked for."""
    AX, BX = 150, 480                                                   # far apart, so the base mattes are plain (nothing protected, nothing hidden)
    MY = int(200 + 0.3 * FW)                                            # the mouth line of both fake faces

    def base(self):
        return mattes(in_contact=False, ax=self.AX, bx=self.BX, opt=OPT, gap=0.1)[0]

    def with_zone(self, gap=0.1, mz=None, persons=None):
        opt = {**OPT, "mouth_zone": {**(mz or MZ), **({"persons": persons} if persons else {})}}
        return mattes(in_contact=False, ax=self.AX, bx=self.BX, opt=opt, gap=gap)

    def test_it_is_off_unless_asked_for(self):
        for key in ({}, {"mouth_zone": None}):
            m, layers = mattes(in_contact=False, ax=self.AX, bx=self.BX, opt={**OPT, **key}, gap=0.05)
            for p in "AB":
                np.testing.assert_array_equal(m[p], self.base()[p])
            self.assertNotIn("mouth_zone_A", layers)

    def test_the_chosen_person_is_softened_around_the_mouth_and_the_other_is_not(self):
        base, (m, _) = self.base(), self.with_zone()
        x = self.AX - 40                                                 # A's cheek beside the mouth, inside the band
        self.assertGreater(base["A"][self.MY, x], 0.9)
        self.assertLess(m["A"][self.MY, x], 0.4)                         # 75% of the original shows: the swap keeps about a quarter
        self.assertGreater(m["A"][self.MY, x], 0.1)                      # but it is still there (the moustache is softened, not erased)
        np.testing.assert_array_equal(m["B"], base["B"])                 # B is untouched

    def test_nothing_changes_away_from_the_band(self):
        base, (m, _) = self.base(), self.with_zone()
        far_above = int(200 - 0.4 * FW)                                  # well above the nose (the band's soft edge has a faint tail, so not right at its edge)
        np.testing.assert_allclose(m["A"][:far_above], base["A"][:far_above], atol=1e-3)           # the upper face keeps the full swap
        self.assertTrue(np.all(m["A"] <= base["A"] + 1e-6))              # it can only lower a person's matte, never raise it
        self.assertEqual(float(m["A"][:, 300:].max()), float(base["A"][:, 300:].max()))

    def test_it_follows_the_contact_gap(self):
        far, (m_far, _) = self.base(), self.with_zone(gap=0.7)
        np.testing.assert_array_equal(m_far["A"], far["A"])              # apart (gap >= gap_on): no softening
        none, _ = mattes(in_contact=False, ax=self.AX, bx=self.BX, opt={**OPT, "mouth_zone": MZ}, gap=None)
        np.testing.assert_array_equal(none["A"], far["A"])              # no gap number: no softening
        x = self.AX - 40
        half = self.with_zone(gap=0.45)[0]["A"][self.MY, x]
        full = self.with_zone(gap=0.2)[0]["A"][self.MY, x]
        self.assertLess(full, half)                                      # closer -> more softening
        self.assertLess(half, far["A"][self.MY, x])

    def test_strength_zero_changes_nothing_and_one_shows_the_original(self):
        base = self.base()
        zero = self.with_zone(mz={**MZ, "strength": 0.0})[0]
        np.testing.assert_allclose(zero["A"], base["A"], atol=1e-6)
        one = self.with_zone(mz={**MZ, "strength": 1.0})[0]
        self.assertLess(one["A"][self.MY, self.AX - 40], 0.15)           # (not exactly 0: the band's edge is soft)

    def test_both_people_can_be_chosen(self):
        base, (m, _) = self.base(), self.with_zone(persons=["A", "B"])
        self.assertLess(m["A"][self.MY, self.AX - 40], 0.4)
        self.assertLess(m["B"][self.MY, self.BX - 40], 0.4)
        self.assertGreater(base["B"][self.MY, self.BX - 40], 0.9)

    def test_the_band_stays_inside_the_persons_own_face(self):
        _, layers = self.with_zone()
        zone = layers["mouth_zone_A"]
        self.assertGreater(float(zone.max()), 0.9)
        self.assertEqual(float(zone[:, 330:].max()), 0.0)                # nothing near B's face (x 405..555)
        self.assertLess(float(zone[:int(200 - 0.6 * FW)].max()), 1e-3)   # nothing up in the forehead

    def test_gain_function(self):
        self.assertEqual(cp.mouth_zone_gain(None, 0.6, 0.3), 0.0)
        self.assertEqual(cp.mouth_zone_gain(0.6, 0.6, 0.3), 0.0)
        self.assertEqual(cp.mouth_zone_gain(0.3, 0.6, 0.3), 1.0)
        self.assertEqual(cp.mouth_zone_gain(0.05, 0.6, 0.3), 1.0)
        g = [cp.mouth_zone_gain(x, 0.6, 0.3) for x in (0.55, 0.5, 0.45, 0.4, 0.35)]
        self.assertEqual(g, sorted(g))                                   # rises smoothly as the faces approach
        self.assertTrue(all(0.0 < v < 1.0 for v in g))


def profile_lm(cx, cy, hf=120.0, facing=1, tilt_deg=0.0, nose=0.45):
    """68 landmarks of a head turned to profile, centred on the mouth (cx, cy). Built in face-aligned coordinates (u = towards the nose tip, v = up the face, unit = face height hf),
    then placed in the image: facing +1 looks to the right, -1 to the left, tilt_deg turns the whole head in the image. The mouth is a few pixels wide (as in a real profile), the nose bridge
    is at v = +0.7 and the chin at v = -0.3, so |nose bridge - chin| = hf, and the nose tip sits `nose` face heights in front of the middle of the jaw line (the 'turn')."""
    t = np.radians(tilt_deg)
    upv = np.array([np.sin(t), -np.cos(t)])
    fwdv = facing * np.array([np.cos(t), np.sin(t)])
    uv = []
    for k in range(17):                                              # jaw: u spreads +-0.3 around 0 (mean 0), v = -0.3 at the chin (k = 8) and rising to both ends
        a = np.pi * k / 16
        uv.append((0.3 * np.cos(a), -0.3 + 0.45 * abs(np.cos(a))))
    for k in range(10):                                              # brows
        uv.append((-0.1 + 0.02 * k, 0.55))
    for k in range(9):                                               # nose 27 (bridge) .. 35: 30 is the tip
        uv.append((nose * k / 3.0, 0.7 - 0.15 * k) if k <= 3 else (nose * (1 - 0.1 * (k - 3)), 0.25 - 0.02 * (k - 3)))
    for k in range(12):                                              # eyes
        uv.append((0.05 + 0.03 * (k % 6), 0.45))
    for k in range(12):                                              # outer mouth, centred on (0, 0)
        a = np.pi + 2 * np.pi * k / 12
        uv.append((0.06 * np.cos(a), 0.03 * np.sin(a)))
    for k in range(8):                                               # inner mouth
        a = np.pi + 2 * np.pi * k / 8
        uv.append((0.03 * np.cos(a), 0.015 * np.sin(a)))
    c = np.array([cx, cy], float)
    pts = np.array([c + hf * (u * fwdv + v * upv) for u, v in uv], float)
    assert len(pts) == 68
    return pts


def aligned_uv(shape, lm, ys, xs):
    """(u, v) in face heights of image pixels (ys, xs) for landmarks lm (the same axes the zone uses), origin at the mouth centre."""
    up, fwd, hf, _ = cp.head_axes(lm)
    c = np.asarray(lm, np.float32)[cp.MOUTH].mean(0)
    dx, dy = xs - c[0], ys - c[1]
    return (dx * fwd[0] + dy * fwd[1]) / hf, (dx * up[0] + dy * up[1]) / hf


class TestAlignedMouthZone(unittest.TestCase):
    """The optional rotation-aware mouth zone (geometry "aligned"): a band in FACE-ALIGNED coordinates that turns with the head, sits behind the mouth towards the cheek and above the chin, and
    gives way to the plain band for a frontal face. Off unless asked for; the plain band is untouched."""
    SHAPE = (400, 640)
    AL = dict(cp.MOUTH_ALIGNED_DEFAULTS)

    def zone(self, lm, **kw):
        a = {**{k: self.AL[k] for k in ("u0", "v0", "a_front", "a_back", "b")}, **kw}
        return cp.mouth_zone_mask_aligned(self.SHAPE, lm, a["u0"], a["v0"], a["a_front"], a["a_back"], a["b"])

    @staticmethod
    def centroid(mask):
        ys, xs = np.nonzero(mask > 0.5)
        return np.array([xs.mean(), ys.mean()])

    def test_head_axes_of_a_frontal_and_a_turned_face(self):
        up, fwd, hf, turn = cp.head_axes(fake_lm(300, 200))
        self.assertAlmostEqual(turn, 0.0, places=3)                       # the fake frontal face: the nose is in the middle of the jaw line
        self.assertAlmostEqual(float(up[1]), -1.0, places=3)             # up the face = up the image
        for facing in (1, -1):
            up, fwd, hf, turn = cp.head_axes(profile_lm(300, 200, hf=120, facing=facing, nose=0.45))
            self.assertAlmostEqual(hf, 120.0, places=1)
            self.assertAlmostEqual(turn, 0.45, places=2)
            self.assertAlmostEqual(float(fwd[0]), float(facing), places=2)   # forward points to where the nose points, whichever side that is
            self.assertAlmostEqual(float(np.dot(up, fwd)), 0.0, places=4)

    def test_head_axes_follows_the_tilt_and_a_degenerate_face_gives_none(self):
        up, fwd, hf, turn = cp.head_axes(profile_lm(300, 200, tilt_deg=25.0))
        self.assertAlmostEqual(float(np.degrees(np.arctan2(up[0], -up[1]))), 25.0, places=1)
        self.assertAlmostEqual(turn, 0.45, places=2)                     # turning the head in the image does not change how far it is turned
        lm = profile_lm(300, 200).copy()
        lm[27] = lm[8]                                                   # nose bridge on the chin: no usable axis
        self.assertIsNone(cp.head_axes(lm))
        mask, hf0 = cp.mouth_zone_mask_aligned(self.SHAPE, lm, 0, 0.1, 0.26, 0.26, 0.21)
        self.assertEqual(float(mask.max()), 0.0)
        self.assertEqual(hf0, 0.0)

    def test_turn_weight(self):
        w = [cp.turn_weight(t, 0.15, 0.30) for t in (0.0, 0.15, 0.2, 0.225, 0.25, 0.30, 0.5)]
        self.assertEqual(w[0], 0.0)
        self.assertEqual(w[1], 0.0)
        self.assertEqual(w[5], 1.0)
        self.assertEqual(w[6], 1.0)
        self.assertEqual(w, sorted(w))                                   # rises smoothly with the turn
        self.assertTrue(all(0.0 < v < 1.0 for v in w[2:5]))
        self.assertAlmostEqual(w[3], 0.5, places=6)                      # smoothstep: half way at the middle
        self.assertEqual(cp.turn_weight(0.4, 0.3, 0.3), 1.0)            # a degenerate range is a plain switch
        self.assertEqual(cp.turn_weight(0.2, 0.3, 0.3), 0.0)

    def test_the_zone_is_an_ellipse_in_face_heights_behind_the_mouth_and_above_the_chin(self):
        lm = profile_lm(300, 200, hf=120)
        mask, hf = self.zone(lm)
        self.assertAlmostEqual(hf, 120.0, places=1)
        ys, xs = np.nonzero(mask > 0.5)
        u, v = aligned_uv(self.SHAPE, lm, ys.astype(np.float32), xs.astype(np.float32))
        a = self.AL
        self.assertAlmostEqual(float(len(ys)) / (hf * hf), np.pi * a["a_front"] * a["b"], delta=0.02)   # area of the ellipse, in face heights squared
        self.assertGreaterEqual(float(v.min()), a["v0"] - a["b"] - 0.01)  # it stops at about the lower lip: it never reaches the chin beard (v = -0.3)
        self.assertLessEqual(float(v.max()), a["v0"] + a["b"] + 0.01)
        self.assertLess(float(u.mean()), -0.1)                           # it sits BEHIND the mouth, towards the cheek, not on the lips
        self.assertAlmostEqual(float(u.mean()), a["u0"], delta=0.01)
        self.assertAlmostEqual(float(v.mean()), a["v0"], delta=0.01)

    def test_the_zone_turns_with_the_head(self):
        up_mask, hf = self.zone(profile_lm(300, 200, hf=120, tilt_deg=0.0))
        tilt_mask, _ = self.zone(profile_lm(300, 200, hf=120, tilt_deg=25.0))
        c = np.array([300.0, 200.0])
        v0, v1 = self.centroid(up_mask) - c, self.centroid(tilt_mask) - c
        self.assertAlmostEqual(float(np.linalg.norm(v0)), float(np.linalg.norm(v1)), delta=1.5)      # the same distance from the mouth ...
        ang = np.degrees(np.arctan2(v1[1], v1[0]) - np.arctan2(v0[1], v0[0]))
        self.assertAlmostEqual(float(ang), 25.0, delta=2.0)               # ... turned by the same angle
        self.assertAlmostEqual(float((up_mask > 0.5).sum()), float((tilt_mask > 0.5).sum()), delta=0.02 * float((up_mask > 0.5).sum()))   # and the same size

    def test_the_zone_flips_with_the_head(self):
        right, _ = self.zone(profile_lm(300, 200, facing=1))
        left, _ = self.zone(profile_lm(300, 200, facing=-1))
        self.assertLess(self.centroid(right)[0], 300 - 8)                 # the nose points right: the zone is on the cheek to the left of the mouth
        self.assertGreater(self.centroid(left)[0], 300 + 8)               # the nose points left: the mirror image
        np.testing.assert_allclose(self.centroid(right)[0] - 300, 300 - self.centroid(left)[0], atol=1.0)
        mirrored = left[:, np.clip(600 - np.arange(640), 0, 639)]        # column x of the mirror image = column 600 - x of the other zone (mirror about the mouth column 300)
        self.assertGreater(float((mirrored > 0.5)[right > 0.5].mean()), 0.97)

    def test_the_parameters_move_and_resize_the_zone(self):
        lm = profile_lm(300, 200, hf=120)
        base, _ = self.zone(lm)
        wide, _ = self.zone(lm, a_front=0.4, a_back=0.4)
        high, _ = self.zone(lm, b=0.3)
        self.assertGreater(float(wide.sum()), 1.4 * float(base.sum()))
        self.assertGreater(float(high.sum()), 1.3 * float(base.sum()))
        moved, _ = self.zone(lm, u0=-0.4)
        self.assertLess(self.centroid(moved)[0], self.centroid(base)[0] - 15)


class TestAlignedMouthZoneInMattes(unittest.TestCase):
    """The aligned geometry inside build_frame_mattes: the plain band is the default and a frontal face keeps it; a turned head gets the rotation-aware band."""
    H, W, HF = 400, 640, 120.0

    @staticmethod
    def profile_entry(cx, cy, hf=120.0, facing=1, nose=0.45):
        lm = profile_lm(cx, cy, hf=hf, facing=facing, nose=nose)
        x0, y0, x1, y1 = lm[:, 0].min() - 8, lm[:, 1].min() - 12, lm[:, 0].max() + 8, lm[:, 1].max() + 12
        return {"bbox": [float(x0), float(y0), float(x1), float(y1)], "lm68": lm.tolist(), "state": "seen"}

    def run_mattes(self, a_entry, mz, gap=0.1):
        tr = {"A": {0: a_entry}, "B": {0: entry(480, 200)}}
        opt = {**OPT, "mouth_zone": mz}
        return cp.build_frame_mattes(np.zeros((self.H, self.W, 3), np.uint8), tr, 0, False, "B", opt, None, None, gap=gap)

    def mz(self, **kw):
        return {**MZ, **kw}

    def aligned(self, **kw):
        return self.mz(geometry="aligned", aligned=dict(cp.MOUTH_ALIGNED_DEFAULTS), **kw)

    def test_the_default_is_the_plain_band(self):
        e = self.profile_entry(150, 200)
        m0, l0 = self.run_mattes(e, self.mz())
        m1, l1 = self.run_mattes(e, self.mz(geometry="image"))
        np.testing.assert_array_equal(m0["A"], m1["A"])
        np.testing.assert_array_equal(l0["mouth_zone_A"], l1["mouth_zone_A"])

    def test_a_frontal_face_keeps_the_plain_band(self):
        e = entry(150, 200)                                              # fake_lm: not turned at all
        m0, l0 = self.run_mattes(e, self.mz())
        m1, l1 = self.run_mattes(e, self.aligned())
        np.testing.assert_array_equal(m0["A"], m1["A"])
        np.testing.assert_array_equal(l0["mouth_zone_A"], l1["mouth_zone_A"])

    def test_a_turned_head_gets_the_aligned_band_behind_the_mouth(self):
        e = self.profile_entry(150, 200, facing=1)
        _, la = self.run_mattes(e, self.aligned())
        _, lp = self.run_mattes(e, self.mz())
        za, zp = la["mouth_zone_A"], lp["mouth_zone_A"]
        self.assertGreater(float(za.max()), 0.9)
        cy, cx = np.argwhere(za > 0.5).mean(0)
        self.assertLess(cx, 150 - 10)                                    # behind the mouth (the nose points right)
        self.assertFalse(np.allclose(za, zp))                            # and not the plain band
        mirror = self.profile_entry(150, 200, facing=-1)
        _, lm_ = self.run_mattes(mirror, self.aligned())
        cy2, cx2 = np.argwhere(lm_["mouth_zone_A"] > 0.5).mean(0)
        self.assertGreater(cx2, 150 + 10)                                # facing left: the other cheek

    def test_the_band_moves_smoothly_while_the_head_turns(self):
        prev, steps = None, []
        for nose in np.linspace(0.05, 0.45, 17):
            _, l = self.run_mattes(self.profile_entry(150, 200, nose=float(nose)), self.aligned())
            z = l["mouth_zone_A"]
            if prev is not None:
                steps.append(float(np.abs(z - prev).max()))
            prev = z
        self.assertLess(max(steps), 0.35)                                # no jump between a frontal and a turned head (a 0.025 step of the turn changes the band a little)

    def test_gap_and_strength_still_rule_the_aligned_band(self):
        e = self.profile_entry(150, 200)
        base, _ = self.run_mattes(e, self.mz(strength=0.0), gap=0.1)
        far, _ = self.run_mattes(e, self.aligned(), gap=0.7)             # the faces are apart: no softening
        np.testing.assert_array_equal(far["A"], base["A"])
        zero, _ = self.run_mattes(e, self.aligned(strength=0.0), gap=0.1)
        np.testing.assert_allclose(zero["A"], base["A"], atol=1e-6)
        on, _ = self.run_mattes(e, self.aligned(), gap=0.1)
        self.assertTrue(np.all(on["A"] <= base["A"] + 1e-6))             # the band can only lower the swap
        self.assertLess(float(on["A"].min()), float(base["A"].min()) + 1e-6)
        np.testing.assert_array_equal(on["B"], base["B"])                # B (not chosen) is untouched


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
