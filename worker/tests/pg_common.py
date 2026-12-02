"""Shared pieces for the PostgreSQL store tests and for the helper process they spawn (not a test module). Needs the psycopg package only when called."""
import hashlib
import os
import secrets
import time

from worker.config import Limits
from worker.core import Worker
from worker.fakes import FakeChecker, FakeDecoder, FakeFinalizer, FakeModelPreflight, FakeRunner
from worker.janitor import Janitor
from worker.runner import RunResult
from worker.serverless import Components, Runtime
from worker.storage import LocalStorage
from worker.templates import Template, TemplateRegistry

# Short leases so lease expiry can be tested with real (database) time: lease 2 s, heartbeat every 0.5 s.
LIM = Limits(job_timeout_s=1, lease_s=2, heartbeat_s=0.5, max_attempts=2, max_active_per_user=2, orphan_upload_age_s=1, max_job_age_s=3600, workdir_grace_s=5)


def jid(n: int) -> str:
    return "%024x" % n


def make_registry(root: str, limits: Limits = LIM) -> TemplateRegistry:
    files = os.path.join(root, "templates")
    os.makedirs(files, exist_ok=True)
    tpls = {}
    for tid, mask in (("t_occ", "occlusion"), ("t_box", "box")):
        data = b"template-" + tid.encode() * 50
        with open(os.path.join(files, tid + ".mp4"), "wb") as fh:
            fh.write(data)
        tpls[tid] = Template(tid, tid + ".mp4", hashlib.sha256(data).hexdigest(), 100, 25.0, 720, 1280, mask)
    return TemplateRegistry(tpls, files, limits)


def build_runtime(store, storage_dir: str, root: str, log_path=None, run_sleep: float = 0.0, hang: bool = False, limits: Limits = LIM):
    """A full worker stack (fake FaceFusion, fake checks) on the GIVEN store and a shared local-folder storage. Each call to the fake render appends one line to log_path."""
    storage = LocalStorage(storage_dir)
    registry = make_registry(root, limits)
    work = os.path.join(root, "work")

    def render(spec):
        if log_path:
            with open(log_path, "a") as fh:
                fh.write("%s %d\n" % (spec.job_id, os.getpid()))
        if hang:
            time.sleep(300)
        time.sleep(run_sleep)
        with open(spec.output_path, "wb") as fh:
            fh.write(b"FAKEMP4" + spec.job_id.encode())
        return RunResult(1.0, "processing succeeded")
    worker = Worker(store, storage, registry, FakeRunner(render), FakeChecker(True), FakeFinalizer(), work, limits, None, "w-" + secrets.token_hex(3),
                    decoder=FakeDecoder(), models=FakeModelPreflight())
    comp = Components(store, storage, worker, Janitor(store, storage, work, limits), registry, worker.models, limits)
    rt = Runtime(comp, {"execution_budget_s": 100.0, "janitor_every_s": 60.0})
    rt.sysinfo_fn = lambda: {"gpu": None, "onnxruntime": None}
    return rt, storage, registry
