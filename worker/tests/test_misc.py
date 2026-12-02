import json
import os
import shutil
import subprocess
import tempfile
import types
import unittest

from worker.checks import VerifySwapChecker
from worker.costlog import CostLog, summarize
from worker.errors import Code, JobError
from worker.provenance import FfmpegFinalizer, ProvenanceSpec, metadata_pairs, REQUIRED_METADATA_KEYS
from worker.tests.helpers import wb, Env, EnvTestCase, SMALL, make_jpeg
from worker.templates import Template

SPEC = ProvenanceSpec("a" * 24, "m2_nana", "2026-11-30T06:50:09Z")


def utime_at(path, t):
    os.utime(path, (t, t))


class TestJanitor(EnvTestCase):
    def test_finished_job_photos_are_deleted_and_the_run_is_idempotent(self):
        r = self.env.submit(); j = self.env.store.claim("w"); self.env.store.fail(r.job_id, "w", Code.NO_FACE, "x", False)
        self.assertEqual(self.env.janitor.run_once()["inputs_deleted"], 1); self.assertEqual(self.env.uploads(), [])
        self.assertEqual(self.env.janitor.run_once()["inputs_deleted"], 0)

    def test_queued_and_processing_photos_are_kept(self):
        a = self.env.submit(seed=1); self.env.submit(seed=2); self.env.store.claim("w"); self.env.clock.advance(SMALL.orphan_upload_age_s + 50)
        self.env.janitor.run_once(); self.assertEqual(len(self.env.uploads()), 2)

    def test_orphan_uploads_are_deleted_only_when_old_and_unreferenced(self):
        k_old, k_new, k_ref = ["uploads/%s.jpg" % (c * 24) for c in "abc"]
        for k in (k_old, k_new): self.env.storage.put_bytes(k, b"x")
        r = self.env.submit(); ref = self.env.uploads(); ref = [k for k in ref if k not in (k_old, k_new)][0]
        now = self.env.clock.t
        for k, age in ((k_old, SMALL.orphan_upload_age_s + 10), (k_new, 5), (ref, SMALL.orphan_upload_age_s + 10)):
            utime_at(self.env.storage._path(k), now - age)
        rep = self.env.janitor.run_once()
        self.assertEqual(rep["orphans_deleted"], 1); self.assertFalse(self.env.storage.exists(k_old)); self.assertTrue(self.env.storage.exists(k_new)); self.assertTrue(self.env.storage.exists(ref))

    def test_expired_jobs_are_failed_and_their_photo_deleted_in_one_run(self):
        r = self.env.submit(); self.env.clock.advance(SMALL.max_job_age_s + 1); rep = self.env.janitor.run_once()
        self.assertEqual((rep["expired"], rep["inputs_deleted"]), (1, 1)); self.assertEqual(self.env.store.get(r.job_id)["error_code"], "EXPIRED"); self.assertEqual(self.env.uploads(), [])
        self.assertEqual(self.env.service.status(r.job_id, "u1")["message"], "This request took too long and was cancelled. Please try again.")

    def test_work_folders_of_dead_jobs_are_removed_but_live_and_recent_ones_are_kept(self):
        r = self.env.submit(); j = self.env.store.claim("w"); os.makedirs(self.env.work, exist_ok=True)
        live = os.path.join(self.env.work, "job_%s_abc" % r.job_id); dead = os.path.join(self.env.work, "job_%s_zzz" % ("f" * 24)); recent = os.path.join(self.env.work, "job_%s_new" % ("e" * 24))
        other = os.path.join(self.env.work, "not_a_job_dir")
        for d in (live, dead, recent, other): os.makedirs(d); wb(os.path.join(d, "source.jpg"))
        now = self.env.clock.t
        for d in (live, dead, other): utime_at(d, now - 1000)
        utime_at(recent, now - 1)
        rep = self.env.janitor.run_once()
        self.assertEqual(rep["workdirs_removed"], 1); self.assertFalse(os.path.exists(dead)); self.assertTrue(os.path.exists(live)); self.assertTrue(os.path.exists(recent)); self.assertTrue(os.path.exists(other))

    def test_work_folder_of_a_job_whose_lease_expired_is_removed(self):
        r = self.env.submit(); self.env.store.claim("w"); os.makedirs(self.env.work, exist_ok=True)
        d = os.path.join(self.env.work, "job_%s_abc" % r.job_id); os.makedirs(d); self.env.clock.advance(SMALL.lease_s + 1); utime_at(d, self.env.clock.t - 1000)
        self.assertEqual(self.env.janitor.run_once()["workdirs_removed"], 1)

    def test_missing_work_root_is_fine(self):
        self.assertEqual(self.env.janitor.run_once()["workdirs_removed"], 0)


class TestCostLog(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="wk_cost_"); self.addCleanup(shutil.rmtree, self.d, True); self.p = os.path.join(self.d, "sub", "cost.jsonl")

    def test_formulas_follow_claude_md(self):
        c = CostLog(self.p, 0.59); r = c.record("j1", 1, "w", "completed", 51.5, 47.29, 1.0)
        self.assertAlmostEqual(r["processing_cost"], 47.29 / 3600 * 0.59, 6); self.assertAlmostEqual(r["worker_time_cost"], 51.5 / 3600 * 0.59, 6); self.assertTrue(r["estimate"])

    def test_missing_numbers_are_null_not_invented(self):
        r = CostLog(self.p, None).record("j", 1, "w", "failed:TIMEOUT", 10.0, None, 1.0); self.assertIsNone(r["processing_cost"]); self.assertIsNone(r["worker_time_cost"])
        r = CostLog(self.p, 0.59).record("j", 1, "w", "failed", 10.0, None, 1.0); self.assertIsNone(r["processing_cost"]); self.assertIsNotNone(r["worker_time_cost"])
        with self.assertRaises(ValueError): CostLog(self.p, -1)

    def test_summary_separates_success_and_failed_attempts(self):
        c = CostLog(self.p, 0.60)
        c.record("a", 1, "w", "failed:RUNNER_FAILED", 30, 25, 1); c.record("a", 2, "w", "completed", 50, 45, 2); c.record("b", 1, "w", "completed", 20, 16, 3)
        s = summarize(self.p); self.assertEqual((s["attempts"], s["successful_jobs"], s["failed_or_retried_attempts"]), (3, 2, 1))
        self.assertAlmostEqual(s["worker_time_cost_total"], 100 / 3600 * 0.60, 5); self.assertAlmostEqual(s["worker_time_cost_per_successful_job"], 100 / 3600 * 0.60 / 2, 5)
        self.assertEqual(summarize(os.path.join(self.d, "none.jsonl"))["attempts"], 0)

    def test_records_are_one_json_object_per_line(self):
        c = CostLog(self.p, 0.5); c.record("a", 1, "w", "completed", 1, 1, 1); c.record("b", 1, "w", "completed", 1, 1, 2)
        with open(self.p, encoding="utf-8") as fh: self.assertEqual(len([json.loads(l) for l in fh]), 2)


class TestProvenance(unittest.TestCase):
    def test_metadata_has_every_required_key(self):
        m = metadata_pairs(SPEC); self.assertEqual(set(m), set(REQUIRED_METADATA_KEYS)); self.assertEqual(m["ai_generated"], "true")

    def fin(self, **kw):
        d = tempfile.mkdtemp(prefix="wk_prov_"); self.addCleanup(shutil.rmtree, d, True)
        label = os.path.join(d, "label.png")
        with open(label, "wb") as fh: fh.write(b"png")
        return FfmpegFinalizer(label, **kw), d

    def test_command_overlays_the_label_writes_metadata_and_uses_no_shell_string(self):
        f, d = self.fin(); c = f.build_command("in.mp4", "out.mp4", SPEC); self.assertIsInstance(c, list)
        j = " ".join(c); self.assertIn("overlay=", j); self.assertIn("use_metadata_tags", j); self.assertEqual(c[-1], "out.mp4"); self.assertIn("-map 0:a?", j)
        for k, v in metadata_pairs(SPEC).items(): self.assertIn("%s=%s" % (k, v), c)
        self.assertNotIn("drawtext", j)

    def test_finalize_reports_failures_instead_of_pretending(self):
        f, d = self.fin(exec_fn=lambda cmd: types.SimpleNamespace(returncode=1, stdout="", stderr="boom"))
        p = f.finalize("in", os.path.join(d, "out.mp4"), SPEC); self.assertFalse(p.ai_label_applied); self.assertFalse(p.metadata_applied)
        f2 = FfmpegFinalizer(os.path.join(d, "missing.png")); self.assertFalse(f2.finalize("in", os.path.join(d, "o.mp4"), SPEC).ai_label_applied)

    def test_metadata_must_be_read_back_after_writing(self):
        d = tempfile.mkdtemp(prefix="wk_prov_"); self.addCleanup(shutil.rmtree, d, True); out = os.path.join(d, "out.mp4"); label = os.path.join(d, "l.png")
        with open(label, "wb") as fh: fh.write(b"x")
        def exec_fn(cmd):
            if cmd[0] == "ffmpeg":
                with open(out, "wb") as fh: fh.write(b"video")
                return types.SimpleNamespace(returncode=0, stdout="", stderr="")
            return types.SimpleNamespace(returncode=0, stdout=json.dumps({"format": {"tags": {"generator": "other"}}}), stderr="")
        p = FfmpegFinalizer(label, exec_fn=exec_fn).finalize("in", out, SPEC); self.assertTrue(p.ai_label_applied); self.assertFalse(p.metadata_applied)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg not installed")
    def test_real_ffmpeg_overlay_and_metadata_on_synthetic_video(self):
        d = tempfile.mkdtemp(prefix="wk_ffm_"); self.addCleanup(shutil.rmtree, d, True)
        src, label, dst = [os.path.join(d, n) for n in ("src.mp4", "label.png", "dst.mp4")]
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=25:duration=2", "-pix_fmt", "yuv420p", src], check=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=white:s=80x24", "-frames:v", "1", label], check=True)
        p = FfmpegFinalizer(label).finalize(src, dst, SPEC); self.assertTrue(p.ai_label_applied and p.metadata_applied, p.detail)
        def info(path):
            r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries", "stream=width,height,nb_read_frames", "-of", "csv=p=0", path], capture_output=True, text=True)
            return r.stdout.strip()
        self.assertEqual(info(src), info(dst))                                              # same size and frame count after labelling
        from worker.provenance import read_tags, _default_text_exec
        tags = read_tags('ffprobe', dst, _default_text_exec)
        for k, v in metadata_pairs(SPEC).items(): self.assertEqual(tags.get(k), v)
        # the label really changed the picture (bottom-right corner pixels differ from the source)
        def corner(path):
            r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-frames:v", "1", "-vf", "crop=60:16:250:200", "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True); return r.stdout
        self.assertNotEqual(corner(src), corner(dst))


class TestChecker(unittest.TestCase):
    T = Template("a", "a.mp4", "0" * 64, 100, 25.0, 720, 1280, "box")

    def test_command_uses_the_existing_verify_script_unchanged(self):
        c = VerifySwapChecker("scripts/verify_swap.py", "python").command("tpl.mp4", "out.mp4", "jid")
        self.assertEqual(c, ["python", "-I", "scripts/verify_swap.py", "tpl.mp4", "out.mp4", "--label", "jid"])

    def test_pass_fail_and_timeout(self):
        ok = VerifySwapChecker("s", exec_fn=lambda c, t: types.SimpleNamespace(returncode=0, stdout="PASS")); ok.check(self.T, "t", "o", "j")
        bad = VerifySwapChecker("s", exec_fn=lambda c, t: types.SimpleNamespace(returncode=1, stdout="FAIL unswapped run"))
        with self.assertRaises(JobError) as cm: bad.check(self.T, "t", "o", "j")
        self.assertEqual(cm.exception.code, Code.OUTPUT_INVALID)
        def slow(c, t): raise subprocess.TimeoutExpired(c, t)
        with self.assertRaises(JobError) as cm: VerifySwapChecker("s", exec_fn=slow).check(self.T, "t", "o", "j")
        self.assertEqual(cm.exception.code, Code.OUTPUT_INVALID)


class TestEndToEnd(EnvTestCase):
    def test_submit_process_status_and_privacy_end_state(self):
        r = self.env.submit("alice", "t_box", seed=11); self.assertEqual(r.status["state"], "queued")
        self.assertEqual(self.env.worker.process_one().state, "completed")
        v = self.env.service.status(r.job_id, "alice"); self.assertEqual((v["state"], v["progress"], v["message"]), ("completed", 100, "Your video is ready."))
        self.assertIsNone(self.env.service.status(r.job_id, "mallory"))
        self.assertEqual((self.env.uploads(), self.env.workdirs()), ([], [])); self.assertEqual(len(self.env.outputs()), 1)
        with open(os.path.join(self.env.storage.root, self.env.outputs()[0]), "rb") as fh: self.assertTrue(fh.read().startswith(b"FAKEMP4"))


if __name__ == "__main__":
    unittest.main()
