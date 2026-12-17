#!/usr/bin/env python
"""Event dispatcher: sends a Serverless event for every queued job that is due (see worker/dispatch.py and docs/DISPATCH_DESIGN.md). NOT RUN against RunPod yet.
usage:  <python with psycopg>  scripts/dispatcher.py [--once] [--interval 30] [--base-url URL] [--allow-network]
environment (secrets are read from the environment only and never printed):
  DISPATCH_DATABASE_URL   postgresql://mytrend_dispatcher:...@host:5432/db   (the dispatcher role: EXECUTE on the dispatch functions, no table access)
  RUNPOD_API_KEY, RUNPOD_ENDPOINT_ID
  optional: DISPATCH_BASE_DELAY_S (120), DISPATCH_MAX_DISPATCHES (4), DISPATCH_PER_SWEEP (20), DISPATCH_MAX_ATTEMPTS (2), DISPATCH_MAX_JOB_AGE_S (86400)
SAFETY INTERLOCK: unless the --base-url host is this machine (127.0.0.1, localhost, ::1) the script REFUSES to run without --allow-network, so nothing can contact RunPod
(or any outside host) by accident. Output: one JSON line per sweep with counts only (no job ids, no keys). Exit codes: 0 stopped normally / --once done, 2 configuration or
interlock, 3 a fatal answer (bad API key, unknown endpoint, bad request) or the database was unreachable for --once."""
import argparse
import json
import logging
import os
import signal
import sys
import threading
import urllib.parse

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from worker.dispatch import DispatchLimits, Dispatcher, PostgresDispatchStore, RunPodTransport  # noqa: E402
from worker.store_api import JobStoreError  # noqa: E402

LOOPBACK = ("127.0.0.1", "localhost", "::1")
DEFAULT_BASE = "https://api.runpod.ai/v2"


def num(environ, name, default, cast):
    raw = environ.get(name)
    if raw in (None, ""):
        return default
    try:
        return cast(raw)
    except ValueError:
        raise ValueError("%s must be a number" % name)                           # name only, never the value


def main(argv=None, environ=None, out=print, transport_factory=RunPodTransport, store_factory=PostgresDispatchStore) -> int:
    environ = os.environ if environ is None else environ
    ap = argparse.ArgumentParser(prog="dispatcher.py")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--interval", type=float, default=30.0)
    ap.add_argument("--base-url", default=DEFAULT_BASE)
    ap.add_argument("--allow-network", action="store_true")
    try:
        a = ap.parse_args(argv)
    except SystemExit:
        return 2
    host = urllib.parse.urlparse(a.base_url).hostname or ""
    if host not in LOOPBACK and not a.allow_network:
        out("refused: the target host is not this machine; add --allow-network ONLY when the owner has approved contacting it")
        return 2
    missing = [k for k in ("DISPATCH_DATABASE_URL", "RUNPOD_API_KEY", "RUNPOD_ENDPOINT_ID") if not environ.get(k)]
    if missing:
        out("configuration incomplete: " + ", ".join(missing))                  # names only
        return 2
    try:
        lim = DispatchLimits(base_delay_s=num(environ, "DISPATCH_BASE_DELAY_S", 120.0, float), max_dispatches=num(environ, "DISPATCH_MAX_DISPATCHES", 4, int),
                             per_sweep=num(environ, "DISPATCH_PER_SWEEP", 20, int), max_attempts=num(environ, "DISPATCH_MAX_ATTEMPTS", 2, int),
                             max_job_age_s=num(environ, "DISPATCH_MAX_JOB_AGE_S", 86400.0, float))
        transport = transport_factory(environ["RUNPOD_ENDPOINT_ID"], environ["RUNPOD_API_KEY"], base_url=a.base_url)
        store = store_factory(environ["DISPATCH_DATABASE_URL"])
    except (ValueError, JobStoreError) as exc:
        out("configuration problem: %s" % exc)
        return 2
    disp = Dispatcher(store, transport, lim)
    stop = threading.Event()
    for name in ("SIGTERM", "SIGINT"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda s, f: stop.set())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")        # a timestamp on every line: sends and fatal stops can then be matched to RunPod's billing hours
    try:
        if a.once:
            rep = disp.sweep()
            out(json.dumps(rep.summary(), sort_keys=True))
            return 3 if rep.fatal else 0
        result = disp.run_forever(a.interval, stop)
        out(json.dumps({"stopped": result}))
        return 3 if result == "fatal" else 0
    except JobStoreError:
        out(json.dumps({"error": "database_unavailable"}))
        return 3
    finally:
        store.close()


if __name__ == "__main__":
    sys.exit(main())
