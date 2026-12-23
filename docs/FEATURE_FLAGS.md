# Feature flags and compatibility (what can be switched, what it needs, what is safe by default)

Written 2026-12-21 from the code (read-only). **No value here was changed anywhere.** "UNKNOWN" means the code or notes do not say; do not guess it, test it. The release gate (`scripts/release/release_check.py`, check R6) fails when the code reads a setting name that is not listed in this file, so add new names here in the same change that introduces them.

Rule that protects production: **an API flag that lets the admin publish a new feature must be switched on only AFTER the RunPod endpoint runs a worker image that knows the feature.** An old worker refuses the whole registry over one unknown setting, which stops every template, not just the new one.

## A. API server flags (`web/.env` on the VPS; names only, values are never written in documents)

| Name | Default | What it allows | Needs on the worker | Status on the live server (names read 2026-12-21) |
|---|---|---|---|---|
| `ADMIN_WORKER_FACE_SLOT_MODE` | off (anything but `1`) | Publish may save left/right "position" face selection (and tight-reference variants) | worker image built on or after 2026-12-10 | set (ON) |
| `ADMIN_WORKER_SEGMENTS` | off | Publish may save per-part settings (`segments`) | image that knows `segments`; with the `many` mask it also needs the two extra mask models in the image | set (ON) |
| `ADMIN_WORKER_MANY_MASK` | off | Publish may save the `occlusion_many` mask | `proud-nod-test-20261216a` or newer, with `xseg_2` and `xseg_3` in the image (documented layer: `infra/docker/model-layer-xseg-many/README.md`; the 13-model procedure alone does NOT include them) | set (ON) |
| `ADMIN_WORKER_CONTACT` | off | Publish may save contact protection (matte packs, mouth zone) | the image that carries `worker/contact.py` and the pack merge; exact minimum tag UNKNOWN | not in the names list (OFF) |

Other API settings are connection or secret settings (database, storage, auth, partner keys, `RUNPOD_*`): they are not feature flags and are not listed here. See `docs/CONFIGURATION.md` and `web/.env.example`.

## B. Worker settings (RunPod endpoint environment, read in `worker/serverless.py`)

Experimental switches. All default to OFF; they accept exactly `0` or `1`.

| Name | Default | Effect | In git? |
|---|---|---|---|
| `OUTPUT_REPAIR_FRAMES` | `0` (off) | after the render, repairs an isolated bad frame (one frame, from its neighbours) | in `release/stable` (merge of `feature/frame-repair`, 2026-12-21) |
| `OUTPUT_REPAIR_MAX_FRAMES` | `3` | most frames one job may repair | in `release/stable` (merge of `feature/frame-repair`, 2026-12-21) |
| `OUTPUT_REPAIR_PAD_AFTER` | `0` (off) | also repairs the frame after the bad one | in `release/stable` (merge of `feature/frame-repair`, 2026-12-21) |
| `COUNT_FACES_PROVIDERS` | `cuda` | execution provider of the face counter used by the repair check | in `release/stable` (merge of `feature/frame-repair`, 2026-12-21) |
| `COUNT_FACES_SCRIPT` | path inside the image | the counter script | in `release/stable` (merge of `feature/frame-repair`, 2026-12-21) |
| `TEMPLATES_FETCH` | `eager` (not 0/1: the only values are `eager` and `lazy`) | `lazy` fetches only the registry at start-up and each job's template file when the job needs it (needs `TEMPLATES_SOURCE=storage`); `eager` downloads every active template at start-up | in `feature/lazy-fetch-on-stable` only (rebased from `backup/lazy-template-fetch`, 2026-12-22); NOT in `release/stable`, never run on a GPU |
| `GPU_CLAIM_GATE_ENABLED` | off | pauses claims while the hosted controller drains the Pod; needs migration 012 | yes |

Production-shape settings (not feature flags): `MYTREND_ENV`, `DATABASE_URL`, `STORAGE_BACKEND`, `STORE_BACKEND`, `LOCAL_STORAGE_DIR`, `TEMPLATES_SOURCE`, `TEMPLATES_ROOT`, `TEMPLATES_JSON`, `TEMPLATES_CACHE_DIR`, `TEMPLATES_REGISTRY_SHA256`, `TEST_SUBMIT_ALLOWED_SHA256`, `CONSENT_WORDING_VERSIONS`, `MODELS_DIR`, `MODEL_MANIFEST_SHA`, `MODEL_MANIFEST_CRC`, `FF_DIR`, `FF_PYTHON`, `CHECKER_PYTHON`, `VERIFY_SWAP_SCRIPT`, `WORK_DIR`, `COST_LOG`, `RUNPOD_POD_ID`. Changing any of them changes production behaviour; none is changed by the release tooling.

Tuning numbers and limits (not feature flags; each has a built-in default and a safe range in `config_from_env`; changing one changes production behaviour, so none is touched by the release tooling): `EXECUTION_BUDGET_S`, `JOB_TIMEOUT_S`, `JANITOR_EVERY_S`, `LABEL_TOLERANCE`, `RATE_PER_HOUR`, `DB_CONNECT_TIMEOUT_S`, `DB_STATEMENT_TIMEOUT_MS`, `DB_LOCK_TIMEOUT_MS`, `JOBS_DB_PATH` (local test store), `ENABLE_TEST_SUBMIT` (test submit door, off by default, refused in production), and the output-check limits `OUTPUT_FRAME_TOLERANCE`, `OUTPUT_MAX_UNSWAPPED_PCT`, `OUTPUT_MAX_UNSWAPPED_RUN` (how many unswapped frames a finished video may have before the job is refused; code defaults 10 frames, 15 % and a run of 48 frames).

## C. Per-template render settings (stored in the published registry, so each template keeps its own pipeline)

`mask` (`occlusion`, `box`, `region`, `occlusion_many`), `detector_score` (0.1 to 0.9, steps of 0.05), face selection (`face_slots`, left/right position, tight reference), `enhancer`, `mask_blur`, `mask_padding`, `segments` (per-part overrides), `contact`. A template with none of these keeps the unchanged command. This is the mechanism that lets an improvement be tried on selected templates first: change one template's entry, leave the others.

## D. What does NOT exist yet (proposal only)

* A per-template "pipeline version" or "worker image minimum" field. Compatibility is enforced only by the operator ordering in the rule at the top.
* A staging endpoint or staging registry. Staging today means: a second RunPod endpoint with the new image and `max workers 0` until a test, plus a private registry copy; see `docs/RELEASE_PIPELINE.md`.
