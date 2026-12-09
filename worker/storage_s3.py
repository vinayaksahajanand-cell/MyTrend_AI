"""S3-compatible object storage (DigitalOcean Spaces in production; also AWS S3, MinIO, Cloudflare R2) for the Serverless worker, standard library only (AWS Signature V4 over http.client).
It implements the same Storage interface and the same strict key rules as LocalStorage, so the job core does not change. NOT used anywhere yet: no bucket,
account or credential exists (R2 was postponed). Credentials come from environment variables and are never printed, logged or put in error messages.
Path-style addressing (https://<endpoint>/<bucket>/<key>), region "auto" for R2. Photos are at most 10 MB and outputs a few MB, so objects are sent and
received in one request (no multipart). 5xx and connection errors are retried (3 attempts); a 404 on GET is StorageNotFound; everything else is StorageError."""
from __future__ import annotations

import datetime
import hashlib
import hmac
import http.client
import os
import re
import tempfile
import time
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Callable, Dict, List, Mapping, Optional, Tuple

from .storage import Storage, StorageError, StorageNotFound, validate_key

EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _quote(s: str, safe: str = "-_.~") -> str:
    return urllib.parse.quote(s, safe=safe)


def canonical_request(method: str, path: str, query: Mapping[str, str], headers: Mapping[str, str], payload_hash: str) -> Tuple[str, str]:
    """Returns (canonical request text, signed header names)."""
    cq = "&".join("%s=%s" % (_quote(k), _quote(str(v))) for k, v in sorted(query.items()))
    items = sorted((k.lower(), " ".join(str(v).split())) for k, v in headers.items())
    ch = "".join("%s:%s\n" % (k, v) for k, v in items)
    signed = ";".join(k for k, _ in items)
    return "\n".join([method, _quote(path, "/-_.~"), cq, ch, signed, payload_hash]), signed


def signing_key(secret: str, date: str, region: str, service: str) -> bytes:
    k = _hmac(("AWS4" + secret).encode("utf-8"), date)
    return _hmac(_hmac(_hmac(k, region), service), "aws4_request")


def authorization(method: str, path: str, query: Mapping[str, str], headers: Mapping[str, str], payload_hash: str, access_key: str, secret: str,
                  region: str, service: str, amz_date: str) -> str:
    """The Authorization header value for the given request (headers must already contain host and x-amz-date, and every header that is to be signed)."""
    date = amz_date[:8]
    creq, signed = canonical_request(method, path, query, headers, payload_hash)
    scope = "%s/%s/%s/aws4_request" % (date, region, service)
    sts = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(creq.encode("utf-8")).hexdigest()])
    sig = hmac.new(signing_key(secret, date, region, service), sts.encode("utf-8"), hashlib.sha256).hexdigest()
    return "AWS4-HMAC-SHA256 Credential=%s/%s, SignedHeaders=%s, Signature=%s" % (access_key, scope, signed, sig)


class S3Storage(Storage):
    def __init__(self, endpoint: str, bucket: str, access_key: str, secret_key: str, region: str = "auto", service: str = "s3", timeout_s: float = 30.0,
                 attempts: int = 3, sleep: Callable[[float], None] = time.sleep, now: Optional[Callable[[], datetime.datetime]] = None) -> None:
        u = urllib.parse.urlparse(endpoint)
        if u.scheme not in ("http", "https") or not u.hostname or u.path not in ("", "/"):
            raise ValueError("endpoint must look like https://host[:port]")
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket or ""):
            raise ValueError("invalid bucket name")
        if not access_key or not secret_key:
            raise ValueError("credentials missing")
        self._scheme, self._host, self._port = u.scheme, u.hostname, u.port
        self.bucket, self.region, self.service, self.timeout, self.attempts, self._sleep = bucket, region, service, timeout_s, attempts, sleep
        self._ak, self._sk = access_key, secret_key
        self._now = now or (lambda: datetime.datetime.now(datetime.timezone.utc))

    def __repr__(self) -> str:                                    # never expose credentials
        return "S3Storage(host=%s, bucket=%s)" % (self._host, self.bucket)

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> "S3Storage":
        missing = [k for k in ("S3_ENDPOINT", "S3_BUCKET", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY") if not environ.get(k)]
        if missing:
            raise StorageError("storage configuration incomplete: " + ", ".join(missing))     # names only, never values
        region = environ.get("S3_REGION")
        if not region:                                            # DigitalOcean Spaces: https://nyc3.digitaloceanspaces.com -> nyc3 (Spaces signs for its real region); other stores: "auto"
            m = re.match(r"^https?://([a-z0-9]+)\.digitaloceanspaces\.com(:\d+)?/?$", environ["S3_ENDPOINT"])
            region = m.group(1) if m else "auto"
        return cls(environ["S3_ENDPOINT"], environ["S3_BUCKET"], environ["S3_ACCESS_KEY_ID"], environ["S3_SECRET_ACCESS_KEY"], region)

    # ------------------------------------------------------------------ transport
    def _request(self, method: str, key: Optional[str] = None, query: Optional[Dict[str, str]] = None, body: bytes = b"") -> Tuple[int, bytes, Dict[str, str]]:
        path = "/" + self.bucket + ("/" + key if key else "")
        query = query or {}
        last_status = 0
        for attempt in range(self.attempts):
            amz = self._now().strftime("%Y%m%dT%H%M%SZ")
            payload_hash = hashlib.sha256(body).hexdigest() if body else EMPTY_SHA256
            host = self._host + (":%d" % self._port if self._port else "")
            headers = {"host": host, "x-amz-content-sha256": payload_hash, "x-amz-date": amz}
            headers["authorization"] = authorization(method, path, query, {k: v for k, v in headers.items()}, payload_hash, self._ak, self._sk, self.region, self.service, amz)
            url = path + (("?" + "&".join("%s=%s" % (_quote(k), _quote(str(v))) for k, v in sorted(query.items()))) if query else "")
            try:
                conn_cls = http.client.HTTPSConnection if self._scheme == "https" else http.client.HTTPConnection
                conn = conn_cls(self._host, self._port, timeout=self.timeout)
                try:
                    conn.request(method, url, body=body or None, headers={**headers, "Content-Length": str(len(body))} if (body or method == "PUT") else headers)
                    resp = conn.getresponse(); data = resp.read(); status = resp.status; rh = {k.lower(): v for k, v in resp.getheaders()}
                finally:
                    conn.close()
            except (OSError, http.client.HTTPException):
                last_status = -1
                if attempt + 1 < self.attempts:
                    self._sleep(0.5 * (attempt + 1)); continue
                raise StorageError("storage unreachable")
            if status >= 500 and attempt + 1 < self.attempts:
                last_status = status; self._sleep(0.5 * (attempt + 1)); continue
            return status, data, rh
        raise StorageError("storage error %s" % last_status)

    # ------------------------------------------------------------------ Storage interface
    def put_bytes(self, key: str, data: bytes) -> None:
        validate_key(key)
        status, _, _ = self._request("PUT", key, body=bytes(data))
        if status not in (200, 201, 204):
            raise StorageError("write failed (HTTP %d)" % status)

    def put_file(self, key: str, src_path: str) -> None:
        try:
            with open(src_path, "rb") as fh:
                data = fh.read()
        except OSError as exc:
            raise StorageError("read of the local file failed") from exc
        self.put_bytes(key, data)

    def get_file(self, key: str, dest_path: str) -> None:
        validate_key(key)
        status, data, _ = self._request("GET", key)
        if status == 404:
            raise StorageNotFound("not found")
        if status != 200:
            raise StorageError("read failed (HTTP %d)" % status)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(dest_path)) or ".", prefix=".dl-")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.replace(tmp, dest_path)
        except OSError as exc:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise StorageError("local write failed") from exc

    def exists(self, key: str) -> bool:
        validate_key(key)
        status, _, _ = self._request("HEAD", key)
        if status == 200:
            return True
        if status == 404:
            return False
        raise StorageError("check failed (HTTP %d)" % status)

    def delete(self, key: str) -> bool:
        validate_key(key)
        existed = self.exists(key)
        status, _, _ = self._request("DELETE", key)
        if status not in (200, 202, 204, 404):
            raise StorageError("delete failed (HTTP %d)" % status)
        return existed

    def list_keys(self, prefix: str) -> List[Tuple[str, float]]:
        if prefix not in ("uploads", "outputs"):
            raise StorageError("invalid prefix")
        out: List[Tuple[str, float]] = []; token: Optional[str] = None
        while True:
            q = {"list-type": "2", "prefix": prefix + "/"}
            if token:
                q["continuation-token"] = token
            status, data, _ = self._request("GET", None, q)
            if status != 200:
                raise StorageError("list failed (HTTP %d)" % status)
            try:
                root = ET.fromstring(data)
            except ET.ParseError as exc:
                raise StorageError("list response unreadable") from exc
            ns = root.tag.split("}")[0] + "}" if root.tag.startswith("{") else ""
            for c in root.iter(ns + "Contents"):
                k = c.findtext(ns + "Key") or ""; lm = c.findtext(ns + "LastModified") or ""
                try:
                    validate_key(k)
                    ts = datetime.datetime.strptime(lm[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=datetime.timezone.utc).timestamp()
                except (StorageError, ValueError):
                    continue                                      # ignore anything that is not one of our keys
                out.append((k, ts))
            if (root.findtext(ns + "IsTruncated") or "").lower() == "true":
                token = root.findtext(ns + "NextContinuationToken")
                if not token:
                    break
            else:
                break
        return sorted(out)
