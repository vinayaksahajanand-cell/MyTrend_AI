import hashlib
import json
import struct
import os
import shutil
import tempfile
import unittest

from worker.config import Limits
from worker.errors import Code, JobError
from worker.storage import LocalStorage, StorageError, StorageNotFound, validate_key
from worker.templates import Template, TemplateRegistry
from worker.validation import sniff_image, validate_image
from worker.tests.helpers import make_jpeg, make_png

L = Limits()


def wb(path, data, mode="wb"):
    with open(path, mode) as fh:
        fh.write(data)


def code_of(fn, *a):
    try:
        fn(*a)
    except JobError as e:
        return e.code
    return None


class TestLimits(unittest.TestCase):
    def test_defaults_match_the_approved_limits(self):
        self.assertEqual((L.max_image_bytes, L.min_side_px, L.max_side_px, L.max_template_seconds, L.job_timeout_s, L.max_active_per_user),
                         (10 * 1024 * 1024, 256, 4096, 10.0, 240, 2))

    def test_lease_must_exceed_timeout_and_heartbeat_must_be_shorter(self):
        with self.assertRaises(ValueError): Limits(job_timeout_s=240, lease_s=240)
        with self.assertRaises(ValueError): Limits(lease_s=300, heartbeat_s=300)
        with self.assertRaises(ValueError): Limits(min_side_px=500, max_side_px=400)


class TestValidation(unittest.TestCase):
    def test_valid_jpeg_and_png(self):
        self.assertEqual(validate_image(make_jpeg(800, 1000), L), ("jpeg", 800, 1000))
        self.assertEqual(validate_image(make_png(512, 640), L), ("png", 512, 640))

    def test_dimension_bounds_are_inclusive(self):
        for w, h in ((256, 256), (4096, 4096), (256, 4096)):
            self.assertEqual(validate_image(make_jpeg(w, h), L)[1:], (w, h))
        for w, h in ((255, 800), (800, 255), (4097, 800), (800, 4097)):
            self.assertEqual(code_of(validate_image, make_jpeg(w, h), L), Code.IMAGE_DIMENSIONS, (w, h))
            self.assertEqual(code_of(validate_image, make_png(w, h), L), Code.IMAGE_DIMENSIONS, (w, h))

    def test_size_limit_exact_boundary(self):
        base = len(make_jpeg(800, 800))
        ok = make_jpeg(800, 800, pad=L.max_image_bytes - base)
        self.assertEqual(len(ok), L.max_image_bytes); self.assertEqual(validate_image(ok, L)[0], "jpeg")
        self.assertEqual(code_of(validate_image, make_jpeg(800, 800, pad=L.max_image_bytes - base + 1), L), Code.IMAGE_TOO_LARGE)

    def test_other_types_are_refused_by_content_not_by_name(self):
        for blob in (b"GIF89a" + b"\x00" * 100, b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 50, b"BM" + b"\x00" * 100, b"%PDF-1.4" + b"\x00" * 100, b"MZ" + b"\x00" * 100):
            self.assertEqual(code_of(validate_image, blob, L), Code.UNSUPPORTED_TYPE)

    def test_empty_garbage_and_wrong_types(self):
        self.assertEqual(code_of(validate_image, b"", L), Code.BAD_IMAGE)
        self.assertEqual(code_of(validate_image, None, L), Code.BAD_IMAGE)
        self.assertEqual(code_of(validate_image, "text", L), Code.BAD_IMAGE)
        self.assertEqual(code_of(validate_image, b"\xff\xd8" + b"\x00" * 50, L), Code.BAD_IMAGE)

    def test_truncated_files_are_refused(self):
        j = make_jpeg(800, 800); p = make_png(800, 800)
        self.assertEqual(code_of(validate_image, j[:-2], L), Code.BAD_IMAGE)       # EOI cut off
        self.assertEqual(code_of(validate_image, p[:-12], L), Code.BAD_IMAGE)      # IEND cut off
        self.assertEqual(code_of(validate_image, p[:20], L), Code.BAD_IMAGE)

    def test_jpeg_with_a_zero_length_segment_is_refused(self):
        self.assertEqual(code_of(validate_image, b"\xff\xd8\xff\xe0\x00\x00" + b"\x00" * 40 + b"\xff\xd9", L), Code.BAD_IMAGE)

    def test_png_with_wrong_ihdr_is_refused(self):
        p = bytearray(make_png(800, 800)); p[12:16] = b"IDAT"
        self.assertEqual(code_of(validate_image, bytes(p), L), Code.BAD_IMAGE)

    def test_trailing_zero_padding_after_jpeg_is_tolerated(self):
        self.assertEqual(validate_image(make_jpeg(800, 800) + b"\x00\x00\x00", L)[0], "jpeg")

    def test_real_world_trailer_after_the_end_marker_is_accepted(self):
        # found in the Gate 2A run: the P002 photo has 1,407 bytes of maker-note trailer after its end-of-image marker and decodes cleanly
        self.assertEqual(validate_image(make_jpeg(800, 800) + b"\x00SEFT" * 280, L)[0], "jpeg")
        self.assertEqual(validate_image(make_png(800, 800) + b"trailer-bytes" * 20, L)[0], "png")

    def test_truncation_is_still_caught_even_with_an_embedded_thumbnail_or_a_trailer(self):
        j = make_jpeg(800, 800)
        thumb_end = b"\xff\xd8" + b"\x11" * 10 + b"\xff\xd9"                                   # an embedded thumbnail ends with its own end marker
        app1 = b"\xff\xe1" + struct.pack(">H", 2 + len(thumb_end)) + thumb_end
        with_thumb = j[:2] + app1 + j[2:]
        self.assertEqual(validate_image(with_thumb, L)[0], "jpeg")                                    # complete file with a thumbnail: fine
        cut = with_thumb[:-2]                                                                         # main image end marker removed, thumbnail marker remains
        self.assertEqual(code_of(validate_image, cut, L), Code.BAD_IMAGE)
        self.assertEqual(code_of(validate_image, cut + b"\x00" * 50, L), Code.BAD_IMAGE)
        p = make_png(800, 800)
        self.assertEqual(code_of(validate_image, p[:-12], L), Code.BAD_IMAGE)

    def test_sniff_reports_kind(self):
        self.assertEqual(sniff_image(make_png(300, 300))[0], "png")


class TestStorage(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="wk_storage_"); self.addCleanup(shutil.rmtree, self.d, True)
        self.s = LocalStorage(os.path.join(self.d, "s")); self.k = "uploads/" + "a" * 24 + ".jpg"

    def test_key_validation_blocks_traversal_and_oddities(self):
        bad = ["../x.jpg", "uploads/../a.jpg", "/etc/passwd", "uploads/" + "a" * 24 + ".exe", "uploads/" + "A" * 24 + ".jpg", "uploads/" + "a" * 23 + ".jpg",
               "other/" + "a" * 24 + ".jpg", "uploads/" + "a" * 24 + ".jpg\n", "uploads\\" + "a" * 24 + ".jpg", "uploads/sub/" + "a" * 24 + ".jpg", "", None]
        for k in bad:
            with self.assertRaises(StorageError, msg=repr(k)): validate_key(k)
            with self.assertRaises(StorageError, msg=repr(k)): self.s.put_bytes(k, b"x")

    def test_roundtrip_and_idempotent_delete(self):
        self.s.put_bytes(self.k, b"hello"); self.assertTrue(self.s.exists(self.k))
        dest = os.path.join(self.d, "got"); self.s.get_file(self.k, dest)
        with open(dest, "rb") as fh:
            self.assertEqual(fh.read(), b"hello")
        self.assertTrue(self.s.delete(self.k)); self.assertFalse(self.s.delete(self.k)); self.assertFalse(self.s.exists(self.k))

    def test_missing_file_raises_not_found(self):
        with self.assertRaises(StorageNotFound): self.s.get_file(self.k, os.path.join(self.d, "x"))

    def test_writes_are_atomic_and_leave_no_temp_files(self):
        self.s.put_bytes(self.k, b"one"); self.s.put_bytes(self.k, b"two")
        self.assertEqual(os.listdir(os.path.join(self.s.root, "uploads")), [os.path.basename(self.k)])
        src = os.path.join(self.d, "src.bin"); wb(src, b"mp4data")
        ok = "outputs/" + "b" * 24 + ".mp4"; self.s.put_file(ok, src)
        self.assertEqual(os.listdir(os.path.join(self.s.root, "outputs")), [os.path.basename(ok)])

    def test_list_keys_only_returns_valid_keys_with_times(self):
        self.s.put_bytes(self.k, b"x"); wb(os.path.join(self.s.root, "uploads", "stray.txt"), "x", "w")
        keys = self.s.list_keys("uploads"); self.assertEqual([k for k, _ in keys], [self.k]); self.assertGreater(keys[0][1], 0)
        with self.assertRaises(StorageError): self.s.list_keys("../")

    @unittest.skipUnless(os.name == "posix", "file modes are POSIX only")
    def test_files_are_private(self):
        self.s.put_bytes(self.k, b"x"); self.assertEqual(os.stat(self.s._path(self.k)).st_mode & 0o077, 0)


class TestTemplates(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="wk_tpl_"); self.addCleanup(shutil.rmtree, self.d, True)
        self.data = b"abc" * 100; wb(os.path.join(self.d, "a.mp4"), self.data)
        self.t = Template("a", "a.mp4", hashlib.sha256(self.data).hexdigest(), 100, 25.0, 720, 1280, "occlusion")

    def test_verify_ok_and_duration(self):
        r = TemplateRegistry({"a": self.t}, self.d); self.assertEqual(r.verify(self.t), os.path.join(os.path.abspath(self.d), "a.mp4"))
        self.assertEqual(self.t.duration_s, 4.0)

    def test_hash_mismatch_missing_file_and_cache_invalidation(self):
        r = TemplateRegistry({"a": self.t}, self.d); r.verify(self.t)
        with open(os.path.join(self.d, "a.mp4"), "ab") as fh: fh.write(b"tamper")          # size changes -> cache must not hide it
        self.assertEqual(code_of(r.verify, self.t), Code.TEMPLATE_INVALID)
        os.remove(os.path.join(self.d, "a.mp4")); self.assertEqual(code_of(r.verify, self.t), Code.TEMPLATE_INVALID)

    def test_same_size_tamper_is_caught_on_first_verify(self):
        wb(os.path.join(self.d, "a.mp4"), b"x" * len(self.data))
        self.assertEqual(code_of(TemplateRegistry({"a": self.t}, self.d).verify, self.t), Code.TEMPLATE_INVALID)

    def test_entry_validation(self):
        def mk(**kw):
            a = dict(id="a", file="a.mp4", sha256=self.t.sha256, frames=100, fps=25.0, width=720, height=1280, mask="box"); a.update(kw); return Template(**a)
        for bad in (mk(frames=251), mk(mask="enhancer"), mk(sha256="xyz"), mk(file="../a.mp4"), mk(file="/etc/a.mp4"), mk(id="A B"), mk(fps=0)):
            with self.assertRaises(ValueError, msg=str(bad)): TemplateRegistry({bad.id: bad}, self.d)
        TemplateRegistry({"a": mk(frames=250)}, self.d)                                      # exactly 10 s is allowed

    def test_inactive_and_unknown_templates_are_not_available(self):
        t2 = Template("b", "a.mp4", self.t.sha256, 100, 25.0, 720, 1280, "box", active=False)
        r = TemplateRegistry({"a": self.t, "b": t2}, self.d)
        self.assertEqual(r.ids(), ["a"]); self.assertFalse(r.is_available("b")); self.assertFalse(r.is_available("zzz"))
        self.assertEqual(code_of(r.get, "b"), Code.TEMPLATE_INVALID)

    def test_example_registry_loads_and_matches_the_real_cuts_when_present(self):
        repo = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        r = TemplateRegistry.load(os.path.join(repo, "worker", "templates.example.json"), os.path.join(repo, "templates"))
        self.assertEqual(r.ids(), ["m2_nana", "m3_ironman"]); self.assertEqual(r.get("m2_nana").mask, "occlusion"); self.assertEqual(r.get("m3_ironman").mask, "box")
        for tid in r.ids():
            if os.path.isfile(r.path(r.get(tid))):
                r.verify(r.get(tid))

    def test_duplicate_ids_in_json_are_refused(self):
        p = os.path.join(self.d, "t.json"); e = dict(id="a", file="a.mp4", sha256=self.t.sha256, frames=100, fps=25, width=720, height=1280, mask="box")
        with open(p, "w") as fh:
            json.dump({"templates": [e, e]}, fh)
        with self.assertRaises(ValueError): TemplateRegistry.load(p, self.d)


if __name__ == "__main__":
    unittest.main()
