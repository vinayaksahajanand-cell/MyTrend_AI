# Round 2 evidence sheets (2026-11-28). Private test material (git-ignored `notes/`). Videos were only read.
Rows top to bottom; columns are frame numbers left to right (0-based). Template = `templates/male02_1080.mp4`; X0 = Config B, X1 = X0 + occlusion mask, X2 = X1 + detector score 0.3 (`out/diag_full/`).

| File | Rows | Frames | What it shows |
|---|---|---|---|
| entry_071.png | template, X0, X1, X2 | 71-74 | hand entering: X0 paints the face over the hand; X1/X2 keep the hand but the face shows THROUGH the motion-blurred fingers (frame 73), with a glasses-like rim line; frame 74 unswapped |
| entry_221.png | template, X0, X1, X2 | 221-224 | frame 223: X0 badly warped (hair patch, eye, nose misplaced); X1/X2 reduced to a peeled face piece; frame 224 clean in X1/X2 |
| sheet_hand_074/185/223.png | template, X0, X1, X2 | 72-76,79 / 185-190 / 223-228 | the hand-region frames from the first round |
| bowed_full.png | template, X0, X1, X2 (full frames) | 280,284,286,290,294,299 | head bowed behind the forearms: no face visible at 290-299 |
| tex_male.png | template, X0, X1 (near 1:1 face crops) | 30, 44 | frame 44: the template face is soft/motion-blurred but the output face is crisp |
| s1_face.png | template, A swap-only, B +enhancer, C +expression restorer, D +pixel boost (Session 1, clip01_720, selfie2) | 30,60,100 | frame 60: half-lit face (magenta light): the swap does not carry the lighting, a hard vertical split is visible in A-D |
