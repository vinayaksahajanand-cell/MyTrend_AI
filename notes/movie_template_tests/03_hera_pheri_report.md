# Template 3: Hera Pheri, "Eh haas re halkat haas" (technical inspection, 2026-11-30)

Read-only inspection (ffprobe, scene detection, gridded frames). Nothing was cut, rendered, converted or deleted; the original is unchanged. Private technical test only.

## File
`templates/source/Eh Haas Re Halkat Haas😂 Phir Hera Pheri Edit REBOLATON #Shorts.mp4` (the file name contains an emoji): SHA-256 `1913b78867d91d6141ca4a1bff41b4a7b0b96c17c54ef839616d9aabefc2dbd0`, 16.86 MB.
H.264, **1080x1080 (1:1)**, **60 fps**, 42.0 s, 3.2 Mbps, AAC audio.

## What the file really is
A fan **edit ("LoVsEdits")** of a scene from *Phir Hera Pheri*, not the raw scene: white **lyric-style captions** across the middle of the frame ("E HAS RE HALKAT HAS", "MAST JOKE" and so on), a **"lovsedits" watermark** in the lower middle, a channel logo clipping in at the top-right corner, a bright flash around 19 to 20 s, and a short logo end card (about 41 s). Saturated, sharpened grade.

## Inspection
| Item | Finding |
|---|---|
| Shots (cut detection) | cuts at 5.2, 8.2, 12.3, 19 to 20 (flash), 26.3, 32.8 s and later |
| 0 to 5.2 s | Baburao (Paresh Rawal, cap and large glasses) laughing, then Akshay Kumar in 3/4 profile looking left (shouting) |
| 8.2 to 12.3 s (**4.15 s**) | **Akshay Kumar frontal and laughing, no glasses, face about 320 px tall**, standing on the right; Baburao (glasses) at the left edge |
| 12.3 to 18.9 s | Baburao at the left edge in profile (glasses) and Sunil Shetty's face small and shifting behind |
| 20 to 26 s | close-ups of Baburao with glasses (a hand on his cheek around 21 to 22 s) and Sunil Shetty (face about 175 px) |
| After 26 s | Baburao close-ups with glasses, a clown costume with sunglasses, an end card |
| Camera and head | handheld pans and quick reframing between speakers; heads turn, tilt and laugh a lot |
| Lighting | bright daylight, strongly graded |
| Hand occlusion | hand to cheek, hand gestures, and a hand near the lower edge in Baburao's shots |

## Technical problems for face swapping
1. **Baburao, the main comic face, always wears glasses**, our known weak spot (the earlier rim ghost); every window of him fails.
2. **Two faces in most frames**: with a single-face setting the pipeline may pick Baburao (leftmost); the Akshay window needs a crop to the right part of the frame or a face-order setting (not changed here).
3. **Captions and the watermark** cross the lower middle of the frame (they sit below the chin in the Akshay shot, but any crop must avoid them).
4. **No glasses-free single-face shot of 5 s or more**: the best, Akshay, is 4.15 s.
5. 60 fps (convert to 30), 1:1 source (vertical crop is tight), saturated grade, face edge sharpening from the edit.

## Crop and resize needed
For the Akshay window: crop to the right part of the frame, excluding Baburao, the watermark and the bottom captions: **450x800 at x=565, y=0** (face centred, about 40% of the height), then 30 fps; scale to 720x1280 or leave native for a first test.

## Recommended test segment
**8.2 s to 12.3 s (4.15 s)**, Akshay Kumar, crop above, 30 fps. Planned command (NOT run): `ffmpeg -ss 8.2 -to 12.3 -i <original> -vf "crop=450:800:565:0,fps=30" -an <new file>`. One more shot (5.2 to 8.2 s) was not inspected closely; if needed, check it before concluding there is no better window.

## Decision
**CONDITIONAL PASS for a short tooling test only**: face large, frontal, no glasses, no hand in the Akshay window; limits are the 4.15 s length, the crop, and the second face. **Not a full-length (5 s or more) template as it stands**; the main Baburao line cannot be swapped cleanly because of the glasses. For the product, a cleaner source of this scene is needed.
