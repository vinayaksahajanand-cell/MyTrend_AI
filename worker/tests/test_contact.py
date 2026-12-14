"""Contact protection for a part of a two-person template (added 2026-12-15): a part with `contact` is rendered as TWO INDEPENDENT passes on the original part clip and merged into it through one
matte per person (white = use the swapped pixel). The mattes are made offline (scripts/contact_pack.py) and travel with the template, like its video file.
Local only: real ffmpeg on tiny synthetic clips (skipped when ffmpeg is not installed) and a FAKE FaceFusion that paints its whole target in one colour per source photo, so which matte
reached which pixel can be read back. No GPU, no real faces."""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from worker.config import Contact, ContactFile, FaceSlot, Limits, Segment
from worker.contact import merge_args
from worker.errors import Code, JobError
from worker.runner import FaceFusionRunner, RunnerFailure, RunSpec, build_contact_commands, build_duo_commands, run_command_with_timeout
from worker.storage import LocalStorage
from worker.template_sync import REGISTRY_KEY, publish_templates, sync_templates
from worker.templates import SEGMENT_KEYS, TemplateRegistry
from worker.tests.test_segments import FPS, HAVE_FFMPEG, N, NoGpu, Recorder, ff, probe

LIM = Limits(max_template_seconds=15.0)
POS = [{"mode": "position", "order": "left-right"}, {"mode": "position", "order": "right-left"}]


def sha(b):
    return hashlib.sha256(b).hexdigest()


def contact_doc(photo1="A", a="duo_c1_a.mp4", b="duo_c1_b.mp4", sha_a="a" * 64, sha_b="b" * 64):
    return {"photo1": photo1, "matte_a": {"file": a, "sha256": sha_a}, "matte_b": {"file": b, "sha256": sha_b}}


def duo_entry(contact=None, **over):
    e = {"id": "duo", "file": "duo.mp4", "sha256": "0" * 64, "frames": 100, "fps": 25, "width": 160, "height": 284, "mask": "box", "faces": 2,
         "segments": [{"start": 0, "end": 40}, {"start": 40, "end": 100, "mask": "region", "face_slots": POS, "contact": contact_doc() if contact is None else contact}]}
    e.update(over)
    return e


def load(*entries):
    return TemplateRegistry.from_document({"templates": list(entries)}, "/nonexistent", LIM)


class TestParsing(unittest.TestCase):
    def test_a_part_without_contact_is_unchanged(self):
        e = duo_entry()
        del e["segments"][1]["contact"]
        self.assertTrue(all(s.contact is None for s in load(e).get("duo").segments))

    def test_a_contact_part_is_parsed(self):
        t = load(duo_entry()).get("duo")
        c = t.segments[1].contact
        self.assertIsNone(t.segments[0].contact)
        self.assertEqual((c.photo1, c.matte_a.file, c.matte_b.file, c.matte_a.sha256), ("A", "duo_c1_a.mp4", "duo_c1_b.mp4", "a" * 64))
        self.assertEqual([f.file for f in t.contact_files()], ["duo_c1_a.mp4", "duo_c1_b.mp4"])

    def test_the_matte_of_each_photo_follows_photo1(self):
        a = Contact("A", ContactFile("a.mp4", "a" * 64), ContactFile("b.mp4", "b" * 64))
        b = Contact("B", a.matte_a, a.matte_b)
        self.assertEqual((a.matte_for_photo(1).file, a.matte_for_photo(2).file), ("a.mp4", "b.mp4"))
        self.assertEqual((b.matte_for_photo(1).file, b.matte_for_photo(2).file), ("b.mp4", "a.mp4"))

    def test_bad_contacts_are_refused(self):
        bad = {
            "photo1 not A or B": contact_doc(photo1="C"),
            "same file twice": contact_doc(b="duo_c1_a.mp4"),
            "not mp4": contact_doc(a="matte.mov"),
            "path in name": contact_doc(a="../a.mp4"),
            "short hash": contact_doc(sha_a="abc"),
            "upper case hash": contact_doc(sha_a="A" * 64),
        }
        for why, c in bad.items():
            with self.subTest(why), self.assertRaises(ValueError):
                load(duo_entry(c))
        for why, c in {"extra key": {**contact_doc(), "x": 1}, "missing matte": {"photo1": "A", "matte_a": contact_doc()["matte_a"]}, "matte extra key": {**contact_doc(), "matte_a": {"file": "a.mp4", "sha256": "a" * 64, "y": 1}}, "a list": []}.items():
            with self.subTest(why), self.assertRaises(ValueError):
                load(duo_entry(c))

    def test_contact_protection_is_for_two_person_templates_only(self):
        e = duo_entry(faces=1)
        for s in e["segments"]:
            s.pop("face_slots", None)
        with self.assertRaises(ValueError):
            load(e)

    def test_contact_null_means_none(self):
        e = duo_entry()
        e["segments"][1]["contact"] = None
        self.assertIsNone(load(e).get("duo").segments[1].contact)

    def test_two_parts_may_share_their_matte_files(self):
        e = duo_entry()
        e["segments"] = [{"start": 0, "end": 40}, {"start": 40, "end": 70, "face_slots": POS, "contact": contact_doc()}, {"start": 70, "end": 100, "face_slots": POS, "contact": contact_doc()}]
        self.assertEqual(len(load(e).get("duo").contact_files()), 2)       # no duplicates

    def test_the_parts_key_set_names_contact_so_an_older_worker_would_refuse_it(self):
        # the worker image deployed before this change refuses a part with an unknown key (and with it the whole registry): the Publish step must not write `contact` before the new image is live
        self.assertIn("contact", SEGMENT_KEYS)


class TestCommands(unittest.TestCase):
    def spec(self, **kw):
        return RunSpec("j" * 24, "/w/a.jpg", "/w/part_in.mp4", "/w/out.mp4", "region", 100.0, "/w/ff", "/w/b.jpg", (FaceSlot(mode="position"), FaceSlot(mode="position", order="right-left")), **kw)

    def test_both_passes_work_on_the_original_clip_and_write_their_own_video(self):
        c1, c2 = build_contact_commands(self.spec(), "/w/o1.mp4", "/w/o2.mp4")
        for c, src, out, order in ((c1, "/w/a.jpg", "/w/o1.mp4", "left-right"), (c2, "/w/b.jpg", "/w/o2.mp4", "right-left")):
            self.assertEqual((c[c.index("-s") + 1], c[c.index("-t") + 1], c[c.index("-o") + 1]), (src, "/w/part_in.mp4", out))
            i = c.index("--face-selector-mode")
            self.assertEqual(c[i:i + 4], ["--face-selector-mode", "one", "--face-selector-order", order])

    def test_the_passes_have_exactly_the_settings_of_a_normal_part(self):
        chained = build_duo_commands(self.spec(), intermediate="/w/inter.mp4")
        indep = build_contact_commands(self.spec(), "/w/inter.mp4", "/w/out.mp4")
        norm = lambda c: [x for x in c if not x.startswith("/w/")]                          # noqa: E731  (the paths differ on purpose)
        self.assertEqual(norm(chained[0]), norm(indep[0]))
        self.assertEqual(norm(chained[1]), norm(indep[1]))
        self.assertEqual(chained[1][chained[1].index("-t") + 1], "/w/inter.mp4")           # the chained pass 2 works on pass 1's output
        self.assertEqual(indep[1][indep[1].index("-t") + 1], "/w/part_in.mp4")             # the independent one does not

    def test_a_duo_job_needs_two_photos(self):
        with self.assertRaises(ValueError):
            build_contact_commands(RunSpec("j", "/a", "/t", "/o", "box", 1.0), "/1", "/2")

    def test_the_merge_command_puts_each_swap_through_its_own_matte(self):
        a = merge_args("orig.mp4", "s1.mp4", "s2.mp4", "m1.mp4", "m2.mp4", "out.mp4")
        self.assertEqual([a[i + 1] for i, x in enumerate(a) if x == "-i"], ["orig.mp4", "s1.mp4", "s2.mp4", "m1.mp4", "m2.mp4"])
        g = a[a.index("-filter_complex") + 1]
        self.assertIn("[o][s1][m1]maskedmerge[t]", g)
        self.assertIn("[t][s2][m2]maskedmerge", g)
        self.assertEqual((a[-1], "-an" in a), ("out.mp4", True))


class TintRecorder(Recorder):
    """A fake FaceFusion that paints its whole target RED for photo a.jpg and BLUE for photo b.jpg (so a merged pixel shows which pass it came from)."""

    def __call__(self, cmd, cwd, timeout, cancel=None):
        if os.path.basename(cmd[0]).startswith("ffmpeg"):
            return super().__call__(cmd, cwd, timeout, cancel)
        self.calls.append(list(cmd))
        self.ff_count += 1
        colour = "red" if os.path.basename(cmd[cmd.index("-s") + 1]).startswith("a") else "blue"
        r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", cmd[cmd.index("-t") + 1], "-vf", "drawbox=x=0:y=0:w=iw:h=ih:color=%s@1:t=fill" % colour, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "14", cmd[cmd.index("-o") + 1]],
                           capture_output=True, text=True)
        return r.returncode, "processing succeeded in 1.5 seconds", False


def pixel(path, frame, x, y, w=160):
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vf", "select=eq(n\\,%d)" % frame, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True)
    i = (y * w + x) * 3
    return tuple(r.stdout[i:i + 3])


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe not installed")
class TestRunnerWithContact(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp(prefix="wk_contact_")
        P = lambda n: os.path.join(cls.d, n)  # noqa: E731
        cls.tpl, cls.photo1, cls.photo2, cls.ma, cls.mb = P("t.mp4"), P("a.jpg"), P("b.jpg"), P("ma.mp4"), P("mb.mp4")
        enc = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "14", "-movflags", "+faststart"]
        ff("-f", "lavfi", "-i", "testsrc2=size=160x284:rate=%d" % FPS, "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100", "-frames:v", str(N), *enc, "-c:a", "aac", "-shortest", cls.tpl)
        for p in (cls.photo1, cls.photo2):
            with open(p, "wb") as fh:
                fh.write(b"x")
        part = N - 25                                                     # the contact part: frames 25 to 59
        for path, white_x in ((cls.ma, 0), (cls.mb, 80)):                 # matte A = the LEFT half white, matte B = the RIGHT half white
            ff("-f", "lavfi", "-i", "color=c=black:s=160x284:r=%d,drawbox=x=%d:y=0:w=80:h=284:color=white:t=fill" % (FPS, white_x), "-frames:v", str(part), *enc, path)
        cls.pos = (FaceSlot(mode="position"), FaceSlot(mode="position", order="right-left"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    def setUp(self):
        self.work = tempfile.mkdtemp(prefix="wk_contact_job_")
        self.out = os.path.join(self.work, "render.mp4")

    def tearDown(self):
        shutil.rmtree(self.work, ignore_errors=True)

    def spec(self, photo1="A", paths=True, contact=True):
        c = Contact(photo1, ContactFile("ma.mp4", "a" * 64), ContactFile("mb.mp4", "b" * 64)) if contact else None
        segs = (Segment(0, 25, "box", self.pos), Segment(25, N, "region", self.pos, contact=c))
        cp = {"ma.mp4": self.ma, "mb.mp4": self.mb} if paths else None
        return RunSpec("j" * 24, self.photo1, self.tpl, self.out, "box", 200.0, os.path.join(self.work, "ff_temp"), self.photo2, self.pos, segments=segs, contact_paths=cp)

    def run_it(self, **kw):
        rec = TintRecorder()
        res = FaceFusionRunner("/ff", "python", exec_fn=rec, sampler_factory=NoGpu).run(self.spec(**kw))
        return rec, res

    def test_each_swap_reaches_only_the_pixels_of_its_own_matte(self):
        rec, res = self.run_it(photo1="A")
        o = probe(self.out)
        self.assertEqual((int(o["nb_read_frames"]), o["width"], o["height"]), (N, 160, 284))
        # photo 1 (red) goes through matte A (left half), photo 2 (blue) through matte B (right half), inside the contact part only
        r, g, b = pixel(self.out, 40, 20, 140)
        self.assertTrue(r > 200 and g < 60 and b < 60, (r, g, b))
        r, g, b = pixel(self.out, 40, 140, 140)
        self.assertTrue(b > 200 and r < 60 and g < 60, (r, g, b))
        # before the contact part the (fake) swap copied the template: no red or blue wash
        r, g, b = pixel(self.out, 10, 20, 140)
        self.assertFalse(r > 200 and g < 60 and b < 60)

    def test_photo1_decides_which_person_it_lands_on(self):
        self.run_it(photo1="B")
        r, g, b = pixel(self.out, 40, 140, 140)                           # photo 1 (red) now goes through matte B = the right half
        self.assertTrue(r > 200 and g < 60 and b < 60, (r, g, b))
        r, g, b = pixel(self.out, 40, 20, 140)
        self.assertTrue(b > 200 and r < 60 and g < 60, (r, g, b))

    def test_the_two_passes_of_the_contact_part_are_independent(self):
        rec, _ = self.run_it()
        ff_cmds = rec.ff_cmds()
        self.assertEqual(len(ff_cmds), 4)                                  # 2 passes for the plain part (chained) + 2 for the contact part
        plain1, plain2, c1, c2 = ff_cmds
        self.assertNotEqual(plain2[plain2.index("-t") + 1], plain1[plain1.index("-t") + 1])       # chained: pass 2 works on pass 1's output
        self.assertEqual(c1[c1.index("-t") + 1], c2[c2.index("-t") + 1])                           # independent: both on the same original clip
        self.assertTrue(c1[c1.index("-t") + 1].endswith("part1_in.mp4"))
        kinds = ["ffmpeg" if os.path.basename(c[0]).startswith("ffmpeg") else "ff" for c in rec.calls]
        self.assertEqual(kinds, ["ffmpeg", "ff", "ff", "ffmpeg", "ff", "ff", "ffmpeg", "ffmpeg"])   # cut, 2 passes, cut, 2 passes, merge, join

    def test_the_result_keeps_the_sound_and_leaves_nothing_behind(self):
        self.run_it()
        self.assertIsNotNone(probe(self.out, "a:0", "codec_name"))
        self.assertEqual(os.listdir(self.work), ["render.mp4"])

    def test_missing_matte_files_stop_the_render(self):
        with self.assertRaises(RunnerFailure) as cm:
            self.run_it(paths=False)
        self.assertEqual(cm.exception.code, Code.TEMPLATE_INVALID)
        self.assertFalse(os.path.exists(self.out))

    def test_a_part_without_contact_takes_the_chained_path(self):
        rec, _ = self.run_it(contact=False)
        kinds = ["ffmpeg" if os.path.basename(c[0]).startswith("ffmpeg") else "ff" for c in rec.calls]
        self.assertEqual(kinds, ["ffmpeg", "ff", "ff", "ffmpeg", "ff", "ff", "ffmpeg"])

    def test_a_merge_failure_is_a_runner_failure_and_leaves_no_result(self):
        class FailMerge(TintRecorder):
            def __call__(self, cmd, cwd, timeout, cancel=None):
                if os.path.basename(cmd[0]).startswith("ffmpeg") and "maskedmerge" in " ".join(cmd):
                    return 1, "Error: merge failed", False
                return super().__call__(cmd, cwd, timeout, cancel)
        with self.assertRaises(RunnerFailure) as cm:
            FaceFusionRunner("/ff", "python", exec_fn=FailMerge(), sampler_factory=NoGpu).run(self.spec())
        self.assertEqual(cm.exception.code, Code.RUNNER_FAILED)
        self.assertFalse(os.path.exists(self.out))
        self.assertEqual(os.listdir(self.work), [])


class TestFilesOfTheTemplate(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="wk_contact_files_")
        self.tpl, self.ma, self.mb = b"template-bytes", b"matte-a-bytes", b"matte-b-bytes"

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def doc(self, **over):
        c = contact_doc(sha_a=sha(self.ma), sha_b=sha(self.mb))
        e = duo_entry(c, sha256=sha(self.tpl))
        solo = {"id": "solo", "file": "solo.mp4", "sha256": sha(b"solo"), "frames": 100, "fps": 25, "width": 160, "height": 284, "mask": "box"}
        e.update(over)
        return {"templates": [e, solo]}

    def storage(self, put_a=True, put_b=True, a_bytes=None):
        st = LocalStorage(os.path.join(self.d, "bucket"))
        st.put_bytes("templates/duo.mp4", self.tpl)
        st.put_bytes("templates/solo.mp4", b"solo")
        if put_a:
            st.put_bytes("templates/duo_c1_a.mp4", self.ma if a_bytes is None else a_bytes)
        if put_b:
            st.put_bytes("templates/duo_c1_b.mp4", self.mb)
        st.put_bytes(REGISTRY_KEY, json.dumps(self.doc()).encode())
        return st

    def test_the_matte_files_are_fetched_verified_and_found_by_the_registry(self):
        cache = os.path.join(self.d, "cache")
        res = sync_templates(self.storage(), cache, LIM)
        self.assertEqual(res.unavailable, {})
        t = res.registry.get("duo")
        paths = res.registry.verify_contact(t)
        self.assertEqual(sorted(paths), ["duo_c1_a.mp4", "duo_c1_b.mp4"])
        self.assertEqual(open(paths["duo_c1_a.mp4"], "rb").read(), self.ma)
        # a second start finds them in the cache and downloads nothing for the template itself
        res2 = sync_templates(self.storage(), cache, LIM)
        self.assertEqual(sorted(res2.cached), ["duo", "solo"])

    def test_a_template_without_contact_needs_no_matte_files(self):
        self.assertEqual(load(self.doc()["templates"][1]).get("solo").contact_files(), ())
        self.assertEqual(TemplateRegistry.from_document({"templates": [self.doc()["templates"][1]]}, self.d, LIM).verify_contact(load(self.doc()["templates"][1]).get("solo")), {})

    def test_a_missing_matte_file_makes_only_that_template_unavailable(self):
        res = sync_templates(self.storage(put_b=False), os.path.join(self.d, "cache"), LIM)
        self.assertEqual(res.unavailable, {"duo": "contact_file_missing"})
        self.assertEqual(res.registry.ids(), ["solo"])
        self.assertNotIn("duo", res.downloaded + res.cached)

    def test_a_matte_file_with_the_wrong_hash_is_never_kept(self):
        cache = os.path.join(self.d, "cache")
        res = sync_templates(self.storage(a_bytes=b"tampered"), cache, LIM)
        self.assertEqual(res.unavailable, {"duo": "hash_mismatch"})
        self.assertFalse(os.path.exists(os.path.join(cache, "duo_c1_a.mp4")))
        self.assertFalse([n for n in os.listdir(cache) if n.startswith(".dl-")])

    def test_a_corrupted_cached_matte_is_replaced(self):
        cache = os.path.join(self.d, "cache")
        sync_templates(self.storage(), cache, LIM)
        with open(os.path.join(cache, "duo_c1_a.mp4"), "wb") as fh:
            fh.write(b"corrupt")
        res = sync_templates(self.storage(), cache, LIM)
        self.assertEqual(res.unavailable, {})
        self.assertEqual(open(os.path.join(cache, "duo_c1_a.mp4"), "rb").read(), self.ma)

    def test_the_job_time_check_refuses_a_changed_or_missing_matte(self):
        cache = os.path.join(self.d, "cache")
        res = sync_templates(self.storage(), cache, LIM)
        t = res.registry.get("duo")
        with open(os.path.join(cache, "duo_c1_b.mp4"), "wb") as fh:
            fh.write(b"changed after start-up")
        with self.assertRaises(JobError) as cm:
            res.registry.verify_contact(t)
        self.assertEqual(cm.exception.code, Code.TEMPLATE_INVALID)
        os.remove(os.path.join(cache, "duo_c1_b.mp4"))
        with self.assertRaises(JobError):
            res.registry.verify_contact(t)

    def test_publish_uploads_the_matte_files_before_the_registry(self):
        src = os.path.join(self.d, "src")
        os.makedirs(src)
        for name, data in (("duo.mp4", self.tpl), ("solo.mp4", b"solo"), ("duo_c1_a.mp4", self.ma), ("duo_c1_b.mp4", self.mb)):
            with open(os.path.join(src, name), "wb") as fh:
                fh.write(data)
        reg = os.path.join(self.d, "registry.json")
        with open(reg, "w") as fh:
            json.dump(self.doc(), fh)
        st = LocalStorage(os.path.join(self.d, "bucket2"))
        order = []
        real = st.put_file
        st.put_file = lambda key, path: (order.append(key), real(key, path))[1]
        publish_templates(st, reg, src, LIM)
        self.assertEqual(order[-1], REGISTRY_KEY)
        self.assertIn("templates/duo_c1_a.mp4", order)
        self.assertIn("templates/duo_c1_b.mp4", order)


class TestCoreHandsTheContactFiles(unittest.TestCase):
    def test_the_job_core_passes_the_verified_matte_paths_to_the_runner(self):
        repo = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        src = open(os.path.join(repo, "worker", "core.py"), encoding="utf-8").read()
        self.assertIn("self.registry.verify_contact(tpl)", src)
        self.assertIn("tpl.segments, contact_paths))", src)
        self.assertIsNone(RunSpec("j", "a", "t", "o", "box", 1.0).contact_paths)


if __name__ == "__main__":
    unittest.main()
