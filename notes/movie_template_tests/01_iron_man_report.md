# Template 1: Iron Man, "I am Iron Man" (technical inspection, 2026-11-30)

Read-only inspection (ffprobe, scene detection, gridded frames). Nothing was cut, rendered, converted or deleted; the original is unchanged. Private technical test only (third-party fan edit; see the rights note in `00_manifest.md`).

## File
`templates/source/I am Iron Man Iron Man (2008) Marvel Scene.mp4`: SHA-256 `82a3ecd130691d62757003e1f7583edec82afec7a383395a0229ce624a437c07`, 7.09 MB.
H.264, **1080x1350 (4:5)**, **60 fps**, 21.48 s, 2.6 Mbps (low, social-media encode), AAC audio. Not 9:16 and not 30 fps.

## What the file really is
Not the clean film scene: a **fan montage edit** inside a 4:5 canvas. The picture is a **letterboxed strip about 1080x540 (y 300 to 840)**; the rest of the canvas is a blurred, enlarged copy of the footage and black. From about 10 s to 17 s a **banner ("Why do I make videos like this and how much do I earn from it? CHECK MY PROFILE BIO")** sits over the middle of the frame. After about 5.3 s the content is Iron Man suits and armour (no usable human face).

## Inspection
| Item | Finding |
|---|---|
| Face visibility | Tony Stark frontal, goatee, no glasses, fully visible, about **0.6 s to 5.2 s** (t=0 is black). Later frames are helmets and suits. |
| Face size | about **340 to 390 px** tall (hairline or hair to chin) in the 1080-wide source: large and well above the 200 px working threshold; but the footage is a soft, compressed upscale (2.6 Mbps). |
| Head movement | small (he keeps the same pose; a slow drift). |
| Camera movement | none inside the strip; the backgrounds behind him change with **glitch-slice transitions** (HUD, hangar, office), so the scene detector fires at 1.9, 3.9, 4.1 and 4.2 s although the face continues. |
| Lighting | even, front-lit, good. |
| Hand occlusion | none seen. |
| Overlays on the face | none. A faint text watermark sits at collar level (about y 810 to 825) just below the chin. |

## Technical problems for face swapping
1. **Blurred background copy above and below the strip** may produce a second, blurred face detection: crop to the strip before any swap.
2. **Window is 4.6 s**, just under the 5 s rule (the face is on screen only that long).
3. **Glitch slices** change the background behind the head (possible mask or blend halos at the hair edge); not checked beyond the frames viewed.
4. Low source quality (upscaled, 2.6 Mbps): output will look soft.
5. 60 fps: convert to 30 fps (halves render cost; the pipeline templates are 30 fps).
6. Hair at the top touches the strip's upper edge at some moments.

## Crop and resize needed
Crop to the strip, centred on the face, excluding the collar watermark: **496x496 at x=302, y=304** (face fills about 70 to 78% of the height), then scale to 1080x1080 or leave at native size for a first test; 60 to 30 fps. Output is square: this source cannot give a vertical 9:16 without heavy upscaling (a 9:16 crop of the strip would be only about 304x540).

## Recommended test segment
**0.6 s to 5.2 s (4.6 s)**, crop as above, 30 fps. Planned command (NOT run): `ffmpeg -ss 0.6 -to 5.2 -i <original> -vf "crop=496:496:302:304,fps=30" -an <new file>`.

## Decision
**CONDITIONAL PASS for a first technical test** (tooling, tracking, occlusion-free swap): clean frontal face, large, no glasses, no hands. Weak points: 4.6 s window, edit artifacts, soft source. **For the product, replace it with the clean original scene (not the montage).**
