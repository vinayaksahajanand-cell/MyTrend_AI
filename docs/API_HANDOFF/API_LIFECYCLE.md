# Job lifecycle, retries, timeouts and stale jobs (verified against the code, 2026-12-04)

Every statement here was checked against the named code or test. **Implemented** means the code exists and passes the local tests; **runs today** means something actually executes it. Nothing is deployed, so
the scheduled safety nets below are implemented but **not running anywhere yet**.

## 1. States and transitions

The app sees four states (`GET /v1/jobs/{id}`): `queued`, `processing`, `completed`, `failed`. `progress` is 0 to 100.

| From | To | Who does it | When | Evidence |
|---|---|---|---|---|
| (none) | `queued` | API `POST /v1/jobs` | request accepted, photos stored, row inserted (`202`, `created: true`) | `web/lib/service.ts`, `web/test/api.test.ts` |
| `queued` | `processing` | worker claim | a worker picks the job; `attempts` goes up by 1, the worker gets a 300 s lease | `worker/store_pg.py` (claim) |
| `processing` | `completed` | worker | output verified and stored; `progress` 100, `finished_at` set | `worker/` |
| `processing` | `failed` | worker | any failure: the raw error code is mapped to `message`, `category`, `can_retry` | `web/lib/jobs.ts publicView` |
| `processing` | `queued` | recovery (`mytrend_recover_stale`) | the worker stopped sending heartbeats and its lease ran out, and fewer than 2 attempts were used (`error_code` is left as `WORKER_LOST` internally) | `infra/sql/001_jobs.sql` |
| `processing` | `failed` (`WORKER_LOST`) | recovery | lease ran out and 2 attempts are used up | same |
| `queued` or `processing` | `failed` (`EXPIRED`) | worker janitor, or `mytrend_expire_old` | the job is older than 24 h (`max_job_age_s`) | `worker/janitor.py`, `infra/sql/001_jobs.sql` |
| `queued` | `failed` (`EXPIRED`) | API queue-age sweeper | **local and development stores only**, and only when `QUEUE_MAX_AGE_SECONDS` is set (60 to 604800 s); the photos are deleted too | `web/lib/queue_age.ts`, `web/test/queue_age.test.ts` |
| `queued` | `failed` (`DISPATCH_FAILED`) | API dispatch layer | the real worker refused the job (a 4xx answer). Final: no retry | `web/lib/worker_dispatch.ts`, `web/test/worker_dispatch.test.ts` |
| `completed` or `failed` | (row deleted) | user, `DELETE /v1/jobs/{id}` or `DELETE /v1/jobs` | only finished jobs; an active job answers `409 JOB_NOT_COMPLETED` | `web/test/delete.test.ts`, `web/test/delete_all.test.ts` |

A finished job never changes state again. A `completed` job whose retention has passed still reports `completed`, but its video link answers `410 VIDEO_UNAVAILABLE` (see section 5).

`expired` is **not** a job state. The app only sees `failed` with the `EXPIRED` message, or a `410` on the video link.

**What runs today.** On a developer machine the in-memory or SQLite store with the local worker server runs all of the rows that involve the API. The scheduled rows (stale recovery by
`002_pg_cron_recovery.sql`, the 24 h expiry) need a database that does not exist yet. The worker's janitor implements the same two functions but nothing starts it in a deployment yet.
Until then a job that is stuck in `queued` or `processing` stays that way on the server.

## 2. Idempotency (verified: `web/test/job_idempotency.test.ts`, `web/test/api.test.ts`, `web/test/integration/pg.test.ts`)

The key is made from the user, the template and the SHA-256 of the photo bytes (two photos: both hashes, **in order**, so swapping the photos is a different job).

| Situation | Answer |
|---|---|
| No existing job with this key | `202` `{ "job": {...}, "created": true }` |
| An existing job with this key is `queued`, `processing` **or `completed`** | `200` `{ "job": {...existing...}, "created": false }`, nothing new is started, and the new upload is discarded |
| The existing job is `failed` | `202`, `created: true`: a failed job never blocks a retry |
| The existing job was deleted | `202`, `created: true` |
| Another user sends the same photo | their own new job (`202`) |

Consequence for the app: "make it again" with the same photo and template returns the finished video, not a new render, until the user deletes the old one. Show the returned job as it is.
The per-user cap (2 queued or processing jobs, `429 TOO_MANY_JOBS`) does not apply to a duplicate: the existing job is returned.

## 3. Timeouts and limits

| What | Value | Where it comes from |
|---|---|---|
| One GPU job | at most 240 s (`TIMEOUT`); measured 20 to 55 s | `worker/config.py job_timeout_s` |
| Worker lease / heartbeat | 300 s / every 30 s | `worker/config.py` |
| Attempts per job | 2 (the second only after an infrastructure fault or a lost worker) | `worker/config.py max_attempts` |
| Job age backstop | 24 h | `worker/config.py max_job_age_s`; `002_pg_cron_recovery.sql` (not applied) |
| Active jobs per user | 2 (`429 TOO_MANY_JOBS`) | `worker/config.py`, `web/lib/validation.ts` |
| Photo | JPEG or PNG, at most 10 MB, 256 to 4096 px per side | `worker/validation.py`, ported in `web/lib/validation.ts` |
| Request body | two 10 MB photos about 20 MB; larger answers `413` | `web/README.md` |
| Real-worker dispatch (API to worker, local mode) | 3 attempts, 2 s each, 250 ms backoff; only "unavailable" (timeout, connection error, 5xx) is retried | `web/lib/worker_dispatch.ts` |
| Worker notification (best effort) | 1.5 s, the job id only | `web/lib/worker_http.ts` |
| Rate limits per instance | 240 reads and 10 job submissions per user per minute; 600 requests per address per minute | `web/lib/ratelimit.ts`, `web/test/ratelimit.test.ts` |
| Video retention | `VIDEO_RETENTION_DAYS`, 1 to 3650; default 30 is a **placeholder, the owner decides** | `web/lib/runtime.ts` |

**The API has no server-side timeout for the GPU work and no end-to-end time guarantee.** End-to-end time through a production queue (queue plus cold start) is UNKNOWN.

## 4. Polling and retry rules for the client

| Case | What the app does |
|---|---|
| Waiting for a job | poll `GET /v1/jobs/{id}` every 2 s for the first minute, then every 5 s; tolerate up to 5 network errors or `503`s in a row; stop at once on `401` or `404` (shipped client: `waitForJob`) |
| Long wait | show a patience message after about 2 minutes; the job keeps running. Because nothing enforces the 24 h limit yet, also give up gracefully on the client after a long wait |
| `401 UNAUTHENTICATED` | refresh the token once and repeat the call; a second `401` means sign in again |
| `429 RATE_LIMITED` | wait `Retry-After` seconds (header, integer), then repeat. The header is the only rate-limit header (see section 7) |
| `429 TOO_MANY_JOBS` | tell the user to wait for a running video to finish; do not retry automatically |
| `503 SERVICE_UNAVAILABLE`, `503 STORAGE_ERROR`, network error | repeat after a short pause (reads: yes; a job submission is safe to repeat because of idempotency in section 2) |
| `500 INTERNAL` | show the message; quote the `X-Request-Id` response header when reporting it |
| job `failed`, `category: photo` | ask for a better photo and submit again (a new job is created) |
| job `failed`, `category: service` | offer "try again"; a retry is a **new upload**, because photos are deleted after every job. `can_retry` is always `true` today |
| `409 JOB_NOT_COMPLETED` on the video link | the job is still running or failed: keep polling or show the failure |
| `410 VIDEO_UNAVAILABLE` | the video was deleted or its retention ended: offer to make it again (after deleting the old job if it still exists, because of section 2) |

## 5. Video link and retention

`GET /v1/jobs/{id}/video` returns `{ download_url, expires_at, content_type }`; the link lasts `VIDEO_LINK_TTL_SECONDS` (example value 600 s, `web/.env.example`), so ask again instead of storing it.
`video_expires_at` (Unix seconds) is present on a `completed` job **only when** the server has a retention period; after it, the link answers `410 VIDEO_UNAVAILABLE`
(`web/lib/service.ts`, `web/test/retention.test.ts`). Deleting only the video (`DELETE /v1/jobs/{id}/video`) keeps the job as `completed` and the link then answers `410`. Because the job stays `completed`,
an identical request still returns it (section 2): delete the job, not just the video, before asking for a new render.

## 6. HTTP status per error code (from `web/lib/errors.ts`, checked by the contract tests)

| Status | Codes |
|---|---|
| 400 | `INVALID_REQUEST` (also a bad query parameter; `category` is `photo` there, a client bug: do not show "retake your photo") |
| 401 | `UNAUTHENTICATED` |
| 404 | `NOT_FOUND` (unknown job, another user's job, deleted job), `UNKNOWN_TEMPLATE` |
| 409 | `JOB_NOT_COMPLETED` |
| 410 | `VIDEO_UNAVAILABLE` |
| 413 | `IMAGE_TOO_LARGE` |
| 415 | `INVALID_REQUEST` (body is not `multipart/form-data`) |
| 422 | `AGE_NOT_CONFIRMED`, `BAD_IMAGE`, `UNSUPPORTED_TYPE`, `IMAGE_DIMENSIONS`, `SAME_PHOTO` |
| 429 | `TOO_MANY_JOBS`, `RATE_LIMITED` |
| 500 | `INTERNAL` |
| 503 | `SERVICE_UNAVAILABLE`, `STORAGE_ERROR` |

A failed **job** is not an HTTP error: the status call answers `200` with `state: "failed"`, `category`, `can_retry` and the user-safe `message`. The raw worker codes (`NO_FACE`, `TIMEOUT`,
`RUNNER_FAILED`, `WORKER_LOST`, `EXPIRED`, `DISPATCH_FAILED` ...) never reach the app.

## 7. Implemented today versus future requirements

| Capability | Status |
|---|---|
| `202` / `200` + `created`, idempotency across queued, processing and completed | **Implemented**, tested |
| `video_expires_at` on completed jobs (when retention is configured) | **Implemented**, tested |
| `Retry-After` on `429 RATE_LIMITED`, exposed to browsers (CORS) | **Implemented**, tested |
| `X-Request-Id` on every response | **Implemented**, tested |
| `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset` headers | **Future requirement**: not implemented. Do not build on them |
| Server-side idempotency key header (`Idempotency-Key`) | **Future requirement / not needed**: the content-based key in section 2 is what exists |
| Push notifications or websockets for job progress | **Future**: polling only |
| Automatic 24 h expiry, stale-worker recovery in a deployment | **Implemented in SQL and the worker, not running anywhere** (needs the database and a scheduler) |
| Queue-age expiry for the PostgreSQL API role | **Not possible** with the least-privilege role (no UPDATE right); use `mytrend_expire_old` |
| A real `completed`-state delivery from the GPU worker in production | **Not deployed**; proven locally and once on a real GPU Pod |
