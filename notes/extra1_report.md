# Extra1 evaluation report (private technical test), 2026-11-28

**PRIVATE TECHNICAL TEST ONLY.** Under the "Private Technical Evaluation Exception (extra1)" in `CLAUDE.md`. No consent from the people depicted was obtained, recorded or claimed. Nothing here is a licence or permission from the people depicted or from the owner of the target video (its origin and rights are unknown). The outputs must not be published, shared, used commercially, used as an endorsement or used to train anything. **The exception ends with delivery of this report** unless the owner renews it in writing.

## 1. Result in one paragraph
One Pod session ran the three approved operations (DETECT, Test A, Test B) with Config B. **Both swap videos were produced, downloaded, hash-verified and fully decoded without errors.** The project's checker (`extra1_verify.py`) nevertheless reports **FAIL on structure** for both: the outputs have **297 frames, the template 295**. All human-judgement items (identity, sunglasses, hand occlusion, blending) are **not yet reviewed**. No identity, endorsement or commercial claim is made.

## 2. Authorization trail and scope
| Item | Record |
|---|---|
| Exception | `CLAUDE.md`, approved by the owner 2026-11-27; assets and SHA-256 in `notes/extra1/authorization.json` |
| Session 6 gate | Owner statement 2026-11-28: "finished" as in `CLAUDE.md` satisfies it; the extra word "reviewed" in the record waived for this session only (dated waiver added to the record) |
| DETECT video | Owner approved one diagnostic overlay video; only A and B are the requested swap videos |
| Model download | Owner approved Method A (13 models, 1.68 GiB) provided all are verified by SHA-256 and CRC |
| Cost and run | Owner approved 25 minutes and $0.25 total (boot, upload, models, operations, download, Stop), stop-at-20-minutes rule, A40 at $0.59/hr; final "Execution approved." given after Pod `m6az24w5hku58z` was named |
| Pod | Started and stopped by the owner. Claude used no RunPod API |
| Scope kept | Exactly 2 swap renders + 1 DETECT; Config B only; no extra variants, previews or retries; inputs not modified (their SHA-256 values re-checked after the run: all match) |

Caveats: the execution approval did not state a Deploy time or the console price, so the clock was counted from the container start (stricter than the billing clock was thought to be), and **Claude did not see the console price**; $0.59/hr is the owner's stated rate.

## 3. Assets (exactly as authorized)
| Role | Path | SHA-256 (start) |
|---|---|---|
| Target video | `templates/source/deseart_car_sample.mp4` (716x1274, 30 fps, 295 frames, 9.833 s video, AAC stereo audio 9.899 s) | `48e5f678...` (matches record) |
| Image A | `selfies/img_rohit.jpg` | `0abde6a4...` (matches record) |
| Image B | `selfies/img_Virat_Kohli.jpg` | `00798ba8...` (matches record) |

## 4. Environment
Pod `m6az24w5hku58z` (name `vicious_peach_canidae-migration`), A40, driver 595.112.07, the private GHCR image (FaceFusion pinned commit `decc6c9d8f8e014878624452c6e8fe208726b4ec`, CUDA 13.2, 30 GB container disk). The read-only identity check passed before anything was uploaded. Container start 05:31:31 UTC (from the Pod). The Pod was named a "migration"; the image and links were verified present, not assumed.

## 5. What was run (exact flags in `notes/extra1_logs/cmd_*.txt`)
- Upload: `extra1_upload.ps1` (authorization gate, identity check, 3 assets and 5 scripts, SHA-256 verified on the Pod).
- Models: Method A `fetch_models.sh` with the PC manifests, then an independent `sha256sum -c` (13 OK) and a CRC check (13 OK); 13 files. FaceFusion downloaded no model itself (`models_downloaded_this_session.txt` is empty).
- `extra1_batch.sh` on the Pod: DETECT, then A, then B, with per-operation timeouts 420 s / 240 s. Final token: `EXTRA1_BATCH_SUCCESS ops_succeeded=3 of 3`.
- DETECT: `--processors face_debugger --face-debugger-items bounding-box face-landmark-5 --face-selector-mode many --execution-providers cuda --output-video-encoder libx264 --output-video-quality 80`.
- A and B (Config B): `--processors face_swapper face_enhancer --face-swapper-model hyperswap_1a_256 --face-enhancer-model gfpgan_1.4 --face-enhancer-blend 80 --face-selector-mode one --execution-providers cuda --output-video-encoder libx264 --output-video-quality 90`.
- Download: `extra1_download.ps1` (new folders only, hash-verified), then `extra1_verify.py`, then ffmpeg full decodes on the PC.

## 6. Outputs (local, git-ignored `out/`)
| Video | File | Bytes | SHA-256 |
|---|---|---|---|
| A | `out/extra1/PRIVATE_TEST_ONLY_A_img_rohit_on_deseart_car_sample.mp4` | 24,160,186 | `705fe95b...e188d` |
| B | `out/extra1/PRIVATE_TEST_ONLY_B_img_Virat_Kohli_on_deseart_car_sample.mp4` | 23,425,338 | `3d2f2094...34f8f` |
| DETECT (diagnostic overlay, not a swap) | `out/extra1/PRIVATE_TEST_ONLY_detect_deseart_car_sample.mp4` | 12,209,930 | `e4d60650...b7d8d` |

All three: 716x1274, 30 fps, H.264, 9.900 s, 297 frames, FLAC stereo 48 kHz. Local SHA-256 equals the Pod's list. Each decodes end to end with `ffmpeg -f null` and no errors.

## 7. Objective findings
**Passed (checker, A and B):** every detected face frame was swapped (0 unswapped of 297); no frame without a face was changed; audio stream present; audio duration 9.900 s; loudness equals the template (-14.3 LUFS); audio timing shift 0.0 ms; waveform correlation 1.0000. The face map from DETECT (`notes/extra1/face_map.json`, written by the checker) found a face in every frame of the 297-frame output.

**Failed (checker, A and B), reported as found:**
1. **Frame count 297 vs 295 (timing/structure).** Output frames 295 and 296 are identical to each other, so each video ends with a held frame of about 67 ms. This fits the template's video stream being shorter than its audio (9.833 s vs 9.899 s), i.e. the video was extended to the audio length. That explanation fits the evidence but was not tested directly (no extra renders were allowed).
2. **Cuts:** the checker sees an extra "cut" at frame 295 (the held frame).
3. **Audio/video click sync:** FAIL (1,933 ms). That test was written for the synthetic template with generated clicks; for this real clip it is **not meaningful**, so it is neither a pass nor evidence of a sync fault. Audio and video were not checked for lip sync.
4. **Audio codec:** re-encoded from AAC to FLAC (content intact per the passed audio checks).

Overall checker verdict for A and B: **FAIL (objective checks only)**.

## 8. Not evaluated (needs human review, not done by Claude)
Identity preservation, sunglasses handling, hand occlusion, face blending and artifacts, whether the face looks right frame by frame. These are the evaluation questions in the exception; they remain **open**. FaceFusion's content analyser was not disabled (no flag for it in the commands), but no log line confirms it ran, so that is not asserted either.

## 9. Runtime and GPU (measured on the Pod, A40)
| Operation | Wall s | Logged processing s | GPU memory peak | GPU util peak |
|---|---|---|---|---|
| DETECT | 27.4 | 23.71 | 4,437 MiB | 61% |
| A | 41.7 | 34.31 | 8,345 MiB | 99% |
| B | 41.3 | 33.79 | 8,749 MiB | 98% |

## 10. Timeline (UTC, 2026-11-28) and cost
- 05:31:31 container start; 05:33:22 first read-only check (uptime 111 s); 05:33:30 to 05:34:35 upload and gates; 05:34:43 to 05:35:16 model fetch and verification; 05:35:26 to 05:37:17 batch; 05:37:38 to 05:38:33 download; 05:38:44 last Pod read (uptime 433 s = 7.2 min, 0 GPU processes).
- **Processing-only cost at $0.59/hr:** DETECT $0.0039, A $0.0056, B $0.0055; total about $0.015; A and B average about $0.0056 per video.
- **Allocated Pod cost:** at least 7.2 minutes = about **$0.071** (container uptime at my last read). The **Stop time and the billed amount were not provided**, so the final allocated cost, the allocated average per successful video (at least about $0.036 over the 2 swap videos) and the image-pull time are **not known** and are not invented here. Upper bound under the approval: 25 minutes = $0.246. Please check the billing page and record the actual Stop time.
- Estimate vs actual: estimated 6 to 10 minutes and $0.06 to $0.10; observed at least 7.2 minutes.

## 11. Privacy and handling
- The three assets went only to the approved Pod over SSH; the Pod's container disk is erased on Stop (as RunPod's page states). The owner reports the Pod stopped; Claude cannot verify that or that no copies remain (no API, no connection after Stop).
- Outputs and logs are local only (`out/extra1/`, `notes/extra1_logs/`), git-ignored (`out/*`); `notes/extra1_logs/` and `notes/extra1/face_map.json` contain no images. Nothing was uploaded to any other service or published. Nothing was committed.
- The accidental-upload lesson from Phase 3 did not recur: only the three authorized assets and the scripts were sent, after the authorization gate.

## 12. Deviations and open points
1. Approval text lacked Deploy time and console price (clock counted from container start; price not seen by Claude).
2. The Pod was named "migration"; verified as running our image before use.
3. A third video (DETECT overlay) exists by approval.
4. Final cost, Stop time and image-pull time: not recorded (see section 10).
5. `notes/extra1/authorization.json` still says `status: "RECORDED ONLY. Nothing has been run."` That text is now outdated; it was left unchanged pending the owner's go-ahead.
6. Session 6's A/B ratings remain pending (unchanged); this report does not depend on them.

## 13. Files
`out/extra1/` (3 videos), `notes/extra1_logs/` (all Pod logs, metrics, command lines, model manifests, checksums), `notes/extra1/face_map.json` (new, from the checker), this report. Scripts used: `scripts/extra1_upload.ps1`, `scripts/pod_experiments/extra1_batch.sh`, `run_extra1.sh`, `scripts/extra1_download.ps1`, `scripts/extra1_verify.py`, `scripts/consent_validate.py` (gate).

## 14. Status of the exception
Delivered with this report, therefore **the extra1 exception has ended** (`CLAUDE.md`). Any further run on these three assets needs a new written owner decision and a new cost approval. The "No celebrity likeness" rule remains fully in force for the product.

## 15. Addendum: owner's review feedback (2026-11-28, after delivery)
The owner viewed the videos and said (qualitative, no numeric ratings): the video quality as a whole is appreciated; **the face-swap quality is not at par; face sharpness is not up to the mark; and the hairstyle should be inspired by the source photo** (the swap currently leaves the dancer's own hair). This closes the "open" human-review items only in part: sharpness and hair are judged unsatisfactory; identity, sunglasses, hand occlusion and blending were not separately reported. Context for the follow-up (not tested on these assets): FaceFusion 3.9.2's face mask regions are skin, eyebrows, eyes, glasses, nose, mouth and lips, with no hair region, so hair is never transferred by the current pipeline; the two source images are small files (28,501 and 113,936 bytes), which suggests low-resolution sources (inferred from file size only; the images were not opened for this). This addendum does not reopen the exception.
