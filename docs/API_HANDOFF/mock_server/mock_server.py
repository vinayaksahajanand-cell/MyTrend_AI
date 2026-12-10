#!/usr/bin/env python
"""Mytrend_AI API MOCK SERVER  -  FOR FRONTEND DEVELOPMENT ONLY.

*** THIS IS A MOCK. IT IS NOT THE PRODUCT BACKEND AND IT IS NOT PRODUCTION-READY. ***
It does NOT swap any face, does not talk to RunPod, storage or a database, and accepts ANY bearer token. Every video it returns is the same sample clip.
Its purpose is to let an app/frontend developer build and test against the PROPOSED HTTP contract in openapi.yaml before the real HTTP layer exists.

What it copies from the real, implemented worker code (worker/service.py, worker/validation.py, worker/errors.py, worker/jobs.py public_view):
  - the upload rules (JPEG/PNG only, 10 MB, 256-4096 px per side), the strict 18+ confirmation, one-photo vs two-photo templates, identical-photo refusal,
    at most 2 queued/processing jobs per user, the idempotent duplicate (same user + template + photo bytes while a job is live), the fixed user-safe messages and
    the job view fields (job_id, template_id, state, progress, message, created_at, finished_at, category, can_retry).
What is only PROPOSED (the real code has no such thing yet): the HTTP routes themselves, the template list fields (title, preview), job history, the video link, report.
Privacy: uploaded photos are validated in memory and DISCARDED immediately; nothing is written to disk and nothing is logged about faces.

Run:   py -3.12 mock_server.py [--port 8787] [--host 127.0.0.1]        (Python 3.9+ standard library only, no installation)
Retention: MOCK_RETENTION_S=<seconds> (default 0 = off) makes completed jobs carry video_expires_at and their video link answer 410 after that many seconds (UI testing).
Speed: MOCK_SPEED=1 (default: a job takes about 13 s; the REAL service takes tens of seconds to a few minutes) - MOCK_SPEED=5 makes it 5x faster.
Force an outcome for UI testing with the request header  X-Mock-Outcome: no_face | no_face_2 | service_error  (default: success) on POST /v1/jobs.
Force a deletion failure with the request header  X-Mock-Delete-Failure: storage | database  on DELETE /v1/jobs/{id} and DELETE /v1/jobs (all my videos; same effect on the first job) (storage: 503, nothing deleted; database: 503 AFTER the video is gone, the job stays
listed and its video link answers 410) and  storage  on DELETE /v1/jobs/{id}/video (503, nothing deleted). `database` has no effect on DELETE .../video (the real route writes nothing to the database).
"""
import argparse
import hashlib
import json
import os
import re
import struct
import threading
import time
import uuid
from email.parser import BytesParser
from email.policy import default as email_default
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "sample_mock_video.mp4")

# ---- limits copied from worker/config.py Limits and worker/validation.py (IMPLEMENTED in the real worker)
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MIN_SIDE, MAX_SIDE = 256, 4096
MAX_ACTIVE_PER_USER = 2
MAX_BODY = 25 * 1024 * 1024                      # two 10 MB photos + form overhead (real upload limit: to be decided with the HTTP layer)
USER_SAFE = {                                    # copied from worker/errors.py (code -> (message, category))
    "BAD_IMAGE": ("We couldn't read that photo. Please upload a clear JPEG or PNG photo.", "photo"),
    "IMAGE_TOO_LARGE": ("That photo is too large. Please upload a photo of 10 MB or less.", "photo"),
    "IMAGE_DIMENSIONS": ("That photo's size is not supported. Please use a photo between 256 and 4096 pixels on each side.", "photo"),
    "UNSUPPORTED_TYPE": ("Only JPEG and PNG photos are supported.", "photo"),
    "AGE_NOT_CONFIRMED": ("Please confirm that you are 18 or older and that the photo shows you.", "photo"),
    "UNKNOWN_TEMPLATE": ("That template is not available.", "photo"),
    "TOO_MANY_JOBS": ("You already have videos in progress. Please wait for one to finish.", "photo"),
    "INVALID_REQUEST": ("We couldn't process that request.", "photo"),
    "NO_FACE": ("We couldn't find a clear face in your photo. Please try a front-facing photo with good light.", "photo"),
    "NO_FACE_2": ("We couldn't find a clear face in the second photo. Please try a front-facing photo with good light.", "photo"),
    "SAME_PHOTO": ("Please upload two different photos, one for each person.", "photo"),
    "INTERNAL": ("We couldn't create your video this time. Please try again in a little while.", "service"),
    "STORAGE_ERROR": ("We couldn't create your video this time. Please try again in a little while.", "service"),
    # HTTP-layer codes: the messages and categories of the REAL API (web/lib/errors.ts)
    "UNAUTHENTICATED": ("Please sign in again.", "service"),
    "NOT_FOUND": ("Job not found.", "service"),
    "JOB_NOT_COMPLETED": ("The video is not ready yet.", "service"),
    "VIDEO_UNAVAILABLE": ("This video is no longer available.", "service"),
    "SERVICE_UNAVAILABLE": ("The service is temporarily unavailable. Please try again in a little while.", "service"),
}
# PROPOSED HTTP status per code (the real code raises exceptions, not HTTP statuses)
HTTP_FOR = {"IMAGE_TOO_LARGE": 413, "TOO_MANY_JOBS": 429, "STORAGE_ERROR": 503, "INTERNAL": 500, "JOB_NOT_COMPLETED": 409, "VIDEO_UNAVAILABLE": 410, "SERVICE_UNAVAILABLE": 503}
STILL_RUNNING = "This video is still being created. Please try again when it has finished."          # the message of the real API (web/lib/service.ts)
TEMPLATES = [   # MOCK catalog with the same fields as the real GET /v1/templates (web/lib/catalog.ts); the ids match web/data/dev
    {"id": "mock_solo_1", "title": "Mock solo dance 1", "description": "Sample one-person template (development data).", "faces": 1, "duration_s": 5.4, "width": 720, "height": 1280, "preview_url": None},
    {"id": "mock_solo_2", "title": "Mock solo scene 2", "faces": 1, "duration_s": 4.6, "width": 496, "height": 496, "preview_url": None},
    {"id": "mock_duo_1", "title": "Mock duo scene (two people)", "faces": 2, "duration_s": 10.0, "width": 1440, "height": 768, "preview_url": None,
     "slot_labels": ["Person on the left", "Person on the right"]},
]
TEMPLATES += [   # development test templates (same ids as web/data/dev): a job on them ALWAYS fails with the named error, so failed-job screens can be built on either server
    {"id": "mock_fail_no_face", "title": "Test: always fails (no face in the photo)", "description": "Development only. A job on this template always ends failed with the NO_FACE message, so you can build the error screen.",
     "faces": 1, "duration_s": 5.4, "width": 720, "height": 1280, "preview_url": None},
    {"id": "mock_fail_duo", "title": "Test: two people, always fails (second photo)", "description": "Development only. A job always ends failed with the NO_FACE_2 message (the second photo has no clear face).",
     "faces": 2, "duration_s": 10.0, "width": 1440, "height": 768, "preview_url": None, "slot_labels": ["Person on the left", "Person on the right"]},
    {"id": "mock_fail_service", "title": "Test: always fails (our side)", "description": "Development only. A job always ends failed with a service-side error (category service).",
     "faces": 1, "duration_s": 5.4, "width": 720, "height": 1280, "preview_url": None},
]
FAIL_BY_TEMPLATE = {"mock_fail_no_face": "no_face", "mock_fail_duo": "no_face_2", "mock_fail_service": "service_error"}
_CATEGORY = {"mock_solo_1": "dance", "mock_solo_2": "movie_scene", "mock_duo_1": "movie_scene"}
for _t in TEMPLATES:   # the same derived fields as the real API: type (solo|duo) and category (null when the catalog has none)
    _t["type"] = "duo" if _t["faces"] == 2 else "solo"
    _t["category"] = _CATEGORY.get(_t["id"])
T_BY_ID = {t["id"]: t for t in TEMPLATES}


class ApiError(Exception):
    def __init__(self, code, status=None, message=None):
        self.code, self.message = code, message or USER_SAFE.get(code, USER_SAFE["INVALID_REQUEST"])[0]
        self.status = status or HTTP_FOR.get(code, 400 if code == "INVALID_REQUEST" else 422)


def sniff_image(data):
    """(kind, w, h) from the bytes only, like worker/validation.py (the real one also checks truncation)."""
    if data[:2] == b"\xff\xd8":
        i, n = 2, len(data)
        while i + 4 <= n:
            if data[i] != 0xFF:
                break
            while i < n and data[i] == 0xFF:
                i += 1
            marker = data[i]; i += 1
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                continue
            if marker == 0xD9:
                break
            seg = struct.unpack(">H", data[i:i + 2])[0]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                h, w = struct.unpack(">HH", data[i + 3:i + 7])
                return "jpeg", w, h
            i += seg
        raise ApiError("BAD_IMAGE")
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 33 and data[12:16] == b"IHDR":
        w, h = struct.unpack(">II", data[16:24])
        return "png", w, h
    raise ApiError("UNSUPPORTED_TYPE")


def validate_image(data):
    if len(data) > MAX_IMAGE_BYTES:
        raise ApiError("IMAGE_TOO_LARGE")
    kind, w, h = sniff_image(data)
    if not (MIN_SIDE <= w <= MAX_SIDE and MIN_SIDE <= h <= MAX_SIDE):
        raise ApiError("IMAGE_DIMENSIONS")
    return kind


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.jobs = {}                                   # job_id -> record (NO photo data is ever stored)
        self.reports = []
        self.speed = max(0.1, float(os.environ.get("MOCK_SPEED", "1")))
        self.retention = max(0.0, float(os.environ.get("MOCK_RETENTION_S", "0")))     # 0 = no retention (default); >0: videos expire this many SECONDS after the job finished (UI testing of "available until" / Expired)

    def view(self, j):
        """The job view: same fields and same fixed messages as worker/jobs.py public_view (IMPLEMENTED shape). Timestamps are Unix seconds (float), like the real view."""
        now = time.time()
        age = (now - j["created_at"]) * self.speed
        if age < 3:
            state, progress = "queued", 0
        elif age < 13:
            state, progress = "processing", int((age - 3) / 10 * 95)
        elif j["outcome"] == "success":
            state, progress = "completed", 100
        else:
            state, progress = "failed", min(60, int((13 - 3) / 10 * 95))
        v = {"job_id": j["id"], "template_id": j["template_id"], "state": state, "progress": progress, "created_at": j["created_at"], "finished_at": None}
        if state == "queued":
            v["message"] = "Your video is waiting in line."
        elif state == "processing":
            v["message"] = "Creating your video."
        elif state == "completed":
            v["message"] = "Your video is ready."; v["finished_at"] = j["created_at"] + 13 / self.speed
            if self.retention:
                v["video_expires_at"] = v["finished_at"] + self.retention
        else:
            code = {"no_face": "NO_FACE", "no_face_2": "NO_FACE_2"}.get(j["outcome"], "INTERNAL")
            v["message"], v["category"] = USER_SAFE[code]; v["can_retry"] = True; v["finished_at"] = j["created_at"] + 13 / self.speed
        return v


S = State()


def parse_multipart(content_type, body):
    msg = BytesParser(policy=email_default).parsebytes(b"Content-Type: " + content_type.encode() + b"\r\nMIME-Version: 1.0\r\n\r\n" + body)
    if not msg.is_multipart():
        raise ApiError("INVALID_REQUEST")
    fields, files = {}, {}
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        data = part.get_payload(decode=True) or b""
        if part.get_filename() is not None:
            files[name] = data
        else:
            fields[name] = data.decode("utf-8", "replace").strip()
    return fields, files


def create_job(user, headers, content_type, body):
    if not content_type.lower().startswith("multipart/form-data"):
        raise ApiError("INVALID_REQUEST", 415)
    fields, files = parse_multipart(content_type, body)
    tid = fields.get("template_id")
    if fields.get("age_confirmed") != "true":                 # strict, like service.py: only the literal "true" counts
        raise ApiError("AGE_NOT_CONFIRMED")
    if tid not in T_BY_ID:
        raise ApiError("UNKNOWN_TEMPLATE", 404)
    if "photo" not in files:
        raise ApiError("INVALID_REQUEST")
    duo = T_BY_ID[tid]["faces"] == 2
    if duo:
        if "photo_2" not in files:
            raise ApiError("INVALID_REQUEST")
        if fields.get("age_confirmed_2") != "true":
            raise ApiError("AGE_NOT_CONFIRMED")
    elif "photo_2" in files or "age_confirmed_2" in fields:
        raise ApiError("INVALID_REQUEST")
    validate_image(files["photo"])
    sha = hashlib.sha256(files["photo"]).hexdigest()
    if duo:
        validate_image(files["photo_2"])
        sha2 = hashlib.sha256(files["photo_2"]).hexdigest()
        if sha2 == sha:
            raise ApiError("SAME_PHOTO")
        idem = "%s|%s|%s|%s" % (user, tid, sha, sha2)
    else:
        idem = "%s|%s|%s" % (user, tid, sha)
    outcome = (headers.get("X-Mock-Outcome") or FAIL_BY_TEMPLATE.get(tid) or "success").lower()
    if outcome not in ("success", "no_face", "no_face_2", "service_error"):
        raise ApiError("INVALID_REQUEST")
    files.clear()                                             # the photos are discarded here: they are never stored
    with S.lock:
        mine = [j for j in S.jobs.values() if j["user"] == user]
        for j in mine:                                        # identical live job -> return it, no second job (state: queued/processing/completed)
            if j["idem"] == idem and S.view(j)["state"] != "failed":
                return S.view(j), False
        if sum(1 for j in mine if S.view(j)["state"] in ("queued", "processing")) >= MAX_ACTIVE_PER_USER:
            raise ApiError("TOO_MANY_JOBS")
        j = {"id": uuid.uuid4().hex[:24], "user": user, "template_id": tid, "idem": idem, "created_at": time.time(), "outcome": outcome}
        S.jobs[j["id"]] = j
        return S.view(j), True


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "MytrendMock/0"

    def log_message(self, fmt, *args):                        # never log bodies, tokens or file names
        pass

    def _send(self, status, obj=None, raw=None, ctype="application/json", extra=None):
        data = raw if raw is not None else json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Mytrend-Mode", "MOCK-NOT-PRODUCTION")
        self.send_header("Access-Control-Allow-Origin", "*"); self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, X-Mock-Outcome, X-Mock-Delete-Failure")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _err(self, e):
        v = USER_SAFE.get(e.code, ("", "service"))
        self._send(e.status, {"error": {"code": e.code, "message": e.message, "category": v[1]}})

    def _user(self):
        h = self.headers.get("Authorization", "")
        if not h.startswith("Bearer ") or not h[7:].strip():
            raise ApiError("UNAUTHENTICATED", 401)
        return "u_" + hashlib.sha256(h[7:].strip().encode()).hexdigest()[:16]      # MOCK: any token is accepted; the token only separates users

    def do_OPTIONS(self):
        self._send(204, raw=b"")

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_DELETE(self):
        self._route("DELETE")

    def _route(self, method):
        try:
            u = urlparse(self.path); path = u.path.rstrip("/") or "/"; q = parse_qs(u.query)
            if method == "GET" and path == "/":
                return self._send(200, {"service": "Mytrend_AI API MOCK", "warning": "MOCK for frontend development; not the product backend; accepts any token; not production-ready", "contract": "openapi.yaml"})
            if method == "GET" and path == "/v1/health":
                return self._send(200, {"status": "ok", "mode": "MOCK"})
            if method == "GET" and path.startswith("/mock-media/") and path.endswith(".mp4"):
                with open(SAMPLE, "rb") as f:
                    return self._send(200, raw=f.read(), ctype="video/mp4")
            user = self._user()
            if method == "GET" and path == "/v1/templates":
                cat, faces = (q.get("category") or [None])[0], (q.get("faces") or [None])[0]
                if faces not in (None, "1", "2") or (cat is not None and not re.fullmatch(r"[a-z0-9_]{1,40}", cat)):
                    raise ApiError("INVALID_REQUEST", 400)
                counts = {}
                for t in TEMPLATES:
                    if t["category"]:
                        counts[t["category"]] = counts.get(t["category"], 0) + 1
                shown = [t for t in TEMPLATES if (cat is None or t["category"] == cat) and (faces is None or t["faces"] == int(faces))]
                return self._send(200, {"templates": shown, "categories": [{"id": k, "count": counts[k]} for k in sorted(counts)]})
            if method == "GET" and path == "/v1/categories":      # path-style companion of /v1/templates (the mock has no private tab, so `section` is accepted and ignored)
                counts = {}
                for t in TEMPLATES:
                    if t["category"]:
                        counts[t["category"]] = counts.get(t["category"], 0) + 1
                return self._send(200, {"categories": [{"id": k, "count": counts[k]} for k in sorted(counts)]})
            cm = re.fullmatch(r"/v1/categories/([^/]+)/templates", path)
            if method == "GET" and cm:
                faces = (q.get("faces") or [None])[0]
                if not re.fullmatch(r"[a-z0-9_]{1,40}", cm.group(1)) or faces not in (None, "1", "2"):
                    raise ApiError("INVALID_REQUEST", 400)
                return self._send(200, {"category": cm.group(1), "templates": [t for t in TEMPLATES if t["category"] == cm.group(1) and (faces is None or t["faces"] == int(faces))]})
            if method == "GET" and path.startswith("/v1/templates/"):
                t = T_BY_ID.get(path.rsplit("/", 1)[1])
                if not t:
                    raise ApiError("UNKNOWN_TEMPLATE", 404)
                return self._send(200, t)
            if method == "POST" and path == "/v1/jobs":
                n = int(self.headers.get("Content-Length") or 0)
                if n > MAX_BODY:
                    raise ApiError("IMAGE_TOO_LARGE")
                view, created = create_job(user, self.headers, self.headers.get("Content-Type", ""), self.rfile.read(n))
                return self._send(202 if created else 200, {"job": view, "created": created})
            if method == "GET" and path == "/v1/jobs":
                try:
                    limit = max(1, min(50, int((q.get("limit") or ["20"])[0]))); off = max(0, int((q.get("cursor") or ["0"])[0]))
                except ValueError:
                    raise ApiError("INVALID_REQUEST")
                with S.lock:
                    mine = sorted((j for j in S.jobs.values() if j["user"] == user), key=lambda j: -j["created_at"])
                    page = [S.view(j) for j in mine[off:off + limit]]
                return self._send(200, {"jobs": page, "next_cursor": str(off + limit) if off + limit < len(mine) else None})
            if method == "DELETE" and path == "/v1/jobs":              # delete ALL my finished videos: same rules as the real API (web/lib/service.ts deleteAllJobs)
                fail = (self.headers.get("X-Mock-Delete-Failure") or "").lower()
                if fail not in ("", "storage", "database"):
                    raise ApiError("INVALID_REQUEST")
                with S.lock:
                    mine = sorted((j for j in S.jobs.values() if j["user"] == user), key=lambda j: -j["created_at"])
                    views = [(j, S.view(j)) for j in mine]
                    if any(v["state"] in ("queued", "processing") for _, v in views):
                        raise ApiError("JOB_NOT_COMPLETED", 409, STILL_RUNNING)          # nothing is deleted
                    deleted = 0
                    for j, v in views[:100]:
                        if v["state"] == "completed":
                            if fail == "storage":
                                raise ApiError("SERVICE_UNAVAILABLE")
                            j["video_deleted"] = True
                        if fail == "database":
                            raise ApiError("SERVICE_UNAVAILABLE")                          # this job's video is gone, the job stays listed
                        S.jobs.pop(j["id"], None); deleted += 1
                    remaining = len(views) > 100
                return self._send(200, {"deleted": deleted, "remaining": remaining})
            parts = path.split("/")
            if len(parts) >= 4 and parts[1] == "v1" and parts[2] == "jobs":
                with S.lock:
                    j = S.jobs.get(parts[3])
                    if not j or j["user"] != user:                # another user's job looks exactly like a missing one
                        raise ApiError("NOT_FOUND", 404, "Job not found.")
                    view = S.view(j)
                if len(parts) == 4 and method == "GET":
                    return self._send(200, view)
                if method == "DELETE" and (len(parts) == 4 or (len(parts) == 5 and parts[4] == "video")):
                    fail = (self.headers.get("X-Mock-Delete-Failure") or "").lower()
                    if fail not in ("", "storage", "database"):
                        raise ApiError("INVALID_REQUEST")
                    with S.lock:                                      # same rules and order as web/lib/service.ts deleteJob / deleteVideo: the video first, the job second
                        if view["state"] in ("queued", "processing"):
                            raise ApiError("JOB_NOT_COMPLETED", 409, STILL_RUNNING)
                        if len(parts) == 5 and view["state"] == "failed":
                            raise ApiError("JOB_NOT_COMPLETED", 409, "This job failed; there is no video.")
                        if view["state"] == "completed":
                            if fail == "storage":
                                raise ApiError("SERVICE_UNAVAILABLE")
                            j["video_deleted"] = True                 # idempotent: deleting a video that is already gone is fine
                        if len(parts) == 4:
                            if fail == "database":
                                raise ApiError("SERVICE_UNAVAILABLE")        # the video is already gone, the job stays listed (a retry finishes it)
                            S.jobs.pop(j["id"], None)
                    return self._send(204, raw=b"")
                if len(parts) == 5 and parts[4] == "video" and method == "GET":
                    if view["state"] != "completed":
                        raise ApiError("JOB_NOT_COMPLETED", 409, "The video is not ready yet." if view["state"] != "failed" else "This job failed; there is no video.")
                    if S.retention and time.time() > view["finished_at"] + S.retention:        # past the retention period: gone for the user, exactly like the real API
                        raise ApiError("VIDEO_UNAVAILABLE", 410)
                    if j.get("video_deleted"):                        # deleted by the user (or expired): the job stays, the video is gone
                        raise ApiError("VIDEO_UNAVAILABLE", 410)
                    host = self.headers.get("Host", "localhost")
                    return self._send(200, {"download_url": "http://%s/mock-media/%s.mp4" % (host, view["job_id"]), "expires_at": time.time() + 600, "content_type": "video/mp4"})
                if len(parts) == 5 and parts[4] == "report" and method == "POST":
                    n = int(self.headers.get("Content-Length") or 0)
                    try:
                        body = json.loads(self.rfile.read(n) or b"{}")
                    except ValueError:
                        raise ApiError("INVALID_REQUEST")
                    if not isinstance(body.get("reason"), str) or not body["reason"].strip():
                        raise ApiError("INVALID_REQUEST")
                    with S.lock:
                        S.reports.append({"job_id": view["job_id"], "reason": body["reason"][:200]})
                    return self._send(202, {"status": "received"})
            raise ApiError("NOT_FOUND", 404, "No such route in the mock.")
        except ApiError as e:
            self._err(e)
        except Exception:
            self._err(ApiError("INTERNAL", 500))


def make_server(host="127.0.0.1", port=8787):
    return ThreadingHTTPServer((host, port), Handler)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1"); ap.add_argument("--port", type=int, default=8787)
    a = ap.parse_args()
    srv = make_server(a.host, a.port)
    print("MOCK Mytrend_AI API on http://%s:%d  (MOCK ONLY: no face swap, any bearer token works, not production-ready)" % (a.host, a.port))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
