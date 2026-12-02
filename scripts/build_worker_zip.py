#!/usr/bin/env python
"""Builds the worker package for the Pod: one deterministic zip of worker/*.py (no tests, no assets, no caches). The same sources always give the same SHA-256.
usage: py -3.12 -I scripts/build_worker_zip.py [--out out/gate2a_pkg/worker.zip]    (refuses to overwrite)
Extraction on the Pod (nothing to install): python3 -m zipfile -e worker.zip <folder>  ->  <folder>/worker/..."""
import argparse, hashlib, os, sys, zipfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=os.path.join(REPO, "out", "gate2a_pkg", "worker.zip"))
    a = ap.parse_args(argv)
    if os.path.exists(a.out):
        print("REFUSING to overwrite", a.out); return 2
    src = os.path.join(REPO, "worker")
    names = sorted(n for n in os.listdir(src) if n.endswith(".py"))
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with zipfile.ZipFile(a.out, "w", zipfile.ZIP_DEFLATED) as z:
        for n in names:
            zi = zipfile.ZipInfo("worker/" + n, date_time=(2026, 11, 30, 0, 0, 0)); zi.compress_type = zipfile.ZIP_DEFLATED; zi.external_attr = 0o644 << 16
            with open(os.path.join(src, n), "rb") as fh:
                z.writestr(zi, fh.read())
    h = hashlib.sha256(open(a.out, "rb").read()).hexdigest()
    print("wrote %s (%d files) sha256 %s" % (a.out, len(names), h)); return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
