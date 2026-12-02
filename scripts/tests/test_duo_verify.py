"""Tests for scripts/duo_verify.py on SYNTHETIC clips (no face data). Real ffmpeg; skipped without it.
usage: py -3.12 -W ignore -m unittest scripts.tests.test_duo_verify   (from the repo root)"""
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, os.path.join(REPO, "scripts"))
import duo_verify  # noqa: E402

HAVE = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
LEFT = "drawbox=x=60:y=100:w=120:h=120:color=red@1:t=fill"      # "dancer 1 face" (left part)
RIGHT = "drawbox=x=460:y=100:w=120:h=120:color=blue@1:t=fill"   # "dancer 2 face" (right part)


def ff(*a):
    subprocess.run(["ffmpeg", "-v", "error", "-y"] + list(a), check=True)


@unittest.skipUnless(HAVE, "ffmpeg not installed")
class TestDuoVerify(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp(prefix="duo_vt_")
        p = lambda n: os.path.join(cls.d, n)  # noqa: E731
        enc = ["-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p"]
        ff("-f", "lavfi", "-i", "testsrc2=size=640x480:rate=10:duration=2", "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-shortest", *enc, "-c:a", "aac", p("template.mp4"))
        ff("-i", p("template.mp4"), "-vf", LEFT, *enc, "-c:a", "copy", p("pass1.mp4"))
        ff("-i", p("pass1.mp4"), "-vf", RIGHT, *enc, "-c:a", "copy", p("final.mp4"))
        ff("-i", p("template.mp4"), "-vf", LEFT + "," + RIGHT, *enc, "-c:a", "copy", p("pass1_leaky.mp4"))      # pass 1 changed BOTH dancers
        ff("-i", p("template.mp4"), *enc, "-c:a", "copy", p("pass1_noop.mp4"))                               # pass 1 changed nothing
        ff("-i", p("template.mp4"), "-vf", "scale=320:240," + LEFT.replace("x=60", "x=30"), *enc, "-c:a", "copy", p("small.mp4"))
        ff("-i", p("pass1.mp4"), "-vf", RIGHT, *enc, "-an", p("final_noaudio.mp4"))
        cls.p = staticmethod(p)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    def run_check(self, name, pass1="pass1.mp4", final="final.mp4", extra=()):
        out = os.path.join(self.d, "out_" + name)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = duo_verify.main(["--template", self.p("template.mp4"), "--pass1", self.p(pass1), "--final", self.p(final), "--out-dir", out, *extra])
        return rc, buf.getvalue(), out

    def test_a_correct_duo_passes_every_check_and_writes_the_three_outputs(self):
        rc, text, out = self.run_check("good")
        self.assertEqual(rc, 0, text)
        self.assertIn("ALL PASSED", text)
        self.assertEqual(sorted(os.listdir(out)), ["duo_regions.csv", "duo_review_sheet.png", "duo_verify.txt"])
        self.assertGreater(os.path.getsize(os.path.join(out, "duo_review_sheet.png")), 1000)
        self.assertGreater(len(open(os.path.join(out, "duo_regions.csv")).read().splitlines()), 10)       # a header and one line per frame

    def test_a_pass_1_that_also_changed_the_right_dancer_fails_step_1(self):
        rc, text, _ = self.run_check("leaky", pass1="pass1_leaky.mp4", final="final.mp4")
        self.assertEqual(rc, 1)
        self.assertRegex(text, r"FAIL  step 1 left the RIGHT part alone")
        self.assertIn("AT LEAST ONE FAILED", text)

    def test_a_pass_1_that_changed_nothing_fails_step_1(self):
        rc, text, _ = self.run_check("noop", pass1="pass1_noop.mp4", final="final.mp4")
        self.assertEqual(rc, 1)
        self.assertRegex(text, r"FAIL  step 1 \(photo 1\) changed the LEFT part")

    def test_a_final_that_equals_pass_1_fails_step_2(self):
        rc, text, _ = self.run_check("nostep2", pass1="pass1.mp4", final="pass1.mp4")
        self.assertEqual(rc, 1)
        self.assertRegex(text, r"FAIL  step 2 \(photo 2\) changed the RIGHT part")
        self.assertRegex(text, r"FAIL  overall")

    def test_a_final_of_another_size_fails_the_technical_checks(self):
        rc, text, _ = self.run_check("small", final="small.mp4")
        self.assertEqual(rc, 1)
        self.assertRegex(text, r"FAIL  final has the template's size")

    def test_a_final_that_lost_the_audio_is_reported(self):
        rc, text, _ = self.run_check("noaudio", final="final_noaudio.mp4")
        self.assertEqual(rc, 1)
        self.assertRegex(text, r"FAIL  audio of the template is kept")

    def test_a_missing_file_is_a_usage_error_and_an_existing_output_folder_is_never_overwritten(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = duo_verify.main(["--template", self.p("template.mp4"), "--pass1", self.p("nope.mp4"), "--final", self.p("final.mp4"), "--out-dir", os.path.join(self.d, "o_missing")])
        self.assertEqual(rc, 2)
        rc1, _, out = self.run_check("again")
        self.assertEqual(rc1, 0)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc2 = duo_verify.main(["--template", self.p("template.mp4"), "--pass1", self.p("pass1.mp4"), "--final", self.p("final.mp4"), "--out-dir", out])
        self.assertEqual(rc2, 2)
        self.assertIn("REFUSING", buf.getvalue())

    def test_relative_paths_work(self):
        old = os.getcwd()
        os.chdir(self.d)
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = duo_verify.main(["--template", "template.mp4", "--pass1", "pass1.mp4", "--final", "final.mp4", "--out-dir", "out_rel"])
        finally:
            os.chdir(old)
        self.assertEqual(rc, 0, buf.getvalue())
        self.assertTrue(os.path.exists(os.path.join(self.d, "out_rel", "duo_review_sheet.png")))

    def test_bad_numeric_options_are_refused(self):
        for extra in (["--split", "0.99"], ["--threshold", "0"], ["--ratio", "0.5"], ["--min-share", "0"]):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = duo_verify.main(["--template", self.p("template.mp4"), "--pass1", self.p("pass1.mp4"), "--final", self.p("final.mp4"), "--out-dir", os.path.join(self.d, "o_bad"), *extra])
            self.assertEqual(rc, 2, extra)


if __name__ == "__main__":
    unittest.main()
