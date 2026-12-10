"""The relaxed validation rules of scripts/catalogue_probe.py (owner request 2026-12-10). Pure: fake probe facts and fake face boxes, no video, no model."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import catalogue_probe as P  # noqa: E402


def info(w=720, h=1280, fps=30.0, **kw):
    d = {"readable": True, "format_name": "mov,mp4,m4a,3gp,3g2,mj2", "major_brand": "isom", "codec": "h264", "profile": "High", "pix_fmt": "yuv420p", "width": w, "height": h,
         "fps": fps, "r_fps": fps, "nb_frames_declared": int(fps * 5), "duration_s": 5.0, "video_streams": 1, "error": None}
    d.update(kw); return d


def status(ck, name):
    return next(c["status"] for c in ck if c["name"] == name)


class RelaxedRules(unittest.TestCase):
    def tech(self, **kw):
        return P.technical_checks(info(**kw), None, "clip.mp4")

    def test_any_fps_from_24_to_60_passes_and_outside_fails(self):
        for fps in (24.0, 25.0, 29.97, 30.0, 50.0, 60.0):
            self.assertEqual(status(self.tech(fps=fps), "frame_rate"), "pass", fps)
        for fps in (15.0, 23.0, 61.0):
            self.assertEqual(status(self.tech(fps=fps), "frame_rate"), "fail", fps)

    def test_any_vertical_916_size_540_to_2160_wide_passes(self):
        for w, h in ((720, 1280), (1080, 1920), (540, 960), (576, 1024), (1440, 2560)):
            self.assertEqual(status(self.tech(w=w, h=h), "resolution"), "pass", (w, h))
        for w, h in ((480, 854), (2304, 4096), (1280, 720), (1000, 1000)):
            self.assertEqual(status(self.tech(w=w, h=h), "resolution"), "fail", (w, h))

    def test_firm_rules_are_unchanged(self):
        self.assertEqual(status(self.tech(codec="hevc"), "codec"), "fail")                 # H.264 only
        self.assertEqual(status(self.tech(fps=30.0, r_fps=40.0), "constant_frame_rate"), "fail")   # variable frame rate
        self.assertEqual(status(P.technical_checks(info(duration_s=12.0, nb_frames_declared=360), None, "c.mp4"), "duration"), "fail")   # over 10 s
        self.assertEqual(status(self.tech(w=1080, h=1280), "aspect_9x16"), "fail")          # not 9:16

    def test_face_rule_needs_55_percent_of_frames(self):
        def frames(exact, total, n_faces=1):
            box = [[0, 0, 10, 20]]
            return [[[0, 0, 10, 20]] * n_faces] * exact + [[]] * (total - exact)
        self.assertEqual(P.evaluate_faces(frames(7, 12), 1, 720)["faces"], "pass")          # 58%: was a fail at 90%
        self.assertEqual(P.evaluate_faces(frames(6, 12), 1, 720)["faces"], "fail")          # 50%: still a fail
        self.assertEqual(P.evaluate_faces(frames(7, 12, 2), 2, 720)["faces"], "pass")
        self.assertEqual(P.evaluate_faces(frames(0, 12), 1, 720)["faces"], "fail")          # no face at all is never a pass
        self.assertEqual(P.evaluate_faces([], 1, 720)["faces"], "fail")


if __name__ == "__main__":
    unittest.main()
