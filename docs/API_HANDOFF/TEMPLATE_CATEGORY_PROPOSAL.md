# PROPOSAL (not implemented): an additive `category` field for templates (2026-12-04)

**Status: proposal only.** Session 1 owns the API contract; Session 3 owns the template catalogue implementation. Nothing in `web/lib/catalog.ts`, the catalog files, the registries or the spec has been changed for this.
Session 3: accept, change or reject it; if accepted, the split of work is in section 4.

## 1. Why
The project supports viral, trending and movie-scene templates, not only dance templates. Today a template has `id`, `title`, `description`, `faces`, size, duration, `preview_url`, `slot_labels` (two-person only)
and a `sort` order that the app cannot see. With about 10 templates the app needs a way to group or filter them (tabs or chips) without hard-coding template ids.
Checked: no category concept exists today in the catalog loader, the spec or the frontend (the word "category" in the API means the error category `photo` or `service`, an unrelated thing).

## 2. Proposed contract (additive, backwards compatible)

| Item | Proposal |
|---|---|
| Where the value lives | the **catalog file** (display data), not the worker registry: `"dance_01": { "title": "...", "category": "dance", ... }` |
| Response field | `GET /v1/templates` and `GET /v1/templates/{id}` add `category: string \| null`. `null` when the catalog entry has none. It is **optional for existing clients**: a client that ignores it keeps working |
| Allowed values | lowercase `^[a-z0-9_]{1,24}$` (same style as template ids). The **owner approves the list**; a suggested starting list that follows the project priorities: `dance`, `trending`, `movie_scene`, `other` |
| Display names | the app maps the machine value to a label (and translations) itself. The API sends the machine value only |
| Order | unchanged: `sort` (not exposed) stays the display order inside any group |
| Filtering | **not proposed for v1**: the list is about 10 items, so the app filters on the client. A `?category=` query parameter can be added later without breaking anything |
| Validation | the catalog loader would refuse a malformed value (same fail-closed style as `slot_labels`); a missing value is allowed |
| Strict production review | unchanged. A category never makes a restricted template eligible |

Example response entry:
```json
{ "id": "dance_01", "title": "Dance 1", "faces": 1, "duration_s": 6.0, "width": 720, "height": 1280,
  "preview_url": null, "category": "dance" }
```

## 3. Compatibility and risk
* Adding an optional property is not a breaking change for the JSON contract; the contract tests validate responses against the spec, so the spec and the loader must change together in one step.
* The shipped client types (`docs/API_HANDOFF/examples/mytrend_client.ts`, `frontend/src/api/mytrend_client.ts`) would gain an optional `category?: string | null`; the generated `.mjs` copy is rebuilt with `npm run build:examples`.
* The mock server and the sample catalog (`web/data/dev/catalog.json`) would carry a category for each mock template so that frontend developers can build the UI against them.
* Open question for the owner, not for engineering: the final category list and whether a template may belong to more than one category (this proposal says exactly one, to keep it simple; a later `tags` array would be a separate addition).

## 4. Suggested split of work (only after Session 3 and the owner agree)
| Step | Owner |
|---|---|
| Decide the category list and whether one or many per template | project owner |
| Add `category` to the catalog file entries and to the loader (`web/lib/catalog.ts` `PublicTemplate`, `CatalogEntry`, validation) | **Session 3** (catalogue implementation) |
| Add `category` to the spec (`Template` schema, both copies), the shipped client types, the mock server and the contract tests | **Session 1** (API contract), in the same change as the loader step so no test fails in between |
| Frontend grouping UI | frontend developer |

No step above has been started.
