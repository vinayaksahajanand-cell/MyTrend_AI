# Distortion diagnosis: evidence sheets (2026-11-28)

Private test material (git-ignored `notes/`). Each sheet is a crop of the SAME tracked face region (from `notes/face_maps/*.json`) at the SAME frame number from several videos. Rows are listed top to bottom; columns are the frame numbers, left to right. Frame numbers are segment-local (male02_seg150-230: 0-79; female02_seg030-095: 0-64; female02_1080: 0-299). Built with `scripts`-independent helper code kept outside the project; the source videos were only read.

| File | Rows (top to bottom) | Frames | What it shows |
|---|---|---|---|
| male_R0_3src.png | template, P001, P002, P003 (all R0) | 5,18,30,44,56,70 | inner face changes per source; hair, head shape and beard mass stay the template's |
| male_gap37.png | template, P002 R0 | 34-39 | hand blur over the face; frame 37 has no detected face |
| male_gap76.png | template, P002 R0 | 73-78 | face patch painted onto the hand (73-75, 78); frames 76-77 unswapped |
| male_zoom_settings.png | template, P002 R0, R1, R7 | 30,56,70 (zoom) | R0, R1 and R7 are visually near-identical |
| male_E1_hand.png | template, selfie2 baseline, selfie2 E1 | 73,74,75,78,70,66 | baseline paints the face over the hand; E1 (occlusion mask) keeps the hand |
| male_E1_gap.png | template, selfie2 baseline, selfie2 E1, selfie28 E1 | 75-78 | E1 still leaves frames 76-77 unswapped (identity pop of the visible eye) |
| fem_seg.png | template, selfie6 baseline, selfie17 baseline | 2,12,24,36,48,60 | clean swaps; selfie6 leaks a smile in profile frame 60, selfie17 does not |
| fem_full_edges.png, fem_full_edges2.png | template, selfie6 (Session 5 full 10 s) | 12-14, 30-32, 93-95, 109-111 | smile and teeth on a closed-lip profile template at 12-14, 93-95, 111 |
