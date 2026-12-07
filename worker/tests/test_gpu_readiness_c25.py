"""Stage C2.5: the readiness check (fake host, no network, no Pod), its independent verification, the background runner (real threads, fake check), and `cancellable_run` against REAL local child
processes (including a grandchild that must die with its parent). Nothing here contacts anything."""
import dataclasses
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from worker import ssh_pin
from worker.gpu_readiness import (Cancelled, GpuReadiness, HostKeyMismatch, PinnedSshChannel, ReadinessRunner, ReadyKey, ReapError, Result, _ORPHANS, cancellable_run, classify, kill_tree,
                                  manifest_digest_of_files, sha256_hex)
from worker.pod_control import PodInfo
from worker.remote_pod import PodChannelError, PodSession, ssh_argv
from worker.tests.test_gpu_readiness import FP, INFO, POD, PUB, R, policy

AGENT = b"# a pod agent for the tests\nprint('hi')\n"
MAN = {"inswapper_128": ("a" * 64, "11111111"), "gfpgan_1.4": ("b" * 64, "22222222"), "extra_model": ("c" * 64, "33333333")}
REQ = ["inswapper_128", "gfpgan_1.4"]
DIGEST = "d" * 64
KEY = ReadyKey(1, 1, POD, "boot-1", "203.0.113.7", 22038)
SENTINEL = "sentinel-host-output-424242"


class Host:
    """A fake Pod answering the commands the readiness check sends. Records every command; `on_cmd(cmd)` can change the host in the middle of a check."""

    def __init__(self, **kw):
        self.boot, self.start, self.vol_ok, self.free_kb, self.link = "0123456789abcdef0123456789abcdef0123", "424242", True, 9_000_000, "LINK_OK"
        self.models, self.preflight, self.agent_sha, self.rc255, self.on_cmd, self.cmds, self.argvs = {}, {"ok": True}, sha256_hex(AGENT), None, None, [], []
        self.__dict__.update(kw)

    def run(self, argv, **kw):
        cmd = argv[-1]
        self.cmds.append(cmd); self.argvs.append(argv)
        if self.on_cmd:
            self.on_cmd(self, cmd)
        if self.rc255 is not None:
            return R(255, b"", self.rc255)
        if "random/boot_id" in cmd:
            return R(0, ("%s\n%s\n" % (self.boot, self.start)).encode())
        if cmd.startswith("df -Pk"):
            return R(0, ("/dev/x 10000000 1000000 %d 10%% /workspace\n%s\n" % (self.free_kb, "MOUNTED" if self.vol_ok else "NOT_MOUNTED")).encode())
        if "LINK_OK" in cmd:
            return R(0, self.link.encode())
        if "tar -xf" in cmd:
            return R(0)
        if "pod_agent.py version" in cmd:
            return R(0, json.dumps({"sha256": self.agent_sha}).encode())
        if "pod_agent.py preflight" in cmd:
            return R(0, json.dumps(self.preflight).encode())
        if "sha256sum -c" in cmd:
            lines = []
            for ln in (kw.get("input") or b"").decode().splitlines():
                name = ln.split()[-1][:-5]
                st = self.models.get(name, "OK")
                if st is not None:
                    lines.append("%s.onnx: %s" % (name, st))
            ok = all(not x.endswith("FAILED") for x in lines) and len(lines) == len((kw.get("input") or b"").splitlines())
            return R(0 if ok else 1, ("\n".join(lines) + "\n").encode())
        return R(0)

    def count(self, text):
        return sum(1 for c in self.cmds if text in c)


def readiness(host, pol=None, man=MAN, req=REQ, digest=DIGEST, agent=AGENT, **kw):
    return GpuReadiness(pol or policy(provider_boot_id_verified=True), manifest=lambda: man, manifest_digest=lambda: digest, required=lambda: req, agent_files=lambda: {"pod_agent.py": agent},
                        run_factory=lambda cancel: host.run, **kw)


class TestCheck(unittest.TestCase):
    def test_a_healthy_pod_is_ready_with_evidence_built_from_what_was_checked(self):
        h = Host(); g = readiness(h)
        r = g.run_check(KEY, INFO)
        self.assertEqual((r.status, r.problems), ("ready", ()))
        self.assertEqual(r.model_digests, {n: v[0] for n, v in MAN.items()})
        self.assertEqual(h.count("sha256sum -c"), 3)                                       # EVERY manifest model, one call each, not only the required ones
        ev = r.evidence
        self.assertEqual((ev["manifest_sha256"], ev["agent_sha256"], ev["host_key_fingerprint"], ev["models_checked"]), (DIGEST, sha256_hex(AGENT), FP, 3))
        self.assertEqual(g.verify(r, KEY), [])
        for argv in h.argvs:
            self.assertIn("StrictHostKeyChecking=yes", argv)
            self.assertNotIn("StrictHostKeyChecking=accept-new", argv)
            self.assertIn("ControlPath=none", argv)

    def test_no_pin_means_not_ready_and_no_ssh(self):
        h = Host()
        g = readiness(h, pol=dataclasses.replace(policy(provider_boot_id_verified=True), ssh_host_key_type=None, ssh_host_key_public=None, ssh_host_key_fingerprint=None))
        r = g.run_check(KEY, INFO)
        self.assertEqual(r.status, "persistent")
        self.assertIn("not pinned", r.problems[0])
        self.assertEqual(h.cmds, [])

    def test_an_unverified_or_missing_provider_boot_identity_is_not_ready(self):
        h = Host()
        g = readiness(h, pol=policy())                                                       # require_provider_boot_id=True, provider_boot_id_verified=False
        self.assertTrue(any("UNVERIFIED" in p for p in g.start_problems()))
        self.assertEqual(g.run_check(KEY, INFO).status, "persistent")
        g2 = readiness(h)
        r = g2.run_check(dataclasses.replace(KEY, provider_boot=None), INFO)
        self.assertEqual((r.status, h.cmds), ("persistent", []))
        self.assertIn("boot identity", r.problems[0])

    def test_when_the_policy_does_not_require_it_the_in_pod_token_alone_is_used(self):
        h = Host(); g = readiness(h, pol=policy(require_provider_boot_id=False))
        r = g.run_check(dataclasses.replace(KEY, provider_boot=None), INFO)
        self.assertEqual(r.status, "ready")
        self.assertEqual(g.verify(r, dataclasses.replace(KEY, provider_boot=None)), [])

    def test_no_address_yet_is_transient(self):
        r = readiness(Host()).run_check(dataclasses.replace(KEY, host=None, port=None), INFO)
        self.assertEqual((r.status, "no SSH address" in r.problems[0]), ("transient", True))

    def test_a_volume_not_mounted_is_transient_and_stops_the_later_steps(self):
        h = Host(vol_ok=False)
        r = readiness(h).run_check(KEY, INFO)
        self.assertEqual(r.status, "transient")
        self.assertEqual((h.count("random/boot_id"), h.count("df -Pk"), h.count("LINK_OK"), h.count("sha256sum")), (1, 1, 0, 0))

    def test_a_link_to_somewhere_else_is_persistent(self):
        r = readiness(Host(link="LINK_WRONG")).run_check(KEY, INFO)
        self.assertEqual(r.status, "persistent")

    def test_an_agent_that_does_not_match_its_hash_is_persistent_and_nothing_later_runs(self):
        h = Host(agent_sha="f" * 64)
        r = readiness(h).run_check(KEY, INFO)
        self.assertEqual(r.status, "persistent")
        self.assertIn("does not match", r.problems[0])
        self.assertEqual(h.count("preflight"), 0)

    def test_the_agent_preflight_problems_are_classified(self):
        self.assertEqual(readiness(Host(preflight={"ok": False, "problems": ["no GPU visible"]})).run_check(KEY, INFO).status, "transient")
        self.assertEqual(readiness(Host(preflight={"ok": False, "problems": ["a model differs from the manifest CRC"]})).run_check(KEY, INFO).status, "persistent")
        self.assertEqual(classify([]), "persistent")

    def test_a_wrong_or_missing_model_is_persistent_and_names_only_the_file(self):
        r = readiness(Host(models={"extra_model": "FAILED"})).run_check(KEY, INFO)             # a model NO template requires still counts: the whole manifest is verified
        self.assertEqual(r.status, "persistent")
        self.assertIn("extra_model", r.problems[0])
        r = readiness(Host(models={"gfpgan_1.4": None})).run_check(KEY, INFO)
        self.assertEqual(r.status, "persistent")
        self.assertIn("gfpgan_1.4", r.problems[0])
        for text in (" ".join(r.problems),):
            for s in (PUB, "/keys/id_test", "203.0.113.7", "22038"):
                self.assertNotIn(s, text)

    def test_an_empty_manifest_or_missing_required_model_or_a_wrong_policy_digest_is_never_ready(self):
        for kw, word in (({"man": {}}, "manifest"), ({"req": []}, "required"), ({"req": ["not_in_manifest"]}, "required model"), ({"digest": None}, "manifest")):
            h = Host(); r = readiness(h, **kw).run_check(KEY, INFO)
            self.assertEqual(r.status, "persistent", kw)
            self.assertIn(word, " ".join(r.problems))
            self.assertEqual(h.cmds, [])
        g = readiness(Host(), pol=policy(provider_boot_id_verified=True, model_manifest_sha256="e" * 64))
        self.assertEqual(g.run_check(KEY, INFO).status, "persistent")

    def test_a_missing_agent_file_is_not_ready(self):
        g = GpuReadiness(policy(provider_boot_id_verified=True), manifest=lambda: MAN, manifest_digest=lambda: DIGEST, required=lambda: REQ, agent_files=lambda: {}, run_factory=lambda c: Host().run)
        self.assertEqual(g.run_check(KEY, INFO).status, "persistent")

    def test_a_host_key_mismatch_is_fatal_with_no_detail_and_nothing_more_is_attempted(self):
        h = Host(rc255=b"Host key verification failed. " + SENTINEL.encode())
        r = readiness(h).run_check(KEY, INFO)
        self.assertEqual(r.status, "fatal")
        self.assertNotIn(SENTINEL, " ".join(r.problems))
        self.assertEqual(len(h.cmds), 1)

    def test_an_unreachable_pod_is_transient(self):
        r = readiness(Host(rc255=b"Connection refused")).run_check(KEY, INFO)
        self.assertEqual((r.status, r.problems), ("transient", ("the Pod could not be reached over SSH",)))

    def test_a_restart_during_the_check_is_transient_and_forgets_what_was_verified(self):
        def reboot(h, cmd):
            if "sha256sum -c" in cmd and h.count("sha256sum -c") == 3:
                h.start = "999999"                                                           # the Pod restarted after its last model check, before the final token read
        h = Host(on_cmd=reboot); cache = {}
        r = readiness(h).run_check(KEY, INFO, cache=cache)
        self.assertEqual(r.status, "transient")
        self.assertIn("restarted", r.problems[0])
        self.assertEqual(cache, {})

    def test_what_was_verified_is_reused_within_one_boot_and_discarded_for_another(self):
        h = Host(); g = readiness(h); cache = {}
        self.assertEqual(g.run_check(KEY, INFO, cache=cache).status, "ready")
        before = (h.count("df -Pk"), h.count("tar -xf"), h.count("sha256sum -c"), h.count("preflight"))
        self.assertEqual(g.run_check(KEY, INFO, cache=cache).status, "ready")
        self.assertEqual((h.count("df -Pk"), h.count("tar -xf"), h.count("sha256sum -c")), before[:3])      # nothing heavy repeated
        self.assertEqual(h.count("preflight"), before[3] + 1)                                               # the cheap agent check is repeated every time
        h.boot = "fedcba9876543210fedcba9876543210fedc"                                                     # a different boot: nothing counts
        self.assertEqual(g.run_check(KEY, INFO, cache=cache).status, "ready")
        self.assertEqual((h.count("df -Pk"), h.count("tar -xf"), h.count("sha256sum -c")), (before[0] * 2, before[1] * 2, before[2] * 2))

    def test_a_cancel_between_steps_raises_and_stops_the_remaining_steps(self):
        ev = threading.Event()
        h = Host(on_cmd=lambda host, cmd: ev.set() if "df -Pk" in cmd else None)
        with self.assertRaises(Cancelled):
            readiness(h).run_check(KEY, INFO, cancel=ev)
        self.assertEqual((h.count("LINK_OK"), h.count("sha256sum")), (0, 0))


class TestPinnedChannel(unittest.TestCase):
    S = PodSession(POD, "203.0.113.7", 22038, "/keys/id_test", 0.59, 0.6, 1.7e9, 1.0, 2.0, 1)

    def channel(self, fn):
        self.calls = []

        def run(argv, **kw):
            kh = next(a for a in argv if a.startswith("UserKnownHostsFile=")).split("=", 1)[1]
            self.calls.append((argv, open(kh, encoding="ascii").read()))
            return fn(argv, kw)
        return PinnedSshChannel(self.S, PUB, run=run)

    def test_the_agent_verbs_run_over_the_pinned_transport_with_the_same_remote_command(self):
        ch = self.channel(lambda a, kw: R(0, b'{"ok": true}\n'))
        self.assertEqual(ch.agent("preflight", ["--x", "y"]), {"ok": True})
        argv, kh = self.calls[0]
        self.assertIn("StrictHostKeyChecking=yes", argv)
        self.assertEqual(kh, "[203.0.113.7]:22038 ssh-ed25519 %s\n" % PUB)
        self.assertEqual(argv[-1], ssh_argv(self.S, ch._agent_cmd("preflight", ["--x", "y"]))[-1])          # the last argument IS the remote command in both builders

    def test_a_mismatch_is_fatal_and_fetch_is_unavailable(self):
        ch = self.channel(lambda a, kw: R(255, b"", b"Host key verification failed."))
        with self.assertRaises(HostKeyMismatch):
            ch.agent("version")
        with self.assertRaises(PodChannelError):
            ch.fetch("/x", "y", 5)

    def test_streaming_and_shell_use_are_refused(self):
        ch = self.channel(lambda a, kw: R(0))
        with self.assertRaises(PodChannelError):
            ch._intercept(["ssh", "x"], stdout=open(os.devnull, "wb"))
        with self.assertRaises(PodChannelError):
            ch._intercept(["ssh", "x"], shell=True)


class TestVerify(unittest.TestCase):
    def good(self):
        g = readiness(Host())
        return g, g.run_check(KEY, INFO)

    def test_a_genuine_result_passes(self):
        g, r = self.good()
        self.assertEqual(g.verify(r, KEY), [])

    def test_each_kind_of_tampering_or_drift_is_caught_independently(self):
        g, r = self.good()
        ev = lambda **kw: dataclasses.replace(r, evidence=dict(r.evidence, **kw))
        self.assertTrue(g.verify(ev(manifest_sha256="0" * 64), KEY))
        self.assertTrue(g.verify(ev(agent_sha256="0" * 64), KEY))
        self.assertTrue(g.verify(ev(host_key_fingerprint="SHA256:" + "A" * 43), KEY))
        self.assertTrue(g.verify(ev(models_checked=1), KEY))
        self.assertTrue(g.verify(ev(pod_boot="0" * 64), KEY))
        self.assertTrue(g.verify(dataclasses.replace(r, model_digests={"inswapper_128": "a" * 64}), KEY))
        self.assertTrue(g.verify(dataclasses.replace(r, model_digests=dict(r.model_digests, extra_model="0" * 64)), KEY))
        self.assertTrue(g.verify(dataclasses.replace(r, boot_token="x"), KEY))
        self.assertTrue(g.verify(r, dataclasses.replace(KEY, fencing=2)))                                  # a result for another lease generation
        self.assertTrue(g.verify(dataclasses.replace(r, status="transient"), KEY))
        self.assertTrue(g.verify(dataclasses.replace(r, evidence=None), KEY))

    def test_the_local_files_changing_after_the_check_is_caught(self):
        g, r = self.good()
        g.manifest_digest = lambda: "9" * 64
        self.assertTrue(any("manifest digest" in p for p in g.verify(r, KEY)))
        g, r = self.good()
        g.agent_files = lambda: {"pod_agent.py": AGENT + b"#"}
        self.assertTrue(any("agent hash" in p for p in g.verify(r, KEY)))
        g, r = self.good()
        g.manifest = lambda: dict(MAN, inswapper_128=("e" * 64, "1"))
        self.assertTrue(g.verify(r, KEY))

    def test_an_unverified_provider_boot_identity_is_never_accepted(self):
        g, r = self.good()
        g.policy = policy()                                                                                # attestation withdrawn
        self.assertTrue(any("boot identity" in p for p in g.verify(r, KEY)))

    def test_the_digest_helper_reads_both_files_and_tolerates_missing_ones(self):
        d = tempfile.mkdtemp(prefix="mf_"); self.addCleanup(lambda: [os.remove(os.path.join(d, f)) for f in os.listdir(d)] and os.rmdir(d))
        a, b = os.path.join(d, "a"), os.path.join(d, "b")
        open(a, "wb").write(b"x"); open(b, "wb").write(b"y")
        self.assertEqual(manifest_digest_of_files(a, b), sha256_hex(b"x\n--\ny"))
        self.assertIsNone(manifest_digest_of_files(a, os.path.join(d, "missing")))


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def wait_for(cond, secs=5.0):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


class TestRunner(unittest.TestCase):
    def setUp(self):
        self.clock = Clock(); self.release = threading.Event(); self.calls = []
        self.addCleanup(self.release.set)

    def runner(self, check, **kw):
        r = ReadinessRunner(check, clock=self.clock, fresh_s=30.0, retry_gap_s=5.0, stuck_after_s=10.0, **kw)
        self.addCleanup(lambda: (self.release.set(), r.shutdown(3)))
        return r

    def ready(self, key, at=None):
        t = self.clock() if at is None else at
        return Result("ready", (), {"e": 1}, {}, key, "tok", t, t)

    def test_poll_never_blocks_and_the_result_comes_back_for_the_same_key(self):
        def check(key, info, cancel, cache):
            self.calls.append(key); self.release.wait(5)
            return self.ready(key)
        r = self.runner(check)
        t0 = time.monotonic()
        self.assertEqual(r.poll(KEY, INFO).status, "pending")
        self.assertEqual(r.poll(KEY, INFO).status, "pending")
        self.assertLess(time.monotonic() - t0, 1.0)
        self.release.set()
        self.assertTrue(wait_for(lambda: r.poll(KEY, INFO).status == "ready"))
        self.assertEqual(len(self.calls), 1)                                                               # one thread, never two

    def test_a_result_for_another_key_is_never_returned_and_the_old_check_is_cancelled(self):
        other = dataclasses.replace(KEY, provider_boot="boot-2")

        def check(key, info, cancel, cache):
            self.calls.append(key)
            if key == KEY:
                cancel.wait(5)                                                                             # a cooperative check stops when cancelled
                return self.ready(key)
            return self.ready(key)
        r = self.runner(check)
        r.poll(KEY, INFO)
        self.assertTrue(wait_for(lambda: self.calls))
        res = r.poll(other, INFO)                                                                          # the Pod restarted: another provider boot id
        self.assertEqual(res.status, "pending")
        self.assertTrue(wait_for(lambda: r.poll(other, INFO).status == "ready"))
        self.assertEqual(r.poll(other, INFO).key, other)
        self.assertFalse(r.stuck)

    def test_an_exception_inside_a_check_is_a_transient_problem_and_leaks_nothing(self):
        def check(key, info, cancel, cache):
            raise RuntimeError("secret-detail-77")
        r = self.runner(check)
        r.poll(KEY, INFO)
        self.assertTrue(wait_for(lambda: r.poll(KEY, INFO).status == "transient"))
        self.assertNotIn("secret-detail-77", " ".join(r.poll(KEY, INFO).problems))

    def test_a_fatal_or_persistent_result_is_sticky_for_its_key(self):
        n = [0]

        def check(key, info, cancel, cache):
            n[0] += 1
            return Result("persistent", ("a model differs",), key=key, finished_at=self.clock())
        r = self.runner(check)
        r.poll(KEY, INFO)
        self.assertTrue(wait_for(lambda: r.poll(KEY, INFO).status == "persistent"))
        self.clock.t += 1000
        self.assertEqual(r.poll(KEY, INFO).status, "persistent")
        self.assertEqual(n[0], 1)

    def test_a_stale_ready_is_not_accepted_and_a_new_check_starts(self):
        n = [0]

        def check(key, info, cancel, cache):
            n[0] += 1
            return self.ready(key)
        r = self.runner(check)
        r.poll(KEY, INFO)
        self.assertTrue(wait_for(lambda: r.poll(KEY, INFO).status == "ready"))
        self.clock.t += 31                                                                                  # older than fresh_s
        self.assertEqual(r.poll(KEY, INFO).status, "pending")
        self.assertTrue(wait_for(lambda: n[0] == 2))

    def test_a_transient_result_is_retried_only_after_the_gap(self):
        n = [0]

        def check(key, info, cancel, cache):
            n[0] += 1
            return Result("transient", ("could not be reached",), key=key, finished_at=self.clock())
        r = self.runner(check)
        r.poll(KEY, INFO)
        self.assertTrue(wait_for(lambda: r.poll(KEY, INFO).status == "transient"))
        self.clock.t += 2
        self.assertEqual(r.poll(KEY, INFO).status, "transient")
        self.assertEqual(n[0], 1)
        self.clock.t += 4
        r.poll(KEY, INFO)
        self.assertTrue(wait_for(lambda: n[0] == 2))

    def test_a_thread_that_will_not_stop_is_reported_stuck_and_no_second_thread_is_started(self):
        def check(key, info, cancel, cache):
            self.calls.append(key); self.release.wait(20)                                                  # ignores the cancel event on purpose
            return self.ready(key)
        r = self.runner(check)
        r.poll(KEY, INFO)
        self.assertTrue(wait_for(lambda: self.calls))
        other = dataclasses.replace(KEY, session_id=2)
        self.assertEqual(r.poll(other, INFO).status, "pending")
        self.clock.t += 11
        self.assertEqual(r.poll(other, INFO).status, "pending")
        self.assertTrue(r.stuck)
        self.assertEqual(r.poll(KEY, INFO).status, "pending")
        self.assertEqual(len(self.calls), 1)                                                               # never a second thread
        self.assertFalse(r.shutdown(0.2))                                                                  # reported, never claimed as cancelled
        self.release.set()

    def test_shutdown_with_a_cooperative_check_returns_true(self):
        def check(key, info, cancel, cache):
            self.calls.append(1); cancel.wait(5)
            return self.ready(key)
        r = self.runner(check)
        r.poll(KEY, INFO)
        self.assertTrue(wait_for(lambda: self.calls))
        self.assertTrue(r.shutdown(3))
        self.assertFalse(r.stuck)


def py(code, *args):
    return [sys.executable, "-c", code] + list(args)


class FakeProc:
    """A process that cannot be killed (for the reap-failure path)."""
    pid, returncode, stdin = 0, None, None

    class _S:
        def read1(self, n):
            return b""

        def close(self):
            pass
    stdout, stderr = _S(), _S()

    def poll(self):
        return None

    def wait(self, timeout=None):
        raise subprocess.TimeoutExpired("x", timeout)

    def kill(self):
        pass


class TestCancellableRun(unittest.TestCase):
    def test_exit_code_and_both_streams_pass_through_and_big_output_never_blocks_the_child(self):
        code = "import sys\nsys.stdout.buffer.write(b'o'*300000)\nsys.stderr.buffer.write(b'e'*200000)\nsys.exit(7)"
        r = cancellable_run(py(code), timeout=30)
        self.assertEqual((r.returncode, len(r.stdout), len(r.stderr)), (7, 300000, 64 << 10))              # stdout whole, stderr capped; the rest was read and dropped

    def test_one_mebibyte_of_input_is_written_once_and_echoed(self):
        data = os.urandom(1 << 20)
        r = cancellable_run(py("import sys\nsys.stdout.buffer.write(sys.stdin.buffer.read())"), input=data, timeout=30)
        self.assertEqual((r.returncode, r.stdout), (0, data))

    def test_a_child_that_exits_without_reading_its_input_is_fine(self):
        t0 = time.monotonic()
        r = cancellable_run(py("pass"), input=b"x" * (4 << 20), timeout=30)
        self.assertEqual(r.returncode, 0)
        self.assertLess(time.monotonic() - t0, 10)

    def test_the_deadline_kills_and_reaps_quickly_and_keeps_partial_output(self):
        procs = []

        def spawn(argv, **kw):
            p = subprocess.Popen(argv, **kw); procs.append(p)
            return p
        t0 = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired) as cm:
            cancellable_run(py("import sys,time\nsys.stdout.write('partial'); sys.stdout.flush()\ntime.sleep(60)"), timeout=1.0, spawn=spawn)
        self.assertLess(time.monotonic() - t0, 8)
        self.assertIsNotNone(procs[0].poll())                                                              # reaped
        self.assertEqual(cm.exception.output, b"partial")

    def test_the_cancel_event_stops_and_reaps_within_a_couple_of_seconds(self):
        procs, ev = [], threading.Event()

        def spawn(argv, **kw):
            p = subprocess.Popen(argv, **kw); procs.append(p)
            return p
        threading.Timer(0.4, ev.set).start()
        t0 = time.monotonic()
        with self.assertRaises(Cancelled):
            cancellable_run(py("import time\ntime.sleep(60)"), cancel=ev, spawn=spawn)
        self.assertLess(time.monotonic() - t0, 5)
        self.assertIsNotNone(procs[0].poll())

    def test_twenty_cancels_leave_no_thread_behind(self):
        before = threading.active_count()
        for _ in range(20):
            ev = threading.Event(); ev.set()
            with self.assertRaises(Cancelled):
                cancellable_run(py("import time\ntime.sleep(60)"), cancel=ev, poll_s=0.05, input=b"x")
        self.assertTrue(wait_for(lambda: threading.active_count() <= before, 3))

    def test_shell_and_unsupported_options_are_refused(self):
        for kw in ({"shell": True}, {"capture_output": False}, {"stdout": None}):
            with self.assertRaises(ValueError):
                cancellable_run(py("pass"), **kw)

    def test_killing_the_parent_kills_the_grandchild_too(self):
        d = tempfile.mkdtemp(prefix="gc_"); self.addCleanup(lambda: [os.remove(os.path.join(d, f)) for f in os.listdir(d)] and os.rmdir(d))
        hb = os.path.join(d, "heartbeat")
        grand = "import sys,time\nwhile True:\n    open(sys.argv[1],'a').write('x')\n    time.sleep(0.05)"
        parent = "import subprocess,sys,time\nsubprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2]])\ntime.sleep(60)"
        ev = threading.Event()

        def watch():
            if wait_for(lambda: os.path.exists(hb) and os.path.getsize(hb) > 3, 20):
                ev.set()
        threading.Thread(target=watch, daemon=True).start()
        with self.assertRaises(Cancelled):
            cancellable_run(py(parent, grand, hb), cancel=ev, poll_s=0.05)
        grew = os.path.getsize(hb)
        self.assertGreater(grew, 3)                                                                        # the grandchild really was running
        time.sleep(0.8)
        self.assertEqual(os.path.getsize(hb), grew)                                                        # and it is dead: the heartbeat stopped

    @unittest.skipUnless(os.name == "posix", "SIGTERM semantics are POSIX-only")
    def test_a_child_that_ignores_sigterm_is_still_killed(self):
        procs, ev = [], threading.Event()

        def spawn(argv, **kw):
            p = subprocess.Popen(argv, **kw); procs.append(p)
            return p
        ev.set()
        with self.assertRaises(Cancelled):
            cancellable_run(py("import signal,time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(60)"), cancel=ev, spawn=spawn, poll_s=0.05)
        self.assertIsNotNone(procs[0].poll())

    def test_a_process_that_cannot_be_killed_raises_reaperror_and_is_kept_for_the_next_call(self):
        ev = threading.Event(); ev.set()
        proc = FakeProc()
        _ORPHANS.clear()
        try:
            with self.assertRaises(ReapError):
                cancellable_run(["x"], cancel=ev, spawn=lambda argv, **kw: proc, kill=lambda p: None, poll_s=0.01)
            self.assertIn(proc, _ORPHANS)
        finally:
            _ORPHANS.clear()

    def test_kill_tree_on_an_already_finished_process_never_raises(self):
        p = subprocess.Popen(py("pass"))
        p.wait()
        kill_tree(p)


class TestStaticSafety(unittest.TestCase):
    def test_the_readiness_module_never_uses_a_shell_or_a_weaker_host_key_mode(self):
        src = open(os.path.join(os.path.dirname(__file__), "..", "gpu_readiness.py"), encoding="utf-8").read()
        for bad in ("shell=True", "StrictHostKeyChecking=no", "os.system(", "ControlMaster=auto"):
            self.assertNotIn(bad, src)
        self.assertNotIn('"StrictHostKeyChecking=accept-new"', src)
        self.assertEqual(ssh_pin.fingerprint(PUB), FP)


if __name__ == "__main__":
    unittest.main()
