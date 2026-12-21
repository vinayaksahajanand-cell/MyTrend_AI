"""One-frame repair (worker/repair.py, scripts/count_faces.py): planning, the decisions with fake counters, the real ffmpeg splice on a small synthetic video, the worker hook and the settings.
No FaceFusion and no GPU are needed: the face counter is faked (by a file marker or by brightness), ffmpeg/ffprobe are real and the splice tests skip when they are missing."""
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from worker import serverless
from worker.fakes import FakeChecker, FakeFinalizer, FakeModelPreflight, FakeRunner
from worker.repair import (CountResult, FaceCounter, FfmpegSplicer, FrameRepairer, Probe, RepairConfig, RepairError, RepairReport, SubprocessFaceCounter, group_runs,
                           parse_count_file, parse_probe, plan_pads, plan_repairs, x264_colour_params)
from worker.serverless import config_from_env
from worker.tests.helpers import Env, EnvTestCase

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CFG = RepairConfig()


def load_count_faces():
    spec = importlib.util.spec_from_file_location("count_faces_under_test", os.path.join(ROOT, "scripts", "count_faces.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------------------------------------------- planning
class TestPlanning(unittest.TestCase):
    def test_group_runs(self):
        self.assertEqual(group_runs([]), [])
        self.assertEqual(group_runs([9, 4, 5, 4]), [[4, 5], [9]])
        self.assertEqual(group_runs([1, 2, 3]), [[1, 2, 3]])

    def test_only_a_single_frame_with_a_good_frame_on_both_sides_is_repaired(self):
        self.assertEqual(plan_repairs([172], 245, CFG), ([172], [], ""))
        self.assertEqual(plan_repairs([5, 6], 245, CFG), ([], [5, 6], ""))                      # a run of two: left alone
        self.assertEqual(plan_repairs([0], 245, CFG), ([], [0], ""))                           # first and last frame have no neighbour on one side
        self.assertEqual(plan_repairs([244], 245, CFG), ([], [244], ""))
        self.assertEqual(plan_repairs([1], 245, CFG), ([1], [], ""))
        self.assertEqual(plan_repairs([243], 245, CFG), ([243], [], ""))
        self.assertEqual(plan_repairs([50, 51, 120], 245, CFG), ([120], [50, 51], ""))

    def test_more_than_the_limit_repairs_nothing(self):
        fix, left, why = plan_repairs([10, 20, 30, 40], 245, CFG)
        self.assertEqual((fix, left, why), ([], [10, 20, 30, 40], "too many isolated frames"))
        self.assertEqual(plan_repairs([10, 20, 30], 245, CFG)[0], [10, 20, 30])

    def test_a_pad_needs_good_frames_on_both_sides_of_the_pair(self):
        self.assertEqual(plan_pads([172], [172], 245, 3), [172])
        for other in (170, 171, 173, 174, 175):                                     # k-2, k-1 (cannot happen for an isolated frame but must still block), k+1, k+2, k+3 all have to be good
            self.assertEqual(plan_pads([172], [172, other], 245, 3), [], other)
        self.assertEqual(plan_pads([1], [1], 245, 3), [])                              # k-2 would be before the start
        self.assertEqual(plan_pads([2], [2], 245, 3), [2])
        self.assertEqual(plan_pads([241], [241], 245, 3), [241])                       # k+3 is the last frame
        self.assertEqual(plan_pads([242], [242], 245, 3), [])                          # k+3 would be past the end

    def test_padded_frames_count_against_the_limit_and_the_proven_bad_frames_come_first(self):
        fix = [10, 50, 90]
        self.assertEqual(plan_pads(fix, fix, 245, 3), [])                              # the limit is already used up by the bad frames themselves
        self.assertEqual(plan_pads(fix, fix, 245, 4), [10])
        self.assertEqual(plan_pads(fix, fix, 245, 5), [10, 50])
        self.assertEqual(plan_pads([], [], 245, 3), [])

    def _write(self, text):
        fd, p = tempfile.mkstemp(suffix=".json"); os.close(fd); self.addCleanup(os.remove, p)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        return p

    def test_the_counter_result_is_read_strictly(self):
        ok = self._write(json.dumps({"frames": 10, "score": 0.15, "counts": {"3": 2, "7": 1}}))
        self.assertEqual(parse_count_file(ok, [3, 7]), CountResult(10, {3: 2, 7: 1}))
        self.assertEqual(parse_count_file(self._write(json.dumps({"frames": 2, "counts": {"0": 2, "1": 1}})), None).counts, {0: 2, 1: 1})
        for bad in ("not json", "[]", json.dumps({"frames": 10}), json.dumps({"frames": 0, "counts": {}}), json.dumps({"frames": True, "counts": {}}),
                    json.dumps({"frames": 10, "counts": {"3": 2}}),                                   # the frame 7 that was asked for is missing
                    json.dumps({"frames": 10, "counts": {"3": 2, "7": 1, "8": 1}}),                   # more than asked
                    json.dumps({"frames": 10, "counts": {"3": 2, "x": 1}}), json.dumps({"frames": 10, "counts": {"3": -1, "7": 1}}),
                    json.dumps({"frames": 10, "counts": {"3": 2, "7": 99}}), json.dumps({"frames": 10, "counts": {"3": 2, "12": 1}}),
                    json.dumps({"frames": 10, "counts": {"3": True, "7": 1}}), json.dumps({"frames": 10, "counts": {"3": 2.5, "7": 1}})):
            with self.assertRaises(RepairError, msg=bad):
                parse_count_file(self._write(bad), [3, 7])
        with self.assertRaises(RepairError):
            parse_count_file(os.path.join(tempfile.gettempdir(), "no_such_count_file.json"), None)

    def test_probe_is_read_strictly_and_only_real_colour_tags_are_kept(self):
        tagged = json.dumps({"streams": [{"width": 768, "height": 1344, "r_frame_rate": "24/1", "color_space": "bt709", "color_range": "tv", "color_transfer": "bt709", "color_primaries": "bt709"}]})
        p = parse_probe(tagged)
        self.assertEqual((p.width, p.height, p.fps), (768, 1344, "24/1"))
        self.assertEqual(dict(p.tags), {"-colorspace": "bt709", "-color_range": "tv", "-color_trc": "bt709", "-color_primaries": "bt709"})
        untagged = parse_probe(json.dumps({"streams": [{"width": 720, "height": 1280, "r_frame_rate": "25/1", "color_space": "unknown", "color_range": "unspecified"}]}))
        self.assertEqual(untagged.tags, ())
        for bad in ("", "{}", json.dumps({"streams": []}), json.dumps({"streams": [{"width": 721, "height": 1280, "r_frame_rate": "24/1"}]}),
                    json.dumps({"streams": [{"width": 8, "height": 8, "r_frame_rate": "24/1"}]}), json.dumps({"streams": [{"width": 720, "height": 1280, "r_frame_rate": "0/0"}]}),
                    json.dumps({"streams": [{"width": 720, "height": 1280, "r_frame_rate": "abc"}]}), json.dumps({"streams": [{"width": "x", "height": 1280, "r_frame_rate": "24/1"}]})):
            with self.assertRaises(RepairError, msg=bad):
                parse_probe(bad)

    def test_the_colour_tags_are_also_given_to_x264_directly(self):
        p = parse_probe(json.dumps({"streams": [{"width": 768, "height": 1344, "r_frame_rate": "24/1", "color_space": "bt709", "color_range": "tv", "color_transfer": "bt709", "color_primaries": "bt709"}]}))
        self.assertEqual(x264_colour_params(p.tags), "colormatrix=bt709:colorprim=bt709:transfer=bt709")          # the range travels as -color_range
        self.assertEqual(x264_colour_params(()), "")
        self.assertEqual(x264_colour_params((("-color_trc", "gamma22"), ("-colorspace", "smpte170m"))), "colormatrix=smpte170m")   # a name x264 spells differently is left to ffmpeg and checked afterwards
        self.assertEqual(x264_colour_params((("-color_range", "tv"),)), "")

    def test_the_report_summary_is_small_and_log_safe(self):
        s = RepairReport("repaired", "", 3, (172,), (172,), (), "interpolated", 1.234).summary()
        self.assertEqual(s, {"status": "repaired", "candidates": 3, "bad": [172], "repaired": [172], "seconds": 1.23, "method": "interpolated"})
        s = RepairReport("skipped", "too many isolated frames", 9, tuple(range(40)), (), tuple(range(40))).summary()
        self.assertEqual((len(s["bad"]), len(s["left"]), s["reason"]), (12, 12, "too many isolated frames"))


# ---------------------------------------------------------------------------------------------------------------- the face counter command
class TestSubprocessCounter(unittest.TestCase):
    def _counter(self, doc=None, rc=0, boom=None):
        calls = []

        def ex(cmd, timeout, cwd):
            calls.append((cmd, timeout, cwd))
            if boom:
                raise boom
            if doc is not None:
                with open(cmd[cmd.index("--out") + 1], "w", encoding="utf-8") as fh:
                    json.dump(doc, fh)
            return subprocess.CompletedProcess(cmd, rc, "", "")
        return SubprocessFaceCounter("/opt/ffenv/bin/python", "/opt/mytrend/count_faces.py", "/opt/facefusion", "cuda", ex), calls

    def test_the_command_has_the_score_the_frames_and_the_provider_and_runs_in_the_facefusion_folder(self):
        c, calls = self._counter({"frames": 245, "counts": {"172": 1, "3": 2}})
        r = c.count("/w/render.mp4", 0.15, [172, 3, 172], 99.0)
        self.assertEqual(r, CountResult(245, {172: 1, 3: 2}))
        cmd, timeout, cwd = calls[0]
        self.assertEqual(cmd[:3], ["/opt/ffenv/bin/python", "/opt/mytrend/count_faces.py", "/w/render.mp4"])
        self.assertEqual((cmd[cmd.index("--score") + 1], cmd[cmd.index("--frames") + 1], cmd[cmd.index("--providers") + 1]), ("0.15", "3,172", "cuda"))
        self.assertEqual((timeout, cwd), (99.0, "/opt/facefusion"))

    def test_no_score_and_no_frames_leave_those_flags_out(self):
        c, calls = self._counter({"frames": 2, "counts": {"0": 2, "1": 2}})
        c.count("v.mp4", None, None, 10.0)
        self.assertNotIn("--score", calls[0][0]); self.assertNotIn("--frames", calls[0][0])

    def test_a_failure_or_a_timeout_or_a_missing_result_is_a_repair_error(self):
        for kw in ({"rc": 3}, {"boom": subprocess.TimeoutExpired("x", 1)}, {"doc": None}):
            c, _ = self._counter(**kw)
            with self.assertRaises(RepairError):
                c.count("v.mp4", 0.15, None, 10.0)

    def test_the_result_file_is_in_a_temporary_folder_that_is_removed(self):
        c, calls = self._counter({"frames": 1, "counts": {"0": 1}})
        c.count("v.mp4", None, None, 10.0)
        out = calls[0][0][calls[0][0].index("--out") + 1]
        self.assertFalse(os.path.exists(os.path.dirname(out)))


# ---------------------------------------------------------------------------------------------------------------- the decisions, with fakes
class MarkerCounter(FaceCounter):
    """Faces per video from a table; the repaired copy (its content is b'FIXED') gets its own table, so the check after the splice can pass or fail."""

    def __init__(self, tables, fixed=None, fail_on=None):
        self.tables, self.fixed, self.fail_on, self.calls = tables, fixed, fail_on, []

    def count(self, video, score, frames=None, timeout_s=150.0):
        self.calls.append((os.path.basename(video), score, None if frames is None else list(frames), timeout_s))
        if self.fail_on and len(self.calls) == self.fail_on:
            raise RepairError("the face counter failed (exit 1)")
        with open(video, "rb") as fh:
            body = fh.read()
        t = self.fixed if body == b"FIXED" and self.fixed is not None else self.tables[body]
        total, counts = t
        wanted = range(total) if frames is None else frames
        return CountResult(total, {k: counts.get(k, 2) for k in wanted})


class FakeSplicer:
    def __init__(self, write=b"FIXED", method="interpolated", boom=None):
        self.write, self.method, self.boom, self.calls, self.pads_seen = write, method, boom, [], []

    def probe(self, video):
        return Probe(720, 1280, "24/1", ())

    def splice(self, src, dst, total, fix, avoid, p, timeout_s, pads=()):
        self.calls.append((total, list(fix), list(avoid), timeout_s))
        self.pads_seen.append(list(pads))
        if self.boom:
            raise self.boom
        with open(dst, "wb") as fh:
            fh.write(self.write)
        return self.method


class TestRepairerDecisions(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="repair_test_"); self.addCleanup(shutil.rmtree, self.d, True)
        self.video = os.path.join(self.d, "render.mp4"); self.tpl = os.path.join(self.d, "tpl.mp4")
        for p, b in ((self.video, b"ORIGINAL"), (self.tpl, b"TEMPLATE")):
            with open(p, "wb") as fh:
                fh.write(b)

    def read(self):
        with open(self.video, "rb") as fh:
            return fh.read()

    def left_over(self):
        return [n for n in os.listdir(self.d) if n.startswith("repair_")]

    def rep(self, out_counts, tpl_counts=None, total=245, fixed=None, splicer=None, cfg=None, time_left=300.0, people=2, fail_on=None, clock=None):
        tables = {b"ORIGINAL": (total, out_counts), b"TEMPLATE": (total, tpl_counts or {})}
        counter = MarkerCounter(tables, fixed, fail_on)
        sp = splicer or FakeSplicer()
        kw = {"clock": clock} if clock else {}
        r = FrameRepairer(counter, cfg or CFG, sp, **kw).repair(self.video, self.tpl, people, 0.15, time_left)
        return r, counter, sp

    def test_a_clean_output_is_not_touched_and_the_template_is_not_even_counted(self):
        r, counter, sp = self.rep({})
        self.assertEqual((r.status, r.candidates), ("clean", 0)); self.assertEqual(len(counter.calls), 1); self.assertEqual(sp.calls, [])
        self.assertEqual(self.read(), b"ORIGINAL")

    def test_the_counter_gets_the_templates_detector_score(self):
        r, counter, _ = self.rep({})
        self.assertEqual(counter.calls[0][1], 0.15)

    def test_an_isolated_bad_frame_is_replaced_and_checked_again(self):
        r, counter, sp = self.rep({172: 1}, fixed=(245, {}))
        self.assertEqual((r.status, r.bad, r.repaired, r.left, r.method), ("repaired", (172,), (172,), (), "interpolated"))
        self.assertEqual(self.read(), b"FIXED"); self.assertEqual(self.left_over(), [])
        self.assertEqual(sp.calls[0][:3], (245, [172], [172]))
        names = [(c[0], c[2]) for c in counter.calls]                                             # output (all frames), template (candidate only), repaired file (fixed frame only)
        self.assertEqual((names[0], names[1]), (("render.mp4", None), ("tpl.mp4", [172])))
        self.assertEqual(names[2][1], [172]); self.assertTrue(names[2][0].startswith("repair_"))

    def test_pad_after_is_off_by_default_and_the_splicer_gets_no_pads(self):
        r, _, sp = self.rep({172: 1}, fixed=(245, {}))
        self.assertEqual((r.status, r.padded, sp.pads_seen), ("repaired", (), [[]]))
        self.assertNotIn("padded", r.summary())

    def test_with_pad_after_the_next_frame_is_replaced_with_it_and_counted_again(self):
        r, counter, sp = self.rep({172: 1}, fixed=(245, {}), cfg=RepairConfig(pad_after=1))
        self.assertEqual((r.status, r.bad, r.repaired, r.padded), ("repaired", (172,), (172,), (173,)))
        self.assertEqual(sp.pads_seen, [[172]]); self.assertEqual(r.summary()["padded"], [173])
        self.assertEqual(counter.calls[2][2], [172, 173])                                          # the repaired file is counted at both frames
        self.assertEqual(self.read(), b"FIXED")

    def test_a_padded_frame_that_loses_a_face_sends_the_original_back(self):
        r, _, _ = self.rep({172: 1}, fixed=(245, {173: 1}), cfg=RepairConfig(pad_after=1))        # 173 had two faces before the repair and has one after it
        self.assertEqual((r.status, r.reason, r.repaired, r.padded), ("reverted", "a padded frame lost a face", (), ()))
        self.assertEqual(self.read(), b"ORIGINAL"); self.assertEqual(self.left_over(), [])

    def test_a_padded_frame_that_already_had_one_face_may_keep_one_face(self):
        r, _, _ = self.rep({172: 1, 173: 1}, tpl_counts={173: 1}, fixed=(245, {173: 1}), cfg=RepairConfig(pad_after=1))      # the template has one face there too, so 173 is not bad
        self.assertEqual((r.status, r.repaired, r.padded), ("repaired", (172,), (173,)))

    def test_no_pad_when_a_neighbour_is_bad(self):
        r, _, sp = self.rep({172: 1, 174: 1}, fixed=(245, {}), cfg=RepairConfig(pad_after=1))      # 174 is the anchor k+2 of 172, and 172 is the context k-2 of 174
        self.assertEqual((r.status, r.repaired, r.padded, sp.pads_seen), ("repaired", (172, 174), (), [[]]))

    def test_no_pad_when_the_limit_is_used_up_by_the_bad_frames(self):
        r, _, sp = self.rep({172: 1}, fixed=(245, {}), cfg=RepairConfig(pad_after=1, max_frames=1))
        self.assertEqual((r.status, r.repaired, r.padded, sp.pads_seen), ("repaired", (172,), (), [[]]))

    def test_pads_that_the_splicer_could_not_build_are_not_reported(self):
        class Partial(FakeSplicer):
            padded_done = ()
        r, counter, _ = self.rep({172: 1}, fixed=(245, {}), cfg=RepairConfig(pad_after=1), splicer=Partial())
        self.assertEqual((r.status, r.padded), ("repaired", ())); self.assertEqual(counter.calls[2][2], [172])

    def test_the_repaired_file_keeps_the_originals_permissions(self):
        os.chmod(self.video, 0o640)
        self.rep({172: 1}, fixed=(245, {}))
        self.assertEqual(os.stat(self.video).st_mode & 0o777, 0o640 if os.name != "nt" else os.stat(self.video).st_mode & 0o777)

    def test_a_frame_where_the_template_also_has_fewer_faces_is_not_a_defect(self):
        r, _, sp = self.rep({50: 1, 51: 1}, {50: 1, 51: 1})
        self.assertEqual((r.status, r.candidates), ("clean", 2)); self.assertEqual(sp.calls, []); self.assertEqual(self.read(), b"ORIGINAL")

    def test_only_the_frames_where_the_output_has_fewer_faces_than_the_template_are_bad(self):
        r, _, sp = self.rep({50: 1, 172: 1}, {50: 1}, fixed=(245, {}))
        self.assertEqual((r.status, r.bad, r.repaired), ("repaired", (172,), (172,)))

    def test_a_run_of_bad_frames_and_an_edge_frame_are_left_alone(self):
        r, _, sp = self.rep({10: 1, 11: 1, 244: 1})
        self.assertEqual((r.status, r.reason, r.repaired, r.left), ("skipped", "no isolated frame", (), (10, 11, 244)))
        self.assertEqual((sp.calls, self.read()), ([], b"ORIGINAL"))

    def test_an_isolated_frame_is_repaired_even_when_a_run_stays_in_the_same_video(self):
        r, _, sp = self.rep({10: 1, 11: 1, 100: 1}, fixed=(245, {}))
        self.assertEqual((r.status, r.repaired, r.left), ("repaired", (100,), (10, 11)))
        self.assertEqual(sp.calls[0][2], [10, 11, 100])                                           # the bad frames are passed as "avoid": never used as context for the interpolation

    def test_too_many_suspicious_frames_means_a_systematic_problem_and_nothing_is_touched(self):
        r, counter, sp = self.rep({k: 1 for k in range(20, 40, 2)} | {k: 1 for k in range(60, 80, 2)})
        self.assertEqual((r.status, r.reason), ("skipped", "many frames with fewer faces")); self.assertEqual(len(counter.calls), 1); self.assertEqual(sp.calls, [])

    def test_more_isolated_frames_than_the_limit_repairs_none(self):
        r, _, sp = self.rep({10: 1, 20: 1, 30: 1, 40: 1})
        self.assertEqual((r.status, r.reason, r.repaired), ("skipped", "too many isolated frames", ()))
        self.assertEqual((sp.calls, self.read()), ([], b"ORIGINAL"))

    def test_a_template_with_a_different_number_of_frames_is_not_trusted(self):
        tables = {b"ORIGINAL": (245, {172: 1}), b"TEMPLATE": (240, {})}
        r = FrameRepairer(MarkerCounter(tables), CFG, FakeSplicer()).repair(self.video, self.tpl, 2, 0.15, 300.0)
        self.assertEqual((r.status, r.reason), ("skipped", "frame counts differ")); self.assertEqual(self.read(), b"ORIGINAL")

    def test_when_the_repaired_frame_still_has_fewer_faces_the_original_is_kept(self):
        r, _, _ = self.rep({172: 1}, fixed=(245, {172: 1}))
        self.assertEqual((r.status, r.reason, r.repaired), ("reverted", "repaired frame still has fewer faces", ()))
        self.assertEqual(self.read(), b"ORIGINAL"); self.assertEqual(self.left_over(), [])

    def test_when_the_repair_changed_the_number_of_frames_the_original_is_kept(self):
        r, _, _ = self.rep({172: 1}, fixed=(244, {}))
        self.assertEqual((r.status, r.reason), ("reverted", "frame count changed")); self.assertEqual(self.read(), b"ORIGINAL"); self.assertEqual(self.left_over(), [])

    def test_a_splice_error_returns_an_error_report_and_leaves_no_temporary_file(self):
        r, _, _ = self.rep({172: 1}, splicer=FakeSplicer(boom=RepairError("ffmpeg failed during the splice")))
        self.assertEqual((r.status, r.reason), ("error", "ffmpeg failed during the splice")); self.assertEqual(self.read(), b"ORIGINAL"); self.assertEqual(self.left_over(), [])

    def test_any_failure_of_the_counter_is_an_error_report_never_an_exception(self):
        for n in (1, 2, 3):
            self.setUp()
            r, _, _ = self.rep({172: 1}, fixed=(245, {}), fail_on=n)
            self.assertEqual(r.status, "error", n); self.assertEqual(self.read(), b"ORIGINAL", n); self.assertEqual(self.left_over(), [], n)

    def test_a_bug_inside_the_repair_is_contained(self):
        class Boom(FakeSplicer):
            def probe(self, video):
                raise ZeroDivisionError("bug")
        r, _, _ = self.rep({172: 1}, splicer=Boom())
        self.assertEqual((r.status, r.reason), ("error", "unexpected ZeroDivisionError")); self.assertEqual(self.read(), b"ORIGINAL"); self.assertEqual(self.left_over(), [])

    def test_not_enough_job_time_skips_without_counting_anything(self):
        r, counter, _ = self.rep({172: 1}, time_left=30.0)
        self.assertEqual((r.status, r.reason), ("skipped", "not enough time left")); self.assertEqual(counter.calls, [])

    def test_the_time_used_so_far_shrinks_what_each_step_may_use(self):
        t = [0.0]
        class Slow(MarkerCounter):
            def count(self, video, score, frames=None, timeout_s=150.0):
                t[0] += 120.0                                                                      # every count takes 120 s of the 200 s that are left
                return super().count(video, score, frames, timeout_s)
        tables = {b"ORIGINAL": (245, {172: 1}), b"TEMPLATE": (245, {})}
        counter = Slow(tables, (245, {}))
        r = FrameRepairer(counter, CFG, FakeSplicer(), clock=lambda: t[0]).repair(self.video, self.tpl, 2, 0.15, 200.0)
        self.assertEqual(r.status, "error"); self.assertEqual(r.reason, "ran out of time"); self.assertEqual(self.read(), b"ORIGINAL")
        self.assertLessEqual(counter.calls[0][3], 150.0)

    def test_no_people_means_nothing_to_check(self):
        r, counter, _ = self.rep({172: 1}, people=0)
        self.assertEqual((r.status, counter.calls), ("skipped", []))

    def test_a_single_person_template_is_covered_too(self):
        r, _, _ = self.rep({172: 0}, fixed=(245, {}), people=1)
        self.assertEqual((r.status, r.repaired), ("repaired", (172,)))


# ---------------------------------------------------------------------------------------------------------------- the real ffmpeg splice
def slurp(path):
    with open(path, "rb") as fh:
        return fh.read()


def have_ffmpeg():
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        return False
    try:
        out = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "minterpolate" in out


W, H, N, FPS = 160, 96, 24, 24
SIZE = W * H * 3 // 2


def synth_frames(blank=()):
    """Gray picture with a bright 12x12 square that moves 4 pixels per frame; the frames in `blank` have no square (that is the 'lost face')."""
    frames = []
    for i in range(N):
        y = bytearray([100]) * (W * H)
        if i not in blank:
            for row in range(40, 52):
                y[row * W + 4 * i: row * W + 4 * i + 12] = bytes([235]) * 12
        frames.append(bytes(y) + bytes([128]) * (W * H // 2))
    return frames


def encode(path, frames, tagged=True, audio=True):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", "%dx%d" % (W, H), "-framerate", str(FPS)]
    if tagged:
        cmd += ["-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]          # declare the raw input, or ffmpeg 9.1 converts the colours on the way into the encoder
    cmd += ["-i", "-"]
    if audio:
        cmd += ["-f", "lavfi", "-i", "sine=frequency=440:duration=1"]
    cmd += ["-c:v", "libx264", "-crf", "10", "-preset", "veryfast", "-pix_fmt", "yuv420p"]
    if tagged:
        cmd += ["-colorspace", "bt709", "-color_range", "tv", "-x264-params", "colorprim=bt709:transfer=bt709:colormatrix=bt709"]       # ffmpeg 9.1 drops -color_primaries/-color_trc for libx264
    if audio:
        cmd += ["-c:a", "aac", "-shortest"]
    cmd += [path]
    r = subprocess.run(cmd, input=b"".join(frames), capture_output=True, timeout=60)
    assert r.returncode == 0, r.stderr.decode(errors="replace")[-300:]


def decode_y(path):
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-map", "0:v:0", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-"], capture_output=True, timeout=60)
    assert r.returncode == 0
    data = r.stdout
    return [data[i * SIZE: i * SIZE + W * H] for i in range(len(data) // SIZE)]


class BrightnessCounter(FaceCounter):
    """A fake 'face finder' for the synthetic video: a frame has two faces when it contains the bright square, otherwise one."""

    def count(self, video, score, frames=None, timeout_s=150.0):
        ys = decode_y(video)
        wanted = range(len(ys)) if frames is None else frames
        return CountResult(len(ys), {k: (2 if max(ys[k]) > 180 else 1) for k in wanted})


def probe_json(path, stream):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", stream, "-show_entries", "stream=codec_name,nb_read_frames,r_frame_rate,color_space,color_range,color_transfer,color_primaries",
                        "-count_frames", "-of", "json", path], capture_output=True, text=True, timeout=60)
    return (json.loads(r.stdout).get("streams") or [{}])


@unittest.skipUnless(have_ffmpeg(), "ffmpeg with minterpolate is not available")
class TestRealSplice(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="repair_ff_"); self.addCleanup(shutil.rmtree, self.d, True)
        self.tpl = os.path.join(self.d, "tpl.mp4"); self.out = os.path.join(self.d, "render.mp4")
        encode(self.tpl, synth_frames(), tagged=False, audio=False)

    def run_repair(self, blank, **enc):
        encode(self.out, synth_frames(blank), **enc)
        before = decode_y(self.out)
        rep = FrameRepairer(BrightnessCounter(), CFG).repair(self.out, self.tpl, 2, 0.15, 300.0)
        return rep, before, decode_y(self.out)

    def test_a_lost_face_in_the_middle_of_the_clip_is_repaired_with_the_motion_compensated_middle_frame(self):
        rep, before, after = self.run_repair({10})
        self.assertEqual((rep.status, rep.bad, rep.repaired, rep.method), ("repaired", (10,), (10,), "interpolated"))
        self.assertEqual((len(before), len(after)), (N, N))                                        # the number of frames is unchanged
        self.assertLess(max(before[10]), 180); self.assertGreater(max(after[10]), 200)             # the square is back in frame 10 ...
        sq = lambda y: sum(1 for v in y if v > 180)
        self.assertGreater(sq(after[10]), 100); self.assertLess(sq(after[10]), 400)                # ... about the size of one square (144 pixels), not a double image of two
        xs = [x for x in range(W) if after[10][46 * W + x] > 180]
        self.assertTrue(xs and abs((min(xs) + max(xs)) / 2 - (4 * 10 + 5.5)) <= 6, xs)            # and about where it belongs (frames 9 and 11 average 4*10)

    def test_every_other_frame_is_nearly_unchanged(self):
        _, before, after = self.run_repair({10})
        for i in range(N):
            if i == 10:
                continue
            diff = sum(abs(a - b) for a, b in zip(before[i], after[i])) / (W * H)
            self.assertLess(diff, 0.5, "frame %d changed by %.2f" % (i, diff))                        # measured 0.000 here; it was exactly 1.0 (99 instead of 100) while the raw input was not tagged on ffmpeg 9.1

    def test_the_colour_tags_the_frame_rate_and_the_audio_are_kept(self):
        encode(self.out, synth_frames({10}))
        src = probe_json(self.out, "v:0")[0]
        self.assertEqual((src["color_space"], src["color_range"], src["color_transfer"], src["color_primaries"]), ("bt709", "tv", "bt709", "bt709"))   # the test source really has all four
        rep = FrameRepairer(BrightnessCounter(), CFG).repair(self.out, self.tpl, 2, 0.15, 300.0)
        self.assertEqual(rep.status, "repaired")
        v = probe_json(self.out, "v:0")[0]
        self.assertEqual((v["color_space"], v["color_range"], v["color_transfer"], v["color_primaries"]), ("bt709", "tv", "bt709", "bt709"))
        self.assertEqual((v["r_frame_rate"], v["nb_read_frames"], v["codec_name"]), ("24/1", str(N), "h264"))
        a = probe_json(self.out, "a:0")[0]
        self.assertEqual(a.get("codec_name"), "aac")

    def test_an_untagged_video_stays_untagged(self):
        encode(self.out, synth_frames({10}), tagged=False, audio=False)
        FrameRepairer(BrightnessCounter(), CFG).repair(self.out, self.tpl, 2, 0.15, 300.0)
        v = probe_json(self.out, "v:0")[0]
        self.assertIn(v.get("color_space", "unknown"), ("unknown", "unspecified")); self.assertEqual(probe_json(self.out, "a:0"), [{}])

    # -- pad_after on real video: frame 11 is "good" for the face counter (it has the square) but carries a grey smudge elsewhere in the picture, frame 10 has lost its square
    SMUDGE = (70, 76, 100, 120)

    def smudged(self, blank=(10,), at=(11,)):
        frames = synth_frames(blank)
        r0, r1, c0, c1 = self.SMUDGE
        for i in at:
            y = bytearray(frames[i][:W * H])
            for row in range(r0, r1):
                y[row * W + c0: row * W + c1] = bytes([235]) * (c1 - c0)
            frames[i] = bytes(y) + frames[i][W * H:]
        return frames

    def smudge_level(self, y):
        r0, r1, c0, c1 = self.SMUDGE
        return max(max(y[row * W + c0: row * W + c1]) for row in range(r0, r1))

    def test_pad_after_rebuilds_the_next_frame_from_the_good_frames_around_the_pair(self):
        encode(self.out, self.smudged(), audio=False)
        before = decode_y(self.out)
        self.assertGreater(self.smudge_level(before[11]), 200)
        rep = FrameRepairer(BrightnessCounter(), RepairConfig(pad_after=1)).repair(self.out, self.tpl, 2, 0.15, 300.0)
        after = decode_y(self.out)
        self.assertEqual((rep.status, rep.repaired, rep.padded, rep.method), ("repaired", (10,), (11,), "interpolated"))
        self.assertEqual(len(after), N)
        self.assertLess(self.smudge_level(after[11]), 150)                                           # the smudge of frame 11 is gone ...
        for k in (10, 11):                                                                           # ... both frames have the square, one third and two thirds of the way between frames 9 and 12
            xs = [x for x in range(W) if after[k][46 * W + x] > 180]
            self.assertTrue(xs and abs((min(xs) + max(xs)) / 2 - (4 * k + 5.5)) <= 6, (k, xs))
        for i in range(N):
            if i in (10, 11):
                continue
            diff = sum(abs(a - b) for a, b in zip(before[i], after[i])) / (W * H)
            self.assertLess(diff, 0.5, "frame %d changed by %.2f" % (i, diff))

    def test_without_pad_after_the_next_frame_is_left_exactly_as_today(self):
        encode(self.out, self.smudged(), audio=False)
        rep = FrameRepairer(BrightnessCounter(), CFG).repair(self.out, self.tpl, 2, 0.15, 300.0)
        after = decode_y(self.out)
        self.assertEqual((rep.status, rep.repaired, rep.padded), ("repaired", (10,), ()))
        self.assertGreater(self.smudge_level(after[11]), 200)                                        # the smudge stays: the default behaviour did not change

    def test_the_padded_clip_keeps_the_number_of_frames_the_colour_tags_and_the_audio(self):
        encode(self.out, self.smudged())
        FrameRepairer(BrightnessCounter(), RepairConfig(pad_after=1)).repair(self.out, self.tpl, 2, 0.15, 300.0)
        v = probe_json(self.out, "v:0")[0]
        self.assertEqual((v["color_space"], v["color_range"], v["color_transfer"], v["color_primaries"], v["nb_read_frames"]), ("bt709", "tv", "bt709", "bt709", str(N)))
        self.assertEqual(probe_json(self.out, "a:0")[0].get("codec_name"), "aac")

    def test_when_the_pair_cannot_be_built_the_bad_frame_is_repaired_alone(self):
        encode(self.out, self.smudged(), audio=False)
        class NoPair(FfmpegSplicer):
            def _interpolate_run(self, ctx, n, p):
                raise RepairError("the motion interpolation failed")
        rep = FrameRepairer(BrightnessCounter(), RepairConfig(pad_after=1), NoPair(RepairConfig(pad_after=1))).repair(self.out, self.tpl, 2, 0.15, 300.0)
        after = decode_y(self.out)
        self.assertEqual((rep.status, rep.repaired, rep.padded, rep.method), ("repaired", (10,), (), "interpolated"))      # frame 10 still got its single interpolation
        self.assertGreater(max(after[10]), 200); self.assertGreater(self.smudge_level(after[11]), 200)                      # and frame 11 is untouched

    def test_the_anchor_frames_must_come_back_out_of_the_interpolation(self):
        sp = FfmpegSplicer(CFG)
        good = synth_frames()
        p = Probe(W, H, "24/1", ())
        out = sp._interpolate_run([good[8], good[9], good[12], good[13]], 2, p)
        self.assertEqual(len(out), 2)
        self.assertTrue(sp._same(good[9], good[9])); self.assertFalse(sp._same(good[9], good[12])); self.assertFalse(sp._same(b"", b""))
        class Shifted(FfmpegSplicer):
            _same = staticmethod(lambda a, b: False)
        with self.assertRaises(RepairError) as cm:
            Shifted(CFG)._interpolate_run([good[8], good[9], good[12], good[13]], 2, p)
        self.assertIn("anchor", str(cm.exception))

    def test_a_frame_next_to_the_start_uses_the_plain_average(self):
        rep, _, after = self.run_repair({1})
        self.assertEqual((rep.status, rep.repaired, rep.method), ("repaired", (1,), "averaged"))
        self.assertGreater(max(after[1]), 200)

    def test_a_bad_frame_two_places_away_is_not_used_as_context_for_the_interpolation(self):
        rep, _, after = self.run_repair({10, 12})
        self.assertEqual((rep.status, rep.repaired, rep.method), ("repaired", (10, 12), "averaged"))   # each has the other as its k+2 / k-2, so both fall back to the average
        self.assertGreater(max(after[10]), 200); self.assertGreater(max(after[12]), 200)

    def test_a_clean_clip_is_not_touched_at_all(self):
        encode(self.out, synth_frames(), audio=False)
        before = os.stat(self.out).st_mtime_ns, slurp(self.out)
        rep = FrameRepairer(BrightnessCounter(), CFG).repair(self.out, self.tpl, 2, 0.15, 300.0)
        self.assertEqual(rep.status, "clean"); self.assertEqual((os.stat(self.out).st_mtime_ns, slurp(self.out)), before)

    def test_a_run_of_two_lost_frames_is_left_and_the_file_is_unchanged(self):
        encode(self.out, synth_frames({10, 11}), audio=False)
        raw = slurp(self.out)
        rep = FrameRepairer(BrightnessCounter(), CFG).repair(self.out, self.tpl, 2, 0.15, 300.0)
        self.assertEqual((rep.status, rep.left), ("skipped", (10, 11))); self.assertEqual(slurp(self.out), raw)

    def test_no_temporary_file_is_left_behind_on_success_or_failure(self):
        self.run_repair({10})
        self.assertEqual(sorted(os.listdir(self.d)), ["render.mp4", "tpl.mp4"])
        class Broken(FfmpegSplicer):
            def splice(self, *a, **k):
                raise RepairError("ffmpeg failed during the splice")
        encode(self.out, synth_frames({10}), audio=False)
        rep = FrameRepairer(BrightnessCounter(), CFG, Broken(CFG)).repair(self.out, self.tpl, 2, 0.15, 300.0)
        self.assertEqual(rep.status, "error"); self.assertEqual(sorted(os.listdir(self.d)), ["render.mp4", "tpl.mp4"])

    def test_a_decoder_that_has_fewer_frames_than_the_counter_saw_is_an_error_and_the_original_stays(self):
        encode(self.out, synth_frames({10}), audio=False)
        raw = slurp(self.out)
        class Liar(BrightnessCounter):
            calls = 0
            def count(self, video, score, frames=None, timeout_s=150.0):
                r = super().count(video, score, frames, timeout_s)
                Liar.calls += 1
                return CountResult(r.total + 3, r.counts) if Liar.calls <= 2 else r              # the output and the template both "have" 3 frames more than the file really has
        rep = FrameRepairer(Liar(), CFG).repair(self.out, self.tpl, 2, 0.15, 300.0)
        self.assertEqual((rep.status, rep.reason), ("error", "the decoder ended before frame %d" % N)); self.assertEqual(slurp(self.out), raw)
        self.assertEqual(sorted(os.listdir(self.d)), ["render.mp4", "tpl.mp4"])

    def test_a_splice_that_loses_colour_tags_is_thrown_away_and_the_original_stays(self):
        encode(self.out, synth_frames({10}), audio=False)
        raw = slurp(self.out)
        real = FfmpegSplicer(CFG)
        class Forgetful(FfmpegSplicer):
            def probe(self, video):
                p = real.probe(video)
                return p if os.path.basename(video) == "render.mp4" else Probe(p.width, p.height, p.fps, p.tags[:2])      # the new file "comes out" with only two of the four tags
        rep = FrameRepairer(BrightnessCounter(), CFG, Forgetful(CFG)).repair(self.out, self.tpl, 2, 0.15, 300.0)
        self.assertEqual((rep.status, rep.reason), ("error", "the splice changed the picture format"))
        self.assertEqual(slurp(self.out), raw); self.assertEqual(sorted(os.listdir(self.d)), ["render.mp4", "tpl.mp4"])


# ---------------------------------------------------------------------------------------------------------------- the worker hook
class Spy(FakeChecker):
    def __init__(self, order):
        super().__init__(True); self.order = order

    def check(self, template, template_path, output_path, job_id):
        self.order.append(("check", os.path.isfile(output_path)))
        super().check(template, template_path, output_path, job_id)


class FakeRepairer:
    def __init__(self, order, report=None, boom=None):
        self.order, self.report, self.boom, self.calls = order, report or RepairReport("repaired", "", 1, (7,), (7,), (), "interpolated", 0.4), boom, []

    def repair(self, video, template, people, detector_score, time_left_s):
        self.order.append(("repair", os.path.isfile(video)))
        self.calls.append((os.path.basename(video), os.path.isfile(template), people, detector_score, time_left_s))
        if self.boom:
            raise self.boom
        return self.report


def cost_lines(env):
    with open(env.costpath, encoding="utf-8") as fh:
        return [json.loads(l) for l in fh if l.strip()]


class TestWorkerHook(EnvTestCase):
    def setUp(self):
        super().setUp()
        self.order = []
        self.env.worker.checker = Spy(self.order)

    def test_the_repair_runs_after_the_render_and_before_the_output_check(self):
        rp = FakeRepairer(self.order); self.env.worker.repairer = rp
        r = self.env.submit(); o = self.env.worker.process_one()
        self.assertEqual((o.state, o.code), ("completed", None))
        self.assertEqual(self.order, [("repair", True), ("check", True)])
        name, tpl_ok, people, score, left = rp.calls[0]
        self.assertEqual((name, tpl_ok, people, score), ("render.mp4", True, 1, None))
        self.assertTrue(0 < left <= self.env.limits.job_timeout_s)

    def test_the_result_is_in_the_cost_log_and_the_stage_times(self):
        self.env.worker.repairer = FakeRepairer(self.order)
        self.env.submit(); self.env.worker.process_one()
        rec = cost_lines(self.env)[0]
        self.assertEqual(rec["frame_repair"]["status"], "repaired"); self.assertEqual(rec["frame_repair"]["repaired"], [7])
        self.assertIn("frame_repair", rec["stage_seconds"])

    def test_without_a_repairer_nothing_changes(self):
        self.assertIsNone(self.env.worker.repairer)
        self.env.submit(); o = self.env.worker.process_one()
        self.assertEqual(o.state, "completed"); self.assertEqual(self.order, [("check", True)])
        rec = cost_lines(self.env)[0]
        self.assertNotIn("frame_repair", rec); self.assertNotIn("frame_repair", rec["stage_seconds"])

    def test_a_repairer_that_raises_never_fails_the_job(self):
        self.env.worker.repairer = FakeRepairer(self.order, boom=RuntimeError("secret detail /srv/x"))
        self.env.submit(); o = self.env.worker.process_one()
        self.assertEqual((o.state, o.code), ("completed", None)); self.assertEqual(self.order, [("repair", True), ("check", True)])
        fr = cost_lines(self.env)[0]["frame_repair"]
        self.assertEqual(fr, {"status": "error", "reason": "unexpected RuntimeError"})            # the type only: never the message text

    def test_a_failed_output_check_still_fails_the_job_after_a_repair(self):
        self.env.worker.checker = FakeChecker(False); self.env.worker.repairer = FakeRepairer(self.order)
        self.env.submit(); o = self.env.worker.process_one()
        self.assertEqual(o.state, "failed")

    def test_the_log_line_carries_the_status_in_the_message_text(self):
        self.env.worker.repairer = FakeRepairer(self.order)
        self.env.submit()
        with self.assertLogs("worker", level="INFO") as cm:
            self.env.worker.process_one()
        self.assertTrue(any("frame repair status=repaired frames=[7]" in m for m in cm.output), cm.output)

    def test_the_log_line_names_the_padded_frames_only_when_there_are_some(self):
        self.env.worker.repairer = FakeRepairer(self.order, RepairReport("repaired", "", 1, (7,), (7,), (), "interpolated", 0.4, (8,)))
        self.env.submit()
        with self.assertLogs("worker", level="INFO") as cm:
            self.env.worker.process_one()
        self.assertTrue(any("frame repair status=repaired frames=[7] padded=[8]" in m for m in cm.output), cm.output)
        self.assertEqual(cost_lines(self.env)[0]["frame_repair"]["padded"], [8])


# ---------------------------------------------------------------------------------------------------------------- settings
class TestSettings(unittest.TestCase):
    def test_off_by_default_with_safe_defaults(self):
        c = config_from_env({})
        self.assertEqual((c["output_repair"], c["output_repair_max_frames"], c["count_faces_script"], c["count_faces_providers"]), (False, 3, "/opt/mytrend/count_faces.py", "cuda"))

    def test_the_flag_is_exactly_zero_or_one(self):
        self.assertTrue(config_from_env({"OUTPUT_REPAIR_FRAMES": "1"})["output_repair"])
        self.assertFalse(config_from_env({"OUTPUT_REPAIR_FRAMES": "0"})["output_repair"])
        self.assertFalse(config_from_env({"OUTPUT_REPAIR_FRAMES": ""})["output_repair"])
        for bad in ("true", "yes", "2"):
            with self.assertRaises(ValueError) as cm:
                config_from_env({"OUTPUT_REPAIR_FRAMES": bad})
            self.assertNotIn(bad + "'", str(cm.exception))

    def test_the_limits_are_bounded(self):
        self.assertEqual(config_from_env({"OUTPUT_REPAIR_MAX_FRAMES": "5"})["output_repair_max_frames"], 5)
        for bad in ("0", "6", "x"):
            with self.assertRaises(ValueError):
                config_from_env({"OUTPUT_REPAIR_MAX_FRAMES": bad})
        self.assertEqual(config_from_env({"COUNT_FACES_PROVIDERS": "cpu"})["count_faces_providers"], "cpu")
        with self.assertRaises(ValueError):
            config_from_env({"COUNT_FACES_PROVIDERS": "tensorrt"})

    def test_pad_after_is_off_by_default_and_only_read_when_the_repair_is_on(self):
        self.assertFalse(config_from_env({})["output_repair_pad_after"])
        self.assertFalse(config_from_env({"OUTPUT_REPAIR_PAD_AFTER": "1"})["output_repair_pad_after"])            # the repair itself is off: ignored
        self.assertFalse(config_from_env({"OUTPUT_REPAIR_PAD_AFTER": "garbage"})["output_repair_pad_after"])      # and not even read
        self.assertTrue(config_from_env({"OUTPUT_REPAIR_FRAMES": "1", "OUTPUT_REPAIR_PAD_AFTER": "1"})["output_repair_pad_after"])
        self.assertFalse(config_from_env({"OUTPUT_REPAIR_FRAMES": "1", "OUTPUT_REPAIR_PAD_AFTER": "0"})["output_repair_pad_after"])
        with self.assertRaises(ValueError) as cm:
            config_from_env({"OUTPUT_REPAIR_FRAMES": "1", "OUTPUT_REPAIR_PAD_AFTER": "yes"})
        self.assertIn("OUTPUT_REPAIR_PAD_AFTER", str(cm.exception)); self.assertNotIn("yes", str(cm.exception))

    def test_the_pad_option_reaches_the_repairer_and_is_off_without_it(self):
        self.assertEqual(self._components({"OUTPUT_REPAIR_FRAMES": "1", "OUTPUT_REPAIR_PAD_AFTER": "1"}).worker.repairer.cfg.pad_after, 1)
        self.assertEqual(self._components({"OUTPUT_REPAIR_FRAMES": "1"}).worker.repairer.cfg.pad_after, 0)

    def _components(self, env_vars, **over):
        d = tempfile.mkdtemp(prefix="wk_rp_"); self.addCleanup(shutil.rmtree, d, True); e = Env(); self.addCleanup(e.close)
        env = dict({"JOBS_DB_PATH": os.path.join(d, "j.sqlite"), "LOCAL_STORAGE_DIR": os.path.join(d, "s"), "WORK_DIR": os.path.join(d, "w"), "COST_LOG": os.path.join(d, "c.jsonl")}, **env_vars)
        cfg = config_from_env(env)
        return serverless.build_components(cfg, {}, registry=e.registry, runner=FakeRunner("ok"), checker=e.checker, finalizer=e.finalizer, decoder=e.worker.decoder,
                                           models=FakeModelPreflight(True), **over)

    def test_the_worker_has_no_repairer_unless_the_flag_is_on(self):
        self.assertIsNone(self._components({}).worker.repairer)

    def test_the_flag_builds_the_repairer_with_the_facefusion_counter_and_the_limit(self):
        w = self._components({"OUTPUT_REPAIR_FRAMES": "1", "OUTPUT_REPAIR_MAX_FRAMES": "2", "COUNT_FACES_PROVIDERS": "cpu"}).worker
        self.assertIsInstance(w.repairer, FrameRepairer)
        c = w.repairer.counter
        self.assertIsInstance(c, SubprocessFaceCounter)
        self.assertEqual((c.script, c.providers, w.repairer.cfg.max_frames), ("/opt/mytrend/count_faces.py", "cpu", 2))

    def test_an_explicit_repairer_wins(self):
        mine = object()
        self.assertIs(self._components({"OUTPUT_REPAIR_FRAMES": "1"}, repairer=mine).worker.repairer, mine)


# ---------------------------------------------------------------------------------------------------------------- scripts/count_faces.py (pure helpers)
class TestCountFacesHelpers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cf = load_count_faces()

    def test_frames_are_parsed_sorted_and_unique(self):
        self.assertEqual(self.cf.parse_frames("172, 3,3,7"), [3, 7, 172])
        self.assertIsNone(self.cf.parse_frames("")); self.assertIsNone(self.cf.parse_frames(None))

    def test_bad_frame_lists_are_errors_not_defaults(self):
        for bad in ("a", "1,,2", "-1", "1.5", "100000", "1;2"):
            with self.assertRaises(ValueError, msg=bad):
                self.cf.parse_frames(bad)

    def test_the_result_document_matches_what_the_repairer_reads(self):
        doc = self.cf.result_document(245, 0.15, {172: 1, 3: 2})
        self.assertEqual(doc, {"frames": 245, "score": 0.15, "counts": {"3": 2, "172": 1}})
        fd, p = tempfile.mkstemp(suffix=".json"); os.close(fd); self.addCleanup(os.remove, p)
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        self.assertEqual(parse_count_file(p, [3, 172]), CountResult(245, {3: 2, 172: 1}))

    def test_the_script_imports_without_opencv_or_facefusion(self):
        self.assertTrue(callable(self.cf.main))


if __name__ == "__main__":
    unittest.main()
