"""Stage C2.6 Phase 0: the standalone single-shot readiness probe, against a FAKE host only (no ssh process, no network, no RunPod, no database)."""
import io
import json
import os
import shutil
import tempfile
import threading
import unittest

from scripts import readiness_probe as probe
from worker.pod_lifecycle import parse_policy
from worker.tests.test_gpu_readiness import FP, POD, PUB
from worker.tests.test_gpu_readiness_c25 import AGENT, MAN, Host, readiness

HOST, PORT, BOOT = "203.0.113.7", 22038, "2026-12-07T10:00:00.000Z"
PIN = {"ssh_host_key_type": "ssh-ed25519", "ssh_host_key_public": PUB, "ssh_host_key_fingerprint": FP}


class ProbeCase(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="probe_"); self.addCleanup(shutil.rmtree, self.d, True)

    def policy_file(self, **over):
        doc = dict({"approved_pod_id": POD, "key_path": "/keys/id_secret_path", "provider_boot_id_verified": True}, **PIN)
        doc.update(over)
        p = os.path.join(self.d, "policy.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        return p

    def go(self, argv, host=None, **kw):
        host = host or Host()
        out = io.StringIO()
        self.host = host
        rc = probe.main(argv, environ={}, out=out, run_factory=None,
                        ready_factory=lambda pol, env, rf: readiness(host, pol=pol, **kw))
        self.text = out.getvalue()
        return rc

    def run_args(self, **over):
        a = ["--policy", over.pop("policy", None) or self.policy_file(), "--run", "--host", HOST, "--port", str(PORT), "--provider-boot", BOOT]
        return a


class TestProbeRun(ProbeCase):
    def test_a_healthy_fake_pod_is_ready_after_exactly_one_run(self):
        self.assertEqual(self.go(self.run_args()), 0, self.text)
        self.assertIn("READY", self.text)
        self.assertIn("%d models verified" % len(MAN), self.text)
        h = self.host
        self.assertEqual((h.count("pod_agent.py preflight"), h.count("df -Pk"), h.count("sha256sum -c"), h.count("random/boot_id")), (1, 1, len(MAN), 2))     # one pass: no repeat, no retry
        for argv in h.argvs:
            self.assertIn("StrictHostKeyChecking=yes", argv)
            self.assertIn("ControlPath=none", argv)
            self.assertNotIn("StrictHostKeyChecking=accept-new", argv)

    def test_output_never_contains_the_address_port_key_path_or_key(self):
        self.go(self.run_args())
        for s in (HOST, str(PORT), "/keys/id_secret_path", PUB, "SHA256:"):
            self.assertNotIn(s, self.text)
        self.go(self.run_args(), host=Host(rc255=b"Host key verification failed. sentinel-424242"))
        for s in (HOST, str(PORT), "/keys/id_secret_path", PUB, "sentinel-424242"):
            self.assertNotIn(s, self.text)

    def test_failures_exit_nonzero_name_the_problem_and_are_never_retried(self):
        cases = (
            (Host(vol_ok=False), 1, "not mounted", {"df -Pk": 1}),
            (Host(link="LINK_WRONG"), 1, "link", {"LINK_OK": 1}),
            (Host(agent_sha="f" * 64), 1, "does not match", {"tar -xf": 1}),
            (Host(preflight={"ok": False, "problems": ["no GPU visible (nvidia-smi)"]}), 1, "no GPU", {"pod_agent.py preflight": 1}),
            (Host(models={"extra_model": "FAILED"}), 1, "extra_model", {"sha256sum -c": 1}),                 # models are checked in sorted order; the first bad one ends the run
            (Host(models={"gfpgan_1.4": None}), 1, "gfpgan_1.4", {}),
            (Host(rc255=b"Connection refused"), 1, "could not be reached", {"random/boot_id": 1}),
            (Host(rc255=b"Host key verification failed."), 3, "host key", {"random/boot_id": 1}),
        )
        for host, rc, word, counts in cases:
            self.assertEqual(self.go(self.run_args(), host=host), rc, word + self.text)
            self.assertIn("NOT READY", self.text)
            self.assertIn(word, self.text.lower() if word.islower() else self.text)
            for needle, n in counts.items():
                self.assertEqual(host.count(needle), n, (word, needle))                   # a transient failure is reported once, not retried

    def test_a_pod_restart_during_the_run_is_not_ready(self):
        def reboot(h, cmd):
            if "sha256sum -c" in cmd and h.count("sha256sum -c") == len(MAN):
                h.start = "999999"
        self.assertEqual(self.go(self.run_args(), host=Host(on_cmd=reboot)), 1)
        self.assertIn("restarted", self.text)

    def test_a_ready_result_the_controller_cannot_confirm_is_not_ready(self):
        from worker.gpu_readiness import GpuReadiness
        real = GpuReadiness.verify
        GpuReadiness.verify = lambda self, res, key: ["the manifest digest in the evidence is not the one of the local manifest"]
        try:
            self.assertEqual(self.go(self.run_args()), 1)
        finally:
            GpuReadiness.verify = real
        self.assertIn("NOT confirmed", self.text)

    def test_the_wall_clock_limit_kills_the_run_and_leaves_no_thread(self):
        before = threading.active_count()
        gate = threading.Event()
        self.addCleanup(gate.set)

        class Slow(Host):
            def run(self, argv, **kw):
                gate.wait(30)                                                           # a hung ssh: only the cancel event (set by the limit) ends the check
                return super().run(argv, **kw)
        out = io.StringIO()
        h = Slow()
        timer_args = self.run_args() + ["--max-seconds", "10"]
        orig = threading.Timer

        class Fast(orig):                                                               # shorten the 10 s minimum for the test only
            def __init__(self, interval, fn, *a, **k):
                super().__init__(0.3, fn, *a, **k)
        threading.Timer = Fast
        try:
            def cancelling_run_factory(pol, env, rf):
                g = readiness(h, pol=pol)
                g.run_factory = lambda cancel: (lambda argv, **kw: (cancel.wait(30), (_ for _ in ()).throw(__import__("worker.gpu_readiness", fromlist=["Cancelled"]).Cancelled()))[1])
                return g
            rc = probe.main(timer_args, environ={}, out=out, ready_factory=cancelling_run_factory)
        finally:
            threading.Timer = orig
        self.assertEqual(rc, 4)
        self.assertIn("wall-clock", out.getvalue())
        self.assertLessEqual(threading.active_count(), before)


class TestProbeRefusals(ProbeCase):
    def test_the_boot_identity_rule_is_not_bypassed_and_there_is_no_override_flag(self):
        p = self.policy_file(provider_boot_id_verified=False)                          # the default: unattested
        self.assertEqual(self.go(self.run_args(policy=p)), 1)
        self.assertIn("UNVERIFIED", self.text)
        self.assertEqual(self.host.cmds, [])                                           # SSH was never opened
        for flag in ("--allow-no-boot-id", "--skip-boot-check", "--insecure", "--accept-new", "--no-pin"):
            self.assertEqual(self.go(self.run_args(policy=p) + [flag]), 2)
            self.assertEqual(self.host.cmds, [])

    def test_a_missing_provider_boot_id_is_not_ready_without_ssh(self):
        a = ["--policy", self.policy_file(), "--run", "--host", HOST, "--port", str(PORT)]
        self.assertEqual(self.go(a), 1)
        self.assertEqual(self.host.cmds, [])
        self.assertIn("boot identity", self.text)

    def test_no_pin_means_no_ssh(self):
        p = self.policy_file(ssh_host_key_type=None, ssh_host_key_public=None, ssh_host_key_fingerprint=None)
        self.assertEqual(self.go(self.run_args(policy=p)), 1)
        self.assertIn("not pinned", self.text)
        self.assertEqual(self.host.cmds, [])

    def test_bad_usage_is_refused_before_anything_is_contacted(self):
        pol = self.policy_file()
        for argv in (["--policy", pol], ["--policy", pol, "--run", "--check"], ["--policy", pol, "--run"], ["--policy", pol, "--run", "--host", HOST],
                     ["--policy", pol, "--run", "--host", "bad host", "--port", "22", "--provider-boot", BOOT],
                     ["--policy", pol, "--run", "--host", HOST, "--port", "0", "--provider-boot", BOOT],
                     ["--policy", pol, "--run", "--host", HOST, "--port", "22", "--provider-boot", "bad boot!"],
                     ["--policy", pol, "--run", "--host", HOST, "--port", "22", "--provider-boot", BOOT, "--max-seconds", "1"],
                     ["--policy", os.path.join(self.d, "missing.json"), "--check"]):
            self.assertEqual(self.go(argv), 2, argv)
            self.assertEqual(self.host.cmds, [], argv)

    def test_a_policy_that_can_start_pods_is_refused(self):
        p = self.policy_file(auto_start_enabled=True)
        self.assertEqual(self.go(["--policy", p, "--check"]), 2)
        self.assertIn("auto_start_enabled", self.text)

    def test_an_unknown_policy_field_is_refused(self):
        self.assertEqual(self.go(["--policy", self.policy_file(surprise=1), "--check"]), 2)

    def test_the_manifest_or_required_list_missing_is_not_ready(self):
        for kw, word in (({"man": {}}, "manifest"), ({"req": []}, "required"), ({"digest": None}, "manifest")):
            self.assertEqual(self.go(self.run_args(), **kw), 1, kw)
            self.assertIn(word, self.text)
            self.assertEqual(self.host.cmds, [])


class TestProbeCheck(ProbeCase):
    def test_check_is_offline_and_reports_whether_a_pod_could_pass(self):
        self.assertEqual(self.go(["--policy", self.policy_file(), "--check"]), 0, self.text)
        self.assertIn("Nothing was contacted", self.text)
        self.assertEqual(self.host.cmds, [])
        self.assertEqual(self.go(["--policy", self.policy_file(provider_boot_id_verified=False), "--check"]), 1)
        self.assertIn("UNVERIFIED", self.text)
        self.assertEqual(self.host.cmds, [])

    def test_the_default_policy_values_are_unchanged(self):
        p = parse_policy({"approved_pod_id": POD, "key_path": "k"})
        self.assertIs(p.require_provider_boot_id, True)
        self.assertIs(p.provider_boot_id_verified, False)
        self.assertIs(p.auto_start_enabled, False)

    def test_check_with_the_real_default_factory_contacts_nothing(self):
        out = io.StringIO()
        rc = probe.main(["--policy", self.policy_file(), "--check"], environ={}, out=out)          # make_ready_check with no templates configured
        self.assertEqual(rc, 1)
        self.assertIn("required", out.getvalue())


class TestProbeSource(unittest.TestCase):
    def test_the_probe_has_no_loop_no_sleep_no_network_no_process_and_no_weaker_mode(self):
        src = open(os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "readiness_probe.py"), encoding="utf-8").read()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        body = code.split('"""', 2)[2]                                                  # without the docstring
        import re
        self.assertIsNone(re.search(r"^\s*(while|for)\s", body, re.M))                 # no loop statement at all
        for bad in ("sleep(","import subprocess", "import socket", "urllib", "requests", "http.client", "runpod", "psycopg", "shell=True", "accept-new", "StrictHostKeyChecking=no",
                    "os.system", "start_pod", "stop_pod", "terminate", "require_provider_boot_id=False", "provider_boot_id_verified=True"):
            self.assertNotIn(bad, body, bad)


if __name__ == "__main__":
    unittest.main()
