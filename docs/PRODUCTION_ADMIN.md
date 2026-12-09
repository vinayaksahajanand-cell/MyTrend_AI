# Production template admin (owner-only)

The Vite "Template Admin" only runs on a developer PC. The production API has its own small admin so the owner can stage new templates on the server.

**What it does:** upload a source MP4 (title, one or two people, category; real MP4, readable by ffprobe, at most 10 s), then press **Publish**: the server adds the visible AI label, adds the template to the registry and catalog, and uploads to your Space so the worker and the app can use it. Also list, view, delete.
**What it does not do:** the face-detector check (`validation` stays `not_run`; look at the video yourself), delete or unpublish a live template, change the worker's `TEMPLATES_REGISTRY_SHA256` pin (see below). `scripts/publish_template.py` still works for the stricter, validated path.

## Turn it on
1. Make an owner token and its hash (command in `web/production.env.example`). Keep the token secret; put only the hash in `ADMIN_TOKEN_SHA256`.
2. Set `ADMIN_TEMPLATES_DIR` to a persistent private folder (mounted volume). `ffprobe` must be installed on the server.
3. Restart. With either setting missing the routes answer the same 404 as any unknown path.

## One-time setup for Publish
```
mkdir -p $ADMIN_TEMPLATES_DIR/published/templates
echo '{"templates":[]}'  > $ADMIN_TEMPLATES_DIR/published/registry.json
echo '{"templates":{}}'  > $ADMIN_TEMPLATES_DIR/published/catalog.json
```
Then set `TEMPLATE_REGISTRY_PATH=$ADMIN_TEMPLATES_DIR/published/registry.json` and `CATALOG_PATH=$ADMIN_TEMPLATES_DIR/published/catalog.json` (the API re-reads them when they change: no restart per publish). Needs `ffmpeg` on the server, the `S3_*` settings (without them Publish stops before the upload and says so), and the label image at `../worker/assets/ai_label.png` (or `ADMIN_LABEL_PNG`). Behind nginx set `proxy_read_timeout 600s;` (encoding takes a minute or more) and `client_max_body_size 210m;`.
- Order: video upload, then the registry last (so it never points at a missing file), read back and compared; the local live files are written only after that succeeds.
- The bucket's current registry is the base: other ids in it are kept, the same id is replaced.
- If the worker endpoint has `TEMPLATES_REGISTRY_SHA256` set, it must be updated after each publish (the pin is the registry's SHA-256, returned as `registry_sha256`); if it is not set, nothing to do.
- API: `POST /v1/admin/templates/<id>/publish` (owner token).

## Use it
```
curl -H "Authorization: Bearer $OWNER_TOKEN" https://API/v1/admin/templates
curl -H "Authorization: Bearer $OWNER_TOKEN" -F video=@clip.mp4 -F title="Cape entry" -F faces=1 -F category=action https://API/v1/admin/templates
curl -X DELETE -H "Authorization: Bearer $OWNER_TOKEN" https://API/v1/admin/templates/cape_entry
```
Two-person: `-F faces=2 -F slot_label_1="Person on the left" -F slot_label_2="Person on the right"`. Category `romance_kissing` gives the id an `rk_` prefix (private 18+ tab). Same id twice = 409.

## Layout (same as the dev admin, so `scripts/publish_template.py --admin-dir <ADMIN_TEMPLATES_DIR>` reads it)
`state.json`, `uploads/<id>/<sha256>.mp4`, `local_api/registry.json`, `local_api/catalog.json`. The API's own catalog is not changed by this.

## Safety
Separate owner secret (SHA-256 only on the server, constant-time check, per-IP rate limit applies); not usable with user JWTs or `mtk_` keys; no CORS preflight allowance; ids and file names never become paths; videos are stored under their SHA-256; delete removes the staged file only (nothing in the bucket).

## The admin page (frontend)
A "Template admin" page (`#/prod-admin`, `frontend/src/screens/ProdAdmin.tsx`) wraps the same API: connect with the owner token, add (solo/duo, category, MP4), Publish, list, delete.
- It exists only in a build made with `VITE_ADMIN_PAGE=1` (a public build has no page and no nav link). `VITE_API_BASE_URL` must point at the API.
- The token is typed into the page and kept in memory only (never localStorage or a URL); "Forget token" or a reload clears it.
- The API must allow the page's address: add it to `API_CORS_ORIGINS` (the admin routes use the normal CORS setting; GET, POST, DELETE and the Authorization header are already allowed).
- Safest use: build and open it only for yourself (for example on localhost against the production API), not on the public site.

## API users (partner keys)
The admin also manages **API users**: partner apps that call this API from their own server with `Authorization: Bearer mtk_<id>_<secret>` plus an `X-Mytrend-End-User` header. (People who sign up in the app are Supabase accounts, not managed here.)
- Needs `PARTNER_KEYS_PATH` (a writable file on a persistent volume; same file and format as `web/scripts/partner-key.mjs`). Without it the routes answer 404 and the page hides the section.
- `GET /v1/admin/partners` lists (never the hash or secret). `POST /v1/admin/partners` with JSON `{"name":"Acme app","expires":"2027-12-31"}` creates a key and returns it **once** in `key`. `DELETE /v1/admin/partners/<id>` revokes it. The verifier re-reads the file on change, so a new key works and a revoked key stops at once, no restart.
- The page's "API users" section does the same: create (the key is shown once with a Copy button), list, revoke.
