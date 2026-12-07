"""Stages C2.4/C2.5: SSH host-key pinning and the pinned transport (the readiness check itself is tested in test_gpu_readiness_c25.py). A fake `run` stands in for ssh: no process, no network, no Pod. Where OpenSSH is installed, `ssh -G`
(prints effective options WITHOUT connecting) and `ssh-keygen` on a throwaway local key confirm the pieces against the real tools."""
import base64
import hashlib
import io
import json
import os
import shutil
import struct
import subprocess
import tempfile
import unittest

from scripts import ssh_pin as pin_tool
from worker import ssh_pin
from worker.gpu_readiness import HostKeyMismatch, PinnedSshPodPrep, ReadinessFatal, pinned_ssh_argv
from worker.pod_control import PodControlError, PodInfo
from worker.pod_lifecycle import LifecyclePolicy, PolicyError, parse_policy
from worker.remote_pod import PodSession

POD = "abc123def456"


def make_pub(seed=7):
    raw = struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32) + bytes((seed + i) % 256 for i in range(32))
    return base64.b64encode(raw).decode(), raw


PUB, RAW = make_pub()
FP = "SHA256:" + base64.b64encode(hashlib.sha256(RAW).digest()).decode().rstrip("=")
PIN = {"ssh_host_key_type": "ssh-ed25519", "ssh_host_key_public": PUB, "ssh_host_key_fingerprint": FP}
INFO = PodInfo(POD, "RUNNING", "203.0.113.7", 22038, 0.59)
SENTINEL = "sentinel-host-output-424242"


def policy(**kw):
    return LifecyclePolicy(approved_pod_id=POD, key_path="/keys/id_test", **dict(PIN, **kw))


class R:
    def __init__(self, rc=0, out=b"", err=b""):
        self.returncode, self.stdout, self.stderr = rc, out, err


class TestPin(unittest.TestCase):
    def test_the_fingerprint_matches_an_independent_computation(self):
        self.assertEqual(ssh_pin.fingerprint(PUB), FP)
        self.assertEqual(ssh_pin.validate("ssh-ed25519", PUB, FP), FP)

    def test_bad_pins_are_refused_without_echoing_key_material(self):
        other, _ = make_pub(99)
        rsa = base64.b64encode(struct.pack(">I", 7) + b"ssh-rsa" + b"x" * 60).decode()
        short = base64.b64encode(struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32) + b"y" * 31).decode()
        cases = [("ssh-rsa", PUB, FP), ("ssh-ed25519", PUB, "SHA256:short"), ("ssh-ed25519", PUB, FP[:-1] + ("A" if FP[-1] != "A" else "B")), ("ssh-ed25519", other, FP),
                 ("ssh-ed25519", "!!!not base64!!!" * 5, FP), ("ssh-ed25519", rsa, FP), ("ssh-ed25519", short, FP), (None, None, None), ("ssh-ed25519", 5, FP)]
        for c in cases:
            with self.assertRaises(ssh_pin.PinError, msg=str(c)[:60]) as cm:
                ssh_pin.validate(*c)
            self.assertNotIn(PUB, str(cm.exception))

    def test_a_public_key_line_loses_its_comment_and_only_ed25519_is_accepted(self):
        self.assertEqual(ssh_pin.parse_public_line("ssh-ed25519 %s root@pod\n" % PUB), ("ssh-ed25519", PUB))
        for bad in ("", "ssh-rsa AAAA", "ssh-ed25519", "ssh-ed25519 notbase64"):
            with self.assertRaises(ssh_pin.PinError):
                ssh_pin.parse_public_line(bad)

    def test_the_known_hosts_line_binds_the_key_to_this_address_and_port(self):
        self.assertEqual(ssh_pin.known_hosts_line("203.0.113.7", 22038, PUB), "[203.0.113.7]:22038 ssh-ed25519 %s\n" % PUB)
        for host, port in (("bad host", 22), ("1.2.3.4\nevil", 22), ("1.2.3.4", 0), ("1.2.3.4", True), ("1.2.3.4", "22")):
            with self.assertRaises(ssh_pin.PinError):
                ssh_pin.known_hosts_line(host, port, PUB)


class TestPolicyPin(unittest.TestCase):
    base = {"approved_pod_id": POD, "key_path": "k"}

    def test_no_pin_is_allowed_and_a_complete_valid_pin_is_kept(self):
        self.assertIsNone(parse_policy(dict(self.base)).ssh_host_key_public)
        p = parse_policy(dict(self.base, **PIN))
        self.assertEqual((p.ssh_host_key_type, p.ssh_host_key_public, p.ssh_host_key_fingerprint), ("ssh-ed25519", PUB, FP))

    def test_partial_or_inconsistent_pins_refuse_the_whole_policy(self):
        for bad in ({"ssh_host_key_public": PUB}, {"ssh_host_key_type": "ssh-ed25519", "ssh_host_key_public": PUB}, dict(PIN, ssh_host_key_fingerprint="SHA256:" + "A" * 43),
                    dict(PIN, ssh_host_key_type="ssh-rsa"), dict(PIN, ssh_host_key_public="x" * 80)):
            with self.assertRaises(PolicyError, msg=str(bad)[:50]) as cm:
                parse_policy(dict(self.base, **bad))
            self.assertNotIn(PUB, str(cm.exception))


class TestPinnedTransport(unittest.TestCase):
    def prep(self, fn):
        self.calls = []

        def run(argv, **kw):
            kh = next(a for a in argv if a.startswith("UserKnownHostsFile=")).split("=", 1)[1]
            self.calls.append({"argv": argv, "kh_path": kh, "kh": open(kh, encoding="ascii").read(), "kw": kw})
            return fn(argv, kw)
        return PinnedSshPodPrep(PUB, run=run)

    S = PodSession(POD, "203.0.113.7", 22038, "/keys/id_test", 0.59, 0.6, 1.7e9, 1.0, 2.0, 1)

    def test_every_command_is_pinned_strict_and_the_temporary_file_is_removed(self):
        p = self.prep(lambda a, kw: R(0, b"hello"))
        rc, out = p._exec(self.S, "echo hi", timeout=5)
        c = self.calls[0]
        self.assertEqual((rc, out), (0, "hello"))
        for need in ("StrictHostKeyChecking=yes", "HostKeyAlgorithms=ssh-ed25519", "BatchMode=yes", "IdentitiesOnly=yes", "CheckHostIP=no", "UpdateHostKeys=no", "ControlMaster=no", "ControlPath=none", "GlobalKnownHostsFile=" + os.devnull):
            self.assertIn(need, c["argv"])
        self.assertNotIn("StrictHostKeyChecking=accept-new", c["argv"])
        self.assertNotIn("StrictHostKeyChecking=no", c["argv"])
        self.assertEqual(c["kh"], "[203.0.113.7]:22038 ssh-ed25519 %s\n" % PUB)           # ONLY the pinned key, bound to this address and port
        self.assertFalse(os.path.exists(c["kh_path"]))
        self.assertFalse(c["kw"].get("shell", False))
        self.assertEqual(c["argv"][-2:], ["root@203.0.113.7", "echo hi"])

    def test_a_key_mismatch_is_fatal_and_other_connection_errors_are_not(self):
        for err in (b"Host key verification failed.", b"@@@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @@@", b"No ED25519 host key is known for [203.0.113.7]:22038 and you have requested strict checking."):
            with self.assertRaises(HostKeyMismatch) as cm:
                self.prep(lambda a, kw, e=err: R(255, b"", e + b" " + SENTINEL.encode()))._exec(self.S, "x")
            self.assertNotIn(SENTINEL, str(cm.exception))
        for err in (b"ssh: connect to host 203.0.113.7 port 22038: Connection refused", b"Permission denied (publickey)."):
            with self.assertRaises(PodControlError) as cm:
                self.prep(lambda a, kw, e=err: R(255, b"", e))._exec(self.S, "x")
            self.assertNotIsInstance(cm.exception, ReadinessFatal)

    def test_timeouts_and_os_errors_are_reported_as_unreachable(self):
        def boom(a, kw):
            raise subprocess.TimeoutExpired("ssh", 1)
        with self.assertRaises(PodControlError):
            self.prep(boom)._exec(self.S, "x")

        def oserr(a, kw):
            raise OSError("no ssh")
        with self.assertRaises(PodControlError):
            self.prep(oserr)._exec(self.S, "x")
        self.assertFalse(os.path.exists(self.calls[0]["kh_path"]))                         # removed also on errors

    def test_a_remote_exit_code_is_returned_not_mistaken_for_a_connection_failure(self):
        rc, out = self.prep(lambda a, kw: R(1, b"nope"))._exec(self.S, "x")
        self.assertEqual((rc, out), (1, "nope"))

    def test_a_bad_pin_cannot_build_the_transport(self):
        with self.assertRaises(ssh_pin.PinError):
            PinnedSshPodPrep("garbage")


class TestAgainstRealOpenSsh(unittest.TestCase):
    """Local, offline, harmless: only `ssh -G` (no connection) and `ssh-keygen` on a key generated in a temporary folder."""
    def test_ssh_dash_G_shows_the_effective_strict_options(self):
        ssh = shutil.which("ssh")
        if not ssh:
            self.skipTest("no OpenSSH client installed")
        s = PodSession(POD, "203.0.113.7", 22038, "", 0.59, 0.6, 1.7e9, 1.0, 2.0, 1)
        argv = pinned_ssh_argv(s, "true", "UNUSED_KNOWN_HOSTS", ("ssh",))
        r = subprocess.run([ssh, "-G"] + argv[1:-1], capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr[:200])
        eff = {l.split(" ", 1)[0].lower(): l.split(" ", 1)[1].strip().lower() for l in r.stdout.splitlines() if " " in l}
        self.assertEqual(eff["stricthostkeychecking"], "true")
        self.assertEqual(eff["hostkeyalgorithms"], "ssh-ed25519")
        self.assertEqual(eff["batchmode"], "yes")
        self.assertEqual(eff["identitiesonly"], "yes")
        self.assertEqual(eff["checkhostip"], "no")
        self.assertIn("unused_known_hosts", eff["userknownhostsfile"])

    def test_our_fingerprint_equals_ssh_keygens_for_a_real_throwaway_key(self):
        kg = shutil.which("ssh-keygen")
        if not kg:
            self.skipTest("no ssh-keygen installed")
        d = tempfile.mkdtemp(prefix="pin_real_"); self.addCleanup(shutil.rmtree, d, True)
        key = os.path.join(d, "k")
        subprocess.run([kg, "-q", "-t", "ed25519", "-N", "", "-f", key], check=True, capture_output=True, timeout=30)
        line = open(key + ".pub", encoding="utf-8").read()
        kt, pub = ssh_pin.parse_public_line(line)
        listed = subprocess.run([kg, "-l", "-f", key + ".pub"], capture_output=True, text=True, timeout=30).stdout
        self.assertIn(ssh_pin.fingerprint(pub), listed)
        out = io.StringIO()
        self.assertEqual(pin_tool.main(["--public-key-file", key + ".pub"], out), 0)
        self.assertIn(ssh_pin.fingerprint(pub), out.getvalue())


class TestPinTool(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="pintool_"); self.addCleanup(shutil.rmtree, self.d, True)

    def write(self, text):
        p = os.path.join(self.d, "f.pub")
        open(p, "w", encoding="utf-8").write(text)
        return p

    def go(self, path):
        out = io.StringIO()
        return pin_tool.main(["--public-key-file", path], out), out.getvalue()

    def test_a_public_key_gives_the_three_policy_fields(self):
        rc, text = self.go(self.write("ssh-ed25519 %s root@host\n" % PUB))
        self.assertEqual(rc, 0)
        doc = json.loads(text[text.index("{"):])
        self.assertEqual(doc, PIN)
        parse_policy({"approved_pod_id": POD, "key_path": "k", **doc})                      # and the policy accepts exactly that output

    def test_a_private_key_a_wrong_type_garbage_and_a_missing_file_are_refused(self):
        self.assertEqual(self.go(self.write("-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n"))[0], 2)
        self.assertEqual(self.go(self.write("ssh-rsa AAAAB3NzaC1yc2E\n"))[0], 1)
        self.assertEqual(self.go(self.write(""))[0], 1)
        self.assertEqual(self.go(os.path.join(self.d, "missing"))[0], 1)

    def test_the_tool_never_prints_a_private_key_line(self):
        rc, text = self.go(self.write("-----BEGIN OPENSSH PRIVATE KEY-----\nSECRETBODY\n"))
        self.assertNotIn("SECRETBODY", text)


if __name__ == "__main__":
    unittest.main()
