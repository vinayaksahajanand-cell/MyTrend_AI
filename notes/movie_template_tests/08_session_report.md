# Movie-template technical test: session report (2026-11-30)

Private technical test of two third-party movie-clip cuts. Not for public or commercial use. Outputs are in git-ignored `out/movie/`; logs in `notes/movie_logs/`; analysis in `out/movie_analysis/`.

## Setup
- Pod `outside_magenta_snipe`, ID `4s96ts150a4e40`, NVIDIA A40 (identity checked on the Pod before every step). Fresh image Pod: models folder was empty.
- Owner approval: one Pod, 25 min work window + 3 min buffer (hard stop T+28), at most $0.28 at $0.59/hr; M2 with P003 and M3 with P002 as separate batches; M1 skipped; politician images excluded.
- Settings (both): FaceFusion 3.9.2, `hyperswap_1a_256` swapper only (no enhancer), `--face-selector-mode one --face-selector-order large-small`, libx264 quality 90, cuda. M2: occlusion mask on (`box occlusion`, `xseg_1`). M3: occlusion mask off (`box` only).
- Steps: upload (13 files, SHA-256 verified), fetch of 17 models (about 30 s, all verified; batch re-verified SHA-256 and CRC), batch 1, upload for batch 2, batch 2, download.

## Results
| Run | Source | Cut | Mask | Total s | Processing s | GPU mem peak MiB | Peak util % | Output | SHA-256 (start) |
|---|---|---|---|---|---|---|---|---|---|
| M2 Nana Patekar | P003 img_rohit | 135 frames, 720x1280, 25 fps | occlusion on | 51.5 | 47.29 | 7305 | 37 | 8,208,678 B | ea41d67a |
| M3 Iron Man | P002 img_Virat_Kohli | 138 frames, 496x496, 30 fps | off | 20.8 | 16.57 | 7775 | 89 | 4,081,516 B | a284f79f |
- Both downloaded and verified against the Pod's `outputs_sha256.txt`.
- `verify_swap.py` (no face map, all frames counted): M2 PASS 135/135 frames changed, 0 unswapped, longest unswapped run 0; M3 PASS 138/138, 0 unswapped.
- Contact sheets (`out/movie_analysis/sheet_M2.png`, `sheet_M3.png`; frames 5, 35, 65, 95, 125; top row template, bottom row output), my visual read: faces swapped cleanly in every sampled frame, expression and head turns followed, tilak and Shemaroo logo (M2) and collar and glitch-slice backgrounds (M3) intact, no face on a hand, no peeled edge seen. Only 5 frames per clip were viewed; hands in M2 cross at about 1 s and 4 s (frames near 25 and 100) and those exact frames were not inspected.
- M3 without the occlusion mask looked fine on these frames (no hands in the shot), so the mask is not needed for it; the mask's cost was not measured separately here.
- Note: both clips were rendered, so the swap quality on film clips with these two source images is as shown; this is indicative of two clips only.

## Issues
- Batch 2 printed `MOVIE_BATCH_ABORTED runs_succeeded=1 of 1 reason="not all runs are confirmed OK (loop=1, OK rows=2, checksums=2)"` although M3 rendered OK: the batch counts all metrics rows and videos in the shared folder, so a second batch after a first one always trips it. The renders and hashes are correct. Fix before reuse: count only rows for the requested runs.
- `models_downloaded_this_session.txt` is an empty file; the pipe download cannot verify a zero-byte file (4 attempts, no final file). Nothing lost (it was empty).
- The Pod's start time: the container started 06:41:17 UTC (proxy value); `DEPLOY_EPOCH` was set to start minus 60 s.

## Cost (estimates labelled; the owner's stop time is approximate)
- Pod stopped by the owner about 3 minutes before 07:01:32 UTC, so about 06:58:30 UTC (owner's statement, approximate). Running time: about 17 min from container start, about 18 min counting from Deploy (assumed 06:40:17).
- Allocated cost: about 18 min x $0.59/hr = about $0.18 (rate is the owner's figure; the console price was not visible). Within the $0.28 limit and the T+28 hard stop.
- Processing-only: M2 47.29 s x $0.59/3600 = $0.0078; M3 16.57 s = $0.0027. Average processing-only per video about $0.0052.
- Average allocated cost per successful video: about $0.18 / 2 = about $0.09 (includes setup and idle time).
- Successful renders 2, failed renders 0.

## Next
- Owner: review `out/movie/*.mp4` in a player (motion, hands in M2) and rate; send the earlier Pods' stop times; blind ratings still owed (Session 5, Session 6, three-source sheet).
- Rights: these clips are third-party; a licensed or original footage route is needed before any public or commercial use.
- Allowlist set back to EXPIRED (CLAUDE.md) at the end of this session.
