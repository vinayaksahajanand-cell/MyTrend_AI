# Session 2 log (2026-11-26) - Config B on more faces

Scope: Config B (hyperswap_1a_256 + gfpgan_1.4 blend 80), clip01_720, nine more stock selfies. The Session 2 brief was cut off after "Generate 10-second, 720x1280 videos at", so 1080p and anything after it were NOT run.
Selfies used: 1, 4, 5, 6, 8, 17, 21, 26, 28 (+ selfie2 from Session 1). Excluded: selfie22, selfie23 (look like personal photos, consent unconfirmed).

Setup reused as-is (no reinstall): FaceFusion 3.9.2, venv /workspace/ffenv, onnxruntime-gpu 1.31.0, models cached in .assets (2.0 GB).

## Results
- 9/9 runs succeeded. 42-46 s per video total (35-37 s logged processing). Time does not depend on the selfie.
- Files valid: H.264, 720x1280, 30 fps, 300 frames, 10.0 s, about 21 MB each at quality 90.
- Per-frame diff check found no abnormal spikes. Caveat: it cannot prove each frame was swapped because re-encoding changes every pixel.

## Visual findings (stills, 3 moments per output; preliminary - needs human blind rating)
- Skin tone transfers well across light, olive and dark skin.
- Facial hair features carry over (grey moustache on selfie26) and round glasses appear in frontal frames (selfie28).
- Female selfies (6, 17) on the bearded male template look androgynous: template beard shadow and jaw remain. Need a female-dancer template.
- Template jaw/beard line shows in every output.
- Head-down / motion-blur moments (about 8.6 s) are blurry for every face; eyes look closed because the template's eyes are closed there.
- Selfie26: grey hair and age cues are not transferred (beanie covers the hair).

## Files
out/session2/ (10 videos incl. selfie2 from Session 1), notes/session2_logs/ (results_s2.csv + per-run logs), results.csv (updated).