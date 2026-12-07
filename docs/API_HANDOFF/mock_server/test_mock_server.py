"""Tests for mock_server.py (MOCK). Synthetic images only (no faces). usage: py -3.12 -W ignore -m unittest test_mock_server   (from this folder)"""
import json
import os
import struct
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
import uuid
import zlib

os.environ["MOCK_SPEED"] = "50"                      # a job finishes in about 0.3 s
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mock_server  # noqa: E402


def png(w=300, h=300, seed=0):
    raw = b"".join(b"\x00" + bytes(((x + y + seed) % 256) for x in range(w * 3)) for y in range(h))      # filter byte 0 + synthetic pixels (no face data)

    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def fake_jpeg(w=400, h=400, pad=0):
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, h, w, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + sof + b"\x00" * pad + b"\xff\xd9"


def multipart(fields, files):
    b = "----t" + uuid.uuid4().hex
    out = b""
    for k, v in fields.items():
        out += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (b, k, v)).encode()
    for k, (name, data, ctype) in files.items():
        out += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\nContent-Type: %s\r\n\r\n" % (b, k, name, ctype)).encode() + data + b"\r\n"
    return out + ("--%s--\r\n" % b).encode(), "multipart/form-data; boundary=" + b


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = mock_server.make_server("127.0.0.1", 0)
        cls.base = "http://127.0.0.1:%d" % cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close()

    def setUp(self):
        self.tok = "tok-" + uuid.uuid4().hex                     # a fresh user per test

    def call(self, method, path, body=None, headers=None, token="default"):
        h = dict(headers or {})
        if token == "default":
            token = self.tok
        if token:
            h["Authorization"] = "Bearer " + token
        req = urllib.request.Request(self.base + path, data=body, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if raw and r.headers.get("Content-Type", "").startswith("application/json") else raw), r.headers
        except urllib.error.HTTPError as e:
            raw = e.read()
            return e.code, (json.loads(raw) if raw[:1] == b"{" else raw), e.headers

    def submit(self, tid="mock_solo_1", age="true", photo=None, extra_fields=None, files=None, headers=None, token="default"):
        fields = {"template_id": tid, "age_confirmed": age}
        fields.update(extra_fields or {})
        fl = files if files is not None else {"photo": ("a.png", photo if photo is not None else png(seed=1), "image/png")}
        body, ct = multipart(fields, fl)
        h = {"Content-Type": ct}; h.update(headers or {})
        return self.call("POST", "/v1/jobs", body, h, token)

    def duo(self, **kw):
        tid = kw.pop("tid", "mock_duo_1")
        files = kw.pop("files", None) or {"photo": ("a.png", png(seed=1), "image/png"), "photo_2": ("b.png", png(seed=2), "image/png")}
        fields = {"age_confirmed_2": "true"}; fields.update(kw.pop("extra_fields", {}) or {})
        return self.submit(tid, files=files, extra_fields=fields, **kw)

    def wait_state(self, job_id, want, secs=5):
        end = time.time() + secs
        while time.time() < end:
            s, j, _ = self.call("GET", "/v1/jobs/" + job_id)
            if j["state"] == want:
                return j
            time.sleep(0.05)
        self.fail("job never reached %s (last %s)" % (want, j["state"]))


class TestBasics(Base):
    def test_health_and_root_need_no_token_and_say_mock(self):
        s, j, h = self.call("GET", "/v1/health", token=None)
        self.assertEqual((s, j["mode"]), (200, "MOCK"))
        self.assertEqual(h["X-Mytrend-Mode"], "MOCK-NOT-PRODUCTION")
        s, j, _ = self.call("GET", "/", token=None)
        self.assertIn("MOCK", j["service"])

    def test_every_other_route_needs_a_bearer_token(self):
        for method, path in (("GET", "/v1/templates"), ("GET", "/v1/jobs"), ("GET", "/v1/jobs/abc"), ("POST", "/v1/jobs")):
            s, j, _ = self.call(method, path, token=None)
            self.assertEqual((s, j["error"]["code"]), (401, "UNAUTHENTICATED"), path)
        self.assertEqual(self.call("GET", "/v1/templates", headers={"Authorization": "Basic x"}, token=None)[0], 401)
        self.assertEqual(self.call("GET", "/v1/templates", headers={"Authorization": "Bearer "}, token=None)[0], 401)

    def test_template_list_has_one_person_and_two_person_templates(self):
        s, j, _ = self.call("GET", "/v1/templates")
        self.assertEqual(s, 200)
        faces = {t["id"]: t["faces"] for t in j["templates"]}
        self.assertEqual(faces, {"mock_solo_1": 1, "mock_solo_2": 1, "mock_duo_1": 2, "mock_fail_no_face": 1, "mock_fail_duo": 2, "mock_fail_service": 1})
        self.assertEqual(self.call("GET", "/v1/templates/mock_duo_1")[1]["faces"], 2)
        self.assertEqual(self.call("GET", "/v1/templates/nope")[0], 404)

    def test_cors_preflight_is_answered_for_local_frontend_development(self):
        s, _, h = self.call("OPTIONS", "/v1/jobs", token=None)
        self.assertEqual(s, 204)
        self.assertIn("Authorization", h["Access-Control-Allow-Headers"])

    def test_unknown_route_is_a_json_404(self):
        s, j, _ = self.call("GET", "/v1/nothing")
        self.assertEqual((s, j["error"]["code"]), (404, "NOT_FOUND"))


class TestSinglePerson(Base):
    def test_submit_returns_202_and_the_job_view_with_exactly_the_real_fields(self):
        s, j, _ = self.submit()
        self.assertEqual(s, 202, j)
        self.assertTrue(j["created"])
        job = j["job"]
        self.assertEqual(set(job), {"job_id", "template_id", "state", "progress", "message", "created_at", "finished_at"})
        self.assertRegex(job["job_id"], r"^[0-9a-f]{24}$")
        self.assertEqual((job["state"], job["progress"], job["message"]), ("queued", 0, "Your video is waiting in line."))
        self.assertIsInstance(job["created_at"], float)

    def test_the_job_goes_queued_then_processing_then_completed(self):
        job = self.submit()[1]["job"]
        seen = []
        end = time.time() + 5
        while time.time() < end:
            j = self.call("GET", "/v1/jobs/" + job["job_id"])[1]
            if not seen or seen[-1] != j["state"]:
                seen.append(j["state"])
            if j["state"] == "completed":
                break
            time.sleep(0.02)
        self.assertEqual(seen, ["queued", "processing", "completed"])
        self.assertEqual((j["progress"], j["message"]), (100, "Your video is ready."))
        self.assertIsInstance(j["finished_at"], float)

    def test_a_jpeg_is_accepted_too(self):
        self.assertEqual(self.submit(files={"photo": ("a.jpg", fake_jpeg(), "image/jpeg")})[0], 202)

    def test_age_must_be_the_literal_true(self):
        for v in ("false", "True", "1", "yes", ""):
            s, j, _ = self.submit(age=v)
            self.assertEqual((s, j["error"]["code"]), (422, "AGE_NOT_CONFIRMED"), v)
        body, ct = multipart({"template_id": "mock_solo_1"}, {"photo": ("a.png", png(), "image/png")})
        s, j, _ = self.call("POST", "/v1/jobs", body, {"Content-Type": ct})
        self.assertEqual(j["error"]["code"], "AGE_NOT_CONFIRMED")

    def test_unknown_template_missing_photo_and_a_second_photo_on_a_one_person_template(self):
        self.assertEqual(self.submit(tid="nope")[1]["error"]["code"], "UNKNOWN_TEMPLATE")
        self.assertEqual(self.submit(files={})[1]["error"]["code"], "INVALID_REQUEST")
        s, j, _ = self.submit(files={"photo": ("a.png", png(), "image/png"), "photo_2": ("b.png", png(seed=3), "image/png")})
        self.assertEqual((s, j["error"]["code"]), (400, "INVALID_REQUEST"))
        self.assertEqual(self.submit(extra_fields={"age_confirmed_2": "true"})[1]["error"]["code"], "INVALID_REQUEST")

    def test_image_rules_type_size_and_dimensions(self):
        self.assertEqual(self.submit(photo=b"GIF89a" + b"\x00" * 100)[1]["error"]["code"], "UNSUPPORTED_TYPE")
        self.assertEqual(self.submit(photo=b"\xff\xd8garbage")[1]["error"]["code"], "BAD_IMAGE")
        self.assertEqual(self.submit(photo=png(100, 100))[1]["error"]["code"], "IMAGE_DIMENSIONS")
        self.assertEqual(self.submit(photo=png(5000, 300))[1]["error"]["code"], "IMAGE_DIMENSIONS")
        s, j, _ = self.submit(photo=fake_jpeg(400, 400, pad=11 * 1024 * 1024))
        self.assertEqual((s, j["error"]["code"]), (413, "IMAGE_TOO_LARGE"))

    def test_errors_carry_the_fixed_user_safe_message_and_a_category(self):
        s, j, _ = self.submit(age="false")
        self.assertEqual(j["error"], {"code": "AGE_NOT_CONFIRMED", "message": "Please confirm that you are 18 or older and that the photo shows you.", "category": "photo"})

    def test_the_same_request_twice_returns_the_same_job_with_created_false_and_200(self):
        a = self.submit(photo=png(seed=7))
        b = self.submit(photo=png(seed=7))
        self.assertEqual((a[0], b[0]), (202, 200))
        self.assertFalse(b[1]["created"])
        self.assertEqual(a[1]["job"]["job_id"], b[1]["job"]["job_id"])

    def test_at_most_two_active_jobs_per_user_then_429(self):
        os.environ["MOCK_SPEED"] = "50"
        mock_server.S.speed = 0.5                                   # slow: jobs stay active
        try:
            self.assertEqual(self.submit(photo=png(seed=11))[0], 202)
            self.assertEqual(self.submit(photo=png(seed=12))[0], 202)
            s, j, _ = self.submit(photo=png(seed=13))
            self.assertEqual((s, j["error"]["code"]), (429, "TOO_MANY_JOBS"))
            self.assertEqual(self.submit(photo=png(seed=13), token="other-" + uuid.uuid4().hex)[0], 202)      # another user is not affected
        finally:
            mock_server.S.speed = 50.0

    def test_a_user_cannot_see_another_users_job(self):
        job = self.submit()[1]["job"]
        other = "other-" + uuid.uuid4().hex
        for path in ("/v1/jobs/" + job["job_id"], "/v1/jobs/" + job["job_id"] + "/video"):
            s, j, _ = self.call("GET", path, token=other)
            self.assertEqual((s, j["error"]["code"]), (404, "NOT_FOUND"), path)
        self.assertEqual(self.call("GET", "/v1/jobs", token=other)[1]["jobs"], [])

    def test_the_mock_never_stores_photos(self):
        here = os.path.dirname(os.path.abspath(__file__))
        before = sorted(os.listdir(here))
        marker = b"UNIQUE-PHOTO-MARKER-" + uuid.uuid4().hex.encode()
        self.submit(photo=png(seed=21) + marker)
        for j in mock_server.S.jobs.values():
            self.assertNotIn(marker, json.dumps(j, default=str).encode())
        self.assertEqual(sorted(os.listdir(here)), before)                                  # nothing was written to disk by the upload


class TestFailuresAndVideo(Base):
    def test_forced_outcomes_produce_failed_jobs_with_the_real_messages(self):
        for outcome, msg in (("no_face", "We couldn't find a clear face in your photo. Please try a front-facing photo with good light."),
                             ("service_error", "We couldn't create your video this time. Please try again in a little while.")):
            job = self.submit(photo=png(seed=hash(outcome) % 200), headers={"X-Mock-Outcome": outcome})[1]["job"]
            j = self.wait_state(job["job_id"], "failed")
            self.assertEqual((j["message"], j["can_retry"]), (msg, True))
            self.assertEqual(j["category"], "photo" if outcome == "no_face" else "service")
            self.assertIsNotNone(j["finished_at"])
            self.assertEqual(self.call("GET", "/v1/jobs/%s/video" % job["job_id"])[1]["error"]["code"], "JOB_NOT_COMPLETED")

    def test_no_face_2_and_a_bad_outcome_header(self):
        job = self.duo(headers={"X-Mock-Outcome": "no_face_2"})[1]["job"]
        self.assertIn("second photo", self.wait_state(job["job_id"], "failed")["message"])
        self.assertEqual(self.submit(headers={"X-Mock-Outcome": "explode"})[1]["error"]["code"], "INVALID_REQUEST")

    def test_the_video_link_exists_only_when_completed_and_the_media_is_an_mp4(self):
        mock_server.S.speed = 0.5
        try:
            job = self.submit(photo=png(seed=31))[1]["job"]
            s, j, _ = self.call("GET", "/v1/jobs/%s/video" % job["job_id"])
            self.assertEqual((s, j["error"]["code"]), (409, "JOB_NOT_COMPLETED"))
        finally:
            mock_server.S.speed = 50.0
        self.wait_state(job["job_id"], "completed")
        s, j, _ = self.call("GET", "/v1/jobs/%s/video" % job["job_id"])
        self.assertEqual(s, 200)
        self.assertEqual(j["content_type"], "video/mp4")
        self.assertGreater(j["expires_at"], time.time())
        path = "/" + j["download_url"].split("/", 3)[3]
        s, raw, h = self.call("GET", path, token=None)
        self.assertEqual((s, h["Content-Type"]), (200, "video/mp4"))
        self.assertEqual(raw[4:8], b"ftyp")


class TestFailingTestTemplates(Base):
    def test_a_job_on_a_test_template_always_fails_with_the_named_error(self):
        for tid, msg_part, cat, duo in (("mock_fail_no_face", "in your photo", "photo", False), ("mock_fail_duo", "second photo", "photo", True), ("mock_fail_service", "couldn't create your video", "service", False)):
            s, j, _ = self.duo(tid=tid) if duo else self.submit(tid, photo=png(seed=len(tid) * 7))
            self.assertEqual(s, 202, j)
            f = self.wait_state(j["job"]["job_id"], "failed")
            self.assertIn(msg_part, f["message"], tid)
            self.assertEqual(f["category"], cat)


class TestDuo(Base):
    def test_a_two_person_job_needs_two_different_photos_and_two_confirmations(self):
        s, j, _ = self.duo()
        self.assertEqual((s, j["job"]["template_id"]), (202, "mock_duo_1"))
        self.assertEqual(self.submit("mock_duo_1")[1]["error"]["code"], "INVALID_REQUEST")                                   # no second photo at all
        s, j, _ = self.submit("mock_duo_1", files={"photo": ("a.png", png(seed=41), "image/png"), "photo_2": ("b.png", png(seed=42), "image/png")})
        self.assertEqual(j["error"]["code"], "AGE_NOT_CONFIRMED")                                                            # photo_2 but no age_confirmed_2: the real service says AGE_NOT_CONFIRMED
        s, j, _ = self.duo(extra_fields={"age_confirmed_2": "false"}, files={"photo": ("a.png", png(seed=43), "image/png"), "photo_2": ("b.png", png(seed=44), "image/png")})
        self.assertEqual((s, j["error"]["code"]), (422, "AGE_NOT_CONFIRMED"))
        p = png(seed=45)
        s, j, _ = self.duo(files={"photo": ("a.png", p, "image/png"), "photo_2": ("b.png", p, "image/png")})
        self.assertEqual((s, j["error"]["code"]), (422, "SAME_PHOTO"))

    def test_swapping_the_two_photos_is_a_different_job(self):
        a, b = png(seed=51), png(seed=52)
        j1 = self.duo(files={"photo": ("a.png", a, "image/png"), "photo_2": ("b.png", b, "image/png")})[1]["job"]["job_id"]
        s, j, _ = self.duo(files={"photo": ("b.png", b, "image/png"), "photo_2": ("a.png", a, "image/png")})
        self.assertEqual(s, 202)
        self.assertNotEqual(j["job"]["job_id"], j1)


class TestHistoryAndReport(Base):
    def test_history_is_newest_first_per_user_and_paginates_with_a_cursor(self):
        mock_server.S.speed = 50.0
        ids = []
        for k in range(3):
            ids.append(self.submit(photo=png(seed=61 + k))[1]["job"]["job_id"])
            self.wait_state(ids[-1], "completed")                      # keeps the active-job cap out of the way
        s, j, _ = self.call("GET", "/v1/jobs?limit=2")
        self.assertEqual((s, [x["job_id"] for x in j["jobs"]]), (200, [ids[2], ids[1]]))
        self.assertEqual(j["next_cursor"], "2")
        s, j2, _ = self.call("GET", "/v1/jobs?limit=2&cursor=" + j["next_cursor"])
        self.assertEqual(([x["job_id"] for x in j2["jobs"]], j2["next_cursor"]), ([ids[0]], None))
        self.assertEqual(self.call("GET", "/v1/jobs?limit=abc")[1]["error"]["code"], "INVALID_REQUEST")

    def test_report_needs_a_reason_and_is_accepted_for_your_own_job(self):
        job = self.submit(photo=png(seed=71))[1]["job"]
        s, j, _ = self.call("POST", "/v1/jobs/%s/report" % job["job_id"], json.dumps({"reason": "looks wrong"}).encode(), {"Content-Type": "application/json"})
        self.assertEqual((s, j["status"]), (202, "received"))
        s, j, _ = self.call("POST", "/v1/jobs/%s/report" % job["job_id"], b"{}", {"Content-Type": "application/json"})
        self.assertEqual((s, j["error"]["code"]), (400, "INVALID_REQUEST"))
        self.assertEqual(self.call("POST", "/v1/jobs/%s/report" % job["job_id"], b'{"reason":"x"}', {"Content-Type": "application/json"}, token="o-" + uuid.uuid4().hex)[0], 404)


class TestDelete(Base):
    """DELETE /v1/jobs/{id} and DELETE /v1/jobs/{id}/video: same rules and messages as the real API (web/lib/service.ts); the cross-check against the real handlers is web/test/client_delete.test.ts."""
    STILL = "This video is still being created. Please try again when it has finished."

    def finished(self, seed):
        job = self.submit(photo=png(seed=seed))[1]["job"]
        self.wait_state(job["job_id"], "completed")
        return job["job_id"]

    def dele(self, jid, video=False, token="default", failure=None):
        return self.call("DELETE", "/v1/jobs/%s%s" % (jid, "/video" if video else ""), headers={"X-Mock-Delete-Failure": failure} if failure else None, token=token)

    def test_delete_job_is_204_with_no_body_and_the_job_is_gone_from_get_and_history(self):
        jid = self.finished(101)
        s, body, h = self.dele(jid)
        self.assertEqual((s, body), (204, b""))
        self.assertEqual(self.call("GET", "/v1/jobs/" + jid)[0], 404)
        self.assertEqual(self.call("GET", "/v1/jobs")[1]["jobs"], [])
        self.assertEqual(self.dele(jid)[0], 404)                                   # a repeat after success: the job no longer exists

    def test_delete_video_only_keeps_the_completed_job_and_makes_the_link_410(self):
        jid = self.finished(102)
        self.assertEqual(self.call("GET", "/v1/jobs/%s/video" % jid)[0], 200)
        self.assertEqual(self.dele(jid, video=True)[:2], (204, b""))
        s, j, _ = self.call("GET", "/v1/jobs/%s/video" % jid)
        self.assertEqual((s, j["error"]["code"], j["error"]["message"]), (410, "VIDEO_UNAVAILABLE", "This video is no longer available."))
        self.assertEqual(self.call("GET", "/v1/jobs/" + jid)[1]["state"], "completed")
        self.assertEqual([x["state"] for x in self.call("GET", "/v1/jobs")[1]["jobs"]], ["completed"])
        self.assertEqual(self.dele(jid, video=True)[0], 204)                       # idempotent
        self.assertEqual(self.dele(jid)[0], 204)                                   # the job can still be deleted

    def test_401_and_404_never_reveal_whether_the_job_exists(self):
        jid = self.finished(103)
        self.assertEqual(self.dele(jid, token=None)[0], 401)
        self.assertEqual(self.dele(jid, video=True, token=None)[0], 401)
        for video in (False, True):
            s, j, _ = self.dele(jid, video=video, token="o-" + uuid.uuid4().hex)
            self.assertEqual((s, j["error"]["code"], j["error"]["message"]), (404, "NOT_FOUND", "Job not found."))
            self.assertEqual(self.dele("a" * 24, video=video)[0], 404)
        self.assertEqual(self.call("GET", "/v1/jobs/" + jid)[0], 200)                # untouched

    def test_409_for_an_active_job_and_for_the_video_of_a_failed_job(self):
        mock_server.S.speed = 0.5
        try:
            jid = self.submit(photo=png(seed=104))[1]["job"]["job_id"]
            for video in (False, True):
                s, j, _ = self.dele(jid, video=video)
                self.assertEqual((s, j["error"]["code"], j["error"]["message"]), (409, "JOB_NOT_COMPLETED", self.STILL))
        finally:
            mock_server.S.speed = 50.0
        failed = self.submit(tid="mock_fail_no_face", photo=png(seed=105))[1]["job"]["job_id"]
        self.wait_state(failed, "failed")
        s, j, _ = self.dele(failed, video=True)
        self.assertEqual((s, j["error"]["message"]), (409, "This job failed; there is no video."))
        self.assertEqual(self.dele(failed)[0], 204)                                 # a failed job can be deleted

    def test_503_storage_failure_deletes_nothing_and_database_failure_leaves_the_job_listed_with_a_gone_video(self):
        jid = self.finished(106)
        for video in (False, True):
            s, j, _ = self.dele(jid, video=video, failure="storage")
            self.assertEqual((s, j["error"]["code"], j["error"]["category"]), (503, "SERVICE_UNAVAILABLE", "service"))
        self.assertEqual(self.call("GET", "/v1/jobs/%s/video" % jid)[0], 200)        # nothing was deleted
        self.assertEqual(self.dele(jid, video=True, failure="database")[0], 204)      # the real video delete writes nothing to the database
        jid2 = self.finished(107)
        self.assertEqual(self.dele(jid2, failure="database")[0], 503)
        self.assertEqual(self.call("GET", "/v1/jobs/%s/video" % jid2)[0], 410)       # the video went first
        self.assertEqual(self.call("GET", "/v1/jobs/" + jid2)[1]["state"], "completed")   # the job is still listed
        self.assertEqual(self.dele(jid2)[0], 204)                                      # a retry finishes it
        self.assertEqual(self.dele(jid, failure="nonsense")[1]["error"]["code"], "INVALID_REQUEST")

    def test_users_cannot_delete_each_others_jobs_and_deleting_one_leaves_the_rest(self):
        a, b = self.finished(108), self.finished(109)
        self.assertEqual(self.dele(a)[0], 204)
        self.assertEqual([x["job_id"] for x in self.call("GET", "/v1/jobs")[1]["jobs"]], [b])

    def test_delete_all_my_videos_same_rules_as_the_real_api(self):
        a, b = self.finished(111), self.finished(112)
        tok2 = "o-" + uuid.uuid4().hex
        other = self.submit(photo=png(seed=113), token=tok2)[1]["job"]["job_id"]
        self.assertEqual(self.call("DELETE", "/v1/jobs", token=None)[0], 401)
        s, j, _ = self.call("DELETE", "/v1/jobs", headers={"X-Mock-Delete-Failure": "storage"})
        self.assertEqual((s, j["error"]["code"]), (503, "SERVICE_UNAVAILABLE"))
        self.assertEqual(len(self.call("GET", "/v1/jobs")[1]["jobs"]), 2)               # nothing deleted
        s, j, _ = self.call("DELETE", "/v1/jobs", headers={"X-Mock-Delete-Failure": "database"})
        self.assertEqual(s, 503)
        self.assertEqual(self.call("GET", "/v1/jobs/%s/video" % [x for x in (a, b) if self.call("GET", "/v1/jobs/%s/video" % x)[0] == 410][0])[0], 410)   # the first job's video went, the job stays
        self.assertEqual(self.call("DELETE", "/v1/jobs", headers={"X-Mock-Delete-Failure": "nonsense"})[1]["error"]["code"], "INVALID_REQUEST")
        s, j, _ = self.call("DELETE", "/v1/jobs")
        self.assertEqual((s, j), (200, {"deleted": 2, "remaining": False}))
        self.assertEqual(self.call("GET", "/v1/jobs")[1]["jobs"], [])
        self.assertEqual(self.call("DELETE", "/v1/jobs")[1], {"deleted": 0, "remaining": False})
        self.assertEqual(self.call("GET", "/v1/jobs/" + other, token=tok2)[0], 200)        # another user's job is untouched

    def test_delete_all_is_refused_while_a_job_is_running_and_deletes_nothing(self):
        done = self.finished(114)
        mock_server.S.speed = 0.5
        try:
            self.submit(photo=png(seed=115))
            s, j, _ = self.call("DELETE", "/v1/jobs")
            self.assertEqual((s, j["error"]["code"], j["error"]["message"]), (409, "JOB_NOT_COMPLETED", self.STILL))
        finally:
            mock_server.S.speed = 50.0
        self.assertEqual(self.call("GET", "/v1/jobs/%s/video" % done)[0], 200)

    def test_retention_mode_announces_video_expires_at_and_the_link_answers_410_afterwards(self):
        mock_server.S.retention = 1.0
        try:
            jid = self.finished(116)
            j = self.call("GET", "/v1/jobs/" + jid)[1]
            self.assertAlmostEqual(j["video_expires_at"], j["finished_at"] + 1.0, places=3)
            self.assertEqual(self.call("GET", "/v1/jobs/%s/video" % jid)[0], 200)
            time.sleep(1.3)
            s, body, _ = self.call("GET", "/v1/jobs/%s/video" % jid)
            self.assertEqual((s, body["error"]["code"]), (410, "VIDEO_UNAVAILABLE"))
        finally:
            mock_server.S.retention = 0.0
        self.assertNotIn("video_expires_at", self.call("GET", "/v1/jobs/" + self.finished(117))[1])           # off by default

    def test_cors_preflight_allows_delete(self):
        s, _, h = self.call("OPTIONS", "/v1/jobs/" + "a" * 24)
        self.assertEqual((s, h["Access-Control-Allow-Methods"]), (204, "GET, POST, DELETE, OPTIONS"))


REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
try:
    sys.path.insert(0, REPO)
    from worker import errors as real_errors, config as real_config, jobs as real_jobs   # only present inside the full repo
    HAVE_WORKER = True
except Exception:                                                                       # the package handed to a developer may not include the worker code
    HAVE_WORKER = False


@unittest.skipUnless(HAVE_WORKER, "worker code not available (package copied outside the repo)")
class TestFidelityWithRealWorker(unittest.TestCase):
    """The mock must not drift from the IMPLEMENTED worker: messages, categories, limits and the job-view fields."""

    def test_every_mock_message_and_category_equals_the_real_one(self):
        worker_codes = {c.value for c in real_errors.Code}
        for code, (msg, cat) in mock_server.USER_SAFE.items():
            if code not in worker_codes:
                continue                                              # HTTP-layer codes (UNAUTHENTICATED ...) are checked against web/lib/errors.ts by the web tests
            c = real_errors.Code(code)
            self.assertEqual((msg, cat), (real_errors.user_message(c), real_errors.category(c)), code)

    def test_limits_equal_the_real_limits(self):
        L = real_config.Limits()
        self.assertEqual((mock_server.MAX_IMAGE_BYTES, mock_server.MIN_SIDE, mock_server.MAX_SIDE, mock_server.MAX_ACTIVE_PER_USER),
                         (L.max_image_bytes, L.min_side_px, L.max_side_px, L.max_active_per_user))

    def test_the_job_view_has_the_same_fields_and_messages_as_public_view(self):
        base = {"id": "a" * 24, "template_id": "t", "progress": 0, "created_at": 1.0, "finished_at": None, "error_code": None}
        for state, extra in (("queued", {}), ("processing", {"progress": 40}), ("completed", {"progress": 100, "finished_at": 2.0}), ("failed", {"error_code": "NO_FACE", "finished_at": 2.0})):
            real = real_jobs.public_view(dict(base, state=state, **extra))
            S = mock_server.State(); S.speed = 1.0
            now = time.time()
            age = {"queued": 0, "processing": 5, "completed": 20, "failed": 20}[state]
            j = {"id": "a" * 24, "template_id": "t", "created_at": now - age, "outcome": "no_face" if state == "failed" else "success"}
            mine = S.view(j)
            self.assertEqual(set(mine), set(real), state)
            self.assertEqual(mine["message"], real["message"], state)
            if state == "failed":
                self.assertEqual((mine["category"], mine["can_retry"]), (real["category"], real["can_retry"]))


if __name__ == "__main__":
    unittest.main()
