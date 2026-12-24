"""Tests of the PURE parts of the batch quality system (scripts/quality/quality_core.py, profiles.py, batch_scan.py). Standard library only, no FaceFusion, no docker:

  python scripts/test_quality.py            (any python 3.9+; the in-image code, qc_image.py, is exercised by the CPU runs recorded in docs/QUALITY_SYSTEM.md)
"""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "quality"))
import batch_scan as bs  # noqa: E402
import profiles as pf  # noqa: E402
import quality_core as qc  # noqa: E402


def rtext(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def face(x, y=100, w=100, det=0.9, yaw=0.0, mouth=None):
    f = {"box": [x, y, x + w, y + w * 1.2], "det": det, "yaw": yaw}
    if mouth is not None:
        f["mouth"] = mouth                    # [x, y] centre of the mouth corners
    return f


def rows_of(frames):
    return [{"frame": i * 2, "faces": fs} for i, fs in enumerate(frames)]


class Geometry(unittest.TestCase):
    def test_iou(self):
        self.assertAlmostEqual(qc.iou([0, 0, 10, 10], [0, 0, 10, 10]), 1.0)
        self.assertEqual(qc.iou([0, 0, 10, 10], [20, 20, 30, 30]), 0.0)
        self.assertAlmostEqual(qc.iou([0, 0, 10, 10], [5, 0, 15, 10]), 1 / 3, places=3)

    def test_contact(self):
        a = [0, 0, 100, 120]
        self.assertTrue(qc.in_contact(a, [60, 10, 160, 130]))            # overlap
        self.assertTrue(qc.in_contact(a, [110, 0, 210, 120]))            # gap 10 < 15 % of 100
        self.assertFalse(qc.in_contact(a, [200, 0, 300, 120]))           # far apart
        self.assertFalse(qc.in_contact(a, [115, 0, 215, 120]))           # gap 15 is not under 15
        self.assertTrue(qc.in_contact(a, [105, 125, 205, 245]))          # diagonal, close
        self.assertFalse(qc.in_contact(a, [300, 300, 400, 420]))

    def test_track_two_people_follows_and_carries(self):
        rs = rows_of([[face(100), face(400)], [face(110), face(390)], [face(120)], [face(130), face(380)]])
        tr = qc.track_people(rs, 2)
        self.assertEqual([round(t[0][0]) for t in tr], [100, 110, 120, 130])
        self.assertEqual([round(t[1][0]) for t in tr], [400, 390, 390, 380])       # the missing right person carries his last box on frame 2

    def test_track_backfills_before_first_full_frame(self):
        rs = rows_of([[face(100)], [face(100), face(400)], [face(105), face(395)]])
        tr = qc.track_people(rs, 2)
        self.assertEqual(tr[0][0][0], 100.0)
        self.assertEqual(tr[0][1][0], 400.0)

    def test_track_none_found(self):
        self.assertEqual(qc.track_people(rows_of([[], []]), 2), [None, None])
        self.assertEqual(qc.track_people(rows_of([[face(1)]]), 3), [None])

    def test_left_stays_left_when_faces_swap_order_in_detections(self):
        rs = rows_of([[face(100), face(400)], [face(400, det=0.95), face(102)]])
        tr = qc.track_people(rs, 2)
        self.assertLess(tr[1][0][0], tr[1][1][0])


class Slots(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(qc.photo_to_person(None, 1), ([0], False))
        self.assertEqual(qc.photo_to_person(None, 2), ([0, 1], True))

    def test_position_slots_like_rk_we_one(self):
        self.assertEqual(qc.photo_to_person([{"mode": "position", "order": "left-right"}, {"mode": "position", "order": "right-left"}], 2), ([0, 1], False))

    def test_swap_slots(self):
        self.assertEqual(qc.photo_to_person([{"mode": "position", "order": "right-left"}, {"mode": "position", "order": "left-right"}], 2), ([1, 0], False))

    def test_reference_slots_like_rk_love(self):
        sl = [{"order": "left-right", "position": 0, "reference_frame": 0, "distance": 0.3}, {"order": "left-right", "position": 1, "reference_frame": 0, "distance": 0.3}]
        self.assertEqual(qc.photo_to_person(sl, 2), ([0, 1], False))

    def test_two_slots_on_the_same_person_fall_back(self):
        self.assertEqual(qc.photo_to_person([{"order": "left-right"}, {"order": "left-right"}], 2), ([0, 1], True))


class Classification(unittest.TestCase):
    def feats(self, contact=0.0, found=1.0, width=0.2, turned=0.0, motion=0.05, maxf=2):
        return {"frames_scanned": 60, "stride": 4, "found_frac": found, "contact_frac": contact, "face_w_frac": width, "profile_frac": turned, "motion": motion, "max_faces": maxf, "median_faces": 2}

    def test_solo(self):
        c = qc.classify({"id": "dance_1", "faces": 1})
        self.assertEqual((c["category"], c["confidence"]), ("solo", "name only"))

    def test_group_and_unknown(self):
        self.assertEqual(qc.classify({"id": "x", "faces": 3})["category"], "group")
        self.assertEqual(qc.classify({"id": "x"})["category"], "unknown")

    def test_duo_by_name_only(self):
        self.assertEqual(qc.classify({"id": "rk_we_one", "faces": 2}, None, {"category": "romance_kissing"})["category"], "duo_kiss")
        self.assertEqual(qc.classify({"id": "boxer", "faces": 2}, None, {"category": "sports"})["category"], "duo_apart")
        self.assertEqual(qc.classify({"id": "first_slow_dance", "faces": 2})["category"], "duo_hug")

    def test_measured_contact_decides(self):
        self.assertEqual(qc.classify({"id": "boxer", "faces": 2}, self.feats(contact=0.0))["category"], "duo_apart")
        self.assertEqual(qc.classify({"id": "boxer", "faces": 2}, self.feats(contact=0.25))["category"], "duo_hug")
        self.assertEqual(qc.classify({"id": "boxer", "faces": 2}, self.feats(contact=0.7))["category"], "duo_kiss")
        c = qc.classify({"id": "rk_x", "faces": 2}, self.feats(contact=0.2), {"category": "romance_kissing"})
        self.assertEqual((c["category"], c["confidence"]), ("duo_kiss", "measured"))

    def test_flags(self):
        c = qc.classify({"id": "a", "faces": 2}, self.feats(contact=0.6, found=0.8, width=0.05, turned=0.4, motion=0.5, maxf=3))
        self.assertEqual(sorted(c["flags"]), sorted(["small_face", "profile_heavy", "fast_motion", "long_contact", "face_loss_risk", "extra_faces"]))

    def test_mouth_contact_rule(self):
        near = [face(100, mouth=[150, 190]), face(130, mouth=[180, 192])]               # 30 apart / 100 wide = 0.30
        self.assertFalse(qc.row_contact({"faces": near}))                                # over 0.25
        close = [face(100, mouth=[150, 190]), face(120, mouth=[170, 192])]              # 0.20
        self.assertTrue(qc.row_contact({"faces": close}))
        self.assertIsNone(qc.mouths_close(face(0), face(10)))                           # no mouth point -> unknown
        self.assertFalse(qc.row_contact({"faces": [face(100)]}))                        # one face is never contact
        # no mouth points: only a box covering half of the smaller box counts (boxes alone were 20-50 % on every frame of the real kiss clip)
        self.assertFalse(qc.row_contact({"faces": [face(100), face(180)]}))             # 20 % overlap
        self.assertTrue(qc.row_contact({"faces": [face(100), face(130)]}))              # 70 % overlap

    def test_summarize_scan(self):
        rs = rows_of([[face(100, mouth=[150, 190]), face(180, mouth=[230, 195])],       # mouths 80 apart on 100-wide faces = 0.8: NOT touching
                      [face(100, mouth=[150, 190]), face(120, mouth=[170, 195])],       # 0.2: touching
                      [face(100, yaw=0.8, mouth=[150, 190]), face(500, mouth=[550, 190])]])
        f = qc.summarize_scan(rs, 1000, 1000, 2, 2)
        self.assertEqual(f["found_frac"], 1.0)
        self.assertAlmostEqual(f["contact_frac"], 1 / 3, places=2)
        self.assertAlmostEqual(f["profile_frac"], 1 / 3, places=2)
        self.assertEqual(f["frames_scanned"], 3)
        self.assertEqual(qc.summarize_scan([], 1000, 1000, 2)["frames_scanned"], 0)


class Grading(unittest.TestCase):
    def test_grade_frames_on_245(self):
        g = lambda n: qc.grade_frames(n, 245, 0.01, 0.03)  # noqa: E731
        self.assertEqual([g(0), g(2), g(3), g(7), g(8), g(100)], [qc.PASS, qc.PASS, qc.REVIEW, qc.REVIEW, qc.FAIL, qc.FAIL])

    def test_grade_frames_small_clip_uses_minimums(self):
        self.assertEqual(qc.grade_frames(1, 30, 0.01, 0.03), qc.PASS)
        self.assertEqual(qc.grade_frames(7, 30, 0.01, 0.03), qc.FAIL)

    def test_grade_share(self):
        self.assertEqual(qc.grade_share(0.95, 0.9, 0.6), qc.PASS)
        self.assertEqual(qc.grade_share(0.75, 0.9, 0.6), qc.REVIEW)
        self.assertEqual(qc.grade_share(0.3, 0.9, 0.6), qc.FAIL)
        self.assertEqual(qc.grade_share(None, 0.9, 0.6), qc.REVIEW)

    def test_overall(self):
        c = lambda *s: {str(i): {"status": x} for i, x in enumerate(s)}  # noqa: E731
        self.assertEqual(qc.overall(c(qc.PASS, qc.PASS, qc.NA)), qc.PASS)
        self.assertEqual(qc.overall(c(qc.PASS, qc.REVIEW)), qc.REVIEW)
        self.assertEqual(qc.overall(c(qc.REVIEW, qc.FAIL, qc.PASS)), qc.FAIL)
        self.assertEqual(qc.overall(c(qc.NA)), qc.NO_RENDER)
        self.assertEqual(qc.overall({}), qc.NO_RENDER)

    def test_format_check(self):
        t = {"frames": 245, "w": 768, "h": 1344, "fps": "24/1", "tags": ("bt709", "bt709", "bt709", "tv"), "audio": 1}
        self.assertEqual(qc.format_check(t, dict(t))["status"], qc.PASS)
        self.assertEqual(qc.format_check(t, dict(t, frames=250))["status"], qc.REVIEW)
        self.assertEqual(qc.format_check(t, dict(t, frames=300))["status"], qc.FAIL)
        self.assertEqual(qc.format_check(t, dict(t, w=720))["status"], qc.FAIL)
        self.assertEqual(qc.format_check(t, dict(t, fps="30/1"))["status"], qc.FAIL)
        self.assertEqual(qc.format_check(t, dict(t, tags=("unknown",) * 4))["status"], qc.REVIEW)
        self.assertEqual(qc.format_check(t, dict(t, audio=0))["status"], qc.REVIEW)
        self.assertEqual(qc.format_check(t, None)["status"], qc.FAIL)

    def test_runs(self):
        self.assertEqual(qc.runs([3, 4, 5, 9]), [(3, 5), (9, 9)])
        self.assertEqual(qc.fmt_runs([172, 173, 180]), "172-173, 180")
        self.assertEqual(qc.fmt_runs([]), "none")

    def test_merge_thresholds_does_not_change_the_defaults(self):
        m = qc.merge_thresholds(qc.DEFAULT_THRESHOLDS, {"identity_contact": {"pass": 0.7}})
        self.assertEqual(m["identity_contact"]["pass"], 0.7)
        self.assertEqual(m["identity_contact"]["fail"], 0.45)
        self.assertEqual(qc.DEFAULT_THRESHOLDS["identity_contact"]["pass"], 0.80)


WE_ONE = {"id": "rk_we_one", "faces": 2, "mask": "region", "active": True, "face_slots": [{"mode": "position", "order": "left-right"}, {"mode": "position", "order": "right-left"}]}
SUNSET = {"id": "rk_sunset_hug", "faces": 2, "mask": "occlusion", "detector_score": 0.15, "face_slots": [{"mode": "position", "order": "left-right"}, {"mode": "position", "order": "right-left"}]}
LOVE = {"id": "rk_love", "faces": 2, "mask": "occlusion", "detector_score": 0.35, "face_slots": [{"order": "left-right", "position": 0, "reference_frame": 0, "distance": 0.3}, {"order": "left-right", "position": 1, "reference_frame": 0, "distance": 0.3}]}
BOX_KISS = {"id": "rk_hug_kiss", "faces": 2, "mask": "box"}
SOLO = {"id": "dance_1", "faces": 1, "mask": "box"}
KISS = {"category": "duo_kiss", "confidence": "measured", "reasons": [], "flags": []}


class Profiles(unittest.TestCase):
    def test_face_selection_kind(self):
        self.assertEqual(pf.face_selection_kind(None), "default")
        self.assertEqual(pf.face_selection_kind(WE_ONE["face_slots"]), "position")
        self.assertEqual(pf.face_selection_kind(LOVE["face_slots"]), "reference")
        self.assertEqual(pf.face_selection_kind([{"mode": "position", "order": "left-right"}, {"order": "left-right", "position": 1, "reference_frame": 0, "distance": 0.25}]), "position_reference")

    def test_current_settings(self):
        c = pf.current_settings(LOVE)
        self.assertEqual((c["mask"], c["detector_score"], c["face_selection"], c["enhancer"]), ("occlusion", 0.35, "reference", None))
        self.assertEqual(pf.current_settings(SOLO)["face_selection"], "n/a")
        self.assertEqual(pf.current_settings({"id": "x", "faces": 2, "enhancer": {"model": "gfpgan_1.4", "blend": 50}})["enhancer"], 50)

    def test_validated_template_is_never_changed(self):
        p = pf.plan_entry(SUNSET, KISS, qc.FAIL)
        self.assertEqual((p["action"], p["locked"], p["calls"]), ("KEEP", True, []))

    def test_region_kiss_is_changed_to_rung_a_with_the_exact_calls(self):
        p = pf.plan_entry(WE_ONE, KISS, None, scanned=True)
        self.assertEqual(p["action"], "CHANGE")
        self.assertEqual(p["target"], {"mask": "occlusion", "detector_score": 0.15, "face_selection": "position"})
        self.assertEqual([c["path"].split("/")[-1] for c in p["calls"]], ["render-settings", "publish"])        # face selection is already position
        self.assertEqual(p["calls"][0]["body"], {"mask": "occlusion", "detector_score": 0.15})
        self.assertIn("mask=region", [r["key"] for r in p["rejected"]])

    def test_box_kiss_with_default_selection_gets_both_calls(self):
        p = pf.plan_entry(BOX_KISS, KISS, None)
        self.assertEqual(p["action"], "CHANGE")
        self.assertEqual([c["path"].split("/")[-1] for c in p["calls"]], ["render-settings", "face-selection", "publish"])
        self.assertIn("proposal from the name and the registry only (no template scan on this PC)", p["exceptions"])

    def test_reference_slot_kiss_is_rejected(self):
        p = pf.plan_entry(LOVE, KISS, None, scanned=True)
        keys = [r["key"] for r in p["rejected"]]
        self.assertIn("detector>=0.35", keys)
        self.assertIn("face_selection=reference", keys)
        self.assertEqual(p["action"], "CHANGE")

    def test_nothing_rejected_means_keep(self):
        p = pf.plan_entry({"id": "rk_bed_white", "faces": 2, "mask": "occlusion_many", "detector_score": 0.15, "face_slots": SUNSET["face_slots"]}, KISS, None, scanned=True)
        self.assertEqual((p["action"], p["calls"]), ("KEEP", []))

    def test_solo_is_kept_even_with_box(self):
        p = pf.plan_entry(SOLO, {"category": "solo", "confidence": "name only", "reasons": [], "flags": []}, None)
        self.assertEqual(p["action"], "KEEP")

    def test_render_pass_keeps_and_review_waits_for_a_person(self):
        self.assertEqual(pf.plan_entry(WE_ONE, KISS, qc.PASS)["action"], "KEEP")
        self.assertEqual(pf.plan_entry(WE_ONE, KISS, qc.REVIEW)["action"], "HUMAN REVIEW")

    def test_render_fail_escalates_through_the_ladder_without_repeating(self):
        cur_a = dict(WE_ONE, mask="occlusion", detector_score=0.15)
        p = pf.plan_entry(cur_a, KISS, qc.FAIL)
        self.assertEqual(p["action"], "ESCALATE")
        self.assertEqual(p["target"]["mask"], "occlusion_many")                       # rung A is the current one, so B is next
        tried = [{"settings": {"mask": "occlusion_many", "detector_score": 0.15, "face_selection": "position"}}]
        p2 = pf.plan_entry(cur_a, KISS, qc.FAIL, tried)
        self.assertEqual(p2["action"], "NEEDS HUMAN")                                 # rung C is a part: a person chooses the frames
        self.assertIn("rung C", p2["reasons"][0])

    def test_group_and_unknown_need_a_human(self):
        self.assertEqual(pf.plan_entry({"id": "g", "faces": 3}, {"category": "group", "confidence": "name only", "reasons": [], "flags": []})["action"], "NEEDS HUMAN")
        self.assertEqual(pf.plan_entry({"id": "u"}, {"category": "unknown", "confidence": "name only", "reasons": [], "flags": []})["action"], "NEEDS HUMAN")

    def test_share_groups_and_exceptions(self):
        measured = dict(KISS)
        a = pf.plan_entry(dict(WE_ONE), measured, None, scanned=True)
        b = pf.plan_entry(dict(WE_ONE, id="rk_london_kiss"), measured, None, scanned=True)
        c = pf.plan_entry(dict(WE_ONE, id="rk_flagged"), dict(measured, flags=["long_contact"]), None, scanned=True)
        d = pf.plan_entry(BOX_KISS, KISS, None)                                       # name only
        g = pf.share_groups([a, b, c, d])
        self.assertEqual(list(g["groups"].values()), [["rk_we_one", "rk_london_kiss"]])
        self.assertEqual(list(g["provisional"].values()), [["rk_hug_kiss"]])          # name only: one provisional group, not an exception
        self.assertEqual([x["id"] for x in g["exceptions"]], ["rk_flagged"])

    def test_template_scan_fail_is_not_a_plain_keep(self):
        solo = {"category": "duo_apart", "confidence": "measured", "reasons": [], "flags": ["face_loss_risk"]}
        e = {"id": "boxer", "faces": 2, "mask": "box", "face_slots": None}
        self.assertEqual(pf.plan_entry(e, solo, None, scanned=True)["action"], "KEEP")
        p = pf.plan_entry(e, solo, None, scanned=True, template_status="FAIL")
        self.assertEqual(p["action"], "HUMAN REVIEW")
        self.assertTrue(any("template scan FAIL" in r for r in p["reasons"]))
        self.assertEqual(pf.plan_entry(e, solo, "PASS", scanned=True, template_status="FAIL")["action"], "KEEP")   # a passing render wins

    def test_every_profile_rung_is_valid_for_the_admin(self):
        for cat, prof in pf.PROFILES.items():
            for r in prof["ladder"]:
                s = r["settings"]
                if s is None or "parts" in s:
                    continue
                self.assertIn(s.get("mask", "occlusion"), ("box", "occlusion", "region", "occlusion_many"), cat)
                d = s.get("detector_score")
                self.assertTrue(d is None or (0.1 <= d <= 0.9 and abs(d * 20 - round(d * 20)) < 1e-9), cat)                       # admin: 0.1-0.9 in steps of 0.05
                self.assertIn(s.get("face_selection", "position"), ("position", "default"), cat)

    def test_rejected_settings_are_never_in_a_contact_ladder_rung_a(self):
        for cat in pf.CONTACT:
            rung = pf.PROFILES[cat]["ladder"][0]["settings"]
            full = {"mask": "box", "detector_score": None, "face_selection": "default"}
            full.update(rung)
            self.assertEqual(pf.rejected_items(cat, full), [])


LEFT_BOX, RIGHT_BOX = [50, 270, 307, 790], [263, 320, 559, 800]          # the two people of a 768x1344 kiss clip
EDGE_BOX = [337, 1190, 635, 1343]                                          # a false detection at the bottom edge (sleeve / label)


def scan_rows(n=40, left=0.75, right=0.7, extras=None, step=4):
    """Scanned template rows: two genuine faces on every frame (score = a number, or a list per frame) and `extras` = {frame_index: [(score, box), ...]} false detections."""
    rows = []
    for i in range(n):
        ls = left[i] if isinstance(left, list) else left
        rs = right[i] if isinstance(right, list) else right
        fs = [{"box": list(LEFT_BOX), "det": ls}, {"box": list(RIGHT_BOX), "det": rs}]
        for sc, box in (extras or {}).get(i, []):
            fs.append({"box": list(box), "det": sc})
        rows.append({"frame": i * step, "faces": fs})
    return rows


def stats_of(**kw):
    return qc.detection_stats(scan_rows(**kw), 2)


WE_ONE_LIKE = dict(left=0.78, right=[0.66 + 0.01 * (i % 8) for i in range(40)], extras={5: [(0.28, EDGE_BOX)], 12: [(0.19, EDGE_BOX)], 28: [(0.24, EDGE_BOX)], 33: [(0.20, EDGE_BOX)]})
SUNSET_LIKE = dict(left=0.72, right=[0.25 + 0.01 * (i % 40) for i in range(40)], step=1)   # an every-frame scan, no false detection; the man's score falls to 0.25 at the kiss
LOW_FALSE = dict(left=0.75, right=0.7, extras={4: [(0.16, EDGE_BOX)], 10: [(0.17, EDGE_BOX)], 20: [(0.16, EDGE_BOX)], 30: [(0.17, EDGE_BOX)]})


class DetectorFloor(unittest.TestCase):
    """The automatic detector-score rule (profiles.detector_decision): advisory, local, never part of rendering."""

    def test_stats_tell_a_false_detection_from_a_weak_genuine_face(self):
        # frame 3: the man's genuine face scores 0.20 while a FALSE detection scores 0.28: a rank by score would call the genuine one false
        s = stats_of(left=0.75, right=[0.7, 0.7, 0.7, 0.20] + [0.7] * 36, extras={3: [(0.28, EDGE_BOX)], 9: [(0.19, EDGE_BOX)]})
        self.assertEqual(s["genuine"]["min"], 0.2)
        self.assertEqual(s["extras"]["scores"], [0.19, 0.28])
        self.assertEqual(s["extras"]["frames"], [12, 36])
        self.assertEqual(s["extras"]["n"], 2)

    def test_stats_numbers(self):
        s = stats_of(**WE_ONE_LIKE)
        self.assertEqual((s["extras"]["n"], s["extras"]["max"]), (4, 0.28))
        self.assertAlmostEqual(s["extras"]["mean"], 0.2275, places=3)
        self.assertAlmostEqual(s["extras"]["sd"], 0.0356, places=3)
        self.assertEqual(s["genuine"]["min"], 0.66)
        self.assertEqual(s["frames"], 40)

    def test_stats_never_raise_on_missing_or_bad_data(self):
        self.assertIsNone(qc.detection_stats([], 2))
        self.assertIsNone(qc.detection_stats(scan_rows(), 1))                                   # not a two-person template
        self.assertIsNone(qc.detection_stats([{"frame": 0, "faces": [{"box": LEFT_BOX, "det": 0.8}]}] * 20, 2))   # never two faces
        self.assertIsNone(qc.detection_stats([{"frame": 0}], 2))                                # no faces key
        self.assertIsNone(qc.detection_stats([{"frame": 0, "faces": [{"det": 0.9}]}], 2))       # no box
        self.assertIsNone(qc.detection_stats(None, 2))

    def test_a_scan_that_skips_frames_gets_the_sampling_allowance(self):
        every = pf.detector_decision(stats_of(**SUNSET_LIKE), "duo_kiss")
        self.assertEqual(every["evidence"]["sampling_allowance"], 0.0)
        # the same clip scanned every 4th frame only shows a weaker end of 0.43 (measured on rk_sunset_hug); the allowance brings the limit back to the every-frame value
        sampled = pf.detector_decision(stats_of(left=0.72, right=[0.43 + 0.01 * (i % 30) for i in range(40)]), "duo_kiss")
        self.assertEqual(sampled["evidence"]["scan_stride"], 4)
        self.assertAlmostEqual(sampled["evidence"]["pass2_limit"], every["evidence"]["pass2_limit"], places=2)
        self.assertEqual((sampled["status"], sampled["score"]), ("SAFE", 0.15))

    def test_validated_level_when_no_false_detection_exists(self):
        d = pf.detector_decision(stats_of(**SUNSET_LIKE), "duo_kiss")                           # the rk_sunset_hug shape: the man's score falls to 0.25
        self.assertEqual((d["status"], d["score"], d["validated"]), ("SAFE", 0.15, True))
        by = {c["score"]: c for c in d["candidates"]}
        self.assertTrue(by[0.15]["genuine_ok"])
        self.assertFalse(by[0.20]["genuine_ok"])                                                # 0.20 > 0.25 x 0.78 = 0.195
        self.assertEqual(by[0.35]["rejected"], "detector>=0.35")                                # the rk_sunset_hug second-pass failure

    def test_we_one_shape_has_no_safe_threshold(self):
        d = pf.detector_decision(stats_of(**WE_ONE_LIKE), "duo_kiss")
        self.assertEqual(d["status"], "NO SAFE THRESHOLD")
        self.assertIsNone(d["score"])
        self.assertAlmostEqual(d["evidence"]["false_upper_bound"], 0.299, places=3)             # max(0.28, mean + 2 sd) - the whole distribution, not only the maximum
        self.assertAlmostEqual(d["evidence"]["needed_threshold"], 0.349, places=3)
        by = {c["score"]: c for c in d["candidates"]}
        self.assertEqual(by[0.30]["false_left"], 0)                                             # 0.30 excludes every observed false detection ...
        self.assertFalse(by[0.30]["margin_ok"])                                                 # ... but not with a safe margin, so it is NOT chosen
        self.assertTrue(by[0.35]["rejected"])
        text = " ".join(d["reasons"])
        self.assertIn("UNVALIDATED candidate to try by hand, not a recommendation", text)
        self.assertIn("0.30", text)

    def test_a_higher_score_is_chosen_only_with_margin_and_is_unvalidated(self):
        d = pf.detector_decision(stats_of(**LOW_FALSE), "duo_kiss")
        self.assertEqual((d["status"], d["score"], d["validated"]), ("UNVALIDATED CANDIDATE", 0.25, False))
        self.assertAlmostEqual(d["evidence"]["false_upper_bound"], 0.175, places=3)
        self.assertIn("UNVALIDATED", " ".join(d["reasons"]))

    def test_few_false_samples_widen_the_margin(self):
        d = pf.detector_decision(stats_of(left=0.75, right=0.7, extras={6: [(0.17, EDGE_BOX)]}), "duo_kiss")   # one sample cannot describe the spread
        self.assertAlmostEqual(d["evidence"]["false_upper_bound"], 0.27, places=3)
        self.assertEqual(d["status"], "NO SAFE THRESHOLD")                                      # needs 0.32 -> 0.35 is rejected

    def test_genuine_faces_too_weak_for_any_threshold(self):
        d = pf.detector_decision(stats_of(left=0.75, right=0.18), "duo_kiss")                  # 0.18 x 0.78 = 0.14 < 0.15
        self.assertEqual(d["status"], "NO SAFE THRESHOLD")
        self.assertIn("even 0.15 is above the limit", " ".join(d["reasons"]))

    def test_rejected_scores_are_never_chosen(self):
        for hi in (0.0, 0.1, 0.17, 0.2, 0.28, 0.4, 0.6):
            for n in (0, 1, 2, 4):
                ex = {i * 5 + 1: [(hi if hi else 0.0, EDGE_BOX)] for i in range(n)} if hi else {}
                d = pf.detector_decision(stats_of(left=0.9, right=0.9, extras=ex), "duo_kiss")
                self.assertTrue(d["score"] is None or d["score"] < 0.35, (hi, n, d["score"]))

    def test_an_earlier_failed_render_removes_a_score(self):
        hist = [{"settings": {"mask": "occlusion", "detector_score": 0.25, "face_selection": "position"}, "verdict": "FAIL"}]
        d = pf.detector_decision(stats_of(**LOW_FALSE), "duo_kiss", hist)
        self.assertEqual(d["score"], 0.30)                                                      # 0.25 FAILed before, 0.30 clears the margin and the genuine limit
        self.assertEqual({c["score"]: c for c in d["candidates"]}[0.25]["verdict"], "failed an earlier render")

    def test_no_scan_data_is_no_data_not_an_error(self):
        for bad in (None, {}, {"frames": 3}, {"frames": 50}, {"frames": 50, "genuine": None, "extras": None},
                    {"frames": 50, "genuine": {"min": "x"}, "extras": {"n": 1}}):
            d = pf.detector_decision(bad, "duo_kiss")
            self.assertEqual((d["status"], d["score"]), ("NO DATA", None), bad)
            self.assertTrue(d["reasons"])
        d = pf.detector_decision(stats_of(**SUNSET_LIKE), "duo_apart")                          # the rule covers hug / kiss only
        self.assertEqual(d["status"], "NO DATA")

    # ---- the plan
    def test_plan_keeps_and_flags_a_template_without_a_safe_threshold(self):
        p = pf.plan_entry(dict(WE_ONE), KISS, None, scanned=True, detections=stats_of(**WE_ONE_LIKE))
        self.assertEqual((p["action"], p["target"], p["calls"]), ("KEEP", None, []))           # the published settings stay exactly as they are
        self.assertTrue(p["admin_review"])
        self.assertTrue(any("ADMINISTRATIVE REVIEW" in r for r in p["reasons"]))
        self.assertEqual(p["detector"]["status"], "NO SAFE THRESHOLD")
        self.assertEqual(pf.share_groups([p]), {"groups": {}, "provisional": {}, "exceptions": []})   # a KEEP is not in any group

    def test_plan_proposes_the_validated_score_when_it_is_safe(self):
        p = pf.plan_entry(dict(WE_ONE, id="rk_london_kiss"), KISS, None, scanned=True, detections=stats_of(left=0.8, right=0.7))
        self.assertEqual(p["action"], "CHANGE")
        self.assertEqual(p["target"]["detector_score"], 0.15)
        self.assertFalse(p["admin_review"] or p["unvalidated"])
        self.assertEqual(p["detector"]["status"], "SAFE")

    def test_plan_marks_a_higher_candidate_unvalidated_and_keeps_it_out_of_shared_groups(self):
        p = pf.plan_entry(dict(WE_ONE), KISS, None, scanned=True, detections=stats_of(**LOW_FALSE))
        self.assertEqual((p["action"], p["target"]["detector_score"]), ("CHANGE", 0.25))
        self.assertTrue(p["unvalidated"])
        self.assertTrue(any("unvalidated candidate" in e for e in p["exceptions"]))
        self.assertEqual(p["calls"][0]["body"]["detector_score"], 0.25)                         # the call that WOULD be made (plan only)
        g = pf.share_groups([p])
        self.assertEqual(g["groups"], {})
        self.assertEqual([x["id"] for x in g["exceptions"]], ["rk_we_one"])

    def test_plan_without_scan_data_is_unchanged_and_never_fails(self):
        p = pf.plan_entry(dict(WE_ONE), KISS, None, scanned=False, detections=None)
        self.assertEqual((p["action"], p["target"]["detector_score"]), ("CHANGE", 0.15))        # exactly the proposal made before the rule existed
        self.assertIn(pf.NAME_ONLY, p["exceptions"])
        self.assertEqual(p["detector"]["status"], "NO DATA")
        self.assertFalse(p["admin_review"])
        for junk in ({}, {"frames": 99}, {"frames": 99, "genuine": {"min": None}, "extras": {"n": 0}}, "garbage"):
            q = pf.plan_entry(dict(WE_ONE), KISS, None, scanned=True, detections=junk)
            self.assertIn(q["action"], ("CHANGE", "KEEP"))                                      # no exception, a plan item always comes back

    def test_locked_template_is_never_changed_but_shows_the_decision(self):
        p = pf.plan_entry(dict(SUNSET), KISS, None, scanned=True, detections=stats_of(**SUNSET_LIKE))
        self.assertEqual((p["action"], p["locked"], p["detector"]["status"]), ("KEEP", True, "SAFE"))
        q = pf.plan_entry(dict(SUNSET), KISS, None, scanned=True, detections=stats_of(**WE_ONE_LIKE))
        self.assertEqual((q["action"], q["locked"], q["admin_review"]), ("KEEP", True, False))   # even a bad-looking scan does not touch a validated template

    def test_a_failed_render_with_no_safe_threshold_keeps_the_settings(self):
        p = pf.plan_entry(dict(WE_ONE, mask="occlusion", detector_score=0.15), KISS, "FAIL", None, scanned=True, detections=stats_of(**WE_ONE_LIKE))
        self.assertEqual((p["action"], p["target"], p["admin_review"]), ("KEEP", None, True))

    def test_solo_and_apart_templates_are_not_evaluated(self):
        p = pf.plan_entry(dict(SOLO), {"category": "solo", "confidence": "measured", "reasons": [], "flags": []}, None, scanned=True, detections=stats_of(**WE_ONE_LIKE))
        self.assertIsNone(p["detector"])
        self.assertEqual(p["action"], "KEEP")


WE_ONE_EVERY_FRAME = dict(WE_ONE_LIKE, step=1)          # the every-frame scan the planner uses for hug / kiss templates
LOVE_LIKE = dict(left=0.75, right=0.7, extras={10: [(0.176, EDGE_BOX)], 11: [(0.188, EDGE_BOX)]}, step=1)      # rk_love: 2 false detections on the last frames


class SlotCheck(unittest.TestCase):
    """Template-only slot check (quality_core.slot_picks / slot_summary): which face the worker's selector would give each photo slot."""
    L = {"box": [50, 100, 250, 400], "det": 0.74}
    R = {"box": [300, 100, 500, 400], "det": 0.78}

    def test_picks_the_expected_people(self):
        p = qc.slot_picks([self.R, self.L], ["left-right", "right-left"], 0.5)
        self.assertEqual(p["slots"], ["left", "right"])

    def test_a_false_detection_first_in_the_order_is_reported_as_other(self):
        fake = {"box": [5, 1100, 60, 1200], "det": 0.55}                      # a false face at the left edge that passes the score
        p = qc.slot_picks([self.L, self.R, fake], ["left-right", "right-left"], 0.5)
        self.assertEqual(p["slots"], ["other", "right"])
        p = qc.slot_picks([self.L, self.R, dict(fake, det=0.30)], ["left-right", "right-left"], 0.5)   # under the score: ignored
        self.assertEqual(p["slots"], ["left", "right"])

    def test_a_person_below_the_score_hands_the_slot_to_the_other(self):
        p = qc.slot_picks([dict(self.L, det=0.40), self.R], ["left-right", "right-left"], 0.5)
        self.assertEqual(p["slots"], ["right", "right"])

    def test_one_person_or_none(self):
        self.assertEqual(qc.slot_picks([self.L], ["left-right"], 0.5)["slots"], [None])
        self.assertEqual(qc.slot_picks([], ["left-right"], 0.5)["people"], 0)

    def test_summary_pass_and_fail(self):
        rows = [{"frame": i, "faces": [self.L, self.R]} for i in range(10)]
        s = qc.slot_summary(rows, ["left-right", "right-left"], 0.5)
        self.assertEqual((s["verdict"], s["slots"][0]["share"], s["slots"][1]["share"]), ("PASS", 1.0, 1.0))
        rows[3] = {"frame": 3, "faces": [dict(self.L, det=0.3), self.R]}
        s = qc.slot_summary(rows, ["left-right", "right-left"], 0.5)
        self.assertEqual(s["verdict"], "FAIL")
        self.assertEqual(s["slots"][0]["wrong_frames"], [3])

    def test_bad_data_is_no_verdict_never_an_error(self):
        self.assertEqual(qc.slot_summary([], ["left-right"], 0.5)["verdict"], "NO DATA")
        self.assertEqual(qc.slot_summary([{"frame": 0}], ["left-right"], 0.5)["verdict"], "NO DATA")
        self.assertEqual(qc.slot_summary(None, ["left-right"], 0.5)["verdict"], "NO DATA")


class MaskOnly(unittest.TestCase):
    """A template with no safe detector score may still get an UNVALIDATED mask-only proposal. Plan only; the published detector, face selection, enhancer, blur and padding stay."""

    def plan(self, entry, stats, **kw):
        return pf.plan_entry(entry, KISS, None, scanned=True, detections=stats, **kw)

    def test_we_one_gets_occlusion_and_keeps_everything_else(self):
        p = self.plan(dict(WE_ONE), stats_of(**WE_ONE_EVERY_FRAME))
        self.assertEqual(p["detector"]["status"], "NO SAFE THRESHOLD")                          # the detector question is unchanged
        self.assertEqual(p["action"], "CHANGE")
        self.assertEqual(p["target"], {"mask": "occlusion", "detector_score": None, "face_selection": "position"})   # published default detector and position slots kept
        self.assertTrue(p["unvalidated"] and p["render_check_required"] and p["admin_review"])
        self.assertTrue(any("ONE render check is required" in e for e in p["exceptions"]))
        self.assertTrue(any("MASK-ONLY PROPOSAL (UNVALIDATED)" in r for r in p["reasons"]))
        self.assertTrue(any("kept unchanged" in r for r in p["reasons"]))
        render = [c for c in p["calls"] if c["path"].endswith("/render-settings")]
        self.assertEqual([c["body"] for c in render], [{"mask": "occlusion"}])                  # no detector key = the default stays; nothing else added
        self.assertFalse(any(c["path"].endswith("/face-selection") for c in p["calls"]))        # the face selection is not touched at all
        self.assertEqual(p["calls"][-1]["path"], "/v1/admin/templates/rk_we_one/publish")

    def test_every_published_field_is_carried_in_the_call(self):
        e = dict(WE_ONE, detector_score=0.40, enhancer={"model": "gfpgan_1.4", "blend": 50}, mask_blur=0.4, mask_padding=[1, 2, 3, 4])
        p = self.plan(e, stats_of(**WE_ONE_EVERY_FRAME))
        self.assertEqual(p["action"], "CHANGE")
        body = [c["body"] for c in p["calls"] if c["path"].endswith("/render-settings")][0]
        self.assertEqual(body, {"mask": "occlusion", "mask_blur": 0.4, "mask_padding": [1, 2, 3, 4], "detector_score": 0.4, "enhancer": {"model": "gfpgan_1.4", "blend": 50}})
        self.assertEqual(p["target"]["detector_score"], 0.4)                                    # the endpoint replaces ALL fields, so none may be dropped

    def test_other_face_selections_are_kept_as_they_are(self):
        e = dict(WE_ONE, face_slots=None)                                                       # the default selection stays too (a plan never swaps it here)
        p = self.plan(e, stats_of(**WE_ONE_EVERY_FRAME))
        self.assertEqual(p["action"], "CHANGE")
        self.assertEqual(p["target"]["face_selection"], "default")
        self.assertFalse(any(c["path"].endswith("/face-selection") for c in p["calls"]))

    def test_rk_love_is_not_given_the_same_mask_change(self):
        p = self.plan(dict(LOVE), stats_of(**LOVE_LIKE))
        self.assertEqual(p["detector"]["status"], "NO SAFE THRESHOLD")
        self.assertEqual((p["action"], p["target"], p["calls"]), ("KEEP", None, []))           # current settings kept
        self.assertTrue(p["admin_review"])
        self.assertFalse(p["render_check_required"] or p["unvalidated"])
        self.assertTrue(any("not a rejected setting" in r for r in p["reasons"]))               # its mask is already Occlusion: nothing on file supports a mask change

    def test_no_proposal_when_the_published_detector_is_not_supported_either(self):
        e = dict(WE_ONE, detector_score=0.15)                                                   # the published 0.15 lets the false detections in
        p = self.plan(e, stats_of(**WE_ONE_EVERY_FRAME))
        self.assertEqual((p["action"], p["target"], p["admin_review"]), ("KEEP", None, True))
        self.assertTrue(any("do not support the published detector" in r for r in p["reasons"]))

    def test_a_coarse_scan_does_not_support_the_published_default(self):
        p = self.plan(dict(WE_ONE), stats_of(**WE_ONE_LIKE))                                    # every 4th frame: the sampling allowance lowers the genuine limit below 0.5
        self.assertEqual((p["action"], p["target"]), ("KEEP", None))

    def test_no_proposal_without_scan_data(self):
        p = pf.plan_entry(dict(WE_ONE), KISS, None, scanned=False, detections=None)
        self.assertEqual(p["target"]["detector_score"], 0.15)                                   # the old name-only proposal, unchanged
        self.assertFalse(p["render_check_required"])

    def test_a_failed_render_is_not_turned_into_a_mask_proposal(self):
        p = pf.plan_entry(dict(WE_ONE, mask="occlusion", detector_score=0.15), KISS, "FAIL", None, scanned=True, detections=stats_of(**WE_ONE_EVERY_FRAME))
        self.assertEqual((p["action"], p["target"], p["admin_review"]), ("KEEP", None, True))

    def test_a_locked_template_is_never_proposed_a_change(self):
        p = self.plan(dict(SUNSET, mask="region"), stats_of(**WE_ONE_EVERY_FRAME))
        self.assertEqual((p["action"], p["locked"], p["render_check_required"]), ("KEEP", True, False))

    def test_the_proposal_stays_out_of_shared_groups_and_changes_nothing_by_itself(self):
        p = self.plan(dict(WE_ONE), stats_of(**WE_ONE_EVERY_FRAME))
        g = pf.share_groups([p])
        self.assertEqual(g["groups"], {})
        self.assertEqual([x["id"] for x in g["exceptions"]], ["rk_we_one"])
        self.assertTrue(all(c["method"] == "POST" and c["path"].startswith("/v1/admin/templates/") for c in p["calls"]))   # descriptions of calls, never executed by the planner

    def test_published_detector_check(self):
        s = stats_of(**WE_ONE_EVERY_FRAME)
        c = pf.published_detector_check(s, None)                                                # the default 0.5
        self.assertTrue(c["ok"] and c["margin_ok"] and c["genuine_ok"])
        self.assertAlmostEqual(c["spare_genuine"], 0.66 * 0.78 - 0.5, places=3)
        self.assertFalse(pf.published_detector_check(s, 0.30)["margin_ok"])
        self.assertFalse(pf.published_detector_check(s, 0.60)["genuine_ok"])
        self.assertFalse(pf.published_detector_check(None, 0.5)["ok"])                          # no data: never "supported"
        self.assertFalse(pf.published_detector_check({"frames": 99, "genuine": None}, 0.5)["ok"])

    def test_calls_for_carries_blur_and_padding(self):
        cur = {"mask": "region", "detector_score": None, "enhancer": None, "mask_blur": 0.2, "mask_padding": [5, 5, 5, 5], "face_selection": "position"}
        calls = pf.calls_for("x", cur, dict(cur, mask="occlusion"))
        self.assertEqual(calls[0]["body"], {"mask": "occlusion", "mask_blur": 0.2, "mask_padding": [5, 5, 5, 5]})


class Refine(unittest.TestCase):
    def test_only_measured_two_person_contact_templates_are_rescanned(self):
        self.assertTrue(bs.needs_refine("duo_kiss", 2, True, 4, 1))
        self.assertTrue(bs.needs_refine("duo_hug", 2, True, 4, 1))
        self.assertFalse(bs.needs_refine("duo_kiss", 2, True, 1, 1))        # already every frame
        self.assertFalse(bs.needs_refine("duo_kiss", 2, True, 4, 0))        # switched off
        self.assertFalse(bs.needs_refine("duo_kiss", 2, False, 4, 1))       # no scan, nothing to refine (never an error)
        self.assertFalse(bs.needs_refine("solo", 1, True, 4, 1))
        self.assertFalse(bs.needs_refine("duo_apart", 2, True, 4, 1))


class PipelineSeparation(unittest.TestCase):
    """The quality code is a local planning tool. No render path may import it, call it or wait for it."""

    def test_render_and_api_code_never_reference_the_quality_scripts(self):
        root = os.path.dirname(HERE)
        needles = ("scripts/quality", "scripts\\quality", "quality_core", "batch_scan", "detector_decision", "detection_stats", "qc_image")
        checked = 0
        for top in ("worker", os.path.join("web", "lib"), os.path.join("web", "app"), os.path.join("frontend", "src")):
            for dp, dn, fn in os.walk(os.path.join(root, top)):
                dn[:] = [d for d in dn if d not in ("node_modules", ".next", "dist", "__pycache__", "tests", "test")]
                for f in fn:
                    if not f.endswith((".py", ".ts", ".tsx", ".js", ".mjs")):
                        continue
                    checked += 1
                    body = rtext(os.path.join(dp, f))
                    for n in needles:
                        self.assertNotIn(n, body, "%s mentions %s" % (os.path.join(top, f), n))
        self.assertGreater(checked, 20)                                                         # the search really looked at the pipeline code

    def test_the_rule_is_pure_and_fast(self):
        import time
        s = stats_of(**WE_ONE_LIKE)
        t0 = time.time()
        for _ in range(200):
            pf.detector_decision(s, "duo_kiss")
        self.assertLess(time.time() - t0, 2.0)                                                  # no scan, no docker, no network: a plan step takes microseconds


class Batch(unittest.TestCase):
    def test_template_verdict(self):
        f = {"frames_scanned": 50, "found_frac": 1.0}
        self.assertEqual(bs.template_verdict({"flags": [], "category": "solo"}, f), qc.PASS)
        self.assertEqual(bs.template_verdict({"flags": ["profile_heavy"], "category": "duo_kiss"}, f), qc.REVIEW)
        self.assertEqual(bs.template_verdict({"flags": [], "category": "solo"}, dict(f, found_frac=0.7)), qc.REVIEW)
        self.assertEqual(bs.template_verdict({"flags": [], "category": "solo"}, dict(f, found_frac=0.3)), qc.FAIL)
        self.assertEqual(bs.template_verdict({"flags": [], "category": "solo"}, None), "NOT SCANNED")
        self.assertEqual(bs.template_verdict({"flags": [], "category": "group"}, f), qc.REVIEW)

    def test_final_status(self):
        self.assertEqual(bs.final_status(qc.PASS, qc.FAIL), qc.FAIL)
        self.assertEqual(bs.final_status(qc.PASS, None), "PASS (template only, no render yet)")
        self.assertEqual(bs.final_status("NOT SCANNED", qc.NO_RENDER), "NO DATA")

    def test_find_template_by_sha_name_and_source(self):
        idx = {"abc.mp4": ["/x/abc.mp4"], "pub.mp4": ["/y/pub.mp4"], "src.mp4": ["/z/src.mp4"]}
        self.assertEqual(bs.find_template({"sha256": "ABC"}, idx), "/x/abc.mp4")
        self.assertEqual(bs.find_template({"sha256": "zzz", "file": "pub.mp4"}, idx), "/y/pub.mp4")
        self.assertEqual(bs.find_template({"sha256": "zzz", "file": "n.mp4", "source_sha256": "src"}, idx), "/z/src.mp4")
        self.assertIsNone(bs.find_template({"sha256": "zzz", "file": "n.mp4"}, idx))
        self.assertIsNone(bs.find_template({}, idx))

    def test_no_scan_run_writes_every_report_file(self):
        with tempfile.TemporaryDirectory() as d:
            reg = {"templates": [dict(WE_ONE, sha256="a", file="a.mp4"), dict(SUNSET, sha256="b", file="b.mp4"), dict(SOLO, sha256="c", file="c.mp4"), dict(BOX_KISS, sha256="d", file="d.mp4", active=False)]}
            cat = {"templates": {"rk_we_one": {"category": "romance_kissing"}, "rk_sunset_hug": {"category": "romance_kissing"}}}
            rp, cp = os.path.join(d, "r.json"), os.path.join(d, "c.json")
            bs.jdump(reg, rp), bs.jdump(cat, cp)
            out = os.path.join(d, "out")
            self.assertEqual(bs.main(["--registry", rp, "--catalog", cp, "--out", out, "--no-scan"]), 0)
            for f in ("BATCH_REPORT.md", "batch_report.json", "SETTINGS_PLAN.json", os.path.join("review", "index.html")):
                self.assertTrue(os.path.exists(os.path.join(out, f)), f)
            doc = bs.jload(os.path.join(out, "batch_report.json"))
            self.assertEqual([r["id"] for r in doc["rows"]], ["rk_we_one", "rk_sunset_hug", "dance_1"])             # the inactive template is not scanned
            self.assertTrue(all(r["status"] == "NO DATA" for r in doc["rows"]))
            plan = {i["id"]: i for i in bs.jload(os.path.join(out, "SETTINGS_PLAN.json"))["items"]}
            self.assertEqual(plan["rk_we_one"]["action"], "CHANGE")
            self.assertEqual(plan["rk_sunset_hug"]["action"], "KEEP")
            self.assertEqual(plan["dance_1"]["action"], "KEEP")
            md = rtext(os.path.join(out, "BATCH_REPORT.md"))
            self.assertIn("Nothing was changed on any template", md)
            self.assertIn("NO DATA", md)
            self.assertIn("rk_we_one", md)

    def test_markdown_shows_render_checks_and_review_page_lists_failures(self):
        with tempfile.TemporaryDirectory() as d:
            row = {"id": "rk_x", "registry": {"faces": 2}, "classification": {"category": "duo_kiss", "confidence": "measured", "flags": []}, "template_verdict": qc.PASS,
                   "status": qc.FAIL, "features": {"found_frac": 1.0, "contact_frac": 0.5, "face_w_frac": 0.2, "profile_frac": 0.1, "motion": 0.1}, "scan_note": None,
                   "render": {"overall": qc.FAIL, "sheet": "/work/results/rk_x/sheet_rk_x.png", "checks": {"FACES": {"status": qc.FAIL, "value": "9 frames", "frames": [3, 4, 5], "note": "n"}}},
                   "plan": pf.plan_entry(WE_ONE, KISS, qc.FAIL)}
            doc = {"generated": "now", "image": "img", "templates": 1, "seconds": 1, "rows": [row], "share": pf.share_groups([row["plan"]])}
            bs.write_markdown(d, doc)
            bs.write_html(d, doc)
            md = rtext(os.path.join(d, "BATCH_REPORT.md"))
            self.assertIn("### rk_x: FAIL", md)
            self.assertIn("| FACES | FAIL | 9 frames | 3-5 |", md)
            html = rtext(os.path.join(d, "review", "index.html"))
            self.assertIn("rk_x", html)
            self.assertIn("sheet_rk_x.png", html)


if __name__ == "__main__":
    unittest.main(verbosity=1)
