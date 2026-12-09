# Developer setup: run Mytrend_AI locally and access the templates

Everything here runs on your own PC. No cloud account, no GPU and no API keys are needed. Renders are simulated locally (every finished video is one sample clip); real renders need the cloud setup in `docs/SERVERLESS_DEPLOY_RUNBOOK.md`.

## What you need
- Git, **Node 22.6 or newer** (the frontend needs 22.6+, the API 20.6+), and **ffmpeg + ffprobe on the PATH** (uploads, posters and the technical checks use them).
- Windows PowerShell commands are shown; on macOS/Linux use `cp` instead of `Copy-Item`.

## 1. Get the code (the templates are in the repo)
```
git clone https://github.com/vinayaksahajanand-cell/MyTrend_AI.git
cd MyTrend_AI
```
Already cloned? `git pull`.
- The template videos are under `templates/` (`templates/source/...`, `templates/uploads/<id>/<sha256>.mp4`).
- The template list (registry + catalog) is `deploy/templates_seed/registry.json` and `catalog.json`. Each video's SHA-256 is recorded there.

## 2. Start the frontend and the Template Admin
```
cd frontend
npm install
npm run dev
```
- Gallery: http://localhost:5173
- Template Admin: http://localhost:5173/#/admin (menu link **Admin (dev)**). It exists only on this dev server, only on `localhost`, never in a built or deployed copy.
- On first start the admin imports the committed seed by itself (each video only if its SHA-256 matches). Set `MYTREND_SEED_IMPORT=0` to turn that off.
- Romance and kissing templates (ids starting with `rk_`) are in the **Private** section behind an "I am 18 or older" tick, in the gallery and on the candidates page.

### Add a template
Use **Add a new template** in the admin: name, description, one or two people, category (or "+ New category..."), and the MP4. Videos must be 9:16, 30 fps, 10 s or less. The admin then updates, by itself:
1. `out/dev_admin/local_api/registry.json` and `catalog.json` (git-ignored, local),
2. `deploy/templates_seed/registry.json` and `catalog.json` plus the video under `templates/` (committed files). Set `MYTREND_SEED_MIRROR=0` to turn this off.

Commit those files to share the template. New videos are git-ignored by default, so add them with `git add -f templates/uploads/<id>`.

## 3. Start the REST API on the seed templates
```
cd ../web
npm install
Copy-Item .env.example .env.local        # never commit .env.local
```
Edit `.env.local`. Take the minimum local values from `web/README.md` ("Run it locally with no GPU and no accounts": random 32+ character secrets, `API_STORE=memory`, `DEV_SIMULATE_SPEED=1`, `DEV_SAMPLE_VIDEO`), and point the template files at the seed (use your real repo path):
```
TEMPLATE_REGISTRY_PATH=<repo>/deploy/templates_seed/registry.json
CATALOG_PATH=<repo>/deploy/templates_seed/catalog.json
TEMPLATE_FILES_ROOT=<repo>/templates
```
(The defaults in `web/data/dev` list only 6 mock templates.) Then:
```
npm run dev
```
The API is at http://localhost:8787 (Swagger: http://localhost:8787/v1/docs, OpenAPI: `/v1/openapi.yaml`).

## 4. Authorize and call it
Every endpoint except `/v1/health` needs a bearer token.
```
cd web
npm run --silent token
```
It prints the token only (run it in the `web` folder, and in the same terminal environment as the server, so both use the same `AUTH_JWT_SECRET`). Then:
```
curl.exe http://localhost:8787/v1/templates -H "Authorization: Bearer <token>"
```
Or click **Authorize** on the Swagger page and paste the token. `401 UNAUTHENTICATED` means no token, an expired one (12 h), or a different `AUTH_JWT_SECRET`.

Template endpoints: `GET /v1/templates`, `GET /v1/templates/{id}`. A template with `faces: 1` takes one photo, `faces: 2` takes two. Creating a job also needs the 18+ and permission declaration for every person (the API and worker enforce it). There is no REST endpoint for adding templates: use the admin.

## 5. Optional: the face check in Validate
Validate's technical checks (size, fps, length, decode) need only ffmpeg. The face check needs Python 3.12 with numpy and onnxruntime, and the detector model. Without them it reports "unavailable", never a pass.
```
py -3.12 -m venv .venv_identity
.venv_identity\Scripts\python.exe -m pip install numpy onnxruntime
```
Put `yoloface_8n.onnx` at `infra_models\facefusion-3.9.2\yoloface_8n.onnx` (or any folder, then set `MYTREND_MODEL_DIR` to it). It is not in the repo and the validator never downloads it. Official source: `https://github.com/facefusion/facefusion-assets/releases/download/models-3.0.0/yoloface_8n.onnx`; expected SHA-256 `821cdbb1e65fbbabdde7dd0933f754797a343e56fd962729c61ffcefcd135929`; licence GPL-3.0. Check:
```
.venv_identity\Scripts\python.exe -I scripts\catalogue_probe.py --file templates\source\car_duo.mp4 --faces 2 --json
```
To use another Python, set `MYTREND_PROBE_PYTHON`.

## Rules
- Never commit `.env.local`, keys, tokens or personal photos (`selfies/`).
- The templates are private test footage, not licensed templates.
- Do not start Pods, create cloud endpoints, push images or spend money without the owner's approval.
- Production notes: the API's `CONSENT_WORDING_VERSION` must be one of the worker's `CONSENT_WORDING_VERSIONS` (`scripts/consent_wording_preflight.py` checks it), and production mode needs an `https://` preview URL per template.
