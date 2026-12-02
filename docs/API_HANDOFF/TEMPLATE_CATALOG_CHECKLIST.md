# Template catalog readiness (2026-12-02)

**Bottom line: no real template catalog exists, so the app has nothing real to show.** The API lists only the development sample (`web/data/dev`). Before launch the owner has to approve real templates and fill in the display data below. I invented no templates, listed nothing, activated nothing, created no preview images and changed no allowlist.

## 1. How a template reaches the app (and why nothing is exposed by accident)

A template appears in `GET /v1/templates` and can be submitted **only if both** are true:
1. its entry in the **registry** (the JSON file the GPU worker also loads, `worker/templates*.json`) is `active`, and
2. it has an entry in the **catalog** file (`CATALOG_PATH`) that is not `"listed": false`.

The catalog file is therefore the release list: **nothing is shown to users unless the owner adds it there.** A registry-only template (for example a test clip) stays invisible and cannot be submitted. This is separate from the *source-image* allowlist in `CLAUDE.md` (for face photos used in tests), which is untouched (status EXPIRED).

## 2. Metadata checklist (per template)

| Field | File | Required? | Rule | Notes |
|---|---|---|---|---|
| `id` | registry | yes | `^[a-z0-9_]{1,40}$` | stable: the app sends it as `template_id` |
| `file`, `sha256` | registry | yes (worker) | relative path; the real file's SHA-256 | the worker refuses a file whose hash differs; placeholder hashes are flagged |
| `frames`, `fps`, `width`, `height` | registry | yes | duration = frames / fps, **at most 10 s** | the API returns `duration_s`, `width`, `height` |
| `mask` | registry | yes (worker) | `box` or `occlusion` | worker setting, not shown to the app |
| `faces` | registry | optional (default 1) | **1 = one person, 2 = two people** | decides one or two photos in the app |
| `face_slots` | registry | two-person only | two different slots | worker setting: which face each photo goes on |
| `label_region` | registry | optional | inside the frame | present when the "AI Generated" label is baked into the template; otherwise the overlay finalizer adds it (every output needs the visible label) |
| `active` | registry | optional (default true) | | `false` hides the template everywhere |
| `title` | catalog | **yes** | non-empty, at most 80 characters | the card name |
| `description` | catalog | recommended | at most 300 characters | one or two sentences |
| `preview_url` | catalog | recommended | **https** URL of an **approved** preview, or null | the app shows a placeholder when null |
| `slot_labels` | catalog | **yes for two-person**, forbidden for one-person | two different strings, at most 40 characters each | who is person 1 (`photo`) and person 2 (`photo_2`), for example "Person on the left" / "Person on the right" |
| `sort` | catalog | optional | number | display order |
| `listed` | catalog | optional | `false` hides it | the owner's release switch |

**Supported output formats.** The API does not expose a format field, because every output is the same: **MP4, H.264 video, AAC audio (when the template has audio), at the template's own width x height**, with the visible "AI Generated" label and provenance metadata. The v1 product format is **9:16, 720x1280 or 1080x1920, 30 fps, at most 10 s**; the readiness tool reports any template that deviates (as a note for the owner to decide, since the worker accepts other sizes). The frame rate is not returned by the API; if the app needs it, adding `fps` to the template response is a small, additive change that I did not make (the contract stays as accepted).

## 3. The readiness tool

`npm run catalog:check` (in `web/`) validates a registry + catalog pair and prints what is missing:
```
CATALOG_CHECK_REGISTRY=<registry.json> CATALOG_CHECK_CATALOG=<catalog.json> npm run catalog:check
CATALOG_CHECK_STRICT=1 ...        # also fails when a LISTED template still has a blocker: run this before releasing anything
```
Findings: **blocker** (must be fixed before the template may be listed), **missing** (the API works, the app looks poor), **note** (a difference from the v1 product format). It is read-only: it never lists, activates or edits anything. The API itself also refuses to start with a structurally invalid catalog.

## 4. What exists today (output of the tool on the real registries, 2026-12-02, read-only)

| Registry | Template | In the catalog? | Findings |
|---|---|---|---|
| `worker/templates.example.json` | `m2_nana` (720x1280, 25 fps) | no | not listed; **restricted footage** ("third-party, private technical testing only"); 25 fps; no baked AI label |
| | `m3_ironman` (496x496, 30 fps) | no | not listed; **restricted footage**; square 496x496; no baked AI label |
| `worker/templates_gate2a.json` | `m3_ironman_labelled` (496x496, label baked) | no | not listed; **restricted footage**; square 496x496 |
| (none) | the two-person test clip `duo_car_10s_1440.mp4` (1440x768, 30 fps) | **not even in a registry** | needs a registry entry (`faces: 2`, face slots, real hash) and is also third-party footage |
| `web/data/dev` | `mock_solo_1`, `mock_solo_2`, `mock_duo_1`, `mock_fail_*` | yes (development sample) | sample ids and placeholder hashes: never for users |

**What is missing across the board:** a title, description, preview and (for two-person) slot labels for every real template; **no real template has been approved for listing**; all three existing registry entries carry a rights restriction ("original or licensed templates and music only" is the project rule, and these clips are marked technical-test only), so they must not be released to users; the clips are not the v1 format (two are square, one is 25 fps). A two-person template additionally needs its worker-side face slots verified on a real run (the D1 test proved the two-pass method on one clip, not every clip).

## 5. Safe example entries

`web/data/example/registry.example.json` and `catalog.example.json` show the exact shape. Every value is a placeholder (`example_` ids, all-zero hashes, "EXAMPLE ONLY" titles, `example.invalid` URLs) and the tool flags them as blockers, so they cannot be released by accident:
```json
"example_duo_scene": {
  "title": "EXAMPLE ONLY - a two-person template",
  "description": "EXAMPLE ONLY - two people share this scene; the user adds one photo for each.",
  "preview_url": "https://example.invalid/previews/example_duo_scene.jpg",
  "slot_labels": ["Person on the left", "Person on the right"],
  "sort": 20
}
```
Rules for real entries: use only **original or licensed** footage; previews must be **approved assets** (never a screenshot of unlicensed footage and never a real person's photo without approval); do not put any person's photo in the catalog.

## 6. Steps to release a template (all owner decisions)

1. Confirm the footage is original or licensed, and decide it may be shown to users.
2. Prepare the clip in the product format; run the worker's template preparation; add its registry entry (real hash, `faces`, face slots for two-person); verify on a real run.
3. Add its catalog entry (title, description, an approved https preview, slot labels for two-person).
4. `CATALOG_CHECK_STRICT=1 npm run catalog:check` must pass for the files you will deploy.
5. Set `listed` (or simply keep the entry) and deploy the two files; the API picks up a changed catalog without a restart.
