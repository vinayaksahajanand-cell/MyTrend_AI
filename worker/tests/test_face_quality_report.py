"""scripts/face_quality_report.py (numpy + onnxruntime venv, ffmpeg). Skipped when the dedicated venv is absent. The pure functions run in the venv through a subprocess; the real-video sanity check runs
only when the prepared solo template and the first real-test result exist on this PC (a template compared with itself must read exactly 1.00 and CLOSE)."""
import os
import subprocess
import unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
VENV = os.path.join(REPO, ".venv_identity", "Scripts", "python.exe")
if not os.path.isfile(VENV):
    VENV = os.path.join(REPO, ".venv_identity", "bin", "python")
SCRIPT = os.path.join(REPO, "scripts", "face_quality_report.py")
TEMPLATE = os.path.join(REPO, "out", "pod_session", "templates", "drishyam_solo_01_s1_labelled.mp4")
RESULT = os.path.join(REPO, "out", "pod_session", "results", "solo_drishyam_solo_01.mp4")
SNIPPET = r'''
import sys
sys.path.insert(0, %r)
import numpy as np
import face_quality_report as f
assert f.verdict(1.0, 1.00) == "CLOSE" and f.verdict(0.97, 0.88) == "SOFT" and f.verdict(1.0, 0.92) == "CLOSE"
assert f.verdict(1.2, 1.0) == "OVER-SHARP" and f.verdict(1.0, 1.2) == "OVER-SHARP" and f.verdict(1.10, 1.15) == "CLOSE"
flat = np.full((40, 40), 100.0); noisy = np.random.RandomState(1).randint(0, 255, (40, 40)).astype(np.float64)
assert f.edge_energy(flat) == 0 and f.lap_var(flat) == 0 and f.edge_energy(noisy) > 10 and f.lap_var(noisy) > 100
rows = [dict(frame=i, face_w=300, face_h=400, edge=0.9, detail=0.8 + i / 100, background=1.0) for i in range(3)]
s = f.summarise("x", rows)
assert s["frames"] == 3 and abs(s["detail"] - 0.81) < 1e-9 and s["detail_min"] == 0.8 and s["verdict"] == "SOFT"
assert f.summarise("none", [])["verdict"] == "NO FACE FOUND"
print("OK")
''' % os.path.join(REPO, "scripts")


@unittest.skipUnless(os.path.isfile(VENV), "the dedicated .venv_identity is not present")
class TestFaceQualityReport(unittest.TestCase):
    def test_pure_functions_and_verdict_thresholds(self):
        r = subprocess.run([VENV, "-c", SNIPPET], capture_output=True, text=True, timeout=120)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "OK"), r.stderr[-500:])

    def test_bad_usage_is_refused_before_any_work(self):
        r = subprocess.run([VENV, "-I", SCRIPT, "--template", os.path.join(REPO, "nope.mp4"), "A=nope.mp4"], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 2)

    @unittest.skipUnless(os.path.isfile(TEMPLATE) and os.path.isfile(RESULT), "needs the prepared template and the first real-test result")
    def test_a_template_compared_with_itself_is_exactly_one_and_the_real_result_is_soft(self):
        r = subprocess.run([VENV, "-I", SCRIPT, "--template", TEMPLATE, "--frames", "6", "SELF=" + TEMPLATE, "BASELINE=" + RESULT], capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stderr[-500:])
        rows = {l.split()[0]: l for l in r.stdout.splitlines() if l.startswith(("SELF", "BASELINE"))}
        self.assertIn("CLOSE", rows["SELF"]); self.assertIn("1.00", rows["SELF"])
        self.assertIn("SOFT", rows["BASELINE"])                                                     # the measured large-face softness of the first real solo output


if __name__ == "__main__":
    unittest.main()
