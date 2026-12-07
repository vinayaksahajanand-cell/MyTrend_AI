"""The Pod-side `link_cmd` run in a REAL POSIX shell on a real filesystem (WSL on Windows, sh elsewhere): it must never overwrite, delete or hide existing data. Skipped (loudly) if no POSIX shell with symlinks is available."""
import os
import subprocess
import shutil
import unittest

from worker.pod_lifecycle import SshPodPrep, parse_policy

POL = parse_policy({"approved_pod_id": "abc123def456", "key_path": "k"})


def sh_argv():
    if os.name == "nt":
        w = shutil.which("wsl.exe")
        return [w, "-e", "sh"] if w else None
    s = shutil.which("sh")
    return [s] if s else None


def run(script):
    """The script goes to the shell on STDIN (no quoting problems through wsl.exe)."""
    argv = sh_argv()
    if argv is None:
        raise unittest.SkipTest("no POSIX shell available")
    try:
        r = subprocess.run(argv, input=script.encode(), capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        raise unittest.SkipTest("POSIX shell not usable")
    return r.returncode, r.stdout.decode("utf-8", "replace")


class TestLinkCommand(unittest.TestCase):
    n = 0

    def case(self, setup, check):
        """setup: shell lines run in a fresh sandbox ($B; $FF = FaceFusion dir, $B/models_persist = the persistent folder); then the REAL link command twice; then check lines."""
        TestLinkCase = type(self)
        TestLinkCase.n += 1
        base = "/tmp/mt_link_%d_%d" % (os.getpid(), TestLinkCase.n)
        pol = type(POL)(**{**POL.__dict__, "models_dir": base + "/models_persist"})
        cmd = SshPodPrep.link_cmd(pol, base + "/ff")
        lines = ["B=%s; FF=$B/ff; rm -rf $B; mkdir -p $FF" % base, setup, 'echo "FIRST:$(%s)"' % cmd, 'echo "SECOND:$(%s)"' % cmd, check, 'rm -rf "$B"']
        return run("\n".join(lines) + "\n")

    def test_the_command_text_never_deletes_recursively_or_forces(self):
        c = SshPodPrep.link_cmd(POL, "/workspace/facefusion")
        for bad in ("rm ", "-f ", "--force", "mv ", "cp "):
            self.assertNotIn(bad, c)
        self.assertIn("rmdir", c); self.assertIn("ln -s", c)

    def test_nothing_there_creates_the_link_and_a_second_run_is_idempotent(self):
        rc, out = self.case("", 'test -L $FF/.assets/models && echo ISLINK; readlink $FF/.assets/models | grep -q models_persist && echo POINTS_RIGHT')
        self.assertIn("FIRST:LINK_OK", out); self.assertIn("SECOND:LINK_OK", out); self.assertIn("ISLINK", out); self.assertIn("POINTS_RIGHT", out)

    def test_an_empty_models_folder_is_replaced_by_the_link(self):
        rc, out = self.case("mkdir -p $FF/.assets/models", 'test -L $FF/.assets/models && echo ISLINK')
        self.assertIn("FIRST:LINK_OK", out); self.assertIn("ISLINK", out)

    def test_a_non_empty_models_folder_is_never_replaced_or_hidden(self):
        rc, out = self.case("mkdir -p $FF/.assets/models; echo precious > $FF/.assets/models/keep.onnx", 'test ! -L $FF/.assets/models && echo STILL_A_DIR; cat $FF/.assets/models/keep.onnx')
        self.assertIn("FIRST:LINK_BLOCKED", out); self.assertIn("SECOND:LINK_BLOCKED", out); self.assertIn("STILL_A_DIR", out); self.assertIn("precious", out)

    def test_a_link_to_somewhere_else_is_reported_and_left_alone(self):
        rc, out = self.case("mkdir -p $FF/.assets $B/elsewhere; ln -s $B/elsewhere $FF/.assets/models", 'readlink $FF/.assets/models | grep -q elsewhere && echo UNCHANGED')
        self.assertIn("FIRST:LINK_WRONG", out); self.assertIn("UNCHANGED", out)

    def test_existing_persistent_models_stay_intact_and_become_visible(self):
        rc, out = self.case("mkdir -p $B/models_persist $FF/.assets/models; echo keepme > $B/models_persist/yoloface_8n.onnx", 'cat $FF/.assets/models/yoloface_8n.onnx; cat $B/models_persist/yoloface_8n.onnx')
        self.assertIn("FIRST:LINK_OK", out); self.assertEqual(out.count("keepme"), 2)

    def test_a_file_in_the_way_is_blocked(self):
        rc, out = self.case("mkdir -p $FF/.assets; echo x > $FF/.assets/models", 'cat $FF/.assets/models')
        self.assertIn("FIRST:LINK_BLOCKED", out); self.assertIn("x", out.split("SECOND:LINK_BLOCKED")[-1])

    def test_a_file_where_the_persistent_folder_should_be_creates_no_link(self):
        rc, out = self.case("echo x > $B/models_persist", 'test ! -e $FF/.assets/models && echo NO_LINK_MADE')
        self.assertNotIn("LINK_OK", out); self.assertIn("NO_LINK_MADE", out)


if __name__ == "__main__":
    unittest.main()
