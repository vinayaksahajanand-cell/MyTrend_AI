# Template 2: Dangal (technical inspection, 2026-11-30)

Read-only inspection (ffprobe, scene detection, gridded frames). Nothing was cut, rendered, converted or deleted; the original is unchanged. Private technical test only.

## File
`templates/source/Dangal Dil Chhota Mat Kar - Promo Aamir Khan In cinemas December 23.mp4`: SHA-256 `b9fc39f7f3e7ca4fd785021a52b584b4ef56401005f3dfcfbbc674cceca96eba`, 10.28 MB.
H.264, **1920x1080 (16:9)**, **25 fps**, 30.12 s, 2.7 Mbps, AAC audio.

## What the file really is
**Not an emotional dialogue scene: it is the official song promo ("Dil Chhota Mat Kar") for the film**, a 30 s montage of short shots with credits, a callertune banner ("SMS DNGL to 57575 for callertunes"), "YouTube/ZEEMUSICCOMPANY", music and production credits, and a title card (last 2 s). The picture is **letterboxed: black bars about 130 px top and bottom** (picture about 1920x815).

## Inspection
| Item | Finding |
|---|---|
| Face visibility | Aamir Khan (moustache) is visible in several shots, but mostly as small figures in wide shots (about 60 to 80 px at 5.5 s) or inside wrestling action. His one clear close-up is at **about 8 to 10.7 s** (face about **540 px** tall at 9.0 s, turning his head, dim light), only **about 2.5 s** long. |
| Cuts | The shot detector finds hard cuts at 3.0, 10.7, 11.2, 11.5, 11.8, 13.2, 15.0, 16.3, then a run from 21.4 to 27.6 s. **Between 3.0 and 10.7 s there are cross-dissolves** (two men seated, a wide hall, then the close-up) that the detector cannot see: it is several shots, not one. |
| Head and camera movement | head turn in the close-up; slow push-ins and pans; fast fight cuts later. |
| Lighting | dim, warm, low-key: harder than the bright Iron Man frames. |
| Hand occlusion | none in the close-up; wrestling holds and bodies cross faces in the action shots. |
| Overlays | credit text and logos sit in the letterbox bars and over the top of some frames. |

## Technical problems for face swapping
1. **No single-shot window of 5 s or more with a large face** (the best is about 2.5 s).
2. Faces are tiny in most wide shots (under 100 px).
3. Dissolves blend two shots (a swap during a dissolve would show two faces).
4. Letterbox bars and credit or banner overlays need cropping; 16:9 to vertical needs a tight crop on the face.
5. Low light and a moustache (identity transfer is harder), 25 fps (not 30).

## Recommended test segment
None that meets the rule. The close-up (about 8.0 to 10.7 s) is too short for the 5 to 10 s test.

## Decision
**FAIL for the first technical test: unsuitable because it is a promo montage with no 5 s single-shot window.**
**Replacement recommendation:** the real Dangal dialogue scene (the "Mhaare chhoriyaan chhoron se kam hain ke?" scene), fetched as a clean clip and checked against the same rules; if that is not available or also fails, use **Gladiator "Are you not entertained?"** from the shortlist (`notes/movie_template_shortlist_2026-11-30.md`), then DDLJ "palat". Before accepting it, check: one shot of 5 s or more, face 200 px or more, no cut or dissolve inside, no hand across the face, no glasses.
