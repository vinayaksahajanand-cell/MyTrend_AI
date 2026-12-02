"""Tests for scripts/duo_cost.py (CPU only, dummy numbers).
usage: py -3.12 -W ignore -m unittest scripts.tests.test_duo_cost   (from the repo root)"""
import io
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, os.path.join(REPO, "scripts"))
import duo_cost  # noqa: E402

OK_ROW = "D1,P004_a.jpg+P005_b.jpg,duo.mp4,2026-12-02T10:20:00Z,2026-12-02T10:21:10Z,70.4,64.00,5242880,9100,97,0,OK,abc\n"
FAIL_ROW = "D1,P004_a.jpg+P005_b.jpg,duo.mp4,2026-12-02T10:20:00Z,2026-12-02T10:20:30Z,30.0,NA,0,9100,97,1,FAIL,NA\n"


class TestDuoCost(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="duo_cost_")
        self.addCleanup(shutil.rmtree, self.d, True)

    def m(self, row):
        p = os.path.join(self.d, "m.csv")
        open(p, "w", encoding="utf-8").write(row)
        return p

    def run_cost(self, row, *extra, csv_name="r.csv"):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = duo_cost.main(["--metrics", self.m(row), "--csv", os.path.join(self.d, csv_name), *extra])
        return rc, buf.getvalue()

    def test_a_successful_run_reports_both_costs_and_the_cap_check(self):
        rc, out = self.run_cost(OK_ROW, "--rate", "0.60", "--pod-start", "2026-12-02 10:15", "--pod-stop", "2026-12-02 10:31", "--pod-status", "Stopped", "--saved", "yes")
        self.assertEqual(rc, 0, out)
        self.assertIn("GPU WORK COMPLETED - COST REMINDER", out)
        self.assertIn("Average processing-only cost per video: $0.0107", out)          # 64 s / 3600 x 0.60
        self.assertIn("Total estimated compute cost: $0.1600", out)                   # 16 min / 60 x 0.60
        self.assertIn("WITHIN the $0.25 cap", out)
        self.assertIn("Successful videos: 1", out)
        self.assertIn("Failed videos: 0", out)
        self.assertIn("Files safely saved locally: Yes", out)
        self.assertIn("Pod status: Stopped", out)

    def test_a_long_session_is_reported_over_the_cap(self):
        rc, out = self.run_cost(OK_ROW, "--rate", "0.60", "--pod-start", "2026-12-02 10:00", "--pod-stop", "2026-12-02 10:30")
        self.assertEqual(rc, 0)
        self.assertIn("OVER the $0.25 cap", out)                                       # 30 min = $0.30

    def test_missing_pod_times_are_pending_never_invented(self):
        rc, out = self.run_cost(OK_ROW, "--rate", "0.60")
        self.assertEqual(rc, 0)
        self.assertIn("Pod running time: PENDING", out)
        self.assertIn("Total estimated compute cost: PENDING", out)
        self.assertIn("Average allocated compute cost per successful video: PENDING", out)
        self.assertIn("Files safely saved locally: No", out)

    def test_a_failed_run_counts_as_failed_and_has_no_per_video_allocated_cost(self):
        rc, out = self.run_cost(FAIL_ROW, "--rate", "0.60", "--pod-start", "2026-12-02 10:15", "--pod-stop", "2026-12-02 10:25")
        self.assertEqual(rc, 0)
        self.assertIn("Successful videos: 0", out)
        self.assertIn("Failed videos: 1", out)
        self.assertIn("n/a (no successful video)", out)
        self.assertIn("Average processing time per video: PENDING", out)

    def test_the_csv_is_written_new_and_never_overwritten(self):
        self.run_cost(OK_ROW, "--rate", "0.60")
        self.assertTrue(os.path.exists(os.path.join(self.d, "r.csv")))
        rc, out = self.run_cost(OK_ROW, "--rate", "0.60")
        self.assertEqual(rc, 2)
        self.assertIn("REFUSING", out)

    def test_bad_inputs_are_refused(self):
        self.assertEqual(self.run_cost(OK_ROW, "--rate", "0", csv_name="a.csv")[0], 2)
        self.assertEqual(self.run_cost(OK_ROW, "--rate", "0.6", "--pod-start", "x", "--pod-stop", "y", csv_name="b.csv")[0], 2)
        self.assertEqual(self.run_cost(OK_ROW, "--rate", "0.6", "--pod-start", "2026-12-02 10:30", "--pod-stop", "2026-12-02 10:00", csv_name="c.csv")[0], 2)
        self.assertEqual(self.run_cost("Q1,a,b\n", "--rate", "0.6", csv_name="d.csv")[0], 2)
        self.assertEqual(self.run_cost(OK_ROW.replace("D1,", "Q1,", 1), "--rate", "0.6", csv_name="e.csv")[0], 2)


if __name__ == "__main__":
    unittest.main()
