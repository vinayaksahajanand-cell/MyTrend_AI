"""Owner tool: compare the migration files in infra/sql with the schema version a database reports. READ-ONLY. It never applies a migration and never writes.

    py -3.12 scripts/db_migrate_check.py                 offline: lists the expected versions and the SHA-256 of each SQL file (no database, no network)
    py -3.12 scripts/db_migrate_check.py --online        also reads public.mytrend_schema_version with ONE read-only query. The connection string comes from the environment variable
                                                         DATABASE_ADMIN_URL (an owner/admin role: the application roles cannot read that table). It is never printed.

Before a production database is changed: take a backup, run this with --online, apply the missing files in order with your own admin tool, run it again, and only then switch the application.
Exit code 0 = the database is at the newest expected version, 1 = behind, ahead or unreadable, 2 = bad usage."""
import hashlib
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SQL_DIR = os.path.join(ROOT, "infra", "sql")
VERSION_RE = re.compile(r"INSERT INTO public\.mytrend_schema_version \(version\) VALUES \((\d+)\)")


def expected_versions(sql_dir: str = SQL_DIR):
    """[(version, file name, sha256)] in version order, taken from the files themselves. Files that record no version (optional/untested ones) are listed with version None."""
    out = []
    for name in sorted(os.listdir(sql_dir)):
        if not name.endswith(".sql"):
            continue
        with open(os.path.join(sql_dir, name), "rb") as fh:
            raw = fh.read()
        m = VERSION_RE.search(raw.decode("utf-8", "replace"))
        out.append((int(m.group(1)) if m else None, name, hashlib.sha256(raw).hexdigest()))
    return out


def read_db_versions(dsn: str, connect=None):
    """The applied versions, from one read-only transaction. Errors are generic: never the connection string, never a driver message."""
    if not dsn.startswith(("postgresql://", "postgres://")):
        raise ValueError("DATABASE_ADMIN_URL must start with postgresql://")
    if connect is None:
        import psycopg
        connect = psycopg.connect
    try:
        with connect(dsn, connect_timeout=10) as conn:
            conn.read_only = True
            return sorted(r[0] for r in conn.execute("SELECT version FROM public.mytrend_schema_version").fetchall())
    except ImportError:
        raise RuntimeError("the 'psycopg' package is not installed") from None
    except Exception:
        raise RuntimeError("the database could not be read (connection, permission or missing table)") from None


def compare(expected, applied):
    want = sorted(v for v, _, _ in expected if v is not None)
    missing = [v for v in want if v not in applied]
    unknown = [v for v in applied if v not in want]
    return missing, unknown


def main(argv=None, environ=None, out=None, connect=None) -> int:
    out = out or sys.stdout
    args = list(sys.argv[1:] if argv is None else argv)
    environ = os.environ if environ is None else environ
    if any(a not in ("--online",) for a in args):
        print("usage: py -3.12 scripts/db_migrate_check.py [--online]", file=out)
        return 2
    exp = expected_versions()
    print("Expected schema files (infra/sql):", file=out)
    for v, name, sha in exp:
        print("  %-4s %-28s sha256=%s" % (v if v is not None else "-", name, sha[:16]), file=out)
    if "--online" not in args:
        print("Offline only: no database was contacted.", file=out)
        return 0
    dsn = environ.get("DATABASE_ADMIN_URL")
    if not dsn:
        print("FAIL: DATABASE_ADMIN_URL is not set (owner/admin role; the application roles cannot read the version table).", file=out)
        return 1
    try:
        applied = read_db_versions(dsn, connect)
    except (ValueError, RuntimeError) as e:
        print("FAIL: %s" % e, file=out)
        return 1
    missing, unknown = compare(exp, applied)
    print("Database reports versions: %s" % applied, file=out)
    if missing:
        print("BEHIND: missing versions %s. Take a backup, apply the missing files in order, run this again." % missing, file=out)
    if unknown:
        print("AHEAD/UNKNOWN: versions %s are not in the files of this checkout." % unknown, file=out)
    if not missing and not unknown:
        print("OK: the database is at the newest expected version.", file=out)
    return 0 if not missing and not unknown else 1


if __name__ == "__main__":
    sys.exit(main())
