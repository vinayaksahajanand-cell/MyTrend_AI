# Mytrend_AI API handoff package for the app developer (updated 2026-12-04)

Mytrend_AI turns a selfie into a short AI video: the user picks a template (one person, or two people), uploads one or two photos, waits for a job to finish, and downloads the video.

> **Important: the real API now exists but is not deployed.** The HTTP API is implemented in `../../web/` (Next.js) and tested locally; there is **no staging or production URL yet**. Until the owner gives you one, build against the **mock server** (fake data, any token, not production-ready) or run the **real API locally** with no GPU and no accounts (`../../web/README.md`). Implemented locally: templates, jobs (one and two people), status, history, video link, per-job delete, delete-all-videos, and the report endpoint. Not implemented yet: credits/payments, delete-my-account, admin. See `API_STATUS.md` for exactly what is implemented, tested and missing, `API_LIFECYCLE.md` for job states, retries and timeouts, and `PRODUCTION_BLOCKERS.md` for everything that stands between this and a launch.

## 1. What is in this folder

**Start with `FRONTEND_GUIDE.md`** (everything the app developer needs, step by step), then `API_STATUS.md` (what is implemented and tested).

| File | What it is |
|---|---|
| `FRONTEND_GUIDE.md` | The complete frontend integration guide: running the API, `API_BASE_URL`, authentication, templates, one- and two-person capture and photo mapping, upload progress, polling, history, video preview and download, errors and failed jobs, testing. |
| `API_STATUS.md` | Honest status: what is implemented, how it was tested, the API quality review, what is missing, caveats, open decisions. |
| `WORKER_INTEGRATION.md` | The API <-> GPU worker contract (the `jobs` table, keys, states, dispatch) and the ordered list of what connecting the real worker requires. |
| `TEMPLATE_CATALOG_CHECKLIST.md` | What each template needs before it can be shown (title, preview, description, slot labels, format), what exists today (almost nothing real), and safe example entries. |
| `API_LIFECYCLE.md` | Job states and transitions, idempotency (`200` vs `202`, `created`), timeouts and limits, polling and retry rules per error, video-link retention, HTTP status per error code, implemented versus future. Verified against the code. |
| `PRODUCTION_BLOCKERS.md` | One consolidated list of what blocks a real launch, which items block the app developer (almost none), and which decisions are the owner's. |
| `TEMPLATE_CATEGORY_PROPOSAL.md` | **Proposal only, not implemented:** an optional `category` field for templates (agreed between the API contract owner and the catalogue owner before anything changes). |
| `openapi.yaml` | OpenAPI 3.1 contract (validated; held to the real API by tests). Open it in Swagger Editor (editor.swagger.io, paste the file) or Redoc. It is also served by the running API at `GET /v1/docs` (Swagger UI) and `GET /v1/openapi.yaml`. |
| `REST_CLIENT_GUIDE.md` | **Test with Postman or any REST client**: exact JWT procedure, headers, bodies, responses, error codes, mock vs real, what real generation needs. |
| `Mytrend_AI.postman_collection.json` | Postman collection (26 requests in 9 folders: auth, templates, solo and duo create, polling, download, video-only and job delete, report, common errors; with tests and saved examples). Import it and one environment. |
| `Mytrend_AI.local-real.postman_environment.json` | Environment for the REAL API run locally (`web/`, port 8787); paste the token printed by `npm run token`. |
| `Mytrend_AI.local-mock.postman_environment.json` | Environment for the mock (`http://localhost:8787`). |
| `Mytrend_AI.staging.postman_environment.json` | Environment for staging. **Empty base URL: staging does not exist yet.** |
| `mock_server/` | The mock API (Python 3.9+, standard library only), its sample video and its tests. |
| `examples/mytrend_client.ts` (+ generated `.mjs`) | The typed API client: upload progress, polling, token refresh, errors, slots for two-person templates. |
| `examples/demo.ts`, `demo_failures.ts` (+ generated `.mjs`) | Runnable demos of the happy path and of the failed-job screens: `npm run demo`, `npm run demo:failures`. |
| `examples/react/MytrendFlow.tsx` | React hooks and components for the whole flow (type-checked). |
| `examples/browser/` | A no-build-tools web page that runs the flow in a real browser (`npm run browser:check` automates it with headless Edge/Chrome). |
| `DEVELOPER_BRIEF.md` | A message you can send to the developer as it is. |

## 2. Start in five minutes (all commands run in `web/`)

```
npm install
npm run setup:local        # once: writes .env.local with fresh random local secrets (never overwrites)

npm run dev                # the REAL API on http://localhost:8787 (real rules and authentication; the video is simulated)
npm run --silent token       # prints a test access token (send it as  Authorization: Bearer <token>)
npm run demo               # happy path: templates, one-person job, two-person job, polling, video link, errors, history
npm run demo:failures      # failed-job screens: NO_FACE, NO_FACE_2 (second photo), a service-side error
```
**Switch to the mock by configuration only:** stop the API and run `npm run mock` (fake data, any token works). The app and the demos are unchanged; only `API_BASE_URL` (and the token source) decide which server answers. Postman: import the collection and the **local REAL API** (or **local MOCK**) environment. Swagger: paste `openapi.yaml` into editor.swagger.io.

**Run modes of the same API (all in `web/`, one at a time on port 8787):**

| Command | What you get | For whom |
|---|---|---|
| `npm run dev` | real rules and authentication, the 6 development templates, simulated video | app developers (default) |
| `npm run dev:local-templates` | the same plus the registered private test templates in the gallery, still simulated | owner / catalogue checks |
| `npm run dev:real` | real FaceFusion on an owner-started GPU Pod; refuses to start unless every owner approval, consent and Pod check passes | **owner only, costs money** (`docs/REAL_SOLO_READINESS.md`) |
| `npm run mock` | the Python mock server (fake data, any token) | app developers without Node API setup |

**How to test the API (no GPU, no accounts, no cost):**

| What | Command (in `web/`) | Notes |
|---|---|---|
| Type check | `npm run typecheck` | |
| All fast tests (route handlers, auth, contract against `openapi.yaml`, delete, retention, rate limit, dispatch, idempotency) | `npm run test:unit` | no network. The PostgreSQL and real-worker integration tests in `test/integration/` are skipped here; the whole set incl. them runs with `py -3.12 scripts/run_web_tests.py` (throwaway PostgreSQL container, Docker needed, local and free; see `web/README.md`) |
| Swagger UI works against the running API ("Try it out", "Authorize") | start `npm run dev`, then in another terminal `npm run docs:check` | needs Edge or Chrome, Node 22+, internet (loads Swagger UI from a pinned CDN); stops with a clear message if the API is not running |
| The sample page in a real headless browser | `npm run browser:check` | |
| Everything by hand | import the Postman collection and the local environment (`REST_CLIENT_GUIDE.md`), or open `http://localhost:8787/v1/docs` | |

**API base URL requirements** (for the real service, when it exists): one HTTPS base URL per environment (staging and production separate), versioned paths starting with `/v1`, no trailing slash, CORS allowing the exact origins of your web app (a native app needs no CORS), `Authorization: Bearer` accepted, request body limit of at least 25 MB (two photos of up to 10 MB plus overhead), and a request timeout of at least 60 s for uploads. **The real URLs are UNKNOWN until a backend is deployed**; the owner will give you the staging URL and nothing else should be hard-coded: read it from your app configuration (`API_BASE_URL`).

## 3. Connecting your frontend (summary: the details are in `FRONTEND_GUIDE.md`)

1. **Configuration:** only `API_BASE_URL` and a function returning the signed-in user's access token. Never commit tokens or keys; the app never needs RunPod, storage or database secrets.
2. **Sign-in:** the production identity provider is Supabase Auth (not set up yet); locally use `npm run token`. Send `Authorization: Bearer <token>` on every call except `GET /v1/health`.
3. **Templates -> capture -> create:** `GET /v1/templates` (`faces` 1 or 2, `slot_labels` for two-person), camera capture with one 18+ tick per person, `POST /v1/jobs` (multipart: `photo`, optional `photo_2`).
4. **Progress:** upload progress via the client's `onUploadProgress`; then poll `GET /v1/jobs/{id}` (2 s, then 5 s). **Download:** `GET /v1/jobs/{id}/video` returns a short-lived link. **History:** `GET /v1/jobs`.
5. **Errors:** show the API's `message`, branch on `code`; failed jobs carry `category` (`photo` = let the user retry with new photos, `service` = try later).

```ts
import { MytrendClient } from "./examples/mytrend_client";
const api = new MytrendClient({ baseUrl: API_BASE_URL, getToken: () => getAccessToken() });
const [template] = (await api.listTemplates()).filter((t) => t.faces === 1);
const { job } = await api.createJob({ templateId: template.id, photo: selfieBlob, ageConfirmed: true, onUploadProgress: (p) => setUploadBar(p.fraction) });
const done = await api.waitForJob(job.job_id, { onUpdate: (j) => setProgress(j.progress, j.message) });
if (done.state === "completed") playVideo((await api.getVideoLink(job.job_id)).download_url);
else showError(done.message, done.category);
```
Two-person: `api.createJob({ templateId: duo.id, photo: person1, photo2: person2, ageConfirmed: true, ageConfirmed2: true })`; `api.slotsFor(duo)` gives the two capture slots with their labels in the right order.

## 4. Safe staging and testing approach

1. **Stage 0, now: the mock.** Build the UI against `npm run mock`. (Deleting: `DELETE /v1/jobs/{id}` and `.../video` work on the mock too; the header `X-Mock-Delete-Failure: storage | database` forces a 503.) See every failure screen with the `mock_fail_*` test templates (or the header `X-Mock-Outcome: no_face | no_face_2 | service_error` on `POST /v1/jobs`, mock only). Run `npm run demo` and the Postman collection in your CI.
2. **Stage 1: contract tests.** `openapi.yaml` is the source of truth and the real API is already held to it by tests. Run the same Postman collection against the mock, the local real API and later staging by switching the environment.
3. **Stage 2: the REAL API with a simulated GPU (no GPU cost), available now.** Run `web/` locally (`npm run dev`, `API_STORE=memory`): real authentication, validation, 18+ rules, history, isolation and download links; only the video itself is simulated. Later the same setup can be hosted as a staging URL (`API_STORE=memory` is for single-instance staging only).
4. **Stage 3: a real database and limited real GPU (needs owner steps, see `API_STATUS.md` section 4).** Only with the owner's explicit approval and a cost cap, only test accounts, only photos of **consenting adults** (18+) who are the people in the photos; never real customer photos, never celebrity or politician images unless the owner approves a specific test. Staging has its own database and storage, separate from production.
5. **Always:** no secrets in Postman exports or source control; staging tokens are secret variables; photos are never logged or put in analytics; the app must show the 18+ tick for each person.

## 5. How the contract may change

Paths are versioned (`/v1`). The Job fields marked IMPLEMENTED in the spec come from running code and will not change without notice. Everything implemented is covered by contract tests, so a change to it is deliberate and announced; the report endpoint and anything marked PROPOSED can still change. Ask the owner before depending on the report endpoint, credits, or the exact retention of videos. Report anything unclear or missing so it can be added to the contract instead of guessed.

## 6. Known unknowns (do not guess these)

Real base URLs (no deployment yet); the production login set-up (needs a Supabase project); how long videos are kept; real end-to-end processing time through the production queue; template titles, previews and ordering; the labels of the two persons in a two-person template (which one is "person 1"); credits, payments and admin endpoints; rate limits; the final upload size limit.
