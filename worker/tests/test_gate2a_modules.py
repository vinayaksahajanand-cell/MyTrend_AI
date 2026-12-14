import dataclasses
import io
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import types
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stdout

from worker import gate2a_run, prep_template
from worker.assets import make_label
from worker.checks import VerifySwapChecker
from worker.clockguard import SessionClock
from worker.config import Limits
from worker.core import Worker
from worker.decode import FfmpegDecodeChecker
from worker.errors import Code, JobError, is_retryable
from worker.fakes import FakeDecoder, FakeFinalizer, FakeModelPreflight, FakeRunner
from worker.gpu import GpuSampler
from worker.models import ModelCheckFailed, ModelPreflight, file_hashes, parse_manifest, required_for
from worker.provenance import LabelBakedFinalizer, ProvenanceSpec, metadata_pairs, region_stats, _default_bytes_exec
from worker.runner import FaceFusionRunner, RunResult, RunSpec, RunnerFailure, RunnerTimeout, build_facefusion_command
from worker.templates import Template, TemplateRegistry
from worker.tests.helpers import Env, EnvTestCase, SMALL, make_jpeg, wb
from worker.validation import validate_image

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
LABEL_PNG = os.path.join(os.path.dirname(make_label.__file__), "ai_label.png")


def code_of(fn, *a, **k):
    try:
        fn(*a, **k)
    except JobError as e:
        return e.code
    return None


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y"] + list(args), check=True)


class TestModelPreflight(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="wk_models_"); self.addCleanup(shutil.rmtree, self.d, True)
        self.manifest = {}
        for n in ("m1", "m2", "xseg_1"):
            p = os.path.join(self.d, n + ".onnx"); wb(p, (n * 500).encode())
            sha, crc = file_hashes(p); wb(os.path.join(self.d, n + ".hash"), crc.encode()); self.manifest[n] = (sha, crc)

    def pf(self, names=("m1", "m2")):
        return ModelPreflight(self.d, self.manifest, names)

    def test_all_good(self):
        r = self.pf().check(); self.assertTrue(r.ok); self.assertEqual((r.checked, r.rehashed), (2, 2))

    def test_second_check_only_restats_files(self):
        p = self.pf(); p.check(); r = p.check(); self.assertTrue(r.ok); self.assertEqual(r.rehashed, 0)

    def test_missing_model_missing_hash_file_and_unknown_name(self):
        os.remove(os.path.join(self.d, "m1.onnx")); self.assertIn("m1: model or .hash file missing", self.pf().check().problems)
        wb(os.path.join(self.d, "m1.onnx"), b"x"); os.remove(os.path.join(self.d, "m2.hash")); self.assertIn("m2: model or .hash file missing", self.pf().check().problems)
        self.assertIn("nope: not in the verified manifest", ModelPreflight(self.d, self.manifest, ["nope"]).check().problems)

    def test_content_change_wrong_hash_text_and_crc(self):
        wb(os.path.join(self.d, "m1.onnx"), b"tampered" * 100); r = self.pf().check(); self.assertFalse(r.ok); self.assertTrue(any("SHA-256" in x for x in r.problems))
        d2 = tempfile.mkdtemp(prefix="wk_models2_"); self.addCleanup(shutil.rmtree, d2, True)
        for n in ("m1", "m2"):
            shutil.copy(os.path.join(self.d, n + ".onnx"), d2); shutil.copy(os.path.join(self.d, n + ".hash"), d2)
        wb(os.path.join(d2, "m2.onnx"), (b"m2" * 500)); wb(os.path.join(d2, "m1.onnx"), b"m1" * 500)           # restore originals
        wb(os.path.join(d2, "m2.hash"), b"deadbeef"); r = ModelPreflight(d2, self.manifest, ["m2"]).check()
        self.assertFalse(r.ok); self.assertTrue(any("CRC32" in x for x in r.problems))

    def test_change_after_a_good_check_is_detected(self):
        p = self.pf(); self.assertTrue(p.check().ok)
        with open(os.path.join(self.d, "m2.onnx"), "ab") as fh: fh.write(b"x")
        self.assertFalse(p.check().ok)

    def test_it_is_read_only_and_never_uses_the_network(self):
        wb(os.path.join(self.d, "m1.onnx"), b"corrupt")                          # even a corrupt file must be left alone (FaceFusion would delete it)
        snap = {n: (os.stat(os.path.join(self.d, n)).st_size, os.stat(os.path.join(self.d, n)).st_mtime_ns) for n in os.listdir(self.d)}
        real = socket.socket
        class Boom:
            def __init__(self, *a, **k): raise AssertionError("network access during the model preflight")
        socket.socket = Boom
        try:
            r = self.pf().check()
        finally:
            socket.socket = real
        self.assertFalse(r.ok)
        self.assertEqual(snap, {n: (os.stat(os.path.join(self.d, n)).st_size, os.stat(os.path.join(self.d, n)).st_mtime_ns) for n in os.listdir(self.d)})

    def test_occlusion_model_is_required_only_for_occlusion_masks(self):
        self.assertNotIn("xseg_1", required_for(["box"])); self.assertIn("xseg_1", required_for(["box", "occlusion"]))
        self.assertTrue({"yoloface_8n", "arcface_w600k_r50", "hyperswap_1a_256", "nsfw_1", "nsfw_2", "nsfw_3"} <= set(required_for(["box"])))

    def test_real_manifest_files_parse(self):
        repo = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        s, c = os.path.join(repo, "infra_models", "sharp", "MANIFEST.sha256"), os.path.join(repo, "infra_models", "sharp", "MANIFEST.crc")
        if not (os.path.isfile(s) and os.path.isfile(c)): self.skipTest("manifests not present")
        m = parse_manifest(s, c); self.assertEqual(len(m), 17); self.assertTrue(set(required_for(["occlusion"])) <= set(m))
        for sha, crc in m.values(): self.assertEqual((len(sha), len(crc)), (64, 8))


class TestDecode(unittest.TestCase):
    def test_logic_with_fake_tools(self):
        def mk(streams, rc2=0, err=""):
            def ex(cmd, t):
                if cmd[0] == "ffprobe": return types.SimpleNamespace(returncode=0, stdout=json.dumps({"streams": streams}), stderr="")
                return types.SimpleNamespace(returncode=rc2, stdout="", stderr=err)
            return FfmpegDecodeChecker(exec_fn=ex)
        good = [{"codec_type": "video", "codec_name": "mjpeg", "width": 800, "height": 600, "nb_read_frames": "1"}]
        mk(good).check("p", "jpeg", 800, 600)
        self.assertEqual(code_of(mk(good).check, "p", "png", 800, 600), Code.BAD_IMAGE)                                   # codec mismatch
        self.assertEqual(code_of(mk(good).check, "p", "jpeg", 801, 600), Code.BAD_IMAGE)                                  # size mismatch
        self.assertEqual(code_of(mk([dict(good[0], nb_read_frames="5")]).check, "p", "jpeg", 800, 600), Code.BAD_IMAGE)   # animated
        self.assertEqual(code_of(mk(good + good).check, "p", "jpeg", 800, 600), Code.BAD_IMAGE)                            # two streams
        self.assertEqual(code_of(mk([]).check, "p", "jpeg", 800, 600), Code.BAD_IMAGE)
        self.assertEqual(code_of(mk(good, rc2=1).check, "p", "jpeg", 800, 600), Code.BAD_IMAGE)
        self.assertEqual(code_of(mk(good, err="[mjpeg] overread 8").check, "p", "jpeg", 800, 600), Code.BAD_IMAGE)        # any decoder error output refuses
        self.assertEqual(code_of(mk(good).check, "p", "gif", 800, 600), Code.UNSUPPORTED_TYPE)

    def test_timeout_and_missing_tool(self):
        def slow(cmd, t): raise subprocess.TimeoutExpired(cmd, t)
        def gone(cmd, t): raise FileNotFoundError("ffprobe")
        self.assertEqual(code_of(FfmpegDecodeChecker(exec_fn=slow).check, "p", "jpeg", 1, 1), Code.BAD_IMAGE)
        self.assertEqual(code_of(FfmpegDecodeChecker(exec_fn=gone).check, "p", "jpeg", 1, 1), Code.INTERNAL)

    @unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
    def test_real_files(self):
        d = tempfile.mkdtemp(prefix="wk_dec_"); self.addCleanup(shutil.rmtree, d, True); chk = FfmpegDecodeChecker()
        jpg, png, apng = [os.path.join(d, n) for n in ("a.jpg", "b.png", "c.png")]
        ff("-f", "lavfi", "-i", "testsrc2=size=300x300:rate=1:duration=1", "-frames:v", "1", "-q:v", "3", jpg)
        ff("-f", "lavfi", "-i", "testsrc2=size=300x300:rate=1:duration=1", "-frames:v", "1", png)
        ff("-f", "lavfi", "-i", "testsrc2=size=300x300:rate=5:duration=1", "-f", "apng", apng)
        with open(jpg, "rb") as fh: jdata = fh.read()
        with open(png, "rb") as fh: pdata = fh.read()
        with open(apng, "rb") as fh: adata = fh.read()
        self.assertEqual(validate_image(jdata, Limits())[:1], ("jpeg",)); chk.check(jpg, "jpeg", 300, 300); chk.check(png, "png", 300, 300)
        self.assertEqual(code_of(chk.check, apng, "png", 300, 300), Code.BAD_IMAGE)                                      # animated PNG
        broken = os.path.join(d, "broken.jpg"); wb(broken, jdata[:len(jdata) // 2] + b"\xff\xd9")
        self.assertEqual(validate_image(jdata[:len(jdata) // 2] + b"\xff\xd9", Limits())[0], "jpeg")                       # headers say fine ...
        self.assertEqual(code_of(chk.check, broken, "jpeg", 300, 300), Code.BAD_IMAGE)                                    # ... the pixels do not decode
        flipped = bytearray(jdata); [flipped.__setitem__(i, flipped[i] ^ 0xFF) for i in range(len(flipped) // 2, len(flipped) // 2 + 200)]
        wb(os.path.join(d, "flip.jpg"), bytes(flipped)); r = code_of(chk.check, os.path.join(d, "flip.jpg"), "jpeg", 300, 300)
        self.assertIn(r, (None, Code.BAD_IMAGE))                                                                         # flipped bytes may decode with artefacts; never crashes
        self.assertEqual(code_of(chk.check, png, "jpeg", 300, 300), Code.BAD_IMAGE)                                      # PNG presented as JPEG
        fake = os.path.join(d, "fake.jpg"); wb(fake, make_jpeg(800, 800)); self.assertEqual(code_of(chk.check, fake, "jpeg", 800, 800), Code.BAD_IMAGE)   # structure-only file


class TestChecker(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="wk_chk_"); self.addCleanup(shutil.rmtree, self.d, True); wb(os.path.join(self.d, "map.json"), b"{}")
        self.t = Template("a", "a.mp4", "0" * 64, 100, 25.0, 720, 1280, "box", face_map="map.json")

    def test_face_map_is_passed_when_the_template_has_one(self):
        seen = []
        c = VerifySwapChecker("s.py", "python3", exec_fn=lambda cmd, t: seen.append(cmd) or types.SimpleNamespace(returncode=0, stdout=""), face_map_root=self.d)
        c.check(self.t, "tpl.mp4", "out.mp4", "j"); self.assertEqual(seen[0][-2:], ["--face-map", os.path.join(os.path.abspath(self.d), "map.json")])
        c.check(dataclasses.replace(self.t, face_map=None), "tpl.mp4", "out.mp4", "j"); self.assertNotIn("--face-map", seen[1])

    def test_missing_unconfigured_or_escaping_face_map_is_refused(self):
        ok = lambda cmd, t: types.SimpleNamespace(returncode=0, stdout="")
        self.assertEqual(code_of(VerifySwapChecker("s", exec_fn=ok).check, self.t, "t", "o", "j"), Code.TEMPLATE_INVALID)
        os.remove(os.path.join(self.d, "map.json")); self.assertEqual(code_of(VerifySwapChecker("s", exec_fn=ok, face_map_root=self.d).check, self.t, "t", "o", "j"), Code.TEMPLATE_INVALID)
        esc = dataclasses.replace(self.t, face_map="../x.json"); self.assertEqual(code_of(VerifySwapChecker("s", exec_fn=ok, face_map_root=self.d).check, esc, "t", "o", "j"), Code.TEMPLATE_INVALID)


class TestClockGuard(unittest.TestCase):
    def clk(self, elapsed):
        return SessionClock(1000.0, now_fn=lambda: 1000.0 + elapsed)

    def test_boundaries(self):
        self.assertTrue(self.clk(899).allow_new_job()); self.assertTrue(self.clk(900).allow_new_job()); self.assertFalse(self.clk(901).allow_new_job())
        self.assertFalse(self.clk(1080).allow_new_job()); self.assertIn("past", self.clk(901).reason_blocked())

    def test_timeout_is_capped_to_the_time_before_the_hard_stop(self):
        self.assertEqual(self.clk(0).cap_timeout(240), 240); self.assertEqual(self.clk(880).cap_timeout(240), 200); self.assertEqual(self.clk(2000).cap_timeout(240), 0)

    def test_too_little_time_left_blocks_even_before_t15(self):
        c = SessionClock(0.0, no_new_job_after_s=1075, hard_stop_s=1080, now_fn=lambda: 1070.0); self.assertFalse(c.allow_new_job()); self.assertIn("left", c.reason_blocked())

    def test_bad_configuration(self):
        with self.assertRaises(ValueError): SessionClock(0, no_new_job_after_s=1080, hard_stop_s=900)


class TestGpuSampler(unittest.TestCase):
    def test_peak_of_samples(self):
        seq = iter([[(100.0, 10.0)], [(7800.0, 89.0), (50.0, 5.0)], [(300.0, 20.0)]] + [[(300.0, 20.0)]] * 50)
        s = GpuSampler(lambda: next(seq), interval_s=0.01).start(); time.sleep(0.15); self.assertEqual(s.stop(), (7800.0, 89.0))

    def test_no_gpu_tooling_reports_none(self):
        self.assertEqual(GpuSampler(lambda: None, 0.01).start().stop(), (None, None))
        def boom(): raise RuntimeError("x")
        self.assertEqual(GpuSampler(boom, 0.01).start().stop(), (None, None))


class TestRunnerExtras(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="wk_rx_"); self.addCleanup(shutil.rmtree, self.d, True)
        wb(os.path.join(self.d, "source.jpg"), b"x"); wb(os.path.join(self.d, "tpl.mp4"), b"x"); self.temp = os.path.join(self.d, "ff_temp")

    def spec(self, mask="box"):
        return RunSpec("j" * 24, os.path.join(self.d, "source.jpg"), os.path.join(self.d, "tpl.mp4"), os.path.join(self.d, "out.mp4"), mask, 5.0, self.temp)

    def runner(self, rc=0, tail="", timed_out=False, write=True):
        def ex(cmd, cwd, timeout):
            self.assertTrue(os.path.isdir(self.temp))                                  # the temp folder exists while FaceFusion runs
            wb(os.path.join(self.temp, "temp.mp4"), b"swapped face data")                # what FaceFusion leaves behind
            if write: wb(os.path.join(self.d, "out.mp4"), b"v")
            return rc, tail, timed_out
        return FaceFusionRunner("/opt/facefusion", "/opt/ffenv/bin/python", ex, sampler_factory=lambda: GpuSampler(lambda: [(7777.0, 80.0)], 0.01))

    def test_temp_path_flag_and_interpreter(self):
        c = build_facefusion_command(self.spec(), "/opt/ffenv/bin/python"); self.assertEqual(c[0], "/opt/ffenv/bin/python"); self.assertEqual(c[-2:], ["--temp-path", self.temp])
        self.assertNotIn("--temp-path", build_facefusion_command(dataclasses.replace(self.spec(), temp_path=None)))

    def test_temp_folder_is_removed_after_success_failure_and_kill(self):
        r = self.runner(0, "processing to video succeeded in 16.57 seconds").run(self.spec()); self.assertFalse(os.path.exists(self.temp))
        self.assertEqual((r.processing_seconds, r.gpu_mem_peak_mib, r.gpu_util_peak_pct), (16.57, 7777.0, 80.0))
        os.remove(os.path.join(self.d, "out.mp4"))
        with self.assertRaises(RunnerFailure): self.runner(1, "boom").run(self.spec())
        self.assertFalse(os.path.exists(self.temp)); self.assertFalse(os.path.exists(os.path.join(self.d, "out.mp4")))
        with self.assertRaises(RunnerTimeout): self.runner(-9, "", timed_out=True).run(self.spec())
        self.assertFalse(os.path.exists(self.temp)); self.assertFalse(os.path.exists(os.path.join(self.d, "out.mp4")))

    def test_classification_order_and_retry_rules(self):
        def code(rc, tail):
            try:
                self.runner(rc, tail, write=False).run(self.spec())
            except RunnerFailure as e:
                return e.code
        self.assertEqual(code(1, "[FACEFUSION.CORE] no source face detected!"), Code.NO_FACE)
        self.assertEqual(code(1, "[FACEFUSION.CORE] NO SOURCE FACE DETECTED!"), Code.NO_FACE)
        self.assertEqual(code(1, "[FACEFUSION.CORE] validating hash for hyperswap_1a_256.hash failed"), Code.MODEL_INVALID)
        self.assertEqual(code(1, "deleting corrupt source for x.onnx"), Code.MODEL_INVALID)
        self.assertEqual(code(1, "validating source failed ... no source face detected!"), Code.MODEL_INVALID)          # model problem wins
        self.assertEqual(code(2, "usage: facefusion.py: error: bad argument"), Code.INTERNAL)
        self.assertEqual(code(1, "Traceback (most recent call last)"), Code.RUNNER_FAILED)
        self.assertEqual(code(137, ""), Code.RUNNER_FAILED)
        self.assertFalse(is_retryable(Code.NO_FACE) or is_retryable(Code.MODEL_INVALID) or is_retryable(Code.INTERNAL)); self.assertTrue(is_retryable(Code.RUNNER_FAILED))


class TestLabelAndTemplatePrep(unittest.TestCase):
    def test_label_artwork_is_consistent(self):
        svg = make_label.svg_text(); root = ET.fromstring(svg); ns = "{http://www.w3.org/2000/svg}"
        cols, rows, rects = make_label.layout()
        self.assertEqual(len(list(root.iter(ns + "rect"))), len(rects) + 1); self.assertEqual(make_label.png_bytes(), make_label.png_bytes())
        self.assertEqual(prep_template.png_size(LABEL_PNG), (cols * make_label.CELL, rows * make_label.CELL))
        self.assertTrue(all(0 <= x and x + w <= cols and 0 <= y and y + h <= rows for x, y, w, h, c in rects))
        self.assertIn("AI Generated", svg)

    def test_label_files_on_disk_match_the_generator(self):
        d = os.path.dirname(LABEL_PNG)
        with open(os.path.join(d, "ai_label.svg"), encoding="utf-8") as fh: self.assertEqual(fh.read(), make_label.svg_text())
        with open(LABEL_PNG, "rb") as fh: self.assertEqual(fh.read(), make_label.png_bytes())

    def test_generator_refuses_to_overwrite(self):
        d = tempfile.mkdtemp(prefix="wk_lab_"); self.addCleanup(shutil.rmtree, d, True)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(make_label.main(["--out-dir", d]), 0); self.assertEqual(make_label.main(["--out-dir", d]), 2); self.assertEqual(make_label.main(["--out-dir", d, "--force"]), 0)

    def test_plan_label_geometry(self):
        for w, h in ((496, 496), (720, 1280), (1080, 1920)):
            x, y, lw, lh = prep_template.plan_label(w, h, 632, 200, 0.35, 0.03)
            self.assertTrue(x >= 0 and y >= 0 and x + lw <= w and y + lh <= h and lh >= 8 and lw % 2 == 0)
            self.assertAlmostEqual(lw / lh, 632 / 200, delta=0.15)
        with self.assertRaises(ValueError): prep_template.plan_label(40, 40, 632, 200, 0.35, 0.03)
        with self.assertRaises(ValueError): prep_template.plan_label(150, 150, 632, 200, 0.35, 0.03)       # label would need more than 60% of the width
        self.assertEqual(prep_template.plan_label(496, 496, 632, 200, 0.35, 0.03), (307, 425, 174, 56))   # the real M3 plan used for the baked template

    @unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
    def test_bake_and_label_verification_on_synthetic_video(self):
        d = tempfile.mkdtemp(prefix="wk_bake_"); self.addCleanup(shutil.rmtree, d, True)
        src, baked = os.path.join(d, "src.mp4"), os.path.join(d, "baked.mp4")
        ff("-f", "lavfi", "-i", "testsrc2=size=480x360:rate=25:duration=2", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-crf", "12", src)
        info = prep_template.bake(src, baked, LABEL_PNG, 0.35, 0.03); region = tuple(info["label_region"]); self.assertEqual((info["frames"], info["width"], info["height"]), (50, 480, 360))
        with self.assertRaises(FileExistsError): prep_template.bake(src, baked, LABEL_PNG, 0.35, 0.03)
        m, worst, n = region_stats("ffmpeg", src, baked, region, _default_bytes_exec); self.assertGreater(m, 20)                      # the label is really there
        m2, w2, _ = region_stats("ffmpeg", src, baked, (0, 0, 100, 60), _default_bytes_exec); self.assertLess(w2, 3)                      # and nothing else changed
        # simulated swap output of the labelled template: re-encoded like FaceFusion (crf 5) with the centre changed
        swapped, plain = os.path.join(d, "swapped.mp4"), os.path.join(d, "plain.mp4")
        ff("-i", baked, "-vf", "drawbox=x=150:y=80:w=150:h=150:color=red@1:t=fill", "-c:v", "libx264", "-crf", "5", "-pix_fmt", "yuv420p", swapped)
        ff("-i", src, "-vf", "drawbox=x=150:y=80:w=150:h=150:color=red@1:t=fill", "-c:v", "libx264", "-crf", "5", "-pix_fmt", "yuv420p", plain)       # same swap, NO label
        spec = ProvenanceSpec("a" * 24, "t", "2026-11-30T00:00:00Z", template_path=baked, label_region=region); fin = LabelBakedFinalizer()
        out = os.path.join(d, "final.mp4"); p = fin.finalize(swapped, out, spec); self.assertTrue(p.ai_label_applied and p.metadata_applied, p.detail)
        out2 = os.path.join(d, "final2.mp4"); p2 = fin.finalize(plain, out2, spec); self.assertFalse(p2.ai_label_applied); self.assertTrue(p2.metadata_applied)      # label missing -> refused
        hid = os.path.join(d, "hidden.mp4"); x, y, w, h = region                                                                                       # a swap that covers the label
        ff("-i", baked, "-vf", "drawbox=x=%d:y=%d:w=%d:h=%d:color=black@1:t=fill" % (x, y, w, h), "-c:v", "libx264", "-crf", "5", "-pix_fmt", "yuv420p", hid)
        p3 = fin.finalize(hid, os.path.join(d, "final3.mp4"), spec); self.assertFalse(p3.ai_label_applied)
        def md5s(path): return subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-map", "0:v:0", "-f", "framemd5", "-"], capture_output=True, text=True).stdout.splitlines()[-50:]
        self.assertEqual([l.split(",")[-1] for l in md5s(swapped)], [l.split(",")[-1] for l in md5s(out)])                                        # remux is lossless

    def test_label_finalizer_logic_with_fakes(self):
        spec = ProvenanceSpec("a" * 24, "t", "2026-11-30T00:00:00Z", template_path="tpl.mp4", label_region=(1, 1, 4, 2))
        fin = LabelBakedFinalizer(); c = fin.build_command("in.mp4", "out.mp4", spec); self.assertIn("copy", c); self.assertNotIn("libx264", c); self.assertNotIn("-filter_complex", c)
        for k, v in metadata_pairs(spec).items(): self.assertIn("%s=%s" % (k, v), c)
        self.assertFalse(fin.finalize("a", "b", ProvenanceSpec("j", "t", "now")).ai_label_applied)                 # template without a label region
        d = tempfile.mkdtemp(prefix="wk_lf_"); self.addCleanup(shutil.rmtree, d, True); dst = os.path.join(d, "o.mp4")
        def text_exec(cmd):
            if cmd[0] == "ffmpeg": wb(dst, b"data"); return types.SimpleNamespace(returncode=0, stdout="", stderr="")
            return types.SimpleNamespace(returncode=0, stdout=json.dumps({"format": {"tags": dict(metadata_pairs(spec))}}), stderr="")
        same = lambda cmd: types.SimpleNamespace(returncode=0, stdout=bytes([100]) * 16, stderr=b"")                   # 2 frames of 8 px, identical
        self.assertTrue(LabelBakedFinalizer(exec_fn=text_exec, raw_exec_fn=same).finalize("a", dst, spec).ai_label_applied)
        n = {"i": 0}
        def differing(cmd): n["i"] += 1; return types.SimpleNamespace(returncode=0, stdout=bytes([100 if n["i"] == 1 else 160]) * 16, stderr=b"")
        self.assertFalse(LabelBakedFinalizer(exec_fn=text_exec, raw_exec_fn=differing).finalize("a", dst, spec).ai_label_applied)
        n["i"] = 0
        def counts(cmd): n["i"] += 1; return types.SimpleNamespace(returncode=0, stdout=bytes([100]) * (160 if n["i"] == 1 else 40), stderr=b"")      # template 20 frames, output 5: fifteen fewer, refused (the tolerance is 10)
        r = LabelBakedFinalizer(exec_fn=text_exec, raw_exec_fn=counts).finalize("a", dst, spec); self.assertFalse(r.ai_label_applied); self.assertIn("frame counts differ", r.detail)
        n["i"] = 0
        def fewer(cmd): n["i"] += 1; return types.SimpleNamespace(returncode=0, stdout=bytes([100]) * (80 if n["i"] == 1 else 40), stderr=b"")       # template 10 frames, output 5: five fewer (a duo's two passes can drop frames), tolerated
        self.assertTrue(LabelBakedFinalizer(exec_fn=text_exec, raw_exec_fn=fewer).finalize("a", dst, spec).ai_label_applied)
        wb(dst, b"data")
        n["i"] = 0
        def extra(cmd): n["i"] += 1; return types.SimpleNamespace(returncode=0, stdout=bytes([100]) * (16 if n["i"] == 1 else 24), stderr=b"")       # output has ONE frame more than the template
        self.assertTrue(LabelBakedFinalizer(exec_fn=text_exec, raw_exec_fn=extra).finalize("a", dst, spec).ai_label_applied)                          # tolerated (a 24 fps re-encode adds one or two)
        n["i"] = 0
        def many(cmd): n["i"] += 1; return types.SimpleNamespace(returncode=0, stdout=bytes([100]) * (16 if n["i"] == 1 else 8 * 13), stderr=b"")    # eleven frames more: refused (the tolerance is 10)
        self.assertIn("frame counts differ", LabelBakedFinalizer(exec_fn=text_exec, raw_exec_fn=many).finalize("a", dst, spec).detail)
        os.remove(dst)
        bad = lambda cmd: types.SimpleNamespace(returncode=1, stdout="", stderr="x")
        self.assertEqual((lambda p: (p.ai_label_applied, p.metadata_applied))(LabelBakedFinalizer(exec_fn=bad, raw_exec_fn=same).finalize("a", dst, spec)), (False, False))
        def notags(cmd):
            if cmd[0] == "ffmpeg": wb(dst, b"data"); return types.SimpleNamespace(returncode=0, stdout="", stderr="")
            return types.SimpleNamespace(returncode=0, stdout="{}", stderr="")
        p = LabelBakedFinalizer(exec_fn=notags, raw_exec_fn=same).finalize("a", dst, spec); self.assertTrue(p.ai_label_applied); self.assertFalse(p.metadata_applied)

    def test_template_label_region_is_validated(self):
        base = dict(id="a", file="a.mp4", sha256="0" * 64, frames=100, fps=25.0, width=480, height=360, mask="box")
        d = tempfile.mkdtemp(prefix="wk_lr_"); self.addCleanup(shutil.rmtree, d, True)
        TemplateRegistry({"a": Template(label_region=(300, 300, 170, 55), **base)}, d)
        for bad in ((300, 300, 200, 55), (-1, 0, 10, 10), (0, 0, 0, 10), (0, 300, 10, 61)):
            with self.assertRaises(ValueError): TemplateRegistry({"a": Template(label_region=bad, **base)}, d)

    def test_gate2a_registry_file_matches_the_baked_template_when_present(self):
        repo = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        reg = TemplateRegistry.load(os.path.join(repo, "worker", "templates_gate2a.json"), os.path.join(repo, "templates", "gate2a"))
        t = reg.get("m3_ironman_labelled"); self.assertEqual((t.mask, t.width, t.height, t.frames), ("box", 496, 496, 138)); self.assertEqual(t.label_region, (307, 425, 174, 56))
        if os.path.isfile(reg.path(t)): reg.verify(t)


class TestWorkerIntegration(EnvTestCase):
    def test_decoder_and_model_preflight_are_required(self):
        e = self.env
        with self.assertRaises(TypeError): Worker(e.store, e.storage, e.registry, e.runner, e.checker, e.finalizer, e.work)
        with self.assertRaises(TypeError): Worker(e.store, e.storage, e.registry, e.runner, e.checker, e.finalizer, e.work, decoder=FakeDecoder())

    def test_temp_path_is_unique_per_job_inside_its_work_folder_and_gone_afterwards(self):
        seen = []
        def grab(spec):
            seen.append(spec.temp_path); wb(spec.output_path, b"v"); os.makedirs(spec.temp_path, exist_ok=True); wb(os.path.join(spec.temp_path, "t.mp4"), b"x"); return RunResult(1.0)
        self.env.worker.runner = FakeRunner(grab); self.env.submit(seed=1); self.env.submit(seed=2); self.env.worker.process_one(); self.env.worker.process_one()
        self.assertEqual(len(set(seen)), 2); self.assertTrue(all(os.path.basename(os.path.dirname(p)).startswith("job_") and p.endswith("ff_temp") for p in seen))
        self.assertTrue(all(p.startswith(os.path.abspath(self.env.work)) or p.startswith(self.env.work) for p in seen)); self.assertEqual(self.env.workdirs(), [])

    def test_temp_files_do_not_survive_a_crash_either(self):
        paths = []
        def crash(spec):
            paths.append(spec.temp_path); os.makedirs(spec.temp_path); wb(os.path.join(spec.temp_path, "t.mp4"), b"x"); from worker.fakes import Crash; raise Crash("dead")
        self.env.worker.runner = FakeRunner(crash); self.env.submit()
        from worker.fakes import Crash
        with self.assertRaises(Crash): self.env.worker.process_one()
        self.assertFalse(os.path.exists(paths[0])); self.assertEqual(self.env.workdirs(), [])

    def test_decode_failure_fails_before_any_render_and_deletes_the_photo(self):
        self.env.worker.decoder = FakeDecoder(False); r = self.env.submit(); o = self.env.worker.process_one()
        self.assertEqual((o.state, o.code), ("failed", Code.BAD_IMAGE)); self.assertEqual(self.env.runner.calls, []); self.assertEqual(self.env.uploads(), [])
        self.assertEqual(self.env.service.status(r.job_id, "u1")["category"], "photo")

    def test_decoder_receives_the_sniffed_type_and_size(self):
        dec = FakeDecoder(); self.env.worker.decoder = dec; self.env.submit(w=640, h=800); self.env.worker.process_one(); self.assertEqual(dec.calls, [("jpeg", 640, 800)])

    def test_failed_model_preflight_claims_nothing_and_loops_stop(self):
        pf = FakeModelPreflight(False, ["hyperswap_1a_256: SHA-256 differs"]); self.env.worker.models = pf; r = self.env.submit()
        with self.assertRaises(ModelCheckFailed) as cm: self.env.worker.process_one()
        self.assertIn("hyperswap", str(cm.exception)); row = self.env.store.get(r.job_id); self.assertEqual((row["state"], row["attempts"]), ("queued", 0)); self.assertEqual(self.env.runner.calls, [])
        self.assertEqual(self.env.worker.run_forever(sleep=lambda s: None), "model_check_failed"); self.assertEqual(self.env.store.get(r.job_id)["attempts"], 0)

    def test_preflight_runs_before_every_claim(self):
        pf = FakeModelPreflight(True); self.env.worker.models = pf; self.env.worker.process_one(); self.env.submit(); self.env.worker.process_one(); self.assertEqual(pf.calls, 2)

    def test_cost_record_carries_per_video_facts(self):
        def run(spec):
            wb(spec.output_path, b"video bytes"); return RunResult(16.57, "", 7775.0, 89.0)
        self.env.worker.runner = FakeRunner(run); self.env.submit(); self.env.worker.process_one()
        with open(self.env.costpath, encoding="utf-8") as fh: rec = [json.loads(l) for l in fh][-1]
        self.assertEqual((rec["gpu_mem_peak_mib"], rec["gpu_util_peak_pct"], rec["width"], rec["height"], rec["frames"], rec["template_id"]), (7775.0, 89.0, 720, 1280, 100, "t_occ"))
        self.assertGreater(rec["output_bytes"], 0); self.assertIn("runner_seconds", rec); self.assertIn("finalizer_seconds", rec)

    def test_failed_attempts_record_what_is_known(self):
        self.env.worker.runner = FakeRunner("fail"); self.env.submit(); self.env.worker.process_one()
        with open(self.env.costpath, encoding="utf-8") as fh: rec = [json.loads(l) for l in fh][-1]
        self.assertEqual((rec["width"], rec["frames"]), (720, 100)); self.assertNotIn("output_bytes", rec); self.assertIn("runner_seconds", rec)

    def test_provenance_spec_carries_template_path_and_label_region(self):
        self.env.registry._t["t_occ"] = dataclasses.replace(self.env.registry._t["t_occ"], label_region=(5, 5, 20, 8)); self.env.submit(); self.env.worker.process_one()
        s = self.env.finalizer.specs[0]; self.assertEqual(s.label_region, (5, 5, 20, 8)); self.assertTrue(s.template_path.endswith("t_occ.mp4"))


class TestHarnessFakeDryRun(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="wk_h2a_"); self.addCleanup(shutil.rmtree, self.d, True)
        files = os.path.join(self.d, "templates"); os.makedirs(files); data = b"tpl" * 100; wb(os.path.join(files, "T.mp4"), data)
        import hashlib
        reg = {"templates": [{"id": "m3x", "file": "T.mp4", "sha256": hashlib.sha256(data).hexdigest(), "frames": 100, "fps": 25, "width": 496, "height": 496, "mask": "box", "label_region": [300, 430, 170, 55]}]}
        wb(os.path.join(self.d, "reg.json"), json.dumps(reg).encode()); wb(os.path.join(self.d, "photo.jpg"), make_jpeg(800, 800))
        self.cfg = {"gate2a_dir": os.path.join(self.d, "g"), "templates_json": os.path.join(self.d, "reg.json"), "templates_root": files, "template_id": "m3x", "photo_path": os.path.join(self.d, "photo.jpg"),
                    "owner_confirmed_adult": True, "rate_per_hour": 0.59}
        self.cp = os.path.join(self.d, "cfg.json"); wb(self.cp, json.dumps(self.cfg).encode())

    def run_h(self, test, epoch_ago=10, cfg=None, extra=()):
        if cfg is not None: wb(self.cp, json.dumps(cfg).encode())
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = gate2a_run.main(["--config", self.cp, "--test", test, "--fake", "--deploy-epoch", str(time.time() - epoch_ago)] + list(extra))
        return rc, buf.getvalue().strip().splitlines()[-1]

    def report(self, test):
        with open(os.path.join(self.cfg["gate2a_dir"], "logs", "report_%s.json" % test), encoding="utf-8") as fh: return json.load(fh)

    def test_a_and_c_pass_with_fakes_and_leave_nothing_behind(self):
        rc, line = self.run_h("A"); self.assertEqual((rc, line), (0, "GATE2A_SUCCESS test=A")); r = self.report("A")
        self.assertEqual((r["outcome"], r["after"]["uploads"], r["after"]["workdirs"]), ("completed", [], [])); self.assertTrue(all(r["expectations"].values()))
        rc, line = self.run_h("C", extra=["--c-timeout", "1"]); self.assertEqual((rc, line), (0, "GATE2A_SUCCESS test=C")); self.assertEqual(self.report("C")["outcome_code"], "TIMEOUT")

    @unittest.skipUnless(HAVE_FFMPEG, "test B makes its non-person image with ffmpeg (present on the Pod image)")
    def test_b_passes_with_fakes_after_a_in_the_same_session(self):
        self.run_h("A"); rc, line = self.run_h("B"); self.assertEqual((rc, line), (0, "GATE2A_SUCCESS test=B")); self.assertEqual(self.report("B")["outcome_code"], "NO_FACE")
        self.assertTrue(self.report("B")["expectations"]["no_output_for_this_job"])

    def test_a_missing_output_is_reported_as_a_failed_expectation(self):
        from unittest import mock
        from worker.storage import LocalStorage
        real = LocalStorage.list_keys
        with mock.patch.object(LocalStorage, "list_keys", lambda self_, prefix: [] if prefix == "outputs" else real(self_, prefix)):
            rc, line = self.run_h("A")
        self.assertEqual(rc, 1); self.assertIn("output_stored_for_this_job", line)

    def test_output_hash_list_is_written_for_the_download_check(self):
        self.run_h("A")
        with open(os.path.join(self.cfg["gate2a_dir"], "logs", "outputs_sha256.txt"), "rb") as fh: raw = fh.read()
        self.assertNotIn(b"\r", raw); lines = raw.decode().splitlines(); self.assertEqual(len(lines), 1)
        h, name = lines[0].split("  "); self.assertEqual(len(h), 64); self.assertTrue(name.endswith(".mp4") and len(name) == 28)

    def test_clock_guard_blocks_after_t15(self):
        rc, line = self.run_h("A", epoch_ago=901); self.assertEqual(rc, 1); self.assertIn("GATE2A_ABORTED", line); self.assertIn("past", line)
        rc, line = self.run_h("A", epoch_ago=890); self.assertEqual(rc, 0)

    def test_owner_confirmation_is_required_for_photo_tests(self):
        rc, line = self.run_h("A", cfg=dict(self.cfg, owner_confirmed_adult=False)); self.assertEqual(rc, 1); self.assertIn("adult confirmation", line)

    @unittest.skipUnless(HAVE_FFMPEG, "test B makes its non-person image with ffmpeg")
    def test_b_needs_no_owner_confirmation_because_it_uses_no_person_data(self):
        rc, line = self.run_h("B", cfg=dict(self.cfg, owner_confirmed_adult=False)); self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
