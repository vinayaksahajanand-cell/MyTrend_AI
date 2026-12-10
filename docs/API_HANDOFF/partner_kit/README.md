# Mytrend_AI Partner API: developer integration kit

> **STATUS: LOCAL ONLY.** The API runs on the owner's machine (`http://localhost:8787`). It is **not publicly deployed** and there is **no production URL**. Do not hard-code one. Ask the owner for the base URL and a key when a deployment exists.
>
> Sources of truth: [PUBLIC_API_GUIDE.md](../PUBLIC_API_GUIDE.md) and [openapi.yaml](../openapi.yaml). If this kit disagrees with them, they win.

## 1. How it works
Your **server** sends a selfie (and a template id) to the Mytrend API. The API creates a video job, you poll it, and when it is `completed` you fetch a short-lived download link.

    your app -> your server -> Mytrend API  (Bearer partner key + X-Mytrend-End-User)

## 2. You never touch RunPod or the GPU
The face-swap runs on GPU infrastructure that only the Mytrend owner operates. You receive **one thing**: a partner key. You never get, need or see RunPod credentials, Pod addresses, SSH keys, storage keys or database access, and you cannot start or stop any GPU. All you talk to is the API URL.

## 3. Calls (all need `Authorization: Bearer mtk_...` and `X-Mytrend-End-User: <your user id>`)
| Step | Call | Notes |
|---|---|---|
| Choose template | `GET /v1/templates` | one JSON list with `id`, `title`, `description`, `faces` / `type` (solo or duo), `category`, `preview_url` (the template to show or play), `slot_labels` (duo), size and duration, plus `categories` with counts. Filters: `?category=`, `?faces=`. |
| Upload selfie, start | `POST /v1/jobs` (multipart) | fields `template_id`, `photo`, `age_confirmed=true`; two-person: also `photo_2`, `age_confirmed_2=true` |
| Poll | `GET /v1/jobs/{job_id}` | `state`: queued, processing, completed, failed; show `message` as is |
| Result | `GET /v1/jobs/{job_id}/video` | returns a temporary, already-signed absolute `download_url` (download it without the key); ask again instead of storing it |
| Cleanup | `DELETE /v1/jobs/{job_id}` | removes the video and the history entry |

**Your own template** (optional, off unless the owner turns it on): see the appendix of [PUBLIC_API_GUIDE.md](../PUBLIC_API_GUIDE.md).

Photos: JPEG or PNG, up to 10 MB, 256 to 4096 pixels per side. They are stored privately, used only for the job and deleted after it.
Code: [partner_example.ts](partner_example.ts) (Node 20+, no dependencies; `node partner_example.ts selfie.jpg <template_id>`; run it with no arguments to list templates).

## 4. Store the key securely
- Keep it in an environment variable or a secret manager (`MYTREND_PARTNER_KEY`). Never in source code, git, Postman exports, logs, screenshots or client-side apps.
- Add `.env` to `.gitignore`. Use a different key per environment.
- The key is shown once. If it leaks or is lost, ask the owner to **revoke** it and issue a new one; revoked keys stop working on the next request.
- Do not log request headers.

## 5. 18+ and consent: your responsibility
By sending `age_confirmed=true` you attest that **this specific user** has confirmed, in your own UI, that:
1. the person in the photo is **18 or older**, and
2. that person **agrees** to their face being used for this video (they are the user, or the user has their consent).

Rules:
- Show the confirmation as an explicit, unticked checkbox with clear wording. Never pre-tick it, never send `true` by default, never send it for the user.
- In production also send `rights_confirmed=true` (and `rights_confirmed_2=true` for two-person templates) only after the user declared they own the face or have permission from the person shown; without it the API answers `422 CONSENT_NOT_CONFIRMED`. The API stores the declaration, the photo SHA-256 and the wording version with the job. No ID check, liveness or paid verification.
- Two-person templates need a separate confirmation for each person (`age_confirmed` and `age_confirmed_2`), and two different photos.
- Keep your own record of each confirmation (user id, time, wording shown).
- Do not upload photos of anyone who has not agreed, of minors, or of people you cannot show consent for. The API rejects a missing confirmation with `AGE_NOT_CONFIRMED` (422), but it cannot verify the truth of your attestation: that is on you.
- Keep the visible "AI Generated" label on every video; do not crop, cover or re-encode it.

## 6. Errors and rate limits
Errors look like `{"error": {"code", "message", "category"}}`. `message` is safe to show to users. Quote the `X-Request-Id` header when reporting a problem.

| Code (HTTP) | Meaning | What to do |
|---|---|---|
| `UNAUTHENTICATED` (401) | key wrong, revoked, expired, or partner keys not enabled | check the key; contact the owner |
| `INVALID_REQUEST` (400) | e.g. `X-Mytrend-End-User` missing | fix the request |
| `AGE_NOT_CONFIRMED` (422) | attestation missing | ask the user to confirm; do not auto-retry |
| `BAD_IMAGE`, `IMAGE_DIMENSIONS`, `UNSUPPORTED_TYPE`, `SAME_PHOTO` (422), `IMAGE_TOO_LARGE` (413) | photo problem (`category: photo`) | ask for another photo |
| `UNKNOWN_TEMPLATE` (404) | template id not available (for your own template: not approved yet, rejected or deleted) | list templates again; check the template's `status` |
| `CONSENT_NOT_CONFIRMED` (422) | `rights_confirmed` missing (photos, or your template video) | ask the user / confirm you hold the rights |
| `TOO_MANY_JOBS` (429) | the end user already has 2 active jobs | wait for one to finish |
| `RATE_LIMITED` (429) | too many requests (per key and per end user) | wait the `Retry-After` seconds, then retry |
| `JOB_NOT_COMPLETED` (409) | video asked before completion | keep polling |
| `VIDEO_UNAVAILABLE` (410) | video expired or deleted | show "expired" |
| `SERVICE_UNAVAILABLE` (503) | temporary | retry with backoff |

A job can also end `failed` (for example no face found): show `message`; when `category` is `photo`, ask for a new photo. The example retries only `RATE_LIMITED` and 503, never rule failures.
Poll gently (2 s, then 5 s) and spread out bursts; one bucket covers your whole key.

## 7. Not decided yet
Public hosting URL, pricing/credits, per-key daily caps. Until the owner decides, use the kit only against the owner's local or private deployment.
