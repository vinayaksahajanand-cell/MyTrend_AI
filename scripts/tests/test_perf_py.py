"""CPU-only tests for scripts/perf_worker_jobs.py (fake mode), scripts/perf_report.py and the command parity of run_perf.sh with the PRODUCTION worker command.
Run from the repo root:  PYTHONPATH=. py -3.12 -m unittest scripts.tests.test_perf_py     (NO Pod, no GPU, no network, no FaceFusion)"""
import hashlib, json, os, shutil, subprocess, sys, tempfile, unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, REPO)
from worker.runner import RunSpec, build_facefusion_command  # noqa: E402
from worker.tests.helpers import make_png  # noqa: E402

PERF_JOBS = os.path.join(REPO, "scripts", "perf_worker_jobs.py")
PERF_REPORT = os.path.join(REPO, "scripts", "perf_report.py")
WSL_REPO = "/mnt/c/Users/DREAMWORLD/Downloads/myprojects/mytrend_AI"


def run(args):
    return subprocess.run([sys.executable] + args, capture_output=True, text=True, cwd=REPO, env={**os.environ, "PYTHONPATH": REPO, "PYTHONDONTWRITEBYTECODE": "1"})


class CommandParity(unittest.TestCase):
    def test_run_perf_B1_is_exactly_the_production_worker_command(self):
        if shutil.which("wsl") is None:
            self.skipTest("WSL not available")
        lab = "/tmp/perfparity/lab"
        r = subprocess.run(["wsl", "-d", "Ubuntu", "env", "LAB=" + lab, "FF=/tmp/perfparity/ff", "SELFIE=P003_rohit.jpg", "DRY_RUN=1", "bash", WSL_REPO + "/scripts/pod_experiments/run_perf.sh", "B1"],
                           capture_output=True, text=True, env={**os.environ, "MSYS_NO_PATHCONV": "1"})
        if r.returncode != 0 and "No such file" in (r.stderr + r.stdout):
            self.skipTest("WSL path not available")
        self.assertEqual(r.returncode, 0, r.stderr)
        got = r.stdout.strip().split("&& ", 1)[1].split()
        want = build_facefusion_command(RunSpec("j", lab + "/selfies/P003_rohit.jpg", lab + "/templates/male02_1080.mp4", "OUT", "box", 240))
        i = got.index("-o"); del got[i:i + 2]                                   # the output path differs by design
        j = want.index("-o"); del want[j:j + 2]
        self.assertEqual(got, want)
        self.assertIn("--face-swapper-pixel-boost", want)                      # and that command really carries Pixel Boost 512 (worker/runner.py)


def synthetic_env(tmp, owner_ok=True):
    root = os.path.join(tmp, "templates"); os.makedirs(root)
    tpl = os.path.join(root, "t.mp4")
    with open(tpl, "wb") as fh:
        fh.write(b"dummy template bytes")
    sha = hashlib.sha256(b"dummy template bytes").hexdigest()
    reg = os.path.join(tmp, "reg.json")
    with open(reg, "w") as fh:
        json.dump({"templates": [{"id": "perf_tpl", "file": "t.mp4", "sha256": sha, "frames": 300, "fps": 30, "width": 1080, "height": 1920, "mask": "box", "label_region": [10, 10, 96, 40]}]}, fh)
    photo = os.path.join(tmp, "P003_x.jpg")
    with open(photo, "wb") as fh:
        fh.write(make_png(400, 400))
    cfg = {"perf_dir": os.path.join(tmp, "perf"), "templates_json": reg, "templates_root": root, "template_id": "perf_tpl", "photo_path": photo,
           "hash_record": os.path.join(tmp, "rec.txt"), "owner_confirmed_adult": owner_ok, "rate_per_hour": 0.59}
    cp = os.path.join(tmp, "cfg.json")
    with open(cp, "w") as fh:
        json.dump(cfg, fh)
    return cp, cfg


class WorkerJobsHarness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="perfjobs_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_fake_run_completes_two_jobs_and_records_stage_seconds(self):
        cp, cfg = synthetic_env(self.tmp)
        import time
        r = run([PERF_JOBS, "--config", cp, "--jobs", "2", "--fake", "--deploy-epoch", str(time.time())])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("PERF_JOBS_SUCCESS jobs=2", r.stdout)
        rep = json.load(open(os.path.join(cfg["perf_dir"], "logs", "perf_jobs_report.json")))
        self.assertEqual([j["state"] for j in rep["jobs"]], ["completed", "completed"])
        self.assertTrue(all(rep["expectations"].values()), rep["expectations"])
        self.assertEqual(rep["pixel_boost"], "512x512")
        for k in ("template_verify", "photo_download", "photo_validate", "render", "output_check", "finalize", "output_upload"):
            self.assertIn(k, rep["stage_mean_seconds"])
        self.assertTrue(os.path.exists(os.path.join(cfg["perf_dir"], "logs", "outputs_sha256.txt")))

    def test_refuses_without_the_owners_adult_confirmation(self):
        cp, cfg = synthetic_env(self.tmp, owner_ok=False)
        import time
        r = run([PERF_JOBS, "--config", cp, "--jobs", "1", "--fake", "--deploy-epoch", str(time.time())])
        self.assertEqual(r.returncode, 1); self.assertIn("owner's adult confirmation", r.stdout)
        self.assertNotIn("PERF_JOBS_SUCCESS", r.stdout)

    def test_clock_guard_blocks_a_late_start_and_jobs_is_bounded(self):
        cp, cfg = synthetic_env(self.tmp)
        import time
        late = run([PERF_JOBS, "--config", cp, "--jobs", "1", "--fake", "--deploy-epoch", str(time.time() - 2000)])
        self.assertEqual(late.returncode, 1); self.assertIn("time guard", late.stdout)
        many = run([PERF_JOBS, "--config", cp, "--jobs", "9", "--fake", "--deploy-epoch", str(time.time())])
        self.assertEqual(many.returncode, 2)

    def test_real_mode_without_a_deploy_epoch_and_pod_clock_aborts_cleanly(self):
        cp, cfg = synthetic_env(self.tmp)
        r = run([PERF_JOBS, "--config", cp, "--jobs", "1"])        # not fake: no `ps` start time on this PC path, and no manifests: must not run a render
        self.assertEqual(r.returncode, 1)
        self.assertIn("PERF_JOBS_ABORTED", r.stdout)


class ReportScript(unittest.TestCase):
    HEAD = "run,tier,pixel_boost,threads,mask,selfie,segment,start_utc,end_utc,seconds_total,seconds_processing_logged,output_bytes,gpu_mem_peak_mib,gpu_mem_avg_mib,gpu_util_peak_pct,rc,status,sha256\n"

    def row(self, run_, tier, pb, thr, proc, total, mem, status="OK"):
        return "%s,%s,%s,%s,box,P003_x.jpg,male02_%s.mp4,t0,t1,%s,%s,1000,%s,5000,80,0,%s,abc\n" % (run_, tier, pb, thr, tier, total, proc, mem, status)

    def make(self, thr_gain=0.12, pb_rise=0.03, mem_b=9500, psnr="44.8", fast=8.7, slow=15.9):
        d = tempfile.mkdtemp(prefix="perfrep_"); self.addCleanup(shutil.rmtree, d, True)
        a = 30.0; b = a * (1 + pb_rise); c = b * (1 - thr_gain)
        rows = [self.row("W", 1080, "on", 8, 35, 41, 9500), self.row("A1", 1080, "off", 8, a, a + 5, 7600), self.row("A2", 1080, "off", 8, a + .2, a + 5.2, 7600),
                self.row("B1", 1080, "on", 8, b, b + 5, mem_b), self.row("B2", 1080, "on", 8, b + .2, b + 5.2, mem_b), self.row("C1", 1080, "on", 16, c, c + 5, mem_b), self.row("C2", 1080, "on", 16, c + .2, c + 5.2, mem_b),
                self.row("D1", 720, "on", 8, 25, 30, 8000), self.row("E1", 720, "on", 16, 25 * (1 - thr_gain), 28, 8000)]
        open(os.path.join(d, "metrics_ALL.csv"), "w").write(self.HEAD + "".join(rows))
        open(os.path.join(d, "psnr.csv"), "w").write("pair,compared,psnr_average_db\nthreads16_vs_8_1080_a,C1 vs B1,%s\nthreads16_vs_8_720,E1 vs D1,%s\npixelboost_on_vs_off,B1 vs A1,38.0\n" % (psnr, psnr))
        v = "label=x status=PASS frames=300"
        open(os.path.join(d, "checker_timing.csv"), "w").write("mode,repeat,seconds,verdict_line\n" + "".join("default,%d,%s,%s\n" % (i, slow, v) for i in (1, 2)) + "".join("fast,%d,%s,%s\n" % (i, fast, v) for i in (1, 2)))
        open(os.path.join(d, "cost_estimate.txt"), "w").write("ESTIMATE (not the bill): Pod clock 1700s at the end of the batch, $0.2786 at $0.59/h")
        return d

    def report(self, d, *extra):
        r = run([PERF_REPORT, "--logs", d] + list(extra)); self.assertEqual(r.returncode, 0, r.stdout + r.stderr); return r.stdout

    def test_decisions_follow_the_preagreed_rules(self):
        t = self.report(self.make())
        self.assertIn("**KEEP**", t); self.assertIn("ADOPTION CANDIDATE", t); self.assertIn("CONFIRMED", t)
        self.assertIn("Warm-up W (discarded)", t)

    def test_pixel_boost_rule_flags_a_big_rise_or_memory(self):
        self.assertIn("REVIEW", self.report(self.make(pb_rise=0.15)))
        self.assertIn("REVIEW", self.report(self.make(mem_b=13000)))

    def test_threads_rule_needs_five_percent_on_both_tiers_and_psnr_above_40(self):
        self.assertIn("KEEP 8", self.report(self.make(thr_gain=0.02)))
        self.assertIn("KEEP 8", self.report(self.make(psnr="35.0")))
        self.assertIn("ADOPTION CANDIDATE", self.report(self.make(psnr="inf")))

    def test_fast_checker_needs_thirty_percent(self):
        self.assertIn("NOT CONFIRMED", self.report(self.make(fast=14.0)))

    def test_estimate_and_billed_are_kept_apart_and_missing_data_is_unknown(self):
        t = self.report(self.make())
        self.assertIn("ESTIMATE (not the bill)", t); self.assertIn("Confirmed billed amount: UNKNOWN", t); self.assertIn("Worker jobs: UNKNOWN", t)
        self.assertIn("CONFIRMED BILLED amount (owner-supplied", self.report(self.make(), "--billed", "0.28"))

    def test_a_failed_run_is_listed_and_out_is_never_overwritten(self):
        d = self.make(); p = os.path.join(d, "metrics_ALL.csv")
        open(p, "a").write(self.row("C2x", 1080, "on", 16, 0, 0, 0, status="TIMEOUT"))
        self.assertIn("C2x=TIMEOUT", self.report(d))
        out = os.path.join(d, "r.md")
        self.report(d, "--out", out); self.assertTrue(os.path.exists(out))
        r = run([PERF_REPORT, "--logs", d, "--out", out]); self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
