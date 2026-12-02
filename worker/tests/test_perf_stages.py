"""Performance instrumentation and duplicate-work prevention (GPU optimisation branch).

* stage_seconds in the cost log: every stage of a job is timed with the injectable clock, also for failed attempts (up to the stage that failed);
* start-up timing: the one-time work (build, template sync, model preflight, sysinfo) is measured once and shown by `health`;
* models are hash-checked once per file state (the repeat check is a stat), templates once per file state, and the template sync hands its check to the registry so
  the first job after a cold start does not hash again. A replaced or corrupted file is still caught each time.
"""
import hashlib
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from worker.core import _timed
from worker.errors import Code, JobError
from worker.models import ModelPreflight, parse_manifest
from worker.provenance import Provenance
from worker.runner import RunResult
from worker.fakes import FakeRunner
from worker.serverless import Components, Runtime
from worker.storage import LocalStorage
from worker.template_sync import REGISTRY_KEY, sync_templates
from worker.templates import Template, TemplateRegistry
from worker.tests.helpers import Env, EnvTestCase, wb


def cost_records(env):
    with open(env.costpath, encoding="utf-8") as fh:
        return [json.loads(l) for l in fh]


class TestTimedHelper(unittest.TestCase):
    def test_it_accumulates_and_records_even_when_the_block_raises(self):
        t = [0.0]
        stages = {}
        with _timed(stages, "a", lambda: t[0]):
            t[0] += 1.25
        with _timed(stages, "a", lambda: t[0]):
            t[0] += 0.5
        with self.assertRaises(RuntimeError):
            with _timed(stages, "b", lambda: t[0]):
                t[0] += 2.0
                raise RuntimeError("x")
        self.assertEqual(stages, {"a": 1.75, "b": 2.0})


class TestStageSecondsInTheCostLog(EnvTestCase):
    def setUp(self):
        super().setUp()
        e = self.env

        def run(spec):
            wb(spec.output_path, b"video")
            e.clock.advance(12.0)                                       # the whole runner call
            return RunResult(10.0, "", 7000.0, 80.0)                    # FaceFusion reported 10 s of its own
        e.worker.runner = FakeRunner(run)
        orig_check, orig_fin = e.checker.check, e.finalizer.finalize
        e.checker.check = lambda *a, **k: (e.clock.advance(3.0), orig_check(*a, **k))[1]
        e.finalizer.finalize = lambda src, dst, spec: (e.clock.advance(2.0), orig_fin(src, dst, spec))[1]
        orig_get, orig_put = e.storage.get_file, e.storage.put_file
        e.storage.get_file = lambda k, d: (e.clock.advance(0.5), orig_get(k, d))[1]
        e.storage.put_file = lambda k, p: (e.clock.advance(1.5), orig_put(k, p))[1]
        dec = e.worker.decoder
        e.worker.decoder = type("D", (), {"check": lambda s, *a: (e.clock.advance(0.25), dec.check(*a))[1]})()

    def test_every_stage_is_recorded_with_its_seconds(self):
        self.env.submit()
        o = self.env.worker.process_one()
        self.assertEqual(o.state, "completed")
        rec = cost_records(self.env)[-1]
        self.assertEqual(rec["stage_seconds"], {
            "template_verify": 0.0, "photo_download": 0.5, "photo_validate": 0.25, "render": 12.0, "facefusion_processing": 10.0, "render_overhead": 2.0,
            "output_check": 3.0, "finalize": 2.0, "output_upload": 1.5})
        self.assertEqual(rec["runner_seconds"], 12.0)                    # the older keys are still there, unchanged
        self.assertEqual(rec["finalizer_seconds"], 2.0)
        self.assertEqual(rec["wall_seconds"], 19.25)                     # the stages add up to the wall time here (the fake clock only moves inside stages)
        self.assertEqual(round(sum(v for k, v in rec["stage_seconds"].items() if k not in ("facefusion_processing", "render_overhead")), 3), 19.25)

    def test_a_failed_attempt_records_the_stages_it_reached_and_no_later_ones(self):
        e = self.env
        e.worker.runner = FakeRunner(lambda spec: (e.clock.advance(4.0), (_ for _ in ()).throw(__import__("worker.runner", fromlist=["x"]).RunnerFailure(Code.RUNNER_FAILED, "boom")))[1])
        e.submit()
        o = e.worker.process_one()
        self.assertNotEqual(o.state, "completed")
        st = cost_records(e)[-1]["stage_seconds"]
        self.assertEqual(st["render"], 4.0)
        self.assertIn("photo_download", st)
        for later in ("output_check", "finalize", "output_upload", "facefusion_processing"):
            self.assertNotIn(later, st)

    def test_a_missing_processing_time_is_not_invented(self):
        e = self.env
        e.worker.runner = FakeRunner(lambda spec: (wb(spec.output_path, b"v"), e.clock.advance(5.0), RunResult(None))[2])
        e.submit()
        e.worker.process_one()
        st = cost_records(e)[-1]["stage_seconds"]
        self.assertEqual(st["render"], 5.0)
        self.assertNotIn("facefusion_processing", st)
        self.assertNotIn("render_overhead", st)


class TestStartupTiming(EnvTestCase):
    def comp(self, startup=None):
        e = self.env
        c = Components(e.store, e.storage, e.worker, e.janitor, e.registry, e.worker.models, e.limits)
        if startup is not None:
            c.startup.update(startup)
        return c

    def test_warm_up_runs_the_model_check_once_and_the_sysinfo_once_and_records_them(self):
        calls = {"models": 0, "sys": 0}
        e = self.env
        orig = e.worker.models.check
        e.worker.models.check = lambda: (calls.__setitem__("models", calls["models"] + 1), orig())[1]
        rt = Runtime(self.comp({"build_components": 0.5, "template_sync": 0.25}), {}, clock=e.clock)
        rt.sysinfo_fn = lambda: (calls.__setitem__("sys", calls["sys"] + 1), {"gpu": None, "onnxruntime": None})[1]
        pre = rt.warm_up()
        self.assertTrue(pre.ok)
        self.assertEqual((calls["models"], calls["sys"]), (1, 1))
        self.assertEqual(set(rt.startup), {"build_components", "template_sync", "model_preflight", "sysinfo", "since_module_import"})
        h1, h2 = rt.health(), rt.health()
        self.assertEqual(h1["startup_seconds"], rt.startup)
        self.assertEqual(calls["sys"], 1)                                # health does not measure again
        json.dumps(h1)
        self.assertEqual(h1["startup_seconds"]["build_components"], 0.5)
        self.assertEqual(h2["ok"], True)

    def test_without_any_start_up_record_health_is_exactly_what_it_was(self):
        rt = Runtime(self.comp(), {}, clock=self.env.clock)
        self.assertNotIn("startup_seconds", rt.health())

    def test_start_up_work_is_not_repeated_per_job(self):
        """Per job the worker only re-stats the models (see TestModelHashingOncePerFileState); warm_up is the single place of the expensive pass."""
        rt = Runtime(self.comp(), {}, clock=self.env.clock)
        rt.sysinfo_fn = lambda: {"gpu": None, "onnxruntime": None}
        rt.warm_up()
        n = []
        self.env.worker.models.check = lambda: (n.append(1), type("R", (), {"ok": True, "problems": [], "checked": 0, "rehashed": 0})())[1]
        self.env.submit()
        self.env.worker.process_one()
        self.assertEqual(len(n), 1)                                      # one cheap check before the claim, nothing else


class TestModelHashingOncePerFileState(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="wk_mod_")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.man = {}
        for n in ("a", "b"):
            data = (n * 1000).encode()
            wb(os.path.join(self.d, n + ".onnx"), data)
            import zlib
            crc = "%08x" % (zlib.crc32(data) & 0xFFFFFFFF)
            wb(os.path.join(self.d, n + ".hash"), crc.encode())
            self.man[n] = (hashlib.sha256(data).hexdigest(), crc)

    def test_the_repeat_check_hashes_nothing(self):
        pf = ModelPreflight(self.d, self.man, ["a", "b"])
        first = pf.check()
        self.assertEqual((first.ok, first.rehashed), (True, 2))
        with mock.patch("worker.models.file_hashes", side_effect=AssertionError("hashed again")):
            for _ in range(5):
                again = pf.check()
                self.assertEqual((again.ok, again.rehashed), (True, 0))

    def test_a_replaced_or_corrupted_model_is_caught_on_the_next_check(self):
        pf = ModelPreflight(self.d, self.man, ["a", "b"])
        self.assertTrue(pf.check().ok)
        p = os.path.join(self.d, "a.onnx")
        with open(p, "ab") as fh:
            fh.write(b"x")                                               # size changes
        bad = pf.check()
        self.assertFalse(bad.ok)
        self.assertEqual(bad.rehashed, 1)
        self.assertIn("a: SHA-256 differs", bad.problems[0])


class TestTemplateHashingOncePerFileState(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="wk_tpl_")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.data = b"template-bytes-" * 400
        self.sha = hashlib.sha256(self.data).hexdigest()
        self.t = Template("t1", "t1.mp4", self.sha, 100, 25.0, 720, 1280, "box")
        wb(os.path.join(self.d, "t1.mp4"), self.data)
        self.reg = TemplateRegistry({"t1": self.t}, self.d)

    def hashing(self):
        return mock.patch("worker.templates.hashlib.sha256", side_effect=AssertionError("template hashed again"))

    def test_repeat_verify_does_not_hash(self):
        self.reg.verify(self.t)
        with self.hashing():
            for _ in range(5):
                self.assertTrue(self.reg.verify(self.t).endswith("t1.mp4"))

    def test_a_replaced_file_is_hashed_again_and_refused(self):
        self.reg.verify(self.t)
        wb(os.path.join(self.d, "t1.mp4"), b"X" * len(self.data))        # same size, new content; the mtime moves
        os.utime(os.path.join(self.d, "t1.mp4"), (1, 2))                  # force a different mtime even on a coarse clock
        with self.assertRaises(JobError) as cm:
            self.reg.verify(self.t)
        self.assertEqual(cm.exception.code, Code.TEMPLATE_INVALID)

    def test_mark_verified_with_an_old_signature_does_not_skip_the_hash(self):
        st = os.stat(os.path.join(self.d, "t1.mp4"))
        self.reg.mark_verified(self.t, st.st_size, st.st_mtime - 100)      # signature of a different file state
        self.assertEqual(self.reg.verify(self.t).endswith("t1.mp4"), True)  # hashes (and passes: the content is right)
        self.assertEqual(self.reg._verified["t1"], (st.st_size, st.st_mtime))


class TestTemplateSyncHandsItsCheckToTheRegistry(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="wk_sync_")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.storage = LocalStorage(os.path.join(self.root, "storage"))
        self.data = b"mp4-bytes-" * 500
        self.sha = hashlib.sha256(self.data).hexdigest()
        doc = {"templates": [{"id": "t1", "file": "t1.mp4", "sha256": self.sha, "frames": 100, "fps": 25, "width": 720, "height": 1280, "mask": "box"}]}
        self.storage.put_bytes(REGISTRY_KEY, json.dumps(doc).encode())
        self.storage.put_bytes("templates/t1.mp4", self.data)
        self.cache = os.path.join(self.root, "cache")

    def hashing(self):
        return mock.patch("worker.templates.hashlib.sha256", side_effect=AssertionError("template hashed again by the registry"))

    def test_first_job_after_a_download_does_not_hash_the_template_again(self):
        res = sync_templates(self.storage, self.cache)
        self.assertEqual(res.downloaded, ["t1"])
        with self.hashing():
            p = res.registry.verify(res.registry.get("t1"))
        self.assertTrue(os.path.isfile(p))

    def test_first_job_after_a_warm_cache_start_does_not_hash_again_either(self):
        sync_templates(self.storage, self.cache)
        res = sync_templates(self.storage, self.cache)                    # the cache is warm: nothing downloaded
        self.assertEqual((res.downloaded, res.cached), ([], ["t1"]))
        with self.hashing():
            res.registry.verify(res.registry.get("t1"))

    def test_a_file_replaced_after_the_sync_is_still_caught_by_the_first_job(self):
        res = sync_templates(self.storage, self.cache)
        p = os.path.join(self.cache, "t1.mp4")
        wb(p, b"Y" * len(self.data))
        os.utime(p, (1, 2))
        with self.assertRaises(JobError) as cm:
            res.registry.verify(res.registry.get("t1"))
        self.assertEqual(cm.exception.code, Code.TEMPLATE_INVALID)

    def test_a_corrupted_cache_file_is_still_replaced_at_the_next_start(self):
        sync_templates(self.storage, self.cache)
        p = os.path.join(self.cache, "t1.mp4")
        wb(p, b"Z" * len(self.data))
        res = sync_templates(self.storage, self.cache)
        self.assertEqual(res.downloaded, ["t1"])
        with open(p, "rb") as fh:
            self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), self.sha)


class TestStageReportTool(unittest.TestCase):
    def setUp(self):
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts"))
        import perf_stage_report
        self.r = perf_stage_report
        self.d = tempfile.mkdtemp(prefix="wk_rep_")
        self.addCleanup(shutil.rmtree, self.d, True)

    def rec(self, outcome="completed", wall=60.0, proc=40.0, stages=None, rate=0.59):
        r = {"outcome": outcome, "wall_seconds": wall, "processing_seconds": proc, "rate_per_hour": rate, "gpu_mem_peak_mib": 9000.0, "gpu_util_peak_pct": 80.0}
        if stages is not None:
            r["stage_seconds"] = stages
        return r

    def test_means_cost_and_the_estimate_label(self):
        recs = [self.rec(wall=60.0, proc=40.0, stages={"render": 50.0, "output_check": 8.0}), self.rec(wall=80.0, proc=60.0, stages={"render": 70.0, "output_check": 8.0}),
                self.rec(outcome="failed", wall=5.0, proc=None)]
        s = self.r.summarize(recs, 0.59)
        self.assertEqual((s["measured"]["successful"], s["measured"]["failed_or_retried"]), (2, 1))
        self.assertEqual(s["measured"]["stage_seconds"]["render"], {"n": 2, "mean": 60.0, "min": 50.0, "max": 70.0})
        self.assertEqual(s["estimated"]["worker_time_cost_per_successful_video"], round(70.0 / 3600 * 0.59, 6))
        self.assertEqual(s["estimated"]["processing_only_cost_per_successful_video"], round(50.0 / 3600 * 0.59, 6))
        self.assertIn("ESTIMATE", s["estimated"]["label"])

    def test_nothing_is_invented_when_data_is_missing(self):
        s = self.r.summarize([self.rec(wall=60.0, proc=None, stages=None, rate=None)], None)
        self.assertEqual(s["measured"]["stage_seconds"], {})
        self.assertEqual((s["estimated"]["rate_per_hour"], s["estimated"]["worker_time_cost_per_successful_video"], s["estimated"]["processing_only_cost_per_successful_video"]),
                         (None, None, None))
        self.assertEqual(self.r.summarize([], 0.59)["measured"]["attempts"], 0)

    def test_it_reads_a_real_cost_log_written_by_the_worker(self):
        e = Env()
        self.addCleanup(e.close)
        e.worker.runner = FakeRunner(lambda spec: (wb(spec.output_path, b"v"), e.clock.advance(3.0), RunResult(2.0, "", 5000.0, 60.0))[2])
        e.submit()
        e.worker.process_one()
        s = self.r.summarize(self.r.load(e.costpath), 0.59)
        self.assertEqual(s["measured"]["successful_with_stage_data"], 1)
        self.assertEqual(s["measured"]["stage_seconds"]["render"]["mean"], 3.0)
        self.assertEqual(s["measured"]["gpu_mem_peak_mib_max"], 5000.0)


if __name__ == "__main__":
    unittest.main()
