"""Pod runtime in DECLARATION mode (CONSENT_WORDING_VERSIONS set): the owner allowlist of CLAUDE.md is not used; every photo needs its stored declaration (18+ AND own face / permission),
checked by the ConsentGate BEFORE any Pod contact. The allowlist in these tests is EXPIRED (empty), so a render can only happen through a matching declaration."""
import hashlib
import os
import sqlite3
import time
import unittest

from worker.tests import test_remote_pod as base      # the module, not its classes: unittest must not collect (and re-run) the inherited tests here


class TestDeclarationMode(base.TestThroughTheCore):
    WORDING = "pod-test-v1"

    def setUp(self):
        super().setUp()                                        # inherited fixtures build a runtime in allowlist mode first; it is replaced below
        self.rt.c.store.close()
        with open(self.md, "w", encoding="utf-8") as fh:
            fh.write("# x\n\n## Source-image allowlist: three-source sharpness test (2026-11-28)\n\n`SRCIMG_STATUS=EXPIRED`\n")
        self.env["CONSENT_WORDING_VERSIONS"] = self.WORDING
        self.rt = self.build()
        r = self.rt.c.worker.runner
        r.check_timeout_s, r.download_reserve_s, r.margin_s = 5.0, 3.0, 3.0
        r.poll_s = 0.15
        r.sleep = lambda s: time.sleep(0.05)
        self.rt.c.models.ttl_s = 0.0

    def declare(self, job_id, slot, photo, adult=1, rights=1, wording=None):
        con = sqlite3.connect(self.env["JOBS_DB_PATH"])
        try:
            con.execute("INSERT INTO photo_consent (job_id, slot, user_id, photo_sha256, adult_confirmed, rights_confirmed, wording_version, attested_at) VALUES (?,?,?,?,?,?,?,?)",
                        (job_id, slot, "u", hashlib.sha256(photo).hexdigest(), adult, rights, wording or self.WORDING, time.time()))
            con.commit()
        finally:
            con.close()

    def test_the_consent_gate_is_built_and_required(self):
        self.assertIsNotNone(self.rt.c.worker.consent_gate)

    def test_a_photo_with_a_matching_declaration_renders_although_it_is_not_on_any_allowlist(self):
        photo = self.make_jpeg(800, 1000, seed=123)
        r = self.svc.submit("u1", "tpl_x", photo, True)
        self.declare(r.job_id, 1, photo)
        res = self.go(r.job_id)
        self.assertEqual((res["state"], res["output_ready"]), ("completed", True))
        self.assertEqual(self.uploads(), [])

    def test_no_declaration_means_no_render_and_the_photo_never_leaves_the_computer(self):
        photo = self.make_jpeg(800, 1000, seed=124)
        r = self.svc.submit("u2", "tpl_x", photo, True)
        res = self.go(r.job_id)
        self.assertEqual((res["state"], res["code"]), ("failed", "CONSENT_NOT_CONFIRMED"))
        self.assertNotIn("receive", self.ch.calls)               # the Pod readiness check may run, but the photo never leaves this computer
        self.assertEqual(self.uploads(), [])

    def test_a_declaration_for_a_different_photo_is_refused(self):
        photo, other = self.make_jpeg(800, 1000, seed=125), self.make_jpeg(800, 1000, seed=126)
        r = self.svc.submit("u3", "tpl_x", photo, True)
        self.declare(r.job_id, 1, other)                       # recorded for another file: the hash does not match
        res = self.go(r.job_id)
        self.assertEqual((res["state"], res["code"]), ("failed", "CONSENT_NOT_CONFIRMED"))
        self.assertNotIn("receive", self.ch.calls)               # the Pod readiness check may run, but the photo never leaves this computer

    def test_an_unknown_wording_version_is_refused(self):
        photo = self.make_jpeg(800, 1000, seed=127)
        r = self.svc.submit("u4", "tpl_x", photo, True)
        self.declare(r.job_id, 1, photo, wording="some-other-text")
        res = self.go(r.job_id)
        self.assertEqual((res["state"], res["code"]), ("failed", "CONSENT_NOT_CONFIRMED"))
        self.assertNotIn("receive", self.ch.calls)               # the Pod readiness check may run, but the photo never leaves this computer

    def test_a_two_person_job_needs_both_declarations(self):
        a, b = self.make_jpeg(800, 1000, seed=128), self.make_jpeg(800, 1000, seed=129)
        r = self.svc.submit("u5", "tpl_duo", a, True, b, True)
        self.declare(r.job_id, 1, a)                           # the second person never declared
        res = self.go(r.job_id)
        self.assertEqual((res["state"], res["code"]), ("failed", "CONSENT_NOT_CONFIRMED"))
        self.assertNotIn("receive", self.ch.calls)               # the Pod readiness check may run, but the photo never leaves this computer

    def test_the_store_refuses_a_declaration_that_is_a_no(self):
        r = self.svc.submit("u6", "tpl_x", self.make_jpeg(800, 1000, seed=130), True)
        with self.assertRaises(sqlite3.IntegrityError):
            self.declare(r.job_id, 1, b"x", rights=0)

    def test_without_wording_ids_the_allowlist_still_decides(self):
        del self.env["CONSENT_WORDING_VERSIONS"]
        self.rt.c.store.close()
        self.rt = self.build()
        self.assertIsNone(self.rt.c.worker.consent_gate)
        other = self.make_jpeg(800, 1000, seed=131)
        r = self.svc.submit("u7", "tpl_x", other, True)
        res = self.go(r.job_id)
        self.assertEqual((res["state"], res["code"]), ("failed", "INTERNAL"))      # EXPIRED allowlist refuses every photo, as before
        self.assertNotIn("receive", self.ch.calls)


# the inherited allowlist-mode tests do not apply to declaration mode (they have no declarations): they run in test_remote_pod itself
for _name in [n for n in dir(base.TestThroughTheCore) if n.startswith("test_") and n not in TestDeclarationMode.__dict__]:
    setattr(TestDeclarationMode, _name, None)
del _name

if __name__ == "__main__":
    unittest.main()
