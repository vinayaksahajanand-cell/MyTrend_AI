#!/usr/bin/env python
"""Runs the web API test suite (web/, vitest) WITH the real-database and Python-worker tests against a THROWAWAY PostgreSQL 16 container. Local and free: no account, nothing uploaded.
usage:  <python that has psycopg>  scripts/run_web_tests.py
Starts `postgres:16-alpine` on 127.0.0.1 with random passwords (never printed), applies infra/sql 001, 003, 006, 007, 008 as the admin, sets the passwords of mytrend_worker and mytrend_api,
exports the DSNs and MYTREND_TEST_PYTHON (this interpreter, which has psycopg) to `npm test`, and ALWAYS removes the container afterwards."""
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
IMAGE = "postgres:16-alpine"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def canonical(p: str) -> str:
    """vitest breaks when the working directory has a lowercase drive letter on Windows; give it the canonical form."""
    p = os.path.abspath(p)
    return p[0].upper() + p[1:] if len(p) > 1 and p[1] == ":" else p


def main() -> int:
    try:
        import psycopg
        from psycopg import sql
    except ImportError:
        print("psycopg is not installed in this python; run with the isolated venv (psycopg[binary]==3.3.9)")
        return 2
    npm = shutil.which("npm")
    if not npm:
        print("npm not found")
        return 2
    name, port = "mytrend-web-test-%d" % os.getpid(), free_port()
    admin_pw, worker_pw, api_pw = secrets.token_urlsafe(18), secrets.token_urlsafe(18), secrets.token_urlsafe(18)
    rc = 1
    try:
        r = subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "-e", "POSTGRES_PASSWORD=" + admin_pw, "-e", "POSTGRES_DB=mytrend", "-p", "127.0.0.1:%d:5432" % port, IMAGE], capture_output=True, text=True)
        if r.returncode != 0:
            print("could not start the test container:", r.stderr.strip()[-200:])
            return 2
        admin_dsn = "postgresql://postgres:%s@127.0.0.1:%d/mytrend" % (admin_pw, port)
        deadline = time.time() + 90
        while True:
            try:
                psycopg.connect(admin_dsn, connect_timeout=2).close()
                break
            except psycopg.Error:
                if time.time() > deadline:
                    print("the test database did not become ready")
                    return 2
                time.sleep(1)
        with psycopg.connect(admin_dsn, autocommit=True) as c:
            for mig in ("001_jobs.sql", "003_dispatch.sql", "006_duo.sql", "007_api.sql", "008_reports.sql", "009_delete.sql"):
                with open(os.path.join(REPO, "infra", "sql", mig), encoding="utf-8") as fh:
                    c.execute(fh.read())
            c.execute(sql.SQL("ALTER ROLE mytrend_worker PASSWORD {}").format(sql.Literal(worker_pw)))
            c.execute(sql.SQL("ALTER ROLE mytrend_api PASSWORD {}").format(sql.Literal(api_pw)))
        env = dict(os.environ, MYTREND_TEST_PG_ADMIN_DSN=admin_dsn, MYTREND_TEST_PG_WORKER_DSN="postgresql://mytrend_worker:%s@127.0.0.1:%d/mytrend" % (worker_pw, port),
                   MYTREND_TEST_PG_API_DSN="postgresql://mytrend_api:%s@127.0.0.1:%d/mytrend" % (api_pw, port), MYTREND_TEST_PYTHON=sys.executable, PYTHONPATH=REPO)
        rc = subprocess.run([npm, "test"] + sys.argv[1:], cwd=canonical(os.path.join(REPO, "web")), env=env).returncode
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        print("throwaway test container removed")
    return rc


if __name__ == "__main__":
    sys.exit(main())
