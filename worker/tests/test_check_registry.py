"""scripts/check_registry.py: names the entry the worker would refuse and why (synthetic registries in a temp folder)."""
import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from scripts import check_registry  # noqa: E402

SHA = "a" * 64


def entry(i, **o):
    e = {"id": i, "file": i + ".mp4", "sha256": SHA, "frames": 150, "fps": 30, "width": 1080, "height": 1920, "mask": "box", "faces": 1, "active": True}
    e.update(o)
    return e


def run(entries, *args):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "r.json")
        open(p, "w").write(json.dumps({"templates": entries}))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = check_registry.main([p, *args])
        return code, out.getvalue(), hashlib.sha256(open(p, "rb").read()).hexdigest()


class TestCheckRegistry(unittest.TestCase):
    def test_all_good(self):
        code, out, _ = run([entry("a"), entry("b", faces=2)])
        self.assertEqual(code, 0)
        self.assertIn("0 problem", out)

    def test_names_the_long_template_for_the_old_limit_only(self):
        long = entry("long_one", frames=420)                       # 14 s
        code, out, _ = run([entry("a"), long], "--max-seconds", "10")
        self.assertEqual(code, 1)
        self.assertIn("REFUSED  long_one", out)
        self.assertIn("14.00 s", out)
        self.assertEqual(run([entry("a"), long], "--max-seconds", "15")[0], 0)

    def test_names_bad_faces_and_duplicates(self):
        code, out, _ = run([entry("a", faces=3), entry("b"), entry("b")])
        self.assertEqual(code, 1)
        self.assertIn("REFUSED  a", out)
        self.assertIn("duplicate id", out)

    def test_pin_match_and_mismatch(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "r.json")
            open(p, "w").write(json.dumps({"templates": [entry("a")]}))
            good = hashlib.sha256(open(p, "rb").read()).hexdigest()
            with contextlib.redirect_stdout(io.StringIO()) as o:
                self.assertEqual(check_registry.main([p, "--pin", good]), 0)
            self.assertIn("MATCHES", o.getvalue())
            with contextlib.redirect_stdout(io.StringIO()) as o:
                self.assertEqual(check_registry.main([p, "--pin", "0" * 64]), 1)
            self.assertIn("does NOT match", o.getvalue())

    def test_unreadable_file(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(check_registry.main(["/no/such/file.json"]), 2)


if __name__ == "__main__":
    unittest.main()
