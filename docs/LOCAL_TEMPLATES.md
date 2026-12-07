# Why the localhost gallery showed only the mock templates, and how to see every eligible template (2026-12-03)

## Root cause (not a bug in the API or the frontend)
The localhost API (`npm run dev`, settings from `web/.env.local`) loads exactly ONE registry + catalog pair:
`TEMPLATE_REGISTRY_PATH=./data/dev/registry.json`, `CATALOG_PATH=./data/dev/catalog.json`, the six **mock** templates (`mock_solo_1`, `mock_solo_2`, `mock_duo_1`, `mock_fail_*`). The real private templates are registered and listed in a **different** pair, `out/pod_session/api_registry.json` + `api_catalog.json` (`drishyam_solo_01`, `duo_couch_talk_1`), which only the Pod-mode stack loads (`out/pod_session/api.pod.env` overrides the two paths; the enhancer variants have their own pair in `out/pod_variants/`). When the API is started the normal way, the private pair is never read, so those templates cannot appear. They did appear during the GPU test only because that stack was started with the override.

The API's rule (`web/lib/catalog.ts`) was confirmed, not changed: a template is exposed only if it is **active in its registry AND has an entry in its catalog** (and, in production, passes the strict rights review).

## What I checked (all read-only)
| Layer | Finding |
|---|---|
| API response on `localhost:8787` (a minted token) | 6 templates: the mock set. Correct for its configuration. |
| Frontend (`localhost:5173`, a throwaway headless browser with an injected token, no account created) | Main grid: `Mock solo dance 1`, `Mock solo scene 2`, `Mock duo scene`. The three `mock_fail_*` templates are in the collapsed "Developer test templates" panel (by design, development only). Client and rendering are correct: every template the API sent is shown. No console error. |
| `.env.local` / paths | Point at `data/dev`; no override present. CORS and the API base URL are fine. |
| Visibility filters | Every entry of the private pair is active and listed. The repository drafts (`templates/private_test/*.json`, `worker/templates*.example.json`: M2, M3, M3 labelled, `solo_closeup_talk_1`) are `active: false` or have no catalog entry: **not eligible, by design** (unlicensed footage), and they stay hidden. |

## Fix (local, safe, opt-in)
`scripts/local_templates_overlay.py` merges the eligible entries of the registries into ONE private overlay under `out/local_templates/` (git-ignored) and writes an env file for it. It only reads the sources and writes under `out/`; `web/data/dev`, the registries and the video files are untouched; entries that are inactive or have no catalog entry are never added; a conflicting duplicate id stops it; the private entries come first; the restriction note of a restricted registry is carried onto each entry, so the production-strict review still withholds them (the overlay is for localhost only); and the plain dev API only SIMULATES a job on them (the sample clip). Add `--variants` to include the three enhancer variants.

```
npm run dev:local-templates        # in web/: builds the overlay and starts the API with it (details below)
```
(The two environment variables it sets are `TEMPLATE_REGISTRY_PATH` and `CATALOG_PATH`; `py -3.12 scripts/local_templates_overlay.py` alone only builds the files and prints the same override for a manual start.) A catalog change needs no restart afterwards (the API re-reads the files when they change), but switching to the overlay does, because the paths are read at start. Remove the two variables (or use a new terminal) to return to the mock set. **State now:** the localhost API on 8787 is `npm run dev:local-templates` started by me in a hidden window (script PID 25452, `next dev` PID 21432; `out/local_templates/api.pid` names the script). Your API from before (PID 7240) had stopped by the end of my earlier work for a reason I could not determine (the full test suite, run again since while an API was up, did NOT stop it; docs check and type check do not touch it). Your Vite frontend (PID 19924) was never touched. To stop my API: `taskkill /PID 21432 /T /F` (the script then exits by itself and removes its pid file), then start whichever mode you want in a terminal of your own.

> **2026-12-03 update:** the overlay also reads `out/pod_m3` (the M3 solo test template `m3_ironman_labelled`, prepared with `py -3.12 scripts/pod_templates_prepare.py --m3`), so the local-templates gallery now has 9 templates: 6 selectable ones (M3 close-up, couch talk, movie scene, mock solo 1, mock solo 2, mock duo) plus the 3 developer tests. Counts elsewhere in this page (8 and 5) are from before that change.

## Switching between the two modes (one command each, one API at a time)

| Mode | Command (in `web/`) | Gallery | Jobs |
|---|---|---|---|
| **Mock only** (unchanged) | `npm run dev` | the 6 mock templates (3 in the main grid, 3 test templates in the collapsed developer panel) | simulated (sample clip) |
| **Local templates** | `npm run dev:local-templates` | the 5 selectable templates: `Private test: couch talk`, `Private test: movie scene`, `Mock solo dance 1`, `Mock solo scene 2`, `Mock duo scene`, plus the 3 test templates in the developer panel | simulated (sample clip, no face swap; the result screen says "Demo mode") |
| Real rendering (needs approvals) | the Pod-mode stack, `docs/REAL_SOLO_READINESS.md` | the private pair only | real FaceFusion on an owner-started Pod |

`npm run dev:local-templates [-- --port 8787] [--variants] [--check]` builds the overlay (`scripts/local_templates_overlay.py`, read-only on its sources, writes only `out/local_templates/`), points the same `next dev` at it (`TEMPLATE_REGISTRY_PATH` and `CATALOG_PATH`; values you already set in the shell win) and runs in the FOREGROUND (Ctrl+C stops it, nothing stays in the background). It prints the template list first, and the API's own start-up log says what it loaded: `[mytrend-api] templates: LOCAL TEMPLATES overlay (...): 8 exposed (...); registry=..., catalog=...` (the plain mode says `default set`). `--check` does everything except starting the server (exit 0 = would start).

**Switch:** stop the running API (Ctrl+C in its terminal), start the other command. **Only one API may run:** the starter refuses when the port answers or when `out/local_templates/api.pid` names a live process, tells you the PID and exactly what to stop, and starts nothing; a stale pid file is ignored and removed. The frontend (`frontend/`, `npm run dev`) needs no change or restart: it just asks the API on 8787. A gallery that looks wrong is answered by the first lines of the API log (which template files, how many exposed).

## Verification
* **In your own frontend:** with the API on 8787 serving the overlay, a throwaway headless browser (injected token, no account created) opened `localhost:5173`: the API returned **8 templates**; the main grid shows couch talk, movie scene, mock solo 1, mock solo 2 and mock duo (private first); the 3 `mock_fail_*` templates are in the collapsed developer panel; no console error.
* Throwaway API (a copy of `web/`) on port 18787 with the overlay + my own Vite on 15173, both stopped and deleted afterwards: the API listed **8 templates** and the gallery rendered **5 in the main grid** (couch talk, mock solo 1, movie scene, mock solo 2, mock duo) and the **3 test templates in the collapsed developer panel**, no console error. (This was the first version of the overlay; the only later change keeps the restriction note and puts the private ones first.)
* `scripts/tests/test_local_templates_overlay.py` (5 unit tests: eligibility, merge order, duplicates and conflicts, restriction carried over, ineligible entries never added) and `web/test/local_templates_overlay.test.ts` (3 tests on the real registries: all eligible templates in the API's own catalog loader, private first, sources unchanged by hash, `--variants` gives 11 without a duplicate, strict review still withholds the restricted private ones).

## Not changed
No template, video file, registry or catalog source was added or modified; no Pod, GPU job, photo or consent; Session 2 untouched; the frontend and API code are unchanged.

## 24 catalogue candidates in the localhost gallery (development only, 2026-12-04)

The localhost gallery (`frontend/`, `npm run dev`) shows, below the normal templates, a section **"Catalogue candidates (24) - development only"**. These are Session 3's planning entries from `.worktrees/template-catalogue/catalogue/catalogue.json`. They are **not templates**: no footage, no rights record, no validation, none active, none selectable.

**How it works.** A Vite dev-server plugin (`frontend/devcatalogue.ts`, `apply: "serve"`) reads the catalogue file READ-ONLY and serves a whitelisted projection at `/__dev/catalogue` (id, title, description, category, solo/duo, slot labels, rights status, validation status, active flag, size target, preview if a real preview file exists). It never serves the sourcing brief, source, licence, evidence or approver. The component `frontend/src/screens/CandidateCatalogue.tsx` renders it only under `import.meta.env.DEV`. Neither exists in `vite build` (checked: no dev-only string in the production bundle). No API route, no OpenAPI field, no worker registry and no catalog file is touched, and no candidate has a link, button or file input into the create flow, so none can start generation (and none is in the API registry).

**What you see.** Six filters (All, Trending, Bollywood, Dance, Action, Dialogue; counts 24, 5, 5, 5, 5, 4), 21 Solo and 3 Duo cards (duo cards show "Person on the left / Person on the right"), the badges **Needs source**, **Not validated**, **Inactive**, and **Preview pending** on every card (a preview is shown only if the catalogue names a preview file that exists inside the repository; none does today). The layout is responsive (4 columns wide, 2 on a phone).

**Category contract.** Session 1's proposal (`docs/API_HANDOFF/TEMPLATE_CATEGORY_PROPOSAL.md`) and Session 3's note (`.worktrees/template-catalogue/docs/TEMPLATE_CATEGORY_CONTRACT.md`) agree on everything except the value list; Session 3's five values (`trending_reels`, `bollywood_movie_scene`, `dance`, `action_hero_entry`, `dialogue_reaction`) are what the filters use. This gallery reads the category from the catalogue file directly, so it does **not** need the API field and nothing was changed in the API contract. The owner still decides the final list before the API field is added.

**Launch.** Start the API (`npm run dev` in `web/`) and the frontend (`npm run dev` in `frontend/`), sign in at http://localhost:5173 and scroll below the templates. If the catalogue file is missing the section says so and the rest of the gallery is unchanged. Override the file with `MYTREND_CATALOGUE_FILE=<path>`.

**Note on a running Vite.** Vite re-optimises its dependencies when `vite.config.ts` changes. A dev server that was already running when that file changed can end up answering `504 Outdated Optimize Dep` (a blank page). Fix: Ctrl+C in its terminal and run `npm run dev` again (or `npm run dev -- --force`).

**Tests.** `frontend/test/devcatalogue.test.ts` (7 tests: the real file has exactly 24 entries, 5/5/5/5/4, 21 solo and 3 duo, all needs-source and inactive; only whitelisted fields are served; malformed entries; preview-path containment; the middleware; source guards) and `frontend/test/e2e_catalogue.mjs` (21 browser checks: needs the API and the frontend running; `APP_URL` selects the frontend address).

## 10 romance and kissing candidates added (2026-12-04, development only)

The dev gallery now shows **34 candidates**: Session 3's 24 plus **10 romance and kissing candidates** under a new seventh filter, **Romance** (category `romance_kissing`). The 10 live in `frontend/dev_catalogue/romance_kissing.json`, in the **same entry format as Session 3's `catalogue.json`**, and carry a **Proposed** badge because they are not in Session 3's catalogue yet. Session 3's file, schema, tests and worktree were not touched; the dev plugin merges every `*.json` in `frontend/dev_catalogue/` after the main catalogue (the main catalogue wins on a duplicate id; a broken extra file is counted as skipped and never breaks the main view). `MYTREND_CATALOGUE_EXTRA_DIR` overrides the folder.

| Id | Title | People |
|---|---|---|
| `rk_blow_a_kiss` | Blow a kiss | solo |
| `rk_love_letter_smile` | Love letter smile | solo |
| `rk_rose_gift_reveal` | Rose gift reveal | solo |
| `rk_window_rain_longing` | Window rain longing | solo |
| `rk_duo_forehead_kiss` | Forehead kiss | duo |
| `rk_duo_cheek_kiss` | Cheek kiss surprise | duo |
| `rk_duo_almost_kiss_rain` | Almost-kiss in the rain | duo |
| `rk_duo_hand_kiss_proposal` | Hand-kiss proposal | duo |
| `rk_duo_sunset_hug_kiss` | Sunset hug and kiss | duo |
| `rk_duo_slow_dance_kiss` | Slow-dance kiss | duo |

Like the other 24: **no footage, no rights recorded, not validated, inactive, preview pending, no link into the create flow**; the sourcing briefs are placeholders. By design they are **non-explicit** (closed-mouth, brief, tasteful framing), require **adult performers with signed releases**, exclude nudity, sexualised content, minors, real film footage and unreleased performers, and keep **both faces separately detectable** (no frames where faces overlap), because a face swap cannot handle overlapping faces.

**For Session 3 to merge:** copy the 10 entries into `catalogue/catalogue.json` and add `romance_kissing` to the category enum in `catalogue.schema.json` (Session 3's decision; its note recommends a pattern-only rule so a new category needs no code change). Until then they exist only in the Session 1 dev preview.

**Owner decisions before any of these can ever be activated (nothing is activated or sourced):**
1. **Consent of the person whose face is used.** A romance or kissing face swap puts the user's face into an intimate scene; for the duo templates the second photo is another person. The app's per-person 18+ confirmation exists, but the API cannot verify that the second person agreed. Decide what extra safeguard (if any) is required, and whether duo romance templates should exist at all in v1.
2. **Content limits** written into the product policy: non-explicit only, and how reports of misuse are handled (a report endpoint exists: `POST /v1/jobs/{id}/report`; reviewing reports is an operations task that does not exist yet).
3. **Footage rights:** original or commissioned footage with signed releases from both performers; never real film clips.

## Dev-only Template Admin (upload, validate, rights review)

Route `#/admin` (visible only under `npm run dev` in `frontend/`; restart Vite once after pulling this change). Backend: the Vite dev plugin `frontend/devadmin.ts` (`apply: "serve"`; no API, OpenAPI or worker change).
- **Scope:** all 34 candidates are listed and all have Upload / Validate / Review rights controls (25 solo, 9 duo; duo files are validated for exactly 2 faces).
- **Storage:** `out/dev_admin/` only (git-ignored): `uploads/<candidate id>/<sha256>.mp4`, `state.json` (atomic writes), `reports/`. Uploaded videos are never served back by any route. `catalogue/catalogue.json`, `templates/` and the worker registry are never written.
- **Upload rules:** `.mp4` name + MP4 `ftyp` signature, 200 MB limit enforced while streaming, id must match `^[a-z0-9_]+$` and exist in the merged list, localhost Host/Origin only. A different file for the same candidate resets its validation and rights review.
- **Validation:** runs the existing `scripts/catalogue_probe.py` (Session 3's worktree copy; override with `MYTREND_PROBE_SCRIPT` / `MYTREND_PROBE_PYTHON`) with `--faces 1 --json`; failure reasons are shown. If the face model is unavailable it reports `unavailable`, never a pass.
- **Rights review:** separate record (`needs_review` / `rights_cleared` / `rejected`) with reviewer, date, basis and evidence reference, tied to the file's SHA-256. `rights_cleared` means rights reviewed only: it does not validate, approve or activate anything.
- Session 3 merges any results into the catalogue deliberately; nothing here does.
