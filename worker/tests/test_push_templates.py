"""scripts/push_templates_to_admin.py against a stand-in HTTP server on 127.0.0.1 (no real server, no credentials, no network beyond loopback)."""
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(REPO, "scripts"))
import push_templates_to_admin as push  # noqa: E402

TOKEN = "owner-test-token"


class Stub(BaseHTTPRequestHandler):
    log = []; staged = {}
    def _send(self, code, body):
        raw = json.dumps(body).encode(); self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def _auth(self):
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            self._send(401, {"error": {"message": "refused"}}); return False
        return True
    def do_GET(self):
        if self._auth(): self._send(200, {"templates": [{"id": k, "published": v} for k, v in Stub.staged.items()]})
    def do_POST(self):
        if not self._auth(): return
        n = int(self.headers.get("Content-Length", 0)); body = self.rfile.read(n)
        Stub.log.append((self.path, body))
        if self.path == "/v1/admin/templates":
            tid = body.split(b'name="id"\r\n\r\n')[1].split(b"\r\n")[0].decode()
            Stub.staged[tid] = False; self._send(201, {"template": {"id": tid}})
        elif self.path.endswith("/publish"):
            Stub.staged[self.path.split("/")[-2]] = True; self._send(200, {"publish": {"uploaded": True, "registry_sha256": "ab" * 32}})
        else:
            self._send(404, {"error": {"message": "nf"}})
    def log_message(self, *a): pass


class PushTemplates(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="push_"); self.addCleanup(shutil.rmtree, self.d, True)
        entries, regs, cats = {}, [], {}
        def add(tid, status, faces=1, seconds=5, with_file=True, in_reg=True):
            sha = (tid.encode().hex() * 8)[:64]
            os.makedirs(os.path.join(self.d, "uploads", tid), exist_ok=True)
            if with_file: open(os.path.join(self.d, "uploads", tid, sha + ".mp4"), "wb").write(b"\x00\x00\x00\x18ftypmp42" + b"0" * 100)
            entries[tid] = {"upload": {"sha256": sha}, "validation": {"status": status}}
            if in_reg: regs.append({"id": tid, "faces": faces, "fps": 25, "frames": 25 * seconds}); cats[tid] = {"title": "T " + tid, "description": "Fun. (local demo)", **({"slot_labels": ["L", "R"]} if faces == 2 else {})}
        add("dn_ok", "pass"); add("rk_duo_ok", "pass", faces=2); add("bad_val", "fail"); add("long_one", "pass", seconds=11); add("no_file", "pass", with_file=False); add("not_reg", "pass", in_reg=False)
        os.makedirs(os.path.join(self.d, "local_api"), exist_ok=True)
        json.dump({"entries": entries}, open(os.path.join(self.d, "state.json"), "w")); json.dump({"templates": regs}, open(os.path.join(self.d, "local_api", "registry.json"), "w")); json.dump({"templates": cats}, open(os.path.join(self.d, "local_api", "catalog.json"), "w"))
        Stub.log = []; Stub.staged = {}
        self.srv = HTTPServer(("127.0.0.1", 0), Stub); threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.shutdown); self.base = "http://127.0.0.1:%d" % self.srv.server_port

    def test_plan_keeps_only_passing_complete_short_templates_and_maps_fields(self):
        ups, skipped = push.plan(self.d)
        self.assertEqual([u["id"] for u in ups], ["dn_ok", "rk_duo_ok"])
        self.assertEqual(sorted(skipped), ["bad_val", "long_one", "no_file", "not_reg"])
        by = {u["id"]: u for u in ups}
        self.assertEqual((by["dn_ok"]["category"], by["rk_duo_ok"]["category"]), ("dance", "romance_kissing"))
        self.assertEqual(by["dn_ok"]["description"], "Fun."); self.assertEqual(by["rk_duo_ok"]["slot_labels"], ["L", "R"])

    def test_dry_run_sends_nothing_and_needs_no_token(self):
        self.assertEqual(push.main(["--base-url", self.base, "--admin-dir", self.d]), 0)
        self.assertEqual(Stub.log, [])

    def test_apply_without_token_is_refused(self):
        os.environ.pop("ADMIN_OWNER_TOKEN", None)
        self.assertEqual(push.main(["--base-url", self.base, "--admin-dir", self.d, "--apply"]), 2); self.assertEqual(Stub.log, [])

    def test_apply_stages_then_publishes_and_is_idempotent_and_wrong_token_is_reported(self):
        out = []
        ups, _ = push.plan(self.d)
        self.assertEqual(push.run(self.base, "wrong", ups, True, False, out=out.append), 2); self.assertEqual(Stub.log, [])
        self.assertEqual(push.run(self.base, TOKEN, ups, True, False, out=out.append), 0)
        paths = [p for p, _ in Stub.log]
        self.assertEqual(paths, ["/v1/admin/templates", "/v1/admin/templates/dn_ok/publish", "/v1/admin/templates", "/v1/admin/templates/rk_duo_ok/publish"])
        up = Stub.log[2][1]
        for needle in (b'name="category"\r\n\r\nromance_kissing', b'name="faces"\r\n\r\n2', b'name="slot_label_1"\r\n\r\nL', b'name="id"\r\n\r\nrk_duo_ok', b'name="video"; filename="'):
            self.assertIn(needle, up)
        Stub.log.clear()
        self.assertEqual(push.run(self.base, TOKEN, ups, True, False, out=out.append), 0)      # second run: already staged and published: nothing is sent but the listing
        self.assertEqual(Stub.log, [])


if __name__ == "__main__":
    unittest.main()
