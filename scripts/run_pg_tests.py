#!/usr/bin/env python
"""Runs the PostgreSQL job-store tests against a THROWAWAY PostgreSQL 16 container. Local and free: no account, no network service, nothing uploaded.
usage:  <python that has psycopg>  scripts/run_pg_tests.py [module ...]        (default modules: test_store_pg, test_dispatch_pg, test_pgnet_sender, test_verification_runbook)
It starts `postgres:16-alpine` (already present locally; pulled only if missing) bound to 127.0.0.1 on a free port with random passwords (never printed), applies
infra/sql/001_jobs.sql and 003_dispatch.sql as the admin, sets the passwords of the mytrend_worker and mytrend_dispatcher roles, exports the DSNs to the tests through the environment, runs unittest with THIS python,
and ALWAYS removes the container afterwards. 002_pg_cron_recovery.sql is NOT applied: the container has no pg_cron.
The interpreter running this script needs psycopg (the project's dev PC python does not have it; use an isolated venv with psycopg[binary]==3.3.9)."""
import os
import secrets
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


def main(argv) -> int:
    try:
        import psycopg
        from psycopg import sql
    except ImportError:
        print("psycopg is not installed in this python; run with the isolated venv (see the docstring)")
        return 2
    modules = argv[1:] or ["worker.tests.test_store_pg", "worker.tests.test_dispatch_pg", "worker.tests.test_pgnet_sender", "worker.tests.test_verification_runbook", "worker.tests.test_duo_pg", "worker.tests.test_api_role_pg"]
    name, port = "mytrend-pg-test-%d" % os.getpid(), free_port()
    admin_pw, worker_pw, disp_pw, api_pw = secrets.token_urlsafe(18), secrets.token_urlsafe(18), secrets.token_urlsafe(18), secrets.token_urlsafe(18)
    rc = 1
    try:
        r = subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "-e", "POSTGRES_PASSWORD=" + admin_pw, "-e", "POSTGRES_DB=mytrend",
                            "-p", "127.0.0.1:%d:5432" % port, IMAGE], capture_output=True, text=True)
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
            for mig in ("001_jobs.sql", "003_dispatch.sql", "006_duo.sql", "007_api.sql"):
                with open(os.path.join(REPO, "infra", "sql", mig), encoding="utf-8") as fh:
                    c.execute(fh.read())
            c.execute(sql.SQL("ALTER ROLE mytrend_worker PASSWORD {}").format(sql.Literal(worker_pw)))
            c.execute(sql.SQL("ALTER ROLE mytrend_dispatcher PASSWORD {}").format(sql.Literal(disp_pw)))
            c.execute(sql.SQL("ALTER ROLE mytrend_api PASSWORD {}").format(sql.Literal(api_pw)))
        env = dict(os.environ, MYTREND_TEST_PG_ADMIN_DSN=admin_dsn, MYTREND_TEST_PG_WORKER_DSN="postgresql://mytrend_worker:%s@127.0.0.1:%d/mytrend" % (worker_pw, port),
                   MYTREND_TEST_PG_DISPATCH_DSN="postgresql://mytrend_dispatcher:%s@127.0.0.1:%d/mytrend" % (disp_pw, port),
                   MYTREND_TEST_PG_API_DSN="postgresql://mytrend_api:%s@127.0.0.1:%d/mytrend" % (api_pw, port),
                   MYTREND_TEST_PG_CONTAINER=name, PYTHONPATH=REPO)
        rc = subprocess.run([sys.executable, "-W", "ignore", "-m", "unittest"] + modules, cwd=REPO, env=env).returncode
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        print("throwaway test container removed")
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv))
