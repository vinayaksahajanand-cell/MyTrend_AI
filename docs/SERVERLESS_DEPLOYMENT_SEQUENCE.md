# Serverless deployment: ordered sequence, template publishing, and what the owner must provide (PREPARED 2026-12-07, NOTHING EXECUTED)

Nothing here was run against any real service. No account, bucket, database, endpoint, image push, deployment or spend exists because of this file. `[APPROVE]` marks a step that creates something, uploads something or spends money: do it only when you decide to. Details live in `docs/SERVERLESS_DEPLOY_RUNBOOK.md`, `docs/API_DEPLOY_RUNBOOK.md`, `docs/R2_SETUP_GUIDE.md`, `docs/SUPABASE_SETUP.md`, `docs/SERVERLESS_TEST_PLAN.md`; this file fixes the ORDER and the gaps they left.

## 1. Template upload and publish (the Admin/Dev issue)

**What was wrong.** The Template Admin (`frontend/devadmin.ts`, route `#/admin`, `npm run dev` only) is a development tool. An upload is stored at `out/dev_admin/uploads/<id>/<sha256>.mp4`, and the admin lists it in a LOCAL pair `out/dev_admin/local_api/{registry,catalog}.json`. Nothing there reaches a deployed API or the Serverless worker, and the local entry could not be used anyway: its `file` is a nested path (the worker's bucket layout is flat), and the video has **no baked AI label** (`label_region`), which the worker's finalizer requires (without it every render fails `PROVENANCE_FAILED`). The worker reads `templates/registry.json` + `templates/<file>.mp4` from the R2 bucket (`worker/template_sync.py`); the API reads a registry + catalog file pair.

**What now exists:** `scripts/publish_template.py` (tested: `worker/tests/test_publish_template.py`, 10 tests). It is the only bridge from admin to production.

| Where | What |
|---|---|
| Admin upload (PC) | `out/dev_admin/uploads/<id>/<sha256>.mp4` + `state.json` (validation, rights review) |
| `build` (offline, free) | refuses unless the stored file still has its recorded SHA-256, validation is `pass` for exactly that SHA, rights are `rights_cleared` for exactly that SHA, length <= 10 s. Bakes the AI label, names the file `<id>-<12 hex of its sha>.mp4`, writes the bundle `out/publish/<stamp>/` |
| Bundle -> bucket | `templates/registry.json`, `templates/<file>.mp4` (by `apply`, uploaded videos first, registry last) |
| Bundle -> API | `api/registry.json` (**byte-identical** to the worker's registry: same ids, faces, SHA-256) and `api/catalog.json` (title, description, slot labels, order) |
| Pin | `TEMPLATES_REGISTRY_SHA256` printed by build; set it on the worker endpoint so a tampered registry in the bucket is refused |

`verify` re-checks a bundle the way the worker and API will read it (registry loads, every hash, the real start-up sync against a folder that mimics the bucket, catalog and registry list the same ids, duo slot labels). The API's strict production catalog accepts a built bundle (checked once on a synthetic bundle).

**Exact steps to upload and publish a template**
1. Prepare an original or licensed 9:16 MP4, 720x1280 or 1080x1920, 30 fps, at most 10 s, with the right number of faces (1 or 2).
2. `cd frontend && npm run dev`, open `http://localhost:5173/#/admin`. Pick the candidate (or a proposed one) and upload the MP4.
3. In the admin run **validation** (must end `pass`) and record the **rights review** as `rights_cleared` with reviewer, date and basis. Re-uploading a different file resets both.
4. Build: `py -3.12 scripts/publish_template.py build --ids <id1>,<id2>` (add `--base-dir out/publish/<earlier stamp>` to keep templates published before; bundles are cumulative). It prints one line per id and `TEMPLATES_REGISTRY_SHA256=...`.
5. Look at the labelled video in `out/publish/<stamp>/templates/` (the label is bottom-right).
6. `py -3.12 scripts/publish_template.py verify --bundle out/publish/<stamp>` must print `OK`.
7. `[APPROVE]` Upload to R2 (needs the bucket WRITE token on your PC only; the worker gets a different token):
   `S3_ENDPOINT=... S3_BUCKET=<bucket> S3_ACCESS_KEY_ID=... S3_SECRET_ACCESS_KEY=... py -3.12 scripts/publish_template.py apply --bundle out/publish/<stamp> --confirm-bucket <bucket>` (it refuses a mismatched bucket, refuses to drop ids already published unless `--allow-removal`, reads the registry back and compares its hash).
8. Copy `out/publish/<stamp>/api/registry.json` and `api/catalog.json` to the API host's data folder (`TEMPLATE_REGISTRY_PATH`, `CATALOG_PATH`). The API reloads them on change; no restart needed.
9. Set the new `TEMPLATES_REGISTRY_SHA256` on the RunPod endpoint (the registry hash changes with every publish) and let the worker restart (new request after the workers idle out).
Current admin state (checked): 0 of 17 candidates are publishable: every one is `needs_review` for rights except `dr_duo_couch_banter` (rights cleared, but validation `fail`). Nothing can be published until you review rights and validations pass. Previews (`preview_url`) must be https and hosted somewhere; none is published (the API lists the template without one).

## 2. Deployment sequence (commands in order)
Placeholders `<...>` are yours. Secrets are typed by you, never stored in the repository.

**0. Local, before anything (free)**
- Worker image: the old `mytrend-worker:sls-verify-models` was built BEFORE the consent gate and does **not** contain `worker/consent.py`. Rebuilt locally from current code as `mytrend-worker:sls-consent-1` (base `mytrend-worker:sls-consent-base`); see section 4. Do not push the old image.
- Settle the consent wording id (section 3, item 1), then `py -3.12 -I scripts/consent_wording_preflight.py --api-env <api.env> --worker-env <worker.env>` must print `OK`.

**1. Cloudflare R2** `[APPROVE]` (`docs/R2_SETUP_GUIDE.md`)
1. Create a private bucket `<bucket>`; tokens: (a) API: object read/write on the bucket; (b) worker: object read/write on the bucket; (c) PC-only write token for publishing templates (may be the same as (a) if you accept that).
2. Lifecycle rules: delete `uploads/` after 1 day; delete `outputs/` after `<VIDEO_RETENTION_DAYS>` days.
3. `cd web && node --env-file=<api.env> scripts/r2-check.mjs --plan`, then without `--plan` (synthetic bytes only).

**2. Supabase PostgreSQL + Auth** `[APPROVE]`
1. Create the project (region near RunPod/users). Settings: use the session pooler (port 5432); note the project ref.
2. Migrations as admin, in this order (all idempotent, no passwords inside):
   `for f in 001_jobs 003_dispatch 006_duo 007_api 008_reports 009_delete 010_gpu_controller 011_gpu_demand 013_gpu_pause 012_gpu_claim_gate 014_gpu_ready_gate 015_photo_consent 004_pg_net_dispatch; do psql "<ADMIN_DATABASE_URL>" -v ON_ERROR_STOP=1 -f infra/sql/$f.sql; done`
   (004 needs the `pg_net` extension and Vault; optional `002_pg_cron_recovery.sql`; **never 005 yet**.)
3. Passwords: `ALTER ROLE mytrend_api|mytrend_worker|mytrend_dispatcher|mytrend_controller PASSWORD '<random>'` (controller: random, discarded).
4. Auth: enable email sign-up; decide email confirmation (on = users confirm before first sign-in). Note the **anon (public) key**. The API verifies tokens with `AUTH_JWKS_URL=https://<ref>.supabase.co/auth/v1/.well-known/jwks.json`, `AUTH_ISSUER=https://<ref>.supabase.co/auth/v1`.
5. Publish templates (section 1, steps 7-9) now that the bucket exists.
6. Dispatch verification `docs/SUPABASE_VERIFICATION_RUNBOOK.md` V1-V9 on a throwaway project with dummy secrets BEFORE enabling dispatch in production.

**3. Worker image to GHCR** `[APPROVE]`
```
echo <GITHUB_PAT_write:packages> | docker login ghcr.io -u <github-user> --password-stdin
docker tag mytrend-worker:sls-consent-1 ghcr.io/<github-user>/mytrend-worker:sls-consent-1
docker push ghcr.io/<github-user>/mytrend-worker:sls-consent-1        # keep the package PRIVATE; note the printed digest sha256:...
```
Then create a read-only (`read:packages`) token for RunPod's registry credentials.

**4. RunPod Serverless endpoint** `[APPROVE]` (console; settings in `docs/SERVERLESS_TEST_PLAN.md` section 3)
Image `ghcr.io/<github-user>/mytrend-worker@sha256:<digest>`, one A40-class GPU, active workers 0, max workers 1 (first test), execution timeout 300 s, container disk 30 GB, idle 30 s, FlashBoot off, CUDA 13.2+ if filterable. Environment (names, from `SERVERLESS_DEPLOY_RUNBOOK.md` section 3): `MYTREND_ENV=production`, `STORE_BACKEND=postgres`, `GPU_CLAIM_GATE_ENABLED=1`, `STORAGE_BACKEND=s3`, `S3_ENDPOINT`, `S3_BUCKET`, `S3_REGION=auto`, `TEMPLATES_SOURCE=storage`, `TEMPLATES_REGISTRY_SHA256=<pin>`, `JOB_TIMEOUT_S=120`, `EXECUTION_BUDGET_S=200`, `RATE_PER_HOUR=<console rate>`, `CONSENT_WORDING_VERSIONS=<approved id>`. Secrets typed in the console: `DATABASE_URL` (role `mytrend_worker`, `sslmode=require`), `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`. Not set: `ENABLE_TEST_SUBMIT`, `TEST_SUBMIT_ALLOWED_SHA256`, `JOBS_DB_PATH`, `LOCAL_STORAGE_DIR`. Send one `health` request (cold start, GPU, `cuda_active:true`). Note the endpoint id.

**5. Public API** `[APPROVE]` (`docs/API_DEPLOY_RUNBOOK.md` sections 4-8; one host with Docker, Caddy for HTTPS)
```
sudo install -d -m 700 /etc/mytrend && sudo cp web/production.env.example /etc/mytrend/api.env && sudo chmod 600 /etc/mytrend/api.env     # then fill it in
cd web && node scripts/deploy-check.mjs --env-file /etc/mytrend/api.env          # must end OK (now also accepts the AUTH_JWKS_URL setup)
docker build -t mytrend-api:<release> web
docker run -d --name mytrend-api --restart unless-stopped --init -p 127.0.0.1:8787:8787 --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges --env-file /etc/mytrend/api.env -v /srv/mytrend/data:/app/data:ro -v /srv/mytrend/secrets/partner_keys.json:/app/secrets/partner_keys.json:ro mytrend-api:<release>
```
API env for the browser app: `AUTH_ISSUER`, `AUTH_JWKS_URL` (and NO `AUTH_JWT_SECRET`), `API_CORS_ORIGINS=https://<frontend-origin>`, `CONSENT_WORDING_VERSION=<same approved id>`, `DATABASE_URL_API` (role `mytrend_api`), `S3_*` (API token), `TEMPLATE_REGISTRY_PATH`/`CATALOG_PATH` (the bundle's `api/` files), `VIDEO_RETENTION_DAYS`, `TRUST_PROXY=1`. Partner keys (optional, same API): `PARTNER_KEYS_PATH` + `node scripts/partner-key.mjs create ...`. DNS `A api.<domain>`; Caddyfile in the runbook. Check `curl https://api.<domain>/v1/health` and `/v1/templates`.

**6. Dispatch on** (only after V1-V9 passed and one supervised test per `docs/SERVERLESS_FIRST_TEST.md` section 6): store `runpod_api_key` and `runpod_endpoint_id` in Supabase Vault, run `infra/sql/005_pg_net_schedule.sql`.

**7. Frontend** `[APPROVE]` (static site; any static host, e.g. Cloudflare Pages)
```
cd frontend
# build-time values (public only), in the host's build settings or a local .env.production:
#   VITE_API_BASE_URL=https://api.<domain>   VITE_GENERATION_MODE=real
#   VITE_SUPABASE_URL=https://<ref>.supabase.co   VITE_SUPABASE_ANON_KEY=<anon public key>
#   VITE_CONSENT_AGE_TEXT=<approved text>   VITE_CONSENT_RIGHTS_TEXT=<approved text>
npm ci && npm run build          # output: frontend/dist
# upload dist/ to the static host (e.g. npx wrangler pages deploy dist --project-name <name>)
```
Then add the frontend's exact https origin to the API's `API_CORS_ORIGINS`. A production build contains no dev admin, no dev sign-in and, without both consent texts, no upload form.

## 3. What only you can provide
1. **Approved consent wording and its id** (legal approval): the two texts (`VITE_CONSENT_AGE_TEXT`, `VITE_CONSENT_RIGHTS_TEXT`) and the id for `CONSENT_WORDING_VERSION` (API) = one of `CONSENT_WORDING_VERSIONS` (worker). I wrote none.
2. **At least one rights-cleared template**: original or licensed MP4(s); rights review and validation in the admin (nothing is publishable today).
3. **Accounts/approvals** (each `[APPROVE]` above): Cloudflare (R2), Supabase, GitHub (PAT `write:packages`; your username for the GHCR path), RunPod (new API key: the earlier one returned 401; endpoint creation; registry credential with `read:packages`), an API host with Docker + a domain, a static host for the frontend.
4. **Values:** bucket name, R2 endpoint and tokens (3), `VIDEO_RETENTION_DAYS`, the four database role passwords, Supabase ref + anon key, domain names (`api.` and the app), endpoint cost limits (`RATE_PER_HOUR`, max workers, a total spend cap for the first test), email-confirmation choice, whether to pin the registry hash (recommended; means updating the endpoint after every publish).
5. **Decisions already listed as open:** retention/erasure of consent records, partner agreements, takedown process.

## 4. Remaining blockers (exact)
1. Consent wording not approved (items above) - blocks any real user traffic.
2. No publishable template (0 of 17).
3. Image: `mytrend-worker:sls-consent-1` is built locally only; not pushed; not run on a GPU. The previous image lacked the consent gate.
4. RunPod API key invalid (401 earlier); endpoint not created.
5. Supabase dispatch (`pg_net`/Vault) unverified on a real project (V1-V9).
6. New and untested against a real Supabase: the production sign-in in `frontend/src/auth.ts` (Supabase REST; no token refresh: the session lasts the token's life, about an hour, then the user signs in again).
7. Never run end to end: real R2, real Supabase, real Serverless render (`SERVERLESS_FIRST_TEST.md`).
8. Free-tier/pricing facts for RunPod, Supabase, Cloudflare and GHCR are second-hand until you confirm them in the consoles.
