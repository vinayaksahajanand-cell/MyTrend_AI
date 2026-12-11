"""The worker's `job failed` log line carries the failure CODE in the message (the platform log hides extra fields), and never the free-text detail (paths, hosts)."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from worker.core import Worker  # noqa: E402
from worker.errors import Code  # noqa: E402


class TestFailLog(unittest.TestCase):
    def _fail(self, code, detail):
        w = Worker.__new__(Worker)                     # only _fail is exercised
        w.store = mock.Mock()
        w.store.fail.return_value = "failed"
        with self.assertLogs("worker", level="INFO") as cm:
            w._fail("a" * 24, "w1", code, detail)
        return cm.records[0].getMessage()

    def test_message_has_code_and_state(self):
        self.assertEqual(self._fail(Code.RUNNER_FAILED, "x"), "job failed code=RUNNER_FAILED result=failed")
        self.assertEqual(self._fail(Code.STORAGE_ERROR, ""), "job failed code=STORAGE_ERROR result=failed")

    def test_detail_never_reaches_the_log_message(self):
        msg = self._fail(Code.INTERNAL, "boom in /secret/internal/path on host gpu-node-7")
        self.assertNotIn("/secret", msg)
        self.assertNotIn("gpu-node-7", msg)


if __name__ == "__main__":
    unittest.main()
