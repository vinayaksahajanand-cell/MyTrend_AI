"""scripts/publish_template.py: the admin-upload -> production bundle path. Synthetic video (ffmpeg), temp folders, a LOCAL folder standing in for the bucket. No network, no credentials."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(REPO, "scripts"))
import publish_template as pt  # noqa: E402

HAS_FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")


def make_video(path, w=720, h=1280, seconds=2):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=%dx%d:rate=25:duration=%d" % (w, h, seconds), "-pix_fmt", "yuv420p", "-c:v", "libx264", path], check=True)


@unittest.skipUnless(HAS_FFMPEG, "needs ffmpeg and ffprobe")
class PublishTemplate(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="pub_"); self.addCleanup(shutil.rmtree, self.d, True)
        self.admin = os.path.join(self.d, "admin")
        self.state = {"schema_version": 1, "entries": {}, "deleted": []}
        self.lreg, self.lcat = {"templates": []}, {"templates": {}}
        self.add("solo_ok", 1)
        self.add("duo_ok", 2)

    def add(self, tid, faces, validation="pass", rights="rights_cleared", seconds=2):
        tmp = os.path.join(self.d, tid + ".mp4"); make_video(tmp, seconds=seconds)
        sha = pt.sha256_file(tmp)
        os.makedirs(os.path.join(self.admin, "uploads", tid), exist_ok=True)
        shutil.move(tmp, os.path.join(self.admin, "uploads", tid, sha + ".mp4"))
        self.state["entries"][tid] = {"upload": {"sha256": sha, "facts": {"fps": 25}}, "validation": {"status": validation, "sha256": sha},
                                      "rights": {"status": rights, "sha256": sha, "reviewer": "Owner", "reviewed_on": "2026-12-08"}}
        self.lreg["templates"].append({"id": tid, "faces": faces, "fps": 25, "frames": 25 * seconds, "width": 720, "height": 1280})
        self.lcat["templates"][tid] = {"title": "Title " + tid, "description": "Fun. (local demo)", "sort": 10, **({"slot_labels": ["Left person", "Right person"]} if faces == 2 else {})}
        self.save()
        return sha

    def save(self):
        pt.write_json(os.path.join(self.admin, "state.json"), self.state)
        pt.write_json(os.path.join(self.admin, "local_api", "registry.json"), self.lreg)
        pt.write_json(os.path.join(self.admin, "local_api", "catalog.json"), self.lcat)

    def build(self, ids, out="out1", base=None):
        return pt.build(ids, self.admin, os.path.join(self.d, out), base, "box")

    def test_publishes_solo_and_duo_with_matching_ids_and_hashes(self):
        m = self.build(["solo_ok", "duo_ok"])
        self.assertTrue(all(r.startswith("built") for r in m["results"].values()), m["results"])
        out = os.path.join(self.d, "out1")
        wreg = json.load(open(os.path.join(out, "templates", "registry.json")))["templates"]
        areg = json.load(open(os.path.join(out, "api", "registry.json")))["templates"]
        self.assertEqual(wreg, areg)                                                               # API and worker read the same facts
        self.assertEqual(sorted(json.load(open(os.path.join(out, "api", "catalog.json")))["templates"]), ["duo_ok", "solo_ok"])
        for t in wreg:
            self.assertEqual(pt.sha256_file(os.path.join(out, "templates", t["file"])), t["sha256"])
            self.assertEqual(len(t["label_region"]), 4)
            self.assertTrue(t["file"].startswith(t["id"] + "-" + t["sha256"][:12]))
        self.assertEqual(m["templates_registry_sha256"], pt.verify(out))
        cat = json.load(open(os.path.join(out, "api", "catalog.json")))["templates"]
        self.assertEqual(cat["solo_ok"]["description"], "Fun.")
        self.assertEqual(cat["duo_ok"]["slot_labels"], ["Left person", "Right person"])

    def test_refuses_without_validation_pass_but_rights_status_is_not_a_gate(self):
        self.add("bad_val", 1, validation="fail"); self.add("unreviewed", 1, rights="needs_review")
        m = self.build(["bad_val", "unreviewed", "solo_ok"])
        self.assertIn("REFUSED: validation", m["results"]["bad_val"])
        self.assertTrue(m["results"]["unreviewed"].startswith("built"))                           # owner decision 2026-12-09: rights are not a publishing gate
        self.assertTrue(m["results"]["solo_ok"].startswith("built"))
        self.assertEqual(sorted(t["id"] for t in m["templates"]), ["solo_ok", "unreviewed"])

    def test_rights_record_of_another_file_does_not_block(self):
        self.state["entries"]["solo_ok"]["rights"]["sha256"] = "0" * 64; self.save()
        self.assertTrue(self.build(["solo_ok"])["results"]["solo_ok"].startswith("built"))

    def test_modified_stored_file_is_refused(self):
        sha = self.state["entries"]["solo_ok"]["upload"]["sha256"]
        with open(os.path.join(self.admin, "uploads", "solo_ok", sha + ".mp4"), "ab") as fh:
            fh.write(b"x")
        self.assertIn("no longer matches", self.build(["solo_ok"])["results"]["solo_ok"])

    def test_too_long_is_refused(self):
        self.add("long_one", 1, seconds=11)
        self.assertIn("REFUSED: longer", self.build(["long_one"])["results"]["long_one"])

    def test_cumulative_bundle_keeps_earlier_templates(self):
        self.build(["solo_ok"], "b1"); m = self.build(["duo_ok"], "b2", base=os.path.join(self.d, "b1"))
        self.assertEqual([t["id"] for t in m["templates"]], ["duo_ok", "solo_ok"])
        pt.verify(os.path.join(self.d, "b2"))

    def test_verify_catches_tampering(self):
        self.build(["solo_ok"]); out = os.path.join(self.d, "out1")
        vid = os.path.join(out, "templates", json.load(open(os.path.join(out, "templates", "registry.json")))["templates"][0]["file"])
        with open(vid, "ab") as fh:
            fh.write(b"x")
        with self.assertRaises(Exception):
            pt.verify(out)

    def test_verify_catches_api_registry_drift(self):
        self.build(["solo_ok"]); out = os.path.join(self.d, "out1")
        with open(os.path.join(out, "api", "registry.json"), "a") as fh:
            fh.write(" ")
        with self.assertRaises(pt.Refused):
            pt.verify(out)

    def test_apply_refuses_wrong_bucket_before_any_network_use(self):
        self.build(["solo_ok"])
        with self.assertRaises(pt.Refused):
            pt.apply(os.path.join(self.d, "out1"), "right-bucket", False, env={"S3_BUCKET": "other-bucket", "S3_ENDPOINT": "https://x.invalid", "S3_ACCESS_KEY_ID": "a", "S3_SECRET_ACCESS_KEY": "b"})

    def test_apply_uploads_videos_then_registry_last_and_refuses_dropping_ids(self):
        self.build(["solo_ok", "duo_ok"]); out = os.path.join(self.d, "out1")
        puts = []
        class Fake:
            def __init__(s): s.store = {}
            def put_file(s, key, path): puts.append(key); s.store[key] = open(path, "rb").read()
            def get_file(s, key, dest):
                if key not in s.store: raise pt.StorageNotFound("nf")
                open(dest, "wb").write(s.store[key])
        fake = Fake()
        import worker.storage_s3 as s3mod
        orig = s3mod.S3Storage.from_env
        s3mod.S3Storage.from_env = classmethod(lambda cls, env: fake)
        self.addCleanup(setattr, s3mod.S3Storage, "from_env", orig)
        env = {"S3_BUCKET": "bkt"}
        sha = pt.apply(out, "bkt", False, env=env)
        self.assertEqual(puts[-1], "templates/registry.json")
        self.assertEqual(hashlib.sha256(fake.store["templates/registry.json"]).hexdigest(), sha)
        # a later bundle lacking an id that is already published is refused
        self.build(["solo_ok"], "only_solo")
        with self.assertRaises(pt.Refused):
            pt.apply(os.path.join(self.d, "only_solo"), "bkt", False, env=env)
        pt.apply(os.path.join(self.d, "only_solo"), "bkt", True, env=env)                       # explicit removal is possible


if __name__ == "__main__":
    unittest.main()
