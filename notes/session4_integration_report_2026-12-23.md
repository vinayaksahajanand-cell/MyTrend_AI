# Session 4: production integration report (API request to final MP4)

Date: 2026-12-23. Read-only inspection. No code, setting, worker, GPU, Pod, upload, deploy, commit or spend. Sessions 1, 2 and 3 were not touched.
Labels: **VERIFIED** = I read the code in this session. **RECORD** = taken from a project note or owner statement, not re-checked. **UNKNOWN** = nobody has measured or can read it from here.
**Revised later on 2026-12-23** to follow (a) the Benchmark v1 labels reconciled at the owner's request (`rk_raining` and `rk_sunset_hug` now NEEDS WORK; totals PASS 0 / NEEDS WORK 5 / FAIL 14 / NOT TESTED 20; `.worktrees/gpu-optimization/quality_benchmarks/BASELINE_RESULTS/v1.0_2026-12-23_reconciliation/RECONCILIATION_REPORT.md`) and (b) Session 3's own-person-matte result (NO-GO on CPU). `rk_sunset_hug` stays in Tier D2 with its defect stated, by the owner's decision of 2026-12-23. Changed: sections 2, 4, 6, 7, 8 and 11; nothing else. The statement above that Sessions 1, 2 and 3 were not touched describes this inspection; the label reconciliation edited Session 2's benchmark records at the owner's request, and this report only reads them. The tier list is in `notes/template_tier_proposal_2026-12-23.md`.

## 1. Current end-to-end pipeline

```
Frontend / partner app
  -> POST /v1/jobs  (or /v1/generate, /v1/categories/{id}/generate)       web/lib/service.ts  submitJob            VERIFIED
       checks: 18+ flag, template in catalog, photo(s) valid, SAME_PHOTO rule, consent wording, idempotency key
       writes: photo(s) -> object storage  uploads/<job>.<ext>  (DigitalOcean Spaces, S3-generic)
               one row  -> Postgres jobs table, state = queued
  -> Dispatcher (pm2 "mytrend-dispatcher" on the VPS)                     scripts/dispatcher.py, worker/dispatch.py  RECORD (RELEASE_PIPELINE s.2)
       sends {"input":{"job_id"}} to the RunPod Serverless /run; waits 240 s before a re-send; max 4 events per job
  -> RunPod Serverless worker  (image ghcr.io/.../mytrend-worker:<tag>)    worker/serverless.py handler, worker/core.py  VERIFIED
       model preflight -> claim job (lease + heartbeat) -> template hash check -> fetch photo(s) -> re-validate + decode check
       -> consent check -> RUNNER -> [optional one-frame repair] -> output check -> label/provenance finalize -> upload outputs/<job>.mp4 -> complete
  -> RUNNER = FaceFusion 3.9.2 (pinned commit decc6c9d), command built in worker/runner.py                              VERIFIED
       solo: ONE pass.   duo: TWO chained passes (photo 1 on slot 1 of the template -> intermediate video -> photo 2 on slot 2 of that video)
       fixed: face_swapper only, hyperswap_1a_256, pixel boost 512x512, cuda, libx264 quality 90
       per template (from the registry): mask box|occlusion|region|occlusion_many, detector_score, mask_blur, mask_padding,
                                          face slots (reference or left/right position), enhancer gfpgan_1.4 (solo), segments (parts), contact
  -> Finalizer (worker/provenance.py, "Option B")                         RECORD (STATUS 2026-12-01/02)
       AI label is baked into the TEMPLATE once; per job only a metadata remux (video stream copied) + audio re-encoded to AAC; label region verified
  -> API: GET /v1/jobs/{id}  ->  GET /v1/jobs/{id}/video  (signed link, retention, delete routes)                     VERIFIED (service.ts)
```

Templates reach the worker through the **registry**: owner Publish in the admin (`web/lib/admin_publish.ts`) bakes the label, uploads `templates/<file>.mp4` and then `templates/registry.json` to the bucket; the worker reads that registry (lazy fetch: only the template a job needs). VERIFIED (admin_publish.ts, template_sync notes).

## 2. What already works (evidence in brackets)

| Component | State |
|---|---|
| API (submit, status, history, video link, delete, retention), auth, user isolation, solo + duo upload | built and tested; live on the VPS (pm2 + nginx) [RECORD] |
| Job store + dispatch recovery (leases, fencing, retries, max 4 events, DISPATCH_FAILED) | built, tested on Postgres [STATUS 2026-12-01]; live dispatcher fixed to 240 s, then real jobs sent once [RECORD] |
| Worker core, model preflight, photo deletion, cost log, shutdown handling | tested; real GPU runs since 2026-11-30 (Gate 2A, Pod runs, Serverless) |
| Solo swap (one pass) | repeatedly rendered on real GPUs, 20 to 50 s per clip, checker passes |
| Two-person swap on clips WITHOUT face contact (e.g. `duo_couch_talk_1`) | real GPU render passed per-face check [STATUS 2026-12-03] |
| `rk_sunset_hug` kiss with position + detector score | best contact result so far, **not clean**: four real GPU renders; setting C cut about 15 bad frames to 1 (frame 172); no human rating; benchmark label NEEDS WORK [RECORD, reconciliation report] |
| One-frame repair (`worker/repair.py`) | proven once on a real GPU (frame 172, 2026-12-18; a faint mark remains on 172/173 by AI review of thumbnails); in `release/stable` and in the deployed image; whether it is switched ON is UNKNOWN |
| Lazy template fetch | cold start about 123 s -> about 17 to 19 s (two real requests); sync 110 s -> 1.1 s [Session 2 benchmark] |
| Per-template render settings via admin + registry (mask, score, slots, many-mask, segments, contact) | exist; the safe "try on one template" channel |
| Release tooling: `release/stable`, gate `scripts/release/release_check.py` R1-R9, `FEATURE_FLAGS.md`, build script with the three stages | exists [RELEASE_PIPELINE.md; build-script merge 9a2e749] |
| Deployed image | `proud-nod-test-20261223a` (digest `d1acd0f4...`, built from `release/stable` 7585b27) [RECORD, owner screenshot; audit] |

## 3. Preserving clothing, body, hair, movement, background and audio

| Item | How it is preserved today | Weak point |
|---|---|---|
| Body, clothes, background, camera | FaceFusion pastes only the swapped face crop through the mask; every other pixel is the decoded template frame (VERIFIED, runner.py) | each pass re-encodes the whole video (solo 1x, duo 2x, parts path 3x at crf 12); measured loss small (57 dB PSNR after a second encode) |
| Hair | template hair stays (the swap is inner-face only); `occlusion` mask keeps hands/hair strands in front of the face | **hybrid identity**: hair, head shape and beard mass stay the template person's. This is Engine A's ceiling, not a bug. Replacing hair needs a different engine (Session 3: Wan, JoyAI, GHOST 2.0 are NO-GO or unproven for video/duo) |
| Movement / timing | frame by frame, frame count and fps checked against the registry; finalizer cuts to the exact template length | no temporal model, so flicker and on/off swaps at detector gaps (3.8 to 10.7 % of frames on one clip) |
| Audio | FaceFusion restores the template audio; finalizer re-encodes only audio to AAC, video copied (RECORD) | UNKNOWN how many live templates carry audio: several local test clips are silent; the real `rk_raining` output has AAC |
| AI label | baked in the template, region compared with the template after the job (a changed label fails the job) | none seen |

## 4. Main blockers to the desired MP4 quality (ranked)

1. **Two-person contact scenes (kiss, hug, overlap) swap the wrong person or paste the partner's features.** Examples: `rk_raining` frames 96 to 156 show male stubble on her face with 2 faces detected; `rk_we_one` / `rk_london_kiss` swap the wrong person at the kiss. **The production output check cannot see this** (it counts faces and unswapped frames, and all 245 frames had 2 faces), so a bad video is delivered as a success. Root cause found by Session 3 (CPU, one clip): the xseg occlusion mask keeps her face and drops his, so pass 1 paints the partner. Session 3's own-person-matte prototype (CPU, 71 frames) removes the contamination but is **NO-GO under its own criteria** (his swap too weak on 25 frames, flicker ratio 1.25, matte overlap): **no fix exists yet.** Already rejected, do not repeat: partner blanking/fill (NO-GO), contact pack (costs identity), smoothing/blend/tracker (Phase 3 NO-GO), crop geometry alone (Stage 2: cures wrong-person paste, does not deliver the swap).
2. **Deep-profile faces cannot be drawn by the one swapper in the image** (`hyperswap_1a_256` paints a frontal face on a profile head; Stage 2 manual-crop control: 0 of 15 clean). A swapper/pose limit, so settings alone will not fix it. Options are template choice or a different swapper (needs a model download approval).
3. **Template quality, not only engine quality.** Benchmark v1 (labels reconciled 2026-12-23 with the few real GPU renders): of 39 distinct templates, PASS 0 / NEEDS WORK 5 / FAIL 14 / NOT TESTED 20; no template has been measured against the premium targets on a GPU, and no named human has rated any output. Real footage defects (dark shot, wall-mural face, glitch frames) are in the catalogue.
4. **Solo softness on large faces** (first real solo: detail ratio 0.88; face 389 px vs the 256 px swapper). A per-template enhancer exists (`gfpgan_1.4`) but a GPU test of its effect is not in the record: UNKNOWN.
5. **Hand over face with motion blur** leaks the paint; the `many` mask helps only blurred hands (narrow conditional GO).
6. **No quality signal per job and no visibility of live settings.** The endpoint's repair flags and image tag cannot be read from `health`; nothing tells us after the fact which jobs look wrong.

## 5. Bottlenecks: time and cost

| Item | Measured |
|---|---|
| Cold start | eager 123 s -> lazy about 17 to 19 s (done) |
| Duplicate requests | fixed by `DISPATCH_BASE_DELAY_S=240` |
| Solo render, warm, 300 frames 1080p | about 40 s execution; occlusion about 2.6x (xseg cost about 71 s per 300 frames, Pod test); duo about 2x (two passes) |
| Pixel boost 512 | +9.8 % processing, kept |
| Cost per warm solo | about $0.03 to 0.04 (ESTIMATE); eager cold render about $0.08 (billed); rate $0.00034/s |
| UNKNOWN | occlusion GPU time on the endpoint, 720p vs 1080p cost, repair extra time, duo cost, 24 GB pool speed |
| Retry exposure | 2 claims per job, 4 events per job, so a failing template can cost several full renders |

## 6. Exact production integration points

| # | Point | What goes through it | Risk |
|---|---|---|---|
| 1 | **Registry entry** (admin Publish -> `templates/registry.json`; parsed in `worker/templates.py`, rendered in `worker/runner.py`) | every per-template setting; no image change when the worker already knows the key | an old worker refuses the WHOLE registry on one unknown key |
| 2 | **API flags** `ADMIN_WORKER_FACE_SLOT_MODE / SEGMENTS / MANY_MASK / CONTACT` on the VPS | allow Publish to write a new setting | switch ON only after the endpoint runs an image that knows it (FEATURE_FLAGS rule) |
| 3 | **`worker/core.py::_process_claimed`**, between `runner.run` and `checker.check` | the repair hook already sits here; any new post-render step or quality gate belongs here | runs inside the job timeout |
| 4 | **`worker/runner.py` `_passes` / `build_*_commands`** and the contact pattern in `worker/contact.py` (independent passes + matte merge) | structural duo changes (the own-person-matte prototype would sit here; it is NO-GO on CPU today) | a change here touches every duo |
| 5 | **Image build and tag** (`scripts/release/build_worker_image.py` from `release/stable`; models layers 13 + xseg_2/3 = 15) | new code, new models | tag must be new; endpoint env flags are not baked in |
| 6 | **RunPod endpoint** (image tag, env flags, max workers, timeouts) | switches code and flags | owner-only; rollback = previous tag |
| 7 | **Catalogue visibility** (catalog entry active/listed, partner scope) | which templates customers can pick | zero-code lever |
| 8 | **`worker/checks.py` OutputChecker** | the only automated pass/fail on the finished video | currently face-count based |

## 7. Smallest practical architecture for reliable solo + two-person

Keep today's architecture unchanged (API -> Postgres -> dispatcher -> Serverless FaceFusion worker -> Spaces -> signed link). Do not add a new engine, queue or service. Reliability comes from three rules on top of it:

1. **Tier the templates by evidence and list only what is proven.**
   - Tier S: solo, frontal or moderate pose, no heavy occlusion. One pass, `occlusion` or `box` by template. Ship. Today only `taekwondo` qualifies, provisionally (one real render, no human rating).
   - Tier D1: two people WITHOUT contact (side by side, couch talk). Two chained passes with the right slot mode. Ship. No registry template is one today.
   - Tier D2: two people WITH contact (kiss, hug). Keep unlisted (or labelled "beta") until a contact fix passes a human-rated GPU test. **No template is proven today.** `rk_sunset_hug` is the only one listed, as a limited candidate **by the owner's decision (2026-12-23) with its defect stated**: frame 172 fails on the unrepaired path and faint marks remain on 172/173 after the repair; benchmark label NEEDS WORK. It must not be described as a clean kiss.
2. **No structural contact fix is ready.** Session 3's own-person-matte prototype (a per-part switch that pastes through an own-person matte instead of the occlusion mask; the closest precedent is `contact.py`) was NO-GO on CPU on 2026-12-23. The integration point stays the same (section 6, point 4). Any future contact fix goes in default OFF, in a new image, with per-template activation, and only after it passes its pre-declared CPU criteria.
3. **One cheap safety net per job**: the existing one-frame repair (already shipped), plus making the live settings visible in `health` so nobody guesses what the endpoint runs.

## 8. Recommended minimum roadmap

| Step | What | Needs approval / spend |
|---|---|---|
| 0 | Owner reads the endpoint console and sends image tag + the values of `OUTPUT_REPAIR_FRAMES`, `OUTPUT_REPAIR_PAD_AFTER`, `COUNT_FACES_PROVIDERS`, `JOB_TIMEOUT_S` (from Session 3's audit). Freeze `release/stable` as the only build source; keep `main`'s uncommitted repair copy out of any build | owner, free |
| 1 | Apply the tier proposal (`notes/template_tier_proposal_2026-12-23.md`: S 1, D1 0, D2 1 with a caveat, Needs improvement 20, Unverified 21, by registry ID) and decide the policy for the FAIL and Needs-improvement templates (hide, label beta, or leave listed). No code | owner decision, free |
| 2 | One capped GPU session on the live image (Milestone 2 is already prepared, on hold): real photos; `taekwondo` (S, needs a render on the current image and a human rating), the one D2 candidate `rk_sunset_hug` (to confirm the repair flag and drop or keep its caveat), and one Unverified contact duo; no D1 template exists in the registry; 720p and 1080p, a named human reviews the contact frames; fills the UNKNOWN cost and time numbers. This is the first real end-to-end quality evidence | Pod, cap, per-person consent statements |
| 3 | Per-template settings from that evidence, through the admin only (score, slots, mask). No image change | owner, free |
| 4 | Only if a structural contact fix passes its pre-declared CPU criteria (the own-matte prototype did not on 2026-12-23): implement it default-OFF in a feature branch, merge to `release/stable`, add flag to `FEATURE_FLAGS.md`, build a NEW tag, staging endpoint (max workers 0), one capped render per D2 template, then switch the API flag, then per-template publish | build, push, GPU: separate approvals |
| 5 | Optional: add repair flags and image revision to `health`; add a per-job contamination/identity score to the cost log (measurement only, no rejecting) | image rebuild |

## 9. How an approved improvement reaches the worker safely

1. Source of truth = `release/stable`; one change per image, default OFF, setting named in `docs/FEATURE_FLAGS.md` (gate R6 and R7).
2. Order is fixed: image tag -> endpoint -> API flag -> one template's registry entry. Never the reverse.
3. Staging = second endpoint on the new tag with max workers 0, one approved render under the CLAUDE.md cap, human review.
4. Acceptance = the template's Benchmark v1 label plus a human look at contact frames, not a CPU proxy (the landmark-coincidence ratio is proven NOT predictive).
5. Rollback = previous image tag + API flag OFF + restore the template's old registry entry. Nothing is deleted.
6. A failed template never blocks the rest: change one entry at a time.

## 10. Hazards found

- `main` does not contain commit `4b18806` (repair); `main`'s working tree holds an uncommitted copy plus modified `Dockerfile.worker`, `core.py`, `serverless.py`. An image built from `main` silently drops the repair. Build only from `release/stable`.
- The endpoint's repair flags are not readable by anyone but the owner (Session 3 audit).
- 12 worktrees and many unmerged branches; `release/stable` is local only (never pushed) per notes.
- Worker image files carry CR line endings from a Windows checkout (harmless, noted).
- The production output check passes contaminated duo videos (section 4, item 1).

## 11. Not verified in this session

Live endpoint image and env values; live registry contents (last snapshot 2026-12-18); whether the live templates carry audio; whether the build script still builds correctly (only its merge was read); any GPU number not already in the notes. The own-matte NO-GO and the reconciled labels are taken from Session 3's results file and Session 2's reconciliation report; I did not re-run either.
