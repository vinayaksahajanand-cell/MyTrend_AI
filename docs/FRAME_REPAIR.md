# One-frame repair of the rendered output (optional, OFF by default)

**Status (2026-12-18): written and tested locally; the image with it is built (`mytrend-worker:sls-repair-1`) and pushed to GHCR as `ghcr.io/vinayaksahajanand-cell/mytrend-worker:proud-nod-test-20261218a`. The RunPod endpoint was NOT switched to it, it is not deployed, and it has never run on a GPU.** Nothing changes for any customer until the owner switches the endpoint to the new tag and sets `OUTPUT_REPAIR_FRAMES=1` (steps in section 5).

## 1. What it fixes

On a close-up kiss one single frame of an otherwise good render can come out wrong. Measured on the one real GPU render of `rk_sunset_hug` (setting C, 245 frames): **frame 172** shows the man's moustache and chin stubble on her face, and the face finder sees **one** face where the template has two. The frames on both sides are fine. That frame is 42 ms of video.

The repair replaces such an isolated bad frame with the picture **between its two neighbours**:
- **Motion-compensated middle frame** (ffmpeg `minterpolate`, fed the two frames before and the two after). This is the preferred method. On frame 172 it gave a clean, sharp face with no ghosting.
- **Plain average** of the two neighbours, only when the interpolation is not possible (the frame is next to the start or end, or a frame two places away is also bad). It ghosts around moving parts, so it is the fallback.

It does **not** help a run of bad frames (the old live setting had about 15 in a row), and it does **not** fix a problem that affects the whole kiss (see `out/facefusion_quality_v10/REPORT.md`: the contact pack costs the identity on every frame, NO-GO). It is a safety net for isolated frames, not a quality setting.

## 2. How a frame is judged bad

The face finder is FaceFusion's own (`scripts/count_faces.py`, run with the FaceFusion interpreter and the template's detector score, on the same provider as the render):

1. Count the faces in **every frame of the output**. Candidates = frames with fewer faces than there are people (photos).
2. Count the faces of the **template** on the candidate frames only. A frame is bad only where the output has fewer faces than the template (a person who has turned away in the template is not a defect).
3. Only **isolated** frames are repaired. A run of two or more bad frames, and a frame at the very start or end, are left alone. More than 3 repairs in one output (`OUTPUT_REPAIR_MAX_FRAMES`) means nothing is repaired. More than 12 suspicious frames means a systematic problem: nothing is touched.
4. After the splice the repaired frames are counted again; the new file must have **exactly the same number of frames** and the **same size, frame rate and colour tags** as the source, and every repaired frame must now have at least as many faces as the template. Otherwise the repair is thrown away and the **original file is kept**.

## 3. Safety rules

- `FrameRepairer.repair` **never raises** and never leaves a half-written file. Any error, timeout, shortage of time or failed check returns a short report and the original output is untouched. In the worker the call is wrapped a second time, so a bug in it can never fail a job.
- It runs **before** the output check, so the check judges the file that is delivered. The label step comes after, as before.
- Time: it is skipped unless at least 45 s of the job time are left, and every step is limited to the time that remains (keeping half of that minimum for the output check and the label).
- The new file is written next to the output and swapped in atomically, with the original's file permissions.
- The report goes into the cost log as `frame_repair` (status, candidate/bad/repaired frames, method, seconds) and the stage time as `stage_seconds.frame_repair`. The platform log shows one line `frame repair status=... frames=[...]` when something was repaired, reverted or failed. Words and numbers only, never a path or an error text.

## 4. Settings

| Setting | Default | Meaning |
|---|---|---|
| `OUTPUT_REPAIR_FRAMES` | off | exactly `1` switches the repair on; `0` or empty is off; anything else is an error at start |
| `OUTPUT_REPAIR_MAX_FRAMES` | 3 | at most this many frames repaired in one output (1 to 5) |
| `OUTPUT_REPAIR_PAD_AFTER` | off | exactly `1` also replaces the frame AFTER a repaired one, built together with it (section 4b); read only when `OUTPUT_REPAIR_FRAMES=1`, `0` or empty is off, anything else is an error at start (naming the setting only) |
| `COUNT_FACES_PROVIDERS` | `cuda` | `cpu` or `cuda`: the provider the face counter runs on (same as the render) |
| `COUNT_FACES_SCRIPT` | `/opt/mytrend/count_faces.py` | where the counter script is inside the image |

The re-encode is libx264 **crf 8, preset veryfast** (`RepairConfig`), the same colour tags as the source, audio copied.

### 4b. Optional `pad_after`: also repair the frame after (written 2026-12-18, local only, default off)

**Why.** On the real render, frame 173 has 2 faces (so no counter can flag it) but carries a dark mark above her upper lip; the single-frame repair of 172 leaves it, and 172 is interpolated using the still-bad 173 as context. With `OUTPUT_REPAIR_PAD_AFTER=1`, when frame k is repaired, k+1 is replaced with it, and the pair is built from the good frames around it: anchors k-1 and k+2 (the pair sits one third and two thirds of the way between them), context k-2 and k+3 (`minterpolate`, same parameters, `fps=3`; `FfmpegSplicer._interpolate_run`). The anchor frames must come back out of the interpolation unchanged, or the pair is not used.

**Rules (`plan_pads`).** Only when a repair already fired (a clean render is untouched). All five frames k-2, k-1, k+1, k+2, k+3 must exist and must not be bad; a run of two bad frames is still left alone. Padded frames count against `OUTPUT_REPAIR_MAX_FRAMES` (the proven-bad frames come first). There is **no fallback to the plain average** for a pair (it ghosts): if the pair cannot be built the bad frame is repaired alone, exactly as without the option. After the splice both frames are counted again; a padded frame that had its faces before and has fewer now sends the original back (`reverted: a padded frame lost a face`). The report says `padded=[k+1]`, the platform log line adds ` padded=[...]` only when there is one.

**This is a trade, not a detection.** Nothing detects "the next frame is also bad". The frame after a repaired one is changed whether it needed it or not. Measured on four control pairs that were good (Session 2, 2026-12-18): the replaced frames sit 36 to 40 dB from the real frames (an untouched frame after the re-encode: 48 dB), with 2 faces found on all 16 frames; one pair was inspected by eye and looked the same at normal size.

**Measured here (CPU, inside the worker image with the new code, real footage: frames 165-205 of the 12-17 render, `out/facefusion_quality_v12/`):**

| | option off (as yesterday) | `pad_after=1` |
|---|---|---|
| report | repaired [172], method interpolated | repaired [172], **padded [173]**, interpolated |
| the output file | **byte-identical to yesterday's repaired window** (same sha256) | 4.37 MB (4.41 MB) |
| frame 172 against the original render | 40.6 dB | 37.2 dB |
| frame 173 against the original render | 51.7 dB (untouched) | 39.8 dB |
| the other 37 frames | 50.68 dB mean, worst 49.70 | identical numbers |
| frames with fewer than 2 faces at 0.15 (all 41) | none | none |
| by eye (`sheet_172_173.png`) | 172 clean, a faint mark above her lip left; 173 keeps the dark mark | **both frames clean** |
| time (CPU) | 48.7 s | 51.1 s |

**Not shown.** One render, one defect: the rule is fitted to frame 173 of it. Stills only; the middle motion step of the pair was reported as about 35 % larger than the outer two by Session 2 and I did not re-measure it, so watch seconds 7.0 to 7.3 of a played video before trusting it. CPU only; GPU time unknown. **It is not in the image `proud-nod-test-20261218a`** (that image was built and pushed before this existed): using it needs a new image build, a GHCR push and an endpoint change, each with the owner's approval. Source of the idea and the measurements: Session 2's hand-off (`result_015_gpu/hold_repair/interp2/REPORT.md` in the gpu-optimization worktree).

## 5. What is needed before it can be used (each step needs the owner's approval)

**Done (2026-12-18, local only):** the image `mytrend-worker:sls-repair-1` (id `sha256:def650425396e5c11689f3f7e98d881c1d51d8816ac939a3b5b32df70f55e0a5`, 11.1 GB shared with its base) is built as a thin layer on the deployed image `proud-nod-test-20261216a` (= local `mytrend-worker:sls-many-1`), the same way as the earlier `sls-*` images: `worker/*.py`, `verify_swap.py` and the new `count_faces.py`, nothing else. **Pushed to GHCR on 2026-12-18 with the owner's approval** as `proud-nod-test-20261218a`; the registry shows digest `sha256:def650425396e5c11689f3f7e98d881c1d51d8816ac939a3b5b32df70f55e0a5` (linux/amd64, same as the local image) and the deployed tag `proud-nod-test-20261216a` is unchanged (`sha256:78b1ed15...`). Only the small new layer was uploaded; the base layers were already there.

What the new layer changes compared with the deployed image (checked byte for byte against the repo, 45 of 45 files identical):
- `core.py`, `serverless.py`: the optional repair hook and its settings.
- `repair.py`, `count_faces.py`: new.
- `dispatch.py`: **not part of this feature.** It changed in the already committed dispatcher-log commit `7e58837` (12-17), which the deployed image predates. Only the VPS dispatcher uses that file; the worker never imports it.
- Everything else, including all 15 models, the manifests, both Python environments, FaceFusion and `verify_swap.py`, is the same as in the deployed image.

Checks on that image: the project's image test (`scripts/test_worker_image.py --prod --baked`) gives 20 passes and 1 failure on the new image and exactly the same 20 passes and the same 1 failure on the deployed image. The failure is a stale expectation ("13 models, 26 files"; the image has 15 and 30 since `xseg_2`/`xseg_3` were added on 12-16) and is not caused by this feature. The test's list of allowed files now includes `count_faces.py`. The real-footage check of section 6 was repeated with the code **baked into this image** (nothing mounted but the data folder) and gave the same result, down to the byte size of the repaired file.

**Prepared (2026-12-18, nothing run):** the GPU test sheet and analysis tool are in `out/repair_gpu_test/` (`RUNSHEET.md`, `analyze_repair_render.py`, `COMMAND_K8_K13.md`); the analysis was tested on CPU stand-ins of the real 12-17 render.

**Built locally with `pad_after` (2026-12-18; pushed to GHCR the same day as `proud-nod-test-20261218b`, digest `sha256:3257c02612c7d9c66191c0f887067412af59359121815fc9ae47588bfa0e88c2`, endpoint NOT switched, never run on a GPU):** `mytrend-worker:sls-repair-2`, id `sha256:3257c02612c7d9c66191c0f887067412af59359121815fc9ae47588bfa0e88c2`, a thin layer on the deployed `proud-nod-test-20261216a` (`sls-many-1`) with the worker code, `verify_swap.py` and `count_faces.py`; it differs from the pushed `20261218a` only in `worker/core.py`, `worker/repair.py` and `worker/serverless.py`. All 45 files are byte-identical to the repo. Defaults inside it: repair off, `OUTPUT_REPAIR_PAD_AFTER` off, `RepairConfig.pad_after` 0; `OUTPUT_REPAIR_PAD_AFTER=1` is ignored unless `OUTPUT_REPAIR_FRAMES=1`. Real footage with the code baked in (nothing mounted): option off = byte-identical to the 12-17 repair, option on = identical to the earlier mounted-code run (`out/facefusion_quality_v12/baked/`). Project image test 20 PASS, 1 FAIL, the same one as the deployed image (stale 13-model expectation).

**Still needed:**
1. Switch the RunPod endpoint to `proud-nod-test-20261218a` (the endpoint still runs `proud-nod-test-20261216a`).
2. Set `OUTPUT_REPAIR_FRAMES=1` on the endpoint (the repair is off without it).
3. One real GPU render of `rk_sunset_hug` to confirm and to measure the added time, with its own cost and time cap.

Note: `infra/docker/Dockerfile.worker` and its `.dockerignore` also contain the new `count_faces.py` line (the from-scratch definition), but this image was built as a thin layer, so that Dockerfile line itself has not been built.

## 6. What was measured (all CPU, local, no GPU)

Real footage: the real GPU output of setting C, frames 165-205 (41 frames, 768x1344, 24 fps, tagged bt709/tv), the template window of the same frames, inside the worker image (**ffmpeg 6.1.1**, FaceFusion's own face finder on CPU). Folder: `out/facefusion_quality_v11/`.

| Check | Result |
|---|---|
| Frames judged bad | exactly **[7]** (= frame 172) |
| Method | interpolated (motion-compensated) |
| Time (CPU, three face counts + splice) | 50 s (first run 123 s while the test suite ran at the same time); on a GPU the counts are much faster |
| Frames in the file | 41 before and after |
| Size, frame rate, colour tags | unchanged: 768x1344, 24/1, matrix/primaries/transfer bt709, range tv |
| Faces on frame 172 | 1 before, **2 after**, at detector 0.15 and 0.35 (a separate run of the counter); the neighbouring frames are unchanged |
| The 40 untouched frames against the original | mean **50.7 dB** PSNR (worst 49.6 dB), SSIM 0.994 |
| Frame 172 against the earlier CPU test repair | 41 dB PSNR (the same neighbour-blend method, a different pipeline) |
| By eye | her face is clean at the kiss, his moustache stays on his own face; no ghosting (`sheet_frame172.png`) |

The tests: `worker/tests/test_repair.py`, 58 tests (planning, every decision with fakes, the real ffmpeg splice on a small synthetic video with audio and tags, the worker hook, the settings, the counter script's helpers). The whole worker suite also passed (1459 tests, 230 skipped as before).

### Two problems the measurements found and the code now handles

- **ffmpeg 9.1 colour conversion.** The raw frames going into the encoder carried no colour description while the output was tagged, so ffmpeg 9.1 converted the colours: every frame came out with a systematic error (39.5 dB PSNR against the source instead of 48.4 dB at the same file size). The raw input is now declared with the source's tags. ffmpeg 6.1.1 in the worker image did not show it, but the code is right on both.
- **ffmpeg 9.1 drops the primaries and transfer tags for libx264.** Only the matrix and the range survived when they were given as plain ffmpeg options. They are now also given to x264 directly, and the new file's tags are read back and must equal the source's.

## 7. Known limits and unknowns

- **GPU, measured once (2026-12-18, image `proud-nod-test-20261218a`, `OUTPUT_REPAIR_FRAMES=1`, one render of `rk_sunset_hug`):** the glitch at frame 172 reproduced and the repair fixed it (0 frames under 2 faces, only frame 172 changed, the other 244 at 51.3 dB, 245 frames, colour tags and audio kept; `out/repair_gpu_test/RUNSHEET.md` section 13). Execution time 104 s against about 73 s for the 12-17 job (about +31 s, a log-based baseline). Frame 173 keeps its dark lip mark: that needs `pad_after`, which is not in that image. Still UNKNOWN: the cost of a clean job, other templates and clips, and the `frame repair` log line was not captured.
- **GPU log line and cost (2026-12-18):** the worker logged `frame repair status=repaired frames=[172]`. The render cost $0.09 (balance $3.89 to $3.80). Worker-log timestamps give claimed-to-finished 100.7 s against 73.2 s on the 12-17 render without the repair (different workers), about +27.5 s as an upper bound for a repaired job.
- **Extra time on EVERY job when it is on.** A clean output still pays one counting pass over the whole video. Measured on CPU (6 cores, this PC, 768x1344): about **3.7 s start-up plus 0.94 s per frame** (41 frames: 41.3 s), so a 245-frame clip would need about 230 s on CPU. On a GPU the figure is **UNKNOWN** (it is expected to be much lower, but nobody has measured it), so the cost per job and the cold-start effect must be measured in the one real GPU render before the flag is left on. A job that has suspicious frames pays two more short runs (about 3.7 s each on CPU) plus the splice (about 3 s per 41 frames).
- **On the CPU provider a full 245-frame count would exceed the 150 s limit** of one counting run and the repair would end as `error: the face counter timed out` (the original output is kept and the job continues). Use `COUNT_FACES_PROVIDERS=cuda` (the default) in production.
- **UNKNOWN: the cause of frame 172.** The repair hides the symptom for isolated frames. Why the GPU render produced it (and the CPU render does not) is not known.
- **It does not fix the identity problem across the whole kiss.** The measured "her face is closer to his photo" effect on frames 165-185 is partly a face-overlap artefact of the measure and is not changed by this repair.
- **A repaired frame is a blend of its neighbours,** not a new swap: on fast motion it can be slightly soft. At 24 fps for a single frame this was not visible by eye on the measured frame.
- **One extra video generation** (crf 8, 50.7 dB against the source on real footage) happens only when a repair is made; a clean output is not touched at all.
- **Tested on one clip, one photo pair, one bad frame.**
- **`pad_after` changes a possibly good frame** (section 4b) and is not in the pushed image.
- Audio is copied, not re-timed; the picture is rebuilt at a constant frame rate from the source's own rate.
