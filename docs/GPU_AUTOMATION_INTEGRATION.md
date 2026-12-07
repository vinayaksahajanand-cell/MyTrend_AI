# Automatic GPU start/stop: how it plugs into the job queue and the public API (2026-12-07)

Status: **built and fake-tested only. `auto_start_enabled` and `auto_stop_enabled` are false in every shipped file. No real Pod was started or stopped by this work, no GPU, no spend, no RunPod credential used.** Nothing here changes the public API (Session 1), the frontend or the rendering pipeline.

## The one rule: the `jobs` table is the interface
The frontend and any external application create jobs through the SAME `POST /v1/jobs`, which inserts one row into `jobs` (state `queued`). The GPU automation never talks to the API or the app. It only reads two numbers from that table and acts on the one approved Pod:

| Input | Meaning | Local worker (SQLite) | Hosted (PostgreSQL) |
|---|---|---|---|
| queued | rows with `state='queued'` | `queued_job_ids()` in `worker/local_server.py` | `public.gpu_demand()` (`infra/sql/011_gpu_demand.sql`), read by `postgres_demand` in `worker/gpu_ledger.py` |
| processing | rows with `state='processing'` | `processing_count()` (unknown or unreadable counts as 1) | same function |

Unknown demand always counts as BUSY: it never starts a Pod and never stops one for idleness. So an API outage or a database error can never switch the GPU off under a running job.

## Two engines, same behaviour (use one)
* **Local single worker** (frontend plus API on one machine): `py -3.12 -m worker.local_server --pod --lifecycle-policy <policy.json>`. Engine: `LifecycleManager` in `worker/pod_lifecycle.py`.
* **Hosted** (public API, PostgreSQL, several workers): `scripts/gpu_controller.py`. Engine: `HostedGpuController` (`worker/gpu_controller.py`) with the database ledger (single-controller lease, durable pause, claim gate migrations 010-014).

## How automatic start works
1. A job row appears (`queued`). On its next tick (every 5 s) the engine reads the demand and the Pod record (`GET /pods/{id}`).
2. Pod `RUNNING`: adopted and reused, no start call. Pod `EXITED` and `auto_start_enabled` true and the budget checks pass (rate ceiling, session cap, daily cap, restart gap): ONE `POST /pods/{id}/action {"action":"start"}` for the same approved Pod. The state flips to STARTING under a lock before the call, so concurrent ticks or jobs never send a second start.
3. Readiness, in order: Pod running and SSH reachable, identity checks (GPU, datacenter, image digest, Network Volume id mounted), models folder linked to the volume, SHA-256 and CRC of all 13 models compared with the verified manifest (no download), agent preflight. Only then is the worker "ready" and jobs are claimed. Failures back off and then pause; a Pod that never becomes ready is stopped, not left billing.
4. Jobs reuse the running Pod: one start, no second initialization, models verified once per session.

## How idle-based stop works
* Window: `idle_grace_s` in the policy (default 600 s, 0-7200, adjustable).
* A Stop is allowed only when ALL hold: `auto_stop_enabled` true, no manual hold file, 0 active runner calls, 0 `processing` rows, 0 `queued` rows, and the idle period has fully passed.
* Any queued or processing job cancels the countdown, and it restarts from zero after the queue is empty (changed 2026-12-07: previously the clock was only reset when a job finished).
* The stop is one `POST .../action {"action":"stop"}`, retried with a bound, then verified `EXITED`. A failed stop is reported (`needs_attention`) with the manual console instruction. The client has no terminate, delete or create method; model files are never touched.
* Budget exhaustion also stops an idle Pod, but never a Pod with an active or processing job.

## Manual override
Create the file `lifecycle.hold` next to the policy: nothing starts or idle-stops automatically while it exists (an owner running the Pod by hand). Delete it to resume. Starting and stopping in the RunPod console always works and is adopted at the next tick.

## What Session 1 needs (no change to its API is required)
1. Keep inserting jobs into `jobs` with states `queued` -> `processing` -> `completed`/`failed`, and keep `public.gpu_demand()` (migration 011) available. These are already the contract.
2. Do not start, stop or poll the Pod from the API process. The API only writes rows and (optionally) notifies the worker; the controller owns the Pod.
3. A job that waits for a cold start stays `queued` with the existing message "Your video is waiting in line." Expect minutes from first job to first render (Pod start plus model verification). The app should keep polling `GET /v1/jobs/{id}`; do not time jobs out client-side before about 15 minutes.
4. Stale `processing` rows block the idle stop on purpose; the existing recovery (`mytrend_recover_stale` in `infra/sql/001`, scheduled by `002`) must run, otherwise a crashed worker keeps the Pod up until the budget cap stops it.
5. Production needs the migrations 010-014 applied, `GPU_CLAIM_GATE_ENABLED=1` on every worker, and the single hosted controller (`docs/GPU_LEDGER.md`).

## Required from RunPod (nothing exists or was used)
* An API key with **read and `pods:write`** (start/stop) on the one Pod, in the environment variable `RUNPOD_API_KEY` of the controller process only. It is never logged, stored in a file, or printed. The key answered 401 when last tried, so it must be re-issued or its scope fixed by the owner.
* The existing Pod id and Network Volume id written into a private policy file (git-ignored), plus the SSH host-key pin (`scripts/ssh_pin.py`).
* Unverified RunPod facts: the exact field names in the Pod record (boot id), that a stopped Pod can always restart on the same GPU (it may not: capacity failures back off and pause), and that models on the volume survive stop/start.

## Supervised real-Pod test (NOT approved; do not run without the owner's separate written approval)
Follow `docs/PERSISTENT_GPU.md` section 6 and `docs/PHASE1B_SUPERVISED_RUNBOOK.md`. In short, owner present, about 15 minutes, cost estimate about $0.15 at $0.59/h:
1. Owner sets `RUNPOD_API_KEY` privately, runs `py -3.12 -m worker.pod_control <pod id>` (read-only) and confirms status, A40, rate, volume.
2. Private policy with `auto_start_enabled:false`, `auto_stop_enabled:false`; run `py -3.12 -m worker.pod_policy_check <policy>`; nothing starts.
3. With written approval and a cap: set `auto_start_enabled:true`, `budget_confirmed_by_owner:true` and `budget_confirmed_on`, a short `idle_grace_s` (for example 120), and create ONE queued job (or hold the Pod already running). Watch `lifecycle_status.json`: STOPPED -> STARTING -> INITIALIZING -> READY.
4. Run one render, then set `auto_stop_enabled:true`: confirm the Pod stops after the idle period and reads `EXITED`. Restart once and confirm the 13 models are still there (no download).
5. Rollback at any time: create `lifecycle.hold`, press Stop in the console, remove the key from the environment. Never Terminate.
