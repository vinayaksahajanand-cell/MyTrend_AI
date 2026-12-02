"""Dry run of scripts/r2_roundtrip.py against the LOCAL fake S3 server (no real R2, no network beyond 127.0.0.1)."""
import importlib.util
import os
import threading
import unittest
from unittest import mock

from worker.storage import StorageError
from worker.storage_s3 import S3Storage
from worker.tests.test_s3 import AK, BUCKET, SK, FakeS3
from worker.validation import sniff_image

SPEC = importlib.util.spec_from_file_location("r2_roundtrip", os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "r2_roundtrip.py"))
rt = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(rt)


class RoundTripCase(unittest.TestCase):
    def setUp(self):
        self.srv = FakeS3()
        self.th = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.th.start()
        self.addCleanup(self.stop)
        self.port = self.srv.server_address[1]
        self.lines = []

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.th.join(5)

    def env(self, **over):
        e = {"S3_ENDPOINT": "http://127.0.0.1:%d" % self.port, "S3_BUCKET": BUCKET, "S3_ACCESS_KEY_ID": AK, "S3_SECRET_ACCESS_KEY": SK}
        e.update(over)
        return e

    def run_main(self, probe=lambda url: 403, **over):
        return rt.main(self.env(**over), probe, self.lines.append)


class TestRoundTrip(RoundTripCase):
    def test_all_checks_pass_against_a_correct_private_bucket_and_nothing_is_left_behind(self):
        self.assertEqual(self.run_main(), 0)
        text = "\n".join(self.lines)
        self.assertEqual(sum(1 for l in self.lines if l.startswith("PASS  ")), 10)
        self.assertNotIn("FAIL", text)
        self.assertIn("ALL CHECKS PASSED", text)
        self.assertEqual(self.srv.objects, {})

    def test_credentials_and_the_endpoint_are_never_printed(self):
        self.run_main()
        text = "\n".join(self.lines)
        for secret in (SK, AK, str(self.port), "127.0.0.1"):
            self.assertNotIn(secret, text)

    def test_a_public_bucket_is_reported_and_fails_the_run(self):
        self.assertEqual(self.run_main(probe=lambda url: 200), 1)
        text = "\n".join(self.lines)
        self.assertIn("BUCKET_IS_PUBLIC", text)
        self.assertIn("SOME CHECKS FAILED", text)
        self.assertEqual(self.srv.objects, {})                              # still cleaned up

    def test_no_answer_to_the_unauthenticated_probe_is_a_failure_not_a_pass(self):
        self.assertEqual(self.run_main(probe=lambda url: None), 1)
        self.assertIn("no_response", "\n".join(self.lines))

    def test_wrong_credentials_stop_early_with_fixed_words_and_leave_nothing(self):
        self.assertEqual(self.run_main(S3_SECRET_ACCESS_KEY="wrong-secret"), 1)
        text = "\n".join(self.lines)
        self.assertNotIn("wrong-secret", text)
        self.assertIn("storage_error", text)
        self.assertEqual(self.srv.objects, {})

    def test_a_server_that_accepts_a_wrong_secret_is_detected(self):
        with mock.patch.object(S3Storage, "exists", lambda self_, key: True):
            self.assertEqual(self.run_main(), 1)
        self.assertIn("accepted_wrong_secret", "\n".join(self.lines))

    def test_a_failure_in_the_middle_still_deletes_what_was_created(self):
        real = S3Storage.get_file
        calls = []

        def flaky(self_, key, dest):
            calls.append(key)
            if len(calls) == 1:
                raise StorageError("boom")
            return real(self_, key, dest)
        with mock.patch.object(S3Storage, "get_file", flaky):
            self.assertEqual(self.run_main(), 1)
        self.assertEqual(self.srv.objects, {})

    def test_leftover_objects_are_reported_as_a_failure(self):
        def cannot_delete(self_, key):
            raise StorageError("denied")
        with mock.patch.object(S3Storage, "delete", cannot_delete):
            self.assertEqual(self.run_main(), 1)
        self.assertIn("objects_left_behind", "\n".join(self.lines))
        self.assertTrue(self.srv.objects)                                   # they really are still there: the owner must delete them by hand

    def test_missing_configuration_names_the_variables_only(self):
        self.assertEqual(rt.main({"S3_BUCKET": BUCKET, "S3_ACCESS_KEY_ID": AK}, lambda u: 403, self.lines.append), 2)
        text = "\n".join(self.lines)
        self.assertIn("S3_ENDPOINT", text)
        self.assertIn("S3_SECRET_ACCESS_KEY", text)
        self.assertNotIn(AK, text)

    def test_only_synthetic_non_image_bytes_are_ever_uploaded(self):
        seen = []
        real = S3Storage.put_bytes

        def spy(self_, key, data):
            seen.append(bytes(data))
            return real(self_, key, data)
        with mock.patch.object(S3Storage, "put_bytes", spy):
            self.run_main()
        self.assertTrue(seen)
        for data in seen:
            self.assertTrue(data.startswith(b"MYTREND-R2-ROUNDTRIP-SYNTHETIC-NOT-AN-IMAGE:"))
            with self.assertRaises(Exception):
                sniff_image(data)

    def test_the_unauthenticated_probe_sends_no_credentials(self):
        urls = []
        self.run_main(probe=lambda url: (urls.append(url), 403)[1])
        self.assertEqual(len(urls), 1)
        self.assertTrue(urls[0].startswith("http://127.0.0.1:%d/%s/uploads/" % (self.port, BUCKET)))
        self.assertNotIn("Signature", urls[0])
        self.assertNotIn(SK, urls[0])
        # the real probe really is unsigned: the fake server counts it as denied
        before = self.srv.denied
        status = rt.public_status(urls[0])
        self.assertEqual(status, 403)
        self.assertEqual(self.srv.denied, before + 1)


if __name__ == "__main__":
    unittest.main()
