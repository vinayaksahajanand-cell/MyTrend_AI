"""TEMPLATES_FETCH=lazy (cold-start work, 2026-12-18): only registry.json is fetched at start-up; the files of the template a job needs (video and matte files) are fetched, hash-checked
and cached per job. Local-folder storage only: no network, no GPU, no RunPod. The eager mode (the default) is covered by test_template_sync.py and must not change."""
import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

from worker import template_sync
from worker.errors import Code, is_retryable
from worker.fakes import FakeChecker, FakeDecoder, FakeFinalizer, FakeModelPreflight, FakeRunner
from worker.serverless import Runtime, build_components, config_from_env
from worker.service import JobService
from worker.storage import LocalStorage
from worker.template_sync import REGISTRY_KEY, TemplateFetcher, TemplateSyncError, sync_templates
from worker.tests.helpers import make_jpeg
from worker.tests.test_template_sync import FlakyStorage, LIM, SyncCase, entry, sha

POS = [{"mode": "position", "order": "left-right"}, {"mode": "position", "order": "right-left"}]


def template_gets(fl):
    """The storage reads that were template files (not the registry, not photos)."""
    return [k for k in fl.gets if k.startswith("templates/") and k != REGISTRY_KEY]


class SlowStorage(FlakyStorage):
    """Makes a read of one key slow, so that concurrent callers really overlap."""
    def __init__(self, inner, slow_key, delay=0.15):
        super().__init__(inner)
        self.slow_key, self.delay = slow_key, delay

    def get_file(self, key, dest):
        if key == self.slow_key:
            time.sleep(self.delay)
        return super().get_file(key, dest)


class LazyCase(SyncCase):
    def lazy(self, storage=None, **kw):
        return self.sync(storage, lazy=True, **kw)

    def fetcher(self, res, storage=None, **kw):
        return TemplateFetcher(storage or self.storage, self.cache, res.registry, sleep=self.sleeps.append, **kw)

    def final(self, name):
        return os.path.join(self.cache, name)


class TestLazyStartup(LazyCase):
    def test_only_the_registry_is_fetched_and_no_template_file_is_downloaded(self):
        self.standard()
        fl = FlakyStorage(self.storage)
        res = self.lazy(fl)
        self.assertEqual(fl.gets, [REGISTRY_KEY])
        self.assertTrue(res.lazy)
        self.assertEqual(res.registry.ids(), ["tpl_a", "tpl_b"])
        self.assertEqual((res.downloaded, res.cached, res.unavailable), ([], [], {}))
        self.assertEqual([n for n in os.listdir(self.cache) if n.endswith(".mp4")], [])
        self.assertEqual(res.summary(), {"source": "storage", "mode": "lazy", "entries": 2, "unavailable": {}})

    def test_start_up_does_not_need_the_files_to_exist_in_storage(self):
        self.put_registry([entry("tpl_a", self.dataA)])                       # registry only, no file: eager would refuse to start, lazy starts and fails the job later
        res = self.lazy()
        self.assertEqual(res.registry.ids(), ["tpl_a"])

    def test_eager_stays_the_default_and_still_downloads_everything(self):
        self.standard()
        fl = FlakyStorage(self.storage)
        res = self.sync(fl)
        self.assertFalse(res.lazy)
        self.assertEqual(sorted(template_gets(fl)), ["templates/tpl_a.mp4", "templates/tpl_b.mp4"])
        self.assertEqual(res.summary(), {"source": "storage", "loaded": 2, "downloaded": 2, "cached": 0, "unavailable": {}})

    def test_inactive_templates_are_not_in_the_lazy_registry(self):
        self.put_registry([entry("tpl_a", self.dataA), entry("tpl_b", self.dataB, active=False)])
        self.assertEqual(self.lazy().registry.ids(), ["tpl_a"])

    def test_a_name_that_is_not_a_flat_mp4_name_is_excluded_without_touching_storage(self):
        self.put_registry([entry("tpl_a", self.dataA), entry("tpl_x", self.dataB, name="sub/x.mp4")])
        fl = FlakyStorage(self.storage)
        res = self.lazy(fl)
        self.assertEqual((res.registry.ids(), res.unavailable, fl.gets), (["tpl_a"], {"tpl_x": "bad_file_name"}, [REGISTRY_KEY]))

    def test_nothing_usable_still_fails_the_start(self):
        self.put_registry([entry("tpl_x", self.dataB, name="sub/x.mp4")])
        with self.assertRaises(TemplateSyncError) as cm:
            self.lazy()
        self.assertEqual(cm.exception.code, "no_usable_templates")
        self.put_registry([entry("tpl_a", self.dataA, active=False)])
        with self.assertRaises(TemplateSyncError) as cm:
            self.lazy()
        self.assertEqual(cm.exception.code, "no_usable_templates")

    def test_registry_problems_still_fail_fast_in_lazy_mode(self):
        with self.assertRaises(TemplateSyncError) as cm:                       # registry missing
            self.lazy()
        self.assertEqual(cm.exception.code, "registry_missing")
        body = self.put_registry([entry("tpl_a", self.dataA)])
        with self.assertRaises(TemplateSyncError) as cm:                       # pin mismatch
            self.lazy(registry_sha256="0" * 64)
        self.assertEqual(cm.exception.code, "registry_hash_mismatch")
        self.assertEqual(self.lazy(registry_sha256=sha(body)).registry.ids(), ["tpl_a"])   # the right pin is accepted
        self.put_registry([], raw=b"not json")
        with self.assertRaises(TemplateSyncError) as cm:
            self.lazy()
        self.assertEqual(cm.exception.code, "registry_invalid")
        self.put_registry([entry("tpl_a", self.dataA)])
        fl = FlakyStorage(self.storage)
        fl.always.add(REGISTRY_KEY)
        with self.assertRaises(TemplateSyncError) as cm:
            self.lazy(fl)
        self.assertEqual(cm.exception.code, "storage_unavailable")

    def test_leftovers_of_an_interrupted_start_are_removed(self):
        self.standard()
        os.makedirs(self.cache, exist_ok=True)
        with open(self.final(".dl-abc123"), "wb") as fh:
            fh.write(b"partial")
        self.lazy()
        self.assertEqual(self.leftovers(), [])


class TestFetcher(LazyCase):
    def test_only_the_requested_template_is_fetched_and_verified(self):
        self.standard()
        fl = FlakyStorage(self.storage)
        res = self.lazy(fl)
        f = self.fetcher(res, fl)
        tpl = res.registry.get("tpl_a")
        self.assertEqual(f.ensure(tpl), "")
        self.assertEqual(template_gets(fl), ["templates/tpl_a.mp4"])
        self.assertFalse(os.path.exists(self.final("tpl_b.mp4")))
        with open(res.registry.verify(tpl), "rb") as fh:                      # the registry's own check passes on the fetched file
            self.assertEqual(fh.read(), self.dataA)
        self.assertEqual(self.leftovers(), [])
        self.assertEqual(f.summary(), {"fetched": 1, "reused": 0, "failed": {}})

    def test_a_second_request_for_the_same_template_downloads_nothing(self):
        self.standard()
        fl = FlakyStorage(self.storage)
        res = self.lazy(fl)
        f = self.fetcher(res, fl)
        tpl = res.registry.get("tpl_a")
        f.ensure(tpl)
        self.assertEqual(f.ensure(tpl), "")
        self.assertEqual(template_gets(fl), ["templates/tpl_a.mp4"])           # still one read
        self.assertEqual(f.summary(), {"fetched": 1, "reused": 1, "failed": {}})

    def test_the_registry_does_not_hash_the_same_bytes_again(self):
        self.standard()
        res = self.lazy()
        f = self.fetcher(res)
        tpl = res.registry.get("tpl_a")
        f.ensure(tpl)
        with mock.patch("worker.templates.hashlib.sha256", side_effect=AssertionError("hashed again")):
            res.registry.verify(tpl)

    def test_a_file_replaced_after_the_fetch_is_hashed_again_by_the_registry(self):
        self.standard()
        res = self.lazy()
        f = self.fetcher(res)
        tpl = res.registry.get("tpl_a")
        f.ensure(tpl)
        with open(self.final("tpl_a.mp4"), "wb") as fh:                         # tampered after the fetch (different size): the final check still catches it
            fh.write(b"tampered")
        from worker.errors import JobError
        with self.assertRaises(JobError) as cm:
            res.registry.verify(tpl)
        self.assertEqual(cm.exception.code, Code.TEMPLATE_INVALID)

    def test_a_corrupted_cache_file_is_replaced_from_storage(self):
        self.standard()
        fl = FlakyStorage(self.storage)
        res = self.lazy(fl)
        with open(self.final("tpl_a.mp4"), "wb") as fh:
            fh.write(b"corrupt cache")
        f = self.fetcher(res, fl)
        self.assertEqual(f.ensure(res.registry.get("tpl_a")), "")
        self.assertEqual(template_gets(fl), ["templates/tpl_a.mp4"])
        with open(self.final("tpl_a.mp4"), "rb") as fh:
            self.assertEqual(fh.read(), self.dataA)

    def test_a_file_in_storage_with_the_wrong_hash_never_reaches_its_final_path(self):
        self.standard()
        self.put_file("tpl_a.mp4", b"CORRUPTED IN STORAGE")
        res = self.lazy()
        f = self.fetcher(res)
        self.assertEqual(f.ensure(res.registry.get("tpl_a")), "hash_mismatch")
        self.assertFalse(os.path.exists(self.final("tpl_a.mp4")))
        self.assertEqual(self.leftovers(), [])
        self.assertEqual(f.summary()["failed"], {"tpl_a": "hash_mismatch"})

    def test_a_corrupted_cache_file_that_cannot_be_replaced_is_removed_not_kept(self):
        self.standard()
        self.put_file("tpl_a.mp4", b"CORRUPTED IN STORAGE")
        res = self.lazy()
        with open(self.final("tpl_a.mp4"), "wb") as fh:
            fh.write(b"corrupt cache")
        self.assertEqual(self.fetcher(res).ensure(res.registry.get("tpl_a")), "hash_mismatch")
        self.assertFalse(os.path.exists(self.final("tpl_a.mp4")))

    def test_a_file_missing_in_storage(self):
        self.put_registry([entry("tpl_a", self.dataA)])
        res = self.lazy()
        self.assertEqual(self.fetcher(res).ensure(res.registry.get("tpl_a")), "file_missing")

    def test_a_failure_is_forgotten_when_a_later_attempt_succeeds(self):
        self.put_registry([entry("tpl_a", self.dataA)])
        res = self.lazy()
        f = self.fetcher(res)
        self.assertEqual(f.ensure(res.registry.get("tpl_a")), "file_missing")
        self.put_file("tpl_a.mp4", self.dataA)                                   # published later
        self.assertEqual(f.ensure(res.registry.get("tpl_a")), "")
        self.assertEqual(f.summary(), {"fetched": 1, "reused": 0, "failed": {}})

    def test_a_oversized_file_is_refused(self):
        self.standard()
        res = self.lazy()
        with mock.patch.object(template_sync, "MAX_TEMPLATE_BYTES", 10):
            self.assertEqual(self.fetcher(res).ensure(res.registry.get("tpl_a")), "too_large")
        self.assertFalse(os.path.exists(self.final("tpl_a.mp4")))

    def test_transient_storage_errors_are_retried_with_backoff(self):
        self.standard()
        fl = FlakyStorage(self.storage)
        res = self.lazy(fl)
        fl.fail_n["templates/tpl_a.mp4"] = 2
        self.assertEqual(self.fetcher(res, fl).ensure(res.registry.get("tpl_a")), "")
        self.assertEqual(template_gets(fl), ["templates/tpl_a.mp4"] * 3)
        self.assertEqual(self.sleeps, [1.0, 2.0])

    def test_a_permanently_unavailable_file_gives_storage_unavailable_after_three_attempts(self):
        self.standard()
        fl = FlakyStorage(self.storage)
        res = self.lazy(fl)
        fl.always.add("templates/tpl_a.mp4")
        self.assertEqual(self.fetcher(res, fl).ensure(res.registry.get("tpl_a")), "storage_unavailable")
        self.assertEqual(template_gets(fl), ["templates/tpl_a.mp4"] * 3)
        self.assertFalse(os.path.exists(self.final("tpl_a.mp4")))

    def test_no_new_attempt_starts_after_the_deadline(self):
        self.standard()
        fl = FlakyStorage(self.storage)
        res = self.lazy(fl)
        fl.always.add("templates/tpl_a.mp4")
        f = self.fetcher(res, fl, deadline_s=0.0, clock=lambda: 100.0)
        self.assertEqual(f.ensure(res.registry.get("tpl_a")), "storage_unavailable")
        self.assertEqual(template_gets(fl), ["templates/tpl_a.mp4"])           # one attempt, no retry

    def test_concurrent_requests_for_one_template_fetch_it_once(self):
        self.standard()
        fl = SlowStorage(self.storage, "templates/tpl_a.mp4")
        res = self.lazy(fl)
        f = self.fetcher(res, fl)
        tpl = res.registry.get("tpl_a")
        results, barrier = [], threading.Barrier(6)

        def work():
            barrier.wait()
            results.append(f.ensure(tpl))
        threads = [threading.Thread(target=work) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual(results, [""] * 6)
        self.assertEqual(template_gets(fl), ["templates/tpl_a.mp4"])           # downloaded once, the other five found it in the cache
        with open(res.registry.verify(tpl), "rb") as fh:
            self.assertEqual(fh.read(), self.dataA)
        self.assertEqual(self.leftovers(), [])
        self.assertEqual(f.summary(), {"fetched": 1, "reused": 5, "failed": {}})

    def test_two_different_templates_do_not_block_each_other(self):
        self.standard()
        fl = SlowStorage(self.storage, "templates/tpl_a.mp4", delay=0.4)
        res = self.lazy(fl)
        f = self.fetcher(res, fl)
        done = {}
        ta = threading.Thread(target=lambda: done.setdefault("a", f.ensure(res.registry.get("tpl_a"))))
        ta.start()
        time.sleep(0.1)                                                          # tpl_a is now inside its slow read
        t0 = time.monotonic()
        self.assertEqual(f.ensure(res.registry.get("tpl_b")), "")
        self.assertLess(time.monotonic() - t0, 0.3)                              # tpl_b did not wait for tpl_a
        ta.join(10)
        self.assertEqual(done, {"a": ""})


class TestContactFiles(LazyCase):
    """A template whose parts carry contact protection needs its matte files too, fetched and verified the same way."""

    def setUp(self):
        super().setUp()
        self.dataD, self.matA, self.matB = b"duo-video" * 100, b"matte-A-bytes" * 100, b"matte-B-bytes" * 100
        contact = {"photo1": "A", "matte_a": {"file": "duo_c1_a.mp4", "sha256": sha(self.matA)}, "matte_b": {"file": "duo_c1_b.mp4", "sha256": sha(self.matB)}}
        self.put_registry([{"id": "duo", "file": "duo.mp4", "sha256": sha(self.dataD), "frames": 100, "fps": 25, "width": 160, "height": 284, "mask": "box", "faces": 2,
                            "segments": [{"start": 0, "end": 40}, {"start": 40, "end": 100, "mask": "region", "face_slots": POS, "contact": contact}]}])
        self.put_file("duo.mp4", self.dataD)

    def test_the_matte_files_are_fetched_with_the_template(self):
        self.put_file("duo_c1_a.mp4", self.matA)
        self.put_file("duo_c1_b.mp4", self.matB)
        fl = FlakyStorage(self.storage)
        res = self.lazy(fl)
        self.assertEqual(fl.gets, [REGISTRY_KEY])
        t = res.registry.get("duo")
        self.assertEqual(self.fetcher(res, fl).ensure(t), "")
        self.assertEqual(sorted(template_gets(fl)), ["templates/duo.mp4", "templates/duo_c1_a.mp4", "templates/duo_c1_b.mp4"])
        paths = res.registry.verify_contact(t)                                   # the registry's own check passes on the fetched mattes
        self.assertEqual(sorted(paths), ["duo_c1_a.mp4", "duo_c1_b.mp4"])

    def test_a_missing_matte_file_makes_the_template_unavailable(self):
        self.put_file("duo_c1_a.mp4", self.matA)
        res = self.lazy()
        f = self.fetcher(res)
        self.assertEqual(f.ensure(res.registry.get("duo")), "contact_file_missing")
        self.assertEqual(f.summary()["failed"], {"duo": "contact_file_missing"})

    def test_a_matte_file_with_the_wrong_hash_is_refused_and_not_kept(self):
        self.put_file("duo_c1_a.mp4", self.matA)
        self.put_file("duo_c1_b.mp4", b"WRONG")
        res = self.lazy()
        self.assertEqual(self.fetcher(res).ensure(res.registry.get("duo")), "hash_mismatch")
        self.assertFalse(os.path.exists(self.final("duo_c1_b.mp4")))
        self.assertEqual(self.leftovers(), [])


class TestLazyThroughTheWorker(SyncCase):
    """build_components + Runtime + a real job through the fake runner."""

    def cfg(self, **over):
        env = {"STORAGE_BACKEND": "local", "LOCAL_STORAGE_DIR": os.path.join(self.root, "storage"), "JOBS_DB_PATH": os.path.join(self.root, "jobs.sqlite"),
               "WORK_DIR": os.path.join(self.root, "work"), "COST_LOG": os.path.join(self.root, "cost.jsonl"), "TEMPLATES_SOURCE": "storage",
               "TEMPLATES_CACHE_DIR": self.cache}
        env.update(over)
        return config_from_env(env), env

    def build(self, storage=None, **over):
        cfg, env = self.cfg(**over)
        kw = {"storage": storage} if storage is not None else {}
        comp = build_components(cfg, env, runner=FakeRunner("ok"), checker=FakeChecker(True), finalizer=FakeFinalizer(), decoder=FakeDecoder(), models=FakeModelPreflight(), **kw)
        self.addCleanup(comp.store.close)
        return cfg, comp

    def submit(self, comp, tid="tpl_a", user="u1"):
        """A new user gives a new job: the same user with the same template and photo would get the finished job back (idempotency)."""
        return JobService(comp.store, comp.storage, comp.registry, comp.limits).submit(user, tid, make_jpeg(800, 1000), True).job_id

    def stages(self):
        with open(os.path.join(self.root, "cost.jsonl"), encoding="utf-8") as fh:
            return [json.loads(line) for line in fh][-1]["stage_seconds"]

    def test_config_defaults_and_errors(self):
        self.assertEqual(config_from_env({})["templates_fetch"], "eager")
        self.assertEqual(config_from_env({"TEMPLATES_FETCH": ""})["templates_fetch"], "eager")
        c, _ = self.cfg(TEMPLATES_FETCH="lazy")
        self.assertEqual(c["templates_fetch"], "lazy")
        for bad in ({"TEMPLATES_FETCH": "lazzy"}, {"TEMPLATES_FETCH": "LAZY"}, {"TEMPLATES_FETCH": "lazy", "TEMPLATES_SOURCE": "local"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.cfg(**bad)

    def test_the_default_is_eager_and_nothing_changes(self):
        self.standard()
        cfg, comp = self.build()
        self.assertIsNone(comp.template_fetcher)
        self.assertEqual(comp.template_sync["downloaded"], 2)
        self.assertTrue(os.path.exists(os.path.join(self.cache, "tpl_a.mp4")) and os.path.exists(os.path.join(self.cache, "tpl_b.mp4")))
        out = Runtime(comp, cfg).handle({"id": "x", "input": {"job_id": self.submit(comp)}})
        self.assertEqual(out["state"], "completed")
        self.assertNotIn("template_fetch", self.stages())

    def test_a_lazy_job_completes_and_fetches_only_its_own_template(self):
        self.standard()
        cfg, comp = self.build(TEMPLATES_FETCH="lazy")
        self.assertIsNotNone(comp.template_fetcher)
        self.assertEqual((comp.registry.ids(), comp.template_sync["mode"]), (["tpl_a", "tpl_b"], "lazy"))
        self.assertEqual([n for n in os.listdir(self.cache) if n.endswith(".mp4")], [])
        rt = Runtime(comp, cfg)
        out = rt.handle({"id": "x", "input": {"job_id": self.submit(comp, "tpl_a")}})
        self.assertEqual((out["state"], out["output_ready"]), ("completed", True))
        self.assertEqual([n for n in os.listdir(self.cache) if n.endswith(".mp4")], ["tpl_a.mp4"])
        st = self.stages()
        self.assertIn("template_fetch", st)
        self.assertIn("template_verify", st)
        h = rt.health()
        self.assertTrue(h["ok"])
        self.assertEqual((h["templates"], h["template_sync"]["mode"], h["template_sync"]["fetched"], h["template_sync"]["failed"]), (2, "lazy", 1, {}))

    def test_the_second_job_for_the_same_template_reads_no_template_from_storage(self):
        self.standard()
        fl = FlakyStorage(LocalStorage(os.path.join(self.root, "storage")))
        cfg, comp = self.build(storage=fl, TEMPLATES_FETCH="lazy")
        rt = Runtime(comp, cfg)
        for user in ("u1", "u2"):
            self.assertEqual(rt.handle({"id": "x", "input": {"job_id": self.submit(comp, user=user)}})["state"], "completed")
        self.assertEqual(template_gets(fl), ["templates/tpl_a.mp4"])
        self.assertEqual(rt.health()["template_sync"]["reused"], 1)

    def test_a_second_template_is_fetched_when_a_job_needs_it(self):
        self.standard()
        fl = FlakyStorage(LocalStorage(os.path.join(self.root, "storage")))
        cfg, comp = self.build(storage=fl, TEMPLATES_FETCH="lazy")
        rt = Runtime(comp, cfg)
        for tid in ("tpl_a", "tpl_b"):
            self.assertEqual(rt.handle({"id": "x", "input": {"job_id": self.submit(comp, tid)}})["state"], "completed")
        self.assertEqual(template_gets(fl), ["templates/tpl_a.mp4", "templates/tpl_b.mp4"])

    def test_a_missing_template_file_fails_the_job_with_template_invalid_and_is_not_retried(self):
        self.put_registry([entry("tpl_a", self.dataA)])                          # registry only
        cfg, comp = self.build(TEMPLATES_FETCH="lazy")
        out = Runtime(comp, cfg).handle({"id": "x", "input": {"job_id": self.submit(comp)}})
        self.assertEqual((out["state"], out["code"], out["attempts"]), ("failed", "TEMPLATE_INVALID", 1))   # one attempt: not retryable
        self.assertFalse(is_retryable(Code.TEMPLATE_INVALID))
        self.assertIn("template_fetch", self.stages())                           # the stage is recorded also for a failed attempt

    def test_a_corrupted_template_in_storage_fails_the_job_and_leaves_no_file(self):
        self.standard()
        self.put_file("tpl_a.mp4", b"CORRUPTED IN STORAGE")
        cfg, comp = self.build(TEMPLATES_FETCH="lazy")
        out = Runtime(comp, cfg).handle({"id": "x", "input": {"job_id": self.submit(comp)}})
        self.assertEqual((out["state"], out["code"], out["attempts"]), ("failed", "TEMPLATE_INVALID", 1))
        self.assertFalse(os.path.exists(os.path.join(self.cache, "tpl_a.mp4")))

    def test_storage_trouble_while_fetching_is_retried_and_the_second_attempt_succeeds(self):
        self.standard()
        fl = FlakyStorage(LocalStorage(os.path.join(self.root, "storage")))
        cfg, comp = self.build(storage=fl, TEMPLATES_FETCH="lazy")
        rt = Runtime(comp, cfg)
        fl.fail_n["templates/tpl_a.mp4"] = 3                                     # all three reads of the first attempt fail, the retry of the job finds storage back
        out = rt.handle({"id": "x", "input": {"job_id": self.submit(comp)}})
        self.assertEqual((out["state"], out["attempts"]), ("completed", 2))
        self.assertTrue(is_retryable(Code.STORAGE_ERROR))
        self.assertEqual(rt.health()["template_sync"]["failed"], {})              # the failure was forgotten after the success

    def test_storage_that_stays_down_ends_in_storage_error_after_the_attempts(self):
        self.standard()
        fl = FlakyStorage(LocalStorage(os.path.join(self.root, "storage")))
        cfg, comp = self.build(storage=fl, TEMPLATES_FETCH="lazy")
        fl.always.add("templates/tpl_a.mp4")
        out = Runtime(comp, cfg).handle({"id": "x", "input": {"job_id": self.submit(comp)}})
        self.assertEqual((out["state"], out["code"], out["attempts"]), ("failed", "STORAGE_ERROR", 2))
        self.assertFalse(os.path.exists(os.path.join(self.cache, "tpl_a.mp4")))

    def test_an_unknown_template_id_is_still_refused_by_the_registry(self):
        self.standard()
        cfg, comp = self.build(TEMPLATES_FETCH="lazy")
        from worker.errors import JobError
        with self.assertRaises(JobError) as cm:
            comp.registry.get("nope")
        self.assertEqual(cm.exception.code, Code.TEMPLATE_INVALID)


if __name__ == "__main__":
    unittest.main()
