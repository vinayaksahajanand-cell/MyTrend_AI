"""CPU-only tests for scripts/duo_worker_job.py (docs/DUO_GPU_TEST_RUNSHEET.md). A STAND-IN facefusion.py (dummy bytes, no GPU, no models, no faces) is run by the REAL FaceFusionRunner;
checker, finalizer, decoder and model preflight are the worker's own fakes (--fake). Photos are synthetic gradients, never a person.
Run from the repo root:  PYTHONPATH=. py -3.12 -W ignore -m unittest scripts.tests.test_duo_job_py"""
import hashlib, json, os, shutil, subprocess, sys, tempfile, time, unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, REPO)
from worker.runner import RunSpec, build_duo_commands  # noqa: E402
from worker.config import FaceSlot  # noqa: E402
from worker.tests.helpers import make_png  # noqa: E402

HARNESS = os.path.join(REPO, "scripts", "duo_worker_job.py")
STUB = '''import sys, os, json
a = sys.argv[2:]
opt = lambda n: a[a.index(n) + 1] if n in a else None
open(os.environ["STUB_LOG"], "a").write(json.dumps(sys.argv[1:]) + "\\n")
out = opt("-o"); os.makedirs(os.path.dirname(out), exist_ok=True); open(out, "wb").write(b"dummy video bytes")
tmp = opt("--temp-path")
if tmp: os.makedirs(os.path.join(tmp, "facefusion", "x"), exist_ok=True); open(os.path.join(tmp, "facefusion", "x", "t.mp4"), "wb").write(b"t")
print("processing succeeded in 1.00 seconds")
'''


def sha(b): return hashlib.sha256(b).hexdigest()


class Env:
    def __init__(self, faces=2, active=True, owner1=True, owner2=True, same_photo=False, slots=True):
        self.tmp = tempfile.mkdtemp(prefix="duojob_")
        t = self.tmp
        os.makedirs(os.path.join(t, "ff")); open(os.path.join(t, "ff", "facefusion.py"), "w").write(STUB)
        root = os.path.join(t, "templates"); os.makedirs(root)
        tpl = b"dummy template bytes"; open(os.path.join(root, "duo.mp4"), "wb").write(tpl)
        entry = {"id": "duo_test", "file": "duo.mp4", "sha256": sha(tpl), "frames": 145, "fps": 25, "width": 1080, "height": 1920, "mask": "box", "label_region": [670, 1768, 378, 120],
                 "faces": faces, "active": active}
        if faces == 2 and slots:
            entry["face_slots"] = [{"order": "left-right", "position": 0, "reference_frame": 45, "distance": 0.3}, {"order": "left-right", "position": 1, "reference_frame": 45, "distance": 0.3}]
        self.registry = os.path.join(t, "reg.json")
        with open(self.registry, "w") as fh: json.dump({"templates": [entry]}, fh)
        self.d1, self.d2 = make_png(400, 400, 1), make_png(400, 400, 77 if not same_photo else 1)
        self.p1, self.p2 = os.path.join(t, "P001_a.png"), os.path.join(t, "P002_b.png")
        open(self.p1, "wb").write(self.d1); open(self.p2, "wb").write(self.d2)
        self.record = os.path.join(t, "expected_sha256.txt")
        open(self.record, "w", newline="\n").write("%s  P001_a.png\n%s  P002_b.png\n%s  duo.mp4\n" % (sha(self.d1), sha(self.d2), sha(tpl)))
        self.duo_dir = os.path.join(t, "duo"); self.log = os.path.join(t, "stub.jsonl")
        self.cfg = {"duo_dir": self.duo_dir, "templates_json": self.registry, "templates_root": root, "template_id": "duo_test", "photo1_path": self.p1, "photo2_path": self.p2,
                    "hash_record": self.record, "owner_confirmed_adult_1": owner1, "owner_confirmed_adult_2": owner2, "ff_dir": os.path.join(t, "ff"), "ff_python": sys.executable}
        self.cfg_path = os.path.join(t, "cfg.json")
        with open(self.cfg_path, "w") as fh: json.dump(self.cfg, fh)

    def run(self, *extra, epoch=None):
        args = [sys.executable, HARNESS, "--config", self.cfg_path, "--fake", "--deploy-epoch", str(epoch if epoch is not None else time.time())] + list(extra)
        return subprocess.run(args, capture_output=True, text=True, cwd=REPO, env={**os.environ, "PYTHONPATH": REPO, "PYTHONDONTWRITEBYTECODE": "1", "STUB_LOG": self.log})

    def report(self):
        return json.load(open(os.path.join(self.duo_dir, "logs", "duo_jobs_report.json")))

    def calls(self):
        return [json.loads(l) for l in open(self.log)] if os.path.exists(self.log) else []

    def cleanup(self): shutil.rmtree(self.tmp, ignore_errors=True)


class DuoHarness(unittest.TestCase):
    def env(self, **kw):
        e = Env(**kw); self.addCleanup(e.cleanup); return e

    def test_both_runs_complete_with_two_passes_each_and_pass1_kept_only_in_the_diagnostic_run(self):
        e = self.env(); r = e.run()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr); self.assertIn("DUO_JOBS_SUCCESS jobs=2", r.stdout)
        rep = e.report(); self.assertEqual([j["kind"] for j in rep["jobs"]], ["production", "diagnostic"]); self.assertTrue(all(rep["expectations"].values()), rep["expectations"])
        self.assertEqual(rep["pixel_boost"], "512x512")
        for k in ("template_verify", "photo_download", "photo_validate", "render", "output_check", "finalize", "output_upload"): self.assertIn(k, rep["stage_mean_seconds"])
        kept = sorted(os.listdir(os.path.join(e.duo_dir, "keep"))); self.assertEqual([f for f in kept if f.endswith(".mp4")], ["pass1_1.mp4"])         # ONE kept file: the diagnostic run only
        self.assertEqual(sum(1 for l in open(os.path.join(e.duo_dir, "keep", "pass1_sha256.txt"))), 1)
        self.assertEqual(sum(1 for l in open(os.path.join(e.duo_dir, "logs", "outputs_sha256.txt"))), 2)
        self.assertEqual(len(e.calls()), 4)                                                                                                                # 2 runs x 2 passes
        self.assertFalse(os.listdir(os.path.join(e.duo_dir, "storage", "uploads")) if os.path.isdir(os.path.join(e.duo_dir, "storage", "uploads")) else False)   # both photos deleted

    def test_the_commands_the_runner_executes_are_exactly_the_workers_two_pass_commands(self):
        e = self.env(); e.run()
        calls = e.calls()[:2]
        spec = RunSpec("j", "S1", "T", "O", "box", 240, "TMP", "S2", (FaceSlot(position=0, reference_frame=45), FaceSlot(position=1, reference_frame=45)))
        want = build_duo_commands(spec, "python", "I")
        strip = lambda c: [x for i, x in enumerate(c) if c[max(0, i - 1)] not in ("-s", "-t", "-o", "--temp-path") and x not in ("-s", "-t", "-o", "--temp-path")]
        for got, w in zip(calls, want):
            self.assertEqual(strip(["facefusion.py"] + got[0:]), strip(w[1:]))
            self.assertEqual(got.count("--face-swapper-pixel-boost"), 1); self.assertEqual(got[got.index("--face-swapper-pixel-boost") + 1], "512x512")
        self.assertEqual([c[c.index("--reference-face-position") + 1] for c in calls], ["0", "1"])
        self.assertEqual([c[c.index("--reference-frame-number") + 1] for c in calls], ["45", "45"])

    def test_production_only_keeps_nothing(self):
        e = self.env(); r = e.run("--runs", "production")
        self.assertEqual(r.returncode, 0, r.stdout); self.assertEqual([f for f in os.listdir(os.path.join(e.duo_dir, "keep")) if f.endswith(".mp4")], [])

    def test_both_adult_confirmations_are_required(self):
        for kw in ({"owner1": False}, {"owner2": False}):
            e = self.env(**kw); r = e.run()
            self.assertEqual(r.returncode, 1); self.assertIn("adult confirmation for BOTH people", r.stdout); self.assertEqual(e.calls(), [])

    def test_identical_photos_are_refused_before_any_render(self):
        e = self.env(same_photo=True); r = e.run()
        self.assertEqual(r.returncode, 1); self.assertIn("identical", r.stdout); self.assertEqual(e.calls(), [])

    def test_a_photo_that_changed_after_the_hash_record_is_refused(self):
        e = self.env(); open(e.p2, "ab").write(b"x"); r = e.run()
        self.assertEqual(r.returncode, 1); self.assertIn("photo 2 is not in the hash record or does not match", r.stdout); self.assertEqual(e.calls(), [])

    def test_the_inactive_draft_cannot_run(self):
        e = self.env(active=False); r = e.run()
        self.assertEqual(r.returncode, 1); self.assertIn("not ACTIVE", r.stdout); self.assertEqual(e.calls(), [])

    def test_a_one_person_template_is_refused(self):
        e = self.env(faces=1); r = e.run()
        self.assertEqual(r.returncode, 1); self.assertIn("not a two-person template", r.stdout); self.assertEqual(e.calls(), [])

    def test_clock_guard_and_bad_arguments(self):
        e = self.env(); late = e.run(epoch=time.time() - 1300)
        self.assertEqual(late.returncode, 1); self.assertIn("time guard", late.stdout); self.assertEqual(e.calls(), [])
        self.assertEqual(e.run("--runs", "production,hack").returncode, 2); self.assertEqual(e.run("--runs", "").returncode, 2)


if __name__ == "__main__":
    unittest.main()
