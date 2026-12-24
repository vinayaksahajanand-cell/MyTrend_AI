# Template Intelligence and Quality System, v1 plan (Phase 1 planning)

Date 2026-12-23. **Plan only.** Nothing in this document was implemented, run, published or deployed. No GPU, Pod, upload, spend, production change, registry change or edit to a Session 1, 2 or 3 area was made while writing it; the two reconciled Session 4 reports are untouched. **No improvement in generated MP4 quality is claimed anywhere here**: every number is either quoted from an existing record (with its source) or marked PROPOSED, ESTIMATE or UNKNOWN.

How to read the labels:

| Label | Meaning |
|---|---|
| MEASURED | a number from an existing project record, with its source named |
| PROPOSED | my design choice or threshold; not validated; must be fixed in writing before it is measured against anything |
| ESTIMATE | derived from measured numbers by arithmetic I show; not measured on this workload |
| UNKNOWN | no evidence exists |

**Where each requested item is** (the numbering here differs from your list because Step 2, the processing profiles, has its own section):

| Your deliverable item | Section |
|---|---|
| 1 Proposed architecture | 1 |
| 2 Template profile schema | 2 |
| 3 Analyser design (Step 1) | 3 |
| Step 2 processing profiles | 4 |
| 4 Quality-checker design (Step 3) | 5 |
| 5 Strategy-selection logic (Step 4) | 6 |
| 6 Integration points in the worker | 7 |
| 7 Measurable quality criteria and validation plan (Step 5) | 8 |
| 8 Implementation phases | 9 |
| 9 Compute cost and latency (estimates) | 10 |
| 10 Risks, limitations, unresolved problems | 11 |
| Decisions for you, then the recommended smallest milestone | 12, 13 |

## 0. What already exists (read this first)

Most of Step 1 and part of Step 3 were already built by earlier sessions as **offline, local, CPU tools that the worker does not use**. This plan connects and extends them; it does not start from zero. Four facts shape everything below.

| Piece | Where | State | What this plan does with it |
|---|---|---|---|
| Production output check | `worker/checks.py` -> `scripts/verify_swap.py` | committed, running. Checks size, fps, frame count (within 10), duration, and the share of changed pixels on frames where the template has a face (an unswapped-frame share and longest run). A failure becomes `OUTPUT_INVALID`, not retried | keep unchanged; the new checker runs after it |
| One-frame repair | `worker/repair.py` + `scripts/count_faces.py` (`OUTPUT_REPAIR_FRAMES`, `OUTPUT_REPAIR_PAD_AFTER`) | in `release/stable`; flag state on the endpoint UNKNOWN | the only place that counts faces per frame today (and only when the flag is on) |
| Batch quality system (Session 1) | `scripts/quality/` (`quality_core.py`, `profiles.py`, `qc_image.py`, `batch_scan.py`), `docs/QUALITY_SYSTEM.md` | uncommitted in the main checkout; 79 tests of the pure parts; `qc_image.py` has no unit tests of its own. Has the template classifier (solo, duo_apart, duo_hug, duo_kiss, group), the flags (`small_face`, `profile_heavy`, `fast_motion`, `long_contact`, `face_loss_risk`, `extra_faces`), the setting ladder A/B/C, the rejected-settings list, and the render checks FORMAT, FACES, ORIGINAL, IDENTITY, WRONG_PERSON, CONTAMINATION, FLICKER, CONTACT | the base of the analyser and the checker |
| Benchmark v1 (Session 2) | `.worktrees/gpu-optimization/scripts/quality_benchmark/bm_*.py`, `quality_benchmarks/` | read-only here. Per-template JSON for all 39 videos (detection, geometry, selection, landmarks, motion, difficult frames), test profiles S1 to S5, D1, D3, D4, the 12 premium gates in `RELEASE_ACCEPTANCE.md` | the analyser's data format and the acceptance gates |
| Session 3 criteria | `out/session3_structural/omp/OMP_RESULTS.md` | pre-declared A1 to A8 (partner-face change, painted-share flicker, seam gradient and so on) | the contact-frame wrong-person measure |

Two corrections to the brief's wording: (a) the production check is a **changed-pixel and structure check**, not a face-count check; face counting exists only inside the optional repair. (b) The Stage 2 decision of 2026-12-23 says `scripts/quality` is "a reference only, do not depend on it" because it is uncommitted; so this plan **ports** what it needs into new, tested code after your approval and does not import it (decision 2 in section 11).

## 1. Proposed architecture

Three additive layers. Nothing in the API, dispatcher, queue or storage layout changes.

```
OFFLINE (this PC, CPU, once per template video)
  template video --> [A] ANALYSER --> profile_candidate.json --> human review --> profile (sha-bound)
                                                                      |
                                           publish next to registry.json (same bucket, templates/profiles.json)

RUNTIME (existing path, unchanged order)
  API -> Postgres -> dispatcher -> RunPod worker (worker/core.py::_process_claimed) -> bucket
     claim -> template_verify -> [G] PROFILE GUARD (pure Python, no GPU)
           -> photos -> consent -> render (1 or 2 passes) -> [repair, optional, existing]
           -> output_check (existing verify_swap) -> [Q] QUALITY CHECK (observe) -> finalize
           -> upload output (+ quality report json) -> complete

REVIEW (human, local)
  flagged ranges -> contact sheets (faces, stay on this PC) -> named reviewer -> review record
```

| Part | Job | Runs | Default |
|---|---|---|---|
| **A Analyser** | measure each template once, write a structured profile candidate | offline, CPU | n/a (not in the worker) |
| **Profile + strategy catalogue** | data: per template (id + exact file hash) which class, which strategy, which hard ranges, which thresholds; per strategy the exact settings and an evidence status | published beside `registry.json` | absent = today's behaviour |
| **G Profile guard** | before the render: does the registered template, its profile and its strategy agree, and is the strategy allowed? | worker, milliseconds | `off` |
| **Q Quality checker** | after the render: score the file that would be delivered, on the frames the profile says are hard | worker, bounded time | `off`, then `observe` |
| **Policy** | what happens on a flag: nothing / record / hold / refuse | worker | `observe`: record only, never changes a job |

Design rules (each protects existing behaviour):

1. The **registry stays the source of the FaceFusion settings** (mask, detector score, face slots, enhancer, segments). The profile does not carry a second copy to be applied; it carries the settings the strategy *requires* and the guard checks they equal the registry's. So there is one place settings live, and no path by which a profile silently changes a render.
2. A profile is bound to the **template's SHA-256**. A re-published video makes the old profile stale and unusable; this also handles duplicate registrations (one profile per video, shared by both ids).
3. **Off by default, observe before enforce.** A checker that wrongly rejects good outputs harms customers; its false-alarm rate must be measured (section 8) before any enforcement.
4. The checker and the guard are **extras like the repair**: wrapped so that any error in them lets the original job continue, exactly as `worker/core.py` lines 199 to 200 treat the repair.
5. **No new service, no new model, no database migration.** Reports are written as a small JSON next to the output in the existing bucket.

## 2. Template profile schema (v1)

One JSON document per distinct template video. Values below for `rk_sunset_hug` are copied from its Benchmark v1 record (MEASURED); fields marked `NOT_MEASURED` are the real gaps.

```json
{
  "schema": "mytrend.template_profile/1",
  "template_id": "rk_sunset_hug",
  "template_sha256": "<64 hex, the registered baked file>",
  "analysis": { "tool": "analyser/<version>", "date": "<iso>", "scan_stride": 1, "detector_floor": 0.15 },

  "technical":  { "width": 768, "height": 1344, "fps": 24.0, "frames": 245, "duration_s": 10.208,
                  "video_codec": "h264", "audio": "aac" },

  "people":     { "measured_count": 2, "registered_count": 2, "conflict": false,
                  "slots": [ {"slot": 1, "order": "left-right", "photo": 1},
                             {"slot": 2, "order": "right-left", "photo": 2} ],
                  "left_right_order_swaps": 0 },

  "faces":      { "width_frac_median": [0.174, 0.2], "detection_gaps": { "found_all_at_0.50": 0.918, "found_all_at_0.15": 1.0 },
                  "extra_face_frames": 0 },

  "hazards": {
    "contact":        { "definition": "mouth centres < 0.25 face widths", "frames": 64, "ranges": [[146,173],[184,192],[195,198],[207,229]] },
    "overlap":        { "definition": "face-box IoU > 0.10", "frames": 225, "ranges": "<list>" },
    "deep_profile":   { "status": "NOT_RELIABLE", "why": "yaw proxy saturates on duos" },
    "hand_object_occlusion": { "status": "NOT_MEASURED" },
    "motion":         { "movement_p95": 5.269, "cuts": [], "face_blur": "NOT_MEASURED" }
  },
  "difficult_ranges": [ {"start": 146, "end": 173, "reasons": ["contact","overlap"]} ],

  "class":      { "base": "DUO_CONTACT", "modifiers": [], "benchmark_test_profile": "D3-kiss" },

  "strategy":   { "id": "K-C", "must_match_registry": { "mask": "occlusion", "detector_score": 0.15,
                  "face_slots": ["position left-right", "position right-left"], "enhancer": null, "segments": null } },

  "checks":     { "required": ["STRUCTURE","AUDIO","UNSWAPPED","FACE_COUNT","IDENTITY","WRONG_PERSON_APART","PARTNER_CHANGE","CONTAMINATION","FLICKER"],
                  "dense_ranges": "ranges whose reason is contact, detection_gap, extra_faces, deep_profile, occlusion or blur (overlap alone does not count)",
                  "sample_elsewhere": "every 4th frame (PROPOSED)",
                  "threshold_set": "class-default v0 (PROPOSED)", "overrides": [] },

  "policy":     { "mode": "observe", "on_flag": "record", "on_unsupported": "record" },

  "evidence":   { "benchmark_label": "NEEDS WORK", "gpu_renders": 4, "human_review": "none recorded",
                  "known_defects": ["frame 172 (unrepaired path)", "faint mark 172 and 173 after repair"] },
  "owner_release": { "tier": "D2 (owner exception, 2026-12-23)", "note": "separate from evidence" },
  "review":     { "analyst": null, "human_reviewer": null, "date": null }
}
```

Field rules:

- `evidence` and `owner_release` are **separate on purpose**. The benchmark label is measured quality evidence, the tier is the owner's intended release category, and visibility is the catalogue's state; none is derived from another.
- A field the analyser cannot measure is written `NOT_MEASURED` or `NOT_RELIABLE`, never left out and never defaulted to "clean".
- `strategy.must_match_registry` lists only the fields that define the strategy. Everything else in the registry entry (blur, padding) must be unset or equal the strategy's, or the guard reports `settings_drift`.
- `overrides` of a class threshold need a written reason and an evidence pointer; an override with none is invalid.
- The same file doubles as the **per-template contract** the checker reads: expected faces per range, where to score densely, which checks are required.

## 3. Analyser design (Step 1)

Run once per distinct template video (cached by SHA-256), offline, on the CPU in the worker image (no network). It is Session 2's `bm_*` pipeline plus the missing fields, writing the section 2 profile.

| # | Item asked for | Method | Exists today | Gap or weakness |
|---|---|---|---|---|
| 1 | Number of people | every-frame face detection (YOLO-face, the detector FaceFusion uses), tracked into persons | **EXISTS** (`bm_detect_video`, `quality_core` tracking) | a registry conflict is detected (`people_conflict`), e.g. `rk_we_only` vs `rk_white_love` |
| 2 | Face positions, left/right slots | per-frame boxes sorted as FaceFusion sorts (by left edge); slot order swaps counted | **EXISTS** (`selection` block: order swaps, single-face wrong-person risk) | the false-face-at-the-edge case (`rk_we_one`, 11 frames at 0.15) needs its own flag in the profile |
| 3 | Face size and distance | width as a fraction of frame width; pair distance in face widths | **EXISTS** (`geometry`) | none known |
| 4 | Head pose, deep-profile sections | FaceFusion 68-point landmarks (stride 1 on duos) to a yaw estimate | **PARTIAL**: `yaw_proxy_abs_p95` exists | **the proxy is saturated on duos**: 164 of 164 scanned faces count as "turned" on `rk_london_kiss`, 490 of 490 on `rk_we_one`, 148 of 162 on `rk_raining`, but 0 of 59 on solo `taekwondo`. It cannot rank or locate deep-profile ranges until it is replaced or recalibrated against human-labelled yaw bins (unresolved problem 2) |
| 5 | Face contact (kiss, hug) | mouth centres closer than 0.25 face widths | **EXISTS** (same threshold in Session 1 CONTACT and Session 2 `difficult_frames`) | threshold calibrated on one clip (`rk_sunset_hug`) |
| 6 | Face overlap | face-box IoU above 0.10, plus landmark coincidence below 0.15 and 0.25 face widths | **EXISTS** | the coincidence ratio does not separate selection-ambiguity frames by itself (Session 2's own note). Box overlap is a **class-level** property of kiss templates (225 of 245 frames on `rk_sunset_hug`, 214 of 243 on `rk_raining`), so it is recorded but does not by itself define a dense range |
| 7 | Hand and object occlusion | `xseg_1` occluder coverage inside each face box, every frame | **MISSING**: Benchmark v1 writes `hand_occlusion = NOT MEASURED` on all five example templates | `xseg_1` treats a motion-blurred hand as face (Phase 6), so an `xseg_1`-based analyser under-reports exactly the hard cases; the 3-model `many` occluder is better but carries an open licence question |
| 8 | Motion blur | face-crop sharpness (variance of the Laplacian) relative to the clip's own median, plus frame-to-frame movement | **PARTIAL**: clip-level `movement_p95` and candidate cuts exist; `taekwondo` is 20.8, the highest of the five | no face-level blur measure; PROPOSED, needs calibration on labelled blurred frames |
| 9 | Difficult frame ranges | union of the flagged frames from items 2, 4 to 8 and detection gaps, merged with a pad (PROPOSED: 3 frames), each range carrying its reasons | **PARTIAL**: lists exist per reason (`difficult_frames`), no merged ranges | build the merge; ranges feed the checker (where to look) and, later, the `segments` mechanism the registry already has |
| 10 | Resolution, fps, duration, audio | `ffprobe` | **EXISTS** (`technical`) | audio presence and codec only; the checker adds a sync test |

What the five example templates look like today (MEASURED, Benchmark v1 per-template records):

| Template | Frames, size, fps | People | Test profile | Contact frames | Overlap frames | Other |
|---|---|---|---|---|---|---|
| `taekwondo` | 176, 1080x1920, 30 | 1 | **S5-fast-action** | n/a | n/a | face 0.16 of width, movement p95 20.8, 3 extra-face frames at the floor |
| `rk_raining` | 243, 768x1344, 24 | 2 | D3-kiss | 201 (frames 34-244, mostly continuous) | 214 | yaw proxy 148 of 162 "turned" |
| `rk_sunset_hug` | 245, 768x1344, 24 | 2 | D3-kiss | 64 (146-173, 184-192, 195-198, 207-229) | 225 | found-all 0.918 at 0.50, 1.0 at 0.15 (20 single-face frames at the default) |
| `rk_london_kiss` | 245, 768x1344, 24 | 2 | D4-mutual-kiss | 87 (157-173, 175-244) | 96 | landmarks closer than 0.15 face widths on 23 frames |
| `rk_we_one` | 245, 768x1344, 24 | 2 | D4-mutual-kiss | 80 | 133 | 11 false faces at the frame bottom at 0.15; face 0.365 of width |

Note: `taekwondo` is the brief's "solo control", but Benchmark v1 classes it as a fast-action, small-face solo; it is a stress case, not an easy baseline. An easy solo control (frontal, slow, large face) is missing from this set (decision 5).

Where it runs and why not in the worker: the profile is precomputed, so the worker only does a hash lookup. Analysing in the worker would spend GPU seconds per job on something that never changes for a given video. New templates are analysed at publish time (the "publish-time hook" Session 1 listed as not built).

Cost (offline only): Benchmark v1 measured scan 310 s for 5 videos, motion 88 s for 18, landmarks 772 s for 4 videos, all on the CPU (about 4 to 5 minutes per video in total, ESTIMATE by adding those rates). Most videos already have cached scans. New fields (occlusion, face blur): UNKNOWN; ESTIMATE one extra CPU pass of the order of the detector (0.56 s per frame measured).

## 4. Template processing profiles (Step 2)

The five profiles you listed are not mutually exclusive in the data (a kiss can also be deep-profile and motion-blurred), so the model has a **base class** plus **hazard modifiers**; the strategy is looked up by the pair.

| Base class | Rule (from analyser facts) | Session 1 category | Session 2 test profile |
|---|---|---|---|
| SOLO | 1 person | `solo` | S1 to S5 |
| DUO_APART | 2 people, mouths close on under 10 % of frames | `duo_apart` | D1 |
| DUO_CONTACT | 2 people, contact on 10 % of frames or more | `duo_hug`, `duo_kiss` | D3, D4 |

Hazard modifiers: `DEEP_PROFILE`, `HEAVY_OCCLUSION_BLUR`, plus `SMALL_FACE`, `FAST_MOTION`, `CUTS`, `COLLAGE`, `EXTRA_FACES` (from the existing flags). An unlisted base-plus-modifier combination has **no strategy** and is `unsupported`.

**Evidence status vocabulary for a strategy** (the only values the guard accepts):

| Status | Meaning |
|---|---|
| `RUNNING_UNVALIDATED` | it is what production runs today; no premium or human-rated evidence |
| `MEASURED_LIMITED` | measured on named templates and photo pairs only; not general |
| `CANDIDATE` | CPU evidence only, never on a GPU render |
| `REJECTED` | measured NO-GO; never selected |
| `NONE` | no strategy exists |

**The five profiles** (nothing here is invented: every row is a recorded setting with its recorded evidence):

| Profile | Strategy and exact settings | Evidence | Status | Processing requirements |
|---|---|---|---|---|
| **1. Solo, frontal or moderate pose** | `hyperswap_1a_256`, pixel boost 512x512, selector `one` / `large-small`, mask `occlusion` (xseg_1 + box) or `box`, libx264 quality 90, no enhancer, no detector override (the unchanged production command, `runner.py` `build_facefusion_command`) | one real GPU render of `taekwondo`: identity score passes narrowly, **no human rating**; earlier private solo tests; Benchmark v1 PASS count is **0** | `RUNNING_UNVALIDATED` for both mask variants; no measured preference between `occlusion` and `box` for solos | checker scores identity, unswapped share, flicker, structure, audio; no strategy change proposed |
| **2. Two people, no contact** | two-pass FaceFusion, pass 1 photo 1 on the left face, pass 2 photo 2 on the right face (reference-face tracking in the D1 test, position selectors in the worker today) | the D1 real GPU test (one private template, record `d1-duo-test-result`): both people swapped correctly, no leakage. **No registry template is in this class** (every registry duo has contact; `boxer` is registered as 2 people but is disputed) | `MEASURED_LIMITED` (one private template) | profile exists for future templates; per-person identity and left/right assignment are the checks |
| **3. Two people, kiss or hug** | "setting C": mask `occlusion`, face slots `position` left-right and right-left, detector score 0.15; optionally the one-frame repair | `rk_sunset_hug` only: bad frames about 15 down to 1 on one GPU render (frame 172 still fails on the unrepaired path); one clip, one photo pair; repair fixed frame 172 on one GPU render, faint mark remains on 172 and 173, `pad_after` never run on a GPU | `MEASURED_LIMITED` on `rk_sunset_hug` only; **`NONE` for every other contact template** | dense scoring on contact ranges; partner-change check; required human review of the contact ranges |
| **4. Deep-profile faces** | none | failures recorded on `rk_london_kiss` and `rk_we_one`: published crop contaminates the partner; adjusted crops stop the contamination but break the intended person's swap; hand-placed crops gave 0 clean of 15; three alternative swappers gave 0 clean. Multi-photo source (`-s` list): conditional GO on a CPU self-swap only, no multi-angle photos exist | **`NONE`** | the guard marks the template `unsupported`; the checker only forwards the profile ranges to human review |
| **5. Heavy occlusion or motion blur** | per template or per part mask `occlusion_many` (xseg_1, xseg_2, xseg_3 together) | CPU only, one motion-blurred clip: leak on the hand 0.54 to 0.15, visible-face coverage 0.56 to 0.36, identity about -0.01; on a sharp-hand clip `xseg_1` was already fine. Never GPU-run | `CANDIDATE`, optional per part, never a whole-template default; `rk_bed_white` runs it whole-template today (Unverified); licence question for xseg_2/xseg_3 open | analyser must find the blurred-hand ranges (item 7) before this can be targeted |

**Rejected, never selected, never repeated** (with where the evidence lives):

| Strategy | Evidence |
|---|---|
| mask `box` for contact templates | identity corruption at the kiss (Session 1/2 CPU, `sunset-hug-mask-check`) |
| mask `region` for contact templates | man's moustache leaks onto the woman in video; mask choice alone does not fix `rk_we_one` or `rk_london_kiss` |
| detector 0.35 or the default 0.50 for contact templates | pass 2 loses the man's face at the kiss on `rk_sunset_hug` |
| the mixed tight-reference slot for contact templates | real GPU render put his moustache on her, frames 171 to 185 |
| contact pack (matte merge) | Session 1 CPU test: fails K8 and K13 |
| blanking, neutralising or filling the partner face | Session 2 tested four variants; owner decision: NO-GO |
| smoothing, blend, tracker | Phase 3 closed, final NO-GO |
| own-matte paste (OMP), two crop variants | Session 3, 2026-12-23: NO-GO under its pre-declared A1 to A8 |
| crop adjustment alone | Stage 2: contamination mostly fixed, intended person's swap broken or missing |
| alternative swappers `alphaface_256`, `hififace_unofficial_256`, `ghost_3_256` | Stage 2: 0 clean swaps on the kiss frames |
| GHOST 2.0 head swap, Wan, JoyAI | earlier feasibility reports: NO-GO for kiss or not practical |
| detector angles, larger detector size | not available or worse in FaceFusion 3.9.2 |

**Consequence:** today exactly one strategy for one contact template is `MEASURED_LIMITED`, and no strategy anywhere is validated at premium level. The system's first job is therefore not to choose a better strategy; it is to **make the lack of one visible and to measure each output.**

## 5. Quality checker design (Step 3)

### 5.1 Why the current check is insufficient

| Failure | Does `verify_swap` (production) see it? | Does `count_faces` (repair, flag unknown) see it? | Recorded example |
|---|---|---|---|
| file corrupt, wrong size, wrong frame count | yes | no | by design |
| face not swapped | yes, as an unswapped-frame share and run | partly (a face lost) | by design |
| partner's face painted on the wrong person | **no**: the frame changed and both faces are present | no | `rk_raining`: contamination across about 60 frames on a real GPU job that completed, so the production check passed it (inferred: a failed check returns `OUTPUT_INVALID`, not a file) |
| stubble or moustache transferred onto the partner | **no** | only if the face is lost (frame 172) | `rk_sunset_hug` frame 172: caught only by the repair's face count, with one face found where the template has two |
| identity drift, identity switch | no | no | none measured at GPU scale |
| flicker | no | no | Session 1 FLICKER and Session 3 A6 measure it offline |
| mask leakage, bad boundary | no | no | CONTAMINATION and A7 offline |
| audio missing or out of sync | structure only | no | not checked |

### 5.2 Checks

Each check returns `PASS`, `WARN` (needs human look), `FAIL` or **`NOT_RUN` with a reason**. A required check that did not run is never a PASS.

| ID | Detects (from your list) | Measure | Base | Where | Threshold source |
|---|---|---|---|---|---|
| C1 STRUCTURE | corrupt or incomplete output | full decode with errors fatal, width/height/fps/frames/duration, monotonic timestamps, colour tags, size sanity | `verify_swap` + `DecodeChecker` + Session 1 FORMAT | worker | existing limits (10 frames) |
| C2 AUDIO | audio/video sync | audio present iff the template has it; audio length within one frame period of video; start offsets equal; **new**: waveform lag against the template audio (about 10 s mono, milliseconds of compute) | partly Session 1 FORMAT; lag is **NEW** | worker | lag within 1 frame period: PROPOSED |
| C3 UNSWAPPED | missing or unswapped faces | changed pixels inside each person's template face box | Session 1 ORIGINAL (PASS up to 1.5 % of frames, FAIL from 4 %) | worker | Session 1, one clip |
| C4 FACE_COUNT | missing faces | faces in the output against faces in the template at the profile's detector score | `count_faces`, Session 1 FACES (PASS up to 1 %, FAIL from 3 %) | worker | Session 1, one clip |
| C5 IDENTITY | identity inconsistency | ArcFace cosine of each output face to its own photo, per frame, plus **identity switches** (the best-matching photo changes along a person's track) | Session 1 IDENTITY (apart: PASS 90 %, FAIL under 60 %; touching: PASS 80 %, FAIL under 45 %); premium: Session 2 gate 4 | worker (dense on ranges) | Session 1 / Session 2 gate 4 |
| C6a WRONG_PERSON_APART | wrong-person contamination | a face looks more like the other photo | Session 1 WRONG_PERSON, scored **on frames where the faces are apart only** | worker | Session 1 |
| C6b PARTNER_CHANGE | wrong-person contamination **at contact** | in each pass, the *other* person's tight face region may not change: pass 1 may change only the left person, pass 2 only the right. Frames where the two regions overlap are measured with the overlap excluded | Session 3 A2 and A2' (at most 0.06 on at least 95 % of frames, defined on stand-ins) | worker **only if the pass-1 file is kept** (see 6.2); otherwise offline | Session 3 value reused: PROPOSED for production |
| C7 CONTAMINATION | bad boundaries, mask leakage | new dark pixels on a lower face beyond the template and beyond the customer's own photo; seam gradient ratio | Session 1 CONTAMINATION (PASS up to 1.5 % of frames, none over 0.15), Session 3 A7 (median at most 1.3) | worker (dense on ranges) | Session 1 / Session 3 |
| C8 FLICKER | frame-to-frame flicker | change of the output-minus-template residual from frame to frame; ratio against the template's own change | Session 1 FLICKER (spike over max(2.0, 4 x median); mean over 1.25 x baseline), Session 2 gate 7 (ratio at most 1.30), Session 3 A6 (at most 1.15) | worker | **three different definitions**: one must be chosen and written down first (unresolved problem 3) |
| C9 BODY_BACKGROUND | clothing, body, background preserved | change outside the face mask against the re-encode noise floor | Session 2 `bm_background.py`, gate 6 (at least 98 % of frames) | **offline only in v1** (the noise floor needs a swap-free control through the same pipeline) | Session 2 |
| C10 PROFILE_HAZARD | severe profile failures | no automatic verdict: every frame in a `deep_profile` or `heavy_occlusion` range is listed for human review; **candidate** indicator: output face yaw proxy differs from the template's at the same box (a frontal "ghost" face on a profile head) | NEW, UNPROVEN | offline; ranges forwarded in the report | none yet |

**Report.** One JSON per job: per check the verdict and the flagged frame ranges, the profile hash, the strategy id and status, the thresholds used, the seconds spent, and `NOT_RUN` reasons. No images; only numbers and frame indexes.

**Two verdicts, never merged.** The *machine verdict* (`MACHINE_PASS`, `MACHINE_REVIEW`, `MACHINE_FAIL`, `INCOMPLETE`) describes what the checker measured. *Quality PASS* exists only in the benchmark path and needs all 12 premium gates including a named human review. A job that was submitted, rendered and machine-passed is **not** thereby quality-passed.

### 5.3 How this improves on the current check

1. **It sees the failures the current check cannot** (table 5.1): wrong-person paint, partner stubble, identity, flicker, boundaries, audio.
2. **It knows where to look.** The profile says which frames are hard, so the checker scores those densely (every frame) and the rest sparsely (every 4th frame, PROPOSED). This is the main practical gain of template intelligence: the same time budget is spent where defects occur. The gain depends on the template: contact is 64 of 245 frames on `rk_sunset_hug` but 201 of 243 on `rk_raining`, where nearly every frame is dense anyway (section 10).
3. **It cannot silently pass.** `NOT_RUN` is a verdict; an unmeasurable required check blocks a machine PASS.
4. **It leaves evidence.** The report names frame ranges, which is what a human reviewer needs, and the same JSON feeds the benchmark.
5. **It separates machine from human judgement.**

What it does **not** do: it does not improve any render, it does not make an unsupported template work, and its limits are real: ArcFace is unreliable while two faces overlap (Session 1, Session 3), every threshold in 5.2 comes from one clip and one photo pair, and automatic detection of ghost or doubled features (C10) is unproven.

## 6. Automatic strategy selection (Step 4)

"Selection" in v1 means **lookup and verification**, not choosing among alternatives, because there are no two validated alternatives for any profile (section 4). Choosing between strategies at runtime (retry on failure) is a later phase that needs at least two validated strategies for a profile.

### 6.1 Logic

```
mode = env QUALITY_PROFILE_MODE        # off | observe | flag | enforce   (default off = today, byte for byte)
if mode == off: render as today
profile = profiles.get(template.id, template.sha256)
if profile is None:                                   -> flag  profile_missing
if profile.template_sha256 != template.sha256:        -> refuse profile_stale        (data integrity)
if profile.people.measured != template.faces:         -> refuse people_conflict      (registry says 1, video has 2)
strategy = catalogue.get(profile.strategy.id)
if strategy is None or status == REJECTED:            -> refuse strategy_rejected
if registry settings != strategy.must_match:          -> refuse settings_drift
if status in (RUNNING_UNVALIDATED, MEASURED_LIMITED)
   and template not in strategy.validated_on:         -> flag  strategy_not_validated_for_this_template
if status == NONE:                                    -> flag  unsupported_profile
photo conditions (count matches template; later: size, pose) fail -> flag  photo_condition
else ok
```

| Condition | `observe` | `flag` | `enforce` |
|---|---|---|---|
| profile missing | record | record + mark output `unprofiled` | allow only if the template is on the owner's allow list |
| profile stale, people conflict, settings drift, strategy rejected | record | record + mark | **refuse before any GPU time** |
| strategy not validated for this template | record | record + mark | per template, owner's choice: allow flagged, or refuse |
| unsupported profile (`NONE`) | record | record + mark | refuse (or hold, owner's choice) |
| checker `FAIL` after render | record | record + mark | hold the output instead of delivering it (needs a new job state; API change, owner approval) |

"Mark" means the quality report says so and `health` exposes the counts; whether the app shows a "beta" label is an API and catalogue change, outside the worker (phase 5).

### 6.2 Properties you required

- **Uses the registered template id and profile:** lookup key is (id, SHA-256).
- **Only validated strategies:** the catalogue accepts a strategy only with an evidence status and pointers; `RUNNING_UNVALIDATED` and `MEASURED_LIMITED` are allowed to run **but are always flagged as not validated for this template**; `REJECTED` and `NONE` are never rendered silently.
- **Refuse or flag unsupported conditions:** the table above; refusals happen before GPU time and use the existing error classes in `observe` and `flag`. New customer-facing error codes are added only when `enforce` is approved.
- **Never silently use an untested strategy:** every flag is written to the report and to the cost log; `health` shows the mode.
- **Existing architecture preserved:** the guard runs inside the existing job loop; the dispatcher, the queue, the claim logic and the storage layout are untouched.
- **A constraint found while reading the code:** the duo pass-1 file is deleted by the runner in a `finally` block (`worker/runner.py` lines 307 to 309: `_discard_partial(inter)` and removal of the temp folder) before the output check runs. C6b needs it. Options: (a) a small, default-off `keep_pass1` option in the runner that copies the file aside for the check, a production-code change; (b) run C6b offline only. v1 plans (b) first and (a) in phase 3.

## 7. Integration points in the existing worker

All changes are additive, default off, and wrapped like the repair. File and line references are to `worker/` at `release/stable` (`7585b27`), the source of the live image.

| # | Where | Change | Risk |
|---|---|---|---|
| 1 | new `worker/profiles.py` | load `profiles.json` and the strategy catalogue (a sidecar to the registry; `Template` and `TemplateRegistry.from_document` stay unchanged because the parser already ignores unknown keys) | none to existing parsing |
| 2 | `worker/serverless.py` `build_components` (about line 226) | build the profile registry beside the template registry; time it in `startup` | start-up seconds (tiny) |
| 3 | `worker/core.py` `_process_claimed`, after `template_verify` (line 136 to 139) | call the guard with (template, profile); in `observe` only records into `extra` | none in `observe` |
| 4 | `worker/core.py`, between the repair (lines 190 to 200) and `checker.check` (line 201 to 202), or just after it | call the quality checker on the file that will be delivered; `_timed(stages, "quality_check", ...)`; own time budget from `limits.job_timeout_s - elapsed`; any exception -> `NOT_RUN`, job continues | added seconds (section 10) |
| 5 | `worker/core.py` upload step (line 220 to 221) | also `storage.put_file` of the small quality JSON next to the output | one extra small object per job |
| 6 | `worker/serverless.py` `health()` (line 329) | add the quality mode, the profiles file hash and the repair flag values. **This also closes today's blind spot: `health` does not report the repair flags, so the endpoint's state can only be read from the console** | none |
| 7 | `worker/runner.py` (phase 3, optional) | `keep_pass1` option for C6b | touches the render path: needs its own tests and approval |
| 8 | env (names PROPOSED) | `QUALITY_PROFILE_MODE`, `QUALITY_CHECK`, `QUALITY_CHECK_MAX_S` | none while unset |
| 9 | `web/lib/admin_publish.ts` | publish `profiles.json` beside `registry.json` with the same "dependent file first" rule | API server change, later phase |
| 10 | build and release | new image tag from **`release/stable` only** (the main checkout lacks the repair commit); no new model is needed: `arcface_w600k_r50`, `yoloface_8n`, `2dfan4`, `fan_68_5` and `xseg_1` are already in the 15-model manifest | image push, endpoint switch and the API flag each need your approval |

Order of any future change, as for every worker change: image tag, endpoint, API flag, then one template. Rollback: previous tag and `QUALITY_PROFILE_MODE` unset.

## 8. Measurable quality criteria (Step 5)

Three separate things are measured. They must not be confused.

### 8.1 Does the checker itself work? (acceptance of the system)

To be **written into a plan file before the first measurement**, as Session 3 did (`PLAN_FIXED_BEFORE_RUN.md`), and not changed afterwards. Values below are PROPOSED.

| # | Criterion | Rule (PROPOSED) |
|---|---|---|
| Q1 | Regression against Session 1's labelled set | the new checker reproduces Session 1's seven recorded verdicts: five CPU renders (two clean = PASS; three bad = FAIL) and the two GPU renders (12-17 NEEDS VISUAL REVIEW, 12-18 PASS) |
| Q2 | Recall on labelled defects | every human-labelled defect range in the labelled set contains at least one flagged frame, and at least 80 % of the labelled bad frames are flagged |
| Q3 | False alarms on clean frames | at most 2 % of human-labelled clean frames flagged FAIL; a count of WARN reported separately |
| Q4 | Contact-frame gap closed | on the labelled contact defects (`rk_sunset_hug` 12-17 frame 172; `rk_raining`), the new checker flags frames the current production check passes (counted against `verify_swap` run on the same files) |
| Q5 | No silent PASS | with one required input removed (no audio track, no photo, pass-1 file missing) the machine verdict is `INCOMPLETE`, never `MACHINE_PASS` |
| Q6 | Determinism | the same file and profile give the same report, byte for byte |
| Q7 | Time | the checker's measured added seconds per job are recorded; if it exceeds its budget it ends as `NOT_RUN` |
| Q8 | Calibration sample | any threshold used for enforcement comes from at least three templates and two photo pairs, or is labelled single-clip |

### 8.2 Is a template's output good? (the premium gates, existing)

`quality_benchmarks/RELEASE_ACCEPTANCE.md`, all required for PASS (no template meets them today):

1 CPU preflight; 2 authorized GPU render at 720p and 1080p; 3 complete output; 4 identity per person at least 95 % with the Wilson lower bound over at least 120 evaluated frames and 0 identity switches; 5 alignment at least 95 %, 0 wrong-person frames; 6 body and clothing preserved on at least 98 % of frames; 7 temporal consistency at least 95 % of eligible frame pairs, flicker ratio at most 1.30; 8 critical glitches 0, human-confirmed with frame numbers; 9 hair and head at least 90 % on the human scale (**FaceFusion alone cannot satisfy this: a template can be "Engine A approved" but not "premium approved"**); 10 named human review of the difficult-frame list; 11 authorization record; 12 performance record.

The new checker supplies the *machine evidence* for gates 3 to 8; it does not replace gates 9 to 12.

### 8.3 Validation set: the five templates

| Template | Role in validation | What is known (MEASURED) | Files available on this PC now | What the checker must show | Human review |
|---|---|---|---|---|---|
| `taekwondo` | **negative control and stress test** (solo; S5-fast-action: movement p95 20.8, face 0.16 of width) | one GPU render, identity passes narrowly, no human rating; benchmark label NOT TESTED; no render on the current image | CPU renders of three masks: `.worktrees/gpu-optimization/out/session2_quality/all_templates/phase2/work/out/taekwondo_{box,occlusion,region}.mp4`; a candidate GPU file `.../endpoint_cost_latency/d2_prep/renders/solo_taekwondo.mp4` (its origin is UNKNOWN until opened) | PASS on a render the reviewer calls clean (Q3); **no false FAIL on fast motion** (the specific risk); gates 4 and 7 computed with at least 120 evaluated frames (176 available) | full clip at normal speed twice, then every flagged range; reviewer names hair/head result separately (gate 9 stays FAIL by definition) |
| `rk_raining` | **positive control for wrong-person contamination** | contact on 201 of 243 frames; pass-1 paint lands on the partner because `xseg_1` keeps her face and drops his (Session 3 root cause); contamination across about 60 frames on one GPU job (thumbnail evidence only); no fix (own-matte NO-GO); label NEEDS WORK | `out/mytrend-Rain.mp4` (written 2026-12-23 11:15, which fits the 05:40 UTC dispatcher event; **not confirmed** to be that job); Session 3 CPU stand-in outputs in `out/session3_raining_step0/out/` | C6b and C7 flag the contaminated range; `verify_swap` run on the same file passes it (Q4); the guard marks the strategy `NONE` for this template | frame-by-frame on the flagged range: partner features on the wrong face yes/no; this review creates the first human label for the template |
| `rk_sunset_hug` | **the only template with a measured partial fix**: regression anchor and the residual-defect test | setting C on four GPU renders; frame 172 fails on the unrepaired path (K10, K11 0.152, Session 2 K1 3 of 7); after repair, faint marks on 172 and 173 (thumbnail evidence); label NEEDS WORK | `out/onfirm_render_015.mp4` (12-17, frame 172 defect), `out/repair_render_new.mp4` (12-18, repaired), `out/mytrend-sunset.mp4` (12-17, mixed slot: moustache on her 171-185, a larger known-bad example), Session 1's five CPU calibration renders | Q1 exactly; flags 172 on the 12-17 file; on the 12-18 file at most WARN on 172 and 173 and nothing else; does **not** FAIL the clean CPU renders | contact ranges 146-173, 184-192, 195-198, 207-229 at full resolution, two reviewers if a premium claim is ever made |
| `rk_london_kiss` | **deep-profile failure**; also tests that `unsupported` is reported | contact 157-244; CPU swap-level checks: published crop contaminates the man on all five kiss frames 160-240; hand-placed crops 0 of 15 clean; three alternative swappers 0 clean; **no GPU render exists** | CPU stand-in outputs in `out/session2_quality/all_templates/duo/work/out/rk_london_kiss_box_p{1,2}.mp4`; Stage 2 swap-check numbers | the analyser outputs a profile with `deep_profile` = NOT_RELIABLE (and must not claim a yaw it cannot measure); the guard says `unsupported_profile`; C6b flags the kiss range when run on the stand-in outputs | review of the kiss range 160-240 for contamination and for a frontal "ghost" face on the profile head |
| `rk_we_one` | **two-person/profile difficulty plus false-detection test** | 11 false faces at the frame bottom at detector 0.15; CPU full-clip checks failed for Region and Occlusion alike (the man keeps the template face and pass 1 paints his photo on the woman); the owner's 12-18 render shows stubble on her | `out/new_template.mp4` (owner's 12-18 render; **the two photo names used are UNKNOWN**, so identity cannot be scored until they are known), `out/we_one_mask_check/`, Stage 2 swap-check numbers | the analyser lists the 11 false-face frames as `extra_faces`; the guard says `unsupported_profile`; C6b/C7 flag the render; C5 reported `NOT_RUN` (not PASS) until the photos are known | review of the contaminated and the un-swapped man ranges |

### 8.4 Human visual review requirements (all five)

1. **A named reviewer** and a date on every review record; two independent reviewers for any "premium" claim, one for a beta label (PROPOSED).
2. **Blind first pass:** the reviewer sees the template and the output side by side without the machine verdict, marks per range `clean / minor / defect` and the defect type (wrong person, stubble or moustache, ghost or doubled feature, seam, flicker, identity, un-swapped), then the machine flags are compared. Agreement and disagreements are recorded; they are the Q2 and Q3 labels.
3. **Method:** the full clip at normal speed with audio, twice; every flagged range frame by frame at 100 % crop of the faces; the profile's difficult ranges even when not flagged.
4. **Recorded:** frame numbers, the file's SHA-256, the profile hash, the checker version, the reviewer's verdict per range.
5. **Authorization:** a kissing or hugging render with real photos needs each depicted person's explicit agreement and an adult (18+) statement for that specific use. Analysing renders that already exist on this PC makes no new depiction; **any new render needs a fresh statement** (the recorded statements cover only the earlier tests). The AI-generated characters prepared for Milestone 2 (`standinwoman.jpg`, `standinman.jpg`) still have the adult statement `pending`.
6. **Contact sheets and frames show faces and stay on this PC**; production reports contain numbers only.
7. A render that was submitted, completed or machine-passed is **never** recorded as quality PASS.

## 9. Implementation phases

| Phase | Content | Needs your approval for | Exit criteria | Rollback |
|---|---|---|---|---|
| **0** | this plan; your decisions (section 11) | the plan | decisions recorded | none |
| **1** (CPU only) | in a new Session 4 worktree off `release/stable`: profile v0 for the five templates (assembled from the Benchmark v1 records plus a fresh scan), strategy catalogue v0, **Checker v0 offline** (ported C1 to C8, new C2 lag and C6b/C7 on stand-ins), unit tests, plan file with Q1 to Q8 fixed before measuring; run it on the existing labelled renders | none beyond this plan (no photos leave the PC, no GPU) | Q1 to Q6 and Q8 reported with numbers, including every miss and every false alarm; a human-labelled set written down | delete the worktree |
| **2** (CPU) | analyser gaps: face-level blur, occlusion (item 7), a yaw estimate that does not saturate (item 4); `profile_candidate` for all 39 videos, reviewed for the five | nothing external; a licence decision if `many` is used for analysis | the five profiles human-reviewed; the yaw replacement shown to separate frontal from profile on labelled frames | none |
| **3** (code, default off) | `worker/profiles.py`, guard and checker hooks, `health` fields, optional `keep_pass1`; unit tests with fakes (the worker has a fake-runner test pattern); local image from `release/stable`, **not pushed** | local build only | full worker test suite passes; with the flags unset a job produces a byte-identical result and log (a test) | revert the branch |
| **4** (needs approvals) | GHCR push under a new tag, staging endpoint with max workers 0, one capped GPU session in `observe` mode; measure added seconds and false alarms; **first generated-MP4 comparison (milestone 1b below)** | push, endpoint, GPU cap and rate, per-person agreements | Q7 measured; no job behaviour changed in `observe` | previous tag, flag unset |
| **5** | `flag` then `enforce` for templates you approve; profile publish in the admin; optional catalogue `beta` label (API) | each template, API change | per-template false-alarm rate measured and accepted | per-template back to `observe` |
| **6** (only if two or more validated strategies exist for a profile) | bounded retry with an alternative strategy | the strategies | measured gain per retry against its added seconds | disable |

## 10. Expected compute cost and latency impact (ESTIMATES unless marked MEASURED)

No money figures are given (project rule); convert seconds with the endpoint's current per-second rate.

MEASURED anchors: warm A40 solo render, 300 frames at 1080p, 40.5 s execution; `rk_sunset_hug` duo about 73 s warm (12-17, worker log), 104 s with the repair on (12-18), so **the repair added about 31 s (+42 %)**, which includes one counting pass over the whole video, the repair and a re-encode; D1 duo FaceFusion 54 s for two passes; lazy cold delay 16.8 and 19.2 s; CPU face detection 0.56 s per frame; CPU swap about 9 s per frame; Session 1's CPU render check about 5 minutes at stride 2. Job timeout on the endpoint: UNKNOWN (records say 300 s and 420 s).

| Item | Where | Added time per job | Basis |
|---|---|---|---|
| Profile registry load | worker start-up | under 0.1 s, once per cold start | ESTIMATE: tens of kilobytes of JSON |
| Guard | worker, before render | under 0.05 s, no GPU | ESTIMATE: dictionary lookups and a hash compare |
| Quality checker, **dense on every frame** (not the plan) | worker GPU | about +20 to +40 s on a 245-frame duo, **+27 to +55 % of 73 s** | ESTIMATE from the repair's measured +31 s (one full pass plus extra work); a check does detection, embeddings and pixel statistics, so the same order, unmeasured |
| Quality checker, **range-targeted** (the plan: every frame on contact and other hard ranges, every 4th frame elsewhere) | worker GPU | `rk_sunset_hug`: about **+9 to +18 s** (+12 to +24 % of its 73 s); `rk_london_kiss` +10 to +21 s; `rk_we_one` +10 to +20 s; **`rk_raining` +17 to +35 s**, because contact covers 201 of its 243 frames and range-targeting saves almost nothing there | ESTIMATE: dense estimate x fraction of frames scored (contact frames plus a quarter of the rest: 0.45, 0.52, 0.49 and 0.87 of a dense pass, computed from the Benchmark v1 contact counts). Percentages use the 73 s of `rk_sunset_hug` for all four, which is itself an assumption. First real figure from `stage_seconds["quality_check"]` in phase 4 |
| Checker on CPU inside the job | not recommended | would exceed a minute | MEASURED rates above: 245 frames at 0.56 s is about 137 s for detection alone |
| Quality report upload | worker | well under 1 s, tens of kilobytes | ESTIMATE |
| Offline analysis | this PC, CPU | about 4 to 5 minutes per new video, 39 videos in about 3 hours if nothing were cached | MEASURED stage rates summed; new fields UNKNOWN |
| Checker calibration | this PC, CPU | minutes per labelled render | Session 1 measured about 5 minutes per 245-frame render |
| Retry with an alternative strategy (phase 6) | worker GPU | **a whole extra render** (about +73 s warm on the duo example) | MEASURED render time; only if validated alternatives exist |
| Human review | people | UNKNOWN; minutes per flagged range | not a compute cost |
| Cold start, queue, dispatcher, template fetch | unchanged | 0 | the plan touches none of them |

Rules the checker obeys so it cannot cause failures: its own budget (`QUALITY_CHECK_MAX_S`, PROPOSED), `NOT_RUN` with reason when the remaining job time is short, and no job is failed because the checker overran. Whether the added seconds fit inside the real job timeout is UNKNOWN until that timeout is read from the endpoint (the endpoint environment is still unread).

## 11. Risks, limitations and unresolved technical problems

**Unresolved technical problems**

1. **Wrong-person detection at contact is not solved by measurement alone.** ArcFace is unreliable while faces overlap (Sessions 1 and 3). The principled test (C6b, per-pass partner change) needs the pass-1 file the runner deletes, and Session 3 defined it on stand-ins, not real photos.
2. **The yaw proxy saturates on duos** (164/164, 490/490, 148/162 "turned" versus 0/59 on a solo), so deep-profile ranges cannot be located yet.
3. **Three definitions of flicker** (Session 1: residual spike or 1.25 x baseline; Session 2 gate 7: ratio at most 1.30; Session 3 A6: at most 1.15) and **two post-encode noise models**. One definition has to be chosen and written before measuring.
4. **All thresholds come from one clip and one photo pair** (`rk_sunset_hug`). They are starting points, not validated limits.
5. **Hand and object occlusion cannot be measured reliably with `xseg_1`** (it treats a motion-blurred hand as face); the three-model `many` occluder helps but has an unresolved commercial-licence question.
6. **No validated strategy exists for deep-profile faces or for any contact template except `rk_sunset_hug` (limited).** The system can only flag them; making them work is a separate research problem that three sessions have so far answered NO-GO.
7. **Premium gate 9 (hair and head) cannot be met by FaceFusion alone.** The best reachable label is "Engine A approved".
8. **`taekwondo` as the solo control is a stress case**; there is no easy solo control in the five.

**Risks**

| Risk | Mitigation |
|---|---|
| A false alarm withholds a good video from a customer | `observe` first; enforcement only after a measured false-alarm rate (Q3) and per template |
| The checker or guard breaks a working job | wrapped like the repair; flags default off; a test that output and log are identical with flags unset |
| Overfitting to `rk_sunset_hug` | require three templates and two photo pairs before any enforcement threshold (Q8) |
| Profile and video drift apart | the profile is bound to the video SHA-256; stale = refuse |
| Session 1 code is uncommitted and `qc_image.py` has no unit tests of its own | port with new tests; do not import it (decision 2) |
| Publishing order mistakes | profile file first, then the registry, the same discipline as the matte files |
| A "completed job" is read as "good video" | two verdicts kept apart; "quality PASS" requires human review |
| Consent and likeness: validating kiss templates with real photos | each depicted person's explicit agreement and an adult statement per render; no new render without it |
| Reports leak faces | production reports hold numbers only; contact sheets stay local |
| Endpoint settings still unread (repair flags, timeouts, paused state) | the new `health` fields would expose them; until then the added-time estimate cannot be checked against the timeout |
| Cost of keeping `pass1` | one video file of about 10 MB on the job's local disk, deleted with the work folder (ESTIMATE from the render sizes in `out/`) |

**Not verified in this plan:** that the deployed image equals `release/stable`; any behaviour on a GPU of code not yet written; the location and provenance of `out/mytrend-Rain.mp4`; the photo names behind `out/new_template.mp4`; whether any rendering of the 43 templates succeeds on the current image beyond the records cited.

## 12. Decisions for you

1. **Approve Phase 1** (CPU only, a new Session 4 worktree off `release/stable`, no production, registry, GPU or upload). Phase 1 only analyses video files that already exist on this PC, including kiss renders made under earlier recorded statements; it creates no new depiction. Please confirm that reading is acceptable. Recommended: yes.
2. **Code reuse.** Session 1's checker is uncommitted and Stage 2 decided "reference only". Recommended: port the needed logic with attribution and add the missing tests, rather than import it.
3. **Policy.** Observe first, enforce per template only after a measured false-alarm rate; the evidence-status vocabulary of section 4. Recommended: yes.
4. **Where quality reports live.** Numbers-only JSON beside each output in the existing bucket. Recommended: yes, phase 3.
5. **An easy solo control.** Add one frontal, slow, large-face solo to the validation set, since `taekwondo` is a stress case. Recommended: yes; name the template.
6. **Fix the acceptance criteria first.** Approve writing Q1 to Q8 (section 8.1) into a plan file before any measurement. Recommended: yes.

## 13. Recommended smallest milestone

**Milestone 1: "a measured contact-frame quality gate on `rk_sunset_hug`", in two steps.**

*1a (CPU only, free, no approvals beyond this plan).* Build profile v0 for the five templates and Checker v0 (C1 to C8 offline, plus the new audio lag and the partner-change check on stand-in outputs). Run it on the labelled files that already exist: Session 1's seven calibration renders and the three real `rk_sunset_hug` GPU outputs (12-17 setting C, 12-18 repaired, 12-17 mixed slot), plus the `rk_raining` file once confirmed. **What this proves:** with numbers, whether the new checker finds the known contact defects (frame 172; the mixed-slot moustache on frames 171 to 185; the `rk_raining` range) that the current production check passes, and stays quiet on the clean renders (Q1 to Q6, Q8). **What it does not prove:** that any generated MP4 got better. A measuring instrument is not an improvement.

*1b (one capped GPU session, separately approved, fresh per-person statements).* Render `rk_sunset_hug` twice with the same two photos: the current live settings, and the same settings with the one-frame repair and `pad_after` on (the only change; `pad_after` has never been run on a GPU). Score both with Checker v0 in `observe` mode and with the blind human review of section 8.4. **What this can prove:** a before-and-after difference in flagged and human-confirmed bad frames on one template, plus the checker's measured added seconds (Q7). It would be the first measured statement about generated-MP4 quality in this system, limited to one template and one photo pair. Whether it is an improvement is not known until it is run, and a null result is a valid result.

Why this one: it uses only parts that have measured evidence behind them, it needs no new swapping method (no unproven technique is implemented), it exercises every new component once, and it produces the calibration data every later template needs.

Nothing has been implemented. I am waiting for your review and approval.
