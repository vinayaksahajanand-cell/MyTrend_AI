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
