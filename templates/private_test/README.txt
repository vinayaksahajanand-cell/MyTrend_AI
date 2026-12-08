PRIVATE TEST TEMPLATE S1 (prepared 2026-12-02) - LOCAL ONLY, NOT REGISTERED, NOT PUBLISHED
===========================================================================================
Folder: templates/private_test/   (git-ignored by `templates/*`; nothing here is committed or uploaded)

RIGHTS: the source is UNLICENSED third-party footage (a streaming-service trailer, identifiable actors, burned-in subtitles).
Private technical testing only. Never list it for users, never publish or share it.

Source (never modified): templates/source/Drishyam.mp4, SHA-256 19b38614cdbddd7049c86a964d0b0d8caba532c14aebb66acdad5581e7119165
Chosen shot: 63.92 s to 71.28 s (one solo close-up shot); used 63.96 s + 182 frames (one frame inside each cut)

Output: solo_closeup_talk_1.mp4
  SHA-256 88f2cfa2aca7d831e522eb5eb97d525fbbb2b5cf76de64ffd89e90b6eacd89a0
  H.264 High, yuv420p, 1080x1920 (9:16), 25 fps constant, 182 frames, 7.28 s, no audio, tags bt709/bt709/bt709 (tv range), 5.4 MB
  AI label baked bottom-right: label_region [670, 1768, 378, 120] (worker/prep_template.py, worker/assets/ai_label.png)
  Burned-in subtitles remain ("in the same room, and on the same couch?" / "Ugh, shameful!"): they cannot be removed without inpainting.

Draft registry entry: templates_private_test.json  (id solo_closeup_talk_1, mask box, faces 1, active=FALSE on purpose)

How it was made (all local):
  1. ffmpeg -ss 63.96 -i Drishyam.mp4 -frames:v 182 -an -fps_mode cfr -r 25 -c:v libx264 -crf 0 -pix_fmt yuv420p -colorspace bt709 ... s1_trim_lossless.mp4   (lossless intermediate in the scratchpad; 2 source frame gaps became held frames)
  2. py -3.12 -I worker/prep_template.py bake --input s1_trim_lossless.mp4 --output solo_closeup_talk_1.mp4 --label-png worker/assets/ai_label.png   (one lossy encode, CRF 12, preset slow)
  3. ffmpeg -c copy -bsf:v h264_metadata=colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1 ...   (tags only, lossless; decode identical to step 2, PSNR inf)

Verified: 182 decoded frames, constant 0.04 s gaps, no cut inside (scene score <= 0.08), PSNR 47.5 dB against the source window (label corner excluded),
FaceFusion's detector (offline, CPU): exactly 1 face in 182 of 182 frames, 512-545 px high, score >= 0.79, no face box touches the label corner.
Worker registry code loads the draft entry and the hash verifies; the catalog review tool shows it unlisted and flagged restricted (2 blockers), as intended.

To use it for a GPU test (needs the owner's explicit approval, a Pod with a cost cap and a new allowlist activation for one source photo):
copy the draft registry to a private location, set "active": true there, and upload this file and that registry only to the approved Pod.
