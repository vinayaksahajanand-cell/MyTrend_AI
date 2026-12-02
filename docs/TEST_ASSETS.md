# Test assets (internal testing only - never ship)

> **Rules update 2026-11-28:** consent confirmation and licence verification are no longer project requirements, so the "consent unconfirmed", "replace with consenting people" and "re-read the licence" notes below are history. The 18+ requirement still applies: before any selfie is used, the owner must be sure the person shown is an adult (this includes selfie22 and selfie23 and the stock images). Removing the rules does not establish legal permission or commercial licensing.

The files themselves are git-ignored; this file records where they came from.

## clip01 (template stand-in for Phase 1)
- Source: Mixkit, "Young man with headphones dancing on blue background", clip ID 51771
  - Page: https://mixkit.co/free-stock-video/young-man-with-headphones-dancing-on-blue-background-51771/
  - Licence: Mixkit Stock Video Free License (free for commercial/personal use, no standalone redistribution). Re-read the licence before relying on it. Used here for INTERNAL pipeline tests only. It is NOT one of the product's original templates.
  - Downloaded: 2026-11-26. Original kept at `templates/source/mixkit_51771_1080_original.mp4` (1080x1920, 23.976 fps, 13.68 s, no audio).
- Derived files (window 0.0-10.0 s, fps converted 23.976 -> 30 by frame duplication, no audio, H.264 High, CRF 15):
  - `templates/clip01_1080.mp4` - 1080x1920, 300 frames
  - `templates/clip01_720.mp4` - 720x1280, 300 frames
- Known traits (affect the test): one bearded man, beanie + headphones (partly covers forehead/ears), plain cyan background, lighting flickers so he goes dark around 4.6 s (and about 10.3 s, outside the window), hands sometimes near the face, some head-down/side frames, face about 280 px tall at 1080p.
- Use as the EASY baseline. Beard/beanie are harder than average; judge swap quality with that in mind.

## Selfies (checked 2026-11-26)
The 11 files in `selfies/` are iStock (Getty) preview images with an "iStock / Credit" overlay, not photos of people who agreed to a face swap. Internal smoke test only: keep private, never publish outputs, delete when done. Replace with consenting people (including Indian faces) before the Phase 2 quality test.

| File | Verdict | Notes |
|---|---|---|
| selfie2 | USE (good) | single man, frontal, 768x1024 |
| selfie6 | USE (good) | single woman, frontal, 2048x1366 |
| selfie17 | USE (good) | single woman, frontal, outdoors, face smaller in frame |
| selfie1 | USE | single man, beanie + stubble, 770x1024 |
| selfie4 | USE (hard) | head tilted, wide-angle, laughing |
| selfie5 | USE (hard) | white beanie, hand/peace sign near face |
| selfie8 | USE (hard) | young woman, short hair, dark skin, extreme high-angle, strong perspective (checked 2026-11-27: counts as a female selfie for Session 5) |
| selfie22 | USE (good) | single bearded man, frontal, natural light, personal-style photo; low-res 459x612 (face still ~200 px wide) |
| selfie23 | USE (hard) | single woman, bindi + jhumka earrings + saree, slightly tilted; low-res 399x501; tiny second person (profile, background, upper right) - crop out if the wrong face is picked. Cross-gender vs the male dancer in clip01 |
| selfie21 | USE (hard) | single man in suit, three-quarter view looking at phone held beside face; 600x900; converted from .webp (original in `selfies/_orig/`); looks like a stock image |
| selfie28 | USE (best) | young bearded man, round regular glasses, big smile, frontal, sharp, even daylight, 600x900, face about 300 px tall; converted from .webp. Fills the regular-glasses gap |
| selfie26 | USE (hard, caution) | older man, grey hair + moustache, seated, frontal, neutral, 610x900, face about 200 px tall; converted from .webp. A stock-site watermark crosses his chin/neck, which may leave artefacts in the identity - compare against a clean photo. Fills the older-face gap |

Earlier files removed by the user (2026-11-26): the first selfie25 (regular glasses, face only about 90 px tall), the first selfie26 (older man, face about 100 px tall) and selfie27 (private bathroom mirror selfie, face about 90 px tall - good that it is gone). The file names selfie26 now refer to the NEW older-man photo.

Provisional rule (tune by test): the source face should be at least about 150 px tall. selfie23 (about 140 px) is borderline; use it as the minimum-size test.

Removed from the folder by the user on 2026-11-26: selfie3 (sunglasses), selfie9/10/11 (multiple people).

Housekeeping 2026-11-26: renamed "selfie 22.jpg"/"selfie 23.jpg" to selfie22.jpg/selfie23.jpg (spaces break shell commands); converted "selfie 21.webp" to selfie21.jpg (q:v 1); webp kept in `selfies/_orig/`.

Housekeeping 2026-11-26 (2): converted selfie26.webp and selfie28.webp to JPG (q:v 1); webp originals in `selfies/_orig/`.

Still needed: confirm consent for selfie21/22/23 (who are they, did they agree to a face swap?). selfie21, 26 and 28 look like stock images (smoke test only). Gaps remaining: a clean-shaven darker-skinned man in good light, more women with large clear faces, and more high-resolution photos (several files are under 800 px). Real consenting people are still needed for Phase 2.
Note: clip01 dancer is a bearded man, so female selfies are a cross-gender swap and will look harder. That is a real user scenario, so also plan a female-dancer template.

## Backup / hard-case candidates (Mixkit, vertical 1080x1920, not downloaded yet)
- 51292 "Captivating girl dancing artistically into the lens" - large face, arms often cover it, strong colour lighting.
- 39899 "Girl dancing contemporary dance steps" - large face, frequently looking down.

## female02 and male02 (Session 5 templates, added 2026-11-27) - INTERNAL tests only, never ship
Downloaded by the user from Pexels on 2026-11-27 into `templates/source/` (file names carry the Pexels video IDs). I have not opened the Pexels pages, so title, author and exact licence wording are NOT verified here: re-read the Pexels licence and the model-release position on each page before relying on them. Pexels does not guarantee a signed release for every performer, so these are not product templates.

| Template | Source file (templates/source/) | Source spec | Window and processing | Derived files |
|---|---|---|---|---|
| female02 | `8751975-uhd_2160_4096_24fps.mp4` (Pexels id 8751975) | 2160x4096, 24 fps, 12.08 s, no audio, 0 scene cuts | 1.0-11.0 s; crop top 2160x3840 (drops 256 px at the bottom), scale to 1080x1920 (Lanczos), 24 -> 30 fps, no audio, H.264 CRF 14 (1080p); 720p made from the 1080p file, CRF 16 | `templates/female02_1080.mp4` (1080x1920, 300 frames, 21.4 MB), `templates/female02_720.mp4` (720x1280, 300 frames, 7.5 MB) |
| male02 | `2795743-uhd_2160_3840_25fps.mp4` (Pexels id 2795743) | 2160x3840, 25 fps, 14.21 s, AAC audio (dropped), 0 scene cuts | 2.0-12.0 s; scale to 1080x1920 (Lanczos), 25 -> 30 fps, no audio, H.264 CRF 14 (1080p); 720p made from the 1080p file, CRF 16 | `templates/male02_1080.mp4` (1080x1920, 300 frames, 12.6 MB), `templates/male02_720.mp4` (720x1280, 300 frames, 4.9 MB) |

Known traits (from contact sheets, not yet from a swap test):
- female02: single dancer, one continuous shot, large mostly frontal face, even indoor light, Indian classical (Kathak-style) dress. Head covering and forehead jewellery overlap the face edge; hands pass beside the face in several frames; one profile moment (about 4 s into the source). Source has no audio.
- male02: single bearded dancer, one continuous shot, close-up face in the first half; the face touches the frame edge in the first 1-2 s of the source (that part is mostly outside the 2.0-12.0 s window, check anyway); head tilts; he does not look Indian. Same location and dancer as the rejected 2795742.
- 24/25 fps sources were converted to 30 fps by frame duplication or dropping, so motion has slight judder.

Pairing rule for Session 5: female selfies only on female02, male selfies only on male02 (see `docs/SESSION5.md`). selfie22 and selfie23 are NOT used until consent is confirmed.

Also downloaded, NOT used: `templates/source/2795742-uhd_2160_3840_25fps.mp4` (Pexels id 2795742, same man, wider framing). Verdict: skip - small face, squats and leans, blurry in places.

## Rejected
- `templates/Video-94819.mp4` (added 2026-11-27 by the user) - 720x1280, 30 fps, 51 s, single woman, one continuous shot, but the face is only about 100-130 px tall (wide full-body shot), jumps and spins, hair across the face, 720p source, and the origin/licence/consent are unknown (looks like a personal or social-media video). Not used as a template; at most a private technical test if its origin is confirmed.
- `templates/Video-11424.mp4` (added 2026-11-27) - 720x1280, 25 fps, 27 s, at least 12 cuts, crowd/stage, sunglasses, tiny faces, IIFA logo and burned-in "Hold here to make Vicky Kaushal dance faster" text; branded celebrity event footage. Do not use, not even for tests.
- `templates/Video-5847.mp4` - 720x720 multi-shot music-video montage, multiple people, appears to be commercial celebrity content. Do not use.
- Mixkit 49096 and 49094 - mirror/glass effect doubles the dancer (extra faces), sunglasses in 49096, tiny face in 49094.

## Session 6 test segments (cut 2026-11-27, CPU; frame-exact slices of the Session 5 templates, 1080x1920, 30 fps, silent, CRF 12)
- `templates/male02_seg150-230_1080.mp4` - male02 frames 150-229 (80 frames): hand across the mouth, head tilt.
- `templates/male02_seg040-120_1080.mp4` - male02 frames 40-119 (80 frames): frontal/close-up faces, glasses test with selfie28.
- `templates/female02_seg030-095_1080.mp4` - female02 frames 30-94 (65 frames): side profile then frontal; veil and jewellery.
Face maps sliced from the parent maps: `notes/face_maps/<segment>_1080.json`. Rebuild with `scripts/make_segments.py`.
