# Mytrend_AI app (frontend MVP)

React + TypeScript (Vite). It talks **only** to the Mytrend HTTP API in `web/` (`docs/API_HANDOFF/`), through the shipped client `src/api/mytrend_client.ts` (a copy of `docs/API_HANDOFF/examples/mytrend_client.ts`).

**Status (2026-12-02): works end to end locally against the real local API with MOCK generation (every video is one sample clip). Not deployed. No Supabase project, no R2, no GPU.**

## Launch (two terminals, both free, nothing external)

```
# terminal 1: the API (once: cd web; npm install; npm run setup:local)
cd web
npm run dev                  # http://localhost:8787  (check the start-up line "auth: HS256 key fingerprint ...")

# terminal 2: the app (once: cd frontend; npm install)
cd frontend
npm run dev                  # http://localhost:5173
```
Open http://localhost:5173, create an account, pick a template.

If every call answers "Please sign in again": the API terminal had `AUTH_JWT_SECRET` set in its environment and ignores `web/.env.local` (see the troubleshooting in `web/README.md`).

## What is in it

| Screen | File | Notes |
|---|---|---|
| Register / sign in | `screens/AuthScreen.tsx`, `auth.ts` | registration needs the 18+ confirmation; the local sign-in is `devauth.ts` (below) |
| Template gallery | `GalleryScreen.tsx` | from `GET /v1/templates`; filter one person / two people; the always-failing test templates sit in a developer-only section |
| Create a video | `CreateScreen.tsx` | one or two photo slots (the template's `faces` decides), preview, retake, **two statements per person (18+, and "I own this face / have permission"; wording from `VITE_CONSENT_AGE_TEXT` / `VITE_CONSENT_RIGHTS_TEXT`, not hard-coded; no wording in a production build = no upload form)**, a clear message when one is missing, swap, upload progress, the API's error messages, photos cleared when the API rejects one |
| Job progress / failure / result | `JobScreen.tsx` | polling, refresh on tab return, failure screens (photo vs our side), video preview, Download |
| History | `HistoryScreen.tsx` | newest first, pages, live refresh while a job runs |

## Authentication

The API verifies a Supabase-style JWT. Locally there is no identity provider, so **`devauth.ts` is a Vite dev-server plugin**: it exists only under `npm run dev` (not in `npm run build`), keeps test accounts (scrypt-hashed, git-ignored `frontend/.devauth/`) and signs the same kind of token as `npm run token` with the secret from `web/.env.local`. It refuses to run when that file says production. The API's checks are unchanged.

**For production:** replace the two `request(...)` calls in `src/auth.ts` with Supabase Auth (`signUp`, `signInWithPassword`; `getToken` returns the session's access token) and delete `devauth.ts` and its line in `vite.config.ts`. Nothing else changes.

## Tests

```
npm run typecheck
npm test                      # sign-in helper (registration rules, token accepted by the API's checks, production refusal)
node test/e2e_templates.mjs   # template selection and the whole SIMULATED user journey (27 checks) against YOUR running servers: frontend :5173 + the API from `npm run dev:local-templates` on :8787 (no account created, synthetic images only; the result is the sample clip, not a face swap)
node test/e2e_history.mjs     # 'Delete all my videos' and the retention display (Available until, Expired) in headless Edge: same own ports as e2e_delete, but start the mock with `MOCK_SPEED=10` and `MOCK_RETENTION_S=14`
node test/e2e_delete.mjs      # deleting in a REAL headless Edge/Chrome: needs its OWN servers, so it never touches :8787/:5173: the mock `MOCK_SPEED=10 py -3.12 ../docs/API_HANDOFF/mock_server/mock_server.py --port 8798` and `VITE_API_BASE_URL=http://localhost:8798 npx vite --port 5199 --strictPort` (confirm step, keep it, history updates, video-only delete keeps the job, 503 keeps the row, 404 = already gone)
node test/e2e.mjs             # the whole app in a REAL headless Edge/Chrome against the running servers: register, login, gallery, one- and two-person flows, failures, history, isolation
```

## Not done yet

Real sign-in provider; real template previews and titles (the owner's catalog); camera-only capture (v1 uses the file picker, which opens the camera on phones); report / delete-my-data / credits and payments (not in the API yet); a production host (the API needs one without a 4.5 MB body cap, see `web/README.md`).
