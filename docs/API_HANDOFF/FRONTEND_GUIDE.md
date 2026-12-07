# Mytrend_AI frontend integration guide

For the developer building the app (web or mobile). Everything here uses the **actual API contract** (`openapi.yaml`) and the client and examples that ship in `examples/` (all tested: see section 12).

> **Status:** the API is implemented and tested locally but **not deployed**: no staging or production URL exists yet. You develop against the **real API running on your machine** or the **mock server**; switching is configuration only (section 1). Not implemented yet: the report endpoint, credits and payments.

## 0. The one-minute picture

| You need | You never need |
|---|---|
| `API_BASE_URL` (where the API is) | RunPod keys, endpoint ids |
| the signed-in user's **access token** (`Authorization: Bearer ...`) | storage (R2/S3) keys or bucket names |
| the files in `examples/` | database connection strings, the Supabase *service* key, JWT secrets, signing secrets |

Flow: **sign in -> list templates -> user picks one -> capture 1 or 2 photos with 18+ ticks -> `POST /v1/jobs` -> poll `GET /v1/jobs/{id}` -> `GET /v1/jobs/{id}/video` -> play and download -> "My videos" = `GET /v1/jobs`.**

## 1. Run an API locally, and switch between mock and real by configuration

Prerequisites: Node 20.6+ (Node 22+ for the TypeScript demos and the browser check). The mock also needs Python 3.9+.

**Real API (real rules, real authentication; the video is simulated, no GPU, no accounts):**
```
cd web
npm install
npm run setup:local        # once: writes web/.env.local with fresh random local secrets; never overwrites
npm run dev                # http://localhost:8787
npm run --silent token       # prints a test access token (12 h); token only on stdout
```
**Mock API (fake data, accepts any token, NOT the product):**
```
cd web
npm run mock               # http://localhost:8787   (finds python on Windows, macOS and Linux)
```
Both listen on **port 8787** so the app needs no change: stop one, start the other. To run both at once use another port, for example `npm run dev -- -p 9000` or `npm run mock -- --port 9001`.

**The app's configuration** is only these two values; read them from your framework's environment, never hard-code them:

| Framework | Variable (example) |
|---|---|
| Vite / SvelteKit | `VITE_API_BASE_URL=http://localhost:8787` |
| Next.js | `NEXT_PUBLIC_API_BASE_URL=http://localhost:8787` |
| Create React App | `REACT_APP_API_BASE_URL=http://localhost:8787` |
| Expo / React Native | `EXPO_PUBLIC_API_BASE_URL=http://localhost:8787` |
| Angular | `environment.apiBaseUrl = "http://localhost:8787"` |

* **Emulators and phones.** Android emulator: use `http://10.0.2.2:8787`. iOS simulator: `http://localhost:8787`. A real phone needs your computer's LAN address (for example `http://192.168.1.20:8787`); then set `PUBLIC_BASE_URL` in `web/.env.local` to that same address, because the video links the API returns are built from it (otherwise they point at `localhost`, which the phone cannot reach). If the phone cannot connect, start the server on all interfaces (`npm run dev -- -H 0.0.0.0`; for the mock `--host 0.0.0.0`): not verified on every setup. Native apps need no CORS setting.
* **Browser apps (CORS).** The API only answers browsers from origins listed in `API_CORS_ORIGINS` in `web/.env.local`; the default list is `http://localhost:3000`, `:5173`, `:4200` and `:8081`. Add your own origin there and restart `npm run dev`. The mock allows every origin.
* **Trailing slashes.** `/v1/jobs` and `/v1/jobs/` both work. The client strips a trailing slash from `API_BASE_URL`.

## 2. Authentication

Every endpoint except `GET /v1/health` needs `Authorization: Bearer <access token>` (the word `Bearer` may be in any letter case). Never put the token in a URL.

* **During local development:** `npm run token` (in `web/`) prints a signed test token for the real local API. The mock accepts any non-empty token. In Postman use the **local REAL API** environment and paste the token into `access_token`.
* **In production (not available yet):** the token is the user's Supabase Auth access token (Google or email sign-in). Anonymous sign-ins and the anon key are refused. The login set-up needs a Supabase project that does not exist yet, so this part is **untested**; the pattern is:
```ts
import { createClient } from "@supabase/supabase-js";
import { MytrendClient } from "./mytrend_client";

const supabase = createClient(SUPABASE_URL, SUPABASE_ANON_KEY);          // the ANON (public) key: it is meant for apps
const api = new MytrendClient({
  baseUrl: API_BASE_URL,
  getToken: async () => (await supabase.auth.getSession()).data.session?.access_token ?? "",
  refreshToken: async () => (await supabase.auth.refreshSession()).data.session?.access_token ?? "",     // used once after a 401, then the request is retried
});
```
* **401 handling:** a `401 UNAUTHENTICATED` means the token is missing, expired or invalid (the reason is never revealed). With `refreshToken` set, the client refreshes once and retries (uploads too: a 401 means nothing was processed). If it still fails, send the user to sign-in (`describeError(e).action === "sign_in"`).
* **Isolation:** a user only ever sees their own jobs. Another user's job id answers `404 NOT_FOUND`, exactly like an unknown id.

## 3. Showing templates

`GET /v1/templates` returns only templates the owner has released (empty until the real catalog exists; the development catalog has sample entries).

| Field | Use |
|---|---|
| `id` | send as `template_id` |
| `title`, `description?` | the card text |
| `faces` | **1** = one person (one photo) or **2** = two people (two photos) |
| `slot_labels` (two-person only) | captions of the two photo slots, in order: `[person 1 = photo, person 2 = photo_2]` |
| `duration_s`, `width`, `height` | clip length and size (the video you get back has the template's size) |
| `preview_url` | an https preview image/clip, or `null` (show a placeholder) |

The video format is MP4 (H.264 video, AAC audio when the template has audio); the API does not return the frame rate. Templates change without an app release: always load the list from the API.

## 4. Capturing photos and mapping them to people

Rules the server enforces (it returns a readable error otherwise): JPEG or PNG only, at most **10 MB**, **256 to 4096 pixels** per side. Good practice: capture, then downscale to about 1080 px on the long side and re-encode as JPEG (quality about 0.9): faster uploads, no loss for this use. v1 is **camera-only**: on mobile web `<input type="file" accept="image/*" capture="user">` opens the camera; for a strict camera-only web flow use `getUserMedia`; in native apps use the camera API. No gallery picker in v1.

**One-person template (`faces: 1`):** one slot -> `photo`, one 18+ tick -> `ageConfirmed`.

**Two-person template (`faces: 2`):** two slots, in this order:

| Slot | Caption | Form field | 18+ tick |
|---|---|---|---|
| 1 | `slot_labels[0]` | `photo` | `age_confirmed` -> `ageConfirmed` |
| 2 | `slot_labels[1]` | `photo_2` | `age_confirmed_2` -> `ageConfirmed2` |

The photo in slot 1 goes on the **first** person of the template and slot 2 on the **second**, exactly as the labels say. `client.slotsFor(template)` returns the slots in the right order. Recommended screen: two labelled capture boxes, **one 18+ tick per person** ("I am 18 or older and this photo shows me" / for the second person, "this person is 18 or older and agrees"), a "Swap" button (users put photos in the wrong boxes), and "Create" enabled only when both photos and both ticks are present. Sending the **same photo twice** is refused (`SAME_PHOTO`); swapping the two photos is a different job. Only adults (18+) may appear; both ticks are mandatory.

## 5. Submitting a job

`POST /v1/jobs`, multipart. **Do not set `Content-Type` yourself** (the boundary is added for you).
```ts
// one person
const { job, created, reusedExisting } = await api.createJob({ templateId: t.id, photo, ageConfirmed: true });
// two people
await api.createJob({ templateId: duo.id, photo: photo1, photo2: photo2, ageConfirmed: true, ageConfirmed2: true });
```
```
curl -H "Authorization: Bearer $TOKEN" -F template_id=solo_a -F age_confirmed=true -F photo=@me.jpg http://localhost:8787/v1/jobs
curl -H "Authorization: Bearer $TOKEN" -F template_id=duo_a -F age_confirmed=true -F age_confirmed_2=true -F photo=@p1.jpg -F photo_2=@p2.jpg http://localhost:8787/v1/jobs
```
Answers: **202** `{ "job": {...}, "created": true }` = queued; **200** `created: false` = an identical job already existed (same user, template and photos in the same order; it is queued, processing **or already completed**, a failed job does not count): use that job, do not show a second one. So "make it again" with the same photo and template returns the finished video until the user deletes it (`DELETE /v1/jobs/{id}`); a retry after a failure creates a new job. Details: `API_LIFECYCLE.md`. A user may have **2 active jobs** at once (`429 TOO_MANY_JOBS` beyond that). `age_confirmed` must be exactly the text `true`. React Native: append `{ uri, name, type }` objects instead of Blobs.

## 6. Upload progress, then job progress

**Upload progress.** `fetch` cannot report upload progress, so pass `onUploadProgress` (the client then uses `XMLHttpRequest`):
```ts
await api.createJob({ ..., onUploadProgress: ({ fraction }) => setUploadBar(fraction) });
```
The bar reaches 100% when the bytes are **sent**; the server then validates and stores the photos, so show "Checking your photo..." until the answer arrives. Pass `signal` (an `AbortController`) to let the user cancel. Photos of a few MB upload in seconds on a phone connection; the worst case (two 10 MB photos) is about 20 MB.

**Job progress (polling).** There are no push notifications or websockets: poll `GET /v1/jobs/{id}`.
```ts
const stop = new AbortController();
const job = await api.waitForJob(id, { signal: stop.signal, onUpdate: (j) => setProgress(j.progress, j.message) });
```
`waitForJob` polls every 2 s for the first minute and every 5 s after, tolerates up to 5 network drops or 503s in a row, stops at once on 401/404, and stops when you abort (call `stop.abort()` when the screen closes). Also refresh when the tab or app comes back to the foreground (`visibilitychange` / app-state change). Show `progress` (0-100) and `message` exactly as given.

| `state` | Meaning | Show |
|---|---|---|
| `queued` | waiting for a worker | "Waiting in line" (progress 0) |
| `processing` | being made | progress bar + `message` |
| `completed` | ready | play and download (section 8) |
| `failed` | see section 9 | `message`; `category` decides the next step |

Timing: GPU processing is about 20 to 55 seconds, plus queueing and a cold start that are **not measured yet**. Show a patience message after about 2 minutes ("Still working. You can leave this screen: your video will be in My videos"); the job keeps running on the server. A job still queued or processing after 24 hours is meant to be failed automatically (`EXPIRED` message) by the worker's janitor or the database schedule, **neither of which runs anywhere yet** (see `API_LIFECYCLE.md`), so do not rely on it today: keep polling logic that gives up gracefully on the client side after a long wait.

## 7. History ("My videos")

`GET /v1/jobs?limit=20` returns `{ jobs, next_cursor }`, newest first. Pass `next_cursor` back as `cursor` for the next page (it is opaque: never build or parse it). `for await (const job of api.listAllJobs()) ...` walks every page. List items have the same shape as the status response; for a `completed` item fetch the video link **when the user taps it**, not for the whole list. Finished videos are not kept forever (retention is **not decided yet**): handle `410 VIDEO_UNAVAILABLE` with an "expired" state.

## 8. Video preview and download

`GET /v1/jobs/{id}/video` (only for a completed job) returns `{ download_url, expires_at, content_type }`: a **short-lived** link (about 10 minutes). Do not store it; ask again when needed.
```tsx
const { download_url } = await api.getVideoLink(id);
<video src={download_url} controls playsInline />                                  // preview: works cross-origin
<a href={download_url}>Download</a>                                                 // the link carries "Content-Disposition: attachment", so opening it downloads
```
* **Download as a file/Blob (web):** `const blob = await (await fetch(download_url)).blob()` then `URL.createObjectURL(blob)` with `<a download="mytrend.mp4">`. The HTML `download` attribute is ignored for cross-origin links, hence the Blob. In production the link points at the storage bucket (R2): that bucket **needs a CORS rule** for your app's origin for `fetch` to be allowed (a `<video>` or a plain link needs none).
* **React Native / Expo:** download with `expo-file-system` (`downloadAsync`) or `react-native-blob-util` to a local file, then use the share sheet or save to the gallery; play it with the video component from the local path.
* **Never** crop, re-encode or cover the visible "AI Generated" label baked into every video.
* The local no-GPU API returns one sample clip for every job (a 3 s test pattern marked "MOCK - AI Generated"); the real video will be the template at its own size.

### Deleting a video (new)

- `DELETE /v1/jobs/{job_id}` removes the video **and** the history entry. `204`, empty body. Afterwards the job is `404`. A video link you fetched earlier stops working at once.
- `DELETE /v1/jobs/{job_id}/video` removes **only the video file**; the job stays in the history as `completed` and its link answers `410 VIDEO_UNAVAILABLE` (show the "expired" state). Repeating it is `204` again.
- A job that is still `queued` or `processing` answers `409 JOB_NOT_COMPLETED` with the message "This video is still being created. Please try again when it has finished." Disable the delete button until `completed` or `failed`.
- `503 SERVICE_UNAVAILABLE` means NOTHING is guaranteed to be deleted: show "Please try again" and let the user repeat (it is safe to repeat). Only `204` means deleted.
- The browser sends a CORS preflight for `DELETE`; the API allows `GET, POST, DELETE, OPTIONS` for the configured origins. Client: `await client.deleteJob(id)` and `await client.deleteJobVideo(id)` (both resolve with nothing on 204 and throw `MytrendApiError` otherwise). **Only a resolved promise means deleted**: remove the row from your list then, or when the error is `NOT_FOUND` (already gone). On any other error keep the row and show `error.message`. Mock server: same routes and messages; force failures with the request header `X-Mock-Delete-Failure: storage | database` (storage: 503, nothing deleted; database: 503 after the video is gone, the job stays listed and its link is 410). The app screens (`frontend/src/screens/HistoryScreen.tsx`, `JobScreen.tsx`) ask for confirmation first and show exactly these states.

### Delete all my videos, and when a video expires (new)

- `await client.deleteAllJobs()` (`DELETE /v1/jobs`) deletes every finished video and history entry of the signed-in user (not the sign-in account) and resolves with `{ deleted }` (the API does at most 100 per call; the client repeats until none remain). A job that is still `queued` or `processing` makes it `409 JOB_NOT_COMPLETED` and NOTHING is deleted: tell the user to wait. `503` means some may already be deleted: show "Please try again" (repeating is safe). Clear your list only after it resolves. `frontend/src/screens/HistoryScreen.tsx` shows the pattern (confirmation first, an alert on failure that keeps the list).
- Completed jobs carry `video_expires_at` (Unix seconds) when the server has a retention period: show "Available until <date>" on the video screen and an "Expired" label in the list once it is in the past (the link would answer `410 VIDEO_UNAVAILABLE`). Absent = no limit announced. Mock: `MOCK_RETENTION_S=<seconds>` turns it on.

## 9. Errors and failed jobs

Every error is `{"error": {"code", "message", "category"}}`. **Show `message` as it is** (fixed, user-safe text); **branch on `code`**. The client turns it into a `MytrendApiError` (`status`, `code`, `message`, `category`, `requestId`, `userCanFix`) and `describeError(e)` gives a suggested next step. Quote `requestId` (the `X-Request-Id` header) when reporting a problem.

| `code` | HTTP | When | Next step in the app (`describeError().action`) |
|---|---|---|---|
| `AGE_NOT_CONFIRMED` | 422 | an 18+ tick is missing | highlight the tick (`confirm_age`) |
| `SAME_PHOTO` | 422 | two-person: identical photos | ask for a different second photo (`retake_photo`) |
| `BAD_IMAGE`, `UNSUPPORTED_TYPE`, `IMAGE_DIMENSIONS` | 422 | the photo cannot be used | retake (`retake_photo`) |
| `IMAGE_TOO_LARGE` | 413 | a photo over 10 MB, or the whole request over 25 MB | downscale and retry (`retake_photo`) |
| `INVALID_REQUEST` | 400 / 415 | a missing photo, a second photo on a one-person template, a bad parameter, a non-multipart body | usually an app bug: fix the request |
| `UNKNOWN_TEMPLATE` | 404 | the template is no longer available | reload the list (`choose_template`) |
| `TOO_MANY_JOBS` | 429 | already 2 videos in progress | "Wait for one to finish" (`wait`) |
| `RATE_LIMITED` | 429 | too many requests (defaults: 240 reads or 10 submissions per user per minute) | wait the `Retry-After` seconds (`error.retryAfterSeconds`), then retry (`wait`). `waitForJob` does this by itself while polling; normal use never reaches the limit |
| `UNAUTHENTICATED` | 401 | token missing, expired or invalid | refresh or sign in (`sign_in`) |
| `NOT_FOUND` | 404 | no such job for this user | go back to the list |
| `JOB_NOT_COMPLETED` | 409 | video requested too early, or the job failed | keep polling / show the failure |
| `VIDEO_UNAVAILABLE` | 410 | a finished video is gone | "expired" state (`expired`) |
| `SERVICE_UNAVAILABLE`, `STORAGE_ERROR` | 503 | a dependency is down | "try again in a little while" (`retry_later`) |
| `INTERNAL` | 500 | unexpected | `contact_support`, with `requestId` |
| `NETWORK` (client only, status 0) | - | no connection | retry (`retry_later`); `CANCELLED` (client only) = the user aborted |

**Do not call a wrong method or path.** An unsupported method on a known path (for example `DELETE /v1/jobs`) answers a bare `405` with no body; an unknown `/v1/...` path answers `404 NOT_FOUND`.

**Failed jobs.** A job can end `failed` after it was accepted. Its `message` is the worker's own user-safe text and `category` tells you what to offer:
* `category: "photo"` (for example `NO_FACE`: "We couldn't find a clear face in your photo..."; for a two-person template `NO_FACE_2` names **the second photo**): the user can fix it: let them retake the photo(s). The message says which photo.
* `category: "service"`: our side: offer "Try again later".
* `can_retry` is always `true`, but a retry means **uploading again**: photos are deleted after every job. Keep the captured photo(s) on the device until the video is delivered if you want a one-tap retry.
* A failed job has no video (`GET .../video` answers 409).

**See the failed screens now:** on **both** servers the development templates `mock_fail_no_face` (NO_FACE), `mock_fail_duo` (NO_FACE_2, two people) and `mock_fail_service` (service error) always fail. `npm run demo:failures` shows exactly what the app receives. On the mock you can also force a failure on any template with the request header `X-Mock-Outcome: no_face | no_face_2 | service_error`. On the real local API the list is `DEV_SIMULATE_FAILURES` in `web/.env.local`.

## 10. Reference code (all in `examples/`, all tested)

| File | What it is |
|---|---|
| `mytrend_client.ts` | the typed client: templates, `createJob` (with upload progress), `getJob`, `waitForJob`, `getVideoLink`, `listJobs`/`listAllJobs`, `slotsFor`, `describeError`, 401-refresh, abort |
| `mytrend_client.mjs` | the same client as plain JavaScript (generated from the `.ts`: `npm run build:examples`) |
| `demo.ts` / `.mjs` | the whole happy path with checks: `npm run demo` |
| `demo_failures.ts` / `.mjs` | the failed-job screens: `npm run demo:failures` |
| `react/MytrendFlow.tsx` | React hooks and components: template list, two-person slots with swap and per-person ticks, upload bar, polling, video preview and download, history |
| `browser/index.html` + `serve.mjs` | a no-build-tools web page that runs the flow in a real browser: `npm run browser:check` |

## 11. Testing workflow we recommend

1. Build the screens against the **mock** (fast, no setup beyond Python).
2. Switch to the **real local API** (`npm run dev`): real validation, real authentication, real isolation, real signed links.
3. Use the `mock_fail_*` templates for the error screens.
4. Run `npm run demo`, `npm run demo:failures` and (for web) `npm run browser:check` after any change to your API layer; use the Postman collection for manual checks.
5. When staging exists, change only `API_BASE_URL` and the token source.

## 12. What was tested (so you know what to trust)

* The shipped client against the real route handlers: all calls, the 401-refresh path, polling resilience (network drops, 503, abort, slow interval), the XHR upload path with a fake XHR (progress, errors, abort), all error mappings (20 tests, 15 of 16 deliberate breakages caught, the last is an equivalent change).
* A **real headless browser** (Edge) running `examples/browser/index.html` against the real local API **and** against the mock: cross-origin calls with the Authorization header (CORS preflight), XHR upload progress, polling, `<video>` playback of the signed link (decoded 360x640, 3 s), Blob download, readable error bodies (10 of 10 checks).
* The demos against the mock and against the real local API.
* **Not tested:** the React example is type-checked only (not rendered); the Supabase sign-in code is a pattern (no Supabase project exists); real devices and emulators; upload progress with a large file on a slow link; signed links against a real storage bucket.
