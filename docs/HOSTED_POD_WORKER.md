# Hosted Pod worker (MVP): API -> PostgreSQL -> persistent Pod -> R2 -> API (2026-12-07)

**Status: BUILT AND TESTED ON FAKES AND THROWAWAY LOCAL SERVICES ONLY.** It has never run against a real Pod, a real database or a real bucket. No Pod was started or stopped, nothing was deployed, bought, committed or pushed.

## What it is
One process, `python -m worker.hosted_pod_worker`, that joins existing, separately tested parts. It adds no new GPU architecture (no serverless).

| Part | Reused from | Role here |
|---|---|---|
| Queue and claims | `PostgresJobStore` (`worker/store_pg.py`), claim gate (012) and ready guard (014) | reads `public.jobs` as role `mytrend_worker`; new read-only `queued_ids()` |
| Storage | `S3Storage` (`worker/storage_s3.py`) | photos in, generated MP4 out, private R2 bucket |
| Rendering | `RemotePodRunner`, `RemoteVerifiedChecker`, `PodReadiness` (`worker/remote_pod.py`) over pinned SSH | FaceFusion on the persistent Pod and its model volume, unchanged |
| Start / idle stop | `HostedGpuController` + ledger (`worker/gpu_controller.py`, migrations 010-014) | queued jobs start the approved Pod (only when allowed, below); idle Pods drain and stop; budget and pause rules unchanged |
| New glue | `worker/hosted_pod_worker.py` | `PodInfoRecorder` (remembers the Pod record the controller already reads), `HostedPodBridge` (builds the SSH session from the ledger session + that record), `HostedReadiness` (no claim unless the ledger session is `active`), `HostedPodWorker` (controller tick thread + poll loop) |

The controller and worker share one process on purpose: the controller already learns the Pod's host and SSH port from RunPod, so the RunPod key lives in one process and the worker needs no key. The poll loop is the existing `LocalWorkerService` with a pluggable queue read (also gives it the stale-job recovery of the previous change).

## Flow of one job
1. API inserts a `queued` row (role `mytrend_api`) after storing the photo in the bucket. `public.gpu_demand()` counts it.
2. Controller tick: queued demand and a stopped Pod -> ONE start of the same approved Pod, **only** if the policy has `auto_start_enabled` and `budget_confirmed_by_owner` AND the process was started with `--allow-auto-start`. Otherwise it waits for a Pod you started by hand (adopted only through the controller's own checks).
3. Readiness (pinned host key, identity, 13 model checksums, agent) -> `mark_ready` -> session `active`. Until then `HostedReadiness` returns "GPU not ready" and the database ready guard (014) refuses claims: the job stays `queued`, no attempt is used.
4. Worker claims, sends the photo over SSH, renders, verifies, uploads `outputs/<job>.mp4` to the bucket, marks `completed` (progress and errors are written to the same row; photos are deleted after the job).
5. Idle: the controller drains (claims blocked in the database), the database re-counts queued and processing rows, then ONE stop and verified `EXITED`.

## What the tests prove (and do not)
* `worker/tests/test_hosted_pod_worker.py` (13, fakes): recorder, bridge, readiness gating, queued job -> start -> ready -> claim -> completed -> idle stop, drain race, the real `RemotePodRunner` and the **unchanged consent gate** are wired, entry-point refusals.
* `worker/tests/test_hosted_pod_worker_pg.py` (2, real PostgreSQL 16 container with migrations 001-014 + loopback signed-S3 server): a job inserted as the API role is seen by the controller, left queued while the GPU is not ready or draining, claimed only when `active`, completed with an MP4 in the bucket, input photo deleted, visible to its own user only, then the idle Pod is stopped once. The renderer, Pod, readiness evidence and RunPod API are FAKES.
* Also run: `test_session_integration_pg.py` (API/controller/stale recovery) and the full existing PostgreSQL suite: 275 passed. Worker suite: 1219 passed, 212 skipped.
* **Not proven:** SSH to a real Pod, the Pod agent and FaceFusion under this process, real RunPod start/stop and its record fields, real R2 (SigV4 is tested against a loopback fake), Supabase or any managed Postgres, TLS, behaviour under real latency.

## Consent: the one thing that stops public traffic (owner decision)
The photo gate (`allowlist_gate`) is **not relaxed**: a photo whose SHA-256 is not on the ACTIVE source-image allowlist in `CLAUDE.md` is refused before it leaves the worker host and the job fails. That allowlist is the owner's process for TEST photos. Partner and public photos will therefore all fail until the owner defines how production consent is recorded and checked (for example a consent record in the database that the gate reads). I did not add a bypass. This is the main thing standing between "the pipeline works" and "a developer's job renders".

## Deployment prerequisites (all owner actions; nothing exists yet)
* A small always-on Linux machine for this process (it holds the RunPod key and the SSH key) with Python 3.12, `psycopg[binary]==3.3.9`, `openssh-client`, and the repository checkout including `CLAUDE.md`.
* PostgreSQL with migrations 001, 003, 006-014 applied, three role passwords set (`mytrend_api`, `mytrend_worker`, `mytrend_controller`), `gpu_limits` row inserted by the owner (`docs/GPU_LEDGER.md`).
* R2 bucket and a bucket-limited key; the same bucket the API uses.
* Private lifecycle policy file (git-ignored, from `docs/lifecycle_policy.example.json`) with the Pod id, Network Volume id, datacenter, image digest, SSH host-key pin (`scripts/ssh_pin.py`), rate ceiling and caps. `auto_start_enabled` and `auto_stop_enabled` stay `false` until you approve a supervised test.
* A RunPod API key with read and start/stop scope on that one Pod (the earlier key answered 401). Set in the environment of this process only.
* Environment (names only): `MYTREND_ENV=production`, `STORE_BACKEND=postgres`, `DATABASE_URL` (role `mytrend_worker`), `GPU_CLAIM_GATE_ENABLED=1`, `STORAGE_BACKEND=s3`, `S3_ENDPOINT`, `S3_BUCKET`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `GPU_LEDGER_DATABASE_URL` (role `mytrend_controller`), `RUNPOD_API_KEY`, `TEMPLATES_JSON`, `TEMPLATES_ROOT` (templates and registry from the licensed set), optional `MODEL_MANIFEST_SHA/CRC`, `WORK_DIR`.
* Commands (nothing contacts a service for `--check`):

      py -3.12 -m worker.hosted_pod_worker --policy /etc/mytrend/policy.json --check
      py -3.12 -m worker.hosted_pod_worker --policy /etc/mytrend/policy.json --run                       # observe only: never starts a Pod
      py -3.12 -m worker.hosted_pod_worker --policy /etc/mytrend/policy.json --run --allow-auto-start    # ONLY after the owner's written approval of a supervised test

## Owner decisions
1. Production consent model (above): without it public photos fail by design.
2. Approval and limits of the supervised real-Pod test, and then of `--allow-auto-start` (a paid start). Never Terminate.
3. Licensed templates, retention days, per-key caps (see `docs/API_DEPLOY_RUNBOOK.md`).
4. Where this process runs (one machine, one instance: the controller lease allows only one active controller).
