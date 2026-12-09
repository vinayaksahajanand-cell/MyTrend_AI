# DigitalOcean Spaces setup (object storage) and adding templates

Spaces is S3-compatible, so the API (`web/`), the worker and the Template Admin all use the same four settings. **You create the Space and the key in your own DigitalOcean account; the key is never put in the repository.**

## 1. Create the Space and a key (DigitalOcean dashboard)
1. Spaces Object Storage -> Create a Space: pick a region close to your users/GPU (for example `nyc3`), keep **File Listing: Restricted**, name it (for example `mytrend`).
2. Spaces -> Access Keys -> Generate a key. Prefer a key limited to this Space (read/write/delete). Copy the secret now; it is shown once.
3. (Optional) Settings -> enable the CDN for faster template previews, and add a lifecycle rule that deletes `outputs/` after `VIDEO_RETENTION_DAYS`.

## 2. Settings (names only; put the values in the git-ignored `.env`, never in a tracked file)
```
S3_ENDPOINT=https://nyc3.digitaloceanspaces.com     # region (nyc3) is derived from this
S3_BUCKET=mytrend                                    # the Space name
S3_ACCESS_KEY_ID=...
S3_SECRET_ACCESS_KEY=...
S3_REGION=                                           # optional; default = region in the endpoint
S3_PUBLIC_BASE_URL=                                  # optional; CDN or custom domain for preview images
```
Production API: `STORAGE_DRIVER=s3` plus the same names (`web/production.env.example`). Worker: same names (`worker/storage_s3.py`, `TEMPLATES_SOURCE=storage`).
Check from your PC: `py -3.12 -I scripts/r2_roundtrip.py` and `node scripts/r2-check.mjs` (the filenames still say r2; they test any S3-compatible store). Spaces needs path-style addressing, which both use.

## 3. Add a template and use it (development)
1. Start the API with the admin templates: in `web/`, `npm run dev:local-templates`. Start the app: in `frontend/`, `npm run dev`.
2. Open `http://localhost:5173/#/admin` -> **Add a new template**: name, description, 1 or 2 people, the MP4 (9:16, at most 200 MB, `ffmpeg`/`ffprobe` must be installed).
3. The template appears in the **Templates** gallery (poster + play button). Select it, upload a photo and generate. (Locally the job is simulated; real rendering needs the Pod/Serverless worker.)
4. If the `S3_*` settings are present when `npm run dev` starts, every upload is also stored in the Space: `template-library/<id>/<sha256>.mp4` (private) and `template-library/<id>/<sha12>.jpg` (poster, public-read, used as the catalog `preview_url`). The admin shows **In Spaces**; the **Store in Spaces** button retries after an outage or after you add the settings later. A Spaces failure never loses the local copy.

## 4. Publishing for the real worker
The worker reads `templates/registry.json` and AI-label-baked videos from the Space. Run `scripts/publish_template.py build` then `apply` (needs your approval to upload; see its header). Its credentials are the same `S3_*` names.
