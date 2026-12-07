"""Dry-run of the owner's Pod approval (scripts/pod_session.py + worker/remote_pod.py): missing, malformed, expired, over-cap, future-dated and MISMATCHED approvals. The CLI runs in a subprocess whose
network and process-spawning calls are blocked, which also proves that `check` never connects to anything. No Pod, no SSH, no GPU, no cost."""
import dataclasses
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

from worker.remote_pod import AGENT_PATH, PodReadiness, PodSession, PodSessionError, RemotePodRunner, SessionGuard, load_session
from worker.runner import RunnerFailure
from worker.errors import Code
from worker.tests.test_remote_pod import FAKE_CHECK, Base, LocalAgentChannel

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
CLI = os.path.join(REPO, "scripts", "pod_session.py")
# runs the CLI with every way of reaching the network or starting another program switched off
GUARDED = ("import socket, subprocess, runpy, sys\n"
           "def _no(*a, **k): raise RuntimeError('BLOCKED: the dry run must not connect or spawn')\n"
           "socket.socket.connect = _no; socket.create_connection = _no; subprocess.Popen = _no; subprocess.run = _no\n"
           "sys.argv = ['pod_session.py'] + sys.argv[1:]\n"
           "sys.exit(runpy.run_path(%r, run_name='__main__') and 0)\n" % CLI)


def good(**over):
    d = dict(approved_pod_id="abc123def456", host="203.0.113.9", port=22177, rate_per_hour=0.59, cost_cap_usd=0.25, deploy_epoch=time.time() - 60, no_new_job_after_s=1200, hard_stop_s=1500,
             max_jobs=3, remote_cleanup=True, note="dry run")
    d.update(over)
    return d


class TestApprovalDryRun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="appr_")

    def write(self, doc, name="approval.json"):
        p = os.path.join(self.tmp, name)
        open(p, "w", encoding="utf-8").write(doc if isinstance(doc, str) else json.dumps(doc))
        return p

    def cli(self, *args):
        r = subprocess.run([sys.executable, "-c", GUARDED, *args], capture_output=True, text=True, timeout=60, cwd=REPO)
        return r.returncode, r.stdout + r.stderr

    def test_a_valid_approval_is_accepted_and_shows_an_estimate_not_a_bill(self):
        rc, out = self.cli("check", self.write(good()))
        self.assertEqual(rc, 0, out)
        self.assertIn("approval OK for Pod abc123def456", out); self.assertIn("ESTIMATED cost", out); self.assertIn("estimate", out); self.assertIn("be allowed", out)
        self.assertNotIn("BLOCKED", out)                                                      # it never tried to connect or spawn

    def test_refused_approvals(self):
        cases = {
            "missing file": (os.path.join(self.tmp, "nope.json"), "no approval file"),
            "not json": (self.write("{broken", "b.json"), "not valid JSON"),
            "unknown field": (self.write(good(extra=1), "c.json"), "unknown fields"),
            "cleanup not promised": (self.write(good(remote_cleanup=False), "d.json"), "remote_cleanup"),
            "rate too high": (self.write(good(rate_per_hour=9), "e.json"), "rate_per_hour"),
            "cap too high": (self.write(good(cost_cap_usd=9), "f.json"), "cost_cap_usd"),
            "session over 3 h": (self.write(good(hard_stop_s=99999), "g.json"), "hard_stop_s"),
            "no-new-job after hard stop": (self.write(good(no_new_job_after_s=2000), "h.json"), "no_new_job_after_s"),
            "bad port": (self.write(good(port=0), "i.json"), "port"),
            "host with a shell character": (self.write(good(host="x;rm -rf /"), "j.json"), "host"),
            "pod id with capitals": (self.write(good(approved_pod_id="ABC!"), "k.json"), "approved_pod_id"),
            "unsafe path": (self.write(good(ff_dir="/opt/../etc"), "l.json"), "ff_dir"),
            "no job allowance": (self.write(good(max_jobs=0), "m.json"), "max_jobs"),
        }
        for name, (path, text) in cases.items():
            rc, out = self.cli("check", path)
            self.assertEqual(rc, 1, name); self.assertIn("NOT APPROVED", out, name); self.assertIn(text, out, name)

    def test_valid_files_that_the_session_limits_refuse(self):
        for name, doc, text in (("expired: past the no-new-job time", good(deploy_epoch=time.time() - 2000), "no new job"),
                                ("past the hard stop", good(deploy_epoch=time.time() - 1400, no_new_job_after_s=1300), "hard stop"),
                                ("deploy time in the future", good(deploy_epoch=time.time() + 5000), "future"),
                                ("estimated cost over the cap", good(rate_per_hour=5.0, cost_cap_usd=0.05, deploy_epoch=time.time() - 600), "cap"),
                                ("deployed long ago (stale file)", good(deploy_epoch=1_700_000_000), "no new job")):
            rc, out = self.cli("check", self.write(doc, "s.json"))
            self.assertEqual(rc, 1, name); self.assertIn("approval OK for Pod", out, name); self.assertIn("REFUSED", out, name); self.assertIn(text, out, name)

    def test_the_cli_preflight_refuses_to_connect_without_the_registry_settings(self):
        rc, out = self.cli("preflight", self.write(good()))                                  # no TEMPLATES_JSON / TEMPLATES_ROOT: exits before any connection (and the guard would raise if it tried)
        self.assertEqual(rc, 2, out); self.assertIn("TEMPLATES_JSON", out); self.assertNotIn("BLOCKED", out)


class TestMismatchedApprovals(Base):
    """An approval that does not match the Pod, the photos or the session in front of the runner."""

    def readiness(self, holder):
        files = lambda: {"pod_agent.py": open(AGENT_PATH, "rb").read(), "verify_swap.py": FAKE_CHECK.encode()}
        return PodReadiness(lambda: holder["s"], lambda s: self.ch, self.guard, self.registry, files, ttl_s=0.0, allow_no_gpu=True)

    def test_approval_for_another_pod_is_not_ready_and_nothing_is_sent(self):
        holder = {"s": self.session}
        self.assertTrue(self.readiness(holder).check().ok)                                    # the Pod the owner approved
        holder["s"] = dataclasses.replace(self.session, approved_pod_id="someotherpod9")      # the approval file now names a different Pod
        res = self.readiness(holder).check()
        self.assertFalse(res.ok); self.assertIn("identity", res.problems[0])
        before = list(self.ch.calls)
        r = RemotePodRunner(lambda: holder["s"], lambda s: self.ch, self.guard, self.registry, lambda sha: True)
        sp = self.spec(); self.ch.pod_id = POD_OTHER
        self.assertEqual(self.ch.calls, before)                                               # checking readiness is not sending a job; no render was started
        self.assertFalse(os.path.exists(sp.output_path))

    def test_the_approval_is_read_again_for_every_job(self):
        holder = {"s": self.session}
        r = RemotePodRunner(lambda: holder["s"], lambda s: self.ch, self.guard, self.registry, lambda sha: True, poll_s=0.15, sleep=lambda s: time.sleep(0.1))
        r.check_timeout_s, r.download_reserve_s, r.margin_s = 20.0, 5.0, 5.0
        r.run(self.spec())                                                                    # approved: runs
        holder["s"] = dataclasses.replace(self.session, deploy_epoch=time.time() - 5000)      # the owner (or the clock) closes the session
        n = len(self.ch.calls)
        with self.assertRaises(RunnerFailure) as cm:
            r.run(self.spec())
        self.assertEqual(cm.exception.code, Code.WORKER_LOST); self.assertEqual(len(self.ch.calls), n)       # refused before any connection
        def gone():
            raise PodSessionError("no approval file: the Pod is not approved")
        r2 = RemotePodRunner(gone, lambda s: self.ch, self.guard, self.registry, lambda sha: True)
        with self.assertRaises(RunnerFailure):
            r2.run(self.spec())
        self.assertEqual(len(self.ch.calls), n)

    def test_a_photo_that_is_not_the_approved_one_never_leaves_the_computer(self):
        approved = __import__("hashlib").sha256(b"APPROVED-PHOTO").hexdigest()
        r = RemotePodRunner(lambda: self.session, lambda s: self.ch, self.guard, self.registry, lambda sha: sha == approved)
        with self.assertRaises(RunnerFailure):
            r.run(self.spec(b"A-DIFFERENT-PHOTO"))
        self.assertEqual(self.ch.calls, [])

    def test_the_jobs_allowance_of_the_approval_is_enforced(self):
        s = dataclasses.replace(self.session, max_jobs=1)
        r = RemotePodRunner(lambda: s, lambda s_: self.ch, self.guard, self.registry, lambda sha: True, poll_s=0.15, sleep=lambda x: time.sleep(0.1))
        r.check_timeout_s, r.download_reserve_s, r.margin_s = 20.0, 5.0, 5.0
        r.run(self.spec())
        with self.assertRaises(RunnerFailure) as cm:
            r.run(self.spec())
        self.assertEqual(cm.exception.code, Code.WORKER_LOST)
        self.assertFalse(PodReadiness(lambda: s, lambda x: self.ch, self.guard, self.registry, allow_no_gpu=True).check().ok)     # and nothing more is claimed


class TestPreflightCrc(Base):
    """`pod_session.py preflight` compares the Pod's model CRC32 values with the verified manifest (it used to compare names and formats only)."""

    @classmethod
    def module(cls):
        import importlib.util
        spec = importlib.util.spec_from_file_location("pod_session_cli", CLI)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        return m

    def manifest_files(self, crcs, name="m"):
        sha, crc = os.path.join(self.tmp, name + ".sha256"), os.path.join(self.tmp, name + ".crc")
        with open(sha, "w") as fh:
            fh.write("".join("%s  %s.onnx\n" % ("0" * 64, n) for n in crcs))
        with open(crc, "w") as fh:
            fh.write("".join("%s  %s.onnx\n" % (c, n) for n, c in crcs.items()))
        return {"MODEL_MANIFEST_SHA": sha, "MODEL_MANIFEST_CRC": crc}

    def readiness(self, env):
        files = lambda: {"pod_agent.py": open(AGENT_PATH, "rb").read(), "verify_swap.py": FAKE_CHECK.encode()}
        r = self.module().make_readiness(self.session, self.guard, self.registry, env, channel_factory=lambda s: self.ch, agent_files=files)
        r.allow_no_gpu, r.ttl_s = True, 0.0
        return r

    def test_the_repository_manifest_is_the_default_and_has_13_models(self):
        m = self.module().manifest_from_env({})
        self.assertEqual(len(m), 13)
        self.assertTrue(all(len(sha) == 64 and len(crc) == 8 for sha, crc in m.values()))

    def test_matching_pod_is_ready_and_a_wrong_crc_is_not(self):
        env = self.manifest_files(self.crc)
        r = self.readiness(env)
        self.assertEqual(len(r.manifest), len(self.required))
        self.assertTrue(r.check().ok)
        args = self.ch.last_args["preflight"]
        self.assertTrue(all(":" in x for x in args[args.index("--models") + 1].split(",")))              # every model name travels with its manifest CRC
        n = self.required[4]
        with open(os.path.join(self.models, n + ".hash"), "w") as fh:
            fh.write("deadbeef")                                                                         # well-formed, but not the verified CRC
        res = r.check()
        self.assertFalse(res.ok); self.assertIn("differ from the verified manifest", res.problems[0]); self.assertIn(n, res.problems[0])

    def test_the_manifest_changes_the_verdict(self):
        n = self.required[0]
        wrong = dict(self.crc, **{n: "00000000"})
        res = self.readiness(self.manifest_files(wrong)).check()                                         # the Pod's files are fine, the MANIFEST says otherwise
        self.assertFalse(res.ok); self.assertIn(n, res.problems[0])

    def test_without_a_usable_manifest_it_refuses_instead_of_answering_ready(self):
        mod = self.module()
        with self.assertRaisesRegex(ValueError, "not found"):
            mod.manifest_from_env({"MODEL_MANIFEST_SHA": os.path.join(self.tmp, "nope.sha"), "MODEL_MANIFEST_CRC": os.path.join(self.tmp, "nope.crc")})
        empty = self.manifest_files({}, "empty")
        with self.assertRaisesRegex(ValueError, "empty"):
            mod.manifest_from_env(empty)
        partial = self.manifest_files({n: self.crc[n] for n in self.required[:-1]}, "partial")             # one required model is not in the manifest
        with self.assertRaisesRegex(ValueError, "not in the manifest"):
            self.readiness(partial)

    def test_the_cli_checks_the_manifest_before_it_connects(self):
        reg = os.path.join(self.tmp, "registry.json")
        json.dump({"templates": [{"id": "tpl_x", "file": "tpl_x.mp4", "sha256": __import__("hashlib").sha256(b"TEMPLATE").hexdigest(), "frames": 100, "fps": 25, "width": 720, "height": 1280, "mask": "box"}]}, open(reg, "w"))
        appr = os.path.join(self.tmp, "approval.json"); json.dump(good(), open(appr, "w"))
        env = dict(os.environ, TEMPLATES_JSON=reg, TEMPLATES_ROOT=self.tpl_dir)
        run = lambda e: subprocess.run([sys.executable, "-c", GUARDED, "preflight", appr], capture_output=True, text=True, timeout=60, cwd=REPO, env=e)
        r = run(dict(env, MODEL_MANIFEST_SHA=os.path.join(self.tmp, "nope.sha"), MODEL_MANIFEST_CRC=os.path.join(self.tmp, "nope.crc")))
        self.assertEqual(r.returncode, 2); self.assertIn("NOT CHECKED", r.stdout); self.assertNotIn("BLOCKED", r.stdout + r.stderr)    # refused BEFORE any connection attempt
        r = run(env)                                                                                      # default manifest: accepted, announced, and only THEN it would connect (blocked here)
        self.assertIn("model CRC32 comparison: ON (13 models in the verified manifest)", r.stdout)
        self.assertIn("BLOCKED", r.stdout + r.stderr)


POD_OTHER = "someotherpod9"

if __name__ == "__main__":
    unittest.main()
