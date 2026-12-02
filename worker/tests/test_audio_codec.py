"""The finalizers must leave a PLAYABLE audio track: FaceFusion writes FLAC audio into the MP4 (seen in the 2026-12-01 quick session) and many phones and browsers cannot play FLAC in
an MP4, so both finalizers re-encode only the audio to AAC and keep the video bit for bit. Real ffmpeg on synthetic clips (no face data); skipped without ffmpeg."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from worker import prep_template
from worker.provenance import FfmpegFinalizer, LabelBakedFinalizer, ProvenanceSpec

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
LABEL_PNG = os.path.join(REPO, "worker", "assets", "ai_label.png")


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y"] + list(args), check=True)


def streams(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,duration", "-of", "json", path], capture_output=True, text=True, check=True).stdout
    return json.loads(out)["streams"]


def video_md5s(path):
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-map", "0:v:0", "-f", "framemd5", "-"], capture_output=True, text=True).stdout.splitlines()
    return [l.split(",")[-1].strip() for l in r if l and not l.startswith("#")]


class TestCommands(unittest.TestCase):
    def spec(self):
        return ProvenanceSpec("a" * 24, "t", "2026-12-01T00:00:00Z", template_path="tpl.mp4", label_region=(1, 1, 4, 2))

    def test_option_b_copies_everything_but_re_encodes_the_audio_to_aac(self):
        c = LabelBakedFinalizer().build_command("in.mp4", "out.mp4", self.spec())
        i = c.index("-c")
        self.assertEqual(c[i:i + 2], ["-c", "copy"])
        j = c.index("-c:a")
        self.assertEqual(c[j:j + 4], ["-c:a", "aac", "-b:a", "160k"])
        self.assertLess(i, j)                                                                   # the specific audio option comes after the general copy, so it wins for audio
        self.assertNotIn("libx264", c)
        self.assertNotIn("-filter_complex", c)

    def test_option_a_re_encodes_the_audio_to_aac_too(self):
        c = FfmpegFinalizer(LABEL_PNG).build_command("in.mp4", "out.mp4", self.spec())
        j = c.index("-c:a")
        self.assertEqual(c[j:j + 4], ["-c:a", "aac", "-b:a", "160k"])
        self.assertNotIn("copy", c)


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
class TestRealAudio(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="wk_aac_")
        self.addCleanup(shutil.rmtree, self.d, True)
        p = lambda n: os.path.join(self.d, n)                                                   # noqa: E731
        ff("-f", "lavfi", "-i", "testsrc2=size=480x360:rate=25:duration=2", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-crf", "12", p("src.mp4"))
        self.info = prep_template.bake(p("src.mp4"), p("baked.mp4"), LABEL_PNG, 0.35, 0.03)
        self.region = tuple(self.info["label_region"])
        self.baked = p("baked.mp4")
        # what FaceFusion writes: the labelled template re-encoded with the "swap" and FLAC audio in an MP4
        ff("-i", self.baked, "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-vf", "drawbox=x=150:y=80:w=150:h=150:color=red@1:t=fill", "-c:v", "libx264", "-crf", "5",
           "-pix_fmt", "yuv420p", "-c:a", "flac", "-shortest", p("swapped_audio.mp4"))
        ff("-i", self.baked, "-vf", "drawbox=x=150:y=80:w=150:h=150:color=red@1:t=fill", "-c:v", "libx264", "-crf", "5", "-pix_fmt", "yuv420p", p("swapped_silent.mp4"))
        self.p = p

    def spec(self):
        return ProvenanceSpec("a" * 24, "t", "2026-12-01T00:00:00Z", template_path=self.baked, label_region=self.region)

    def test_the_input_really_has_flac_the_problem_this_fixes(self):
        self.assertEqual([s["codec_name"] for s in streams(self.p("swapped_audio.mp4")) if s["codec_type"] == "audio"], ["flac"])

    def test_option_b_output_has_aac_audio_the_same_length_and_a_bit_identical_video(self):
        out = self.p("final.mp4")
        r = LabelBakedFinalizer().finalize(self.p("swapped_audio.mp4"), out, self.spec())
        self.assertTrue(r.ai_label_applied and r.metadata_applied, r.detail)                    # label check and provenance tags still pass
        st = streams(out)
        self.assertEqual([s["codec_name"] for s in st if s["codec_type"] == "audio"], ["aac"])
        self.assertEqual([s["codec_name"] for s in st if s["codec_type"] == "video"], ["h264"])
        dur = {s["codec_type"]: float(s["duration"]) for s in st}
        self.assertAlmostEqual(dur["audio"], 2.0, delta=0.15)
        self.assertAlmostEqual(dur["video"], 2.0, delta=0.15)
        self.assertEqual(video_md5s(self.p("swapped_audio.mp4")), video_md5s(out))              # the video was NOT touched

    def test_option_b_without_audio_is_unchanged(self):
        out = self.p("final_silent.mp4")
        r = LabelBakedFinalizer().finalize(self.p("swapped_silent.mp4"), out, self.spec())
        self.assertTrue(r.ai_label_applied and r.metadata_applied, r.detail)
        self.assertEqual([s["codec_type"] for s in streams(out)], ["video"])
        self.assertEqual(video_md5s(self.p("swapped_silent.mp4")), video_md5s(out))

    def test_option_b_still_refuses_a_missing_label_with_audio_present(self):
        ff("-i", self.p("src.mp4"), "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-vf", "drawbox=x=150:y=80:w=150:h=150:color=red@1:t=fill", "-c:v", "libx264", "-crf", "5",
           "-pix_fmt", "yuv420p", "-c:a", "flac", "-shortest", self.p("nolabel_audio.mp4"))
        r = LabelBakedFinalizer().finalize(self.p("nolabel_audio.mp4"), self.p("final_nolabel.mp4"), self.spec())
        self.assertFalse(r.ai_label_applied)                                                    # the AI-label rule is not weakened by the audio change

    def test_option_a_overlay_output_has_aac_audio(self):
        out = self.p("final_a.mp4")
        spec = ProvenanceSpec("a" * 24, "t", "2026-12-01T00:00:00Z")
        r = FfmpegFinalizer(LABEL_PNG).finalize(self.p("swapped_audio.mp4"), out, spec)
        self.assertTrue(r.ai_label_applied and r.metadata_applied, r.detail)
        self.assertEqual([s["codec_name"] for s in streams(out) if s["codec_type"] == "audio"], ["aac"])


if __name__ == "__main__":
    unittest.main()
