"""Helper process for worker_compat.test.ts: plays the GPU worker's DATABASE and STORAGE side with the REAL Python worker code (PostgresJobStore, LocalStorage, validate_image,
the janitor's photo deletion). It claims a job the Node API created, reads and validates the photo(s) from the shared storage folder, then completes or fails it.
usage: <python with psycopg> worker_claim.py <storage_root> <job_id> <complete|fail_no_face_2>      (DSN from MYTREND_TEST_PG_WORKER_DSN). Prints one JSON line."""
import json
import os
import sys
import tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
sys.path.insert(0, REPO)

from worker.config import Limits  # noqa: E402
from worker.errors import Code  # noqa: E402
from worker.storage import LocalStorage  # noqa: E402
from worker.store_pg import PostgresJobStore  # noqa: E402
from worker.validation import validate_image  # noqa: E402


def main():
    root, job_id, mode = sys.argv[1:4]
    limits = Limits()
    store = PostgresJobStore(os.environ["MYTREND_TEST_PG_WORKER_DSN"], limits)
    storage = LocalStorage(root)
    status, row = store.claim_job(job_id, "compat-worker")
    out = {"claim": status}
    if status != "claimed":
        print(json.dumps(out)); return 1
    keys = [k for k in (row["input_key"], row.get("input_key_2")) if k]
    out.update(input_keys=keys, user_id=row["user_id"], template_id=row["template_id"], attempts=row["attempts"])
    kinds = []
    with tempfile.TemporaryDirectory() as tmp:
        for i, k in enumerate(keys):
            dest = os.path.join(tmp, "p%d" % i)
            storage.get_file(k, dest)                                     # the worker's own reader: the key must pass ITS key rules
            with open(dest, "rb") as fh:
                kinds.append(validate_image(fh.read(), limits)[0])         # and the bytes must pass ITS image validation
    out["kinds"] = kinds
    if mode == "complete":
        storage.put_bytes("outputs/%s.mp4" % job_id, b"\x00\x00\x00\x18ftypmp42" + b"compat-worker-output-video")
        out["completed"] = store.complete(job_id, "compat-worker", "outputs/%s.mp4" % job_id)
        for k in keys:                                                    # what the worker/janitor does after a finished job
            storage.delete(k)
    else:
        out["failed"] = store.fail(job_id, "compat-worker", Code.NO_FACE_2, "second photo has no face", False)
        for k in keys:
            storage.delete(k)
    out["remaining_uploads"] = sorted(k for k, _ in storage.list_keys("uploads"))
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
