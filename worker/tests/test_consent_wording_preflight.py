"""The deployment preflight that compares the API's CONSENT_WORDING_VERSION with the worker's CONSENT_WORDING_VERSIONS."""
import contextlib
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "scripts"))
import consent_wording_preflight as pf  # noqa: E402


def run(api_text, worker_text):
    with tempfile.TemporaryDirectory() as d:
        a, w = os.path.join(d, "api.env"), os.path.join(d, "worker.env")
        open(a, "w", encoding="utf-8").write(api_text)
        open(w, "w", encoding="utf-8").write(worker_text)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = pf.main(["--api-env", a, "--worker-env", w])
        return rc, out.getvalue()


class TestPreflight(unittest.TestCase):
    def test_matching_single_value_passes(self):
        self.assertEqual(run("CONSENT_WORDING_VERSION=w1\n", "CONSENT_WORDING_VERSIONS=w1\n")[0], 0)

    def test_api_id_inside_a_worker_list_passes(self):
        self.assertEqual(run('CONSENT_WORDING_VERSION="w2"\n', "CONSENT_WORDING_VERSIONS=w1, w2 ,w3\n")[0], 0)

    def test_mismatch_fails_and_says_why(self):
        rc, out = run("CONSENT_WORDING_VERSION=w9\n", "CONSENT_WORDING_VERSIONS=w1,w2\n")
        self.assertEqual(rc, 1)
        self.assertIn("not in the worker", out)

    def test_missing_or_empty_on_either_side_fails(self):
        self.assertEqual(run("", "CONSENT_WORDING_VERSIONS=w1\n")[0], 1)
        self.assertEqual(run("CONSENT_WORDING_VERSION=w1\n", "")[0], 1)
        self.assertEqual(run("CONSENT_WORDING_VERSION=w1\n", "CONSENT_WORDING_VERSIONS= , \n")[0], 1)

    def test_invalid_ids_and_placeholders_fail(self):
        self.assertEqual(run("CONSENT_WORDING_VERSION=bad id!\n", "CONSENT_WORDING_VERSIONS=w1\n")[0], 1)
        self.assertEqual(run("CONSENT_WORDING_VERSION=w1\n", "CONSENT_WORDING_VERSIONS=w1,bad/id\n")[0], 1)
        self.assertEqual(run("CONSENT_WORDING_VERSION=<approved-wording-id>\n", "CONSENT_WORDING_VERSIONS=w1\n")[0], 1)

    def test_comment_lines_are_ignored_and_it_is_case_sensitive(self):
        self.assertEqual(run("# CONSENT_WORDING_VERSION=w1\n", "CONSENT_WORDING_VERSIONS=w1\n")[0], 1)
        self.assertEqual(run("CONSENT_WORDING_VERSION=W1\n", "CONSENT_WORDING_VERSIONS=w1\n")[0], 1)

    def test_unreadable_file_is_a_usage_error_and_prints_no_other_setting(self):
        with tempfile.TemporaryDirectory() as d:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = pf.main(["--api-env", os.path.join(d, "none.env"), "--worker-env", os.path.join(d, "none2.env")])
            self.assertEqual(rc, 2)
        rc, out = run("CONSENT_WORDING_VERSION=w9\nAUTH_JWT_SECRET=SUPERSECRETVALUE\n", "CONSENT_WORDING_VERSIONS=w1\nRUNPOD_API_KEY=KEYVALUE123\n")
        self.assertNotIn("SUPERSECRETVALUE", out)
        self.assertNotIn("KEYVALUE123", out)


if __name__ == "__main__":
    unittest.main()
