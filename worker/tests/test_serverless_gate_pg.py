"""A Serverless worker with the PostgreSQL GPU claim gate ENABLED (the production setting) and NO persistent-Pod controller (no gpu_session row exists), against the throwaway PostgreSQL 16
(scripts/run_pg_tests.py: migrations 001..015 applied). Proves: a valid worker claims and completes a job; duplicate delivery renders once; a worker that dies mid-job is recovered and the job
is finished by another worker; the retry limit still ends in WORKER_LOST. (That the gate blocks while a Pod controller drains or is not ready is covered by test_gpu_claim_gate_pg.) No network, no RunPod, no GPU."""
import json
import os
import shutil
import tempfile
import time
import unittest

from worker.service import JobService
from worker.storage import LocalStorage
from worker.tests.helpers import make_jpeg
from worker.tests.pg_common import LIM, build_runtime, jid, make_registry
from worker.tests.test_store_pg import ADMIN, WORKER, admin, result, spawn

OFF = "needs the throwaway PostgreSQL (scripts/run_pg_tests.py)"
GATE = {"MYTREND_TEST_CLAIM_GATE": "1"}


@unittest.skipUnless(ADMIN and WORKER, OFF)
class TestServerlessWithClaimGate(unittest.TestCase):
    def setUp(self):
        from worker.store_pg import PostgresJobStore
        self.adm = admin(); self.addCleanup(self.adm.close)
        self.adm.execute("TRUNCATE public.jobs")
        self.adm.execute("TRUNCATE public.gpu_start_attempt, public.gpu_action, public.gpu_event, public.gpu_session, public.gpu_limits RESTART IDENTITY CASCADE")
        self.adm.execute("UPDATE public.gpu_claim_gate SET holder = NULL, fencing_token = 0, blocked_until = NULL")        # NO persistent-Pod controller state at all
        self.store = PostgresJobStore(WORKER, LIM, claim_gate=True); self.addCleanup(self.store.close)
        self.tmp = tempfile.mkdtemp(prefix="sls_gate_"); self.addCleanup(shutil.rmtree, self.tmp, True)
        self.sdir = os.path.join(self.tmp, "storage"); self.storage = LocalStorage(self.sdir)

    def row(self, job):
        r = self.adm.execute("SELECT state, attempts, error_code, output_key, worker_id FROM public.jobs WHERE id = %s", (job,)).fetchone()
        return tuple(r.values())

    def submit(self, n=1):
        return JobService(self.store, self.storage, make_registry(self.tmp), LIM).submit("u%d" % n, "t_occ", make_jpeg(800, 1000, seed=n), True).job_id

    def test_there_is_no_controller_state_and_the_gate_says_not_blocked(self):
        self.assertEqual(self.adm.execute("SELECT count(*) AS n FROM public.gpu_session").fetchone()["n"], 0)
        self.assertFalse(self.adm.execute("SELECT public.gpu_claims_blocked() AS b").fetchone()["b"])

    def test_a_gated_serverless_worker_claims_and_completes_a_job_through_the_handler(self):
        job = self.submit(); log = os.path.join(self.tmp, "r.log")
        rt, _s, _r = build_runtime(self.store, self.sdir, os.path.join(self.tmp, "rt"), log)
        out = rt.handle({"id": "e1", "input": {"job_id": job}})
        self.assertEqual((out["state"], out["progress"], out["attempts"], out["output_ready"]), ("completed", 100, 1, True))
        r = self.row(job); self.assertEqual((r[0], r[1], r[3]), ("completed", 1, "outputs/%s.mp4" % job))
        self.assertEqual(self.storage.list_keys("uploads"), [])                                          # photo deleted after the job
        self.assertEqual([k for k, _ in self.storage.list_keys("outputs")], ["outputs/%s.mp4" % job])

    def test_duplicate_delivery_with_the_gate_renders_once_in_process_and_across_two_processes(self):
        job = self.submit(); log = os.path.join(self.tmp, "renders.log")
        ev = json.dumps({"id": "x", "input": {"job_id": job}}); start = time.time() + 4
        procs = [spawn("handle", ev, self.sdir, os.path.join(self.tmp, "r%d" % i), log, 2.0, 0, start, env_extra=GATE) for i in range(2)]
        got = [result(p) for p in procs]
        self.assertEqual(sorted(g["state"] for g in got), ["completed", "processing"])
        later = result(spawn("handle", ev, self.sdir, os.path.join(self.tmp, "r3"), log, 0, 0, 0, env_extra=GATE))
        self.assertEqual((later["state"], later["duplicate"]), ("completed", True))
        with open(log) as fh:
            self.assertEqual(len(fh.read().splitlines()), 1)                                             # exactly ONE render for three deliveries
        self.assertEqual(self.row(job)[:2], ("completed", 1))

    def test_a_worker_killed_mid_job_is_recovered_and_another_gated_worker_finishes_it(self):
        job = self.submit(); log = os.path.join(self.tmp, "renders.log"); ev = json.dumps({"id": "x", "input": {"job_id": job}})
        dead = spawn("handle", ev, self.sdir, os.path.join(self.tmp, "rA"), log, 0, 1, 0, env_extra=GATE)       # hang=1: the render never finishes
        self.addCleanup(lambda: (dead.kill(), dead.communicate()))
        end = time.time() + 40
        while time.time() < end and not (self.row(job)[0] == "processing" and os.path.exists(log)):
            time.sleep(0.1)
        self.assertEqual(self.row(job)[0], "processing")
        dead.kill(); dead.communicate()
        self.assertEqual(len(self.storage.list_keys("uploads")), 1)                                      # the photo is kept for the retry
        time.sleep(2.6)                                                                                  # the dead worker's lease lapses
        res = result(spawn("handle", ev, self.sdir, os.path.join(self.tmp, "rB"), log, 0, 0, 0, env_extra=GATE))
        self.assertEqual((res["state"], res["attempts"]), ("completed", 2))
        self.assertEqual(self.row(job)[:2], ("completed", 2))

    def test_the_retry_limit_still_ends_in_worker_lost_with_the_gate_on(self):
        job = self.submit()
        for attempt, name in ((1, "wDead1"), (2, "wDead2")):
            self.assertEqual(self.store.claim_job(job, name)[0], "claimed")
            time.sleep(2.5)                                                                              # no heartbeat: the lease lapses
            self.assertEqual(self.store.recover_stale(), {"requeued": 1, "failed": 0} if attempt == 1 else {"requeued": 0, "failed": 1})
        r = self.row(job); self.assertEqual((r[0], r[2], r[1]), ("failed", "WORKER_LOST", 2))
        self.assertEqual(self.store.claim_job(job, "wThird")[0], "failed")


@unittest.skipUnless(ADMIN and WORKER, OFF)
class TestServerlessConsentGateWithDatabaseRecords(unittest.TestCase):
    """Session 1's declaration records (public.photo_consent, migration 015) enforced by the Serverless worker before any render, with the claim gate on."""
    WORDING = "w1"

    def setUp(self):
        from worker.consent import ConsentGate
        from worker.store_pg import PostgresJobStore
        self.adm = admin(); self.addCleanup(self.adm.close)
        self.adm.execute("TRUNCATE public.jobs"); self.adm.execute("TRUNCATE public.photo_consent")
        self.adm.execute("TRUNCATE public.gpu_start_attempt, public.gpu_action, public.gpu_event, public.gpu_session, public.gpu_limits RESTART IDENTITY CASCADE")
        self.store = PostgresJobStore(WORKER, LIM, claim_gate=True); self.addCleanup(self.store.close)
        self.tmp = tempfile.mkdtemp(prefix="sls_consent_"); self.addCleanup(shutil.rmtree, self.tmp, True)
        self.sdir = os.path.join(self.tmp, "storage"); self.storage = LocalStorage(self.sdir); self.log = os.path.join(self.tmp, "r.log")
        self.rt, _s, _r = build_runtime(self.store, self.sdir, os.path.join(self.tmp, "rt"), self.log)
        self.rt.c.worker.consent_gate = ConsentGate(self.store.consents, [self.WORDING])                  # exactly what build_components wires in production

    def duo_registry(self):
        import hashlib
        from worker.tests.test_duo import SLOTS
        from worker.templates import Template
        reg = self.rt.c.registry; data = b"duo" * 90                                                       # the runtime's own registry and template folder
        with open(os.path.join(self.tmp, "rt", "templates", "t_duo.mp4"), "wb") as fh: fh.write(data)
        t = Template("t_duo", "t_duo.mp4", hashlib.sha256(data).hexdigest(), 100, 25.0, 720, 1280, "box", faces=2, face_slots=SLOTS); reg._check_entry(t); reg._t["t_duo"] = t
        return reg

    def submit(self, seed=1, duo=False):
        svc = JobService(self.store, self.storage, self.duo_registry() if duo else make_registry(self.tmp), LIM)
        if duo:
            return svc.submit("u1", "t_duo", make_jpeg(800, 1000, seed=seed), True, make_jpeg(800, 1000, seed=seed + 1), True).job_id
        return svc.submit("u1", "t_occ", make_jpeg(800, 1000, seed=seed), True).job_id

    def declare(self, job, slot, key, adult=True, rights=True, wording=None, sha=None):
        import hashlib
        data = open(os.path.join(self.sdir, key), "rb").read() if os.path.exists(os.path.join(self.sdir, key)) else b""
        self.adm.execute("INSERT INTO public.photo_consent (job_id, slot, user_id, photo_sha256, adult_confirmed, rights_confirmed, wording_version, attested_at) VALUES (%s,%s,'u1',%s,%s,%s,%s,%s)",
                         (job, slot, sha or hashlib.sha256(data).hexdigest(), adult, rights, wording or self.WORDING, time.time()))

    def keys(self, job):
        r = self.adm.execute("SELECT input_key, input_key_2 FROM public.jobs WHERE id = %s", (job,)).fetchone(); return r["input_key"], r["input_key_2"]

    def go(self, job):
        out = self.rt.handle({"id": "e", "input": {"job_id": job}})
        rendered = os.path.exists(self.log) and bool(open(self.log).read().strip())
        return out, rendered

    def refused(self, job, why):
        out, rendered = self.go(job)
        self.assertEqual((out["state"], out["code"], rendered), ("failed", "CONSENT_NOT_CONFIRMED", False), why)      # failed, user-safe, NO render
        self.assertEqual(self.storage.list_keys("uploads"), [], why)                                                    # the photo is deleted, not kept for a retry
        self.assertEqual(self.adm.execute("SELECT attempts, state FROM public.jobs WHERE id = %s", (job,)).fetchone()["state"], "failed")

    def test_a_solo_job_with_a_matching_declaration_renders(self):
        job = self.submit(); self.declare(job, 1, self.keys(job)[0])
        out, rendered = self.go(job); self.assertEqual((out["state"], rendered), ("completed", True))

    def test_no_declaration_wrong_photo_hash_unknown_wording_or_a_no_never_renders(self):
        job = self.submit(1); self.refused(job, "no record")
        job = self.submit(2); self.declare(job, 1, self.keys(job)[0], sha="0" * 64); self.refused(job, "wrong hash")
        job = self.submit(3); self.declare(job, 1, self.keys(job)[0], wording="other"); self.refused(job, "unknown wording")
        job = self.submit(4)
        with self.assertRaises(Exception): self.declare(job, 1, self.keys(job)[0], rights=False)                    # the database itself refuses to store a "no"

    def test_a_duo_needs_a_valid_declaration_for_every_person(self):
        job = self.submit(5, duo=True); k1, k2 = self.keys(job); self.declare(job, 1, k1); self.refused(job, "duo with only person 1")
        job = self.submit(7, duo=True); k1, k2 = self.keys(job); self.declare(job, 1, k1); self.declare(job, 2, k2, sha="f" * 64); self.refused(job, "duo, person 2 wrong photo")
        job = self.submit(9, duo=True); k1, k2 = self.keys(job); self.declare(job, 1, k1); self.declare(job, 2, k2)
        out, rendered = self.go(job); self.assertEqual((out["state"], rendered), ("completed", True))

    def test_the_worker_role_can_read_but_never_write_declarations(self):
        import psycopg
        with psycopg.connect(WORKER, autocommit=True) as c:
            c.execute("SELECT count(*) FROM public.photo_consent")
            for sql in ("INSERT INTO public.photo_consent VALUES ('%s',1,'u','%s',true,true,'w1',1)" % ("a" * 24, "b" * 64), "UPDATE public.photo_consent SET wording_version='x'", "DELETE FROM public.photo_consent"):
                with self.assertRaises(psycopg.Error): c.execute(sql)

    def test_a_database_error_while_reading_the_declaration_stops_the_job_without_a_render(self):
        job = self.submit(); self.declare(job, 1, self.keys(job)[0])
        def boom(_j): raise RuntimeError("db down")
        self.rt.c.worker.consent_gate.lookup = boom
        out, rendered = self.go(job); self.assertFalse(rendered); self.assertNotEqual(out["state"], "completed")


if __name__ == "__main__":
    unittest.main()
