# Production storage readiness (S3 / Cloudflare R2): state of 2026-12-03

Scope of this document: what is proven locally, what is still missing before the first real R2 bucket, and the owner-run checks for it. **No bucket, account, credential or paid service exists or was used.**

## 1. Proven locally (free, no network beyond 127.0.0.1)

| What | How |
|---|---|
| The API's S3 client (`web/lib/storage_s3.ts`, AWS SDK 3.1172.0) writes, heads, deletes and presigns correctly | `web/test/s3_storage.test.ts` (17 tests) against `web/test/helpers_fake_s3.ts`, a loopback fake S3 that verifies **AWS Signature V4 independently** (header and presigned/query form, signed headers, payload hash, expiry, clock skew), pages listings, serves Range (206/416) and `response-content-*` overrides, refuses anonymous requests and **refuses aws-chunked/streaming uploads (501)**, and can inject faults (`failNext`, `denyAll`) |
| `exists()`: only HTTP 404 means "missing"; a 403 (wrong credentials, token without permission), a 5xx after the SDK's retries, or no answer throws `SERVICE_UNAVAILABLE` (503, no endpoint or secret in the message) | same tests; at the route: missing object = 410 `VIDEO_UNAVAILABLE`, unreadable bucket = **503, never 410** |
| Checksum behaviour is pinned (`requestChecksumCalculation` and `responseChecksumValidation` = `WHEN_REQUIRED`): a plain PUT carries only the signed payload hash | tests assert no `x-amz-checksum-*`, `x-amz-sdk-checksum-algorithm`, `x-amz-trailer` or `aws-chunked`; a **positive control** shows the SDK's default settings DO send `x-amz-checksum-crc32` and turn stream uploads into aws-chunked (refused by the fake). The retention sweep's client (`web/scripts/lib/sweep.mjs`) is pinned the same way |
| Presigned downloads: bytes, `video/mp4`, `attachment; filename=...`, Range, tampered signature / other key / longer lifetime / expired link / anonymous request all refused; only `outputs/<id>.mp4` can be signed | same tests |
| API routes on S3: upload lands under the worker's key (one photo, both photos of a duo), a failing bucket gives 503 with no photo and no job left behind, the video link downloads the object | same tests |
| **API (TypeScript) <-> worker (Python) contract** on one bucket: the photo the API writes is the photo the worker reads (SHA-256), the worker's video is what the API signs and serves (incl. Range), deletes agree and are idempotent, paging (5 keys over 3 pages) and foreign-object filtering agree, both clients authenticate with no checksum or streaming header, wrong secret and 403 are errors on both sides, no credential is printed | `web/test/integration/s3_contract.test.ts` + `web/test/integration/s3_worker_side.py`, which runs the REAL, unmodified `worker/storage_s3.py` |
| Worker S3 client, janitor on S3, round-trip script | existing `worker/tests/test_s3.py` (SigV4 against AWS's published vector, full job on a fake store, orphan sweep) and `worker/tests/test_r2_roundtrip.py` |

## 2. Still missing before real R2 integration

1. **The bucket itself** (owner, `docs/R2_SETUP_GUIDE.md`): private, `r2.dev` off, no custom domain; two tokens (API, worker), TTL and rotation, stored in the host's secret manager.
2. **Bucket CORS for browser playback and download** (not configurable by code): allow GET and HEAD from the exact app origins, allow the `Range` request header, expose `Content-Length`, `Content-Range`, `Accept-Ranges`, a short max-age. Proof needed on the real bucket: a `<video>` element plays the presigned link and the download link saves a file, although the link forces `Content-Disposition: attachment`.
3. **Lifecycle rules**: `uploads/` deleted after 1 day (the real backstop for photos, because the worker's janitor only runs while a worker runs a job) and `outputs/` after the same number of days as `VIDEO_RETENTION_DAYS` (the retention value itself is still an owner decision, default 30 is a placeholder).
4. **Owner-run API-side check** (`web/scripts/r2-check.mjs`): BUILT and tested against the fake (`web/test/r2_check.test.ts`, 15 tests), **not yet run on a real bucket**. How to run it: section 5.
5. **User-facing deletion**: `DELETE /v1/jobs/{id}` and `DELETE /v1/jobs/{id}/video` are BUILT and tested locally (2026-12-03; see `docs/API_HANDOFF/API_STATUS.md` 9a). Still open: apply `infra/sql/009_delete.sql` on the real database (owner/ops step), run the deletion once against the real bucket, delete of the uploaded photos of a failed job (the API cannot read the photo keys; the worker and the `uploads/` lifecycle rule cover it), an ACCOUNT-deletion cascade (all jobs, videos, reports of a user; needs a policy decision on reports) which an app-store privacy rule requires.
6. **Preview hosting**: both private test templates have no preview; `preview_url` must be https, so a separate public bucket or domain for approved preview images only is needed.
7. **Scheduled cleanup**: `web/scripts/sweep-expired.mjs` is a manual operator command (dry run by default); schedule it (daily, `--max-delete`) or rely on the lifecycle rule.
8. **Credential separation**: R2 tokens are scoped per bucket, not per prefix (from memory, unverified), so "API and worker with different rights on `uploads/` and `outputs/`" cannot be enforced inside one bucket. Optional hardening (owner decision): separate buckets for uploads and outputs.
9. **Unverified R2 behaviour** that only a real bucket can show: how the SDK and the worker client behave on R2's exact error codes and headers, R2's pricing and free tier, whether lifecycle granularity is one day.
10. **Monitoring**: nothing yet alerts on storage error rates (the 503s above are the signal to watch).

## 3. Configuration (names only; values never in files or chat)

Worker: `STORAGE_BACKEND=s3`, `S3_ENDPOINT`, `S3_BUCKET`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `S3_REGION=auto`. API: `STORAGE_DRIVER=s3` with the same `S3_*` names, `VIDEO_LINK_TTL_SECONDS` (30 to 3600, default 600), `VIDEO_RETENTION_DAYS`, `API_CORS_ORIGINS` (the API's own CORS; the bucket needs its own, item 2).

## 4. Order of work

(1) this document's items 1 to 3 by the owner, (2) DONE: `web/scripts/r2-check.mjs` built and dry-run against the fake server, (3) owner runs both checks (`scripts/r2_roundtrip.py`, `r2-check.mjs`) on the real bucket and pastes only PASS/FAIL lines, (4) DONE locally: the DELETE routes, (5) preview hosting, (6) scheduled sweep and alerts.

## 5. Owner-run real-bucket check: `web/scripts/r2-check.mjs`

Run it only AFTER you created the bucket, the API token, the CORS rule and the lifecycle rules (`docs/R2_SETUP_GUIDE.md`). It never runs by itself, in tests or in CI; the tests use the loopback fake.

**Environment variables** (set them in the PowerShell session only, never in a file, never in chat):

| Name | Required | Meaning |
|---|---|---|
| `S3_ENDPOINT` | yes | `https://<account>.r2.cloudflarestorage.com` (https only; plain http is accepted for loopback only; no path, no bucket name) |
| `S3_BUCKET` | yes | the bucket name |
| `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` | yes | the **API** token (object read and write) |
| `S3_REGION` | no | default `auto` |
| `R2_CHECK_ORIGINS` | for the CORS checks | comma list of the exact app origins, scheme and host only, e.g. `https://app.example.com` (default: `API_CORS_ORIGINS`; also `--origins`) |
| `VIDEO_RETENTION_DAYS` | no | if set, the `outputs/` lifecycle rule must equal it |

**Safe steps**
1. `cd web`, then `node scripts/r2-check.mjs --plan`: prints the 23 checks, **no network**.
2. Set the variables above (`$env:S3_ENDPOINT = "..."` and so on), then `node scripts/r2-check.mjs` (or `npm run r2:check`).
3. Paste back **only the PASS / FAIL / SKIP lines and the RESULT line**. The output contains no secret, key id, endpoint, bucket name or link (all output goes through a redactor; errors are reduced to a name and an HTTP status).
4. Close the PowerShell window (the variables disappear). Exit code 0 means nothing FAILED; **a SKIP is not a pass**.

**What it does to the bucket:** writes 3 small synthetic objects (a text marker plus a byte pattern, never an image; keys `uploads/<24 hex>.png` and `outputs/<24 hex>.mp4`, random), reads them, and deletes every one in a `finally` step. It never lists or touches existing objects, never touches `templates/`, and never creates, changes or deletes bucket settings (it only reads CORS and lifecycle). Cost: a handful of requests and a few KB for a moment (R2 has a free tier, from memory, unverified); no egress to anyone else.

**Checks:** put; head exists; head of a missing key is exactly 404; presigned GET (identical bytes, `video/mp4`, `attachment`); Range 206 with the right `Content-Range`; Range beyond the end 416; tampered signature, other key and expired link refused; anonymous GET and anonymous listing refused (private bucket); wrong secret refused; **CORS** live preflight (OPTIONS with `Origin`, `Access-Control-Request-Method: GET`, `Access-Control-Request-Headers: range`) from each app origin, the allow and expose headers on the media response, an unknown origin refused, wildcard origin = FAIL; **CORS settings** and **lifecycle rules** read back (`uploads/` 1 day, `outputs/` = retention, no expiring rule outside `uploads/` and `outputs/`, so nothing can delete `templates/`); delete and idempotent delete; cleanup.

**Where the real R2 may differ (UNKNOWN until the first real run)**
- Reading CORS and lifecycle through the S3 API needs a token that may administer the bucket. An object-only token will most likely get 403: those four checks then show **SKIP** (not FAIL) and you confirm them in the Cloudflare dashboard (or rerun once with a temporary admin token, which you then delete). The live preflight check still proves the browser behaviour without it.
- R2 may answer 401 instead of 403 in some refusals (both accepted), may not honour `response-content-type` / `response-content-disposition` overrides on presigned links (then check 5 shows FAIL with the reason, and the API's link needs a different approach), and its preflight headers may differ in detail from the fake's.
- Playback in a real browser tab (`<video>` plays while the link says `attachment`) is still a manual check; the script proves the headers, not the player.
