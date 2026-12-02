"""Template fetch at start-up (Gate 2B-local): local-folder storage only, no network, no GPU, no RunPod."""
import hashlib
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from worker import serverless
from worker.config import Limits
from worker.fakes import FakeChecker, FakeDecoder, FakeFinalizer, FakeModelPreflight, FakeRunner
from worker.serverless import build_components, config_from_env, make_limits, Runtime
from worker.service import JobService
from worker.storage import LocalStorage, Storage, StorageError, StorageNotFound, validate_key
from worker.template_sync import REGISTRY_KEY, TemplateSyncError, publish_templates, sync_templates
from worker.tests.helpers import make_jpeg

LIM = Limits(job_timeout_s=5, lease_s=20, heartbeat_s=0.05, max_attempts=2)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def entry(tid, data, name=None, **kw):
    e = {"id": tid, "file": name or tid + ".mp4", "sha256": sha(data), "frames": 100, "fps": 25, "width": 720, "height": 1280, "mask": "box"}
    e.update(kw)
    return e


class FlakyStorage(Storage):
    """Wraps a real storage and injects faults per key: fail_n[key] = number of StorageError raised before success; always[key] = always StorageError."""
    def __init__(self, inner):
        self.inner, self.fail_n, self.always, self.gets = inner, {}, set(), []

    def get_file(self, key, dest):
        self.gets.append(key)
        if key in self.always:
            raise StorageError("down")
        if self.fail_n.get(key, 0) > 0:
            self.fail_n[key] -= 1
            raise StorageError("blip")
        return self.inner.get_file(key, dest)

    def put_bytes(self, key, data): return self.inner.put_bytes(key, data)
    def put_file(self, key, src): return self.inner.put_file(key, src)
    def delete(self, key): return self.inner.delete(key)
    def exists(self, key): return self.inner.exists(key)
    def list_keys(self, prefix): return self.inner.list_keys(prefix)


class SyncCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="wk_sync_")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.storage = LocalStorage(os.path.join(self.root, "storage"))
        self.cache = os.path.join(self.root, "cache")
        self.dataA, self.dataB = b"template-A-bytes" * 100, b"template-B-bytes" * 100
        self.sleeps = []

    def put_registry(self, entries, raw=None):
        body = raw if raw is not None else json.dumps({"templates": entries}).encode()
        self.storage.put_bytes(REGISTRY_KEY, body)
        return body

    def put_file(self, name, data):
        self.storage.put_bytes("templates/" + name, data)

    def standard(self):
        self.put_registry([entry("tpl_a", self.dataA), entry("tpl_b", self.dataB)])
        self.put_file("tpl_a.mp4", self.dataA)
        self.put_file("tpl_b.mp4", self.dataB)

    def sync(self, storage=None, **kw):
        return sync_templates(storage or self.storage, self.cache, LIM, sleep=self.sleeps.append, **kw)

    def leftovers(self):
        return sorted(n for n in os.listdir(self.cache) if n.startswith(".dl-"))


class TestSuccess(SyncCase):
    def test_fetches_and_verifies_every_template(self):
        self.standard()
        res = self.sync()
        self.assertEqual((res.registry.ids(), sorted(res.downloaded), res.cached, res.unavailable), (["tpl_a", "tpl_b"], ["tpl_a", "tpl_b"], [], {}))
        for tid, data in (("tpl_a", self.dataA), ("tpl_b", self.dataB)):
            p = res.registry.verify(res.registry.get(tid))                 # the registry's own hash check passes on the fetched file
            with open(p, "rb") as fh:
                self.assertEqual(fh.read(), data)
        self.assertEqual(self.leftovers(), [])
        self.assertEqual(res.summary(), {"source": "storage", "loaded": 2, "downloaded": 2, "cached": 0, "unavailable": {}})

    def test_warm_cache_downloads_only_the_registry(self):
        self.standard()
        self.sync()
        fl = FlakyStorage(self.storage)
        res = self.sync(fl)
        self.assertEqual((sorted(res.cached), res.downloaded), (["tpl_a", "tpl_b"], []))
        self.assertEqual(fl.gets, [REGISTRY_KEY])

    def test_corrupted_cache_file_is_replaced_from_storage(self):
        self.standard()
        self.sync()
        with open(os.path.join(self.cache, "tpl_a.mp4"), "wb") as fh:
            fh.write(b"bit rot")
        res = self.sync()
        self.assertEqual((sorted(res.cached), res.downloaded), (["tpl_b"], ["tpl_a"]))
        with open(os.path.join(self.cache, "tpl_a.mp4"), "rb") as fh:
            self.assertEqual(fh.read(), self.dataA)

    def test_inactive_templates_are_not_fetched(self):
        self.put_registry([entry("tpl_a", self.dataA), entry("tpl_off", b"x", active=False)])
        self.put_file("tpl_a.mp4", self.dataA)
        fl = FlakyStorage(self.storage)
        res = self.sync(fl)
        self.assertEqual(res.registry.ids(), ["tpl_a"])
        self.assertNotIn("templates/tpl_off.mp4", fl.gets)

    def test_stale_temp_files_from_an_interrupted_start_are_removed(self):
        self.standard()
        os.makedirs(self.cache)
        with open(os.path.join(self.cache, ".dl-deadbeef"), "wb") as fh:
            fh.write(b"partial")
        self.sync()
        self.assertEqual(self.leftovers(), [])

    def test_registry_pin_accepts_the_right_hash(self):
        self.standard()
        raw = self.put_registry([entry("tpl_a", self.dataA)])
        self.assertEqual(self.sync(registry_sha256=sha(raw)).registry.ids(), ["tpl_a"])


class TestPartialFailures(SyncCase):
    def test_corrupted_file_in_storage_is_excluded_and_never_reaches_its_final_path(self):
        self.standard()
        self.put_file("tpl_b.mp4", b"CORRUPTED")
        res = self.sync()
        self.assertEqual((res.registry.ids(), res.unavailable), (["tpl_a"], {"tpl_b": "hash_mismatch"}))
        self.assertFalse(os.path.exists(os.path.join(self.cache, "tpl_b.mp4")))
        self.assertEqual(self.leftovers(), [])
        with self.assertRaises(Exception):
            res.registry.get("tpl_b")                                     # a job for it is refused as TEMPLATE_INVALID

    def test_missing_file_in_storage_is_excluded(self):
        self.standard()
        self.storage.delete("templates/tpl_a.mp4")
        res = self.sync()
        self.assertEqual((res.registry.ids(), res.unavailable), (["tpl_b"], {"tpl_a": "file_missing"}))

    def test_a_corrupted_cache_file_that_cannot_be_replaced_is_removed_not_kept(self):
        self.standard()
        self.sync()
        with open(os.path.join(self.cache, "tpl_a.mp4"), "wb") as fh:
            fh.write(b"bit rot")
        self.storage.delete("templates/tpl_a.mp4")
        res = self.sync()
        self.assertEqual(res.unavailable, {"tpl_a": "file_missing"})
        self.assertFalse(os.path.exists(os.path.join(self.cache, "tpl_a.mp4")))

    def test_transient_storage_errors_are_retried_with_backoff(self):
        self.standard()
        fl = FlakyStorage(self.storage)
        fl.fail_n["templates/tpl_a.mp4"] = 2
        fl.fail_n[REGISTRY_KEY] = 1
        res = self.sync(fl)
        self.assertEqual(res.registry.ids(), ["tpl_a", "tpl_b"])
        self.assertEqual(self.sleeps, [1.0, 1.0, 2.0])                    # registry once, tpl_a twice (1 s then 2 s)

    def test_permanently_unavailable_file_is_excluded_after_three_attempts(self):
        self.standard()
        fl = FlakyStorage(self.storage)
        fl.always.add("templates/tpl_b.mp4")
        res = self.sync(fl)
        self.assertEqual((res.registry.ids(), res.unavailable), (["tpl_a"], {"tpl_b": "storage_unavailable"}))
        self.assertEqual(fl.gets.count("templates/tpl_b.mp4"), 3)
        self.assertEqual(self.leftovers(), [])

    def test_names_that_are_not_flat_mp4_names_are_excluded_without_touching_storage(self):
        for bad in ("sub/dir.mp4", ".hidden.mp4", "x.exe", "a" * 120 + ".mp4"):
            with self.subTest(bad=bad):
                self.put_registry([entry("tpl_a", self.dataA), entry("tpl_bad", b"x", name=bad)])
                self.put_file("tpl_a.mp4", self.dataA)
                fl = FlakyStorage(self.storage)
                res = sync_templates(fl, os.path.join(self.root, "c-" + str(abs(hash(bad)))), LIM, sleep=self.sleeps.append)
                self.assertEqual((res.registry.ids(), res.unavailable), (["tpl_a"], {"tpl_bad": "bad_file_name"}))
                self.assertEqual(fl.gets, [REGISTRY_KEY, "templates/tpl_a.mp4"])

    def test_a_path_that_escapes_the_folder_makes_the_whole_registry_invalid(self):
        self.put_registry([entry("tpl_bad", b"x", name="../evil.mp4")])
        with self.assertRaises(TemplateSyncError) as cm:
            self.sync()
        self.assertEqual(cm.exception.code, "registry_invalid")


class TestFatalFailures(SyncCase):
    def code(self, **kw):
        with self.assertRaises(TemplateSyncError) as cm:
            self.sync(**kw)
        return cm.exception.code

    def test_registry_missing(self):
        self.assertEqual(self.code(), "registry_missing")

    def test_registry_storage_down_after_retries(self):
        self.standard()
        fl = FlakyStorage(self.storage)
        fl.always.add(REGISTRY_KEY)
        self.assertEqual(self.code(storage=fl), "storage_unavailable")
        self.assertEqual(self.sleeps, [1.0, 2.0])

    def test_registry_not_json_or_wrong_shape_or_invalid_entries(self):
        for raw in (b"not json", b"\xff\xfe", b"[]", b'{"templates": 5}', b'{"templates": [{"id": "x"}]}', b'{"nope": 1}'):
            with self.subTest(raw=raw):
                self.put_registry(None, raw=raw)
                self.assertEqual(self.code(), "registry_invalid")

    def test_too_long_template_and_duplicate_ids_are_invalid(self):
        self.put_registry([entry("tpl_a", self.dataA, frames=1000)])        # 40 s > the 10 s limit
        self.assertEqual(self.code(), "registry_invalid")
        self.put_registry([entry("tpl_a", self.dataA), entry("tpl_a", self.dataB, name="other.mp4")])
        self.assertEqual(self.code(), "registry_invalid")

    def test_oversized_registry_is_refused(self):
        self.put_registry(None, raw=b" " * (1 << 20) + b"{}")
        self.assertEqual(self.code(), "registry_invalid")

    def test_registry_pin_mismatch_refuses_a_tampered_registry(self):
        self.standard()
        self.assertEqual(self.code(registry_sha256="0" * 64), "registry_hash_mismatch")

    def test_bad_pin_value_is_a_configuration_error(self):
        with self.assertRaises(ValueError):
            self.sync(registry_sha256="XYZ")

    def test_no_usable_template_fails_startup(self):
        self.standard()
        self.put_file("tpl_a.mp4", b"bad")
        self.storage.delete("templates/tpl_b.mp4")
        self.assertEqual(self.code(), "no_usable_templates")
        self.assertEqual(sorted(n for n in os.listdir(self.cache)), [])    # nothing unverified is left behind

    def test_error_text_carries_only_the_code(self):
        self.put_registry(None, raw=b"not json /secret/path")
        with self.assertRaises(TemplateSyncError) as cm:
            self.sync()
        self.assertEqual(str(cm.exception), "registry_invalid")


class TestPublishAndKeys(SyncCase):
    def make_local(self):
        src = os.path.join(self.root, "src")
        os.makedirs(src)
        for n, d in (("tpl_a.mp4", self.dataA), ("tpl_b.mp4", self.dataB)):
            with open(os.path.join(src, n), "wb") as fh:
                fh.write(d)
        reg = os.path.join(src, "registry.json")
        with open(reg, "w") as fh:
            json.dump({"templates": [entry("tpl_a", self.dataA), entry("tpl_b", self.dataB)]}, fh)
        return reg, src

    def test_publish_then_sync_round_trip_and_registry_goes_last(self):
        reg, src = self.make_local()
        order = []
        real = self.storage.put_file
        with mock.patch.object(self.storage, "put_file", side_effect=lambda k, p: (order.append(k), real(k, p))[1]):
            ids = publish_templates(self.storage, reg, src, LIM)
        self.assertEqual((ids, order[-1]), (["tpl_a", "tpl_b"], REGISTRY_KEY))
        self.assertEqual(self.sync().registry.ids(), ["tpl_a", "tpl_b"])

    def test_publish_refuses_a_template_whose_file_does_not_match_its_hash(self):
        reg, src = self.make_local()
        with open(os.path.join(src, "tpl_a.mp4"), "wb") as fh:
            fh.write(b"changed")
        with self.assertRaises(Exception):
            publish_templates(self.storage, reg, src, LIM)
        self.assertFalse(self.storage.exists(REGISTRY_KEY))                 # nothing half-published

    def test_template_keys_are_validated_strictly_and_uploads_rules_are_unchanged(self):
        for k in ("templates/registry.json", "templates/m3_a-1.mp4", "uploads/" + "a" * 24 + ".jpg", "outputs/" + "b" * 24 + ".mp4"):
            validate_key(k)
        for k in ("templates/../x.mp4", "templates/a/b.mp4", "templates/.h.mp4", "templates/x.exe", "templates/" + "a" * 120 + ".mp4", "/templates/x.mp4", "templates/x.mp4/",
                  "template/x.mp4", "uploads/../x", "templates/x.mp4\n"):
            with self.subTest(k=k), self.assertRaises(StorageError):
                validate_key(k)


class TestStartupIntegration(SyncCase):
    def cfg(self, **over):
        env = {"STORAGE_BACKEND": "local", "LOCAL_STORAGE_DIR": os.path.join(self.root, "storage"), "JOBS_DB_PATH": os.path.join(self.root, "jobs.sqlite"),
               "WORK_DIR": os.path.join(self.root, "work"), "COST_LOG": os.path.join(self.root, "cost.jsonl"), "TEMPLATES_SOURCE": "storage",
               "TEMPLATES_CACHE_DIR": self.cache}
        env.update(over)
        return config_from_env(env), env

    def build(self, **over):
        cfg, env = self.cfg(**over)
        return cfg, build_components(cfg, env, runner=FakeRunner("ok"), checker=FakeChecker(True), finalizer=FakeFinalizer(), decoder=FakeDecoder(), models=FakeModelPreflight())

    def test_config_defaults_and_errors(self):
        self.assertEqual(config_from_env({})["templates_source"], "local")
        c, _ = self.cfg()
        self.assertEqual((c["templates_source"], c["templates_cache_dir"], c["templates_registry_sha256"]), ("storage", self.cache, None))
        for bad in ({"TEMPLATES_SOURCE": "s3"}, {"TEMPLATES_REGISTRY_SHA256": "abc"}, {"TEMPLATES_REGISTRY_SHA256": "G" * 64}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.cfg(**bad)

    def test_startup_fetches_templates_then_a_job_runs_with_a_fetched_template(self):
        self.standard()
        cfg, comp = None, None
        cfg, comp = self.build()
        self.addCleanup(comp.store.close)
        self.assertEqual(comp.registry.ids(), ["tpl_a", "tpl_b"])
        self.assertEqual(comp.template_sync["downloaded"], 2)
        svc = JobService(comp.store, comp.storage, comp.registry, comp.limits)
        jid = svc.submit("u1", "tpl_a", make_jpeg(800, 1000), True).job_id
        rt = Runtime(comp, cfg)
        out = rt.handle({"id": "x", "input": {"job_id": jid}})
        self.assertEqual((out["state"], out["output_ready"]), ("completed", True))
        h = rt.health()
        self.assertTrue(h["ok"])
        self.assertEqual(h["template_sync"]["unavailable"], {})
        self.assertEqual(h["templates"], 2)

    def test_health_reports_an_excluded_template_by_id_and_code_only(self):
        self.standard()
        self.put_file("tpl_b.mp4", b"CORRUPTED")
        cfg, comp = self.build()
        self.addCleanup(comp.store.close)
        h = Runtime(comp, cfg).health()
        self.assertEqual((h["templates"], h["template_sync"]["unavailable"]), (1, {"tpl_b": "hash_mismatch"}))

    def test_startup_fails_clearly_when_nothing_is_usable_and_the_cli_exits_4(self):
        import io
        from contextlib import redirect_stdout
        self.put_registry([entry("tpl_a", self.dataA)])                       # registry but no file in storage
        _, env = self.cfg()
        serverless.set_runtime(None)
        self.addCleanup(serverless.set_runtime, None)
        buf = io.StringIO()
        with mock.patch.dict(os.environ, env), redirect_stdout(buf):
            code = serverless.main(["--health"])
        self.assertEqual((code, json.loads(buf.getvalue())), (3, {"error": "internal_error"}))
        import sys
        import types
        fake = types.ModuleType("runpod")
        fake.serverless = types.SimpleNamespace(start=lambda cfg: self.fail("must not start"), progress_update=lambda a, b: None)
        buf = io.StringIO()
        with mock.patch.dict(os.environ, env), mock.patch.dict(sys.modules, {"runpod": fake}), redirect_stdout(buf):
            code = serverless.main([])
        self.assertEqual((code, json.loads(buf.getvalue())), (4, {"error": "start_failed"}))
        self.assertNotIn(self.root, buf.getvalue())

    def test_local_source_is_unchanged_and_ignores_storage(self):
        src = os.path.join(self.root, "tpls")
        os.makedirs(src)
        with open(os.path.join(src, "tpl_a.mp4"), "wb") as fh:
            fh.write(self.dataA)
        with open(os.path.join(self.root, "templates.json"), "w") as fh:
            json.dump({"templates": [entry("tpl_a", self.dataA)]}, fh)
        cfg, comp = self.build(TEMPLATES_SOURCE="local", TEMPLATES_JSON=os.path.join(self.root, "templates.json"), TEMPLATES_ROOT=src)
        self.addCleanup(comp.store.close)
        self.assertEqual((comp.registry.ids(), comp.template_sync), (["tpl_a"], None))
        self.assertNotIn("template_sync", Runtime(comp, cfg).health())


if __name__ == "__main__":
    unittest.main()
