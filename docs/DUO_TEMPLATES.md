# Two-person ("duo") templates: two source photos on one template (2026-12-01)

Status: **built and tested locally** (fakes only). **NOT verified on a real FaceFusion run**: whether FaceFusion's reference-face tracking really keeps each dancer separate through a real video is the open question (section 5). Owner decision (2026-12-01): "two different people", i.e. the template has two dancers and photo 1 goes on one, photo 2 on the other.

## 1. How it works

FaceFusion 3.9.2's headless command takes several source paths but **merges them into ONE identity**, and it has no per-face source mapping. So a duo job is **two passes**, one per dancer, chained:

1. Pass 1: photo 1 onto dancer 1 of the **template**, written to an intermediate video.
2. Pass 2: photo 2 onto dancer 2 of that **intermediate** video, written as the final output.

Each pass is the normal one-person command (swapper only, same model, mask, encoder and quality) with only the face selection changed from `--face-selector-mode one --face-selector-order large-small` to FaceFusion's **reference-face tracking**:
`--face-selector-mode reference --face-selector-order <order> --reference-face-position <n> --reference-frame-number <frame> --reference-face-distance <d>`.
The faces of the reference frame are ordered (default left to right), the one at `position` becomes the reference, and faces similar to it (within `distance`, default 0.3) are swapped in every frame, so the dancer is followed even when the two cross. Everything else, including the one-person command, is unchanged (the existing tests pin it byte for byte).

## 2. What changed

| Part | Change |
|---|---|
| Template registry (`templates.json` / `templates/registry.json`) | optional `"faces": 2` and optional `"face_slots": [{order, position, reference_frame, distance}, {...}]`. A duo without slots gets left dancer = photo 1 (position 0), right dancer = photo 2 (position 1). Anything else is refused at load (bad order, position outside 0 to 9, extra keys, not exactly two slots, two identical slots, slots on a one-person template, `faces` other than 1 or 2). |
| Submission (`JobService.submit`) | a duo needs a second photo AND a second explicit 18+ confirmation (`age_confirmed_2` literally `true`: every person whose face is used must be an adult); a one-person template refuses a second photo; the two photos must differ (`SAME_PHOTO`); the pair's idempotency key includes both hashes and their order (swapping the photos swaps the dancers, so it is a different job). |
| Storage keys | the second photo is `uploads/<job id>_2.<jpg or png>` (the key rule accepts exactly this and nothing wider). |
| Job record | new nullable `input_key_2` (SQLite: added automatically to an old file; Postgres: `infra/sql/006_duo.sql`, apply it BEFORE a worker with this feature). |
| Worker | downloads, validates (size, type, dimensions) and decode-checks BOTH photos before any GPU time; refuses a row whose photo count does not match its template; passes both to the runner; deletes both photos after a finished job. |
| Runner | `build_duo_commands`, two passes with one shared time limit, one GPU sampler, processing seconds summed, the intermediate video always removed, a shutdown in pass 2 requeues the job; a missing face in photo 1 is `NO_FACE`, in photo 2 the new `NO_FACE_2` ("...in the second photo"). |
| Janitor | reports and deletes both photos: a queued duo's second photo is never swept as an orphan (also across workers on Postgres), a terminal duo loses both. |
| Test-only bootstrap | refuses a two-person template (it carries one photo). |

## 3. Cost and time

Two passes: about twice the GPU time of a one-person render. From the 2026-12-01 quick session (A40, 9.3 s clip, swapper only, box mask) one pass took 32.6 s of processing, so a duo is roughly 65 s: about $0.011 of processing at $0.59/h (estimate). The pass 1 output is re-encoded once more in pass 2, so expect slightly more video generation loss than a one-person render (unmeasured). The default job timeout (240 s) leaves room.

## 4. Privacy and the 18+ rule

Both photos are personal data of two people: both must be adults and both confirmations are required (the worker does not check age; the submission does, and the PC-side image gate still decides which image files may be uploaded at all, per image). Both photos are deleted after the job and by the janitor (and by the storage lifecycle rule as the backstop), exactly like the first. No face data is logged.

## 5. NOT proven yet (needs one real Pod run, owner approval and a cost cap)

- That reference tracking keeps the two dancers apart through a real clip, including when they cross, turn away or overlap (the default distance 0.3 may need tuning per template, hence the per-slot settings).
- That pass 2 selects the right dancer after pass 1 changed the first one (the ordering uses the faces of the reference frame of the intermediate video).
- The size of the second re-encode's quality loss, and the real two-pass processing time.
- The machine checker (`verify_swap.py`) counts a frame as swapped if a face changed; it cannot yet tell "both dancers swapped" from "one swapped". A duo-aware check is a later improvement.
- Not built: the app side (choosing who is person 1 and 2, a template preview with labels, the second 18+ checkbox), the Pod-side scripts for a duo test, any change to the Serverless handler or the bootstrap for two photos.

## 6. The Pod-side duo test (built 2026-12-01, NOT RUN; no Pod was started)

Run id **D1** in `scripts/pod_experiments/run_movie.sh` and `movie_batch.sh`, upload with `scripts/quick_upload.ps1 -SelfiePath2 <second image>`. The Pod commands use the same face-selection flags as `worker/runner.py` (checked by comparing the two).

- **Upload (PC):** `.\scripts\quick_upload.ps1 -ApprovedPodId <id> -PodHost <host> -PodPort <port> -SelfiePath selfies\consent\P00X_a.jpg -SelfiePath2 selfies\consent\P00Y_b.jpg -TemplatePath <duo clip>.mp4`. Each image passes the consent preflight ALONE (both must be allowed in CLAUDE.md with the 18+ confirmation, or nothing is sent), the two must be different files with different bytes, the Pod id is checked first, 12 files are sent and each is verified by SHA-256.
- **Run (Pod):** the upload script prints the exact command: `EXPECTED_POD_ID=<id> SELFIE=<photo 1> SELFIE2=<photo 2> RUNS="D1" QUICK_TEMPLATE=<clip> QUICK_OCC=0 NO_NEW_RUN_AFTER_S=1080 HARD_STOP_S=1200 DEPLOY_EPOCH=<...> nohup bash /workspace/lab/movie_batch.sh ...`. Photo 1 goes on the LEFT dancer and photo 2 on the RIGHT one by default. Optional: `DUO_ORDER1/2` (left-right, right-left, top-bottom, ...), `DUO_POS1/2` (default 0 and 1), `DUO_FRAME` (reference frame, default 0), `DUO_DIST` (default 0.3).
- **What it does:** pass 1 (photo 1 onto slot 1 of the template) writes `out_movie/pass1/D1_<photo 1 stem>_pass1.mp4` (kept on the Pod for diagnosis; it contains a face, so it is not downloaded by default), pass 2 (photo 2 onto that video, slot 2) writes `out_movie/D1_<photo 1 stem>.mp4`. One time limit covers both passes. A failure or timeout renames the outputs to `*.partial` and stops; the metrics row (same 13 columns) names both photos and its processing seconds are the sum of both passes.
- **Guards:** refuses identical photos, a missing or changed second photo (SHA-256 record), an old intermediate file, same slot for both dancers, a stray second photo on a one-person run. Never overwrites, deletes or downloads anything.
- **Tests:** 117 checks in `scripts/tests/test_movie_pod.sh` (26 new for D1; 10 mutants of the new logic were all caught) and 55 in `scripts/tests/test_quick_ps.ps1` (16 new). Backups of the five changed files before this work: `notes/backup_before_duo_podpath/`.

### What a real run needs from the owner
A duo clip with two clear, ideally front-facing dancers at the reference frame; two photos of two different adults, each with the owner's written adult statement and permission (the allowlist is EXPIRED, so each image needs an activation line); the Pod and a cost cap. The owner starts and stops the Pod. Expected cost: one duo render is about 65 s of GPU, so a session is dominated by setup (about $0.25 cap as in the quick test is plenty; to be agreed before starting).

### Still missing
A duo-aware machine check (`verify_swap.py` cannot tell one swapped dancer from two; the first judgement is by eye plus the pass 1 video), and the Serverless side of the test.

## 7. Side-face (turned) duo templates: measured on CPU, 2026-12-10

Owner report: the video quality of a duo whose faces are turned to the side was not up to the mark. No GPU render of such a template exists (the real GPU duo runs were front-facing clips), so this was investigated on CPU with the project's own detector and recogniser. No photo, no Pod, no upload, no spend.

### 7.1 What was measured

Tool: `scripts/duo_face_tune.py` (read-only, CPU, run with `.venv_identity`). It replays FaceFusion 3.9.2's selection, read from its source (`face_selector.py`, `program.py`): in reference mode a face is swapped only when the detector finds it (score above 0.5) AND `(1 - cosine) / 2` of its ArcFace embedding to the reference face is below `--reference-face-distance` (default 0.3); the face tracker is off by default. 60 frames per template, 8 duo templates. "kept" = share of the frames where the pass picks the right person's face; "wrong swaps" = share of the frames where it also picks the OTHER person's face. Who is who comes from tracking (box position + embedding continuity): a proxy, not ground truth. Numbers are `person 0 (left) / person 1 (right)`.

| template | turned faces | defaults: right face kept (person 0 / person 1) | defaults: wrong swaps | recommended | recommended: kept | recommended: wrong swaps |
|---|---|---|---|---|---|---|
| almost_kiss_rain | 84% | 100% / 32% | 0% / 0% | position (left, right) | 100% / 100% | 0% / 0% |
| first_dance_kiss | 100% | 58% / 80% | 0% / 3% | position (left, right) | 100% / 100% | 0% / 0% |
| picnic_cheek_kiss | 100% | 98% / 100% | 0% / 0% | keep defaults | 98% / 100% | 0% / 0% |
| slow_dance_kiss | 96% | 97% / 50% | 5% / 0% | position (left, right) | 100% / 100% | 0% / 0% |
| sunset_hug_kiss | 62% | 82% / 95% | 0% / 7% | reference, frame 169, distance 0.25 | 92% / 95% | 0% / 3% |
| umbrella_kiss | 78% | 53% / 100% | 0% / 2% | reference, frame 94, distance 0.35 | 70% / 100% | 0% / 7% |
| couch_talk | 0% | 100% / 100% | 0% / 0% | keep defaults | 100% / 100% | 0% / 0% |
| car_duo | 18% | 100% / 100% | 0% / 0% | keep defaults | 100% / 100% | 0% / 0% |

Findings:

- The front-facing clips that rendered well on the GPU (couch talk, car) score 100 % on the defaults: the tool agrees with what was seen.
- On the profile / kiss templates the defaults miss a person's face in many frames (up to two thirds for one person). Cause: a face that turns away from the reference frame moves its embedding out of the 0.3 distance, so FaceFusion leaves the ORIGINAL face in that frame (the real face "flashes back").
- NOT the cause (measured): the detector score (0.5 -> 0.3 changed one person of one template by +5 points); re-encoding (a second encode at the project's quality 90 differs from a single encode by 57 dB PSNR, far below anything visible, so a lossless intermediate is not worth its 2.8x file size); the number of passes.
- CORRECTION of the earlier advice "raise the distance to about 0.5": on FaceFusion's scale 0.5 is the distance of two unrelated faces, so such a distance would swap BOTH people in every pass. Useful distances are 0.25 to 0.35 and the room between "my own turned face" and "the other person" is small on some clips (slow_dance_kiss: person 1's own face reaches 0.27 at the 95th percentile while the other person starts at 0.26).
- Selecting the person by POSITION (leftmost / rightmost face, no embedding, FaceFusion `--face-selector-mode one`) reached 100 % / 100 % with 0 % wrong swaps on four of the six profile templates. Its weakness: when a face is hidden for some frames it picks the other person in those frames (sunset_hug 5 % wrong, umbrella 15 % wrong), so there tuned reference slots score better, but only modestly (umbrella still keeps one person in 70 % of the frames). The tool chooses per template: position for three, tuned reference for two, defaults for the one that already works (and for the two front-facing clips).

### 7.2 What changed in the code (all opt-in: a template without the new settings renders exactly as before)

- `scripts/duo_face_tune.py` (new, tests in `scripts/tests/test_duo_pose_and_tune.py`): measures a duo template and RECOMMENDS keep-the-defaults, tuned reference slots or position slots, with the `face_slots` JSON to paste into the template's registry entry.
- `FaceSlot.mode` (`worker/config.py`): `"reference"` (default, unchanged) or `"position"` (`--face-selector-mode one --face-selector-order <order>`; no reference frame and no distance, so the slot must leave `position`, `reference_frame` and `distance` out). Registry example: `"face_slots": [{"mode": "position", "order": "left-right"}, {"mode": "position", "order": "right-left"}]` (pass 1 = the leftmost face = photo 1, pass 2 = the rightmost = photo 2). Tests: `worker/tests/test_duo_slot_mode.py`.
- Slot distance rule: FaceFusion 3.9.2 only accepts multiples of 0.05 for `--reference-face-distance` (`facefusion/choices.py`); any other value (0.33) made the Pod render fail. The registry now refuses it at load.
- Catalogue probe (`scripts/catalogue_probe.py`): two-person templates get an ADVISORY `duo_pose` check (status `warn`, never `fail`, `faces` unchanged): half or more of the faces turned away. Calibrated on the same clips: couch 0 %, car 18 %, the six profile clips 62 to 100 %.

### 7.3 How to use it

```
.venv_identity\Scripts\python.exe -I scripts/duo_face_tune.py NAME=path\to\duo_template.mp4
```
Paste the printed `face_slots` into that template's registry entry (the tool never edits a registry). Nothing was changed in any registry or catalogue by this work.

### 7.4 NOT verified (needs one paid GPU run, owner approval, rate and cost cap, and a duo consent activation for the two photos)

- That the recommended settings LOOK better on a real render. The numbers above measure only which face FaceFusion would select, with a numpy re-implementation of its detector and recogniser (small numeric differences are possible, the real pipeline refines landmarks with a second model) and a tracked identity as the truth.
- The mask (`box` versus `occlusion`) for turned faces and hand / hair across the face: needs eyes on a render. A face enhancer for duo (today solo only) was not added.
- Position mode in pass 2 when the first person's already swapped face is the only one found in a frame (it would put the second photo on it); counted as a wrong swap by the tool, not seen on a GPU.
- The Pod-side script `run_movie.sh` run D1 only knows reference mode; a position-mode test goes through the worker path (`scripts/duo_worker_job.py` / the RemotePodRunner), which reads the slots from the registry.
