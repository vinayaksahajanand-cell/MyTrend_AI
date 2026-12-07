# Local API <-> worker chain (2026-12-03)

Status: **implemented and tested locally with a stand-in renderer. No FaceFusion render, no Pod, no Serverless, no upload, no cost.** Real GPU rendering is the one remaining link (section 5).

## 1. Integration gaps found

| # | Gap | State now |
|---|---|---|
| 1 | The API could only talk to PostgreSQL or an in-memory simulation; the worker only to SQLite (local) or PostgreSQL. No local store both could share, and Docker (for PostgreSQL) was not running. | **Closed:** `API_STORE=sqlite` (`web/lib/db_sqlite.ts`), same `jobs` table as `worker/jobs.py`, WAL mode. Development only, refused in production. |
| 2 | Nothing told a worker that a job was queued (`WorkerNotifier` was a no-op). | **Closed:** `WORKER_NOTIFIER=local-http` (`web/lib/worker_http.ts`): posts `{"input":{"job_id":...}}`, loopback URLs only. |
| 3 | The worker handler was only reachable through the RunPod SDK. | **Closed:** `worker/local_server.py`: loopback HTTP service around the production `Runtime.handle`, one job at a time, plus a poll loop for lost notifications and retries. |
| 4 | Storage: API and worker each had a local folder driver with the same key rules but no shared folder. | **Closed:** both point `LOCAL_STORAGE_DIR` at `out/local_chain/storage`. |
| 5 | Templates: the dev registry has no files, so a worker could not load it. | **Closed:** `scripts/local_chain_setup.py` generates stand-in clips and a worker registry with the same ids (solo, duo, three failure templates). |
| 6 | FaceFusion needs a GPU, its models and the 13-model manifest; none exist on this PC. | **OPEN (by design):** `--real` mode exists and refuses to start without FaceFusion. See section 5. |

## 2. How a job flows

```
frontend -> API route (validates, stores photos, INSERT queued row) -> notifier POST (127.0.0.1) ---+
                                                                                                      v
frontend polls GET /v1/jobs/<id>  <- row (state, progress, error_code)  <- worker core: claim, validate photo(s), verify template hash,
signed link -> /v1/media/<token>  <- outputs/<id>.mp4 in shared storage  <- render (stand-in), check, finalize, store, delete photos
```
Solo and duo use the same path: a duo job carries two photos and two 18+ confirmations; the core runs two passes (`RunSpec.source_path_2`, two face slots). Status updates (10, ..., 100 %) are written by the worker core; failures carry the production error codes and the API turns them into the user-safe messages.

## 3. Run it (three terminals, repo root unless stated; nothing leaves this computer)

```
py -3.12 scripts/local_chain_setup.py                                                      # once
py -3.12 -m worker.local_server --stand-in --env-file out/local_chain/worker.env           # terminal 1: the worker (127.0.0.1:8899)
cd web; npm run dev:chain                                                                    # terminal 2: the API on :8787 (or  -- --port 8788)
cd frontend; npm run dev                                                                     # terminal 3: the frontend as before
```
Only one `next dev` per folder can run: **stop the memory-mode API first** (the one started with `npm run dev`). Switching back is the reverse. Mock mode is untouched: `npm run dev` still uses `API_STORE=memory`.
Stand-in behaviour: the render takes `--delay` seconds (default 3), then every video is `docs/API_HANDOFF/mock_server/sample_mock_video.mp4`. The templates `mock_fail_no_face`, `mock_fail_duo`, `mock_fail_service` end in NO_FACE, NO_FACE_2 and a timeout, as in memory mode.
Tests: `npx vitest run test/local_worker.test.ts test/integration/local_chain.test.ts` (in `web/`) and `py -3.12 -m unittest worker.tests.test_local_server` (repo root). The integration test starts a real Python worker process and drives the API route handlers: solo, duo, a failed job, photo deletion, exact output bytes.

## 4. Safety

* The notifier URL must be http on 127.0.0.1, localhost or [::1]; anything else (including RunPod) stops the API at start-up. The worker service binds only to loopback and makes no outbound connection.
* `API_STORE=sqlite` and `WORKER_NOTIFIER=local-http` are refused when `NODE_ENV=production`.
* The service accepts only the production event shapes (a job id, or health); the test-only `test_submit` bootstrap stays off.
* No real person's photo is needed or used: tests and checks use generated test patterns.

## 5. Remaining blocker and the proposed next step (needs the owner's approval, spends money)

**Update 2026-12-03: the `RemotePodRunner` below is now implemented and tested locally (never run on a real Pod): see `docs/REMOTE_POD_RUNNER.md`, which also has the exact first-test steps.** Original proposal: real FaceFusion output needs the GPU. The core, store and storage stay on this PC; only the render must run on a Pod. A `RemotePodRunner` (implements `worker.runner.Runner`) that sends the photo(s) and template over the existing SSH pipe transfer to an owner-started, owner-approved Pod, runs the proven FaceFusion command there (the Session 1 / Session 2 commands, Pixel Boost 512), and fetches the MP4 back. Everything else in this document stays identical. It would need, per session: the Pod, the rate and cost cap, photo consent per `CLAUDE.md`, and the owner's final go. The production route (Supabase + R2 + Serverless, `WORKER_INTEGRATION.md` section 5) is unchanged and still needs its own approvals.
