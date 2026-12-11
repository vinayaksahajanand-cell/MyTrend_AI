# Phase 1: HUG quality comparison (mask and enhancer), runsheet (2026-12-11)

Scope set by the owner: existing worker image `proud-nod-test-20261214` only; the original HUG video and the SAME two source photos (same left/right order) for every run; three GPU jobs at most
(A, B, C below); no change to the RunPod endpoint settings or spending limits; no extra job and no worker rebuild without the owner's approval. The owner clicks Generate. Claude does not use the RunPod key.

## 0. Deploy (coworker, on the server)
1. Pull `origin/main` (commit bb56fdb or later), rebuild and restart the API the way the server is normally deployed.
2. Check the new routes exist (expect 401, NOT 404 "no such route"):
   `curl -i -X POST http://139.59.41.68/v1/admin/templates/hug/render-settings -H "Content-Type: application/json" -d "{}"`  and the same for `.../face-selection`.
3. Do NOT set `ADMIN_WORKER_FACE_SLOT_MODE=1` yet. Set it only before run C, and only after step 4 below confirms the endpoint runs `proud-nod-test-20261214`.
4. RunPod console (read only): endpoint image tag is `proud-nod-test-20261214`, rollout bar at 100%, 0 requests in queue, nothing running. Write down the balance now: $______.

## 1. Runs (same template HUG, same two photos, same order, same tickboxes, one Generate click each)
Admin page (`#/prod-admin`, owner token) -> HUG row -> Render settings -> choose -> Save -> "Publish again" -> wait for "Published". Then create the job in the app.

| Run | Render settings | Face enhancer |
|---|---|---|
| A baseline | Mask: Box, nothing else set | off |
| B | Mask: Occlusion, nothing else set | off |
| C (only after confirming `ADMIN_WORKER_FACE_SLOT_MODE=1`) | the better of A and B | on, strength 80 (GFPGAN 1.4) |

Leave blur, padding and detector score EMPTY: the pushed image ignores them (they need a rebuilt worker, Phase 2).

## 2. Record per run (RunPod console, endpoint, Requests and Logs tabs)
| Run | job id | request id | delay time | execution time | worker up (first log line to `shutdown requested`) | cost = worker seconds x $0.00034 | state / failure code |
|---|---|---|---|---|---|---|---|
| A | | | | | | | |
| B | | | | | | | |
| C | | | | | | | |

After each run: confirm the worker went idle and shut down (Workers tab), and that no queued request is left. Actual cost = the balance drop in the console (before minus after); the formula above is only an estimate.
Stop after C. A failed run is NOT retried without approval.

## 3. Outputs
Download each result from the app and save as `out/hug_quality/A_box.mp4`, `B_occlusion.mp4`, `C_enhancer.mp4` (the folder is git-ignored). Claude then cuts the same frames from all three and builds one side-by-side sheet.
Look at: (1) the woman's profile, (2) the see-through patch near the cheek and nose, (3) the man's partly hidden face, (4) hands and arm over the body, (5) skin texture (is it smoothed out?), (6) flicker between frames.

## 4. Consent
Both people shown in the photos must be adults and have agreed. This clip contains a cheek kiss, so each must have agreed to that kind of video. Private test only: no sharing, no publishing, no training.
