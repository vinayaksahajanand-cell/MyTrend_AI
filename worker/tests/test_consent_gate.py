"""ConsentGate (production declaration check) and its place in Worker: single person, duo, missing confirmations, photo-hash mismatch, unknown wording."""
import hashlib
import os
import tempfile
import unittest

from worker.consent import ConsentGate
from worker.errors import Code, JobError


def rec(slot, data, wording="approved-v1", adult=True, rights=True):
    return {"slot": slot, "photo_sha256": hashlib.sha256(data).hexdigest(), "adult_confirmed": adult, "rights_confirmed": rights, "wording_version": wording}


class GateTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory(); self.addCleanup(self.d.cleanup)

    def photo(self, name, data):
        p = os.path.join(self.d.name, name)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def gate(self, records, wording=("approved-v1",)):
        return ConsentGate(lambda jid: records, wording)

    def refused(self, gate, paths):
        with self.assertRaises(JobError) as cm:
            gate.check("a" * 24, paths)
        self.assertEqual(cm.exception.code, Code.CONSENT_NOT_CONFIRMED)

    def test_single_person_matching_record_passes(self):
        self.gate([rec(1, b"one")]).check("a" * 24, [self.photo("a", b"one")])

    def test_duo_both_records_pass_and_order_matters(self):
        a, b = self.photo("a", b"one"), self.photo("b", b"two")
        g = self.gate([rec(1, b"one"), rec(2, b"two")])
        g.check("a" * 24, [a, b])
        self.refused(g, [b, a])                                           # photos swapped between slots: hashes no longer match

    def test_missing_records(self):
        self.refused(self.gate([]), [self.photo("a", b"one")])
        self.refused(self.gate([rec(1, b"one")]), [self.photo("a", b"one"), self.photo("b", b"two")])   # duo with only one record
        self.refused(self.gate([rec(1, b"one"), rec(2, b"two")]), [self.photo("a", b"one")])           # solo job with a stray extra record

    def test_unconfirmed_flags(self):
        self.refused(self.gate([rec(1, b"one", adult=False)]), [self.photo("a", b"one")])
        self.refused(self.gate([rec(1, b"one", rights=False)]), [self.photo("a", b"one")])
        a, b = self.photo("a", b"one"), self.photo("b", b"two")
        self.refused(self.gate([rec(1, b"one"), rec(2, b"two", rights=False)]), [a, b])

    def test_photo_hash_mismatch(self):
        self.refused(self.gate([rec(1, b"one")]), [self.photo("a", b"different bytes")])

    def test_unknown_wording_version(self):
        self.refused(self.gate([rec(1, b"one", wording="old-v0")]), [self.photo("a", b"one")])

    def test_needs_an_accepted_wording(self):
        with self.assertRaises(ValueError):
            ConsentGate(lambda j: [], [])


if __name__ == "__main__":
    unittest.main()
