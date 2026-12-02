"""Guard for the web API's port of the worker rules: web/test/fixtures/parity.json holds what THIS worker code answers (error messages and categories, image validation outcomes,
idempotency keys, the public job view). The TypeScript API must reproduce it (web/test/parity.test.ts). If someone changes a rule here and forgets the web port, this test fails and says
how to refresh the fixture; the web test then shows exactly what the TypeScript side must change."""
import os
import sys
import unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))


class TestParityFixturesAreCurrent(unittest.TestCase):
    def test_the_fixture_file_is_exactly_what_the_worker_code_produces_now(self):
        sys.path.insert(0, os.path.join(REPO, "scripts"))
        try:
            import gen_web_parity_fixtures as gen
        finally:
            sys.path.pop(0)
        with open(gen.OUT, encoding="utf-8") as fh:
            on_disk = fh.read()
        self.assertEqual(on_disk, gen.render(),
                         "web/test/fixtures/parity.json is stale: a worker rule changed. Run `py -3.12 -I scripts/gen_web_parity_fixtures.py`, then `npm test` in web/ and port the change to web/lib.")

    def test_every_worker_error_code_is_in_the_fixture(self):
        import json
        from worker.errors import Code
        sys.path.insert(0, os.path.join(REPO, "scripts"))
        try:
            import gen_web_parity_fixtures as gen
        finally:
            sys.path.pop(0)
        with open(gen.OUT, encoding="utf-8") as fh:
            fx = json.load(fh)
        self.assertEqual(sorted(fx["errors"]), sorted(c.value for c in Code))


if __name__ == "__main__":
    unittest.main()
