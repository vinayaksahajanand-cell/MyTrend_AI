# Co-worker setup: Admin (dev) and Template admin

There are two admins. They run in different places on purpose.

| Admin | Where it runs | Who can use it | Login |
|---|---|---|---|
| **Admin (dev)** (`#/admin`) | Only on a PC running `npm run dev` | The person at that PC | None. It is localhost only |
| **Template admin** (`#/prod-admin`) | On the deployed site and API | Anyone with the owner token | Owner token |

Admin (dev) is a Vite dev-server plugin (`frontend/devadmin.ts`, `apply: "serve"`). It edits files on the PC running it and has no login, so it is never part of `npm run build`, and `frontend/devtunnel.ts` returns 403 for it even through a tunnel. This is intentional. Do not try to deploy it.

## A. Template admin on the deployed server

1. Pull the latest `main` (must include the API users admin, commit `d4b8722` or later).
2. Set on the API server (environment variables), then restart the API:
   ```
   ADMIN_TOKEN_SHA256=<64-character hash>
   ADMIN_TEMPLATES_DIR=<folder on persistent disk>
   PARTNER_KEYS_PATH=<file path on persistent disk>
   API_CORS_ORIGINS=<the exact address of the frontend, e.g. https://app.example.com>
   ```
   Make a token and its hash on any PC:
   ```
   node -e "const c=require('crypto');const t=c.randomBytes(32).toString('hex');console.log('TOKEN (keep secret):',t);console.log('HASH (ADMIN_TOKEN_SHA256):',c.createHash('sha256').update(t).digest('hex'))"
   ```
   Only the hash goes on the server. The token goes in a password manager.
3. Build the frontend with the page switched on (in `frontend/`):
   ```
   VITE_ADMIN_PAGE=1
   VITE_API_BASE_URL=https://<api address>
   npm ci
   npm run build
   ```
   Keep the other `VITE_*` values the site already uses (`VITE_SUPABASE_URL`, `VITE_SUPABASE_ANON_KEY`, consent texts).
4. Publish `frontend/dist/` to the frontend host.
5. Open `https://<frontend address>/#/prod-admin`, paste the owner token, and add or delete templates and API users.
6. Optional: build this copy separately and host it at a private address so the page is not in the public site build.

Checks: `GET /v1/admin/templates` with `Authorization: Bearer <token>`: 200 works, 404 means env not set or API not restarted, 401 means token and hash do not match.

## B. Admin (dev) on the co-worker's own PC

1. Clone the repo and `git pull origin main`.
2. In `frontend/`: `npm ci`, then `npm run dev`.
3. Open `http://localhost:5173`. The **Admin (dev)** link shows in the nav.
4. Follow `docs/DEVELOPER_SETUP.md` for the API side and the rest.

To see **both** tabs on that PC, start the frontend with `VITE_ADMIN_PAGE=1` as well:
```
$env:VITE_ADMIN_PAGE=1; npm run dev
```
and add `http://localhost:5173` to `API_CORS_ORIGINS` on the API it points at.

## Why a tab is missing

- No **Admin (dev)**: the site is a built copy, or not on localhost. Run `npm run dev` on the PC.
- No **Template admin**: the build was made without `VITE_ADMIN_PAGE=1`. Rebuild and redeploy.
- CORS error in the browser: the page address is not in `API_CORS_ORIGINS`.
- 404 from admin calls: admin env not set or API not restarted. 401: wrong token.
