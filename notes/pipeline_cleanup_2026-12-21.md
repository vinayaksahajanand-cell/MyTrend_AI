# Pipeline cleanup report, 2026-12-21 (Session 1)

Scope: read-only inspection plus local files. Nothing was committed, pushed, deployed, built into an image, started on a GPU, or changed on the server. Server access was read-only (git state, pm2 list, env NAMES). CLAUDE.md was not edited (it shows as modified by someone else).

## Completed
* Created branch ref `release/stable` at `7e58837` (= `origin/main`). No merge, no checkout.
* New files (all untracked, none replaces an existing file): `docs/RELEASE_PIPELINE.md`, `docs/FEATURE_FLAGS.md`, `scripts/release/release_check.py`, `scripts/release/build_worker_image.py`, `scripts/test_release_check.py`, `infra/release/{README.md,deny_paths.txt,known_tracked_media.txt,staging.env.names.txt}`.
* Validation, run on this PC: web `tsc` PASS; web `next build` PASS; web `vitest` 723 pass, 1 fail (the known stale generated `docs/API_HANDOFF/examples/mytrend_client.mjs`, pre-existing); frontend `tsc` PASS; frontend tests 102/102; `vite build` PASS; worker unit tests 1476 run, OK, 230 skipped; release-gate tests 16/16.
* Release gate on `release/stable`: NOT READY, correctly: `worker/repair.py` exists untracked in the working directory and the image build would include it.

## Not performed
`scripts/test_worker_image.py` (needs a built image from a clean tree), `deploy-check.mjs`, the compose end-to-end stack, migration check, staging deployment (no staging environment exists).

## Open items for the owner
1. Frame-repair files are untracked, so `proud-nod-test-20261218a/b` cannot be rebuilt from git. Commit them (own commit), then rebuild with `build_worker_image.py`.
2. Merge order for the overlapping worker files vs the two lazy-fetch worktrees (docs/RELEASE_PIPELINE.md section 3).
3. 63 private videos are tracked in a repository readable without credentials.
4. The two older deploy runbooks describe Docker+Caddy; the server runs pm2+nginx.
5. Spaces key rotation owed (key was shown in screenshots).
