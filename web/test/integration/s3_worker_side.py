"""Helper process for s3_contract.test.ts: plays the GPU WORKER's storage side with the REAL Python worker code (worker/storage_s3.py S3Storage, unmodified), against a loopback fake S3 server.
Credentials come from the environment (S3_ENDPOINT, S3_BUCKET, S3_ACCESS_KEY_ID, S3_SECRET_ACCESS_KEY, S3_REGION), exactly as in the worker image. Prints ONE JSON line; never prints a credential.
usage: <python> -I s3_worker_side.py get KEY DEST | put-file KEY SRC | exists KEY | delete KEY | list PREFIX
Result: {"ok": true, ...} or {"ok": false, "error": "StorageError" | "StorageNotFound" | ...}. Exit code 0 always when the op was understood (the test reads the JSON)."""
import json
import os
import sys

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
sys.path.insert(0, REPO)

from worker.storage import StorageError, StorageNotFound  # noqa: E402
from worker.storage_s3 import S3Storage  # noqa: E402


def main(argv):
    op, args = argv[0], argv[1:]
    try:
        st = S3Storage.from_env(os.environ)
        if op == "get":
            st.get_file(args[0], args[1]); out = {"ok": True, "bytes": os.path.getsize(args[1])}
        elif op == "put-file":
            st.put_file(args[0], args[1]); out = {"ok": True}
        elif op == "exists":
            out = {"ok": True, "exists": st.exists(args[0])}
        elif op == "delete":
            out = {"ok": True, "existed": st.delete(args[0])}
        elif op == "list":
            out = {"ok": True, "keys": [[k, t] for k, t in st.list_keys(args[0])]}
        else:
            print(json.dumps({"ok": False, "error": "usage"})); return 2
    except StorageNotFound:
        out = {"ok": False, "error": "StorageNotFound"}
    except StorageError as exc:
        out = {"ok": False, "error": "StorageError", "detail": str(exc)[:120]}
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
