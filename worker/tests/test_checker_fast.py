"""Fast output check (scripts/verify_swap.py --fast): same verdicts as the default mode with no duplicate decoding.

Real ffmpeg on tiny synthetic clips (skipped when ffmpeg/ffprobe are not installed) plus pure unit tests. The point of --fast is to drop the two `ffprobe -count_frames` passes
(each one decodes a whole video) while keeping every protection: the template is hash-verified and its frame count comes from the registry, and the OUTPUT's real decoded frame
count is taken from the comparison pass, which stops at the shorter input, so a truncated output can never be padded into a pass."""
import inspect
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest

from worker import serverless
from worker.checks import VerifySwapChecker
from worker.errors import Code, JobError

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SCRIPT = os.path.join(REPO, "scripts", "verify_swap.py")
sys.path.insert(0, os.path.join(REPO, "scripts"))
import verify_swap  # noqa: E402

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
N = 60


def ff(*args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def run_script(template, output, *extra):
    r = subprocess.run([sys.executable, "-I", SCRIPT, template, output, "--label", "x", *extra], capture_output=True, text=True)
    summary = [l for l in r.stdout.splitlines() if l.startswith("label=") or l.startswith("PROBLEM") or l.startswith("ERROR")]
    return r.returncode, summary, r.stdout


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe not installed")
class TestFastModeOnRealClips(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp(prefix="wk_fast_")
        P = lambda n: os.path.join(cls.d, n)  # noqa: E731
        cls.tpl, cls.good, cls.same, cls.short, cls.trunc, cls.other = P("t.mp4"), P("good.mp4"), P("same.mp4"), P("short.mp4"), P("trunc.mp4"), P("other.mp4")
        enc = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-movflags", "+faststart"]
        ff("-f", "lavfi", "-i", "testsrc2=size=160x284:rate=30", "-frames:v", str(N), *enc, "-g", "15", cls.tpl)
        ff("-i", cls.tpl, "-vf", "drawbox=x=30:y=60:w=100:h=120:color=red@1:t=fill", *enc, cls.good)       # a "swapped" output: a big change in every frame
        ff("-i", cls.tpl, "-c", "copy", cls.same)                                                          # an UNSWAPPED output: identical frames, change 0
        ff("-i", cls.good, "-frames:v", "40", *enc, cls.short)                                             # too few frames
        ff("-f", "lavfi", "-i", "testsrc2=size=176x304:rate=30", "-frames:v", str(N), *enc, cls.other)      # different resolution
        with open(cls.good, "rb") as fh:
            data = fh.read()
        with open(cls.trunc, "wb") as fh:                                                                  # header intact (faststart) but 40% of the media bytes are gone
            fh.write(data[:int(len(data) * 0.6)])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    def both(self, output, *extra_fast):
        slow = run_script(self.tpl, output)
        fast = run_script(self.tpl, output, "--fast", *extra_fast)
        return slow, fast

    def test_a_good_swap_passes_in_both_modes_with_identical_numbers(self):
        slow, fast = self.both(self.good, "--expect-frames", str(N))
        self.assertEqual((slow[0], fast[0]), (0, 0))
        self.assertEqual(slow[1], fast[1])                                                                  # the whole summary line is identical, number for number

    def test_an_unswapped_output_fails_in_both_modes_with_identical_numbers(self):
        slow, fast = self.both(self.same, "--expect-frames", str(N))
        self.assertEqual((slow[0], fast[0]), (1, 1))
        self.assertEqual(slow[1], fast[1])

    def test_too_few_frames_fail_in_both_modes(self):
        slow, fast = self.both(self.short, "--expect-frames", str(N))
        self.assertEqual((slow[0], fast[0]), (1, 1))
        self.assertTrue(any("frames differs" in l for l in fast[1]))

    def test_a_different_resolution_fails_in_both_modes(self):
        slow, fast = self.both(self.other)
        self.assertNotEqual(slow[0], 0)
        self.assertNotEqual(fast[0], 0)

    def test_a_truncated_output_is_never_padded_into_a_pass(self):
        """The header still says 60 frames but only about 36 decode. Padding the missing frames with a repeat of the last one would hide this; --fast stops at the
        shorter input, so the measured count differs from the header and the file is refused."""
        slow, fast = self.both(self.trunc, "--expect-frames", str(N))
        self.assertNotEqual(slow[0], 0, slow[2])
        self.assertNotEqual(fast[0], 0, fast[2])
        self.assertNotIn("status=PASS", fast[2])
        # The measured count must be the number of frames that REALLY decode, not a padded number that merely differs from the header by luck.
        real = int(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", self.trunc],
                                  capture_output=True, text=True).stdout.strip().splitlines()[0])
        self.assertLess(real, N)
        import re
        m = re.search(r"measured (\d+) frames but output has (\d+)", fast[2])
        self.assertIsNotNone(m, fast[2])
        self.assertEqual((int(m.group(1)), int(m.group(2))), (real, N))

    def test_a_template_with_an_unexpected_frame_count_is_refused(self):
        code, lines, out = run_script(self.tpl, self.good, "--fast", "--expect-frames", str(N + 1))
        self.assertEqual(code, 1)
        self.assertTrue(any("were expected" in l for l in lines), out)

    def test_the_default_mode_has_no_new_behaviour(self):
        code, lines, out = run_script(self.tpl, self.good)
        self.assertEqual(code, 0)
        self.assertNotIn("expected", out)


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe not installed")
class TestFrameTolerance(unittest.TestCase):
    """--frame-tolerance N: a frame count that is up to N frames MORE or FEWER than the template's is accepted; anything bigger, a different size, or a truncated file is still refused."""
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp(prefix="wk_tol_")
        P = lambda n: os.path.join(cls.d, n)  # noqa: E731
        enc = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-movflags", "+faststart"]
        box = "drawbox=x=30:y=60:w=100:h=120:color=red@1:t=fill"
        cls.tpl = P("t.mp4")
        ff("-f", "lavfi", "-i", "testsrc2=size=160x284:rate=30", "-frames:v", str(N), *enc, "-g", "15", cls.tpl)
        cls.out = {}
        for n in (45, 55, 68, 75):                                    # 15 fewer, 5 fewer, 8 more, 15 more than the template's 60
            cls.out[n] = P("o%d.mp4" % n)
            ff("-f", "lavfi", "-i", "testsrc2=size=160x284:rate=30", "-frames:v", str(n), "-vf", box, *enc, cls.out[n])
        cls.good = P("good.mp4")
        ff("-i", cls.tpl, "-vf", box, *enc, cls.good)
        cls.late = P("late.mp4")                                      # the same template but its video starts 2 frames late (start_time 0.067 s), as many edited clips do
        ff("-i", cls.tpl, "-output_ts_offset", "0.0667", *enc, cls.late)
        cls.other = P("other.mp4")
        ff("-f", "lavfi", "-i", "testsrc2=size=176x304:rate=30", "-frames:v", str(N), *enc, cls.other)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    def test_a_few_frames_fewer_or_more_pass_only_with_the_tolerance(self):
        for n in (55, 68):
            self.assertEqual(run_script(self.tpl, self.out[n], "--fast", "--expect-frames", str(N))[0], 1, n)                          # exact by default
            code, lines, text = run_script(self.tpl, self.out[n], "--fast", "--expect-frames", str(N), "--frame-tolerance", "10")
            self.assertEqual(code, 0, text)
            code, lines, text = run_script(self.tpl, self.out[n], "--frame-tolerance", "10")                                          # and in the default (slow) mode
            self.assertEqual(code, 0, text)

    def test_more_than_the_tolerance_is_still_refused(self):
        for n in (45, 75):
            code, lines, text = run_script(self.tpl, self.out[n], "--fast", "--expect-frames", str(N), "--frame-tolerance", "10")
            self.assertEqual(code, 1, text)
            self.assertTrue(any("frames differs" in l for l in lines), text)
        self.assertEqual(run_script(self.tpl, self.out[45], "--fast", "--frame-tolerance", "20")[0], 0)                                # a bigger tolerance accepts it

    def test_the_size_must_still_match_with_the_tolerance(self):
        code, lines, text = run_script(self.tpl, self.other, "--fast", "--frame-tolerance", "10")
        self.assertNotEqual(code, 0)

    def test_the_registry_frame_count_may_be_a_few_frames_off_but_not_many(self):
        self.assertEqual(run_script(self.tpl, self.good, "--fast", "--expect-frames", str(N + 8), "--frame-tolerance", "10")[0], 0)
        self.assertEqual(run_script(self.tpl, self.good, "--fast", "--expect-frames", str(N + 20), "--frame-tolerance", "10")[0], 1)

    def test_a_template_that_starts_late_is_not_measured_as_having_extra_frames(self):
        """Without rebasing the timestamps the comparison graph held the first frame and measured 2 frames more than the files have ("measured 62 frames but output has 60")."""
        code, lines, text = run_script(self.late, self.good)
        self.assertEqual(code, 0, text)
        self.assertFalse(any("measured" in l for l in lines), text)

    def test_a_truncated_output_is_refused_even_with_the_tolerance(self):
        trunc = os.path.join(self.d, "trunc.mp4")
        with open(self.good, "rb") as fh:
            data = fh.read()
        with open(trunc, "wb") as fh:
            fh.write(data[:int(len(data) * 0.6)])
        code, lines, text = run_script(self.tpl, trunc, "--fast", "--expect-frames", str(N), "--frame-tolerance", "10")
        self.assertNotEqual(code, 0, text)
        self.assertNotIn("status=PASS", text)

    def test_an_unswapped_output_is_still_refused_with_the_tolerance(self):
        code, lines, text = run_script(self.tpl, self.tpl, "--fast", "--expect-frames", str(N), "--frame-tolerance", "10")
        self.assertEqual(code, 1, text)


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe not installed")
class TestUnswappedLimits(unittest.TestCase):
    """--max-unswapped-share / --max-unswapped-run: a duo scene where a person turns their back (HUG frames 98-114) has frames that cannot be swapped. Without a face map those frames
    used to fail a good render (more than 5% unchanged, or 15 in a row). The worker now passes looser limits; a render that never swapped anything must still fail."""
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp(prefix="wk_uns_")
        P = lambda n: os.path.join(cls.d, n)  # noqa: E731
        enc = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-movflags", "+faststart"]
        lossless = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-qp", "0", "-movflags", "+faststart"]      # a lossless copy of a frame is identical to the template's, so "unchanged" means exactly 0
        box = "drawbox=x=30:y=60:w=100:h=120:color=red@1:t=fill:enable="
        cls.tpl = P("t.mp4")
        ff("-f", "lavfi", "-i", "testsrc2=size=160x284:rate=30", "-frames:v", str(N), *enc, "-g", "15", cls.tpl)
        cls.run7, cls.spread10 = P("run7.mp4"), P("spread10.mp4")
        ff("-i", cls.tpl, "-vf", box + "not(between(n\\,20\\,26))", *lossless, cls.run7)          # 7 frames in a row left as the template (11.7%, a run of 7)
        ff("-i", cls.tpl, "-vf", box + "not(eq(mod(n\\,6)\\,3))", *lossless, cls.spread10)       # 10 single frames left as the template (16.7%, runs of 1)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    def check(self, out, *limits):
        return run_script(self.tpl, out, "--fast", "--expect-frames", str(N), "--frame-tolerance", "10", *limits)

    def test_the_default_limits_are_unchanged_and_refuse_a_few_unswapped_frames(self):
        code, lines, text = self.check(self.run7)
        self.assertEqual(code, 1, text)
        self.assertIn("limits=share<=5.0%,run<=15", text)

    def test_looser_limits_accept_a_short_stretch_with_no_face_to_swap(self):
        code, lines, text = self.check(self.run7, "--max-unswapped-share", "0.15", "--max-unswapped-run", "48")
        self.assertEqual(code, 0, text)
        self.assertIn("status=PASS", text)
        self.assertIn("limits=share<=15.0%,run<=48", text)

    def test_the_share_limit_still_refuses_when_too_much_is_unchanged(self):
        self.assertEqual(self.check(self.spread10, "--max-unswapped-share", "0.15", "--max-unswapped-run", "48")[0], 1)       # 16.7% > 15%
        self.assertEqual(self.check(self.spread10, "--max-unswapped-share", "0.2", "--max-unswapped-run", "48")[0], 0)

    def test_the_run_limit_still_refuses_a_long_stretch(self):
        self.assertEqual(self.check(self.run7, "--max-unswapped-share", "0.5", "--max-unswapped-run", "5")[0], 1)
        self.assertEqual(self.check(self.run7, "--max-unswapped-share", "0.5", "--max-unswapped-run", "7")[0], 0)

    def test_a_render_that_never_swapped_anything_still_fails_with_the_worker_limits(self):
        code, lines, text = self.check(self.tpl, "--max-unswapped-share", "0.15", "--max-unswapped-run", "48")
        self.assertEqual(code, 1, text)
        self.assertIn("status=FAIL", text)

    def test_a_structure_problem_is_still_refused_with_the_looser_limits(self):
        other = os.path.join(self.d, "other.mp4")
        ff("-f", "lavfi", "-i", "testsrc2=size=176x304:rate=30", "-frames:v", str(N), "-c:v", "libx264", "-pix_fmt", "yuv420p", other)
        code, lines, text = self.check(other, "--max-unswapped-share", "0.5", "--max-unswapped-run", "120")
        self.assertNotEqual(code, 0, text)                      # the comparison cannot even run on two sizes: refused, never a pass
        self.assertNotIn("status=PASS", text)

    def test_nonsense_limits_are_rejected_by_the_script(self):
        self.assertEqual(self.check(self.run7, "--max-unswapped-share", "2")[0], 2)
        self.assertEqual(self.check(self.run7, "--max-unswapped-run", "-1")[0], 2)


class TestProbe(unittest.TestCase):
    def fake_run(self, answers, seen):
        def run(cmd, **kw):
            seen.append(list(cmd))
            return types.SimpleNamespace(returncode=0, stdout=json.dumps(answers[len(seen) - 1]), stderr="")
        return run

    STREAM = {"width": 160, "height": 284, "r_frame_rate": "30/1"}

    def test_fast_probe_reads_the_header_and_never_decodes(self):
        seen = []
        ans = [{"streams": [dict(self.STREAM, nb_frames="60")], "format": {"duration": "2.0"}}]
        real = verify_swap.subprocess.run
        verify_swap.subprocess.run = self.fake_run(ans, seen)
        try:
            p = verify_swap.probe("x.mp4", count_frames=False)
        finally:
            verify_swap.subprocess.run = real
        self.assertEqual(p["frames"], 60)
        self.assertEqual(len(seen), 1)
        self.assertNotIn("-count_frames", seen[0])

    def test_default_probe_still_counts_by_decoding(self):
        seen = []
        ans = [{"streams": [dict(self.STREAM, nb_read_frames="60")], "format": {"duration": "2.0"}}]
        real = verify_swap.subprocess.run
        verify_swap.subprocess.run = self.fake_run(ans, seen)
        try:
            p = verify_swap.probe("x.mp4")
        finally:
            verify_swap.subprocess.run = real
        self.assertEqual(p["frames"], 60)
        self.assertIn("-count_frames", seen[0])

    def test_a_header_without_a_frame_count_falls_back_to_counting(self):
        seen = []
        ans = [{"streams": [dict(self.STREAM, nb_frames="N/A")], "format": {"duration": "2.0"}},
               {"streams": [dict(self.STREAM, nb_read_frames="57")], "format": {"duration": "2.0"}}]
        real = verify_swap.subprocess.run
        verify_swap.subprocess.run = self.fake_run(ans, seen)
        try:
            p = verify_swap.probe("x.mkv", count_frames=False)
        finally:
            verify_swap.subprocess.run = real
        self.assertEqual(p["frames"], 57)
        self.assertEqual(len(seen), 2)
        self.assertNotIn("-count_frames", seen[0])
        self.assertIn("-count_frames", seen[1])


class TestCheckerClass(unittest.TestCase):
    T = types.SimpleNamespace(id="m3", frames=138, face_map=None)

    def res(self, rc, out="", err=""):
        return types.SimpleNamespace(returncode=rc, stdout=out, stderr=err)

    def test_default_command_is_unchanged_and_fast_adds_the_tolerance_flags(self):
        self.assertEqual(VerifySwapChecker("s.py", "python").command("t", "o", "j", None, 138), ["python", "-I", "s.py", "t", "o", "--label", "j"])
        self.assertEqual(VerifySwapChecker("s.py", "python", fast=True).command("t", "o", "j", "map.json", 138),
                         ["python", "-I", "s.py", "t", "o", "--label", "j", "--face-map", "map.json", "--fast", "--frame-tolerance", "10", "--expect-frames", "138"])
        self.assertEqual(VerifySwapChecker("s.py", "python", fast=True, frame_tolerance=4).command("t", "o", "j", None, 138)[-4:], ["--frame-tolerance", "4", "--expect-frames", "138"])
        # tolerance 0 or the legacy flag set: only the options the older script knows
        self.assertEqual(VerifySwapChecker("s.py", "python", fast=True, frame_tolerance=0).command("t", "o", "j", None, 138)[-4:], ["--allow-extra-frames", "3", "--expect-frames", "138"])
        self.assertEqual(VerifySwapChecker("s.py", "python", fast=True).command("t", "o", "j", None, 138, legacy=True)[-4:], ["--allow-extra-frames", "3", "--expect-frames", "138"])

    def test_check_passes_the_registry_frame_count_to_the_script(self):
        calls = []
        chk = VerifySwapChecker("s.py", fast=True, exec_fn=lambda c, t: calls.append(c) or self.res(0, "PASS"))
        chk.check(self.T, "t", "o", "j")
        self.assertEqual(calls[0][-4:], ["--frame-tolerance", "10", "--expect-frames", "138"])

    def test_an_old_script_that_does_not_know_fast_is_run_the_original_way(self):
        calls = []
        def ex(c, t):
            calls.append(c)
            return self.res(2, "", "verify_swap.py: error: unrecognized arguments: --fast --expect-frames 138") if "--fast" in c else self.res(0, "PASS")
        VerifySwapChecker("s.py", fast=True, exec_fn=ex).check(self.T, "t", "o", "j")
        self.assertEqual(len(calls), 3)                      # the new options, then the older ones, then the original way
        self.assertNotIn("--fast", calls[2])

    def test_a_script_that_knows_fast_but_not_the_tolerance_flag_gets_the_options_it_knows(self):
        """The deployed image shipped a verify_swap.py that has --fast but not --frame-tolerance / --allow-extra-frames: three tries, each with fewer new options."""
        calls = []
        def ex(c, t):
            calls.append(c)
            bad = [f for f in ("--frame-tolerance", "--allow-extra-frames") if f in c]
            return self.res(2, "", "error: unrecognized arguments: " + " ".join(bad)) if bad else self.res(0, "PASS")
        VerifySwapChecker("s.py", fast=True, exec_fn=ex).check(self.T, "t", "o", "j")
        self.assertEqual(len(calls), 3)
        self.assertIn("--frame-tolerance", calls[0]); self.assertIn("--allow-extra-frames", calls[1]); self.assertNotIn("--fast", calls[2])

    def test_the_tolerance_is_one_setting_for_the_output_check_and_the_label_check(self):
        src = inspect.getsource(serverless)
        self.assertIn("OUTPUT_FRAME_TOLERANCE", src)
        self.assertIn("frame_tolerance=cfg.get(\"frame_tolerance\", 10)", src)
        self.assertIn("max_extra_frames=cfg.get(\"frame_tolerance\", 10), max_fewer_frames=cfg.get(\"frame_tolerance\", 10)", src)

    def test_a_real_script_error_or_fail_is_not_retried_and_is_not_a_pass(self):
        for rc, err in ((2, "ERROR: ffmpeg failed"), (1, "")):
            calls = []
            chk = VerifySwapChecker("s.py", fast=True, exec_fn=lambda c, t, rc=rc, err=err: calls.append(c) or self.res(rc, "FAIL", err))
            with self.assertRaises(JobError) as cm:
                chk.check(self.T, "t", "o", "j")
            self.assertEqual(cm.exception.code, Code.OUTPUT_INVALID)
            self.assertEqual(len(calls), 1)

    def test_a_refused_output_carries_a_short_log_safe_reason(self):
        out = ("label=j status=FAIL mode=all-frames (no face map) frames=243 counted=243 excluded_no_face=0 unswapped_face_frames=40 (16.5%) longest_unswapped_run=52 (starts frame 98) "
               "mean_changed=1.1993% limits=share<=15.0%,run<=48\nPROBLEM: frames differs: template 243 vs output 270\nPROBLEM: fps differs: 24.000 vs 25.000\n")
        chk = VerifySwapChecker("s.py", fast=True, exec_fn=lambda c, t: self.res(1, out))
        with self.assertRaises(JobError) as cm:
            chk.check(self.T, "t", "o", "j")
        self.assertEqual(cm.exception.code, Code.OUTPUT_INVALID)
        self.assertEqual(cm.exception.reason, "unswapped 40 of 243 frames (16.5%), longest run 52 from frame 98, limits 15.0% and 48 in a row; frame count differs (template 243, output 270); fps differs (template 24.000, output 25.000)")

    def test_the_reason_never_copies_free_text(self):
        from worker.checks import check_reason
        out = "ERROR: ffmpeg failed: /home/me/secret.mp4 on host gpu-7\nPROBLEM: frames differs: template /etc/passwd vs output 3\nPROBLEM: whatever C:\\x\n"
        self.assertEqual(check_reason(out), "")
        chk = VerifySwapChecker("s.py", fast=True, exec_fn=lambda c, t: self.res(2, out))
        with self.assertRaises(JobError) as cm:
            chk.check(self.T, "t", "o", "j")
        self.assertEqual(cm.exception.reason, "output check failed (exit 2)")
        self.assertIn("secret.mp4", cm.exception.detail)                  # the full text still goes to the job row, as before

    def test_a_check_timeout_has_a_fixed_reason(self):
        def boom(c, t):
            raise subprocess.TimeoutExpired(c, t)
        with self.assertRaises(JobError) as cm:
            VerifySwapChecker("s.py", fast=True, exec_fn=boom).check(self.T, "t", "o", "j")
        self.assertEqual(cm.exception.reason, "output check timed out")

    def test_the_production_worker_builds_the_fast_checker(self):
        self.assertIn("fast=True", inspect.getsource(serverless.build_components))

    def test_the_unswapped_limits_are_sent_only_when_set_and_never_to_an_older_script(self):
        chk = VerifySwapChecker("s.py", "python", fast=True, max_unswapped_share=0.15, max_unswapped_run=48)
        self.assertEqual(chk.command("t", "o", "j", None, 138)[-4:], ["--max-unswapped-share", "0.15", "--max-unswapped-run", "48"])
        self.assertNotIn("--max-unswapped-share", chk.command("t", "o", "j", None, 138, legacy=True))
        self.assertNotIn("--max-unswapped-run", chk.command("t", "o", "j", None, 138, fast=False, legacy=True))
        self.assertNotIn("--max-unswapped-share", VerifySwapChecker("s.py", "python", fast=True).command("t", "o", "j", None, 138))      # not set: the script's own limits
        self.assertNotIn("--max-unswapped-share", VerifySwapChecker("s.py", "python").command("t", "o", "j", None, 138))

    def test_a_script_that_does_not_know_the_limits_is_still_run_with_the_options_it_knows(self):
        calls = []
        def ex(c, t):
            calls.append(c)
            bad = [f for f in ("--max-unswapped-share", "--max-unswapped-run") if f in c]
            return self.res(2, "", "error: unrecognized arguments: " + " ".join(bad)) if bad else self.res(0, "PASS")
        VerifySwapChecker("s.py", fast=True, max_unswapped_share=0.15, max_unswapped_run=48, exec_fn=ex).check(self.T, "t", "o", "j")
        self.assertEqual(len(calls), 2)
        self.assertIn("--max-unswapped-run", calls[0]); self.assertNotIn("--max-unswapped-run", calls[1]); self.assertIn("--allow-extra-frames", calls[1])

    def test_the_worker_config_has_the_unswapped_limits_with_safe_ranges(self):
        env = {"STORAGE_BACKEND": "local"}
        cfg = serverless.config_from_env(env)
        self.assertEqual((cfg["max_unswapped_pct"], cfg["max_unswapped_run"]), (15.0, 48))
        cfg = serverless.config_from_env({**env, "OUTPUT_MAX_UNSWAPPED_PCT": "20", "OUTPUT_MAX_UNSWAPPED_RUN": "60"})
        self.assertEqual((cfg["max_unswapped_pct"], cfg["max_unswapped_run"]), (20.0, 60))
        for k, v in (("OUTPUT_MAX_UNSWAPPED_PCT", "0"), ("OUTPUT_MAX_UNSWAPPED_PCT", "80"), ("OUTPUT_MAX_UNSWAPPED_RUN", "0"), ("OUTPUT_MAX_UNSWAPPED_RUN", "500")):
            with self.assertRaises(ValueError):
                serverless.config_from_env({**env, k: v})
        src = inspect.getsource(serverless.build_components)
        self.assertIn("max_unswapped_share=cfg.get(\"max_unswapped_pct\", 15.0) / 100.0", src)


if __name__ == "__main__":
    unittest.main()


class TestExtraFrameTolerance(unittest.TestCase):
    """The pure rule: an output may have up to N frames MORE than the template (a 24 fps re-encode adds one or two), never fewer."""
    def test_rule(self):
        ok = lambda t, o, n, extra: (t == o) or (0 < o - t <= extra)
        self.assertTrue(ok(211, 213, 0, 3)); self.assertFalse(ok(211, 213, 0, 0)); self.assertFalse(ok(211, 215, 0, 3)); self.assertFalse(ok(211, 209, 0, 3))
