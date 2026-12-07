"""`scripts/pod_session.py link-models`: the one-time, safe link of FaceFusion's models folder to the Network Volume folder on a new Pod. Fake `subprocess.run`: no network, no Pod."""
import io
import json
import os
import subprocess
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

from scripts import pod_session

POD = "abc123def456"


def approval(**over):
    doc = {"approved_pod_id": POD, "host": "203.0.113.7", "port": 22053, "key_path": "C:/keys/id_test", "rate_per_hour": 0.59, "cost_cap_usd": 0.25,
           "deploy_epoch": time.time() - 60, "no_new_job_after_s": 1200, "hard_stop_s": 1500, "max_jobs": 3, "remote_cleanup": True, "note": "test"}
    doc.update(over)
    return doc


class Fake:
    def __init__(self, out=b"LINK_OK\n", rc=0, raises=None):
        self.calls, self.out, self.rc, self.raises = [], out, rc, raises

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        if self.raises:
            raise self.raises
        return subprocess.CompletedProcess(argv, self.rc, self.out, b"")


class TestLinkModels(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.path = os.path.join(self.d, "approval.json")
        self.key = os.path.join(self.d, "id_test")                                                      # a placeholder file (the loader only checks that the path exists); not a key
        with open(self.key, "w", encoding="utf-8") as fh:
            fh.write("placeholder, not a key\n")

    def write(self, **over):
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(approval(key_path=self.key, **over), fh)

    def go(self, fake, argv=None):
        buf = io.StringIO()
        with mock.patch("subprocess.run", fake), redirect_stdout(buf):
            rc = pod_session.main(argv or ["link-models", self.path])
        return rc, buf.getvalue()

    def test_a_clean_link_runs_the_safe_step_once_on_the_approved_pod_only(self):
        self.write(); f = Fake()
        rc, out = self.go(f)
        self.assertEqual(rc, 0); self.assertIn("MODELS LINKED", out)
        self.assertEqual(len(f.calls), 1)
        argv = f.calls[0]
        self.assertIn("root@203.0.113.7", argv); self.assertIn("22053", argv)
        cmd = argv[-1]                                                                                  # the remote command: only mkdir -p, rmdir and ln -s (never -f, never rm)
        self.assertIn("/workspace/mytrend_models", cmd); self.assertIn("ln -s", cmd); self.assertIn("rmdir", cmd)
        for forbidden in ("rm -", "ln -sf", "ln -fs", "mv ", "sudo", "curl", "wget"):
            self.assertNotIn(forbidden, cmd)

    def test_a_wrong_link_or_a_non_empty_folder_is_reported_not_changed(self):
        for out_text in (b"LINK_WRONG\n", b"LINK_BLOCKED\n", b"nothing useful\n"):
            self.write(); rc, out = self.go(Fake(out=out_text))
            self.assertEqual(rc, 1, msg=out_text); self.assertIn("NOT LINKED", out); self.assertNotIn("MODELS LINKED", out)

    def test_an_unreachable_pod_is_a_failure_not_a_crash(self):
        self.write()
        for exc in (OSError("boom"), subprocess.TimeoutExpired("ssh", 60)):
            rc, out = self.go(Fake(raises=exc))
            self.assertEqual(rc, 1); self.assertIn("NOT LINKED", out)

    def test_a_failing_remote_command_is_a_failure(self):
        self.write(); rc, out = self.go(Fake(out=b"LINK_OK\n", rc=255))
        self.assertEqual(rc, 1); self.assertIn("NOT LINKED", out)

    def test_nothing_is_run_without_a_valid_approval_or_when_the_session_is_over(self):
        f = Fake()                                                                                      # no approval file
        rc, out = self.go(f); self.assertEqual((rc, len(f.calls)), (1, 0)); self.assertIn("NOT APPROVED", out)
        self.write(deploy_epoch=time.time() - 5000); f = Fake()                                         # past the hard stop: the guard refuses
        rc, out = self.go(f); self.assertEqual((rc, len(f.calls)), (1, 0)); self.assertIn("NOT LINKED", out)

    def test_the_other_subcommands_are_unchanged(self):
        self.write(); f = Fake()
        rc, out = self.go(f, ["check", self.path])
        self.assertEqual(rc, 0); self.assertEqual(f.calls, [])                                          # check never connects


if __name__ == "__main__":
    unittest.main()
