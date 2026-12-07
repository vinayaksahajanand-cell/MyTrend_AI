#!/usr/bin/env python
"""Offline deployment preflight: the API's CONSENT_WORDING_VERSION must be one of the worker's CONSENT_WORDING_VERSIONS.
usage:  py -3.12 -I scripts/consent_wording_preflight.py --api-env <api.env> --worker-env <worker.env>
Reads two env files, contacts NOTHING, prints only problems and variable names (never the other settings). Exit 0 = consistent, 1 = problem, 2 = usage / unreadable file.
Why: the API stores the wording id with every photo declaration and the worker accepts only ids in its list; a mismatch makes every job fail with CONSENT_NOT_CONFIRMED (safe, but the
service would be unusable). This check never loosens the worker's gate: it only compares the two settings."""
import argparse
import re
import sys

ID = re.compile(r"^[A-Za-z0-9._-]{1,32}$")


def parse_env(text: str) -> dict:
    env = {}
    for line in text.splitlines():
        if line.strip().startswith("#"):
            continue
        m = re.match(r"^\s*([A-Z0-9_]+)\s*=\s*(.*?)\s*$", line)
        if m:
            env[m.group(1)] = re.sub(r"^[\"']|[\"']$", "", m.group(2))
    return env


def check(api_env: dict, worker_env: dict) -> list:
    """Returns the list of problems (empty = consistent)."""
    bad = []
    api = (api_env.get("CONSENT_WORDING_VERSION") or "").strip()
    raw = worker_env.get("CONSENT_WORDING_VERSIONS") or ""
    worker = [w.strip() for w in raw.split(",") if w.strip()]
    if not api:
        bad.append("CONSENT_WORDING_VERSION is missing in the API environment")
    elif not ID.match(api):
        bad.append("CONSENT_WORDING_VERSION in the API environment is not a valid id (1-32 characters of A-Z a-z 0-9 . _ -)")
    if not worker:
        bad.append("CONSENT_WORDING_VERSIONS is missing or empty in the worker environment")
    elif not all(ID.match(w) for w in worker):
        bad.append("CONSENT_WORDING_VERSIONS in the worker environment contains an invalid id (1-32 characters of A-Z a-z 0-9 . _ -)")
    if api and worker and ID.match(api) and api not in worker:
        bad.append("the API's CONSENT_WORDING_VERSION is not in the worker's CONSENT_WORDING_VERSIONS: every job would fail with CONSENT_NOT_CONFIRMED")
    for k, v in (("API", api), ("worker", " ".join(worker))):
        if re.search(r"<[^>]+>", v):
            bad.append("a %s consent wording setting is still a placeholder" % k)
    return bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api-env", required=True)
    ap.add_argument("--worker-env", required=True)
    a = ap.parse_args(argv)
    try:
        with open(a.api_env, encoding="utf-8") as f:
            api = parse_env(f.read())
        with open(a.worker_env, encoding="utf-8") as f:
            wk = parse_env(f.read())
    except OSError:
        print("an env file could not be read")
        return 2
    bad = check(api, wk)
    for b in bad:
        print("FAIL  " + b)
    print("\n%d problem(s). Nothing was contacted." % len(bad) if bad else "OK: the API's consent wording id is accepted by the worker. Nothing was contacted.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
