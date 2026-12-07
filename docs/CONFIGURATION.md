# Configuration: development, production, GPU lifecycle, database

Four separate areas. Each is set by environment variables or a policy file, never by editing source. Names only here; values (passwords, keys, URLs) live in your own `.env.local`, secret store or policy file and are never committed, logged or shown by a status page.

## 1. Development (no account, no GPU, no cost)
* Web API: `API_STORE=memory` (fake progress) or `API_STORE=sqlite` with `JOBS_DB_PATH` (shared with a local worker). `STORAGE_DRIVER=local`. See `web/.env.example`.
* Worker: `STORE_BACKEND=sqlite`, `STORAGE_BACKEND=local` (`worker/local_server.py`).
* These are refused when `NODE_ENV=production`.

## 2. Production (separate hosting, 24/7)
* Web API: PostgreSQL through `DATABASE_URL_API` (role `mytrend_api`), `STORAGE_DRIVER=s3`, exact CORS origins. Any missing setting stops the start-up.
* Worker: set `MYTREND_ENV=production` and `STORE_BACKEND=postgres` with `DATABASE_URL` (role `mytrend_worker`). With `MYTREND_ENV=production` an unset `STORE_BACKEND` stops the start-up (no default store); in every mode `DATABASE_URL` together with `STORE_BACKEND=sqlite` (or unset, which means sqlite in development) is refused. Development default (`MYTREND_ENV` unset): SQLite as before; dispatcher: `DISPATCH_DATABASE_URL` (role `mytrend_dispatcher`). Three roles, three variables, least privilege.

## 3. GPU lifecycle
Policy file for the lifecycle manager (`docs/lifecycle_policy.example.json`, details in `docs/PERSISTENT_GPU.md`): Pod id, expected GPU/datacenter/cloud/image digest, Network Volume, budget, idle stop. Auto-start stays disabled (`auto_start_enabled: false`) until a supervised deployment test has passed and the owner enables it. Not a database setting; the two never share variables.

## 4. Database
### Choosing the provider
| Setting | Result |
|---|---|
| nothing | error naming `DATABASE_URL_API` |
| `DATABASE_URL_API` only | PostgreSQL (as before) |
| `API_STORE=memory` or `sqlite` only | development store (refused in production) |
| `DB_PROVIDER` = `postgres`, `sqlite` or `memory` | that provider; needs its own setting (`DATABASE_URL_API` for postgres, `JOBS_DB_PATH` for sqlite) |
| two settings that disagree (for example `DATABASE_URL_API` together with `API_STORE`, or `DB_PROVIDER=sqlite` with `DATABASE_URL_API`) | **error at start-up**, nothing is opened. No silent winner. |

There is **no automatic fallback**: if PostgreSQL is unreachable the API reports `SERVICE_UNAVAILABLE`; it never starts using SQLite or memory instead, and the worker never creates a local SQLite file when `STORE_BACKEND=postgres` fails.

### Pool and time limits (all optional; defaults equal the values used before)
| Variable | Default | Range | Used by |
|---|---|---|---|
| `DB_POOL_MAX` | 5 | 1 to 20 | web API |
| `DB_CONNECT_TIMEOUT_MS` | 5000 | 500 to 60000 | web API |
| `DB_IDLE_TIMEOUT_MS` | 30000 | 1000 to 600000 | web API |
| `DB_STATEMENT_TIMEOUT_MS` | unset (server default) | 500 to 120000 | web API |
| `DB_CONNECT_TIMEOUT_S` | 10 | 1 to 120 | worker (Postgres backend) |
| `DB_STATEMENT_TIMEOUT_MS` | 15000 | 500 to 600000 | worker (Postgres backend) |
| `DB_LOCK_TIMEOUT_MS` | 10000 | 100 to 600000 | worker (Postgres backend) |

An out-of-range or non-numeric value stops the start-up with a message that names the variable, not the value. Settings are validated before any connection is made.

### Health
The API and worker already run `SELECT 1` as the database health check (`ping`). Answers contain only ok / not ok, never a host, user or message from the database.

### Schema version and migrations
* Files: `infra/sql/001` to `014`; each records its version in `public.mytrend_schema_version`. `010_gpu_controller.sql` (version 8, GPU ledger and controller lease, role `mytrend_controller`) is written but **not applied anywhere** and not needed until the hosted controller exists; see `docs/GPU_LEDGER.md`. Its rollback is `infra/sql/rollback/010_gpu_controller_rollback.sql` (owner-run). `011_gpu_demand.sql` (version 9) adds one read-only counts function for the controller; rollback in the same folder. `012_gpu_claim_gate.sql` (version 10) adds the claim gate; a worker uses it only with `GPU_CLAIM_GATE_ENABLED=1` (off by default; set it only after applying 012, and unset it before rolling 012 back). `013_gpu_pause.sql` (version 11) adds the durable pause of automatic GPU start (no default pause; only the owner-run `gpu_clear_pause(note)` clears it). **Production worker rule (C2.5 condition 1):** every worker with `MYTREND_ENV=production` is treated as a GPU worker and refuses to start (`config_from_env`, before any store is built or any job is claimed) unless `STORE_BACKEND=postgres`, `DATABASE_URL` is set, and `GPU_CLAIM_GATE_ENABLED` is exactly `1` (missing, empty, `0`, `true`, `yes` or anything else is refused; messages name only the variable). SQLite is not accepted in production, and `build_components` forces the claim gate on for production even when given a hand-made configuration. Development is unchanged (SQLite default, the flag optional). This means 012 must be applied before a production worker starts, because the gated claim calls `gpu_claims_blocked()`. `014_gpu_ready_gate.sql` (version 12) makes the database enforce "ready before active" and refuse job claims (SQLSTATE `MT001`) while a GPU session is not active, for every worker whatever its `GPU_CLAIM_GATE_ENABLED` setting. Both are written and tested only on throwaway containers, **not applied anywhere**. Rollouts in this order: deploy the updated `worker/store_pg.py` to every claiming worker, apply 013, apply 014 (no open GPU session, controller stopped). Rollback in reverse (014, then 013; its script refuses while 014 is recorded); both rollback scripts are in `infra/sql/rollback/` and are owner-run. Details and limits: `docs/GPU_LEDGER.md`.
* Hosted GPU controller readiness (documentation of names only; nothing is set here): policy fields `ssh_host_key_type` / `ssh_host_key_public` / `ssh_host_key_fingerprint` (pin), `require_provider_boot_id` (default true), `provider_boot_id_verified` (default false: the owner's attestation after looking at a real Pod record; while false no Pod is started), `model_manifest_sha256` (optional), `readiness_step_timeout_s` (default 120); environment names `MODEL_MANIFEST_SHA` and `MODEL_MANIFEST_CRC` (optional manifest paths), `TEMPLATES_JSON` and `TEMPLATES_ROOT` (both required for the list of required models; no default).
* **Correction to the earlier plan:** that table is deliberately not readable by the application roles (`REVOKE ALL ... FROM PUBLIC`). So the application cannot check its own version, and no new migration was added. Version checking is an owner tool using an admin connection:
  `py -3.12 scripts/db_migrate_check.py` (offline, lists files and checksums) and `... --online` (one read-only query using `DATABASE_ADMIN_URL`; never prints it).
* Before changing a production database: (1) take and verify a backup, (2) run the check with `--online`, (3) apply missing files in order with your admin tool, (4) run the check again, (5) only then change the application settings. Existing jobs, users, templates and generation records are never touched by configuration changes; this repository never deletes or overwrites them.
* Moving data between SQLite and PostgreSQL is a separate, owner-approved migration; configuration alone does not copy or merge anything.

### Secrets
URLs and passwords are read from the environment only, never copied into configuration objects, status output, logs or error messages (`describeDb` shows the provider, how it was chosen, whether a URL is set, and the numbers).
