# The API as a plain Node.js container (2026-12-03)

Why a plain container: a two-photo upload is about 20 MB, above serverless request-body limits (`web/README.md`). Files: `web/Dockerfile`, `web/.dockerignore`, `web/scripts/container-smoke.mjs` (`npm run container:smoke`), `web/test/container_definition.test.ts`. Nothing was deployed, pushed or paid for; the image exists only on this PC (`mytrend-api:smoke`, about 397 MB).

## 1. Build and run

```
docker build -t mytrend-api web                      # context = the web/ folder; downloads the node:22-bookworm-slim base image and the npm packages
docker run --rm --init -p 8787:8787 --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges --env-file <your env file> -v <catalog folder>:/app/data:ro mytrend-api
```
* **Multi-stage**: `npm ci` -> `next build` with `NEXT_STANDALONE=1` (the only switch; `next.config.mjs` is unchanged for `npm run dev/build/start`) -> a runner holding only the standalone server, `.next/static` and `openapi/`. No dev dependencies, no package manager, no tests, no `.env*`, no local storage in the image (`.dockerignore`, checked by `web/test/container_definition.test.ts`).
* **Runs as the non-root user `node`**, `NODE_ENV=production`, port 8787 (`PORT`, `HOSTNAME=0.0.0.0` are overridable), read-only root filesystem works (the server needs no writable path for this API).
* **Pin the base image** for releases: build with `--build-arg NODE_IMAGE=node:22-bookworm-slim@sha256:<digest>` (the digest was not recorded; take it from your registry when you cut a release). Base image updates and a vulnerability scan are not part of this work (NOT DONE).

## 2. Configuration: environment variables only (the image holds none)

Names and meaning: `web/.env.example`. In the container `NODE_ENV=production`, so the production rules apply and a missing or unsafe value makes the API **fail closed** (every request 503, health 503, container `unhealthy`; the answer carries no detail, the log never prints a secret).

| Needed | Variables |
|---|---|
| Authentication | `AUTH_ISSUER`, `AUTH_AUDIENCE` (default `authenticated`), exactly one of `AUTH_JWT_SECRET` (HS256, 32+ characters) or `AUTH_JWKS_URL` |
| Job database | `DATABASE_URL_API` (the least-privilege role `mytrend_api`; migrations 001, 003, 006, 007, 008, 009 applied by the owner) |
| Storage | `STORAGE_DRIVER=s3` (default in production), `S3_ENDPOINT`, `S3_BUCKET`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `S3_REGION` (default `auto`). `local` storage, the in-memory and SQLite stores and `WORKER_NOTIFIER=local-http` are refused in production |
| Templates | `TEMPLATE_REGISTRY_PATH`, `CATALOG_PATH` (files you mount, for example at `/app/data`; the image ships none), optional `TEMPLATE_FILES_ROOT` |
| Browsers | `API_CORS_ORIGINS` = exact origins (a `*` is refused in production) |
| Tuning | `VIDEO_RETENTION_DAYS`, `VIDEO_LINK_TTL_SECONDS`, `TRUST_PROXY=1` only behind a proxy that appends the client address, `RATE_LIMIT_*`, `API_DOCS=0` to switch the docs routes off, `PORT` |

Pass secrets through the orchestrator's secret store or `--env-file`, never `ARG`/`ENV` in the Dockerfile and never baked into the image (a test fails if the Dockerfile names one).

## 3. Health check and shutdown

* **HEALTHCHECK** (Docker): `GET http://127.0.0.1:$PORT/v1/health` every 30 s, 5 s timeout, 20 s start period, 3 retries; healthy only on HTTP 200, which means the server answers AND the configuration is valid AND the job database answers. Orchestrators that ignore `HEALTHCHECK` (Kubernetes) should probe `GET /v1/health` themselves (liveness and readiness).
* **Shutdown**: `STOPSIGNAL SIGTERM`. The Next.js server handles SIGTERM itself: it stops accepting connections, lets in-flight requests finish, and exits with **code 143** (128 + 15, Next.js's own convention; not 0). 137 would mean it was killed after the timeout. Give a drain period of 10 to 30 s (`docker stop -t 30`). `--init` (tini) is optional: PID 1 handled the signal correctly without it in the test.

## 4. Local smoke test (`npm run container:smoke` in `web/`, `--skip-build` to reuse the image)

Needs Docker and the local `postgres:16-alpine` (never pulled by the script). It starts a THROWAWAY PostgreSQL with the project's migrations on a private network, runs the image in production mode (read-only, no capabilities, non-root) and checks, last run **18/18 PASS**:
image config (non-root user, HEALTHCHECK, SIGTERM, production) and no `.env`/test/local-storage files inside; startup and Docker status `healthy`; `GET /v1/health` 200 with `X-Request-Id`, `nosniff`, no `X-Powered-By`; authentication (no token 401, garbage 401, a freshly minted token 200); the database reachable (`GET /v1/jobs` 200); `GET /v1/openapi.yaml` served from inside the image; CORS allow and deny; uid != 0; no secret in the log; `PORT=9100` honoured with the health check following it; five invalid production configurations fail closed (AUTH_ISSUER missing, DATABASE_URL_API missing, in-memory store, local storage, wildcard CORS: 503, no detail, `unhealthy`, no secret in the log); graceful shutdown (a request still in flight when `docker stop` arrives is answered, then the container exits by itself in 1.8 s with 143; an idle stop takes 0.3 s). Everything it creates is removed afterwards.

The default test suite does not run it (it needs Docker and an image build); `web/test/container_definition.test.ts` is the always-on static part.

## 5. The whole stack in Compose

`docs/COMPOSE.md`: PostgreSQL + this API image + a mock worker + the frontend + a local storage stand-in, one command (`node infra/compose/mytrend.mjs up`), smoke test 16/16.

## 6. Not verified / not done

* Against a REAL PostgreSQL (Supabase) and a REAL bucket: the smoke test uses a throwaway local database and a never-contacted storage endpoint; storage behaviour is covered by `docs/STORAGE_READINESS.md`.
* Multi-architecture builds, an image registry push (GHCR or other: needs your approval), image signing and vulnerability scanning, base-image digest pinning, resource limits (memory/CPU) for the chosen host, TLS (terminate it at the proxy), the edge rate limit.
* The production catalog files: the image ships none; the production review withholds mock and placeholder templates (the smoke run lists 0 templates for that reason).
