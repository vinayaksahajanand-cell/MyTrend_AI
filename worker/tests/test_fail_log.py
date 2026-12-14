"""The worker's `job failed` log line carries the failure CODE in the message (the platform log hides extra fields), and never the free-text detail (paths, hosts)."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from worker.core import Worker  # noqa: E402
from worker.errors import Code  # noqa: E402


class TestFailLog(unittest.TestCase):
    def _fail(self, code, detail, reason=""):
        w = Worker.__new__(Worker)                     # only _fail is exercised
        w.store = mock.Mock()
        w.store.fail.return_value = "failed"
        with self.assertLogs("worker", level="INFO") as cm:
            w._fail("a" * 24, "w1", code, detail, reason)
        return cm.records[0].getMessage()

    def test_message_has_code_and_state(self):
        self.assertEqual(self._fail(Code.RUNNER_FAILED, "x"), "job failed code=RUNNER_FAILED result=failed")
        self.assertEqual(self._fail(Code.STORAGE_ERROR, ""), "job failed code=STORAGE_ERROR result=failed")

    def test_detail_never_reaches_the_log_message(self):
        msg = self._fail(Code.INTERNAL, "boom in /secret/internal/path on host gpu-node-7")
        self.assertNotIn("/secret", msg)
        self.assertNotIn("gpu-node-7", msg)

    def test_a_safe_reason_is_added_and_anything_else_is_stripped(self):
        msg = self._fail(Code.OUTPUT_INVALID, "detail with /secret/path", "unswapped 17 of 243 frames (7.0%), longest run 17 from frame 98")
        self.assertEqual(msg, "job failed code=OUTPUT_INVALID result=failed reason=unswapped 17 of 243 frames (7.0%), longest run 17 from frame 98")
        self.assertNotIn("/secret", msg)
        # even if a caller passed something unsafe, the characters that make up a path, URL, quote or newline are dropped and the length is capped
        dirty = self._fail(Code.OUTPUT_INVALID, "x", 'see C:\\Users\\me\\f.mp4 "http://host:1/x"\nsecond line')
        for ch in ("\\", "\n", '"', "http:", "@", "&", "$"):
            self.assertNotIn(ch, dirty)
        self.assertLessEqual(len(self._fail(Code.OUTPUT_INVALID, "x", "a" * 1000)), len("job failed code=OUTPUT_INVALID result=failed reason=") + 240)

    def test_no_reason_means_the_old_message(self):
        self.assertEqual(self._fail(Code.OUTPUT_INVALID, "x", ""), "job failed code=OUTPUT_INVALID result=failed")


if __name__ == "__main__":
    unittest.main()
