import os
import shutil
import sys
import tempfile
import time
import unittest
import unittest.mock

from worker.errors import Code
from worker.runner import (FaceFusionRunner, RunSpec, RunnerFailure, RunnerTimeout, build_facefusion_command, run_command_with_timeout)


def spec(d, mask="occlusion", timeout=5.0):
    return RunSpec("a" * 24, os.path.join(d, "source.jpg"), os.path.join(d, "tpl.mp4"), os.path.join(d, "out.mp4"), mask, timeout)


def touch(path, data=b"x"):
    with open(path, "wb") as fh:
        fh.write(data)


class TestCommand(unittest.TestCase):
    BASE = ["python", "facefusion.py", "headless-run", "-s", "S", "-t", "T", "-o", "O", "--processors", "face_swapper", "--face-swapper-model", "hyperswap_1a_256",
            "--face-swapper-pixel-boost", "512x512", "--face-selector-mode", "one", "--face-selector-order", "large-small", "--execution-providers", "cuda", "--output-video-encoder", "libx264",
            "--output-video-quality", "90"]

    def sp(self, mask): return RunSpec("j", "S", "T", "O", mask, 10)

    def test_occlusion_command_is_exactly_the_approved_pipeline(self):
        self.assertEqual(build_facefusion_command(self.sp("occlusion")), self.BASE + ["--face-mask-types", "box", "occlusion", "--face-occluder-model", "xseg_1"])

    def test_box_command_has_no_occlusion_or_occluder_flag(self):
        c = build_facefusion_command(self.sp("box")); self.assertEqual(c, self.BASE + ["--face-mask-types", "box"])
        self.assertNotIn("occlusion", c); self.assertNotIn("xseg_1", c)

    def test_nothing_unapproved_is_in_the_command(self):
        for mask in ("occlusion", "box"):
            c = " ".join(build_facefusion_command(self.sp(mask)))
            for forbidden in ("face_enhancer", "face-enhancer", "face-swapper-weight", "expression", "frame-enhancer", "download", "skip-download", "--open-browser"):
                self.assertNotIn(forbidden, c)

    def test_pixel_boost_512_is_always_enabled(self):
        """Owner requirement: Pixel Boost 512 is part of the standard rendering configuration for every mask, with the exact value, exactly once."""
        for mask in ("occlusion", "box"):
            c = build_facefusion_command(self.sp(mask))
            self.assertEqual(c.count("--face-swapper-pixel-boost"), 1)
            self.assertEqual(c[c.index("--face-swapper-pixel-boost") + 1], "512x512")

    def test_pixel_boost_cannot_be_switched_off_by_a_job_a_spec_or_the_environment(self):
        import inspect
        from worker import runner
        self.assertNotIn("pixel", " ".join(RunSpec.__dataclass_fields__).lower())                     # no per-job field
        with unittest.mock.patch.dict(os.environ, {"PIXEL_BOOST": "0", "FACEFUSION_PIXEL_BOOST": "0", "FACE_SWAPPER_PIXEL_BOOST": ""}):
            c = build_facefusion_command(self.sp("box"))
        self.assertEqual(c[c.index("--face-swapper-pixel-boost") + 1], "512x512")
        self.assertNotIn("environ", inspect.getsource(runner.build_facefusion_command))                # the builder does not read the environment
        self.assertEqual(runner.PIXEL_BOOST, "512x512")

    def test_command_is_a_list_and_survives_hostile_looking_paths_without_a_shell(self):
        c = build_facefusion_command(RunSpec("j", "/tmp/a b; rm -rf x.jpg", "/t/$(id).mp4", "/o/`x`.mp4", "box", 5)); self.assertIsInstance(c, list)
        self.assertIn("/tmp/a b; rm -rf x.jpg", c); self.assertIn("/t/$(id).mp4", c)

    def test_bad_mask_is_refused(self):
        with self.assertRaises(ValueError): build_facefusion_command(self.sp("enhancer"))

    def test_matches_the_pod_script_flags(self):
        repo = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        p = os.path.join(repo, "scripts", "pod_experiments", "run_movie.sh")
        if not os.path.isfile(p): self.skipTest("run_movie.sh not present")
        with open(p, encoding="utf-8") as fh: text = fh.read()
        for tok in ("--processors face_swapper", "--face-swapper-model hyperswap_1a_256", "--face-selector-mode one", "--face-selector-order large-small", "--execution-providers cuda",
                    "--output-video-encoder libx264", "--output-video-quality 90", "--face-mask-types box occlusion --face-occluder-model xseg_1", "--face-mask-types box)"):
            self.assertIn(tok, text, tok)


class TestFaceFusionRunner(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="wk_run_"); self.addCleanup(shutil.rmtree, self.d, True)
        touch(os.path.join(self.d, "source.jpg")); touch(os.path.join(self.d, "tpl.mp4"))

    def runner(self, rc=0, tail="", timed_out=False, write=True, calls=None):
        def exec_fn(cmd, cwd, timeout):
            if calls is not None: calls.append((cmd, cwd, timeout))
            if write: touch(os.path.join(self.d, "out.mp4"), b"video")
            return rc, tail, timed_out
        return FaceFusionRunner("/opt/facefusion", "python", exec_fn)

    def test_success_parses_processing_seconds_and_passes_cwd_and_timeout(self):
        calls = []; r = self.runner(0, "x\nprocessing succeeded in 47.29 seconds\n", calls=calls).run(spec(self.d, timeout=123))
        self.assertEqual(r.processing_seconds, 47.29); self.assertEqual(calls[0][1], "/opt/facefusion"); self.assertEqual(calls[0][2], 123)

    def test_success_without_a_time_line_still_succeeds(self):
        self.assertIsNone(self.runner(0, "done").run(spec(self.d)).processing_seconds)

    def test_nonzero_exit_is_runner_failed_and_partial_output_is_removed(self):
        with self.assertRaises(RunnerFailure) as cm: self.runner(1, "Traceback ...").run(spec(self.d))
        self.assertEqual(cm.exception.code, Code.RUNNER_FAILED); self.assertFalse(os.path.exists(os.path.join(self.d, "out.mp4")))

    def test_timeout_raises_and_removes_the_partial_file(self):
        with self.assertRaises(RunnerTimeout): self.runner(-9, "", timed_out=True).run(spec(self.d))
        self.assertFalse(os.path.exists(os.path.join(self.d, "out.mp4")))

    def test_no_face_markers_classify_the_failure(self):
        r = FaceFusionRunner("/x", "python", lambda c, w, t: (1, "ERROR No Face detected in source", False), no_face_markers=("no face detected",))
        with self.assertRaises(RunnerFailure) as cm: r.run(spec(self.d))
        self.assertEqual(cm.exception.code, Code.NO_FACE)

    def test_missing_inputs_and_existing_output_are_refused_without_running(self):
        calls = []; os.remove(os.path.join(self.d, "source.jpg"))
        with self.assertRaises(RunnerFailure) as cm: self.runner(calls=calls).run(spec(self.d))
        self.assertEqual(cm.exception.code, Code.INPUT_MISSING); self.assertEqual(calls, [])
        touch(os.path.join(self.d, "source.jpg")); touch(os.path.join(self.d, "out.mp4"))
        with self.assertRaises(RunnerFailure): self.runner(calls=calls).run(spec(self.d))
        self.assertEqual(calls, [])

    def test_exit_zero_without_an_output_file_is_output_invalid(self):
        with self.assertRaises(RunnerFailure) as cm: self.runner(0, "ok", write=False).run(spec(self.d))
        self.assertEqual(cm.exception.code, Code.OUTPUT_INVALID)


class TestRealProcessKill(unittest.TestCase):
    def test_a_normal_command_returns_its_exit_code_and_output(self):
        rc, tail, to = run_command_with_timeout([sys.executable, "-c", "print('hello'); raise SystemExit(3)"], None, 20)
        self.assertEqual((rc, to), (3, False)); self.assertIn("hello", tail)

    def test_a_hung_command_is_killed_at_the_timeout(self):
        t0 = time.time(); rc, tail, to = run_command_with_timeout([sys.executable, "-c", "import time; time.sleep(60)"], None, 1.0, grace_s=3)
        self.assertTrue(to); self.assertLess(time.time() - t0, 20)

    def test_output_is_bounded(self):
        rc, tail, to = run_command_with_timeout([sys.executable, "-c", "print('x' * 100000)"], None, 20); self.assertLessEqual(len(tail), 4001)

    @unittest.skipUnless(os.name == "posix", "process groups are POSIX; Windows uses taskkill /T")
    def test_children_of_the_command_are_killed_too(self):
        d = tempfile.mkdtemp(prefix="wk_kill_"); self.addCleanup(shutil.rmtree, d, True); pidf = os.path.join(d, "child.pid")
        code = ("import subprocess,sys,time\n"
                "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'])\n"
                "open(%r,'w').write(str(p.pid))\n"
                "time.sleep(60)\n") % pidf
        rc, tail, to = run_command_with_timeout([sys.executable, "-c", code], None, 2.0, grace_s=3); self.assertTrue(to)
        time.sleep(0.5); pid = int(open(pidf).read())
        with self.assertRaises(ProcessLookupError): os.kill(pid, 0)


if __name__ == "__main__":
    unittest.main()
