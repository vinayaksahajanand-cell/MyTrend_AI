# Partner API: production deployment runbook (PREPARED 2026-12-07, NOT EXECUTED)

Nothing here has been run. No host, database, bucket or domain exists or was bought. Commands are for the OWNER (or Claude with the owner's step-by-step approval). Every `<...>` is a value only the owner has; never paste one into a repository, chat or log.

## 0. What goes live, and what does not
**Smallest architecture (API only, no frontend):**

    developer's server --HTTPS--> Caddy (TLS) --> mytrend-api container (1 instance) --> PostgreSQL 16  (jobs)
                                                                                    \--> S3-compatible bucket (videos, private)

* The existing image `web/Dockerfile` (Next.js standalone, health check, non-root). No frontend, no RunPod key, no GPU secret in this container.
* **Honest limit:** this makes the API reachable and testable. **Real videos need a worker and a Pod** (section 9). Until then a job stays `queued`. Production also withholds every private or unlicensed template (strict catalogue), so `GET /v1/templates` lists only what you supply as licensed (section 4).

## 1. Accounts you need (owner decisions: see the table at the end)
1. A Linux host with Docker (any VPS; 1 vCPU / 1 GB is enough for the API) or a container platform that accepts a 20 MB request body.
2. PostgreSQL 16 (Supabase, Neon, or the same VPS with a managed backup). Plain Postgres works: the SQL only touches `anon`/`authenticated` roles if they exist.
3. An S3-compatible bucket (Cloudflare R2 recommended: `docs/R2_SETUP_GUIDE.md`), private.
4. A domain name and DNS you control, for `api.<your-domain>`.

## 2. Database (same database for API, worker and GPU controller)
Run as the database admin, in this order. All files are idempotent and contain no password.

    psql "<ADMIN_DATABASE_URL>" -f infra/sql/001_jobs.sql      # table jobs, recovery functions, role mytrend_worker
    psql "<ADMIN_DATABASE_URL>" -f infra/sql/003_dispatch.sql
    psql "<ADMIN_DATABASE_URL>" -f infra/sql/006_duo.sql
    psql "<ADMIN_DATABASE_URL>" -f infra/sql/007_api.sql       # role mytrend_api (least privilege, row-level security)
    psql "<ADMIN_DATABASE_URL>" -f infra/sql/008_reports.sql
    psql "<ADMIN_DATABASE_URL>" -f infra/sql/009_delete.sql
    # GPU controller and claim gate (Session 2 owns the decision to enable them; applying is harmless): 010, 011, 012, 013, 014
    psql "<ADMIN_DATABASE_URL>" -c "ALTER ROLE mytrend_api WITH PASSWORD '<24+ random letters and digits>';"
    psql "<ADMIN_DATABASE_URL>" -c "ALTER ROLE mytrend_worker WITH PASSWORD '<another random value>';"
    # later, with 010: ALTER ROLE mytrend_controller WITH PASSWORD '<third random value>';

Three roles, three passwords, one `public.jobs` table: the API inserts `queued` rows, the worker claims and finishes them, the controller only counts them (`public.gpu_demand()`). Use TLS (`sslmode=require`); on a pooler use SESSION mode (port 5432), not transaction mode. Turn on automatic daily backups and point-in-time recovery if the plan offers it. Recovery of dead workers' jobs: `docs/SUPABASE_SETUP.md` section 7 (`002_pg_cron_recovery.sql` or a running janitor).

Verify (admin): `SELECT count(*) FROM public.jobs;` and `SELECT relrowsecurity FROM pg_class WHERE oid='public.jobs'::regclass;` returns `t`.

## 3. Video storage (persistent)
Requirement: durable object storage, because the API container filesystem is read-only and a worker on a Pod is temporary. The code already supports it (`STORAGE_DRIVER=s3`, presigned download links, retention check).
1. Create a PRIVATE bucket and an access key limited to that bucket (read and write objects only).
2. Decide `VIDEO_RETENTION_DAYS` (owner decision; `30` in the example file is only a placeholder) and set the SAME number as a bucket lifecycle rule (R2: Settings, Object lifecycle) so videos are reclaimed even if no one runs the sweep.
3. Check from your machine (writes and deletes synthetic bytes only): `cd web; node --env-file=<api.env> scripts/r2-check.mjs --plan` then `... scripts/r2-check.mjs`.
4. The GPU worker needs its own bucket key in ITS environment (never in the API's file).

## 4. Environment, secrets and partner keys
1. Create the private file outside the repository: `sudo install -d -m 700 /etc/mytrend && sudo cp web/production.env.example /etc/mytrend/api.env && sudo chmod 600 /etc/mytrend/api.env`, then fill it in with an editor.
   * `AUTH_JWT_SECRET`: `openssl rand -hex 32`. **Partner-only mode:** this secret is never shared, so no end-user token can exist; only partner keys work.
   * `AUTH_ISSUER=https://api.<your-domain>`; `API_CORS_ORIGINS` empty (server-to-server); `TRUST_PROXY=1` (Caddy appends the client address); run **one** instance (rate limits are per instance).
2. Check offline (prints names, never values): `cd web && node scripts/deploy-check.mjs --env-file /etc/mytrend/api.env` (also `npm run deploy:check -- --env-file ...`). It must end with `OK`.
3. Templates: put the licensed registry, catalogue and video files in `/srv/mytrend/data` (read-only mount; `TEMPLATE_REGISTRY_PATH=/app/data/registry.json`, `CATALOG_PATH=/app/data/catalog.json`). Production withholds restricted, placeholder and mock templates, so an empty list means nothing licensed was supplied (`npm run catalog:check`).
4. Partner keys (the secret is printed ONCE; give it to the developer over a private channel, never email-in-clear to a list):

       cd web
       node scripts/partner-key.mjs create --name "<developer or company>" --expires <YYYY-MM-DD> --file /srv/mytrend/secrets/partner_keys.json
       chmod 600 /srv/mytrend/secrets/partner_keys.json
       node scripts/partner-key.mjs list   --file /srv/mytrend/secrets/partner_keys.json
       node scripts/partner-key.mjs revoke --id <8 hex> --file /srv/mytrend/secrets/partner_keys.json    # effective on the next request, no restart

   Mount the file read-only (section 5). One key per developer so a leak is revoked alone.

## 5. Build and run
    docker build -t mytrend-api:<release> web
    docker run -d --name mytrend-api --restart unless-stopped --init -p 127.0.0.1:8787:8787 \
      --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges \
      --env-file /etc/mytrend/api.env \
      -v /srv/mytrend/data:/app/data:ro -v /srv/mytrend/secrets/partner_keys.json:/app/secrets/partner_keys.json:ro \
      --log-opt max-size=10m --log-opt max-file=5 mytrend-api:<release>
    docker ps --filter name=mytrend-api      # STATUS must become "healthy"

Pin the base image for releases (`--build-arg NODE_IMAGE=node:22-bookworm-slim@sha256:<digest>`). A registry push is not needed for one host (build on it); a GHCR push needs the owner's approval.

## 6. Public HTTPS and domain
1. DNS: an `A` record `api.<your-domain>` to the host's IPv4 (and `AAAA` for IPv6).
2. Caddy (automatic Let's Encrypt certificate), `/etc/caddy/Caddyfile`:

       api.<your-domain> {
           request_body { max_size 25MB }
           reverse_proxy 127.0.0.1:8787
           log { output file /var/log/caddy/mytrend.log }
       }

   `sudo systemctl reload caddy`. Open only ports 80 and 443 in the firewall (not 8787).
3. Published address: when the domain exists, edit the `servers:` block of `docs/API_HANDOFF/openapi.yaml` (currently a localhost mock and `https://STAGING_BASE_URL_TO_BE_PROVIDED`), then `cd web && npm run sync:openapi && npm run check:openapi`, rebuild the image. Update the banner of `docs/API_HANDOFF/partner_kit/README.md` ("local only") at the same time. Do NOT do this before the URL is real.

## 7. Health, logs, monitoring
* Health: `curl -fsS https://api.<your-domain>/v1/health` returns `{"status":"ok"}` only when configuration is valid AND the database answers (no detail is ever returned). The container health check uses the same route.
* Logs: `docker logs mytrend-api` (rotated by the flags above). Errors print `api_error <request id> <error class>` only: no message, photo, key or token. Every response carries `X-Request-Id`; ask developers to quote it.
* Monitoring (free tier is enough): an uptime monitor (UptimeRobot or Better Stack) on the health URL, alert by email at 2 failed checks; a daily provider alert on database and bucket usage; `docker events` or the host's own alert on container restarts. Alert on `queued` jobs older than 15 minutes: `SELECT count(*) FROM public.jobs WHERE state='queued' AND created_at < public.mytrend_now()-900;` (read it with the controller or an admin role, not the API role).
* Abuse: the limits per key and per end user are in section 4 of `docs/API_HANDOFF/PUBLIC_API_GUIDE.md`; revoke a key to cut a caller off.

## 8. Smoke test (after deploy, with a throwaway key made for the test and revoked afterwards)
    export B=https://api.<your-domain>; export K=<test key>
    curl -fsS $B/v1/health
    curl -fsS -H "Authorization: Bearer $K" -H "X-Mytrend-End-User: smoke-1" $B/v1/templates
    curl -s -o /dev/null -w "%{http_code}\n" $B/v1/templates                    # expect 401
    # one job with a synthetic adult-free test image is NOT needed to prove the API: stop here unless the owner approves a real run
Then run the developer kit against it: `cd docs/API_HANDOFF/partner_kit; MYTREND_API_BASE_URL=$B MYTREND_PARTNER_KEY=$K node partner_example.ts`.

## 9. Worker and GPU controller on the same database
Built 2026-12-07 (tested on fakes and throwaway local services only, never on a real Pod): **`worker/hosted_pod_worker.py`**, one process that runs the GPU controller and the worker against THIS database and bucket and the persistent Pod. Full description, prerequisites and the commands: `docs/HOSTED_POD_WORKER.md`.
* Roles: API `mytrend_api`, worker `mytrend_worker`, controller `mytrend_controller`; one `public.jobs` table; migrations 001, 003, 006-014.
* Start `--check` first (offline), then `--run` (never starts a Pod), and `--run --allow-auto-start` only after your written approval of a supervised test.
* **Consent:** the photo allowlist gate is unchanged, so partner/public photos are refused until you decide the production consent model. Until then the API works as a sandbox and real renders stay limited to allowlisted test photos.
* Not proven on a real Pod: SSH/FaceFusion leg, RunPod start/stop, real R2 and managed Postgres.

## 10. Rollback and safety
* Stop public access instantly: `docker stop -t 30 mytrend-api` (or `sudo systemctl stop caddy`). Revoke one caller: `partner-key.mjs revoke`. Cut database access: `ALTER ROLE mytrend_api NOLOGIN;`.
* Redeploy a previous image tag: `docker rm -f mytrend-api` and run section 5 with the old tag. The database migrations are additive; rollback files are in `infra/sql/rollback/`.
* 18+ and consent: unchanged. The API still requires `age_confirmed=true` (and `age_confirmed_2`) on every job, and the partner's attestation duty is in the developer kit. Do not add a way around it.

## Owner decisions and paid services (nothing is bought until you approve)
| Item | Typical cost class | Decision needed |
|---|---|---|
| Host (VPS or container platform) | small monthly fee | provider, region |
| PostgreSQL (managed) | free tier for testing, monthly fee for production | provider, plan, region, backups |
| Object storage (R2) | free tier first, then per GB | bucket, retention days |
| Domain + DNS | yearly fee | name |
| Licensed templates | n/a | which templates may be public (production withholds the private test footage) |
| Worker route (serverless or hosted Pod worker) | GPU usage | choose (a) or (b) above; GPU spend needs your approval |
| Per-key daily caps, pricing, terms of use for developers | n/a | not decided |
