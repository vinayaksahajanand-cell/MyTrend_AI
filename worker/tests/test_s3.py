"""S3Storage tests: AWS Signature V4 against AWS's published test vector, and a LOOPBACK fake S3 server (127.0.0.1 only; no external network, no account, no bucket)."""
import datetime
import hashlib
import http.server
import os
import shutil
import tempfile
import threading
import unittest
import urllib.parse
import xml.sax.saxutils as xs

from worker.storage import StorageError, StorageNotFound
from worker.storage_s3 import EMPTY_SHA256, S3Storage, authorization, canonical_request
from worker.tests.helpers import Env, make_jpeg, wb

AK, SK, BUCKET = "AKIDTEST", "super-secret-key-9876", "mytrend-test"


class FakeS3(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, secret=SK):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.objects = {}; self.secret = secret; self.fail_next = 0; self.page = 1000; self.count = 0; self.denied = 0


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _reply(self, code, body=b"", ctype="application/octet-stream"):
        self.send_response(code); self.send_header("Content-Length", str(len(body))); self.send_header("Content-Type", ctype); self.end_headers()
        if self.command != "HEAD": self.wfile.write(body)

    def _auth(self, body):
        h = {k.lower(): v for k, v in self.headers.items()}; a = h.get("authorization", "")
        try:
            cred = a.split("Credential=")[1].split(",")[0]; signed = a.split("SignedHeaders=")[1].split(",")[0].split(";")
            ak, date, region, service, _ = cred.split("/")
        except IndexError:
            return False
        sp = urllib.parse.urlsplit(self.path); q = {k: v[0] for k, v in urllib.parse.parse_qs(sp.query, keep_blank_values=True).items()}
        if h.get("x-amz-content-sha256") != hashlib.sha256(body).hexdigest():
            return False
        want = authorization(self.command, urllib.parse.unquote(sp.path), q, {k: h[k] for k in signed}, h["x-amz-content-sha256"], ak, self.server.secret, region, service, h["x-amz-date"])
        return a == want and ak == AK

    def _handle(self):
        srv = self.server; srv.count += 1
        n = int(self.headers.get("Content-Length") or 0); body = self.rfile.read(n) if n else b""
        if srv.fail_next > 0:
            srv.fail_next -= 1; return self._reply(500, b"boom")
        if not self._auth(body):
            srv.denied += 1; return self._reply(403, b"<Error>SignatureDoesNotMatch</Error>")
        sp = urllib.parse.urlsplit(self.path); parts = urllib.parse.unquote(sp.path).split("/", 2); key = parts[2] if len(parts) > 2 else ""
        q = {k: v[0] for k, v in urllib.parse.parse_qs(sp.query).items()}
        if self.command == "PUT":
            srv.objects[key] = (body, datetime.datetime.now(datetime.timezone.utc)); return self._reply(200)
        if self.command == "DELETE":
            srv.objects.pop(key, None); return self._reply(204)
        if self.command in ("GET", "HEAD") and key:
            if key not in srv.objects: return self._reply(404, b"<Error>NoSuchKey</Error>")
            return self._reply(200, srv.objects[key][0])
        if self.command == "GET" and q.get("list-type") == "2":
            keys = sorted(k for k in srv.objects if k.startswith(q.get("prefix", ""))); start = int(q.get("continuation-token", "0")); chunk = keys[start:start + srv.page]
            more = start + srv.page < len(keys)
            xml = '<?xml version="1.0"?><ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><IsTruncated>%s</IsTruncated>' % ("true" if more else "false")
            if more: xml += "<NextContinuationToken>%d</NextContinuationToken>" % (start + srv.page)
            for k in chunk:
                xml += "<Contents><Key>%s</Key><LastModified>%s</LastModified><Size>%d</Size></Contents>" % (xs.escape(k), srv.objects[k][1].strftime("%Y-%m-%dT%H:%M:%S.000Z"), len(srv.objects[k][0]))
            return self._reply(200, (xml + "</ListBucketResult>").encode(), "application/xml")
        self._reply(400)

    do_GET = do_PUT = do_DELETE = do_HEAD = _handle


def key(n, kind="uploads", ext="jpg"):
    return "%s/%s.%s" % (kind, ("%024x" % n), ext)


class TestSigV4(unittest.TestCase):
    H = {"host": "example.amazonaws.com", "x-amz-date": "20150830T123600Z"}
    SECRET = "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY"

    def test_aws_get_vanilla_vector(self):
        creq, signed = canonical_request("GET", "/", {}, self.H, EMPTY_SHA256)
        self.assertEqual(hashlib.sha256(creq.encode()).hexdigest(), "bb579772317eb040ac9ed261061d46c1f17a8133879d6129b6e1c25292927e63")
        a = authorization("GET", "/", {}, self.H, EMPTY_SHA256, "AKIDEXAMPLE", self.SECRET, "us-east-1", "service", "20150830T123600Z")
        self.assertEqual(a, "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/service/aws4_request, SignedHeaders=host;x-amz-date, "
                            "Signature=5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31")

    def test_signature_depends_on_every_input(self):
        base = ("GET", "/", {}, self.H, EMPTY_SHA256, "AKIDEXAMPLE", self.SECRET, "us-east-1", "service", "20150830T123600Z")
        sig = lambda *a: authorization(*a).split("Signature=")[1]
        ref = sig(*base)
        for i, alt in ((0, "PUT"), (1, "/x"), (2, {"a": "1"}), (3, dict(self.H, **{"x-amz-date": "20150830T123601Z"})), (4, "0" * 64), (6, "other"), (7, "eu"), (8, "s3")):
            args = list(base); args[i] = alt; self.assertNotEqual(sig(*args), ref, i)

    def test_query_is_sorted_and_encoded(self):
        creq, _ = canonical_request("GET", "/b", {"prefix": "uploads/", "list-type": "2"}, self.H, EMPTY_SHA256)
        self.assertIn("list-type=2&prefix=uploads%2F", creq)


class S3Case(unittest.TestCase):
    def setUp(self):
        self.srv = FakeS3(); self.th = threading.Thread(target=self.srv.serve_forever, daemon=True); self.th.start()
        self.addCleanup(self.stop); self.d = tempfile.mkdtemp(prefix="wk_s3_"); self.addCleanup(shutil.rmtree, self.d, True)
        self.sleeps = []; self.s3 = self.mk()

    def stop(self):
        self.srv.shutdown(); self.srv.server_close(); self.th.join(5)

    def mk(self, secret=SK, ak=AK, port=None, attempts=3):
        return S3Storage("http://127.0.0.1:%d" % (port or self.srv.server_address[1]), BUCKET, ak, secret, attempts=attempts, sleep=self.sleeps.append)


class TestS3RoundTrip(S3Case):
    def test_put_get_exists_delete_list(self):
        k = key(1); self.s3.put_bytes(k, b"hello"); self.assertTrue(self.s3.exists(k)); dest = os.path.join(self.d, "got.bin"); self.s3.get_file(k, dest)
        with open(dest, "rb") as fh: self.assertEqual(fh.read(), b"hello")
        self.assertEqual([x[0] for x in self.s3.list_keys("uploads")], [k]); self.assertEqual(self.s3.list_keys("outputs"), [])
        self.assertTrue(self.s3.delete(k)); self.assertFalse(self.s3.exists(k)); self.assertFalse(self.s3.delete(k))

    def test_put_file_and_large_object(self):
        src = os.path.join(self.d, "big.mp4"); data = os.urandom(5 * 1024 * 1024); wb(src, data); k = key(2, "outputs", "mp4"); self.s3.put_file(k, src)
        dest = os.path.join(self.d, "big2.mp4"); self.s3.get_file(k, dest)
        with open(dest, "rb") as fh: self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), hashlib.sha256(data).hexdigest())

    def test_listing_paginates_filters_foreign_objects_and_reports_times(self):
        self.srv.page = 2
        for i in range(5): self.s3.put_bytes(key(i), b"x")
        self.srv.objects["uploads/not-a-job-key.txt"] = (b"x", datetime.datetime.now(datetime.timezone.utc)); self.srv.objects["other/" + "a" * 24 + ".jpg"] = (b"x", datetime.datetime.now(datetime.timezone.utc))
        got = self.s3.list_keys("uploads"); self.assertEqual([k for k, _ in got], [key(i) for i in range(5)]); self.assertTrue(all(t > 1.7e9 for _, t in got))

    def test_missing_object_and_idempotent_delete(self):
        with self.assertRaises(StorageNotFound): self.s3.get_file(key(9), os.path.join(self.d, "x"))
        self.assertFalse(self.s3.exists(key(9))); self.assertFalse(self.s3.delete(key(9)))

    def test_invalid_keys_never_reach_the_network(self):
        for bad in ("../x.jpg", "uploads/x.jpg", "uploads/" + "a" * 24 + ".exe", "uploads/" + "a" * 24 + ".jpg\n", None, ""):
            for fn in (lambda k: self.s3.put_bytes(k, b"x"), lambda k: self.s3.get_file(k, os.path.join(self.d, "z")), self.s3.exists, self.s3.delete):
                with self.assertRaises(StorageError): fn(bad)
        with self.assertRaises(StorageError): self.s3.list_keys("../")
        self.assertEqual(self.srv.count, 0)


class TestS3Failures(S3Case):
    def test_wrong_secret_or_access_key_is_refused(self):
        for s3 in (self.mk(secret="wrong-secret"), self.mk(ak="AKIDOTHER")):
            with self.assertRaises(StorageError) as cm: s3.put_bytes(key(1), b"x")
            self.assertNotIn("wrong-secret", str(cm.exception))
        self.assertGreaterEqual(self.srv.denied, 2); self.assertEqual(self.srv.objects, {})

    def test_server_errors_are_retried_then_reported(self):
        self.srv.fail_next = 2; self.s3.put_bytes(key(1), b"x"); self.assertEqual(len(self.sleeps), 2); self.assertIn(key(1), self.srv.objects)
        self.srv.fail_next = 3
        with self.assertRaises(StorageError): self.s3.put_bytes(key(2), b"x")
        self.assertNotIn(key(2), self.srv.objects)

    def test_unreachable_storage_is_a_storage_error(self):
        s = socket_free_port(); s3 = self.mk(port=s, attempts=2)
        with self.assertRaises(StorageError) as cm: s3.put_bytes(key(1), b"x")
        self.assertEqual(str(cm.exception), "storage unreachable"); self.assertEqual(len(self.sleeps), 1)


def socket_free_port():
    import socket
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class TestS3Config(unittest.TestCase):
    def test_repr_and_errors_never_contain_credentials(self):
        s = S3Storage("https://acct.r2.example.com", BUCKET, AK, SK); self.assertNotIn(SK, repr(s)); self.assertNotIn(AK, repr(s)); self.assertIn(BUCKET, repr(s))

    def test_from_env_names_only(self):
        with self.assertRaises(StorageError) as cm: S3Storage.from_env({"S3_ENDPOINT": "https://h.example", "S3_BUCKET": BUCKET, "S3_SECRET_ACCESS_KEY": SK})
        self.assertIn("S3_ACCESS_KEY_ID", str(cm.exception)); self.assertNotIn(SK, str(cm.exception)); self.assertNotIn("h.example", str(cm.exception))
        s = S3Storage.from_env({"S3_ENDPOINT": "https://h.example", "S3_BUCKET": BUCKET, "S3_ACCESS_KEY_ID": AK, "S3_SECRET_ACCESS_KEY": SK}); self.assertEqual(s.region, "auto")

    def test_constructor_validation(self):
        for args in (("ftp://h", BUCKET, AK, SK), ("https://h/extra/path", BUCKET, AK, SK), ("https://h", "Bad_Bucket", AK, SK), ("https://h", BUCKET, "", SK), ("https://h", BUCKET, AK, ""), ("nonsense", BUCKET, AK, SK)):
            with self.assertRaises(ValueError): S3Storage(*args)


class TestWorkerOnS3(S3Case):
    def test_a_full_job_runs_on_the_object_store_and_leaves_no_photo_behind(self):
        e = Env(); self.addCleanup(e.close)
        for obj in (e.service, e.worker, e.janitor): obj.storage = self.s3
        e.storage = self.s3; jid = e.submit().job_id
        self.assertEqual([k for k in self.srv.objects if k.startswith("uploads/")], ["uploads/%s.jpg" % jid])
        self.assertEqual(e.worker.process_one().state, "completed")
        self.assertEqual(list(self.srv.objects), ["outputs/%s.mp4" % jid]); self.assertEqual(e.workdirs(), [])
        self.assertEqual(self.srv.objects["outputs/%s.mp4" % jid][0][:7], b"FAKEMP4")

    def test_janitor_sweeps_an_orphan_upload_in_the_bucket(self):
        e = Env(); self.addCleanup(e.close)
        for obj in (e.service, e.worker, e.janitor): obj.storage = self.s3
        self.s3.put_bytes(key(7), b"orphan photo"); e.clock.t = datetime.datetime.now(datetime.timezone.utc).timestamp() + 10_000
        self.assertEqual(e.janitor.run_once()["orphans_deleted"], 1); self.assertEqual(self.srv.objects, {})


if __name__ == "__main__":
    unittest.main()
