# Production template admin (owner-only)

The Vite "Template Admin" only runs on a developer PC. The production API has its own small admin so the owner can stage new templates on the server.

**What it does:** upload a source MP4 (title, one or two people, category; real MP4, readable by ffprobe, at most 15 s), then press **Publish**: the server adds the visible AI label, adds the template to the registry and catalog, and uploads to your Space so the worker and the app can use it. Also list, view, delete.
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

## Preview before Publish

- `GET /v1/admin/templates/<id>/video` (owner token) returns the staged SOURCE video (`video/mp4`, never cached). It is the video as uploaded, before the AI label is added.
- On the admin page, **Preview** in the staged list (and **Play** in the Published list, for templates still staged) downloads it with your token and plays it in the page. A `<video>` tag cannot send the Authorization header, so the page fetches it as a blob.
- The public `preview_url` of a published template needs `TEMPLATE_PREVIEW_BASE_URL` (an https address where the labelled files are readable). Without it the Published list says "no public preview".

## Previews in the gallery (no CDN needed)
The gallery and any app show a template's preview from its `preview_url`. After **Publish** the API can serve the labelled video itself: `GET /v1/templates/<id>/preview` (public, `video/mp4`, byte ranges) and the template's `preview_url` is filled in automatically.
- On the server set `TEMPLATE_FILES_ROOT=<ADMIN_TEMPLATES_DIR>/published/templates` (the folder the published videos are written to) and `TEMPLATE_REGISTRY_PATH` / `CATALOG_PATH` to the files in `<ADMIN_TEMPLATES_DIR>/published/`. Set `PUBLIC_BASE_URL` (for example `http://139.59.41.68`) to get full addresses; without it the API sends the path `/v1/templates/<id>/preview` and the gallery resolves it against its API address.
- `TEMPLATE_SELF_PREVIEW=0` turns the automatic address off. An `https` `preview_url` written in the catalog (for example a CDN) always wins.
- Only listed, active templates are served; everything else is `404`. The route is public because a `<video>` tag cannot send a key, so anyone who knows a template id can fetch that template's video: the same video the gallery shows.
- **Private tab:** templates published with category `romance_kissing` (ids starting `rk_`) show in the gallery's Private section, behind its 18+ confirmation, in production builds too. Every video still needs each person's 18+ and permission statements on the create screen.

## Face selection for two-person templates (added 2026-12-11)

A two-person template renders in two passes, and the worker must pick each person's face in every frame. The default follows the face by how it looks, which breaks when a face turns sideways (hugs, kisses, slow dances): the swap goes missing for some frames and the original face flashes back (measured in `docs/DUO_TEMPLATES.md` section 7). In the staged list, every two-person template has a **Face selection** choice and a **Save** button:

| Choice | What it writes into the registry | Needs |
|---|---|---|
| Default (follow the face) | nothing (the worker's own rule) | any worker |
| Tuned reference frame (frame, distance) | two reference `face_slots` with that frame and distance (distance a multiple of 0.05) | any worker |
| Left / right position | `face_slots` with `"mode": "position"`: photo 1 on the leftmost face, photo 2 on the rightmost, no face matching | worker built on or after 2026-12-10 |
| Position + tight reference for photo 2 (frame, distance; distance defaults to 0.25) (added 2026-12-17) | `face_slots`: photo 1 `{"mode":"position","order":"left-right"}`, photo 2 a reference slot `{"order":"left-right","position":1,"reference_frame":F,"distance":D}` (with Swap photos in a part: `right-left` and position 0) | worker built on or after 2026-12-10 (same flag as Left / right position) |

- Saving only stores the choice (`POST /v1/admin/templates/<id>/face-selection`, owner token). It reaches users at the next **Publish** (use "Publish again" for a template that is already live).
- **Position + tight reference for photo 2** (for a kissing clip where the left person keeps her side). Plain position takes "the rightmost face" for photo 2 in the worker's second pass; when his face is not found in a frame there (the first pass has already swapped her face, and a turned profile under her mouth scores low), the only face left is hers and photo 2 lands on her. With a tight reference photo 2 goes only on a face that still looks like the person at the reference frame, so on such a frame he simply stays the original face. Pick a reference frame where his face is clear; distance 0.25 is a good start (his own face is usually within 0.16 of his reference, the other person's swapped face about 0.5 away; do not go above 0.30). CPU replay of the SUNSETHUG clip (`out/session2_quality/sunsethug_detector_035/staged_clip_243/render_check/REPORT.md` section 8): photo 2 on the left person 0 frames in every scenario, against 1, 7 and 9 frames with plain position. **Not verified on a GPU render yet**; the second-pass detection of his face is an assumption in that replay. It assumes the normal two-pass render (pass 2 runs on the pass-1 video), so **Publish refuses it for a part that has contact protection** (contact parts render each person on the original clip).
- **Position selection (and Position + tight reference) is refused at Publish unless `ADMIN_WORKER_FACE_SLOT_MODE=1` is set on this server.** An older worker does not know the `mode` key and refuses the WHOLE registry, so every template would stop rendering (checked against the 2026-12-08 worker code: `REFUSED ... face_slots must be a list of two objects with only: order, position, reference_frame, distance`). Set the variable only after the endpoint runs the new image.
- Which choice fits a clip: run `scripts/duo_face_tune.py NAME=<video>` on the source video (CPU, read-only); it prints the recommendation and the frame and distance to use.
- Not verified on a GPU render yet: the numbers come from the CPU measurement.

## Render settings per template (mask, blur, padding, detector, enhancer; added 2026-12-11)

Every staged template has a **Render settings** section (fold-out under its name) and a **Save** button. Saving stores the choice (`POST /v1/admin/templates/<id>/render-settings`, owner token); it reaches users at the next **Publish** ("Publish again" for a live template). Everything is optional: with nothing set, the registry entry and the worker's command are exactly what they were before.

| Setting | Registry key | FaceFusion flag | Use |
|---|---|---|---|
| Mask: Box / Occlusion / Region / Occlusion: many | `mask` (`box` default, `occlusion`, `region`, `occlusion_many`) | `--face-mask-types box` / `box occlusion` + `xseg_1` / `box region` + `bisenet_resnet_34` / `box occlusion` + `--face-occluder-model many` | Occlusion keeps hands, hair and objects in front of the face. Region (added 2026-12-14) keeps the lips and mouth out of the swap, for kissing scenes (see Parts below); it needs a worker built on or after 2026-12-14 and `ADMIN_WORKER_SEGMENTS=1`. Box and occlusion work on the current worker image (it has `xseg_1`). **Occlusion: many** (added 2026-12-16, optional, never the default) is only for hands with motion blur across a face, see "Occlusion: many" below; it needs a worker image that has `xseg_2` and `xseg_3` and `ADMIN_WORKER_MANY_MASK=1`. |
| Mask blur (0 to 1, step 0.05) | `mask_blur` | `--face-mask-blur` | Softer or harder edge of the swapped face (FaceFusion's default is 0.3). |
| Mask padding % (top, right, bottom, left) | `mask_padding` | `--face-mask-padding` | Shrinks or grows the mask edge per side. |
| Face detector score (0.1 to 0.9, step 0.05) | `detector_score` | `--face-detector-score` | Lower finds more turned faces, and more false ones (default 0.5). |
| Face enhancer (GFPGAN 1.4, strength 1 to 100) | `enhancer` | `--processors face_swapper face_enhancer` | Sharper faces after the swap. A two-person template runs it in both passes. |

- **Which worker image understands what.** The mask choice and the solo enhancer work on any recent worker. Blur, padding and detector score need a worker built after commit 9316188 (an older worker ignores those three keys silently, so the render is unchanged). The duo enhancer needs a worker built on or after 2026-12-11; an older one refuses the WHOLE registry, so Publish refuses it unless `ADMIN_WORKER_FACE_SLOT_MODE=1` is set (same flag as the position face selection).
- **Not verified on a GPU.** The values are valid FaceFusion 3.9.2 choices (steps of 0.05, padding 0 to 100) and the commands are pinned by tests, but no render has used them. Compare on one template, one setting at a time, with the same two photos: (1) default, (2) occlusion mask, (3) occlusion + a different blur or padding, (4) the face enhancer on, (5) detector score lowered. Look at the profile frames for the see-through patch near the cheek and nose, flicker, and smoothed-out skin.
- **Limits of settings.** The only swapper model in the worker image is `hyperswap_1a_256`, trained mostly on front-facing faces; an extreme profile will stay weak whatever the mask. Other swapper models are not in the image (the worker never downloads models).

## Parts per template (one setting per stretch of frames; added 2026-12-14)

One setting cannot suit a whole clip when the people turn, change sides or kiss. A template can be split into **2 to 6 parts**; each part has its own face selection (two-person templates), mask and enhancer. The worker renders the parts one after the other and joins them into ONE video with the template's audio, so the output has the template's exact frame count and the label check and output check run on the joined video as before.

- In the admin, each template has a **Parts** fold-out. "Split into parts" makes two parts; set each part's **start frame** (part 1 always starts at 0). A part ends where the next one starts; the last part runs to the video's last frame. Each part needs at least 6 frames. Save, then Publish (again). Endpoint: `POST /v1/admin/templates/<id>/segments` with `{ "parts": [...] }` (owner token); `{ "parts": [] }` removes them. The staged list shows `frames` and `fps` so the start frames can be chosen.
- Only the start frames are stored. At Publish the last part's end is set to the frame count of the labelled copy, and Publish refuses (400, nothing written) if any part would be shorter than 6 frames.
- The registry gets `segments: [{start, end, mask, face_slots (two-person only), enhancer}]`, every field explicit. Blur, padding and detector score are not per part: they come from the template's own Render settings.
- **Region mask** = box plus FaceFusion's face-region mask without the lips and mouth. It is the part setting that fixed the lip haze in the HUG kiss on CPU (2026-12-14): the second person keeps the original lips, so the two faces do not blend there. The price is a small identity loss at the mouth.
- **Occlusion: many (`occlusion_many`, optional per template or per part, added 2026-12-16, local tests only).** FaceFusion's occluder `many` runs `xseg_1`, `xseg_2` and `xseg_3` and counts a pixel as face only if all three agree. Choose it for a part where a hand with MOTION BLUR crosses the face; leave every other part on Box, Occlusion or Region.
  - What the CPU tests measured (two clips, one person each, real swapper, pasted result; the hand/face split was annotated by eye, so read the numbers as about +/-0.05): on a motion-blurred hand the swapped-face ghost on the hand fell from 0.54 to 0.15 (-72 %), but where only a strip of beard shows the swap shrank (kept share 0.56 to 0.36) and identity similarity was about 0.01 lower. On a SHARP hand the plain Occlusion mask already copes (leak 0.21 to 0.17, -19 %) and `many` can open a small false hole at the nose bridge. Hand-free frames changed by 0.16 to 0.34 grey levels on average. Report: `out/facefusion_quality_v7/REPORT.md`.
  - Cost: the occluder step was 3.6 times slower on CPU (0.46 s to 1.65 s per crop, shared machine); the A40 time is UNKNOWN. The worker image grows by about 134 MiB.
  - **Worker rule:** an older worker refuses the WHOLE registry over `mask: "occlusion_many"`, and a new worker whose image lacks `xseg_2` / `xseg_3` stops claiming jobs (the model check fails closed). So Publish refuses a template or part with this mask unless `ADMIN_WORKER_MANY_MASK=1` is set on this server, and a part also needs `ADMIN_WORKER_SEGMENTS=1`. Set it only after the endpoint runs an image that carries both models. The image build must add `xseg_2` (release `models-3.1.0`, CRC32 `1cae7137`, SHA-256 `cd9a0879eaf43841d765472cf1f8c330dbf9dcb03da0eace93e95f3bcc399042`) and `xseg_3` (release `models-3.2.0`, CRC32 `e99b694c`, SHA-256 `48ccd7e8541e159a5a754ec9e62df2f12065f7df8f9af842c1750342c6533559`) to its verified manifests; nothing in the current image or manifests was changed.
- **Worker rule:** parts and the region mask need a worker built on or after 2026-12-14. An older worker ignores `segments` (it renders the whole clip with the entry's own settings) and refuses the WHOLE registry over `mask: "region"`. So Publish refuses both unless `ADMIN_WORKER_SEGMENTS=1` is set on this server (set it only after the endpoint runs the new image and has finished rolling out). Position selection and an enhancer inside a duo part also need `ADMIN_WORKER_FACE_SLOT_MODE=1`.
- **Swap photos (two-person parts with position, position + tight reference or tuned reference).** Photo 1 normally goes on the first person (the leftmost face, or reference position 0) and photo 2 on the second. When the people stand on the opposite sides in another part, tick **Swap photos** in that part so the SAME photo stays on the SAME person in every part. It is written into the part's `face_slots` (position mode: order `right-left` first; reference mode: positions 1 then 0).
- **HUG example (measured on CPU, one photo pair, man's photo = photo 1 in both parts):** at frame 4 the woman stands on the left and the man on the right, and from about frame 130 it is the other way round. Part 1 = start 0, Tuned reference (frame 4, distance 0.40) with **Swap photos ticked**, Occlusion, enhancer 50. Part 2 = start 140, Left / right position (no swap), Region (no lips), enhancer 50. If the woman's photo is photo 1, leave Part 1 unswapped and tick Swap in Part 2. Not yet run on a GPU.
- Check a registry with `python scripts/check_registry.py <registry.json>` (the worker's own parser): it names a gap or overlap between parts, a bad mask or a part shorter than 6 frames.

## Contact protection for a kiss part (matte videos; added 2026-12-14, local only so far)

For a part where two faces touch, one swap pass per person leaves haze at the lips and a dark band on the upper lip. A **contact pack** holds two matte videos for ONE part (white = "the swapped pixel may be used", black = "keep the original pixel"), made offline with `scripts/contact_pack.py` (steps, keyframes for a hand, options: `docs/CONTACT_PACK.md`). The worker renders each person on the original part clip and merges the two renders with the mattes, so the original lips and the overlapping nose/mouth border stay and each person's swap is independent.

- **Save a pack:** `POST /v1/admin/templates/<id>/contact`, owner token, multipart: `part` (1-based, the part must already be saved), `photo1` (`A` = the person on the LEFT at the anchor frame of the analysis, `B` = the other), `matte_a`, `matte_b` (MP4 files, at most 100 MB each). Remove it with JSON `{"part": 2, "remove": true}`. The staged list shows `contact: [{part, photo1, frames}]` (never the files).
- **Checked when saved:** two-person template only, the part exists, both mattes have the template's size and frame rate, at least 6 frames, the same length, and are different files. **Checked at Publish:** each matte has exactly one frame per frame of its part (the labelled copy decides the final count) and the labelled template's size. Changing the parts after an upload makes Publish refuse with the two numbers; upload the pack again. Removing the parts, or fewer parts, drops the packs of the parts that are gone.
- **Publish** stores the matte files next to the template video (`<id>-c<part>a-<sha12>.mp4`, uploaded BEFORE the registry) and writes `contact: {photo1, matte_a: {file, sha256}, matte_b: {...}}` into that part of the entry.
- **Worker rule:** only a worker image that carries the feature (`worker/contact.py`) understands `contact`; an older one refuses the WHOLE registry over the unknown key. So Publish refuses a template with a pack unless `ADMIN_WORKER_CONTACT=1` is set on this server, and you set it only after the new image is live on the endpoint (same order as `ADMIN_WORKER_SEGMENTS`). The parts rules above still apply (`ADMIN_WORKER_SEGMENTS=1`, and `ADMIN_WORKER_FACE_SLOT_MODE=1` for position selection).
- **Cost:** a part with a pack renders both people from the original clip (two independent passes) and then merges; the same number of FaceFusion passes as before, plus one ffmpeg merge.
- **Not built yet:** the admin page has no form for it (use the API), and nothing here has run on a GPU.

## Device limit (first 4 devices)
The owner token works only on the **first 4 devices** that use it (`ADMIN_MAX_DEVICES`, default 4, `0` = off). A device is a browser: the admin page makes a random id once, keeps it in that browser's localStorage and sends it as `X-Mytrend-Device` (plus a short `X-Mytrend-Device-Name`). The server stores only the SHA-256 of each id in `ADMIN_TEMPLATES_DIR/admin_devices.json`.
- The first 4 devices to log in with the right token are registered. A 5th gets `403` ("already used on 4 devices"). A wrong token never registers anything.
- A request with no valid device id gets 403 too, so a bare `curl` needs `-H "X-Mytrend-Device: <16 to 64 letters/digits/-/_>"` (any fixed id you choose counts as one device).
- The admin page shows a **Devices** section: who is registered, and **Remove** to free a slot (from another device; a device cannot remove itself). API: `GET /v1/admin/devices`, `DELETE /v1/admin/devices/<id>`.
- **Locked out** (all 4 slots on lost devices): delete `admin_devices.json` on the server, or set `ADMIN_MAX_DEVICES` higher and restart.
- **Honest limit:** the id is chosen by the client. This stops casual sharing and gives you a list of where the token is used; it does not replace keeping the token secret. Clearing a browser's storage makes it a new device (it uses another slot). One server instance is assumed (the file is not locked across instances).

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

## Partner templates (partners bring their own video)
OPTIONAL and OFF by default: set `PARTNER_TEMPLATES_ENABLED=1` to let a partner key register its own template with `POST /v1/partner/templates` (see the appendix of `docs/API_HANDOFF/PUBLIC_API_GUIDE.md`). The standard plan is that partners use your templates. It needs this admin to be set up (`ADMIN_TEMPLATES_DIR` + `ADMIN_TOKEN_SHA256`, ffprobe, and for publishing ffmpeg and the `S3_*` settings and the published catalog paths from "One-time setup for Publish"); otherwise those routes answer 404.
- **Approval (default: manual).** A new partner template is `pending` and is NOT usable. In the admin page (or the API) it shows with its partner key id; **Publish** approves it (bakes the AI label, registers it, and only that partner key can use it). `POST /v1/admin/templates/<id>/reject` with JSON `{"reason": "..."}` refuses it; the partner sees the reason. Set `PARTNER_TEMPLATE_APPROVAL=auto` to publish every upload at once (if publishing fails the template simply stays pending).
- **Scope.** The id is `pt_<partner key id>_<slug>` and the catalog entry carries `partner`. The API shows and accepts it only for that key; other partners and normal users get the same 404 as for an unknown id. The catalog refuses to load an entry whose owner does not match its id.
- **Rights.** The partner must send `rights_confirmed=true`; the declaration time is stored in `state.json` (`rights.status = partner_declared`). It is a declaration, not a check: look at what you approve (the face-detector check does not run here).
- **Limits.** `PARTNER_MAX_TEMPLATES` (default 20 per key, 1 to 500), `PARTNER_TEMPLATE_MAX_MB` (default 100, 1 to 200). The per-key request rate limit applies.
- **Delete.** A partner deleting a live template hides it from the catalog at once (`listed: false` in `published/catalog.json`) and removes the staged source. The labelled copy in the bucket and the registry entry stay until you clean them up (same rule as your own delete). Revoking a partner key makes its templates unusable (the key cannot authenticate) but does not delete them.

## What partners see of your templates (category, description, template URL)
`GET /v1/templates` returns, per template: title, description, faces and type (solo or duo), category, slot labels, size, duration and `preview_url`, plus category counts. Where it comes from:
- **Category, title, description, one or two people:** the "Add a template" form on this page (the category dropdown). Publish writes the category into the catalog. A template added before this change has none (`null`) until it is published again with a category.
- **Template URL (`preview_url`):** set `TEMPLATE_PREVIEW_BASE_URL` to the public https address where the labelled template files can be read (for example the public path of the `templates/` folder of the bucket, or a CDN in front of it). Publish then writes `<base>/<file>` as the template's `preview_url`. Without it, `preview_url` stays `null` (or the value already in the catalog). **Making that folder public makes the labelled template videos public:** decide that for each template you publish.

## Remove a template from the live list
Delete in the staged list only hides the staged row (a published copy stays live). To take a template away from users, use **Remove from live** in the "Published (live) templates" table (owner token), or `DELETE /v1/admin/catalog/<id>`.
- It removes the id from the live registry (the bucket's copy first, then `<ADMIN_TEMPLATES_DIR>/published/registry.json`), from the catalog, and clears its "published" mark. The API picks the change up without a restart.
- It deletes NO video file (a render that is running keeps working) and changes no other template. The staged copy, if you still have one, stays; Publish puts the template back.
- It refuses to remove the last live template (a worker with an empty registry refuses to start). Answers 404 for an id that is not live.

## Who is who on a two-person template

Each staged two-person row has a "Left is ... and right is ..." line with a choice of **Person**, **Woman** or **Man** for each side. You look at the template and decide; nothing is guessed from faces. Save stores the labels `Woman on the left` / `Man on the right` (or `Person ...`) as the template's slot labels. Users see them as the titles of the two photo slots.

- `POST /v1/admin/templates/<id>/slot-labels` with `{"slot_labels":["Woman on the left","Man on the right"]}` (owner token). Two labels, 1 to 40 characters, they must differ. Two-person templates only.
- If the template is already live, its catalog entry is updated at once, so no new Publish is needed. The worker never reads these labels, so rendering is unchanged.
- Photo order does not change: the first label is the first photo (`photo`), the second label is `photo_2`. With a tuned-reference or position selection, "left" and "right" mean the sides at the reference frame, so label the people as they stand there.
