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

## Tests

- `python -m unittest worker.tests.test_contact` (host Python): registry parsing, file sync/verify, the render and merge with a fake FaceFusion and real ffmpeg.
- `scripts/test_contact_pack.py` (tracking, contact timeline, matte geometry, keyframes) needs cv2, so run it inside the image:
  `docker run --rm -v "<repo>/scripts:/repo:ro" --entrypoint /opt/ffenv/bin/python mytrend-worker:<tag> /repo/test_contact_pack.py`

## Known limits

- The pack follows what FaceFusion's detector and landmarker find. A face that is hidden for more than `--max-coast` frames (default 30) is marked lost.
- The matte is a geometric zone (lips hull, face-outline overlap, face boxes), not a pixel-exact segmentation.
- Hands need keyframes; they are not found automatically.
- CPU tests used no enhancer and one photo pair.
