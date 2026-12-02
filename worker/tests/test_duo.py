"""Two-person ("duo") templates: TWO source photos on one template, one per dancer. Local, CPU only, fakes only (no FaceFusion, no GPU, no real faces).
The real FaceFusion behaviour of the two passes (reference-face tracking per dancer) is UNVERIFIED until a Pod test; these tests prove the worker's own logic:
template metadata, the two commands, the runner's two passes and error codes, the second photo's validation, storage, deletion and the second 18+ confirmation."""
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import unittest

from worker.config import FaceSlot, Limits
from worker.decode import DecodeChecker
from worker.errors import Code, JobError, category, is_retryable, user_message
from worker.fakes import FakeRunner
from worker.janitor import Janitor
from worker.jobs import JobStore
from worker.runner import FaceFusionRunner, RunnerCancelled, RunnerFailure, RunnerTimeout, RunSpec, build_duo_commands, build_facefusion_command
from worker.storage import StorageError, validate_key
from worker.templates import Template, TemplateRegistry
from worker.tests.helpers import Env, SMALL, make_jpeg

SLOTS = (FaceSlot(position=0), FaceSlot(position=1))


class NoGpu:
    def start(self):
        return self

    def stop(self):
        return 11.0, 22.0


def tpl_json(**over):
    e = {"id": "duo_a", "file": "duo_a.mp4", "sha256": "0" * 64, "frames": 100, "fps": 25, "width": 720, "height": 1280, "mask": "box", "faces": 2}
    e.update(over)
    return {"templates": [e]}


def load(doc, root="/nonexistent"):
    return TemplateRegistry.from_document(doc, root, SMALL)


class TestTemplateMetadata(unittest.TestCase):
    def test_a_one_person_entry_is_unchanged_by_default(self):
        reg = load(tpl_json(faces=1))
        t = reg.get("duo_a")
        self.assertEqual((t.faces, t.face_slots), (1, None))
        e = tpl_json()["templates"][0]
        del e["faces"]
        self.assertEqual(load({"templates": [e]}).get("duo_a").faces, 1)

    def test_a_duo_gets_the_left_right_default_slots(self):
        t = load(tpl_json()).get("duo_a")
        self.assertEqual((t.faces, t.face_slots), (2, (FaceSlot(order="left-right", position=0, reference_frame=0, distance=0.3), FaceSlot(order="left-right", position=1, reference_frame=0, distance=0.3))))

    def test_custom_slots_are_read(self):
        t = load(tpl_json(face_slots=[{"order": "right-left", "position": 0, "reference_frame": 12, "distance": 0.25}, {"order": "left-right", "position": 0}])).get("duo_a")
        self.assertEqual(t.face_slots[0], FaceSlot(order="right-left", position=0, reference_frame=12, distance=0.25))
        self.assertEqual(t.face_slots[1], FaceSlot(order="left-right", position=0))

    def test_bad_metadata_is_refused(self):
        bad = [dict(faces=3), dict(faces=0), dict(faces=True), dict(faces="2"), dict(faces=1, face_slots=[{}, {}]),
               dict(face_slots=[{}]), dict(face_slots=[{}, {}, {}]), dict(face_slots="x"), dict(face_slots=[{}, "x"]),
               dict(face_slots=[{"order": "diagonal"}, {}]), dict(face_slots=[{"position": 10}, {}]), dict(face_slots=[{"position": -1}, {}]),
               dict(face_slots=[{"position": True}, {}]), dict(face_slots=[{"reference_frame": -1}, {"position": 1}]), dict(face_slots=[{"distance": 1.5}, {"position": 1}]),
               dict(face_slots=[{"distance": "0.3"}, {"position": 1}]), dict(face_slots=[{"surprise": 1}, {"position": 1}]), dict(face_slots=[{"position": 0}, {"position": 0}])]
        for over in bad:
            with self.subTest(over=over), self.assertRaises(ValueError):
                load(tpl_json(**over))

    def test_direct_construction_is_validated_too(self):
        with self.assertRaises(ValueError):
            TemplateRegistry({"x": Template("x", "x.mp4", "0" * 64, 100, 25.0, 720, 1280, "box", faces=2)}, "/tmp", SMALL)             # a duo without slots
        with self.assertRaises(ValueError):
            TemplateRegistry({"x": Template("x", "x.mp4", "0" * 64, 100, 25.0, 720, 1280, "box", faces=1, face_slots=SLOTS)}, "/tmp", SMALL)

    def test_the_registry_json_the_storage_sync_uses_carries_the_fields(self):
        from worker.template_sync import sync_templates
        from worker.storage import LocalStorage
        d = tempfile.mkdtemp(prefix="wk_duo_sync_")
        self.addCleanup(shutil.rmtree, d, True)
        data = b"duo template bytes" * 50
        st = LocalStorage(os.path.join(d, "s"))
        st.put_bytes("templates/duo_a.mp4", data)
        doc = tpl_json(sha256=hashlib.sha256(data).hexdigest(), face_slots=[{"position": 0}, {"position": 1, "distance": 0.2}])
        st.put_bytes("templates/registry.json", json.dumps(doc).encode())
        res = sync_templates(st, os.path.join(d, "cache"), SMALL, sleep=lambda s: None)
        t = res.registry.get("duo_a")
        self.assertEqual((t.faces, t.face_slots[1].distance), (2, 0.2))


class TestSlotAndKeys(unittest.TestCase):
    def test_slot_defaults_are_faceFusions_own(self):
        s = FaceSlot()
        self.assertEqual((s.order, s.position, s.reference_frame, s.distance), ("left-right", 0, 0, 0.3))

    def test_every_order_faceFusion_offers_is_accepted(self):
        for o in ("left-right", "right-left", "top-bottom", "bottom-top", "small-large", "large-small", "best-worst", "worst-best"):
            FaceSlot(order=o)

    def test_the_second_photo_key_is_accepted_and_nothing_else_widens(self):
        j = "ab" * 12
        for k in ("uploads/%s.jpg" % j, "uploads/%s_2.jpg" % j, "uploads/%s_2.png" % j, "outputs/%s.mp4" % j, "templates/registry.json"):
            validate_key(k)
        for k in ("uploads/%s_3.jpg" % j, "uploads/%s_2_2.jpg" % j, "uploads/%s__2.jpg" % j, "outputs/%s_2.mp4" % j, "uploads/%s_2" % j, "uploads/%s_2.jpg\n" % j, "uploads/%s2.jpg" % j):
            with self.subTest(k=k), self.assertRaises(StorageError):
                validate_key(k)

    def test_the_new_error_codes_are_user_safe(self):
        self.assertIn("second photo", user_message(Code.NO_FACE_2))
        self.assertIn("two different photos", user_message(Code.SAME_PHOTO))
        for c in (Code.NO_FACE_2, Code.SAME_PHOTO):
            self.assertEqual((category(c), is_retryable(c)), ("photo", False))
            for leak in ("pass", "facefusion", "slot", "reference", "worker"):
                self.assertNotIn(leak, user_message(c).lower())


class TestDuoCommands(unittest.TestCase):
    def spec(self, mask="box", temp="/w/ff_temp"):
        return RunSpec("j", "/w/source.jpg", "/t/duo.mp4", "/w/render.mp4", mask, 100, temp, "/w/source2.jpg", SLOTS)

    def test_pass_1_and_pass_2_are_the_one_person_command_with_only_the_face_selection_changed(self):
        for mask in ("box", "occlusion"):
            c1, c2 = build_duo_commands(self.spec(mask), "python", "/w/ff_temp/pass1.mp4")
            one = build_facefusion_command(RunSpec("j", "/w/source.jpg", "/t/duo.mp4", "/w/ff_temp/pass1.mp4", mask, 100, os.path.join("/w/ff_temp", "pass1")))
            two = build_facefusion_command(RunSpec("j", "/w/source2.jpg", "/w/ff_temp/pass1.mp4", "/w/render.mp4", mask, 100, os.path.join("/w/ff_temp", "pass2")))
            sel = lambda slot: ["--face-selector-mode", "reference", "--face-selector-order", slot.order, "--reference-face-position", str(slot.position),  # noqa: E731
                                "--reference-frame-number", str(slot.reference_frame), "--reference-face-distance", "0.3"]
            for got, base, slot in ((c1, one, SLOTS[0]), (c2, two, SLOTS[1])):
                i = base.index("--face-selector-mode")
                self.assertEqual(got, base[:i] + sel(slot) + base[i + 4:])

    def test_the_two_passes_use_the_right_photo_target_and_output(self):
        c1, c2 = build_duo_commands(self.spec(), "python", "/w/ff_temp/pass1.mp4")
        v = lambda c, f: c[c.index(f) + 1]  # noqa: E731
        self.assertEqual((v(c1, "-s"), v(c1, "-t"), v(c1, "-o")), ("/w/source.jpg", "/t/duo.mp4", "/w/ff_temp/pass1.mp4"))
        self.assertEqual((v(c2, "-s"), v(c2, "-t"), v(c2, "-o")), ("/w/source2.jpg", "/w/ff_temp/pass1.mp4", "/w/render.mp4"))
        self.assertEqual((v(c1, "--reference-face-position"), v(c2, "--reference-face-position")), ("0", "1"))
        self.assertEqual((v(c1, "--temp-path"), v(c2, "--temp-path")), (os.path.join("/w/ff_temp", "pass1"), os.path.join("/w/ff_temp", "pass2")))

    def test_nothing_unapproved_is_added(self):
        for c in build_duo_commands(self.spec("occlusion"), "python"):
            text = " ".join(c)
            for forbidden in ("face_enhancer", "face-swapper-weight", "expression", "frame-enhancer", "skip-download", "--open-browser", "face-selector-gender"):
                self.assertNotIn(forbidden, text)
            self.assertIn("--face-mask-types box occlusion --face-occluder-model xseg_1", text)

    def test_pixel_boost_512_is_in_both_passes(self):
        for mask in ("occlusion", "box"):
            for c in build_duo_commands(self.spec(mask), "python"):
                self.assertEqual(c.count("--face-swapper-pixel-boost"), 1)
                self.assertEqual(c[c.index("--face-swapper-pixel-boost") + 1], "512x512")

    def test_a_job_without_a_second_photo_or_slots_is_refused(self):
        for sp in (RunSpec("j", "S", "T", "O", "box", 5), RunSpec("j", "S", "T", "O", "box", 5, None, "S2", None), RunSpec("j", "S", "T", "O", "box", 5, None, "S2", (FaceSlot(),))):
            with self.assertRaises(ValueError):
                build_duo_commands(sp)

    def test_the_one_person_command_is_exactly_what_it_was(self):
        c = build_facefusion_command(RunSpec("j", "S", "T", "O", "box", 10))
        self.assertEqual(c[c.index("--face-selector-mode"):c.index("--face-selector-mode") + 4], ["--face-selector-mode", "one", "--face-selector-order", "large-small"])
        self.assertNotIn("--reference-face-position", c)

    def test_hostile_looking_paths_stay_single_arguments(self):
        sp = RunSpec("j", "/a b; rm -rf x.jpg", "/t/$(id).mp4", "/o/`x`.mp4", "box", 5, None, "/c d|e.jpg", SLOTS)
        for c in build_duo_commands(sp):
            self.assertIsInstance(c, list)
        self.assertIn("/c d|e.jpg", build_duo_commands(sp)[1])


class FakeExec:
    """Stand-in for run_command_with_timeout: writes the -o file, records every call, and can fail or time out a chosen pass."""
    def __init__(self, fail=None, timeout_on=None, out_bytes=b"video", seconds=(1.5, 2.5), burn=0.0, cancel_on=None):
        self.calls, self.fail, self.timeout_on, self.out_bytes, self.seconds, self.burn, self.cancel_on = [], fail or {}, timeout_on, out_bytes, seconds, burn, cancel_on

    def __call__(self, cmd, cwd, timeout_s, cancel=None):
        n = len(self.calls)
        self.calls.append((list(cmd), timeout_s))
        out = cmd[cmd.index("-o") + 1]
        if self.burn:
            import time
            time.sleep(self.burn)
        if self.cancel_on == n:
            raise RunnerCancelled()
        if self.timeout_on == n:
            with open(out, "wb") as fh:
                fh.write(b"partial")
            return -9, "", True
        if n in self.fail:
            rc, text = self.fail[n]
            with open(out, "wb") as fh:
                fh.write(b"partial")
            return rc, text, False
        with open(out, "wb") as fh:
            fh.write(self.out_bytes if (n == 0 or self.out_bytes != b"video") else self.out_bytes + b"-final")
        return 0, "processing succeeded in %.2f seconds" % self.seconds[min(n, len(self.seconds) - 1)], False


class RunnerCase(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="wk_duo_run_")
        self.addCleanup(shutil.rmtree, self.d, True)
        for n in ("source.jpg", "source2.jpg", "tpl.mp4"):
            with open(os.path.join(self.d, n), "wb") as fh:
                fh.write(b"x")

    def spec(self, timeout=100.0, mask="box", duo=True):
        p = lambda n: os.path.join(self.d, n)  # noqa: E731
        return RunSpec("j", p("source.jpg"), p("tpl.mp4"), p("out.mp4"), mask, timeout, p("ff_temp"), p("source2.jpg") if duo else None, SLOTS if duo else None)

    def runner(self, ex):
        return FaceFusionRunner(self.d, "python", exec_fn=ex, sampler_factory=NoGpu)


class TestDuoRunner(RunnerCase):
    def test_success_runs_two_passes_in_order_and_cleans_up(self):
        ex = FakeExec()
        res = self.runner(ex).run(self.spec())
        self.assertEqual(len(ex.calls), 2)
        c1, c2 = ex.calls[0][0], ex.calls[1][0]
        self.assertEqual(c1[c1.index("-o") + 1], c2[c2.index("-t") + 1])                              # pass 2 reads what pass 1 wrote
        self.assertEqual(c2[c2.index("-o") + 1], os.path.join(self.d, "out.mp4"))
        self.assertTrue(os.path.isfile(os.path.join(self.d, "out.mp4")))
        self.assertFalse(os.path.exists(c1[c1.index("-o") + 1]))                                      # intermediate removed
        self.assertFalse(os.path.exists(os.path.join(self.d, "ff_temp")))
        self.assertEqual((res.processing_seconds, res.gpu_mem_peak_mib, res.gpu_util_peak_pct), (4.0, 11.0, 22.0))      # 1.5 + 2.5 s, one sampler around both

    def test_without_a_temp_folder_the_intermediate_video_is_still_removed_after_success_and_failure(self):
        p = lambda n: os.path.join(self.d, n)  # noqa: E731
        sp = RunSpec("j", p("source.jpg"), p("tpl.mp4"), p("out.mp4"), "box", 100, None, p("source2.jpg"), SLOTS)             # no temp_path: the intermediate sits next to the output
        ex = FakeExec()
        self.runner(ex).run(sp)
        self.assertEqual(sorted(n for n in os.listdir(self.d) if n not in ("source.jpg", "source2.jpg", "tpl.mp4")), ["out.mp4"])
        os.remove(p("out.mp4"))
        ex2 = FakeExec(fail={1: (1, "exit")})
        with self.assertRaises(RunnerFailure):
            self.runner(ex2).run(sp)
        self.assertEqual([n for n in os.listdir(self.d) if n not in ("source.jpg", "source2.jpg", "tpl.mp4")], [])

    def test_a_one_person_job_still_runs_exactly_one_pass(self):
        ex = FakeExec()
        res = self.runner(ex).run(self.spec(duo=False))
        self.assertEqual(len(ex.calls), 1)
        self.assertIn("one", ex.calls[0][0])
        self.assertNotIn("--reference-face-position", ex.calls[0][0])
        self.assertEqual(res.processing_seconds, 1.5)

    def test_pass_1_without_a_face_in_photo_1_is_no_face_and_pass_2_never_runs(self):
        ex = FakeExec(fail={0: (1, "no source face detected!")})
        with self.assertRaises(RunnerFailure) as cm:
            self.runner(ex).run(self.spec())
        self.assertEqual((cm.exception.code, len(ex.calls)), (Code.NO_FACE, 1))
        self.assertFalse(os.path.exists(os.path.join(self.d, "out.mp4")))

    def test_pass_2_without_a_face_in_photo_2_is_the_second_photo_error(self):
        ex = FakeExec(fail={1: (1, "no source face detected!")})
        with self.assertRaises(RunnerFailure) as cm:
            self.runner(ex).run(self.spec())
        self.assertEqual((cm.exception.code, len(ex.calls)), (Code.NO_FACE_2, 2))
        self.assertFalse(os.path.exists(os.path.join(self.d, "out.mp4")))                              # partial output discarded
        self.assertFalse(os.path.exists(os.path.join(self.d, "ff_temp")))

    def test_other_failures_are_classified_per_pass_like_before(self):
        for text, rc, code in (("validating hash failed", 1, Code.MODEL_INVALID), ("boom", 1, Code.RUNNER_FAILED), ("bad arg", 2, Code.INTERNAL)):
            ex = FakeExec(fail={1: (rc, text)})
            with self.subTest(text=text), self.assertRaises(RunnerFailure) as cm:
                self.runner(ex).run(self.spec())
            self.assertEqual(cm.exception.code, code)
            for n in ("out.mp4",):
                if os.path.exists(os.path.join(self.d, n)):
                    os.remove(os.path.join(self.d, n))

    def test_pass_1_failure_never_starts_pass_2_and_leaves_nothing(self):
        ex = FakeExec(fail={0: (1, "exit")})
        with self.assertRaises(RunnerFailure):
            self.runner(ex).run(self.spec())
        self.assertEqual(len(ex.calls), 1)
        self.assertEqual([n for n in os.listdir(self.d) if n not in ("source.jpg", "source2.jpg", "tpl.mp4")], [])

    def test_the_timeout_is_shared_by_both_passes(self):
        ex = FakeExec(burn=0.4)
        self.runner(ex).run(self.spec(timeout=30.0))
        t1, t2 = ex.calls[0][1], ex.calls[1][1]
        self.assertLessEqual(t1, 30.0)
        self.assertLess(t2, t1 - 0.3)                                                                  # pass 2 only gets what pass 1 left

    def test_a_timeout_in_pass_2_or_pass_1_is_a_timeout_and_cleans_up(self):
        for n in (0, 1):
            ex = FakeExec(timeout_on=n)
            with self.subTest(pass_=n), self.assertRaises(RunnerTimeout):
                self.runner(ex).run(self.spec())
            self.assertEqual(len(ex.calls), n + 1)
            self.assertEqual([x for x in os.listdir(self.d) if x not in ("source.jpg", "source2.jpg", "tpl.mp4")], [])

    def test_no_time_left_for_pass_2_is_a_timeout_not_a_hang(self):
        ex = FakeExec(burn=0.6)
        with self.assertRaises(RunnerTimeout):
            self.runner(ex).run(self.spec(timeout=0.5))
        self.assertEqual(len(ex.calls), 1)

    def test_a_shutdown_during_pass_2_requeues_with_worker_lost_and_cleans_up(self):
        ex = FakeExec(cancel_on=1)
        with self.assertRaises(RunnerFailure) as cm:
            self.runner(ex).run(self.spec())
        self.assertEqual((cm.exception.code, is_retryable(cm.exception.code)), (Code.WORKER_LOST, True))
        self.assertEqual([x for x in os.listdir(self.d) if x not in ("source.jpg", "source2.jpg", "tpl.mp4")], [])

    def test_an_empty_intermediate_is_an_invalid_output_and_pass_2_never_runs(self):
        ex = FakeExec(out_bytes=b"")
        with self.assertRaises(RunnerFailure) as cm:
            self.runner(ex).run(self.spec())
        self.assertEqual((cm.exception.code, len(ex.calls)), (Code.OUTPUT_INVALID, 1))

    def test_inputs_and_paths_are_checked_before_anything_runs(self):
        os.remove(os.path.join(self.d, "source2.jpg"))
        ex = FakeExec()
        with self.assertRaises(RunnerFailure) as cm:
            self.runner(ex).run(self.spec())
        self.assertEqual((cm.exception.code, ex.calls), (Code.INPUT_MISSING, []))
        with open(os.path.join(self.d, "source2.jpg"), "wb") as fh:
            fh.write(b"x")
        with open(os.path.join(self.d, "out.mp4"), "wb") as fh:
            fh.write(b"old")
        with self.assertRaises(RunnerFailure) as cm:
            self.runner(ex).run(self.spec())
        self.assertEqual((cm.exception.code, ex.calls), (Code.INTERNAL, []))                          # never overwrites an existing output
        with open(os.path.join(self.d, "out.mp4"), "rb") as fh:
            self.assertEqual(fh.read(), b"old")


def duo_env(**kw):
    e = Env(**kw)
    data = b"duo-template" * 40
    with open(os.path.join(e.files, "t_duo.mp4"), "wb") as fh:
        fh.write(data)
    t = Template("t_duo", "t_duo.mp4", hashlib.sha256(data).hexdigest(), 100, 25.0, 720, 1280, "box", faces=2, face_slots=SLOTS)
    e.registry._check_entry(t)
    e.registry._t["t_duo"] = t
    return e


class Dec2Fails(DecodeChecker):
    def __init__(self):
        self.seen = []

    def check(self, path, kind, width, height):
        self.seen.append(os.path.basename(path))
        if os.path.basename(path).startswith("source2"):
            raise JobError(Code.BAD_IMAGE, "second photo does not decode")


class TestDuoService(unittest.TestCase):
    def setUp(self):
        self.e = duo_env()
        self.addCleanup(self.e.close)
        self.p1, self.p2 = make_jpeg(800, 1000, seed=1), make_jpeg(800, 1000, seed=2)

    def sub(self, tpl="t_duo", a=True, b=True, p1=None, p2="default", user="u1"):
        return self.e.service.submit(user, tpl, self.p1 if p1 is None else p1, a, self.p2 if p2 == "default" else p2, b)

    def keys(self):
        return sorted(k for k, _ in self.e.storage.list_keys("uploads"))

    def test_a_duo_submit_stores_two_photos_and_records_both_keys(self):
        r = self.sub()
        self.assertTrue(r.created)
        row = self.e.store.get(r.job_id)
        self.assertEqual((row["input_key"], row["input_key_2"]), ("uploads/%s.jpg" % r.job_id, "uploads/%s_2.jpg" % r.job_id))
        self.assertEqual(self.keys(), sorted([row["input_key"], row["input_key_2"]]))

    def test_the_same_two_photos_again_is_a_duplicate_and_only_one_pair_is_kept(self):
        a = self.sub()
        b = self.sub()
        self.assertEqual((b.created, b.job_id), (False, a.job_id))
        self.assertEqual(len(self.keys()), 2)

    def test_swapping_the_two_photos_is_a_different_job_because_the_dancers_swap(self):
        a = self.sub()
        b = self.sub(p1=self.p2, p2=self.p1, user="u1")
        self.assertTrue(b.created)
        self.assertNotEqual(a.job_id, b.job_id)

    def test_every_second_photo_rule_refuses_and_stores_nothing(self):
        cases = [("no second photo", dict(p2=None), Code.INVALID_REQUEST), ("no second 18+ confirmation", dict(b=None), Code.AGE_NOT_CONFIRMED),
                 ("second 18+ false", dict(b=False), Code.AGE_NOT_CONFIRMED), ("second 18+ as text", dict(b="true"), Code.AGE_NOT_CONFIRMED),
                 ("second 18+ as 1", dict(b=1), Code.AGE_NOT_CONFIRMED), ("first 18+ false", dict(a=False), Code.AGE_NOT_CONFIRMED),
                 ("identical photos", dict(p2=self.p1), Code.SAME_PHOTO), ("second photo not an image", dict(p2=b"not an image at all"), None),
                 ("second photo too small", dict(p2=make_jpeg(50, 50)), None)]
        for label, kw, code in cases:
            with self.subTest(label=label), self.assertRaises(JobError) as cm:
                self.sub(**kw)
            if code:
                self.assertEqual(cm.exception.code, code)
            self.assertEqual(self.keys(), [])
            self.assertEqual(self.e.store.counts()["queued"], 0)

    def test_a_one_person_template_refuses_a_second_photo_or_confirmation_and_works_as_before(self):
        for kw in (dict(tpl="t_occ"), dict(tpl="t_occ", b=None)):
            with self.subTest(kw=kw), self.assertRaises(JobError) as cm:
                self.e.service.submit("u1", "t_occ", self.p1, True, self.p2, kw.get("b", True))
            self.assertEqual(cm.exception.code, Code.INVALID_REQUEST)
        with self.assertRaises(JobError):
            self.e.service.submit("u1", "t_occ", self.p1, True, None, True)                           # a stray second confirmation alone is refused too
        r = self.e.service.submit("u1", "t_occ", self.p1, True)
        self.assertEqual(self.e.store.get(r.job_id)["input_key_2"], None)
        self.assertEqual(self.keys(), ["uploads/%s.jpg" % r.job_id])

    def test_a_storage_failure_on_the_second_photo_removes_the_first(self):
        real = self.e.storage.put_bytes
        calls = []

        def flaky(key, data):
            calls.append(key)
            if key.endswith("_2.jpg"):
                raise StorageError("down")
            return real(key, data)
        self.e.storage.put_bytes = flaky
        with self.assertRaises(JobError) as cm:
            self.sub()
        self.assertEqual(cm.exception.code, Code.STORAGE_ERROR)
        self.assertEqual(self.keys(), [])

    def test_a_job_creation_failure_removes_both_photos(self):
        def boom(*a, **k):
            raise RuntimeError("db down")
        self.e.store.create = boom
        with self.assertRaises(RuntimeError):
            self.sub()
        self.assertEqual(self.keys(), [])

    def test_the_per_user_limit_counts_a_duo_as_one_job(self):
        self.sub(user="u9")
        self.sub(p1=make_jpeg(800, 1000, seed=5), p2=make_jpeg(800, 1000, seed=6), user="u9")
        with self.assertRaises(JobError) as cm:
            self.sub(p1=make_jpeg(800, 1000, seed=7), p2=make_jpeg(800, 1000, seed=8), user="u9")
        self.assertEqual(cm.exception.code, Code.TOO_MANY_JOBS)


class TestDuoWorker(unittest.TestCase):
    def setUp(self):
        self.runner = FakeRunner("ok")
        self.e = duo_env(runner=self.runner)
        self.addCleanup(self.e.close)
        self.p1, self.p2 = make_jpeg(800, 1000, seed=1), make_jpeg(800, 1000, seed=2)

    def job(self):
        return self.e.service.submit("u1", "t_duo", self.p1, True, self.p2, True).job_id

    def keys(self):
        return sorted(k for k, _ in self.e.storage.list_keys("uploads"))

    def test_a_duo_job_runs_with_both_photos_both_slots_and_deletes_both_photos(self):
        jid = self.job()
        out = self.e.worker.process_job(jid)
        self.assertEqual(out.state, "completed")
        sp = self.runner.calls[0]
        self.assertTrue(sp.source_path.endswith("source.jpg") and sp.source_path_2.endswith("source2.jpg"))
        self.assertEqual(sp.slots, SLOTS)
        self.assertEqual(self.keys(), [])                                                              # both photos deleted
        self.assertEqual(self.e.store.get(jid)["input_deleted"], 1)
        self.assertEqual(self.e.workdirs(), [])
        self.assertEqual(self.e.outputs(), ["outputs/%s.mp4" % jid])

    def test_both_photos_are_validated_and_decode_checked_before_any_render(self):
        dec = Dec2Fails()
        self.e.worker.decoder = dec
        jid = self.job()
        out = self.e.worker.process_job(jid)
        self.assertEqual((out.state, out.code), ("failed", Code.BAD_IMAGE))
        self.assertEqual(dec.seen, ["source.jpg", "source2.jpg"])                                      # both were checked, in order
        self.assertEqual(self.runner.calls, [])                                                        # no GPU time was spent
        self.assertEqual(self.keys(), [])                                                              # terminal: both photos removed

    def test_a_missing_second_photo_is_input_missing_and_nothing_renders(self):
        jid = self.job()
        self.e.storage.delete("uploads/%s_2.jpg" % jid)
        out = self.e.worker.process_job(jid)
        self.assertEqual((out.state, out.code), ("failed", Code.INPUT_MISSING))
        self.assertEqual(self.runner.calls, [])

    def test_the_second_photo_error_reaches_the_user_with_its_own_message(self):
        from worker.runner import RunnerFailure
        self.e.runner.behaviors[:] = [lambda spec: (_ for _ in ()).throw(RunnerFailure(Code.NO_FACE_2, "no source face detected"))]
        jid = self.job()
        out = self.e.worker.process_job(jid)
        self.assertEqual((out.state, out.code), ("failed", Code.NO_FACE_2))
        from worker.jobs import public_view
        v = public_view(self.e.store.get(jid))
        self.assertEqual((v["state"], v["category"]), ("failed", "photo"))
        self.assertIn("second photo", v["message"])

    def test_a_mismatch_between_the_row_and_the_template_is_refused(self):
        # a one-person row that carries a second key, and a duo row without one: both are invalid, nothing renders
        r = self.e.service.submit("u1", "t_occ", self.p1, True)
        self.e.store._db.execute("UPDATE jobs SET input_key_2 = ? WHERE id = ?", ("uploads/%s_2.jpg" % r.job_id, r.job_id))
        out = self.e.worker.process_job(r.job_id)
        self.assertEqual((out.state, out.code), ("failed", Code.INVALID_REQUEST))
        jid = self.job()
        self.e.store._db.execute("UPDATE jobs SET input_key_2 = NULL WHERE id = ?", (jid,))
        out2 = self.e.worker.process_job(jid)
        self.assertEqual((out2.state, out2.code), ("failed", Code.INVALID_REQUEST))
        self.assertEqual(self.runner.calls, [])

    def test_a_one_person_job_is_unchanged(self):
        r = self.e.service.submit("u1", "t_occ", self.p1, True)
        self.assertEqual(self.e.worker.process_job(r.job_id).state, "completed")
        sp = self.runner.calls[0]
        self.assertEqual((sp.source_path_2, sp.slots), (None, None))
        self.assertEqual(self.keys(), [])

    def test_a_retryable_failure_keeps_both_photos_for_the_retry(self):
        self.e.runner.behaviors[:] = ["fail"]
        jid = self.job()
        out = self.e.worker.process_job(jid)
        self.assertEqual(out.state, "queued")
        self.assertEqual(len(self.keys()), 2)                                                          # both are still there for the second attempt

    def test_the_cost_record_says_how_many_photos(self):
        jid = self.job()
        self.e.worker.process_job(jid)
        with open(self.e.costpath) as fh:
            rec = json.loads(fh.read().splitlines()[-1])
        self.assertEqual(rec["photos"], 2)


class TestDuoJanitor(unittest.TestCase):
    def setUp(self):
        self.e = duo_env()
        self.addCleanup(self.e.close)
        self.p1, self.p2 = make_jpeg(800, 1000, seed=1), make_jpeg(800, 1000, seed=2)

    def keys(self):
        return sorted(k for k, _ in self.e.storage.list_keys("uploads"))

    def test_a_queued_duos_photos_are_never_swept_as_orphans_but_a_real_orphan_is(self):
        jid = self.e.service.submit("u1", "t_duo", self.p1, True, self.p2, True).job_id
        orphan = "uploads/%s_2.jpg" % ("cd" * 12)
        self.e.storage.put_bytes(orphan, self.p2)
        self.e.clock.advance(SMALL.orphan_upload_age_s + 5)
        # the fake clock moved but file mtimes are real: make the files look old
        for k in self.keys():
            os.utime(self.e.storage._path(k), (1, 1))
        out = self.e.janitor.run_once()
        self.assertEqual(out["orphans_deleted"], 1)
        self.assertEqual(self.keys(), sorted(["uploads/%s.jpg" % jid, "uploads/%s_2.jpg" % jid]))

    def test_a_terminal_duo_loses_both_photos_even_when_the_worker_did_not_delete_them(self):
        jid = self.e.service.submit("u1", "t_duo", self.p1, True, self.p2, True).job_id
        self.e.store.claim_job(jid, "w1")
        self.e.store.fail(jid, "w1", Code.NO_FACE, "x", False)
        out = self.e.janitor.run_once()
        self.assertEqual((out["inputs_deleted"], self.keys()), (1, []))
        self.assertEqual(self.e.store.get(jid)["input_deleted"], 1)

    def test_a_failed_delete_of_one_photo_leaves_the_job_marked_for_another_try(self):
        jid = self.e.service.submit("u1", "t_duo", self.p1, True, self.p2, True).job_id
        self.e.store.claim_job(jid, "w1")
        self.e.store.fail(jid, "w1", Code.NO_FACE, "x", False)
        real = self.e.storage.delete

        def flaky(key):
            if key.endswith("_2.jpg"):
                raise StorageError("down")
            return real(key)
        self.e.storage.delete = flaky
        out = self.e.janitor.run_once()
        self.assertEqual((out["inputs_deleted"], out["delete_errors"]), (0, 1))
        self.assertEqual(self.e.store.get(jid)["input_deleted"], 0)                                    # not marked: the janitor retries
        self.e.storage.delete = real
        self.assertEqual(self.e.janitor.run_once()["inputs_deleted"], 1)
        self.assertEqual(self.keys(), [])


class TestSqliteMigration(unittest.TestCase):
    def test_an_old_database_file_gets_the_new_column_and_keeps_its_rows(self):
        d = tempfile.mkdtemp(prefix="wk_duo_mig_")
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "old.sqlite")
        db = sqlite3.connect(path)
        db.executescript("""CREATE TABLE jobs (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, template_id TEXT NOT NULL, idem_key TEXT NOT NULL, state TEXT NOT NULL, progress INTEGER NOT NULL DEFAULT 0,
            attempts INTEGER NOT NULL DEFAULT 0, input_key TEXT, output_key TEXT, error_code TEXT, internal_detail TEXT, worker_id TEXT, lease_until REAL, created_at REAL NOT NULL,
            updated_at REAL NOT NULL, started_at REAL, finished_at REAL, input_deleted INTEGER NOT NULL DEFAULT 0);
            INSERT INTO jobs (id,user_id,template_id,idem_key,state,input_key,created_at,updated_at) VALUES ('%s','u','t','k','queued','uploads/%s.jpg',1,1);""" % ("ab" * 12, "ab" * 12))
        db.commit()
        db.close()
        s = JobStore(path, SMALL)
        self.addCleanup(s.close)
        row = s.get("ab" * 12)
        self.assertEqual((row["input_key"], row["input_key_2"]), ("uploads/%s.jpg" % ("ab" * 12), None))
        self.assertEqual(s.referenced_input_keys(), {"uploads/%s.jpg" % ("ab" * 12)})
        self.assertEqual(s.create("cd" * 12, "u2", "t", "k2", "uploads/%s.jpg" % ("cd" * 12), "uploads/%s_2.jpg" % ("cd" * 12))[1], True)
        self.assertEqual(s.referenced_input_keys(), {"uploads/%s.jpg" % ("ab" * 12), "uploads/%s.jpg" % ("cd" * 12), "uploads/%s_2.jpg" % ("cd" * 12)})
        JobStore(path, SMALL).close()                                                                   # opening it a second time is fine (the column exists)


class TestBootstrapRefusesDuo(unittest.TestCase):
    def test_the_test_only_bootstrap_refuses_a_two_person_template(self):
        from worker.serverless import Components, Runtime
        e = duo_env()
        self.addCleanup(e.close)
        photo = make_jpeg(800, 1000, seed=3)
        jid = "ab" * 12
        e.storage.put_bytes("uploads/%s.jpg" % jid, photo)
        rt = Runtime(Components(e.store, e.storage, e.worker, e.janitor, e.registry, e.worker.models, e.limits),
                     {"execution_budget_s": 100.0, "enable_test_submit": True, "test_submit_allowed_sha256": (hashlib.sha256(photo).hexdigest(),)}, clock=e.clock)
        rt.sysinfo_fn = lambda: {"gpu": None, "onnxruntime": None}
        out = rt.handle({"input": {"action": "test_submit", "job_id": jid, "template_id": "t_duo", "input_key": "uploads/%s.jpg" % jid, "age_confirmed": True}})
        self.assertEqual(out, {"error": "test_submit_refused"})
        self.assertEqual(e.store.get(jid), None)


if __name__ == "__main__":
    unittest.main()
