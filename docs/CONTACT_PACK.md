# Contact protection for a kiss / hug part (offline generator + worker merge)

Status 2026-12-14: built and tested on the local PC only. Not pushed, not in any worker image. The production admin API can save a pack per part and Publish writes it (`POST /v1/admin/templates/<id>/contact`, see `docs/PRODUCTION_ADMIN.md`, guarded by `ADMIN_WORKER_CONTACT=1`); the admin page has no form for it yet.

## What it is for

In a close-up where two faces touch (a kiss), one swap pass per person leaves haze at the lips and a dark band on the upper lip, because each pass sees the other face as part of its own.
A **contact pack** fixes this for one part of a template:

- **Two matte videos**, one per person (`matte_a.mp4`, `matte_b.mp4`). White = "the swapped pixel may be used here", black = "keep the original pixel".
- The mattes keep the **original lips and the overlapping nose/mouth border** while the faces are in contact, keep each person's swap **independent**, and draw the face that is nearer the camera over the other.
- Optional **keyframe shapes** keep a hand (or anything else) over a face as the original picture.
- The worker renders **two independent passes** on the original part clip (photo 1 on one person, photo 2 on the other) and merges them with the mattes (`worker/contact.py`, ffmpeg `maskedmerge`).
- The pack is made once, offline, and reused by every customer render of the same published template. Mattes are stored next to the template files (flat `.mp4` files, SHA-256 in the registry, synced and verified like the template video).

## Registry shape (inside a part of `segments`; two-person templates only)

```json
"contact": {"photo1": "A", "matte_a": {"file": "duo_c1_a.mp4", "sha256": "<64 hex>"}, "matte_b": {"file": "duo_c1_b.mp4", "sha256": "<64 hex>"}}
```

`photo1` says which tracked person gets photo 1 (`A` = the LEFT face at the anchor frame, `B` = the right one; `--swap-ab` reverses). The matte videos hold **only the frames of that part**.
A worker built before this feature refuses unknown keys inside `segments` and would then refuse the whole registry, so Publish must not write `contact` until the new image is on the endpoint.

## Making a pack (run inside the worker image, FaceFusion interpreter, cwd = the FaceFusion folder)

```
# 1. follow both people through the whole clip (identity kept through hidden faces)
/opt/ffenv/bin/python /repo/contact_pack.py analyze <template.mp4> --out <dir> --anchor 4 [--swap-ab] [--start N --end N] [--debug]

# 2. the mattes for the kiss part [start, end)
/opt/ffenv/bin/python /repo/contact_pack.py mattes <template.mp4> --tracks <dir>/tracks.json --out <packdir> --start 186 --end 243 --photo1 A \
    [--keyframes keep.json] [--no-lips] [--no-boundary] [--contact-gap 0.6] [--lip-margin 0.6] [--boundary-margin 0.04] [--face-scale 1.3] [--feather 0.012] [--debug-frames 190,206]
```

Outputs in `<packdir>`: `matte_a.mp4`, `matte_b.mp4`, `pack.json` (options, range, keyframes), `tracks_part.json` (the tracking data of this part, saved so a correction does not re-detect).

### Keyframe corrections (`--keyframes keep.json`)

```json
{"keep": [{"label": "hand", "applies_to": "A", "keys": {"200": [[x, y], ...], "215": [[x, y], ...], "230": []}, "span": [200, 231]}]}
```

- A key is a polygon (3+ points, same number of points in every key of one item) drawn on that frame, in the video's pixel coordinates. `[]` ends the item (the hand left). `applies_to` is `A`, `B` or `both`.
- Between two keys the shape is followed forward from the first and backward from the second and the two are blended. Before the first / after the last key it is followed one-sided. Points are found **inside** the shape, followed with optical flow and fitted with one rotation + scale + shift. A smooth hand with few features may need more keys.
- Automatic foreground detection (`--foreground`, the occlusion model) is **off** by default: on a profile face it marks the whole face as covered.

## Mouth zone (optional, per person)

Fixes a dark band on one person's upper lip while two faces touch (HUG: the man, person B). Off unless asked.

```
python scripts/contact_pack.py mattes ... --mouth-zone B [--mouth-strength 0.75] [--mouth-reach 0.55]
    [--mouth-up 0.08] [--mouth-down 0.08] [--mouth-gap-on 0.6] [--mouth-gap-full 0.3] [--mouth-feather 0.07]
```

- `--mouth-zone` is `A`, `B` or `both`. Inside an ellipse around that person's mouth the matte is lowered by `--mouth-strength` (0..1), so that much of the ORIGINAL pixels shows through instead of the new moustache.
- It follows the contact gap (distance between the two mouth centres in face widths): no effect at `--mouth-gap-on` (0.6) or wider, full effect at `--mouth-gap-full` (0.3) or closer, smooth in between.
- All sizes (`reach`, `up`, `down`, `feather`) are in face widths of that person, and the zone stays inside that person's own face outline, so it never reaches the other person.
- The options are written into `pack.json`. **To undo it, regenerate the pack without `--mouth-zone`.** No worker change and no image rebuild is needed: the worker merge only uses the matte it is given.
- Limits (CPU test, HUG kiss part, one photo pair): the dark band is reduced, not gone, at the maximum-overlap frames; the kept original stubble can look lighter than a dark beard; the person's identity similarity is slightly lower inside the zone. See `out/facefusion_quality_v2/REPORT.md`.

### Aligned (rotation-aware) mouth zone for a turned head (optional)

In a profile kiss the plain band above sits on the mouth line and also covers the dense swapped beard on the cheek and chin, so it lightens that beard (a pale patch) while the moustache arc behind the nose is only half covered. `--mouth-geometry aligned` replaces the plain ellipse by one in FACE-ALIGNED coordinates. Off unless asked: the default (`image`) is byte-identical to the plain band.

```
python scripts/contact_pack.py mattes ... --mouth-zone B --mouth-strength 0.75 --mouth-geometry aligned
    [--mouth-u0 -0.19] [--mouth-v0 0.10] [--mouth-a-front 0.26] [--mouth-a-back 0.26] [--mouth-b 0.21]
    [--mouth-turn-on 0.15] [--mouth-turn-full 0.30]
```

- **Status: optional, per template, off by default.** Nothing changes unless a pack is generated with `--mouth-geometry aligned`; the default is the plain band (`--mouth-geometry image`). The pack belongs to ONE published template and is reused for every customer render of it, so the choice and the strength are made by the owner per template and cannot adapt to each customer's photo.
- **Recommended strength: 0.75** (`--mouth-strength 0.75`). **0.90 is not recommended as a general setting:** on a clean-shaven second reference it lowered the man's identity similarity (ArcFace cosine 0.206 against 0.239 with the plain band at 0.75; the man judged the right person in 79% of the sampled frames against 95%). Aligned 0.75 kept the identity of that reference equal to the plain band (0.237) and showed less of the original actor's face. A higher strength removes more of the moustache arc on a heavily bearded man (the 0.90 test used hardik), but it should be chosen only after testing a second reference photo. See `out/facefusion_quality_v3/generalisation_test/REPORT.md`.
- The axes come from the landmarks that stay usable in profile: up = chin to nose bridge, forward = the perpendicular towards the nose tip, unit = face height (nose bridge to chin). The zone turns with the head and flips with it (facing left or right), so a tilted head gets a tilted zone.
- The ellipse is centred `--mouth-u0` (negative = behind the mouth, towards the cheek) and `--mouth-v0` (up the face) from the mouth centre, with half-reach `--mouth-a-front` / `--mouth-a-back` along the face and `--mouth-b` up and down. The defaults cover the moustache arc and stop at about the lower lip, so the chin beard is kept. All values are in face heights.
- A frontal face keeps the plain band: the weight of the aligned band rises smoothly from 0 at a head turn of `--mouth-turn-on` (nose tip in front of the jaw line, in face heights) to 1 at `--mouth-turn-full`, so nothing jumps while a head turns.
- Contact gap, strength, per-person choice and the "stays inside the person's own face" rule work as for the plain band. The values are written into `pack.json`. **To undo it, regenerate the pack without `--mouth-geometry aligned`.** Like the plain band it needs no worker change and no image rebuild.
- Limits (CPU tests, HUG kiss part, two male references): the default shape was derived from the swapped beard pattern of ONE person (hardik) in this clip. On a clean-shaven second reference it still removed the moustache streak and kept the cheek and chin, but it left a small pale patch (about +3 luminance levels of 255) in the moustache area, flicker was about 0.15 higher than the plain band, and every mouth zone moves the result a little towards the original actor's face. The head turn comes from landmarks, which are least reliable exactly when faces overlap. See `out/facefusion_quality_v3/REPORT.md` and `out/facefusion_quality_v3/generalisation_test/REPORT.md`.

## Tests

- `python -m unittest worker.tests.test_contact` (host Python): registry parsing, file sync/verify, the render and merge with a fake FaceFusion and real ffmpeg.
- `scripts/test_contact_pack.py` (tracking, contact timeline, matte geometry, keyframes, mouth zone, aligned mouth zone) needs cv2, so run it inside the image:
  `docker run --rm -v "<repo>/scripts:/repo:ro" --entrypoint /opt/ffenv/bin/python mytrend-worker:<tag> /repo/test_contact_pack.py`

## Known limits

- The pack follows what FaceFusion's detector and landmarker find. A face that is hidden for more than `--max-coast` frames (default 30) is marked lost.
- The matte is a geometric zone (lips hull, face-outline overlap, face boxes), not a pixel-exact segmentation.
- Hands need keyframes; they are not found automatically.
- CPU tests used no enhancer and one photo pair.
