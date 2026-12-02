#!/usr/bin/env python
"""R2 / S3 round-trip check (run by the OWNER on the PC after the bucket and token exist; see docs/R2_SETUP_GUIDE.md). No GPU, no RunPod, no face image:
only SYNTHETIC bytes that start with a text marker (not an image) are written, under the worker's own key rules, and everything it creates is deleted again.

usage (PowerShell, credentials only in the session environment, never in a file):
    py -3.12 -I scripts/r2_roundtrip.py
needs the environment variables S3_ENDPOINT, S3_BUCKET, S3_ACCESS_KEY_ID, S3_SECRET_ACCESS_KEY (S3_REGION defaults to auto).
Credentials are never printed. Checks (each prints PASS/FAIL, a fixed word on failure, and the time in milliseconds):
  put / exists / get (bytes identical) / list under uploads/ / templates/ key put-get-delete / missing key is "not found" / delete is idempotent and leaves nothing /
  an UNAUTHENTICATED request to the object is refused (the bucket is not public) / a request with a wrong secret is refused (authentication is enforced).
Exit code 0 only if every check passed."""
import hashlib
import http.client
import os
import secrets
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from worker.storage import StorageError, StorageNotFound  # noqa: E402
from worker.storage_s3 import S3Storage  # noqa: E402


def public_status(url: str, timeout_s: float = 15.0):
    """HTTP status of an UNSIGNED GET (no credentials), or None when the request could not be made."""
    u = urllib.parse.urlparse(url)
    try:
        conn = (http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection)(u.hostname, u.port, timeout=timeout_s)
        try:
            conn.request("GET", u.path)
            return conn.getresponse().status
        finally:
            conn.close()
    except (OSError, http.client.HTTPException):
        return None


def object_url(storage: S3Storage, key: str) -> str:
    port = ":%d" % storage._port if storage._port else ""
    return "%s://%s%s/%s/%s" % (storage._scheme, storage._host, port, storage.bucket, key)


def run_checks(storage: S3Storage, wrong_secret_storage: S3Storage, probe=public_status, out=print) -> bool:
    results = []
    created = []

    def check(name, fn):
        t0 = time.monotonic()
        try:
            ok, word = fn()
        except StorageNotFound:
            ok, word = False, "not_found"
        except StorageError:
            ok, word = False, "storage_error"
        except Exception as exc:                                          # a check must never crash the whole run or leak details
            ok, word = False, type(exc).__name__
        results.append(ok)
        out("%s  %-62s %5d ms%s" % ("PASS" if ok else "FAIL", name, int((time.monotonic() - t0) * 1000), "" if ok else "   <- " + word))
        return ok

    job = secrets.token_hex(12)
    ukey = "uploads/%s.jpg" % job
    tkey = "templates/r2-roundtrip-%s.mp4" % secrets.token_hex(4)
    payload = b"MYTREND-R2-ROUNDTRIP-SYNTHETIC-NOT-AN-IMAGE:" + secrets.token_bytes(2048)
    want = hashlib.sha256(payload).hexdigest()
    tmp = os.path.join(os.environ.get("TEMP", "."), "r2rt_" + secrets.token_hex(4))
    try:
        def put():
            storage.put_bytes(ukey, payload)
            created.append(ukey)
            return True, ""
        check("put an object (uploads/ key)", put)

        check("exists reports it", lambda: (storage.exists(ukey) is True, "missing"))

        def get():
            storage.get_file(ukey, tmp)
            try:
                with open(tmp, "rb") as fh:
                    return hashlib.sha256(fh.read()).hexdigest() == want, "bytes_differ"
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)
        check("get returns exactly the same bytes", get)

        check("list under uploads/ shows it", lambda: (ukey in [k for k, _ in storage.list_keys("uploads")], "not_listed"))

        def tpl():
            storage.put_bytes(tkey, payload)
            created.append(tkey)
            storage.get_file(tkey, tmp)
            try:
                with open(tmp, "rb") as fh:
                    same = hashlib.sha256(fh.read()).hexdigest() == want
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)
            return same, "bytes_differ"
        check("templates/ key: put and get (the template-sync layout)", tpl)

        def missing():
            try:
                storage.get_file("uploads/%s.jpg" % secrets.token_hex(12), tmp)
            except StorageNotFound:
                return True, ""
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)
            return False, "no_error"
        check("a missing key is reported as not found", missing)

        def public():
            status = probe(object_url(storage, ukey))
            if status is None:
                return False, "no_response"
            return status in (401, 403, 404), "BUCKET_IS_PUBLIC" if status == 200 else "http_%d" % status
        check("an UNAUTHENTICATED request is refused (bucket not public)", public)

        def wrong():
            try:
                wrong_secret_storage.exists(ukey)
            except StorageError:
                return True, ""
            return False, "accepted_wrong_secret"
        check("a request with a wrong secret is refused", wrong)
    finally:
        def cleanup():
            for k in list(created):
                try:
                    storage.delete(k)
                    created.remove(k)
                except StorageError:
                    pass
            return not created and ukey not in [k for k, _ in storage.list_keys("uploads")], "objects_left_behind"
        check("delete removes everything this check created", cleanup)
        def idem():
            return storage.delete(ukey) is False and storage.exists(ukey) is False, "not_idempotent"
        check("delete is idempotent and the object is gone", idem)
    return all(results)


def main(environ=None, probe=public_status, out=print) -> int:
    environ = os.environ if environ is None else environ
    try:
        storage = S3Storage.from_env(environ)
    except (StorageError, ValueError) as exc:
        out("configuration problem: %s" % exc)                              # names of missing variables only, never values
        return 2
    bad = dict(environ)
    bad["S3_SECRET_ACCESS_KEY"] = environ["S3_SECRET_ACCESS_KEY"] + "x"
    ok = run_checks(storage, S3Storage.from_env(bad), probe, out)
    out("\nR2 round-trip: %s" % ("ALL CHECKS PASSED" if ok else "SOME CHECKS FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
