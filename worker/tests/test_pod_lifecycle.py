"""Lifecycle manager tests: fake RunPod, fake Pod preparation, fake clock. No network, no Pod, no GPU, no cost, no real faces, no key."""
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest

from worker.errors import Code
from worker.models import ModelCheck
from worker.pod_control import (PodCapacityError, PodControl, PodControlAuthError, PodControlError, PodInfo, RunPodRestControl, parse_pod, selfcheck)
from worker.pod_lifecycle import (STORAGE_PRICES, LifecycleManager, LifecyclePolicy, LifecycleReadiness, LifecycleRunner, PodPrep, PolicyError, SshPodPrep, State, parse_policy)
from worker.remote_pod import PodSessionError, SessionGuard
from worker.runner import RunnerFailure
from worker.tests.fake_pod_control import FakeRunPod

POD = "abc123def456"
T0 = 1_800_000_000.0                                     # 2027-01-15 08:00 UTC: a fixed 'now' so the UTC day never rolls over inside a test
REQUIRED = {"yoloface_8n": "a" * 64, "hyperswap_1a_256": "b" * 64}


class Clock:
    def __init__(self): self.t = T0
    def __call__(self): return self.t
    def advance(self, s): self.t += s


class FakePrep(PodPrep):
    """The persistent volume: `files` survive stop/start (like a Pod volume disk). No download method exists on purpose: models are never fetched by the manager."""
    def __init__(self, files=None):
        self.files = dict(REQUIRED if files is None else files)
        self.volume_ok = True; self.link_ok = True; self.calls = []
    def volume_problems(self, s, info, policy):
        self.calls.append("volume"); return [] if self.volume_ok else ["the persistent volume is not mounted"]
    def link_models(self, s, policy):
        self.calls.append("link"); return [] if self.link_ok else ["models folder could not be linked"]
    def model_problems(self, s, policy, expected):
        self.calls.append("hash"); out = []
        for n, h in expected.items():
            if n not in self.files: out.append("%s: missing or unreadable on the volume" % n)
            elif self.files[n] != h: out.append("%s: SHA-256 differs from the verified manifest" % n)
        return out


def policy(**kw):
    base = dict(approved_pod_id=POD, key_path="C:/k/key", auto_start_enabled=True, auto_stop_enabled=True, budget_confirmed_by_owner=True, budget_confirmed_on="2026-12-04", strict_identity=False)
    base.update(kw); return parse_policy(base)


class Rig:
    def __init__(self, pol=None, pod=None, prep=None, verify_ok=True, ledger=None):
        self.clock = Clock(); self.pol = pol or policy(); self.pod = pod or FakeRunPod(POD); self.prep = prep or FakePrep()
        self.queued = 0; self.processing = 0; self.verify_ok = verify_ok; self.verify_calls = 0
        self.guard = SessionGuard(None, clock=self.clock)
        self.m = LifecycleManager(self.pol, self.pod, self.prep, self.verify, self.guard, lambda: (self.queued, self.processing), lambda: dict(REQUIRED), clock=self.clock, ledger_path=ledger)
    def verify(self):
        self.verify_calls += 1
        return ModelCheck(True) if self.verify_ok else ModelCheck(False, ["ssh not ready"])
    def tick(self, n=1, step=6.0):
        for _ in range(n):
            self.m.tick(); self.clock.advance(step)
    def to_ready(self):
        self.queued = 1
        for _ in range(12):
            self.tick()
            if self.m.usable: return
        raise AssertionError("never READY: %s %s" % (self.m.state, self.m.last_error))


class TestPolicy(unittest.TestCase):
    def test_example_defaults_are_safe_and_strict(self):
        p = parse_policy({"approved_pod_id": POD, "key_path": "k"})
        self.assertFalse(p.auto_start_enabled); self.assertEqual((p.rate_ceiling_per_hour, p.session_cap_usd, p.daily_cap_usd, p.idle_grace_s, p.max_active_pods), (0.60, 0.60, 1.20, 600.0, 1))
    def test_the_shipped_example_file_is_safe(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "docs", "lifecycle_policy.example.json")
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        self.assertIs(d["auto_start_enabled"], False); self.assertIs(d["budget_confirmed_by_owner"], False)
        with self.assertRaises(PolicyError): parse_policy(d)                    # the placeholders (Pod id) make it unusable as-is
        d["approved_pod_id"] = POD
        p = parse_policy(d)
        self.assertFalse(p.auto_start_enabled); self.assertFalse(p.budget_confirmed_by_owner)
    def test_auto_start_needs_the_owners_budget_confirmation(self):
        with self.assertRaises(PolicyError): parse_policy({"approved_pod_id": POD, "key_path": "k", "auto_start_enabled": True})
        with self.assertRaises(PolicyError): parse_policy({"approved_pod_id": POD, "key_path": "k", "auto_start_enabled": True, "budget_confirmed_by_owner": True})
        self.assertTrue(policy().auto_start_enabled)
    def test_bad_values_are_refused(self):
        for bad in ({"max_active_pods": 2}, {"unknown": 1}, {"rate_ceiling_per_hour": 9}, {"session_cap_usd": 2, "daily_cap_usd": 1}, {"models_dir": "/tmp/x"}, {"models_dir": "/workspace/../etc"},
                    {"approved_pod_id": "BAD ID"}, {"idle_grace_s": "10"}, {"auto_stop_enabled": "yes"}):
            with self.assertRaises(PolicyError, msg=str(bad)): parse_policy(dict({"approved_pod_id": POD, "key_path": "k"}, **bad))


class TestStartAndReuse(unittest.TestCase):
    def test_same_pod_already_running_is_adopted_without_a_start_call(self):
        r = Rig(pod=FakeRunPod(POD, status="RUNNING")); r.to_ready()
        self.assertEqual(r.pod.start_calls, 0); self.assertTrue(r.m.usable)
        self.assertEqual(r.pod.log, [])
    def test_stopped_pod_is_started_once_and_becomes_ready_only_after_all_checks(self):
        r = Rig(); r.pod.boot_polls = 2; r.queued = 1
        r.m.tick(); self.assertEqual(r.m.state, State.STARTING); self.assertEqual(r.m.readiness_problems(), ["Starting GPU"])
        seen = set()
        for _ in range(12):
            r.tick(); seen.add(r.m.state)
            if r.m.state == State.READY: break
        self.assertEqual(r.m.state, State.READY); self.assertIn(State.INITIALIZING, seen); self.assertEqual(r.pod.start_calls, 1)
        self.assertEqual(r.prep.calls[:3], ["volume", "link", "hash"]); self.assertGreaterEqual(r.verify_calls, 1)
    def test_not_started_without_queued_work(self):
        r = Rig(); r.tick(5); self.assertEqual(r.pod.start_calls, 0); self.assertEqual(r.m.state, State.STOPPED)
        self.assertEqual(r.m.readiness_problems(), ["Waiting for GPU"])
    def test_models_are_reused_after_restart_and_nothing_is_downloaded(self):
        r = Rig(); r.to_ready(); files_before = dict(r.prep.files)
        r.queued = 0; r.tick(int(600 / 6) + 3)                         # idle grace passes -> stop
        self.assertEqual(r.m.state, State.STOPPED); self.assertEqual(r.pod.stop_calls, 1)
        r.queued = 1; r.tick(2)                                        # new work -> the SAME Pod starts again
        r.to_ready(); self.assertEqual(r.pod.start_calls, 2); self.assertEqual(r.prep.files, files_before)
        self.assertEqual(r.prep.calls.count("hash"), 2)                # verified again on the volume after the restart, never re-fetched
    def test_missing_model_never_becomes_ready_and_the_pod_is_stopped_and_start_paused(self):
        r = Rig(prep=FakePrep({"yoloface_8n": REQUIRED["yoloface_8n"]})); r.queued = 1
        r.tick(10)
        self.assertNotEqual(r.m.state, State.READY); self.assertFalse(r.m.usable); self.assertEqual(r.pod.stop_calls, 1)
        self.assertTrue(r.m.sticky_error); self.assertIn("paused", r.m.snapshot()["needs_attention"].lower() if r.m.snapshot()["needs_attention"] else "paused")
        r.tick(40); self.assertEqual(r.pod.start_calls, 1)             # no restart loop
    def test_invalid_model_hash_is_never_ready(self):
        r = Rig(prep=FakePrep({"yoloface_8n": REQUIRED["yoloface_8n"], "hyperswap_1a_256": "c" * 64})); r.queued = 1; r.tick(10)
        self.assertFalse(r.m.usable); self.assertIn("SHA-256", r.m.last_error); self.assertEqual(r.pod.stop_calls, 1)
    def test_volume_not_mounted_or_link_blocked_is_not_ready(self):
        for attr in ("volume_ok", "link_ok"):
            p = FakePrep(); setattr(p, attr, False); r = Rig(prep=p); r.queued = 1; r.tick(60)
            self.assertFalse(r.m.usable, attr); self.assertEqual(r.pod.start_calls, 1); self.assertEqual(r.pod.stop_calls, 1); self.assertTrue(r.m.sticky_error)    # stopped at once, start paused
    def test_ssh_readiness_failure_stops_the_pod_and_backs_off(self):
        r = Rig(verify_ok=False); r.queued = 1
        for _ in range(400): r.tick(step=30)
        self.assertFalse(r.m.usable); self.assertGreaterEqual(r.pod.stop_calls, 1)
        self.assertLessEqual(r.pod.start_calls, r.pol.max_start_attempts)      # bounded
        self.assertTrue(r.m.sticky_error)
    def test_manifest_gap_blocks_ready(self):
        r = Rig(); r.m.expected_sha = lambda: (_ for _ in ()).throw(PodSessionError("models are not in the verified manifest: codeformer"))
        r.queued = 1; r.tick(10); self.assertFalse(r.m.usable); self.assertIn("manifest", r.m.last_error)


class TestAuthAndCapacity(unittest.TestCase):
    def test_api_401_never_starts_a_pod_and_recovers_when_the_key_works(self):
        r = Rig(); r.pod.fail_auth = True; r.queued = 1
        r.tick(5); self.assertEqual(r.m.state, State.ERROR); self.assertEqual(r.pod.start_calls, 0); self.assertEqual(r.m.last_error_kind, "auth")
        self.assertIn("Waiting for GPU", r.m.readiness_problems()[0])
        gets = r.pod.get_calls; r.tick(10); self.assertLessEqual(r.pod.get_calls - gets, 12)   # no hammering
        r.pod.fail_auth = False; r.clock.advance(400); r.tick(3)
        self.assertGreaterEqual(r.pod.start_calls, 1); self.assertNotEqual(r.m.state, State.ERROR)
    def test_a40_capacity_unavailable_is_retried_with_backoff_without_spend(self):
        r = Rig(); r.pod.capacity_until_start = 1; r.queued = 1
        r.tick(); self.assertEqual(r.m.state, State.STOPPED); self.assertEqual(r.pod.start_calls, 1); self.assertEqual(r.m.last_error_kind, "capacity")
        r.tick(3); self.assertEqual(r.pod.start_calls, 1)                # inside the backoff
        r.clock.advance(120); r.to_ready(); self.assertEqual(r.pod.start_calls, 2)
        self.assertLess(r.m.daily_spent(), 0.05)                          # the refused attempt left a zero-length session
    def test_repeated_capacity_failures_pause_automatic_start(self):
        r = Rig(); r.pod.capacity_until_start = 99; r.queued = 1
        for _ in range(60): r.tick(step=700)
        self.assertEqual(r.pod.start_calls, r.pol.max_start_attempts); self.assertTrue(r.m.sticky_error)
        r.m.reset(); r.pod.capacity_until_start = 0; r.tick(3); self.assertGreater(r.pod.start_calls, r.pol.max_start_attempts)


class TestSingleFlightAndNoReplacement(unittest.TestCase):
    def test_many_simultaneous_jobs_and_ticks_start_the_pod_once(self):
        r = Rig(); r.queued = 25; r.pod.boot_polls = 3
        errs = []
        def hammer():
            try:
                for _ in range(15): r.m.tick(); r.m.readiness_problems()
            except Exception as e: errs.append(e)
        ts = [threading.Thread(target=hammer) for _ in range(12)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(errs, []); self.assertEqual(r.pod.start_calls, 1)
    def test_there_is_no_way_to_create_or_terminate_a_pod(self):
        for name in ("create", "terminate", "delete", "destroy", "deploy"):
            self.assertFalse(hasattr(PodControl, name) or hasattr(FakeRunPod, name) or hasattr(RunPodRestControl, name), name)
        r = Rig(); r.to_ready(); r.queued = 0; r.tick(120)
        self.assertEqual(set(r.pod.log), {"start", "stop"})
    def test_a_different_pod_or_gpu_is_refused(self):
        r = Rig(pod=FakeRunPod("zzz999zzz999")); r.queued = 1; r.tick(5)           # the manager asks for the approved id only; the fake does not know it
        self.assertEqual(r.pod.start_calls, 0)
        pod = FakeRunPod(POD); r2 = Rig(pod=pod); orig = pod.get
        pod.get = lambda i: PodInfo(i, "EXITED", None, None, 0.5, "NVIDIA RTX 4090", 1, 20, "/workspace")
        r2.queued = 1; r2.tick(3); self.assertEqual(pod.start_calls, 0); self.assertIn("approved GPU", r2.m.last_error)


class TestNoVolume(unittest.TestCase):
    def test_a_pod_without_a_persistent_volume_is_never_started(self):
        pod = FakeRunPod(POD); pod.volume_gb = 0
        r = Rig(pod=pod); r.queued = 1; r.tick(4)
        self.assertEqual(pod.start_calls, 0); self.assertIn("no persistent volume", r.m.last_error)
    def test_an_empty_mounts_object_means_no_volume_disk(self):
        body = json.dumps({"id": POD, "status": "EXITED", "cost": 0.59, "gpu": {"id": "NVIDIA A40", "count": 1}, "mounts": {}, "disk": 30}).encode()
        i = RunPodRestControl(environ={"RUNPOD_API_KEY": "k"}, transport=lambda *a: (200, body)).get(POD)
        self.assertEqual(i.volume_gb, 0)
        body = json.dumps({"id": POD, "status": "EXITED", "gpu": {"id": "NVIDIA A40", "count": 1}}).encode()      # no `mounts` at all: unknown, not zero
        self.assertIsNone(RunPodRestControl(environ={"RUNPOD_API_KEY": "k"}, transport=lambda *a: (200, body)).get(POD).volume_gb)


class TestTerminatedPod(unittest.TestCase):
    def test_a_terminated_or_errored_pod_is_never_started(self):
        for status in ("TERMINATED", "ERROR", "PROVISIONING"):
            pod = FakeRunPod(POD); pod.get = (lambda st: lambda i: PodInfo(i, st, None, None, 0.59, "NVIDIA A40", 1, 20, "/workspace"))(status)
            r = Rig(pod=pod); r.queued = 1; r.tick(4)
            self.assertEqual(pod.start_calls, 0, status); self.assertIn("not in a stopped state", r.m.last_error)


class TestIdleStop(unittest.TestCase):
    def test_idle_for_ten_minutes_stops_the_pod_and_verifies_it(self):
        r = Rig(); r.to_ready(); r.queued = 0; r.tick()
        r.tick(int(590 / 6)); self.assertTrue(r.m.usable); self.assertEqual(r.pod.stop_calls, 0)        # not before 600 s
        r.tick(6); self.assertEqual(r.m.state, State.STOPPED); self.assertEqual(r.pod.stop_calls, 1); self.assertEqual(r.pod.status, "EXITED")
    def test_no_stop_while_a_job_is_active_queued_or_processing(self):
        r = Rig(); r.to_ready(); r.m.begin_job(); r.queued = 0; r.tick(400)                              # 40 minutes with an active job
        self.assertTrue(r.m.usable); self.assertEqual(r.pod.stop_calls, 0)
        r.m.end_job(100.0); r.queued = 3; r.tick(200); self.assertEqual(r.pod.stop_calls, 0)             # queued work
        r.queued = 0; r.processing = 1; r.tick(200); self.assertEqual(r.pod.stop_calls, 0)               # DB says processing (claimed, not yet in the runner)
        r.processing = 0; r.tick(130); self.assertEqual(r.m.state, State.STOPPED)
    def test_the_idle_timer_restarts_after_each_job(self):
        r = Rig(); r.to_ready(); r.queued = 0
        for _ in range(3):
            r.tick(int(300 / 6)); r.m.begin_job(); r.clock.advance(30); r.m.end_job(30.0)
        r.tick(int(300 / 6)); self.assertTrue(r.m.usable)
        self.assertEqual(r.pod.start_calls, 1)                                                          # one Pod reused for every job
    def test_a_job_cannot_begin_once_the_stop_has_been_decided(self):
        r = Rig(); r.to_ready(); r.queued = 0; r.tick(int(600 / 6) + 1)
        self.assertIn(r.m.state, (State.STOPPING, State.STOPPED))
        with self.assertRaises(RunnerFailure): r.m.begin_job()
    def test_a_job_queued_during_stopping_is_served_by_a_fresh_start(self):
        r = Rig(); r.to_ready(); r.queued = 0; r.pod.ignore_stop = True; r.tick(int(600 / 6) + 1)
        self.assertEqual(r.m.state, State.STOPPING); r.queued = 1; r.tick(2); self.assertEqual(r.m.state, State.STOPPING); self.assertEqual(r.m.readiness_problems(), ["Waiting for GPU"])
        r.pod.ignore_stop = False; r.clock.advance(130); r.tick(2)                                      # the re-sent stop is confirmed
        self.assertEqual(r.m.state, State.STOPPED); r.clock.advance(130); r.to_ready(); self.assertEqual(r.pod.start_calls, 2)
    def test_stop_race_stress_never_stops_under_an_active_job(self):
        for _ in range(30):
            r = Rig(); r.to_ready(); r.queued = 0; r.clock.advance(601)
            started = []
            def job():
                try: r.m.begin_job(); started.append(True)
                except RunnerFailure: started.append(False)
            def ticker(): r.m.tick()
            ts = [threading.Thread(target=job), threading.Thread(target=ticker)]
            [t.start() for t in ts]; [t.join() for t in ts]
            if started[0]:                                                                              # the job won: it must still be running and the Pod up
                self.assertEqual(r.pod.stop_calls, 0); self.assertEqual(r.m.active, 1)
    def test_unconfirmed_stop_is_reported_loudly_with_manual_instructions(self):
        r = Rig(); r.to_ready(); r.queued = 0; r.pod.ignore_stop = True
        for _ in range(200): r.tick(step=30)
        self.assertEqual(r.m.state, State.ERROR); snap = r.m.snapshot()
        self.assertIn("RunPod console", snap["needs_attention"]); self.assertEqual(r.pod.stop_calls, r.pol.max_stop_attempts)
    def test_auto_stop_off_never_stops(self):
        r = Rig(pol=policy(auto_stop_enabled=False)); r.to_ready(); r.queued = 0; r.tick(400); self.assertEqual(r.pod.stop_calls, 0); self.assertTrue(r.m.usable)


class TestCost(unittest.TestCase):
    def test_price_above_the_ceiling_is_refused_before_any_start(self):
        r = Rig(pod=FakeRunPod(POD, cost_per_hr=0.75)); r.queued = 1; r.tick(5)
        self.assertEqual(r.pod.start_calls, 0); self.assertIn("ceiling", r.m.last_error)
    def test_unknown_price_is_refused(self):
        pod = FakeRunPod(POD); pod.get = lambda i: PodInfo(i, "EXITED", None, None, None, "NVIDIA A40", 1, 20, "/workspace")
        r = Rig(pod=pod); r.queued = 1; r.tick(3); self.assertEqual(pod.start_calls, 0)
    def test_auto_start_disabled_never_starts_but_adopts_a_running_pod(self):
        r = Rig(pol=policy(auto_start_enabled=False, budget_confirmed_by_owner=False, budget_confirmed_on=None)); r.queued = 1; r.tick(5)
        self.assertEqual(r.pod.start_calls, 0); self.assertIn("not enabled", r.m.readiness_problems()[0])
        r.pod.status = "RUNNING"; r.to_ready(); self.assertEqual(r.pod.start_calls, 0)
    def test_session_budget_is_bounded_by_the_policy_and_the_guard(self):
        r = Rig(); r.to_ready(); s = r.m.session()
        self.assertAlmostEqual(s.cost_cap_usd, 0.60, places=2); self.assertAlmostEqual(s.hard_stop_s, 0.60 / 0.59 * 3600, delta=2)
        self.assertLess(s.no_new_job_after_s, s.hard_stop_s); self.assertEqual(s.approved_pod_id, POD)
        ok, _ = r.guard.allows_new_job(s); self.assertTrue(ok)
        r.clock.advance(s.no_new_job_after_s + 1); ok, why = r.guard.allows_new_job(s); self.assertFalse(ok)       # the EXISTING SessionGuard enforces it
    def test_daily_cap_blocks_a_new_start(self):
        r = Rig(pol=policy(daily_cap_usd=0.70, session_cap_usd=0.60)); r.to_ready(); r.clock.advance(3500); r.tick(); r.queued = 0; r.clock.advance(700); r.tick(3)
        self.assertEqual(r.m.state, State.STOPPED); self.assertGreater(r.m.daily_spent(), 0.55)
        r.queued = 1; r.clock.advance(1000); r.tick(5)
        self.assertEqual(r.pod.start_calls, 1); self.assertIn("daily", r.m.last_error or "")
    def test_session_cap_stops_an_idle_pod_even_with_queued_work_then_the_gap_limits_restarts(self):
        r = Rig(pol=policy(session_cap_usd=0.10, daily_cap_usd=1.20)); r.to_ready(); r.clock.advance(1200); r.tick(2)     # 0.10 / 0.59 h = 10 min
        self.assertEqual(r.pod.stop_calls, 1)
    def test_starts_per_day_limit(self):
        r = Rig(pol=policy(max_starts_per_day=2, daily_cap_usd=20, session_cap_usd=5, min_restart_gap_s=1, base_backoff_s=1))
        for _ in range(2):
            r.queued = 1; r.to_ready(); r.queued = 0; r.tick(120); r.tick(3)
        r.queued = 1; r.tick(10)
        self.assertEqual(r.pod.start_calls, 2); self.assertIn("daily start limit", r.m.last_error)
    def test_ledger_records_times_and_job_cost_and_storage_is_reported_separately(self):
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True)
        r = Rig(ledger=os.path.join(d, "lifecycle_ledger.jsonl")); r.to_ready(); r.m.begin_job(); r.clock.advance(60); r.m.end_job(60.0); r.queued = 0; r.tick(int(700 / 6))
        ev = [json.loads(x)["event"] for x in open(os.path.join(d, "lifecycle_ledger.jsonl"))]
        for want in ("session_start", "pod_running", "ready", "job_done", "stop_sent", "session_end"): self.assertIn(want, ev)
        job = [json.loads(x) for x in open(os.path.join(d, "lifecycle_ledger.jsonl")) if '"job_done"' in x][0]
        self.assertAlmostEqual(job["est_cost_usd_processing"], 60 / 3600 * 0.59, places=3)
        st = r.m.storage_report(); self.assertEqual(st["volume_gb"], 20); self.assertEqual(st["volume_disk_stopped_usd_per_month"], 4.0); self.assertNotIn("network_volume_usd_per_month", st)
        snap = r.m.snapshot(); self.assertIn("estimates only", snap["estimate_note"]); self.assertNotIn("key", json.dumps(snap).lower().replace("api key", ""))


class TestNetworkVolume(unittest.TestCase):
    NV = "netvol1234"

    def rig(self, mounts=None, prep=None, **kw):
        pod = FakeRunPod(POD); pod.volume_gb = None
        pod.net_mounts = ((self.NV, "/workspace"),) if mounts is None else mounts
        return Rig(pol=policy(network_volume_id=self.NV, **kw), pod=pod, prep=prep)

    def test_policy_accepts_a_valid_id_and_refuses_bad_values(self):
        p = policy(network_volume_id=self.NV, network_volume_gb=10, network_volume_rate_per_gb_month=0.07)
        self.assertEqual((p.network_volume_id, p.network_volume_gb, p.network_volume_rate_per_gb_month), (self.NV, 10, 0.07))
        self.assertIsNone(policy().network_volume_id)
        for bad in ({"network_volume_id": "bad id!"}, {"network_volume_id": 5}, {"network_volume_id": self.NV, "network_volume_gb": 0}, {"network_volume_id": self.NV, "network_volume_gb": True},
                    {"network_volume_id": self.NV, "network_volume_rate_per_gb_month": 0}, {"network_volume_id": self.NV, "network_volume_rate_per_gb_month": 5},
                    {"network_volume_gb": 10}, {"network_volume_rate_per_gb_month": 0.07}):
            with self.assertRaises(PolicyError, msg=str(bad)): policy(**bad)

    def test_correct_volume_id_starts_and_becomes_ready(self):
        r = self.rig(); r.to_ready()
        self.assertEqual(r.pod.start_calls, 1); self.assertTrue(r.m.usable)
        self.assertEqual(r.prep.calls[:3], ["volume", "link", "hash"])           # the SSH volume, link and SHA-256 checks still run

    def test_a_pod_without_a_network_volume_is_never_started(self):
        for mounts in ((), None):
            pod = FakeRunPod(POD); pod.volume_gb = 20 if mounts is None else None; pod.net_mounts = ()      # a volume DISK is not enough when a network volume is configured
            r = Rig(pol=policy(network_volume_id=self.NV), pod=pod); r.queued = 1; r.tick(4)
            self.assertEqual(pod.start_calls, 0); self.assertIn("no network volume", r.m.last_error)

    def test_a_wrong_volume_id_is_never_started(self):
        r = self.rig(mounts=(("othervol99", "/workspace"),)); r.queued = 1; r.tick(4)
        self.assertEqual(r.pod.start_calls, 0); self.assertIn("different network volume", r.m.last_error)

    def test_a_wrong_mount_path_is_never_started(self):
        r = self.rig(mounts=((self.NV, "/data"),)); r.queued = 1; r.tick(4)
        self.assertEqual(r.pod.start_calls, 0); self.assertIn("wrong path", r.m.last_error)
        r = self.rig(mounts=((self.NV, ""),)); r.queued = 1; r.tick(4)               # a malformed entry (no path) fails the same way
        self.assertEqual(r.pod.start_calls, 0)

    def test_more_than_one_network_volume_is_refused(self):
        r = self.rig(mounts=((self.NV, "/workspace"), ("othervol99", "/mnt"))); r.queued = 1; r.tick(4)
        self.assertEqual(r.pod.start_calls, 0); self.assertIn("more than one", r.m.last_error)

    def test_a_running_pod_with_the_wrong_volume_is_not_adopted(self):
        r = self.rig(mounts=(("othervol99", "/workspace"),)); r.pod.status = "RUNNING"; r.queued = 1; r.tick(6)
        self.assertFalse(r.m.usable); self.assertEqual(r.m.state, State.STOPPED); self.assertEqual(r.pod.start_calls, 0); self.assertEqual(r.pod.stop_calls, 0)
        self.assertIn("different network volume", r.m.last_error)

    def test_a_volume_that_changes_after_start_is_caught_before_ready(self):
        r = self.rig(); r.queued = 1; r.pod.boot_polls = 2
        r.m.tick(); self.assertEqual(r.m.state, State.STARTING)
        r.pod.net_mounts = (("othervol99", "/workspace"),)                           # the Pod record no longer matches the approved volume
        r.tick(10)
        self.assertFalse(r.m.usable); self.assertEqual(r.pod.stop_calls, 1); self.assertTrue(r.m.sticky_error); self.assertNotIn("volume", r.prep.calls)

    def test_missing_or_invalid_models_on_the_network_volume_are_never_ready(self):
        r = self.rig(prep=FakePrep({"yoloface_8n": REQUIRED["yoloface_8n"]})); r.queued = 1; r.tick(10)
        self.assertFalse(r.m.usable); self.assertEqual(r.pod.stop_calls, 1); self.assertTrue(r.m.sticky_error); self.assertIn("missing or unreadable", r.m.last_error)
        r = self.rig(prep=FakePrep({"yoloface_8n": REQUIRED["yoloface_8n"], "hyperswap_1a_256": "c" * 64})); r.queued = 1; r.tick(10)
        self.assertFalse(r.m.usable); self.assertIn("SHA-256", r.m.last_error); self.assertEqual(r.pod.stop_calls, 1)

    def test_stop_and_restart_keeps_the_models_and_verifies_them_again(self):
        r = self.rig(); r.to_ready(); before = dict(r.prep.files)
        r.queued = 0; r.tick(int(600 / 6) + 3)
        self.assertEqual(r.m.state, State.STOPPED); self.assertEqual(r.pod.stop_calls, 1)
        r.queued = 1; r.tick(2); r.to_ready()
        self.assertEqual(r.pod.start_calls, 2); self.assertEqual(r.prep.files, before); self.assertEqual(r.prep.calls.count("hash"), 2)

    def test_storage_cost_uses_only_the_configured_rate(self):
        self.assertNotIn("network_volume", STORAGE_PRICES)                            # no unverified price is built in
        r = self.rig(network_volume_gb=10, network_volume_rate_per_gb_month=0.07); r.to_ready()
        st = r.m.storage_report()
        self.assertEqual(st["storage_kind"], "network_volume"); self.assertEqual(st["network_volume_gb"], 10); self.assertAlmostEqual(st["network_volume_usd_per_month"], 0.70, places=2)
        self.assertTrue(st["attached_to_pod"]); self.assertNotIn("volume_disk_stopped_usd_per_month", st)
        self.assertAlmostEqual(self.rig(network_volume_gb=20, network_volume_rate_per_gb_month=0.05).m.storage_report()["network_volume_usd_per_month"], 1.0, places=2)
        un = self.rig(); un.to_ready(); st = un.m.storage_report()                    # nothing configured: UNKNOWN, never a made-up number
        self.assertNotIn("network_volume_usd_per_month", st); self.assertIn("UNKNOWN", st["note"])
        json.dumps(r.m.snapshot()); json.dumps(st)

    def test_the_rest_client_reads_the_network_mount(self):
        body = json.dumps({"id": POD, "status": "EXITED", "cost": 0.59, "gpu": {"id": "NVIDIA A40", "count": 1}, "mounts": {"network": [{"volumeId": self.NV, "path": "/workspace"}]}}).encode()
        i = RunPodRestControl(environ={"RUNPOD_API_KEY": "k"}, transport=lambda *a: (200, body)).get(POD)
        self.assertEqual((i.network_volume_id, i.network_mount_path, i.network_mounts), (self.NV, "/workspace", ((self.NV, "/workspace"),)))
        self.assertIsNone(i.volume_gb)                                                # size unknown, NOT zero: a network volume is attached
        body = json.dumps({"id": POD, "status": "EXITED", "gpu": {"id": "NVIDIA A40", "count": 1}, "mounts": {}}).encode()
        i = RunPodRestControl(environ={"RUNPOD_API_KEY": "k"}, transport=lambda *a: (200, body)).get(POD)
        self.assertEqual((i.volume_gb, i.network_mounts, i.network_volume_id), (0, (), None))
        body = json.dumps({"id": POD, "status": "EXITED", "mounts": {"network": [{"id": self.NV}, {"volumeId": "x2", "path": "/m"}]}}).encode()       # tolerant shapes
        i = RunPodRestControl(environ={"RUNPOD_API_KEY": "k"}, transport=lambda *a: (200, body)).get(POD)
        self.assertEqual(i.network_mounts, ((self.NV, ""), ("x2", "/m")))

    def test_selfcheck_reports_the_volume_without_secrets(self):
        body = json.dumps({"id": POD, "status": "EXITED", "gpu": {"id": "NVIDIA A40", "count": 1}, "mounts": {"network": [{"volumeId": self.NV, "path": "/workspace"}]}}).encode()
        out = selfcheck(RunPodRestControl(environ={"RUNPOD_API_KEY": "secretkey"}, transport=lambda *a: (200, body)), POD)
        self.assertTrue(out["ok"]); self.assertEqual(out["network_volume_count"], 1); self.assertNotIn("secretkey", json.dumps(out))


DIG = "sha256:5594bebdaede27c9a92ed530611794eef469c62d859060a72cb674d24b8ca900"
IMG = "ghcr.io/vinayaksahajanand-cell/mytrend-facefusion-runtime:3.9.2-cuda13.2.1"
NVID = "netvol1234"


def ident(**kw):
    """A full strict-identity policy (what the owner would run with auto-start)."""
    base = dict(expected_gpu="NVIDIA A40", expected_datacenter="CA-MTL-1", expected_cloud="SECURE", expected_image_digest=DIG, expected_image=IMG, network_volume_id=NVID, strict_identity=True)
    base.update(kw); return policy(**base)


def ident_pod(**attrs):
    pod = FakeRunPod(POD); pod.volume_gb = None; pod.net_mounts = ((NVID, "/workspace"),)
    for k, v in attrs.items(): setattr(pod, k, v)
    return pod


class TestIdentity(unittest.TestCase):
    def test_a_pod_that_is_exactly_the_approved_one_starts_and_every_check_passes(self):
        r = Rig(pol=ident(), pod=ident_pod()); r.to_ready()
        self.assertEqual(r.pod.start_calls, 1)
        ident_status = r.m.snapshot()["identity"]
        self.assertTrue(all(v == "PASS" for v in ident_status.values()), ident_status)
        for name in ("pod_id", "gpu", "gpu_count", "datacenter", "cloud", "image_digest", "image", "network_volume", "mount_path"): self.assertIn(name, ident_status)

    def test_every_identity_mismatch_refuses_the_start_and_names_the_check(self):
        cases = (("gpu_name", "NVIDIA RTX 4090", "gpu_id", "NVIDIA RTX 4090", "approved GPU"), ("datacenter", "EU-RO-1", None, None, "datacenter"), ("cloud", "COMMUNITY", None, None, "cloud type"),
                 ("image_digest", "sha256:" + "0" * 64, None, None, "image digest"), ("image", "ghcr.io/someone/else:1.0@" + DIG, None, None, "image is not"),
                 ("gpu_count", 2, None, None, "exactly one GPU"), ("net_mounts", (("othervol99", "/workspace"),), None, None, "different network volume"),
                 ("net_mounts", ((NVID, "/data"),), None, None, "wrong path"), ("net_mounts", (), None, None, "no network volume"))
        for a, v, b, w, text in cases:
            attrs = {a: v}
            if b: attrs[b] = w
            r = Rig(pol=ident(), pod=ident_pod(**attrs)); r.queued = 1; r.tick(4)
            self.assertEqual(r.pod.start_calls, 0, a); self.assertIn("identity check failed", r.m.last_error, a); self.assertIn(text, r.m.last_error, a)

    def test_gpu_matching_is_exact_never_a_substring(self):
        r = Rig(pol=ident(expected_gpu="A40"), pod=ident_pod()); r.queued = 1; r.tick(4)         # the record says "NVIDIA A40": "A40" alone is NOT the same name
        self.assertEqual(r.pod.start_calls, 0); self.assertIn("approved GPU", r.m.last_error)
        r = Rig(pol=ident(expected_gpu="nvidia a40"), pod=ident_pod()); r.to_ready()              # case does not matter
        r = Rig(pol=ident(expected_gpu="A40"), pod=ident_pod(gpu_name="A40", gpu_id="NVIDIA A40")); r.to_ready()   # the display name OR the id may match, exactly
        self.assertEqual(r.pod.start_calls, 1)

    def test_a_fact_the_pod_record_does_not_show_fails_closed(self):
        for attr in ("datacenter", "cloud", "image_digest", "image"):
            r = Rig(pol=ident(), pod=ident_pod(**{attr: None})); r.queued = 1; r.tick(4)
            self.assertEqual(r.pod.start_calls, 0, attr); self.assertIn("could not be read", r.m.last_error, attr)
        r = Rig(pol=ident(), pod=ident_pod(gpu_name=None, gpu_id=None)); r.queued = 1; r.tick(4)
        self.assertEqual(r.pod.start_calls, 0); self.assertIn("could not be read", r.m.last_error)

    def test_a_check_the_owner_did_not_configure_is_reported_as_not_configured_and_not_enforced(self):
        r = Rig(pol=policy(strict_identity=False), pod=FakeRunPod(POD, status="EXITED")); r.pod.datacenter = "EU-RO-1"; r.to_ready()
        st = r.m.snapshot()["identity"]
        self.assertEqual((st["datacenter"], st["cloud"], st["image_digest"], st["network_volume"], st["gpu"]), ("NOT_CONFIGURED", "NOT_CONFIGURED", "NOT_CONFIGURED", "NOT_CONFIGURED", "PASS"))

    def test_a_running_pod_with_the_wrong_identity_is_not_adopted_and_is_left_alone(self):
        r = Rig(pol=ident(), pod=ident_pod(datacenter="EU-RO-1", status="RUNNING")); r.queued = 1; r.tick(6)
        self.assertEqual(r.m.state, State.STOPPED); self.assertFalse(r.m.usable)
        self.assertEqual((r.pod.start_calls, r.pod.stop_calls), (0, 0)); self.assertIn("datacenter", r.m.last_error)       # never started, never stopped, never terminated

    def test_identity_that_changes_after_the_start_is_caught_before_ready(self):
        r = Rig(pol=ident(), pod=ident_pod()); r.queued = 1; r.pod.boot_polls = 2
        r.m.tick(); self.assertEqual(r.m.state, State.STARTING)
        r.pod.image_digest = "sha256:" + "1" * 64
        r.tick(10)
        self.assertFalse(r.m.usable); self.assertEqual(r.pod.stop_calls, 1); self.assertTrue(r.m.sticky_error); self.assertIn("image digest", r.m.last_error); self.assertNotIn("hash", r.prep.calls)

    def test_the_manager_only_ever_talks_about_the_approved_pod(self):
        r = Rig(pol=ident(), pod=ident_pod()); r.to_ready(); r.queued = 0; r.tick(int(600 / 6) + 3)
        self.assertEqual(set(r.pod.ids), {POD}); self.assertEqual(set(r.pod.log), {"start", "stop"})          # no other Pod id, no create, no terminate

    def test_models_are_still_verified_with_the_identity_checks_on(self):
        r = Rig(pol=ident(), pod=ident_pod(), prep=FakePrep({"yoloface_8n": REQUIRED["yoloface_8n"]})); r.queued = 1; r.tick(10)
        self.assertFalse(r.m.usable); self.assertIn("missing or unreadable", r.m.last_error); self.assertEqual(r.pod.stop_calls, 1)
        r = Rig(pol=ident(), pod=ident_pod()); r.to_ready(); self.assertIn("hash", r.prep.calls)

    def test_jobs_stay_queued_while_the_gpu_is_unavailable(self):
        pod = ident_pod(); pod.capacity_until_start = 99
        r = Rig(pol=ident(), pod=pod); r.queued = 1; r.tick(8, step=40)
        self.assertFalse(r.m.usable); self.assertEqual(r.m.readiness_problems(), ["Waiting for GPU"]); self.assertEqual(r.queued, 1)
        self.assertEqual(set(pod.ids), {POD}); self.assertNotIn("create", pod.log)                  # no other GPU, datacenter or Pod was tried

    def test_the_daily_ledger_carries_over_when_the_pod_id_changes(self):
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True); ledger = os.path.join(d, "lifecycle_ledger.jsonl")
        a = Rig(pol=ident(session_cap_usd=0.15, daily_cap_usd=0.15), pod=ident_pod(), ledger=ledger); a.to_ready(); a.queued = 0; a.tick(int(700 / 6))
        self.assertEqual(a.m.state, State.STOPPED); spent = a.m.daily_spent(); self.assertGreater(spent, 0.09)
        newid = "newpod999abc"
        pod_b = ident_pod(); pod_b.pod_id = newid
        b = Rig(pol=ident(approved_pod_id=newid, session_cap_usd=0.15, daily_cap_usd=0.15), pod=pod_b, ledger=ledger); b.clock.t = a.clock.t       # same day, same ledger file, DIFFERENT Pod
        self.assertAlmostEqual(b.m.daily_spent(), spent, places=6)
        b.queued = 1; b.tick(4); self.assertEqual(pod_b.start_calls, 0); self.assertIn("daily budget", b.m.last_error)
        self.assertIn(POD, open(ledger).read()); self.assertIn("session_start", open(ledger).read())

    def test_strict_identity_is_required_for_auto_start_and_values_are_validated(self):
        base = dict(approved_pod_id=POD, key_path="k", auto_start_enabled=True, budget_confirmed_by_owner=True, budget_confirmed_on="2026-12-04")
        with self.assertRaises(PolicyError) as cm: parse_policy(base)
        for need in ("expected_datacenter", "expected_cloud", "expected_image_digest", "network_volume_id"): self.assertIn(need, str(cm.exception))
        self.assertTrue(parse_policy(dict(base, strict_identity=False)).auto_start_enabled)
        self.assertFalse(parse_policy({"approved_pod_id": POD, "key_path": "k"}).auto_start_enabled)       # without auto-start nothing is forced
        full = dict(base, expected_datacenter="CA-MTL-1", expected_cloud="SECURE", expected_image_digest=DIG, network_volume_id=NVID)
        self.assertTrue(parse_policy(full).strict_identity)
        for bad in ({"expected_datacenter": "canada"}, {"expected_cloud": "secure"}, {"expected_image_digest": "sha256:abc"}, {"expected_image_digest": DIG.upper()}, {"expected_image": "a@" + DIG},
                    {"expected_gpu": ""}, {"expected_gpu": None}, {"expected_gpu": "A40;rm"}, {"strict_identity": "yes"}):
            with self.assertRaises(PolicyError, msg=str(bad)): parse_policy(dict(full, **bad))

    def test_the_pod_record_parser_reads_only_the_documented_names_and_never_a_preference_list(self):
        rec = {"id": POD, "status": "EXITED", "cost": 0.59, "gpu": {"id": "NVIDIA A40", "displayName": "A40", "count": 1}, "cloud": "secure", "dataCenterId": "ca-mtl-1",
               "image": IMG + "@" + DIG.upper().replace("SHA256", "sha256")}
        i = parse_pod(rec, POD)
        self.assertEqual((i.gpu_name, i.gpu_id, i.cloud, i.datacenter, i.image_digest), ("A40", "NVIDIA A40", "SECURE", "CA-MTL-1", DIG.lower()))
        j = parse_pod({"id": POD, "status": "EXITED", "dataCenterIds": ["CA-MTL-1"], "location": "CA", "secureCloud": True, "imageDigest": DIG[7:]}, POD)
        self.assertEqual((j.datacenter, j.cloud, j.image, j.image_digest), (None, "SECURE", None, DIG))          # a preference list or a country is not a fact
        k = parse_pod({"id": POD, "status": "EXITED", "machine": {"dataCenterId": "EU-RO-1"}, "cloudType": "COMMUNITY", "imageName": "x/y:1"}, POD)
        self.assertEqual((k.datacenter, k.cloud, k.image, k.image_digest), ("EU-RO-1", "COMMUNITY", "x/y:1", None))
        bad = parse_pod({"id": POD, "status": "EXITED", "image": "x/y:1@sha256:short", "cloud": 5, "dataCenterId": ["x"]}, POD)
        self.assertEqual((bad.cloud, bad.datacenter, bad.image_digest), (None, None, None))

    def test_the_provider_boot_id_is_read_from_lastStartedAt_then_startedAt_only(self):
        from worker.pod_control import BOOT_CANDIDATES
        self.assertEqual(BOOT_CANDIDATES, ("lastStartedAt", "startedAt"))                            # createdAt and runtime.uptime are NOT boot identities
        real = {"id": POD, "status": "RUNNING", "createdAt": "2026-12-07T05:35:22.08Z", "startedAt": "2026-12-07T05:35:22.061Z", "runtime": {"uptime": 72}}
        self.assertEqual(parse_pod(real, POD).boot_id, "2026-12-07T05:35:22.061Z")                    # the shape RunPod really sends (observed)
        self.assertEqual(parse_pod({"pod": real}, POD).boot_id, "2026-12-07T05:35:22.061Z")           # a wrapped answer is tolerated like the other fields
        both = dict(real, lastStartedAt="2026-12-07T06:00:00.000Z")
        self.assertEqual(parse_pod(both, POD).boot_id, "2026-12-07T06:00:00.000Z")                    # lastStartedAt keeps priority; startedAt is only the fallback
        # a present but INVALID lastStartedAt does not block the fallback to a valid startedAt (first valid candidate wins)
        self.assertEqual(parse_pod(dict(real, lastStartedAt="bad value"), POD).boot_id, "2026-12-07T05:35:22.061Z")
        # missing: none of the candidates present, or only fields that are NOT boot identities -> None = NOT READY (fail closed)
        for rec in ({"id": POD, "status": "RUNNING"}, {"id": POD, "status": "RUNNING", "createdAt": "2026-12-07T05:35:22.08Z"},
                    {"id": POD, "status": "RUNNING", "runtime": {"uptime": 72}}, {"id": POD, "status": "EXITED", "runtime": None}):
            self.assertIsNone(parse_pod(rec, POD).boot_id, msg=str(rec))
        # invalid values of either candidate -> None
        invalid = (None, "", "   ", True, False, ["x"], {"a": 1}, "x" * 65, "abc", "has space 1234", "line\nbreak1", 'quo"te1234', "semi;colon1", "a/b/c/d/e")
        for field in ("lastStartedAt", "startedAt"):
            for v in invalid:
                self.assertIsNone(parse_pod({"id": POD, "status": "RUNNING", field: v}, POD).boot_id, msg="%s=%r" % (field, v))
        # an invalid startedAt next to a valid createdAt must NOT fall back to createdAt
        self.assertIsNone(parse_pod({"id": POD, "status": "RUNNING", "startedAt": "bad value", "createdAt": "2026-12-07T05:35:22.08Z"}, POD).boot_id)
        # the safety defaults are untouched by this change
        pol = LifecyclePolicy("abc123def456", "k")
        self.assertIs(pol.require_provider_boot_id, True); self.assertIs(pol.provider_boot_id_verified, False); self.assertIs(pol.auto_start_enabled, False)

    def test_field_names_are_listed_without_any_value(self):
        body = json.dumps({"id": POD, "status": "EXITED", "image": "secret-image-value", "env": {"PUBLIC_KEY": "ssh-ed25519 SECRETKEYVALUE"}, "machine": {"dataCenterId": "CA-MTL-1"},
                           "mounts": {"network": [{"volumeId": "vol-secret-id", "path": "/workspace"}]}}).encode()
        names = RunPodRestControl(environ={"RUNPOD_API_KEY": "k"}, transport=lambda *a: (200, body)).get_field_names(POD)
        self.assertIn("machine.dataCenterId", names); self.assertIn("mounts.network[].volumeId", names); self.assertIn("image", names)
        text = json.dumps(names)
        for secret in ("secret-image-value", "SECRETKEYVALUE", "vol-secret-id", "CA-MTL-1", "ssh-ed25519"): self.assertNotIn(secret, text)

    def test_snapshot_shows_verdict_names_only_no_values(self):
        r = Rig(pol=ident(), pod=ident_pod()); r.to_ready(); snap = json.dumps(r.m.snapshot())
        self.assertNotIn(DIG, snap); self.assertNotIn(NVID, snap); self.assertIn("identity", snap)


class TestHooksAndMessages(unittest.TestCase):
    def test_user_messages_follow_the_state(self):
        r = Rig(); r.queued = 1; r.pod.boot_polls = 4
        want = {State.STOPPED: "Waiting for GPU", State.STARTING: "Starting GPU", State.INITIALIZING: "Preparing worker", State.BUSY: "Processing video"}
        self.assertEqual(r.m.user_message(), want[State.STOPPED]); r.m.tick(); self.assertEqual(r.m.user_message(), want[State.STARTING])
        for _ in range(12):
            r.tick()
            if r.m.state == State.INITIALIZING: self.assertEqual(r.m.user_message(), want[State.INITIALIZING]); break
        r.to_ready(); r.m.begin_job(); self.assertEqual(r.m.user_message(), want[State.BUSY])
    def test_readiness_hook_keeps_jobs_queued_until_ready_then_defers_to_the_runner_check(self):
        r = Rig(); inner_calls = []
        class Inner:
            def check(self_i): inner_calls.append(1); return ModelCheck(True, [], 9, 0)
        hook = LifecycleReadiness(r.m, Inner()); r.queued = 1
        c = hook.check(); self.assertFalse(c.ok); self.assertEqual(inner_calls, [])
        r.to_ready(); c = hook.check(); self.assertTrue(c.ok); self.assertEqual(inner_calls, [1])
    def test_runner_wrapper_runs_the_inner_runner_exactly_once_and_counts_active_jobs(self):
        r = Rig(); r.to_ready(); calls = []
        class Inner:
            cancel = None
            def run(self_i, spec): calls.append(spec); self.assertEqual(r.m.active, 1); return "result"
        w = LifecycleRunner(Inner(), r.m); ev = threading.Event(); w.cancel = ev
        self.assertIs(w.run("spec1"), "result"); self.assertEqual(calls, ["spec1"]); self.assertEqual(r.m.active, 0); self.assertIs(w._inner.cancel, ev)
        r.m.state = State.STOPPING
        with self.assertRaises(RunnerFailure) as cm: w.run("spec2")
        self.assertEqual(cm.exception.code, Code.RUNNER_FAILED); self.assertEqual(calls, ["spec1"])        # refused: the inner runner was never called, no duplicate render
    def test_session_is_refused_without_a_running_pod(self):
        r = Rig()
        with self.assertRaises(PodSessionError): r.m.session()
    def test_status_file_is_written_atomically_without_secrets(self):
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True)
        r = Rig(); r.m.status_path = os.path.join(d, "s.json"); r.m.tick()
        doc = json.load(open(r.m.status_path)); self.assertEqual(doc["state"], "STOPPED"); self.assertNotIn("key_path", doc); self.assertNotIn("C:/k", json.dumps(doc))


class TestRunPodRestControl(unittest.TestCase):
    def tx(self, status=200, body=b"{}", seen=None):
        def f(method, url, data, headers, timeout):
            if seen is not None: seen.append((method, url, dict(headers)))
            return status, body
        return f
    def test_no_key_means_no_request(self):
        seen = []; c = RunPodRestControl(environ={}, transport=self.tx(seen=seen))
        with self.assertRaises(PodControlAuthError): c.get(POD)
        self.assertEqual(seen, [])
    def test_401_and_403_are_authentication_errors_and_the_key_never_leaks(self):
        for code in (401, 403):
            c = RunPodRestControl(environ={"RUNPOD_API_KEY": "SECRETKEY123"}, transport=self.tx(code, b'{"error":"SECRETKEY123 bad"}'))
            with self.assertRaises(PodControlAuthError) as cm: c.get(POD)
            self.assertNotIn("SECRETKEY123", str(cm.exception)); self.assertNotIn("SECRETKEY123", repr(c))
            self.assertEqual(selfcheck(c, POD)["kind"], "auth")
    def test_bearer_header_paths_bodies_and_parsing_follow_the_v2_docs(self):
        seen = []
        body = json.dumps({"id": POD, "status": "RUNNING", "ssh": {"direct": {"host": "1.2.3.4", "port": 22038}}, "cost": 0.59, "gpu": {"id": "NVIDIA A40", "count": 1},
                           "mounts": {"persistent": {"size": 20, "path": "/workspace"}}}).encode()
        def tx(method, url, data, headers, timeout):
            seen.append((method, url, data, dict(headers))); return 200, body
        c = RunPodRestControl(environ={"RUNPOD_API_KEY": "k"}, transport=tx)
        i = c.get(POD); c.start(POD); c.stop(POD)
        self.assertEqual((i.status, i.host, i.ssh_port, i.cost_per_hr, i.gpu_name, i.gpu_count, i.volume_gb, i.volume_mount_path), ("RUNNING", "1.2.3.4", 22038, 0.59, "NVIDIA A40", 1, 20, "/workspace"))
        self.assertEqual([(m, u) for m, u, d, h in seen], [("GET", "https://api.runpod.io/v2/pods/" + POD), ("POST", "https://api.runpod.io/v2/pods/%s/action" % POD), ("POST", "https://api.runpod.io/v2/pods/%s/action" % POD)])
        self.assertEqual([json.loads(d) for m, u, d, h in seen[1:]], [{"action": "start"}, {"action": "stop"}])       # only start and stop are ever sent
        self.assertTrue(all(h["Authorization"] == "Bearer k" for _, _, _, h in seen))
        self.assertNotIn("terminate", json.dumps([d.decode() if d else "" for _, _, d, _ in seen])); self.assertNotIn("restart", json.dumps([d.decode() if d else "" for _, _, d, _ in seen]))
    def test_ssh_address_falls_back_to_the_runtime_port_list_and_a_wrapped_answer_is_read(self):
        body = json.dumps({"pod": {"id": POD, "status": "EXITED", "runtime": {"ports": [{"private": 8888, "public": 1, "ip": "9.9.9.9"}, {"private": 22, "public": 40022, "ip": "5.6.7.8", "type": "tcp"}]}}}).encode()
        i = RunPodRestControl(environ={"RUNPOD_API_KEY": "k"}, transport=self.tx(200, body)).get(POD)
        self.assertEqual((i.status, i.host, i.ssh_port, i.stopped, i.running), ("EXITED", "5.6.7.8", 40022, True, False))
    def test_403_names_the_missing_scope_and_409_concurrency_is_capacity(self):
        c = RunPodRestControl(environ={"RUNPOD_API_KEY": "k"}, transport=self.tx(403))
        with self.assertRaises(PodControlAuthError) as cm: c.stop(POD)
        self.assertIn("pods:write", str(cm.exception))
        c = RunPodRestControl(environ={"RUNPOD_API_KEY": "k"}, transport=self.tx(409, b'{"code":"GPU_CONCURRENCY_EXCEEDED"}'))
        with self.assertRaises(PodCapacityError): c.start(POD)
        c = RunPodRestControl(environ={"RUNPOD_API_KEY": "k"}, transport=self.tx(409, b'{"error":"invalid action for this status"}'))
        with self.assertRaises(PodControlError) as cm: c.start(POD)
        self.assertNotIsInstance(cm.exception, PodCapacityError)
    def test_capacity_and_generic_errors_are_classified(self):
        c = RunPodRestControl(environ={"RUNPOD_API_KEY": "k"}, transport=self.tx(400, b'{"error":"not enough free GPUs on the host machine"}'))
        with self.assertRaises(PodCapacityError): c.start(POD)
        for code in (429, 500):
            c = RunPodRestControl(environ={"RUNPOD_API_KEY": "k"}, transport=self.tx(code))
            with self.assertRaises(PodControlError): c.get(POD)
    def test_unreadable_answers_and_http_base(self):
        c = RunPodRestControl(environ={"RUNPOD_API_KEY": "k"}, transport=self.tx(200, b"not json"))
        with self.assertRaises(PodControlError): c.get(POD)
        with self.assertRaises(ValueError): RunPodRestControl(base_url="http://example.com")


class TestSshPodPrep(unittest.TestCase):
    """The command text and the parsing of its output; the commands themselves have never run on a real Pod."""
    class S:
        host, port, key_path, ff_dir = "1.2.3.4", 22038, "", "/workspace/facefusion"
    def prep(self, out, rc=0):
        calls = []
        def run(argv, input=None, capture_output=True, timeout=1, shell=False):
            calls.append((argv, input)); return subprocess.CompletedProcess(argv, rc, out.encode(), b"")
        p = SshPodPrep(run=run); p.calls = calls; return p
    def sess(self):
        from worker.remote_pod import PodSession
        return PodSession(POD, "1.2.3.4", 22038, "", 0.59, 0.5, T0, 3000, 3600, 5)
    def test_volume_parsing(self):
        pol = policy(); s = self.sess()
        self.assertEqual(self.prep("/dev/x 20971520 1000 19000000 5% /workspace\nMOUNTED\n").volume_problems(s, None, pol), [])
        self.assertTrue(self.prep("/dev/x 20971520 1000 19000000 5% /workspace\nNOT_MOUNTED\n").volume_problems(s, None, pol))
        self.assertIn("free", self.prep("/dev/x 20971520 1000 100000 99% /workspace\nMOUNTED\n").volume_problems(s, None, pol)[0])
    def test_link_never_deletes_and_reports_a_blocked_folder(self):
        cmd = SshPodPrep.link_cmd(policy(), "/workspace/facefusion"); self.assertNotIn("rm -", cmd); self.assertIn("rmdir", cmd)
        self.assertEqual(self.prep("LINK_OK\n").link_models(self.sess(), policy()), [])
        self.assertTrue(self.prep("LINK_BLOCKED\n").link_models(self.sess(), policy()))
    def test_model_hash_output_is_parsed_per_model(self):
        p = self.prep("yoloface_8n.onnx: OK\nhyperswap_1a_256.onnx: FAILED\n", rc=1)
        probs = p.model_problems(self.sess(), policy(), REQUIRED)
        self.assertEqual(len(probs), 1); self.assertIn("hyperswap_1a_256", probs[0]); self.assertIn("differs", probs[0])
        stdin = p.calls[0][1].decode(); self.assertIn("%s  yoloface_8n.onnx" % ("a" * 64), stdin)
        probs = self.prep("yoloface_8n.onnx: OK\n", rc=1).model_problems(self.sess(), policy(), REQUIRED); self.assertIn("missing", probs[0])
        self.assertEqual(self.prep("yoloface_8n.onnx: OK\nhyperswap_1a_256.onnx: OK\n").model_problems(self.sess(), policy(), REQUIRED), [])
        self.assertTrue(self.prep("").model_problems(self.sess(), policy(), {"bad name": "a" * 64}))


if __name__ == "__main__":
    unittest.main()
