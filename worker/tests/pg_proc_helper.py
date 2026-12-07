"""Runs ONE store/worker action in its own process, so the tests can race REAL separate processes (not threads) on the shared database.
usage: python pg_proc_helper.py <mode> <args...>        (needs MYTREND_TEST_PG_WORKER_DSN; prints one line 'RESULT <json>' unless the mode never returns)
modes: claim_job JOB WORKER START | claim_many WORKER_PREFIX N START | claim_hang WORKER JOB | recover_finish WORKER JOB | janitor STORAGE_DIR | handle EVENT_JSON STORAGE_DIR ROOT LOG SLEEP HANG START | dispatch_sweep BASE MAXD PER START"""
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from worker.dispatch import DispatchLimits, PostgresDispatchStore  # noqa: E402
from worker.janitor import Janitor  # noqa: E402
from worker.storage import LocalStorage  # noqa: E402
from worker.store_pg import PostgresJobStore  # noqa: E402
from worker.tests.pg_common import LIM, build_runtime  # noqa: E402


def wait_until(t: float) -> None:
    while time.time() < t:
        time.sleep(0.005)


def out(obj) -> None:
    print("RESULT " + json.dumps(obj, sort_keys=True), flush=True)


def main(argv) -> int:
    mode = argv[1]
    if mode == "dispatch_sweep":                                           # the dispatcher role, not the worker role
        base, maxd, per, start = float(argv[2]), int(argv[3]), int(argv[4]), float(argv[5])
        ds = PostgresDispatchStore(os.environ["MYTREND_TEST_PG_DISPATCH_DSN"])
        wait_until(start)
        picked = ds.sweep(DispatchLimits(base_delay_s=base, max_dispatches=maxd, per_sweep=per))
        out({"picked": [p[0] for p in picked]})
        return 0
    store = PostgresJobStore(os.environ["MYTREND_TEST_PG_WORKER_DSN"], LIM, claim_gate=os.environ.get("MYTREND_TEST_CLAIM_GATE") == "1")      # the production setting for every Serverless worker
    if mode == "claim_job":
        job, worker, start = argv[2], argv[3], float(argv[4])
        wait_until(start)
        status, row = store.claim_job(job, worker)
        out({"status": status, "worker": worker})
    elif mode == "claim_many":
        prefix, n, start = argv[2], int(argv[3]), float(argv[4])
        wait_until(start)
        got = []
        for i in range(n):
            row = store.claim("%s-%d" % (prefix, i))                       # a fresh worker id per claim: one live lease per worker would stop a single id
            if row is None:
                break
            got.append(row["id"])
        out({"claimed": got})
    elif mode == "claim_hang":
        worker, job = argv[2], argv[3]
        status, row = store.claim_job(job, worker)
        print("CLAIMED " + status, flush=True)
        time.sleep(300)                                                    # the test kills this process (a dead worker: no heartbeat, no completion)
    elif mode == "recover_finish":
        worker, job = argv[2], argv[3]
        rec = store.recover_stale()
        status, row = store.claim_job(job, worker)
        done = store.complete(job, worker, "outputs/%s.mp4" % job) if status == "claimed" else None
        final = store.get(job)
        out({"recovered": rec, "claim": status, "completed": done, "attempts": final["attempts"], "state": final["state"], "worker": final["worker_id"]})
    elif mode == "janitor":
        storage_dir = argv[2]
        jan = Janitor(store, LocalStorage(storage_dir), tempfile.mkdtemp(prefix="wk_pgj_"), LIM)
        out(jan.run_once())
    elif mode == "handle":
        event, storage_dir, root, log_path, run_sleep, hang, start = json.loads(argv[2]), argv[3], argv[4], argv[5], float(argv[6]), argv[7] == "1", float(argv[8])
        rt, _s, _r = build_runtime(store, storage_dir, root, log_path, run_sleep, hang)
        wait_until(start)
        out(rt.handle(event))
    else:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
