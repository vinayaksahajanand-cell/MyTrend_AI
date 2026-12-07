"""Contract test: every response the MOCK really sends must validate against the JSON schemas of openapi.yaml (so the spec and the mock cannot drift apart).
Needs PyYAML and jsonschema (pip install pyyaml jsonschema); skipped when they are missing. usage (this folder): py -3.12 -W ignore -m unittest test_contract"""
import json
import os
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request

os.environ["MOCK_SPEED"] = "50"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mock_server  # noqa: E402
from test_mock_server import multipart, png  # noqa: E402

try:
    import yaml
    from jsonschema import Draft202012Validator
    HAVE = True
except Exception:
    HAVE = False


def inline(node, comps):
    """Replace every {"$ref": "#/components/schemas/X"} with the schema itself (the specs here have no recursive schemas)."""
    if isinstance(node, dict):
        if "$ref" in node and len(node) == 1:
            return inline(comps[node["$ref"].rsplit("/", 1)[1]], comps)
        return {k: inline(v, comps) for k, v in node.items()}
    if isinstance(node, list):
        return [inline(v, comps) for v in node]
    return node


@unittest.skipUnless(HAVE, "pyyaml/jsonschema not installed")
class TestMockMatchesSpec(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = yaml.safe_load(open(os.path.join(HERE, "..", "openapi.yaml"), encoding="utf-8"))
        cls.comps = cls.spec["components"]["schemas"]
        cls.srv = mock_server.make_server("127.0.0.1", 0)
        cls.base = "http://127.0.0.1:%d" % cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.tok = "contract-" + str(time.time())

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close()

    def check(self, instance, name):
        errs = list(Draft202012Validator(inline(self.comps[name], self.comps)).iter_errors(instance))
        self.assertEqual(errs, [], "%s: %s" % (name, [e.message for e in errs][:3]))

    def call(self, method, path, body=None, headers=None, token=True):
        h = dict(headers or {})
        if token:
            h["Authorization"] = "Bearer " + self.tok
        try:
            with urllib.request.urlopen(urllib.request.Request(self.base + path, data=body, method=method, headers=h), timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def post(self, tid, files, fields=None, headers=None):
        f = {"template_id": tid, "age_confirmed": "true"}
        f.update(fields or {})
        body, ct = multipart(f, files)
        h = {"Content-Type": ct}; h.update(headers or {})
        return self.call("POST", "/v1/jobs", body, h)

    def test_every_documented_response_validates_against_its_schema(self):
        self.check(self.call("GET", "/v1/health", token=False)[1], "Health")
        s, j = self.call("GET", "/v1/templates"); self.assertEqual(s, 200); self.check(j, "TemplateList")
        s, j = self.call("GET", "/v1/templates/mock_duo_1"); self.check(j, "Template")
        s, j = self.post("mock_solo_1", {"photo": ("a.png", png(seed=1), "image/png")})
        self.assertEqual(s, 202); self.check(j, "JobCreated"); jid = j["job"]["job_id"]
        s, j = self.post("mock_solo_1", {"photo": ("a.png", png(seed=1), "image/png")})
        self.assertEqual(s, 200); self.check(j, "JobCreated"); self.assertFalse(j["created"])
        s, j = self.post("mock_duo_1", {"photo": ("a.png", png(seed=2), "image/png"), "photo_2": ("b.png", png(seed=3), "image/png")}, {"age_confirmed_2": "true"})
        self.assertEqual(s, 202); self.check(j, "JobCreated")
        seen = set()
        end = time.time() + 5
        while time.time() < end:                               # every state the poll can show must match the Job schema
            s, j = self.call("GET", "/v1/jobs/" + jid); self.check(j, "Job"); seen.add(j["state"])
            if j["state"] == "completed":
                break
            time.sleep(0.02)
        self.assertIn("completed", seen); self.assertTrue(seen <= {"queued", "processing", "completed"}, seen)
        s, j = self.call("GET", "/v1/jobs/%s/video" % jid); self.assertEqual(s, 200); self.check(j, "VideoLink")
        s, j = self.call("GET", "/v1/jobs?limit=1"); self.assertEqual(s, 200); self.check(j, "JobList")
        s, j = self.call("POST", "/v1/jobs/%s/report" % jid, b'{"reason":"test"}', {"Content-Type": "application/json"}); self.assertEqual(s, 202)
        self.assertEqual(j, {"status": "received"})

    def test_delete_responses_match_the_spec(self):
        ops = self.spec["paths"]["/v1/jobs/{job_id}"]["delete"], self.spec["paths"]["/v1/jobs/{job_id}/video"]["delete"]
        for op in ops:
            self.assertEqual(op["x-implementation-status"], "implemented")
            self.assertTrue({"204", "401", "404", "409", "429", "500", "503"} <= set(op["responses"]))
        s, j = self.post("mock_solo_1", {"photo": ("a.png", png(seed=61), "image/png")}); jid = j["job"]["job_id"]
        for _ in range(100):
            if self.call("GET", "/v1/jobs/" + jid)[1]["state"] == "completed":
                break
            time.sleep(0.02)
        req = lambda m, p, h=None: urllib.request.Request(self.base + p, method=m, headers=dict({"Authorization": "Bearer " + self.tok}, **(h or {})))
        def raw(r):
            try:
                with urllib.request.urlopen(r, timeout=10) as x:
                    return x.status, x.read()
            except urllib.error.HTTPError as e:
                return e.code, e.read()
        s, body = raw(req("DELETE", "/v1/jobs/%s/video" % jid, {"X-Mock-Delete-Failure": "storage"}))
        self.assertEqual(s, 503); self.check(json.loads(body), "Error")
        s, body = raw(req("DELETE", "/v1/jobs/%s/video" % jid)); self.assertEqual((s, body), (204, b""))
        s, j = self.call("GET", "/v1/jobs/%s/video" % jid); self.assertEqual(s, 410); self.check(j, "Error")
        s, body = raw(req("DELETE", "/v1/jobs/" + "b" * 24)); self.assertEqual(s, 404); self.check(json.loads(body), "Error")
        s, body = raw(urllib.request.Request(self.base + "/v1/jobs/" + jid, method="DELETE")); self.assertEqual(s, 401); self.check(json.loads(body), "Error")
        s, body = raw(req("DELETE", "/v1/jobs/" + jid)); self.assertEqual((s, body), (204, b""))
        self.assertEqual(self.call("GET", "/v1/jobs/" + jid)[0], 404)

    def test_failed_jobs_validate_and_carry_category_and_can_retry(self):
        for outcome in ("no_face", "service_error"):
            s, j = self.post("mock_solo_1", {"photo": ("a.png", png(seed=hash(outcome) % 90 + 10), "image/png")}, headers={"X-Mock-Outcome": outcome})
            self.assertEqual(s, 202, j)
            jid = j["job"]["job_id"]
            end = time.time() + 5
            while time.time() < end:
                s, j = self.call("GET", "/v1/jobs/" + jid)
                if j["state"] == "failed":
                    break
                time.sleep(0.02)
            self.check(j, "Job"); self.assertIn("category", j); self.assertTrue(j["can_retry"])

    def test_every_error_the_mock_sends_validates_and_its_code_is_documented(self):
        codes = self.comps["ErrorCode"]["description"]
        cases = [self.post("mock_solo_1", {"photo": ("a.png", png(seed=5), "image/png")}, {"age_confirmed": "no"}),
                 self.post("nope", {"photo": ("a.png", png(seed=5), "image/png")}),
                 self.post("mock_solo_1", {}),
                 self.post("mock_solo_1", {"photo": ("a.png", png(100, 100), "image/png")}),
                 self.post("mock_duo_1", {"photo": ("a.png", png(seed=9), "image/png"), "photo_2": ("b.png", png(seed=9), "image/png")}, {"age_confirmed_2": "true"}),
                 self.call("GET", "/v1/jobs/abcdefabcdefabcdefabcdef"), self.call("GET", "/v1/templates", token=False),
                 self.call("GET", "/v1/jobs?limit=x")]
        for s, j in cases:
            self.assertGreaterEqual(s, 400)
            self.check(j, "Error")
            self.assertIn(j["error"]["code"], codes, j)


if __name__ == "__main__":
    unittest.main()
