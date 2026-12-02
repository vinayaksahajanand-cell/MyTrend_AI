# Message to send to the app developer (copy and paste)

Hi, this is the API package for Mytrend_AI: a user takes a selfie, picks a template (one person or two people), and gets a short AI video with their face on it.

**Where things stand:** the HTTP API is implemented and tested on our side, but it is **not deployed yet**, so there is no staging URL. You can build the whole app now, against either of these (same app code, you only change `API_BASE_URL` and the token):
1. **The mock** (fake data, any token works): `cd web && npm run mock` -> `http://localhost:8787`.
2. **The real API on your own machine** (real authentication, validation and rules; the video is simulated, no GPU, no accounts): `cd web && npm install && npm run setup:local && npm run dev`, then `npm run token` prints a test token.
I will send you the staging URL and the real sign-in set-up when they exist. Read the base URL from app configuration (`API_BASE_URL`); never hard-code it.

**Start here:** `docs/API_HANDOFF/FRONTEND_GUIDE.md` (everything step by step), then `README.md`. Also in that folder: `openapi.yaml` (the contract, open it in editor.swagger.io), a Postman collection with three environments (real local, mock, staging), the typed client `examples/mytrend_client.ts`, a React example, a browser sample page, and runnable demos (`npm run demo`, `npm run demo:failures`).

What to build, against the actual contract:
- Template list: one-person templates need one photo; two-person templates need two different photos (`faces` = 1 or 2; `slot_labels` names the two people in the order of the two photos).
- Camera capture only (no gallery) in v1, with an 18+ tick **for every person whose face is used**.
- Upload (`POST /v1/jobs`, multipart) with an upload progress bar -> poll the job every 2-3 s with a progress screen -> play and download the video -> "My videos" (`GET /v1/jobs`).
- All error screens: show the API's `message` as it is and branch on `code`. To see failed jobs, use the test templates `mock_fail_no_face`, `mock_fail_duo` and `mock_fail_service` (they always fail on both the mock and the real local API). Handle `401` (sign in again), `410` (a finished video that is no longer available) and `503` (try again later).
- The report button exists in the contract but is **not implemented yet** on the real API (it answers 404): build the button, wire it later. Credits and payments are not part of this API yet. The real template catalog (titles, previews) does not exist yet either: the app must load it from the API.

Rules that are not negotiable:
- Only people aged 18 or over; the 18+ tick is required for each person.
- Every video has a visible "AI Generated" label baked in. Never hide, crop or cover it.
- Never log, store, or send photos to analytics. Photos are deleted on our side after every job, so keep the captured photo on the device if you want a one-tap retry.
- You never need RunPod keys, storage keys, database credentials or any signing secret: only `API_BASE_URL` and the signed-in user's access token. No real tokens, keys or customer photos in code, Postman exports or test data.

Still unknown (please do not hard-code or guess): the staging/production URLs, the production sign-in details (Supabase with Google or email; the app sends the access token as `Authorization: Bearer`), how long videos are kept, the final template catalog, and payments.

If anything in the contract is unclear, missing, or awkward for the app, tell me instead of working around it. Changes are cheap now and expensive later.
