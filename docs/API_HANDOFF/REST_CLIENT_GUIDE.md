# REST client guide: test the Mytrend_AI API with Postman (or curl, Insomnia, any REST client)

Status: the API is implemented in `web/` and tested locally. It is **not deployed**: there is no staging or production URL. Everything below runs on your own computer. This guide was checked against the code, `openapi.yaml`, and by **running the Postman collection** against the real handlers and against the mock (`web/test/postman_collection.test.ts`).

## 1. Files and a five-minute start

| File | Use |
|---|---|
| `Mytrend_AI.postman_collection.json` | 26 requests in 9 folders, with test scripts and saved response examples. Import it. |
| `Mytrend_AI.local-mock.postman_environment.json` | `http://localhost:8787`, token `any-token-works-on-the-mock`. |
| `Mytrend_AI.local-real.postman_environment.json` | `http://localhost:8787`, empty secret `access_token` (you paste a token, section 2). |
| `Mytrend_AI.staging.postman_environment.json` | Empty on purpose: staging does not exist. |
| `openapi.yaml` | The contract (also served by the real API at `GET /v1/openapi.yaml` and `GET /v1/docs`). |

**A. Mock (fake data, nothing to configure):** `cd web`, `npm run mock`, in Postman choose the environment **localhost MOCK**.

**B. Real API on localhost (real rules and authentication, simulated video, no GPU, no accounts):**
```
cd web
npm install
npm run setup:local          # once: writes web/.env.local with random LOCAL secrets (never overwrites)
npm run dev                  # http://localhost:8787
npm run --silent token       # prints the access token (section 2); paste it into the environment variable access_token
```
Only one `next dev` per project folder can run, and port 8787 is shared by the mock and the real API: stop one before starting the other.

**Photos:** the create requests need an image file. `npm run photos:make` (in `web/`) writes two **synthetic** PNGs (gradients, no person) to `out/test-photos/`. Select them in Body > form-data. JPEG or PNG, at most 10 MB, 256 to 4096 px per side. Never use a photo of someone who has not agreed. Mock and simulated mode do not look for a face; a real GPU worker needs a clear front-facing adult face.

**Run order:** folder 0 (auth), 2 (templates), 3 (create), 4 (status, then link, then download), 5 (delete). Variables `template_solo`, `template_duo`, `job_id`, `download_url` are filled in by the request tests. For polling use the Collection Runner on "Job status (poll)" with a **2000 ms delay**: it repeats itself until the job is finished (stops after 60 polls).

## 2. Authentication: the exact procedure

**There is no login endpoint and no token endpoint in this API.** The API only *verifies* a JWT (`web/lib/auth.ts`). Every endpoint except `GET /v1/health` (and the two documentation routes; the video file link from `GET /v1/jobs/{id}/video` carries its own signature) needs the header

```
Authorization: Bearer <access token>
```
(`Bearer` in any letter case; never put the token in a URL.)

**What the API checks:** the JWT signature (HS256 with the shared secret `AUTH_JWT_SECRET` in local mode; RS256/ES256/EdDSA through `AUTH_JWKS_URL` when a real identity provider is configured), the issuer (`AUTH_ISSUER`), the audience (`AUTH_AUDIENCE`, default `authenticated`), expiry (5 s tolerance), `role` = `authenticated` if present, and `sub` (1 to 64 characters of `A-Z a-z 0-9 _ -`), which **is the user id**: every job is filtered by it. Anonymous tokens (`is_anonymous: true`) are refused. Any failure is the same `401 UNAUTHENTICATED`; the reason is only in the server log.

**Where the token comes from**
1. **Localhost real API:** `npm run --silent token [user-id]` in `web/`. It reads `AUTH_ISSUER`, `AUTH_AUDIENCE` and `AUTH_JWT_SECRET` from `web/.env.local` (written by `npm run setup:local`) and prints **only the token** on stdout, a 12 hour HS256 JWT with `role: authenticated` and `sub` = the given user id (a random UUID if you give none). Everything else (key fingerprint, a check against the running server) goes to stderr. Use a different `user-id` to get a second user (their jobs are invisible to the first). Check: the same procedure was run and the token verified with the API's rules (HS256, issuer, audience, `sub`, `role`, 12 h).
   - Paste it into the Postman environment variable `access_token` (type secret). It is not stored in the collection.
   - If the server answers 401: the server was most likely started from a terminal where `AUTH_JWT_SECRET` or `AUTH_ISSUER` was already set (a shell variable wins over `.env.local`), or an old server is still running. `npm run --silent token` prints this diagnosis itself.
2. **The browser app's local sign-in** (`frontend/`, `npm run dev`): a Vite dev-server plugin (`frontend/devauth.ts`) signs the same kind of token after an email and password check against a local test-account file. It exists only under the Vite dev server, is not part of the API, and is not available to Postman.
3. **Mock server:** any non-empty text is accepted; the text only separates users (different text = different user).
4. **Production (not set up yet):** the user's Supabase Auth access token (Google or email sign-in), verified through the project's JWKS or JWT secret. Untested because no Supabase project exists. Do not use the anon key or a service key.

**Do not** put `AUTH_JWT_SECRET` into Postman. The collection never needs it: the token is minted outside and pasted in.

## 3. Headers and bodies

| Request | Headers | Body |
|---|---|---|
| any except health | `Authorization: Bearer <token>` | none |
| `POST /v1/jobs` | **no** `Content-Type` (the client adds `multipart/form-data; boundary=...`) | form-data: `template_id`, `age_confirmed` (exactly the text `true`), `photo` (file); two-person templates also `age_confirmed_2` (`true`) and `photo_2` (file, a different image) |
| `POST /v1/jobs/{id}/report` | `Content-Type: application/json` | `{"reason": "1 to 200 characters"}` and no other field |
| `DELETE` routes, `GET` routes | none | none |
| every response | `X-Request-Id` (quote it in a bug report), `Cache-Control: no-store`; 429 also `Retry-After` | JSON; delete answers 204 with an empty body |

Mock-only headers: `X-Mock-Outcome: no_face | no_face_2 | service_error` (on create), `X-Mock-Delete-Failure: storage | database` (on delete).

## 4. Endpoints, examples, responses

`{id}` is the 24-hex job id. Times are Unix seconds. All examples are from `openapi.yaml` and the saved examples in the collection.

| Method and path | What | Success |
|---|---|---|
| `GET /v1/health` | liveness, no token | `200 {"status":"ok"}` (503 `{"status":"unavailable"}`) |
| `GET /v1/templates` | list | `200 {"templates":[{"id","title","faces":1|2,"duration_s","width","height","preview_url","slot_labels"?}]}` |
| `GET /v1/templates/{template_id}` | one template | `200` one template; unknown: `404 UNKNOWN_TEMPLATE` |
| `POST /v1/jobs` | **start a video**, solo or duo (section 3) | `202 {"job":{...queued...},"created":true}`; an identical live request: `200 ... "created":false` |
| `GET /v1/jobs?limit=20&cursor=` | history, newest first | `200 {"jobs":[...],"next_cursor":null|"..."}` |
| `GET /v1/jobs/{id}` | **status, poll every 2 to 3 s** | `200 {"job_id","template_id","state":"queued|processing|completed|failed","progress":0..100,"message","created_at","finished_at"}` (+ `category`, `can_retry` when failed; `video_expires_at` when completed and the server has a retention period) |
| `GET /v1/jobs/{id}/video` | **download link**, short-lived | `200 {"download_url","expires_at","content_type":"video/mp4"}` |
| `GET <download_url>` | **the file**, no `Authorization` header | `200 video/mp4` |
| `DELETE /v1/jobs/{id}/video` | **video-only delete**: the file goes, the job stays `completed`, its link then answers 410; idempotent | `204` |
| `DELETE /v1/jobs/{id}` | **job delete**: video and history entry; a repeat is 404 | `204` |
| `DELETE /v1/jobs` | **delete ALL my finished videos** (at most 100 per call; `remaining: true` = call again; 409 while any job runs, nothing deleted; data only, not the sign-in account) | `200 {"deleted":3,"remaining":false}` |
| `POST /v1/jobs/{id}/report` | report a video (own jobs; one per user per job) | `202 {"status":"received"}` |

Solo create with curl (real or mock; replace the token):
```
curl -X POST http://localhost:8787/v1/jobs -H "Authorization: Bearer $TOKEN" -F template_id=mock_solo_1 -F age_confirmed=true -F photo=@out/test-photos/test_photo_1.png
```
Duo: add `-F age_confirmed_2=true -F photo_2=@out/test-photos/test_photo_2.png` and use a two-person template id (the `faces: 2` one from the template list).

Delete rules (both DELETE routes): only the owner (another user's job is the same `404` as an unknown id); a `queued` or `processing` job is `409 JOB_NOT_COMPLETED`; a failed job has no video (video delete is 409, job delete works); a storage or database failure is `503` and **nothing is guaranteed deleted: repeat the call**; only `204` means done. The video object is deleted first and the job row second.

## 5. Common errors

Body: `{"error":{"code","message","category"}}`. Show `message` as it is, branch on `code`. `category` is `photo` (the user can fix it) or `service`.

| HTTP | `code` | When |
|---|---|---|
| 400 | `INVALID_REQUEST` | missing photo, unexpected or repeated form field, a second photo on a one-person template, bad report body, bad cursor; 415 when the create body is not multipart |
| 401 | `UNAUTHENTICATED` | no, malformed, expired or invalid token (the reason is never revealed) |
| 404 | `NOT_FOUND` | unknown or malformed job id, **another user's job**, a deleted job |
| 404 | `UNKNOWN_TEMPLATE` | unknown template id (list, get or create) |
| 409 | `JOB_NOT_COMPLETED` | video link or delete on a job that is still running; the video of a failed job |
| 410 | `VIDEO_UNAVAILABLE` | the video was deleted or passed the retention period |
| 413 | `IMAGE_TOO_LARGE` | a photo over 10 MB |
| 422 | `AGE_NOT_CONFIRMED`, `BAD_IMAGE`, `UNSUPPORTED_TYPE`, `IMAGE_DIMENSIONS`, `SAME_PHOTO` | the photo or the 18+ confirmation is refused (all `category: photo`) |
| 429 | `TOO_MANY_JOBS` | 2 jobs already queued or processing for this user |
| 429 | `RATE_LIMITED` | too many requests; wait `Retry-After` seconds |
| 500 | `INTERNAL` | unexpected; quote `X-Request-Id` |
| 503 | `SERVICE_UNAVAILABLE`, `STORAGE_ERROR` | storage or database trouble; try again |

A job can also end `failed` (HTTP 200 on the status call) with `category` and `can_retry`; the raw worker codes are never shown to the app, only `message`.

## 6. Mock mode and real mode in one collection

Same collection, same requests; only the environment differs.

| | Mock | Localhost real API |
|---|---|---|
| Token | any non-empty text | a real signed JWT (section 2) |
| Garbage token | accepted (200) | `401` |
| Template ids | `mock_solo_1`, `mock_solo_2`, `mock_duo_1`, `mock_fail_*` | the catalog in `web/data/dev/` (same ids by default); the "List templates" request stores the ids in `template_solo` and `template_duo` either way |
| Video | one sample clip, link `/mock-media/<id>.mp4` | the same sample clip, link `/v1/media/<token>` (development storage) |
| Failing jobs | header `X-Mock-Outcome` | templates `mock_fail_no_face`, `mock_fail_duo`, `mock_fail_service` |
| `GET /v1/openapi.yaml`, `/v1/docs` | not served (the requests accept 401 or 404) | served |
| Rate limits, retention | none | yes (relaxed locally) |

## 7. What real video generation needs (and what blocks it today)

Postman only talks to the API. The face swap itself is done by a GPU worker, which the local API can reach in three ways:
1. **Simulated (default, works now):** fake progress, one sample clip. Nothing else needed.
2. **Local chain with a stand-in renderer (works now):** `docs/LOCAL_WORKER_INTEGRATION.md` (API with `API_STORE=sqlite`, a local worker `--stand-in`). Produces a placeholder clip, not a face swap.
3. **Real FaceFusion on a RunPod GPU:** needs, in order: (a) the owner starts a Pod (the app never starts or stops one); (b) the owner's approval of cost and time (previous test: A40 at $0.59 per hour, caps in `docs/FIRST_GPU_TEST_CHECKLIST.md`); (c) a **new written consent statement per source photo**: the allowlist in `CLAUDE.md` is currently EXPIRED, so no photo is approved today and the gate refuses every image; (d) the Pod's SSH details and the 13-model download from the checklist; (e) the RemotePodRunner (`docs/REMOTE_POD_RUNNER.md`), implemented and used once on a real Pod, with no standing approval; (f) the solo quality question (enhancer setting) is still open. Whether a Pod is running now is UNKNOWN to this guide.
Not needed for localhost: R2, a hosted database, deployment.

## 8. Validation (what was run)

`web/test/postman_collection.test.ts`: static checks (every OpenAPI operation has a request, every request has a test script and description, every `{{variable}}` is defined, no token or secret in any file, environments consistent) and the **whole collection executed with a minimal Postman runtime** against (a) the real route handlers in process with a real signed token and (b) the mock server over HTTP; every embedded Postman test passes on both. An opt-in third run targets a running local API: `MYTREND_POSTMAN_LIVE_URL=http://localhost:8787 MYTREND_POSTMAN_LIVE_TOKEN=<token> npx vitest run test/postman_collection.test.ts` (creates and deletes jobs of that token's user, so point it only at a simulated-mode server). Not run: Postman's own Newman (not installed) and the live run (the only server on port 8787 was not mine and was left alone).
