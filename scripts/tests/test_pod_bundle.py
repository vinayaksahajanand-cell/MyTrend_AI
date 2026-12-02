"""Tests for scripts/pod_bundle.py: dummy bytes only (no face data), fake ssh for the transport, a REAL shell (Git bash or WSL bash + GNU tar) for the Pod-side commands.
usage (repo root): py -3.12 -W ignore -m unittest scripts.tests.test_pod_bundle"""
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import uuid
from contextlib import redirect_stdout
from unittest import mock

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, os.path.join(REPO, "scripts"))
import pod_bundle  # noqa: E402
import pod_transfer  # noqa: E402

FAKE = os.path.join(REPO, "scripts", "tests", "fake_ssh.py")
SSH = '"%s" -I "%s"' % (sys.executable, FAKE)
BASH = shutil.which("bash")


def sha(b):
    return hashlib.sha256(b).hexdigest()


def quiet(fn, *a, **k):
    buf = io.StringIO()
    with redirect_stdout(buf):
        try:
            rc = fn(*a, **k)
        except SystemExit as e:
            rc = e.code
    return rc, buf.getvalue()


def make_tar(path, members):
    """members: list of (name, bytes|None for dir|('link', target)) written exactly as given (unsafe names allowed on purpose)."""
    with tarfile.open(path, "w") as t:
        for name, data in members:
            ti = tarfile.TarInfo(name)
            if data is None:
                ti.type = tarfile.DIRTYPE; ti.mode = 0o755; t.addfile(ti)
            elif isinstance(data, tuple):
                ti.type = tarfile.SYMTYPE; ti.linkname = data[1]; t.addfile(ti)
            else:
                ti.size = len(data); t.addfile(ti, io.BytesIO(data))


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="pb_")
        self.addCleanup(shutil.rmtree, self.d, True)

    def f(self, name, data=b"x"):
        p = os.path.join(self.d, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").write(data)
        return p


class TestPack(Base):
    def test_a_bundle_holds_exactly_the_given_files_with_safe_modes_and_is_deterministic(self):
        a, b = self.f("a.sh", b"echo"), self.f("t.mp4", b"video")
        out1, out2 = os.path.join(self.d, "o1.tar"), os.path.join(self.d, "o2.tar")
        s1 = pod_bundle.pack([(a, "run_movie.sh"), (b, "templates/t.mp4")], out1)
        s2 = pod_bundle.pack([(a, "run_movie.sh"), (b, "templates/t.mp4")], out2)
        self.assertEqual(s1, s2)
        with tarfile.open(out1) as t:
            m = {x.name: x for x in t.getmembers()}
            self.assertEqual(sorted(m), ["run_movie.sh", "templates/t.mp4"])
            self.assertEqual((m["run_movie.sh"].mode, m["templates/t.mp4"].mode), (0o755, 0o644))
            self.assertTrue(all(x.isreg() and x.uid == 0 and x.mtime == 0 for x in m.values()))
            self.assertEqual(t.extractfile("templates/t.mp4").read(), b"video")

    def test_unsafe_dest_names_are_refused_and_nothing_is_written(self):
        a = self.f("a.txt")
        for bad in ("../evil", "/abs/x", "selfies/../x", "selfies/sub/x", "other/x.mp4", "my file.sh", "selfies/", ".hidden.sh", "x.py", "movie/a;b"):
            out = os.path.join(self.d, "o.tar")
            with self.assertRaises(SystemExit, msg=bad) as cm:
                pod_bundle.pack([(a, bad)], out)
            self.assertIn("UNSAFE DEST NAME", str(cm.exception.code))
            self.assertFalse(os.path.exists(out) or os.path.exists(out + ".part"))

    def test_duplicates_missing_files_and_existing_outputs_are_refused(self):
        a = self.f("a.txt")
        with self.assertRaises(SystemExit):
            pod_bundle.pack([(a, "movie/a.txt"), (a, "movie/a.txt")], os.path.join(self.d, "o.tar"))
        with self.assertRaises(SystemExit):
            pod_bundle.pack([(os.path.join(self.d, "nope"), "movie/a.txt")], os.path.join(self.d, "o.tar"))
        out = self.f("exists.tar", b"old")
        with self.assertRaises(SystemExit):
            pod_bundle.pack([(a, "movie/a.txt")], out)
        self.assertEqual(open(out, "rb").read(), b"old")

    def test_the_image_gate_runs_before_anything_is_written_and_a_blocked_image_exits_3(self):
        img = self.f("P009_x.jpg", b"not allowlisted")
        out = os.path.join(self.d, "o.tar")
        rc, text = quiet(pod_bundle.main, ["pack", "--out", out, "--entry", img + "=selfies/P009_x.jpg"])
        self.assertEqual(rc, 3, text)
        self.assertIn("IMAGE GATE REFUSED", text)
        self.assertFalse(os.path.exists(out) or os.path.exists(out + ".part"))

    def test_an_allowed_image_is_packed_and_the_gate_is_asked_once_per_image(self):
        i1, i2 = self.f("P001_a.jpg", b"a"), self.f("P002_b.jpg", b"b")
        with mock.patch.object(pod_bundle, "gate_image", return_value=None) as g:
            pod_bundle.pack([(i1, "selfies/P001_a.jpg"), (i2, "selfies/P002_b.jpg")], os.path.join(self.d, "o.tar"))
        self.assertEqual([c.args[0] for c in g.call_args_list], [i1, i2])
        # an image smuggled in under a non-image name is still a checked source file
        with mock.patch.object(pod_bundle, "gate_image", return_value="IMAGE GATE REFUSED x") as g2:
            with self.assertRaises(SystemExit) as cm:
                pod_bundle.pack([(i1, "movie/innocent.txt")], os.path.join(self.d, "o2.tar"))
        self.assertEqual(cm.exception.code, 3)
        self.assertEqual(g2.call_count, 1)

    def test_main_reports_exit_2_for_bad_entries(self):
        a = self.f("a.txt")
        self.assertEqual(quiet(pod_bundle.main, ["pack", "--out", os.path.join(self.d, "o.tar"), "--entry", "no-equals-sign"])[0], 2)
        self.assertEqual(quiet(pod_bundle.main, ["pack", "--out", os.path.join(self.d, "o.tar"), "--entry", a + "=../x"])[0], 2)


class TestUnpackResults(Base):
    def good(self, name="r.tar", extra=()):
        vid, p1 = b"final-video", b"pass1-video"
        lst = ("%s  D1_x.mp4\n" % sha(vid)).encode()
        make_tar(os.path.join(self.d, name), [("out_movie", None), ("out_movie/pass1", None), ("out_movie/D1_x.mp4", vid), ("out_movie/pass1/D1_x_pass1.mp4", p1),
                                               ("out_movie/D1_x.FAIL.101010.partial", b"junk"), ("logs_movie", None), ("logs_movie/outputs_sha256.txt", lst),
                                               ("logs_movie/batch_status.txt", b"MOVIE_BATCH_SUCCESS runs_succeeded=1 of 1\n"), ("logs_movie_batch.txt", b"log")] + list(extra))
        return os.path.join(self.d, name)

    def dirs(self):
        return [os.path.join(self.d, n) for n in ("o", "p1", "lg")]

    def test_files_land_in_their_own_folders_and_the_final_video_is_verified(self):
        o, p1, lg = self.dirs()
        placed, skipped = pod_bundle.unpack_results(self.good(), o, p1, lg)
        self.assertEqual(sorted(os.listdir(o)), ["D1_x.mp4"])
        self.assertEqual(sorted(os.listdir(p1)), ["D1_x_pass1.mp4"])
        self.assertEqual(sorted(os.listdir(lg)), ["batch_status.txt", "logs_movie_batch.txt", "outputs_sha256.txt"])
        self.assertEqual(skipped, ["out_movie/D1_x.FAIL.101010.partial"])
        self.assertEqual(len(placed), 5)
        self.assertFalse(any(n.endswith(".part") for d in (o, p1, lg) for n in os.listdir(d)))
        ok, rep = pod_bundle.verify_outputs(o, lg)
        self.assertTrue(ok, rep)

    def test_every_unsafe_member_refuses_the_whole_archive_and_places_nothing(self):
        bads = [("../evil.mp4", b"x"), ("/abs/evil.mp4", b"x"), ("out_movie/../x.mp4", b"x"), ("other/x.mp4", b"x"), ("out_movie/sub/x.mp4", b"x"), ("logs_movie/a/b.txt", b"x"),
                ("out_movie/link.mp4", ("l", "/etc/passwd")), ("badtopdir", None), ("out_movie/ x.mp4", b"x"), ("logs_movie/.hidden", b"x")]
        for k, bad in enumerate(bads):
            o, p1, lg = [os.path.join(self.d, "%s%d" % (n, k)) for n in ("o", "p", "l")]
            with self.assertRaises(SystemExit, msg=bad[0]) as cm:
                pod_bundle.unpack_results(self.good("r%d.tar" % k, extra=[bad]), o, p1, lg)
            self.assertIn("UNSAFE MEMBER", str(cm.exception.code))
            self.assertFalse(any(os.path.exists(x) for x in (o, p1, lg)), bad[0])

    def test_an_existing_destination_file_is_never_overwritten(self):
        o, p1, lg = self.dirs()
        os.makedirs(o)
        open(os.path.join(o, "D1_x.mp4"), "wb").write(b"mine")
        with self.assertRaises(SystemExit) as cm:
            pod_bundle.unpack_results(self.good(), o, p1, lg)
        self.assertIn("REFUSING to overwrite", str(cm.exception.code))
        self.assertEqual(open(os.path.join(o, "D1_x.mp4"), "rb").read(), b"mine")
        self.assertFalse(os.path.exists(p1) or os.path.exists(lg))

    def test_verify_catches_a_wrong_hash_a_missing_video_an_extra_video_and_an_empty_list(self):
        o, p1, lg = self.dirs()
        pod_bundle.unpack_results(self.good(), o, p1, lg)
        open(os.path.join(o, "D1_x.mp4"), "wb").write(b"tampered")
        ok, rep = pod_bundle.verify_outputs(o, lg)
        self.assertFalse(ok); self.assertTrue(any(r.startswith("MISMATCH") for r in rep))
        os.remove(os.path.join(o, "D1_x.mp4"))
        ok, rep = pod_bundle.verify_outputs(o, lg)
        self.assertFalse(ok); self.assertTrue(any("MISSING LOCALLY" in r for r in rep))
        open(os.path.join(o, "extra.mp4"), "wb").write(b"e")
        self.assertTrue(any("NOT IN THE POD LIST" in r for r in pod_bundle.verify_outputs(o, lg)[1]))
        open(os.path.join(lg, "outputs_sha256.txt"), "w").write("")
        self.assertIn("EMPTY LIST", pod_bundle.verify_outputs(o, lg)[1][0])
        self.assertFalse(pod_bundle.verify_outputs(o, os.path.join(self.d, "nolog"))[0])

    def test_the_cli_reports_verified_and_the_exit_codes(self):
        o, p1, lg = self.dirs()
        rc, text = quiet(pod_bundle.main, ["unpack-results", "--tar", self.good(), "--out-dir", o, "--pass1-dir", p1, "--log-dir", lg])
        self.assertEqual(rc, 0, text); self.assertIn("BUNDLE VERIFIED", text); self.assertIn("skipped", text)
        rc2, text2 = quiet(pod_bundle.main, ["unpack-results", "--tar", self.good("r2.tar"), "--out-dir", o, "--pass1-dir", p1, "--log-dir", lg])
        self.assertEqual(rc2, 2, text2)


class TestRemoteCommandsRealShell(Base):
    """The Pod-side commands run by a REAL shell and GNU tar against a temp 'lab' folder."""

    def setUp(self):
        super().setUp()
        if not BASH or not shutil.which("tar"):
            self.skipTest("bash/tar not available")
        self.lab = os.path.join(REPO, "scripts", "tests", "_pb_lab_" + uuid.uuid4().hex[:8])
        os.makedirs(self.lab)
        self.addCleanup(shutil.rmtree, self.lab, True)

    def posix(self, p):
        r = subprocess.run([BASH, "-c", 'cygpath -u "$1" 2>/dev/null || echo "$1"', "_", p], capture_output=True, text=True)
        return r.stdout.strip()

    def sh(self, which):
        cmd = pod_bundle.command(which, self.posix(self.lab))
        r = subprocess.run([BASH, "-c", cmd], capture_output=True, text=True, env={**os.environ, "MSYS_NO_PATHCONV": "1"})
        return r.returncode, r.stdout + r.stderr

    def put(self, members):
        os.makedirs(os.path.join(self.lab, "_incoming"), exist_ok=True)
        make_tar(os.path.join(self.lab, "_incoming", "lab_bundle.tar"), members)

    def test_a_good_bundle_unpacks_and_scripts_become_executable(self):
        self.put([("selfies/P001_a.jpg", b"i"), ("templates/t.mp4", b"v"), ("movie/expected_sha256.txt", b"h"), ("run_movie.sh", b"echo hi\n")])
        rc, out = self.sh("unpack")
        self.assertEqual(rc, 0, out); self.assertIn("UNPACK_OK", out)
        self.assertEqual(open(os.path.join(self.lab, "templates", "t.mp4"), "rb").read(), b"v")
        self.assertTrue(os.path.isfile(os.path.join(self.lab, "selfies", "P001_a.jpg")))
        self.assertTrue(os.access(os.path.join(self.lab, "run_movie.sh"), os.X_OK))

    def test_any_bad_member_refuses_everything_before_extracting(self):
        for k, bad in enumerate([("../evil.txt", b"x"), ("/tmp/evil.txt", b"x"), ("selfies/sub/x.jpg", b"x"), ("other/x.mp4", b"x"), ("x.py", b"x"), ("selfies/link.jpg", ("l", "/etc/passwd")), ("selfies", None)]):
            shutil.rmtree(self.lab, True); os.makedirs(self.lab)
            self.put([("movie/ok.txt", b"ok"), bad])
            rc, out = self.sh("unpack")
            self.assertEqual(rc, 9, (bad[0], out)); self.assertIn("UNPACK_REFUSED", out)
            self.assertFalse(os.path.exists(os.path.join(self.lab, "movie")), bad[0])          # the good member was NOT extracted either
            self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.lab), "evil.txt")))

    def test_pack_bundles_the_result_folders_and_the_optional_batch_log(self):
        os.makedirs(os.path.join(self.lab, "out_movie", "pass1")); os.makedirs(os.path.join(self.lab, "logs_movie"))
        open(os.path.join(self.lab, "out_movie", "D1_x.mp4"), "wb").write(b"f")
        open(os.path.join(self.lab, "out_movie", "pass1", "D1_x_pass1.mp4"), "wb").write(b"p")
        open(os.path.join(self.lab, "logs_movie", "metrics.csv"), "w").write("m")
        open(os.path.join(self.lab, "secret_other.txt"), "w").write("not in the bundle")
        rc, out = self.sh("pack")
        self.assertEqual(rc, 0, out); self.assertIn("PACK_OK", out)
        names = sorted(tarfile.open(os.path.join(self.lab, "_incoming", "results_bundle.tar")).getnames())
        self.assertNotIn("secret_other.txt", names)
        self.assertNotIn("logs_movie_batch.txt", names)
        self.assertTrue({"out_movie/D1_x.mp4", "out_movie/pass1/D1_x_pass1.mp4", "logs_movie/metrics.csv"} <= set(names))
        open(os.path.join(self.lab, "logs_movie_batch.txt"), "w").write("b")
        self.assertEqual(self.sh("pack")[0], 0)
        self.assertIn("logs_movie_batch.txt", tarfile.open(os.path.join(self.lab, "_incoming", "results_bundle.tar")).getnames())

    def test_the_commands_have_no_double_quotes_and_an_unsafe_lab_is_refused(self):
        for w in ("unpack", "pack"):
            self.assertNotIn('"', pod_bundle.command(w))
        for bad in ("relative/path", "/a b", "/a/../b", "/a;rm"):
            with self.assertRaises(SystemExit):
                pod_bundle.command("unpack", bad)


class TestRoundTripWithFakeSsh(Base):
    def setUp(self):
        super().setUp()
        self.env = {"FAKE_ROOT": os.path.join(self.d, "remote"), "FAKE_STATE": os.path.join(self.d, "state")}
        os.makedirs(self.env["FAKE_ROOT"])
        self._old = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)
        self.addCleanup(self.restore)

    def restore(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def rpath(self, p):
        return os.path.join(self.env["FAKE_ROOT"], p.lstrip("/"))

    def test_upload_round_trip_one_transfer_then_the_pod_side_unpack(self):
        a, t = self.f("run_movie.sh", b"echo\n"), self.f("duo.mp4", os.urandom(5000))
        bundle = os.path.join(self.d, "lab_bundle.tar")
        pod_bundle.pack([(a, "run_movie.sh"), (t, "templates/duo.mp4")], bundle)
        rc = pod_transfer.main(["up", "--host", "h", "--ssh", SSH, "--to", "/workspace/lab/_incoming", bundle])
        self.assertEqual(rc, 0)
        rc, text = quiet(pod_bundle.main, ["remote", "unpack", "--host", "h", "--ssh", SSH])
        self.assertEqual(rc, 0, text); self.assertIn("UNPACK_OK", text)
        self.assertEqual(open(self.rpath("/workspace/lab/templates/duo.mp4"), "rb").read(), open(t, "rb").read())
        log = open(os.path.join(self.env["FAKE_STATE"], "log.txt")).read().splitlines()
        self.assertEqual(sum(1 for l in log if l.startswith("CMD cat >")) >= 1, True)

    def test_a_bad_bundle_is_refused_by_the_pod_side_and_nothing_appears(self):
        bundle = os.path.join(self.d, "lab_bundle.tar")
        make_tar(bundle, [("movie/ok.txt", b"ok"), ("../evil", b"x")])
        os.makedirs(self.rpath("/workspace/lab/_incoming"))
        shutil.copy(bundle, self.rpath("/workspace/lab/_incoming/lab_bundle.tar"))
        rc, text = quiet(pod_bundle.main, ["remote", "unpack", "--host", "h", "--ssh", SSH])
        self.assertEqual(rc, 1); self.assertIn("UNPACK_REFUSED", text)
        self.assertFalse(os.path.exists(self.rpath("/workspace/lab/movie")))

    def test_download_round_trip_pack_on_the_pod_one_transfer_unpack_and_verify(self):
        vid = os.urandom(4000)
        for rel, data in (("out_movie/D1_x.mp4", vid), ("out_movie/pass1/D1_x_pass1.mp4", b"p" * 3000), ("logs_movie/outputs_sha256.txt", ("%s  D1_x.mp4\n" % sha(vid)).encode()),
                          ("logs_movie/metrics_D1_x.csv", b"m"), ("logs_movie_batch.txt", b"log")):
            p = self.rpath("/workspace/lab/" + rel); os.makedirs(os.path.dirname(p), exist_ok=True); open(p, "wb").write(data)
        rc, text = quiet(pod_bundle.main, ["remote", "pack", "--host", "h", "--ssh", SSH])
        self.assertEqual(rc, 0, text); self.assertIn("PACK_OK", text)
        got = os.path.join(self.d, "got")
        self.assertEqual(pod_transfer.main(["down", "--host", "h", "--ssh", SSH, "--to", got, "/workspace/lab/_incoming/results_bundle.tar"]), 0)
        o, p1, lg = [os.path.join(self.d, n) for n in ("o", "p1", "lg")]
        rc, text = quiet(pod_bundle.main, ["unpack-results", "--tar", os.path.join(got, "results_bundle.tar"), "--out-dir", o, "--pass1-dir", p1, "--log-dir", lg])
        self.assertEqual(rc, 0, text); self.assertIn("BUNDLE VERIFIED", text)
        self.assertEqual(open(os.path.join(o, "D1_x.mp4"), "rb").read(), vid)
        self.assertEqual(os.listdir(p1), ["D1_x_pass1.mp4"])

    def test_a_remote_step_that_fails_is_reported_as_failure(self):
        rc, text = quiet(pod_bundle.main, ["remote", "unpack", "--host", "h", "--ssh", '"%s" -I "%s"' % (sys.executable, os.path.join(self.d, "no_such_fake.py"))])
        self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
