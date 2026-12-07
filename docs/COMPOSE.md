# The whole product on one computer: Docker Compose (2026-12-03)

Local development and testing only. **No GPU, no real face swap, no paid service, no deployment**; nothing leaves this computer except the image build (base images and npm/pip packages are downloaded). Files: `infra/compose/` (`docker-compose.yml`, `mytrend.mjs`, `fake_s3_server.mjs`, `mock_worker.py`, `Dockerfile.s3`, `Dockerfile.mock-worker`, `Dockerfile.frontend`, `data/`, `pg_init/`), `web/scripts/compose-smoke.mjs`, `web/test/compose_definition.test.ts`.

## 1. One command

```
node infra/compose/mytrend.mjs up        # first time: writes infra/compose/.env (random LOCAL secrets, git-ignored, never overwritten), builds, starts, waits until healthy
node infra/compose/mytrend.mjs smoke     # the complete mock generation workflow through every service (16 checks); add --down to stop afterwards
node infra/compose/mytrend.mjs down      # stop; the database, the stored videos and the test accounts stay
node infra/compose/mytrend.mjs reset --yes   # stop AND delete the database, videos and test accounts
node infra/compose/mytrend.mjs status | logs [service]
```
Needs Docker Desktop (Compose v2) and Node 20+. `up` prints the URLs: the app at `http://localhost:5173` (register a local test account: any email, a password of 8+ characters, tick 18+), the API at `http://localhost:8787`, API docs at `/v1/docs`. Plain Compose works too: `docker compose -f infra/compose/docker-compose.yml up -d --build --wait` after `up` has written `.env`. If a host port is taken, `up` stops BEFORE starting anything and names it (it checks that nothing answers on the port; on Windows a plain bind check is not enough). Change `API_PORT`, `FRONTEND_PORT`, `S3_PORT` in `infra/compose/.env`.

## 2. The services

| Service | What it is | Reuses |
|---|---|---|
| `db` | PostgreSQL 16 (local image `postgres:16-alpine`), volume `pgdata`; on first start it applies migrations 001, 003, 006, 007, 008, 009 and sets the two role passwords. Not published to the host (`docker compose exec db psql -U postgres mytrend`) | `infra/sql/*` (the same set `scripts/run_web_tests.py` uses) |
| `s3` | A local S3 stand-in for the bucket: the project's own test double `web/test/helpers_fake_s3.ts` (independent AWS Signature V4 verifier, presigned links, Range, listings) run as a server, **private** (anonymous requests are refused), objects snapshotted to volume `s3data` so videos survive `down` | `web/test/helpers_fake_s3.ts` (two optional constructor options added: listen address/port and `record: false`) |
| `api` | The production API image of `web/Dockerfile`, **production rules** (PostgreSQL job store as the least-privilege role `mytrend_api`, S3 storage, exact CORS), read-only, no capabilities | `web/Dockerfile`, all of `web/` |
| `worker` | The **real worker core** (claim and lease, photo validation, template hash check, storage, photo deletion, status updates) on PostgreSQL + S3 with the GPU renderer replaced by the stand-in that waits 4 s and copies the sample clip. `worker/*.py` is unchanged; `mock_worker.py` only wires the existing pieces together (`local_server.py` itself is the SQLite variant) | `worker/*.py`, `worker/local_server.py` (`StandInRunner`, `LocalWorkerService`), `scripts/local_chain_setup.py` (`make_clip`) |
| `frontend` | The Vite dev server of `frontend/` with its local dev sign-in plugin (`devauth.ts`), `VITE_GENERATION_MODE=mock`. Test accounts persist in volume `devauth` | `frontend/` unchanged |

Startup order is by health: `db` and `s3` healthy, then `api` and `worker`, then `frontend`. Every service has a health check (`db`: `pg_isready` plus a query on the jobs table; `s3`: a private-bucket answer; `api`: `GET /v1/health` from its image; `worker`: its internal `/health`; `frontend`: the page). `up --wait` returns only when all five are healthy.

**Why the API shares the `s3` container's network namespace:** a pre-signed video link carries the storage address, and the browser must be able to open it. The API therefore signs for `http://localhost:9000`, which is the published storage port on your computer; inside Docker `localhost` would normally be the API itself, so the API runs in the storage container's namespace (`network_mode: service:s3`), and the API's own port is published by the `s3` service. With a real bucket (R2) the address is public and none of this is needed. The worker uses the ordinary service name `s3`.

**Templates:** six DEMO templates (`infra/compose/data/registry.json` and `catalog.json`, ids `demo_*`, shared by the API and the worker): two solo, one duo, and three that always fail (no face, second photo, our side) for the failed-job screens. The API's production review would hide `mock_*` ids, hence the `demo_*` ids. The worker generates stand-in clips (a placeholder file without ffmpeg) with their real hashes at each start.

## 3. Smoke test (`node infra/compose/mytrend.mjs smoke`): last result **16/16 PASS**

All five services healthy; API health, OpenAPI and docs; the storage stand-in is private; the frontend is served; the dev sign-in (register needs 18+, login, wrong password refused, token is a JWT); the API accepts that token and refuses none or garbage and lists the 6 demo templates; **solo**: create 202, queued > processing > completed in about 5 s through PostgreSQL, the worker and storage; the signed link points at the published storage address, downloads the exact sample clip (SHA-256 equal, `video/mp4`) and answers Range with 206; the uploaded photo was deleted by the worker (HEAD 404) and the output exists; history shows the job with `video_expires_at`; **duo**: two photos, both photos deleted afterwards, video downloads; **failed jobs**: no face and second photo (photo category) and our side (service category, `can_retry`) with the fixed messages; **deletion**: video-only (204, job stays completed, link 410, repeat 204) then job delete (404 afterwards), delete-all while a job runs (409, nothing deleted) then after it finishes (200, history empty); another account sees nothing of the first and cannot delete its jobs; **persistence**: after `down` and `up` the job, its stored video (SHA-256 equal) and the test account are still there. Takes about a minute. It uses synthetic gradient images only and reads the secrets from `.env` without printing them.

`web/test/compose_definition.test.ts` (10 static checks, no Docker, in the normal suite) guards the definition: five services, no secret in the file, loopback-only ports, the database never published, ordering by health, the hardened production API, the migration list equal to `scripts/run_web_tests.py`, no GPU or RunPod anywhere in the worker, demo registry and catalog consistent and passing the production review, allowlist `.dockerignore` for the repo-root builds, helper behaviour.

## 4. Limits (what this is not)

* **Not a real generation test.** Every successful video is the same 3-second sample clip; the worker core is real but nothing is rendered. Real GPU generation needs the owner's approvals (`docs/REAL_SOLO_READINESS.md`).
* **The S3 stand-in is not Cloudflare R2:** a test double, in memory with a one-second snapshot to a volume, no CORS answers, no lifecycle rules; R2's exact behaviour is still unverified (`docs/STORAGE_READINESS.md`, `web/scripts/r2-check.mjs`).
* **The frontend is the Vite DEVELOPMENT server** with the local dev sign-in (accounts exist only on this computer), not a production build; real sign-in needs a Supabase project.
* **Schema changes need a reset:** the migrations run only when the `pgdata` volume is first created. After changing `infra/sql`, run `reset --yes`. The hosted database's pg_cron/pg_net dispatch (migrations 002, 004, 005) is not part of this stack: the mock worker polls the queue instead.
* One worker, one job at a time; the API allows 2 active jobs per user. The images are named `mytrend-api:compose`, `mytrend-compose-s3`, `mytrend-compose-worker` and `mytrend-compose-frontend` (about 1.5 GB together: 397, 326, 196 and 563 MB; plus the local PostgreSQL image). The first `up` downloads their base images and packages.
* **Not run:** the existing browser tests (`frontend/test/e2e*.mjs`) against this stack (they assume the `mock_*` template ids and the Python mock server), a real browser session by a person, Linux and macOS (only Windows with Docker Desktop was used), resource limits, Compose `develop`/watch mode.
* The default ports 8787 and 5173 are the ones the normal `npm run dev` servers use: stop those first, or change the ports in `.env`. (During testing the stack ran on 18787, 15173 and 19000 because a dev server was already using 8787 and 5173.)
