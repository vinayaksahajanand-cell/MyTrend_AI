# Second batch check (3 new clips), 2026-11-30

Read-only inspection (ffprobe, scene detection, gridded frames; face sizes are my estimates from the frame grids). Nothing was cut, rendered, converted or deleted. Private technical test only (third-party film clips; one carries a Shemaroo logo, one has burned-in captions and a logo). Note: the earlier Dangal promo and Hera Pheri edit are no longer in `templates/source` (not touched by me).

| # | File (templates/source/) | Format | Verdict |
|---|---|---|---|
| A | `National Level Champion #amirkhan #dangal.mp4` | 1080x1920 (9:16), 30 fps, 10.9 s, 1.25 Mbps, audio | **FIT** |
| B | `Video-14998.mp4` | 720x1280, 30 fps, 11.3 s, 1.8 Mbps | **FAIL** |
| C | `Video-91661.mp4` | 720x1280, 25 fps, 39.4 s, 1.0 Mbps | **FIT (conditional)** |
SHA-256: A `f8eafec0411b133b8e8dc7007c0eade4f6e29986c6269db3bccd12ce7eae64b8`, B `2f6e17be22125c8a2795780b155ea4bc37a9b83bb207d5fe9184ff45aac33858`, C `c4327ecfe36dbc1d0a8f67f17bf3bf34550f5d2494f0df79434c924ed00c0b14`.

## A. Dangal, "National Level Champion" (replaces the failed Dangal promo)
- **One hard cut at 4.93 s.** 0 to 4.93 s: the opponent wrestler (not Aamir). **4.95 to about 9.9 s: Aamir Khan, one shot, about 4.95 s.**
- Face: frontal to slight 3/4, moustache, no glasses, **about 450 to 550 px tall** (the best of all clips so far), warm even indoor light, mild camera drift, moderate head turn.
- Hands: none across the face; at about 10.4 s his arm extends across the lower chest and his face reaches the right frame edge (so the window ends at about 9.9 s).
- Picture is native vertical with **no captions or logos**; thin black bars (about 60 px top and bottom, optional crop).
- **Watch-outs:** the window is 4.95 s (just under 5 s); background men (the one in the pink shirt, face about 180 px) are **second faces** and a single-face run could pick the wrong one (a face-order setting such as large-first would be needed; not changed here); dim, warm lighting.
- Difficulty **2 to 3**. Window: **4.95 to 9.90 s**, keep 30 fps and size.

## B. Video-14998, Rajpal Yadav, Chup Chup Ke: FAIL
Burned-in **red and black caption bubbles with subtitles across the middle of the frame** plus a "CHUP CHUP KE" logo top-right (the logo overlaps the head at times); heavy motion blur and zoom changes at the start; the head **turns fully away at about 5.5 to 5.9 s and again from about 8 s**, and the close-up face is cropped by the frame edge. No window of 5 s with a continuously visible face. **Do not use.** If this scene is wanted, find a clean version without captions.

## C. Video-91661, Nana Patekar scene (Shemaroo upload; appears to be from the 2007 film Welcome, unverified)
- Cuts at 5.5, 7.5, 12.5, 16.1, 19.8, 23.6, 27.7, 30.2, 34.5, 37.1, 38.6 s, alternating between Nana Patekar, Paresh Rawal (glasses), Anil Kapoor and others; every shot is under 6 s.
- **Best window: 0.0 to 5.4 s, Nana Patekar**, frontal and very expressive, no glasses, **face about 360 to 420 px**, even indoor light, static camera. Hand gestures rise beside the face at about 1 s and 4 s (check that none crosses it; the frames viewed at 2.0 s show it at chest level).
- The 7.5 to 12.5 s Nana shot (5.0 s) turns to a 3/4 profile for much of its length: harder.
- **Watch-outs:** the Shemaroo logo sits just above the hairline (touching the hair at times); small second faces behind him; low bitrate (1 Mbps) and soft; 25 fps.
- Difficulty **3**. Window: **0.0 to 5.4 s** (confirm the hand gestures on the actual frames before the test).

## Answer
A and C are fit for the first technical test (A is the stronger one); B fails. With Iron Man (conditional, from the first batch) that gives a usable set: **Dangal A, Nana Patekar C, Iron Man**.
