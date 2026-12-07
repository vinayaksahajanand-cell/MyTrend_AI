# Local MVP validation, mock mode (2026-12-02)

Scope: the running local app (frontend :5173, API :8787 with `API_STORE=memory`, `/v1/docs`). **Everything here is MOCK: every video is the same 3 s colour-bar sample clip; no FaceFusion, no GPU.** Nothing external was contacted (the Swagger page loads its UI from jsDelivr in the browser).

## What was tested
| Area | How | Result |
|---|---|---|
| Whole browser journey (register, login, gallery, filters, solo and two-person create, progress, video, download, failures, history, user isolation, rejected token) | `frontend/test/e2e.mjs`, real headless Edge | 34 of 34 (31 before this session plus 3 new regression checks) |
| API black-box matrix (42 cases: auth, CORS, every validation error, idempotent reuse, per-user cap, progress, signed media link, range requests, foreign-user access, history paging, three failing templates) | direct HTTP against :8787 | every case behaves as documented in `docs/API_HANDOFF/openapi.yaml` (validation errors are 422 with the documented codes, creation is 202, reuse is 200 `created:false`, cap is 429) |
| API vs screen | failure messages, states, progress, 3 s clip, link expiry text | the screen shows the API's own message text; polling and history match the API |
| Visual review of 14 screens, desktop and 390 px phone width | screenshots | see problems below |

## Problems found and FIXED (frontend only, no API change)
1. **Two-person consent sentence was garbled** (the label is a flex row; text and bold name became three columns: "I confirm that | person on the left | is 18 or older..."), on desktop and phone. It is the 18+ consent text, so this mattered. Now one text block: "I confirm that the person shown for “Person on the left” is 18 or older, this photo shows them, and they agree to be used in this video."
2. **Client size limit 12 MB vs API limit 10 MB**: an 11 MB photo passed the screen and was refused by the API after uploading. Limit aligned to 10 MB.
3. **A damaged "photo" (right type, cannot be opened) could be submitted** (broken preview, upload allowed). It is now refused at once: "This photo can't be opened. ..."
4. **Square templates were labelled "landscape"** (496x496). Now "square".
5. **Result screen did not say it was a demo** (only the small grey footer did). In mock mode it now says "Demo mode: this is a sample clip, not a video made from your photo."

## Problems found and NOT fixed (decision or later milestone)
| # | Finding | Why left | Suggestion |
|---|---|---|---|
| 1 | The mock video is always the 3 s portrait colour-bar clip, whatever the template (5.4 s, 10 s, a landscape two-person scene) | mock data; a different sample per template needs new sample files | per-template sample clips only if the demo is shown to others |
| 2 | `/v1/docs` loads Swagger UI from `cdn.jsdelivr.net`: blank page without internet; no hint how to get a token for "Authorize" (`npm run --silent token` in `web/`); it lists `POST /v1/jobs/{id}/report`, which is not implemented ("Try it out" answers 404); `/v1/openapi.json` is 404 (only `/v1/openapi.yaml`) | docs page owned by the API handoff | vendor the Swagger assets or note the CDN; add the token hint to the intro text |
| 3 | No template previews (`preview_url` is null everywhere): the gallery shows emoji tiles | needs the real catalog | author previews with the real templates |
| 4 | The progress screen was verified by the browser test (bar advances, states change) but my screenshot of it missed the 13 s window | mock jobs are fast | none |
| 5 | Sign-in is the local development service (`frontend/devauth.ts`); accounts exist only on this computer | by design until Supabase Auth | see `docs/REAL_GENERATION_RUNBOOK.md` |
| 6 | Mock jobs finish in about 13 s, so the per-user cap of 2 active jobs rarely shows in demos; the message exists and works | none needed | none |

One false alarm during the review: my synthetic test PNG is smaller than 200 bytes, so "truncated at 200 bytes" was the whole file (the API correctly reused the existing job); the API does refuse genuinely damaged images (`BAD_IMAGE`, 422).

State: the five frontend fixes and the three new e2e checks are in the working tree and NOT committed (the baseline commit is unchanged).
