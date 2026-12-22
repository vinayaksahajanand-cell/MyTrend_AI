# Release pipeline: development to production without conflicts

Written 2026-12-21. This describes how the project is **actually** deployed (pm2 and nginx on the shared VPS, a RunPod Serverless worker image on GHCR) and the rules that keep experiments out of production. It is a procedure, not automation: nothing here merges, builds, pushes or deploys by itself. Every step marked OWNER needs the owner's explicit approval (CLAUDE.md approval model).

> `docs/API_DEPLOY_RUNBOOK.md` and `docs/SERVERLESS_DEPLOYMENT_SEQUENCE.md` still describe an API in Docker behind Caddy. The live server does not run that way (see section 2). Treat those two files as background for the database, storage and RunPod parts only, until they are rewritten.

## 1. Environments

| Environment | What it is | Who may change it |
|---|---|---|
| **Development** | a branch or worktree on this PC, CPU tests, local docker images, local Postgres/compose stack | Session 1 / Session 2 in their own worktrees |
| **Staging** | (a) a second RunPod endpoint on the NEW image with Max workers 0 until a test, using a test registry; (b) the compose stack `infra/compose` for API behavior. There is no second VPS | owner starts it (money), Claude prepares sheets |
| **Production** | VPS 139.59.41.68: `mytrend-api` and `mytrend-dispatcher` under pm2, static frontend under nginx, RunPod endpoint on a pinned GHCR tag | only through section 5, owner approval each time |

## 2. Existing architecture (verified read-only 2026-12-21)

* API: Next.js app in `web/`, pm2 app `mytrend-api` (`npm start -H 127.0.0.1 -p 8787`, cwd `/var/www/MyTrend_AI/web`, settings in `web/.env` mode 600), behind nginx. Shared VPS (other apps run there): never `pm2 restart all` or `pm2 update`.
* Dispatcher: pm2 app `mytrend-dispatcher` (`scripts/dispatcher.py`, `worker/dispatch.py`) sends RunPod Serverless requests (240 s per request).
* Frontend: Vite static build in `/var/www/MyTrend_AI/frontend/dist` (admin page built with `VITE_ADMIN_PAGE=1`).
* Data: `/srv/mytrend/admin_templates` (published registry and catalog), partner keys under `/srv/mytrend/secrets`, Postgres (migrations `infra/sql/001` to `015` here; the server also has a server-only `016_auth.sql`), S3-compatible storage for photos and videos.
* GPU worker: image `ghcr.io/vinayaksahajanand-cell/mytrend-worker:<tag>`, set in the RunPod console by the owner, with its own environment variables.
* Server git history differs from GitHub (server-only auth commits, merges, cherry-picks, different hashes for the same content). **Never `git checkout origin/main` or `reset --hard` on the server**: it would delete the auth feature. Deploy by merge or cherry-pick as in `notes/deploy_2026-12-16_*.md`.

## 3. Branches and session boundaries

* `main` = what GitHub holds and what the server was cut from.
* `release/stable` (created 2026-12-21 at `7e58837` = `origin/main`, no merge, nothing else changed) = the only ref that releases are cut from. A change enters it only by a reviewed merge that the owner approves, after the gate in section 4 passes on that ref.
* `feature/*` and `wip-*` = experiments. **Never release from them** (gate check R1).
* Session 2 (benchmarks, lazy template fetch) works in `.worktrees/gpu-optimization`, `.worktrees/lazy-template-fetch`, `.worktrees/lazy-plus-repair`. Session 1 does not edit those worktrees. Benchmark folders (`quality_benchmarks/`, `out/`, `experiments/`) are on the deny list (gate check R4), so benchmark tooling cannot reach production by accident.
* Integration status (2026-12-21): `feature/frame-repair` (one-frame repair, off by default, with `docs/FRAME_REPAIR.md`) and `feature/release-tooling` are merged into `release/stable` locally, not pushed. The lazy template fetch (Session 2) is NOT in `release/stable`: its work is preserved on `backup/lazy-template-fetch` (commit `26c2c6e`) and `backup/lazy-plus-repair-unique` (commit `44716a5`, the two-line resolution of the one real collision with the repair code: both add a keyword to `Worker.__init__` and to the `Worker(...)` call in `build_components`, keep both). Next for lazy fetch: a reviewed rebase of `backup/lazy-template-fetch` onto `release/stable` applying that resolution, then the tests, then a merge.

## 4. The release gate (offline, free)

```
py -3.12 -I scripts/release/release_check.py --ref release/stable --skip-clean --production-ref <commit production runs>
py -3.12 -I scripts/test_release_check.py
```

It checks: ref is not an experiment branch (R1), deploy paths have no uncommitted work (R2), every `COPY` source of the worker Dockerfile is tracked and allowed by its dockerignore (R3), no benchmark/env files in the tree (R4), no NEW tracked video/model/photo (R5, 63 old ones are a standing warning), every setting name in the code is documented in `docs/FEATURE_FLAGS.md` (R6), experimental worker switches default OFF (R7), the ref contains the commit production runs (R8; the server's own hashes differ from GitHub's, so give the local equivalent), the image tag is `YYYYMMDD-<sha7>` of that ref (R9). A release is not ready while any line says FAIL.

Further local checks to run on the release ref (all exist already): `npx tsc --noEmit` and `npx vitest run` in `web/`, `npx tsc --noEmit` and `npm test` in `frontend/`, `next build` and `vite build`, `python -m unittest discover -s worker/tests -t .`, `py -3.12 scripts/test_worker_image.py` against the new local image (offline, `--network none`), `web/scripts/deploy-check.mjs --env-file <the target env file>`, `py -3.12 scripts/consent_wording_preflight.py`, `scripts/db_migrate_check.py` for new SQL.

## 5. Deploy procedures (OWNER approval each time; Claude prepares the exact commands)

**Worker image**
1. On the release ref, clean tree: `py -3.12 -I scripts/release/build_worker_image.py` (dry run) then `--run` (local build; labels carry the commit; never pushes). Tag format `YYYYMMDD-<sha7>`.
   NOTE (2026-12-22): that script runs a plain `docker build` WITHOUT the Dockerfile's build args, so alone it makes a 179 MB python-slim image with no FaceFusion. Until the script is fixed, add `--build-arg BASE=<pinned runtime image@sha256:5594bebd...> --build-arg INSTALL_RUNPOD=1 --build-arg RUNPOD_VERSION=2.2.1 --build-arg PSYCOPG_VERSION=3.3.9` (see the header of `infra/docker/Dockerfile.worker`), then build `Dockerfile.worker-models` (13 models; context = the checkout that holds the git-ignored `infra_models/`), then the layer `infra/docker/model-layer-xseg-many/` (xseg_2 + xseg_3, needed by `occlusion_many`), then test with `--prod --baked --models 15`.
2. Run `scripts/test_worker_image.py` on it. Local only.
3. OWNER: push to GHCR (new tag, never reuse a tag).
4. OWNER: staging endpoint with Max workers 0, set the new tag, then one approved test render under the usual cap (CLAUDE.md RunPod rules).
5. OWNER: production endpoint: change the image tag only; keep the previous tag written down for rollback.
6. Only now switch on any API flag that needs the new image (`docs/FEATURE_FLAGS.md`, section A).

**API / frontend** (as in the 2026-12-16 deploy notes): backup under `/root/backups/pre-<id>-<ts>/` (env copy, `.next`, admin JSON, current commit), `git fetch`, `git merge-tree` dry run, merge or cherry-pick, temporary swap plus `NODE_OPTIONS=--max-old-space-size=1200 npm run build`, then `pm2 restart mytrend-api` only, then the health and registry checks.

**Settings (per-template quality)**: change one template's entry in the admin page, test it on that template, leave the others. The production registry is never edited by scripts.

## 6. Rollback

* Worker: set the endpoint back to the previous tag (Release list in the RunPod console), Max workers unchanged. Switch API flags that depend on the new image OFF first.
* API: `git reset --keep <commit_before.txt>` (never `--hard`), restore `.next` from the backup, `cp -p` the env backup, `pm2 restart mytrend-api` only.
* Registry: restore `admin_json.tgz` from the backup.
* Database: migrations are additive; there is no automatic down-migration. UNKNOWN whether every migration since 013 is reversible: check before applying a new one.

## 7. What is proposed but not built

A staging VPS or staging domain, a per-template worker-minimum field, a CI job that runs the gate, rewriting the two outdated runbooks, and a decision on the 63 tracked private videos in a publicly readable repository (owner decision; the gate only stops new ones).
