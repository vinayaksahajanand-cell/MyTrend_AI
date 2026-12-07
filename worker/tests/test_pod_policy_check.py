"""The read-only policy check (worker/pod_policy_check.py): per-check PASS/FAIL, no secrets, no network (a fake RunPod is injected), exit codes."""
import io
import json
import os
import shutil
import tempfile
import unittest

from worker.pod_control import PodControl, PodControlAuthError, PodInfo, RunPodRestControl, field_names, main as control_main, selfcheck
from worker.pod_policy_check import main
from worker.tests.fake_pod_control import FakeRunPod

POD = "abc123def456"
DIG = "sha256:5594bebdaede27c9a92ed530611794eef469c62d859060a72cb674d24b8ca900"
IMG = "ghcr.io/vinayaksahajanand-cell/mytrend-facefusion-runtime:3.9.2-cuda13.2.1"
NV = "netvol1234"
SECRET_KEY = "rpa_SECRET_TEST_KEY_424242"


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.d, True)
        self.keyfile = os.path.join(self.d, "id_secret_ed25519"); open(self.keyfile, "w").write("not a real key")
        self.env = {"RUNPOD_API_KEY": SECRET_KEY}

    def policy(self, **kw):
        doc = dict(approved_pod_id=POD, key_path=self.keyfile, expected_datacenter="CA-MTL-1", expected_cloud="SECURE", expected_image_digest=DIG, expected_image=IMG, network_volume_id=NV)
        doc.update(kw)
        path = os.path.join(self.d, "policy.json"); json.dump(doc, open(path, "w")); return path

    def pod(self, **attrs):
        p = FakeRunPod(POD); p.volume_gb = None; p.net_mounts = ((NV, "/workspace"),)
        for k, v in attrs.items(): setattr(p, k, v)
        return p

    def run_cli(self, argv, control=None):
        out = io.StringIO(); rc = main(argv, control=control, environ=self.env, out=out); return rc, out.getvalue()


class TestPolicyCheck(Base):
    def test_matching_pod_passes_every_check(self):
        rc, text = self.run_cli([self.policy()], self.pod())
        self.assertEqual(rc, 0, text); self.assertIn("RESULT: PASS", text)
        for name in ("pod_id", "gpu", "gpu_count", "datacenter", "cloud", "image_digest", "image", "network_volume", "mount_path", "price"): self.assertIn("[PASS] " + name, text)
        self.assertIn("[INFO] auto_start: disabled", text)

    def test_each_mismatch_is_reported_as_a_failed_check_and_exit_1(self):
        for attr, val, check in (("datacenter", "EU-RO-1", "datacenter"), ("cloud", "COMMUNITY", "cloud"), ("image_digest", "sha256:" + "0" * 64, "image_digest"), ("gpu_name", "NVIDIA RTX 4090", "gpu"),
                                 ("net_mounts", (("othervol99", "/workspace"),), "network_volume"), ("net_mounts", ((NV, "/data"),), "mount_path"), ("cost_per_hr", 0.99, "price")):
            attrs = {attr: val}
            if attr == "gpu_name": attrs["gpu_id"] = "NVIDIA RTX 4090"
            rc, text = self.run_cli([self.policy()], self.pod(**attrs))
            self.assertEqual(rc, 1, attr); self.assertIn("RESULT: FAIL", text); self.assertIn("[FAIL] " + check, text, attr)

    def test_a_fact_the_pod_record_does_not_show_is_unreadable_and_blocks(self):
        rc, text = self.run_cli([self.policy()], self.pod(datacenter=None, image_digest=None))
        self.assertEqual(rc, 1); self.assertIn("[UNREADABLE] datacenter", text); self.assertIn("[UNREADABLE] image_digest", text)

    def test_unconfigured_checks_are_shown_and_do_not_block(self):
        rc, text = self.run_cli([self.policy(expected_datacenter=None, expected_cloud=None, expected_image_digest=None, expected_image=None, network_volume_id=None, strict_identity=False)], self.pod(datacenter="EU-RO-1"))
        self.assertEqual(rc, 0, text); self.assertIn("[NOT_CONFIGURED] datacenter", text); self.assertIn("[NOT_CONFIGURED] network_volume", text); self.assertIn("NOT enforced", text)

    def test_offline_mode_makes_no_pod_request_and_needs_no_key(self):
        self.env = {}; ctl = FakeRunPod(POD)
        rc, text = self.run_cli([self.policy(), "--offline"], ctl)
        self.assertEqual(rc, 0, text); self.assertEqual(ctl.get_calls, 0); self.assertIn("offline: the Pod itself was NOT checked", text); self.assertIn("[INFO] api_key", text)

    def test_online_mode_makes_exactly_one_read_only_request_and_never_starts_or_stops(self):
        ctl = self.pod(); self.run_cli([self.policy()], ctl)
        self.assertEqual((ctl.get_calls, ctl.start_calls, ctl.stop_calls), (1, 0, 0)); self.assertEqual(ctl.log, [])

    def test_no_secret_is_ever_printed(self):
        for argv in ([self.policy()], [self.policy(), "--json"], [self.policy(), "--offline"], [self.policy(), "--list-fields"]):
            rc, text = self.run_cli(argv, self.pod())
            for secret in (SECRET_KEY, self.keyfile, "id_secret_ed25519", "not a real key", NV, DIG): self.assertNotIn(secret, text, argv)

    def test_missing_key_or_ssh_file_fails_the_check(self):
        self.env = {}; rc, text = self.run_cli([self.policy()], self.pod())
        self.assertEqual(rc, 1); self.assertIn("[FAIL] api_key", text)
        self.env = {"RUNPOD_API_KEY": SECRET_KEY}; rc, text = self.run_cli([self.policy(key_path=os.path.join(self.d, "missing"))], self.pod())
        self.assertEqual(rc, 1); self.assertIn("[FAIL] ssh_key_file", text)

    def test_a_rejected_api_key_is_reported_not_raised(self):
        ctl = self.pod(); ctl.fail_auth = True
        rc, text = self.run_cli([self.policy()], ctl)
        self.assertEqual(rc, 1); self.assertIn("[FAIL] pod_read", text); self.assertIn("auth", text); self.assertNotIn(SECRET_KEY, text)

    def test_an_invalid_policy_exits_2_with_a_generic_reason(self):
        rc, text = self.run_cli([self.policy(expected_cloud="secure")], self.pod())
        self.assertEqual(rc, 2); self.assertIn("policy_file", text)
        rc, text = self.run_cli([os.path.join(self.d, "nope.json")], self.pod()); self.assertEqual(rc, 2)

    def test_json_output_lists_each_check(self):
        rc, text = self.run_cli([self.policy(), "--json"], self.pod())
        j = json.loads(text); self.assertTrue(j["ok"]); self.assertEqual(j["blocking"], [])
        self.assertEqual({c["check"] for c in j["checks"]} >= {"gpu", "datacenter", "cloud", "image_digest", "network_volume", "mount_path", "price"}, True)

    def test_list_fields_prints_names_only(self):
        rc, text = self.run_cli([self.policy(), "--list-fields"], self.pod())
        self.assertEqual(rc, 0); self.assertIn("dataCenterId", text); self.assertIn("mounts.network[]", text)

    def test_the_command_has_no_way_to_start_stop_create_or_terminate(self):
        import worker.pod_policy_check as m
        src = open(m.__file__, encoding="utf-8").read()
        for call in (".start(", ".stop(", "create", "terminate", "delete", "restart"):
            self.assertNotIn(call, src.split('"""', 2)[2], call)


SENT_ENV_NAME = "SUPERSECRET_ENV_VAR_NAME"
SENT_VAL = "sentinel-value-424242"
REAL_ID = "jeacfw57ndzbuk"


def secret_record():
    """A Pod record full of things that must never be printed: env var names and values, a public key, a registry auth id, port maps, labels, a volume id, odd key names."""
    return {"id": REAL_ID, "status": "EXITED", "cost": 0.59, "gpu": {"id": "NVIDIA A40", "count": 1}, "cloud": "SECURE", "dataCenterId": "CA-MTL-1", "image": IMG + "@" + DIG,
            "publicKey": SENT_VAL, "containerRegistryAuthId": SENT_VAL, "env": {SENT_ENV_NAME: SENT_VAL, "PUBLIC_KEY": "ssh-ed25519 " + SENT_VAL},
            "portMappings": {"22": 22038, "8888/http": 1}, "labels": {"owner-secret": SENT_VAL, "weird name!": 1}, "odd name!": SENT_VAL,
            "runtime": {"ports": [{"ip": "1.2.3.4", "privatePort": 22, "publicPort": 22038, "type": "tcp"}]}, "mounts": {"network": [{"volumeId": "vol-" + SENT_VAL, "path": "/workspace"}]}}


FORBIDDEN = (SENT_ENV_NAME, SENT_VAL, "PUBLIC_KEY", "publicKey", "containerRegistryAuthId", "owner-secret", "weird name", "odd name", "vol-", "22038", "8888", "ssh-ed25519", "1.2.3.4", "CA-MTL-1", DIG, "5594bebd")


class Recorder:
    """A fake transport: records every request, answers with a fixed body. Nothing here touches the network."""
    def __init__(self, body=None, status=200):
        self.calls = []; self.status = status; self.body = json.dumps(secret_record()).encode() if body is None else body

    def __call__(self, method, url, body, headers, timeout):
        self.calls.append((method, url, body)); return self.status, self.body


class TestClosureFixes(Base):
    # ---- fix 1: --offline --list-fields exits with an explanation
    def test_offline_with_list_fields_exits_gracefully_with_an_explanation_and_asks_nothing(self):
        ctl = self.pod()
        rc, text = self.run_cli([self.policy(), "--offline", "--list-fields"], ctl)
        self.assertEqual(rc, 2); self.assertIn("cannot be combined with --offline", text); self.assertIn("Nothing was requested", text)
        self.assertNotIn("Traceback", text); self.assertNotIn("AttributeError", text); self.assertEqual(ctl.get_calls, 0)
        rc, text = self.run_cli([self.policy(), "--offline", "--list-fields", "--json"], ctl)
        j = json.loads(text); self.assertEqual((rc, j["ok"], j["error"]), (2, False, "conflicting_options")); self.assertEqual(ctl.get_calls, 0)
        rc, text = self.run_cli([os.path.join(self.d, "does_not_exist.json"), "--offline", "--list-fields"], None)          # no control at all: still no crash
        self.assertEqual(rc, 2); self.assertNotIn("Traceback", text)

    # ---- fix 2: the example policy points to the file that really holds the digest
    def test_example_policy_points_to_the_checklist_for_the_image_digest(self):
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        note = json.load(open(os.path.join(root, "docs", "lifecycle_policy.example.json"), encoding="utf-8"))["note"]
        self.assertIn("docs/POD_DEPLOY_CHECKLIST.md", note); self.assertNotIn("PERSISTENT_GPU.md section 8", note)
        self.assertIn(DIG, open(os.path.join(root, "docs", "POD_DEPLOY_CHECKLIST.md"), encoding="utf-8").read())          # the reference is true

    # ---- fix 3: free-form maps and secret-looking names never appear in the field listing
    def test_free_form_maps_and_secret_looking_names_are_collapsed(self):
        rec = Recorder()
        names = RunPodRestControl(environ=self.env, transport=rec).get_field_names(REAL_ID)
        for want in ("id", "status", "cost", "gpu", "gpu.id", "gpu.count", "cloud", "dataCenterId", "image", "env", "env.{}", "portMappings", "portMappings.{}", "labels", "labels.{}",
                     "runtime.ports[]", "mounts.network[].volumeId", "<redacted-name>", "<other-name>"): self.assertIn(want, names)
        text = json.dumps(names)
        for bad in FORBIDDEN: self.assertNotIn(bad, text, bad)
        self.assertEqual([c[0] for c in rec.calls], ["GET"])

    def test_the_pure_listing_function_collapses_at_any_depth_and_never_reads_values(self):
        names = field_names({"machine": {"dataCenterId": "x", "apiToken": "T", "env": {"A_SECRET_NAME": 1}}, "list": [{"password": "p", "ok": 1}], "k e y": 1, "authId": 2, "ports": [1, 2]})
        self.assertEqual(names, ["<redacted-name>", "<other-name>", "list", "list[].ok", "list[].<redacted-name>", "machine", "machine.<redacted-name>", "machine.dataCenterId", "machine.env", "machine.env.{}", "ports", "ports[]"])
        text = json.dumps(names)
        for bad in ("apiToken", "A_SECRET_NAME", "password", "authId", "k e y"): self.assertNotIn(bad, text)
        for want in ("machine.dataCenterId", "machine.env.{}", "list[].ok", "ports[]"): self.assertIn(want, names)

    def test_policy_check_list_fields_uses_the_hardened_listing(self):
        for argv in ([self.policy(), "--list-fields"], [self.policy(), "--list-fields", "--json"]):
            rec = Recorder(); rc, text = self.run_cli(argv, RunPodRestControl(environ=self.env, transport=rec))
            self.assertEqual(rc, 0); self.assertIn("dataCenterId", text); self.assertIn("env.{}", text)
            for bad in FORBIDDEN + (SECRET_KEY,): self.assertNotIn(bad, text, bad)
            self.assertEqual(len(rec.calls), 1); self.assertEqual(rec.calls[0][0], "GET")

    # ---- fix 4: names-only inspection of any Pod, no policy file
    def control_cli(self, argv, transport=None, control=None):
        out = io.StringIO()
        rec = transport or Recorder()
        ctl = control or RunPodRestControl(environ={"RUNPOD_API_KEY": SECRET_KEY}, transport=rec)
        rc = control_main(argv, control=ctl, out=out); return rc, out.getvalue(), rec

    def test_fields_option_lists_safe_names_with_one_get_and_no_policy_file(self):
        rc, text, rec = self.control_cli(["--fields", REAL_ID])
        self.assertEqual(rc, 0); self.assertIn("dataCenterId", text); self.assertIn("env.{}", text); self.assertIn("mounts.network[].volumeId", text)
        for bad in FORBIDDEN + (SECRET_KEY,): self.assertNotIn(bad, text, bad)
        self.assertEqual(len(rec.calls), 1); method, url, body = rec.calls[0]
        self.assertEqual(method, "GET"); self.assertTrue(url.endswith("/pods/" + REAL_ID)); self.assertIsNone(body); self.assertNotIn("action", url)

    def test_default_mode_prints_generic_facts_but_never_the_volume_id_or_the_image_digest(self):
        rc, text, rec = self.control_cli([REAL_ID])
        j = json.loads(text)
        self.assertEqual(rc, 0); self.assertTrue(j["ok"]); self.assertTrue(j["network_volume_attached"]); self.assertTrue(j["image_digest_readable"]); self.assertEqual((j["datacenter"], j["cloud"]), ("CA-MTL-1", "SECURE"))
        self.assertNotIn("network_volume_id", j); self.assertNotIn("image_digest", j)
        for bad in (SENT_VAL, "vol-", DIG, "5594bebd", SECRET_KEY, "PUBLIC_KEY", "ssh-ed25519"): self.assertNotIn(bad, text, bad)
        self.assertEqual([c[0] for c in rec.calls], ["GET"])

    def test_selfcheck_function_no_longer_returns_the_volume_id_or_digest(self):
        info = PodInfo(REAL_ID, "EXITED", None, None, 0.59, "NVIDIA A40", 1, None, None, "vol-1234567", "/workspace", (("vol-1234567", "/workspace"),), "NVIDIA A40", "CA-MTL-1", "SECURE", IMG + "@" + DIG, DIG)
        class One(PodControl):
            def get(self, pod_id): return info
            def start(self, pod_id): raise AssertionError("never")
            def stop(self, pod_id): raise AssertionError("never")
        out = selfcheck(One(), REAL_ID); text = json.dumps(out)
        self.assertTrue(out["network_volume_attached"]); self.assertTrue(out["image_digest_readable"])
        for bad in ("vol-1234567", DIG, "5594bebd"): self.assertNotIn(bad, text)

    def test_bad_usage_exits_2_and_makes_no_request(self):
        for argv in ([], ["--fields"], ["BAD_ID"], ["../etc"], [REAL_ID, "extra"], ["--fields", "x y"], ["--fields", REAL_ID, "extra"], ["abc"]):
            rc, text, rec = self.control_cli(argv)
            self.assertEqual(rc, 2, argv); self.assertIn("usage:", text); self.assertEqual(rec.calls, [], argv)

    def test_a_rejected_key_or_missing_pod_is_reported_without_secrets(self):
        for status, kind in ((401, "auth"), (404, "not_found")):
            rc, text, rec = self.control_cli(["--fields", REAL_ID], transport=Recorder(b"{}", status))
            self.assertEqual(rc, 1); self.assertIn("FAIL pod_read", text); self.assertIn(kind, text); self.assertNotIn(SECRET_KEY, text)
            rc, text, rec = self.control_cli([REAL_ID], transport=Recorder(b"{}", status))
            self.assertEqual(rc, 1); self.assertFalse(json.loads(text)["ok"]); self.assertNotIn(SECRET_KEY, text)

    def test_a_control_without_a_field_lister_is_refused_politely(self):
        class Bare(PodControl):
            def get(self, pod_id): raise AssertionError("never")
            def start(self, pod_id): raise AssertionError("never")
            def stop(self, pod_id): raise AssertionError("never")
        rc, text, rec = self.control_cli(["--fields", REAL_ID], control=Bare())
        self.assertEqual(rc, 2); self.assertIn("cannot list field names", text)

    def test_the_inspection_option_cannot_start_stop_create_or_terminate(self):
        import worker.pod_control as m
        src = open(m.__file__, encoding="utf-8").read(); main_src = src[src.index("def main("):].split('"""')[2]               # the code only: the docstring says what it cannot do
        for call in (".start(", ".stop(", "terminate", "delete", "restart", "create"): self.assertNotIn(call, main_src, call)


if __name__ == "__main__":
    unittest.main()
