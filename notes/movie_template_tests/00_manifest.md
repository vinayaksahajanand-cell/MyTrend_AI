# Movie-scene technical test manifest (summary, 2026-11-30)

Machine-readable version: `test_manifest.json`. Per-template reports: `01_iron_man_report.md`, `02_dangal_report.md`, `03_hera_pheri_report.md`. Inspection only: nothing cut, rendered or converted; the originals (SHA-256 recorded in the JSON) were verified unchanged.

| Template | File (templates/source/) | Format | What it really is | Best window | Face (source px) | Decision |
|---|---|---|---|---|---|---|
| T1 Iron Man | I am Iron Man ... Marvel Scene.mp4 | 1080x1350, 60 fps, 21.5 s | fan montage; letterboxed strip y 300-840 | 0.6-5.2 s (4.6 s), crop 496x496 at 302,304, 30 fps | about 340-390, frontal, no glasses | CONDITIONAL PASS |
| T2 Dangal | Dangal Dil Chhota Mat Kar - Promo ... .mp4 | 1920x1080, 25 fps, 30.1 s | official song promo, not a dialogue scene | none (best close-up about 2.5 s) | 540 in the close-up, tiny elsewhere | **FAIL** (replace) |
| T3 Hera Pheri | Eh Haas Re Halkat Haas ... Edit REBOLATON #Shorts.mp4 | 1080x1080, 60 fps, 42.0 s | fan edit with captions, watermark | 8.2-12.3 s (4.15 s), Akshay only, crop 450x800 at 565,0, 30 fps | about 320, frontal, no glasses | CONDITIONAL PASS (short) |

## Ready for the first technical test?
**Not all three.** T1 and T3 are usable for a short tooling test (each under the 5 s guideline); T2 is not usable as a template. Replacement for T2: the real Dangal dialogue-scene clip, else Gladiator "Are you not entertained?", then DDLJ "palat".

## Rights note
All three files are third-party material (a studio promo and two fan edits carrying the editor's watermark or banner). Use is limited to private technical testing; nothing may be shown publicly, shared or used commercially. Before any launch, licensed or original footage is required (`CLAUDE.md`: "original or licensed templates and music only"), and the fan-edit overlays make these files unsuitable as product templates in any case.
