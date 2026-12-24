# Batch quality system (built 2026-12-18, local CPU only)

A reusable way to check and improve the face-swap quality of EVERY active template, and of every template added later, without testing them one by one by hand.
Nothing here changes a live template, starts a GPU, builds or pushes an image, or copies a template or photo to another machine. It reads files on this PC and writes a report.

## What it is

| Piece | File | Job |
|---|---|---|
| Pure logic | `scripts/quality/quality_core.py` | geometry, tracking of the people in a template, which photo goes on which person, template features, classification, grading rules |
| Profiles and plan | `scripts/quality/profiles.py` | the setting ladder per category, the REJECTED settings with their evidence, the settings-change plan |
| Image-side checker | `scripts/quality/qc_image.py` | runs in the worker image (FaceFusion's own face finder, CPU): `scan` a video, `check` an output against its template and the photos |
| Batch scanner | `scripts/quality/batch_scan.py` | reads the registry, finds each template file on this PC, scans, classifies, checks the renders you list, writes the report and the plan |
| Tests | `scripts/test_quality.py` | 79 tests of the pure parts (`python scripts/test_quality.py`, also warning-clean under `-W error::ResourceWarning`) |

`qc_image.py` is the generalised form of `confirm015_check.py` (the rk_sunset_hug-only checker): no template name, frame number or photo name is written into it. The old file is untouched.

## How to run

```
python scripts/quality/batch_scan.py --registry <registry.json> [--catalog <catalog.json>] --out <folder>
        [--image mytrend-worker:sls-repair-2] [--search-dirs out,templates] [--manifest renders.json]
        [--stride-tpl 4] [--stride-render 2] [--score 0.15] [--only id1,id2] [--no-scan] [--state state.json] [--record]
```

- `--registry` is the published registry (`registry.json` of the admin store; a read-only copy of the metadata is fine, no video is needed for it).
- Template files are looked up ON THIS PC by their sha256 / file name in `--search-dirs`. A template that is not here is listed under "Not scanned" and is **never fetched from the server**.
- `--manifest` lists rendered outputs to check (format in the script header). One manifest entry per template; `window: true` marks an excerpt that starts at template frame `offset`.
- `--no-scan` classifies from the registry only (no docker).
- CPU cost: about 1 s per scanned frame per video. A template scan at stride 4 is about 1.5 minutes; a render check at stride 2 about 5 minutes for 245 frames.

## Statuses

`PASS`, `FAIL`, `NEEDS VISUAL REVIEW` come from a rendered output when one was checked. Without a render, the TEMPLATE scan gives a status marked "(template only, no render yet)": it says the swap can find the people on the clip, not that a render looks good.
`NO RENDER` = no output to check. `NOT SCANNED` / `NO DATA` = the template file is not on this PC and nothing was rendered. A check that cannot run is never a PASS.
Overall rule: any FAIL = FAIL; else any NEEDS VISUAL REVIEW = NEEDS VISUAL REVIEW; else PASS (N/A checks do not count).

## The render checks (what the old K criteria became)

| Check | Old | What it measures | PASS / FAIL (initial thresholds, `quality_core.DEFAULT_THRESHOLDS`) |
|---|---|---|---|
| FORMAT | R3 | frames (within 10), size, fps, colour tags, audio against the template | FAIL on size / fps / more than 10 frames apart; review on small differences (a template without colour tags is not a difference) |
| FACES | K9 | output frames with fewer faces than people (template faces on the same frame) at detector 0.15 | PASS up to 1 % of frames (at least 2), FAIL from 3 % (at least 7) |
| ORIGINAL | K8 | a person keeps the ORIGINAL face (changed pixels in the person's template face box under 20 %) | PASS up to 1.5 %, FAIL from 4 % |
| IDENTITY | K13 | ArcFace cosine of the face on each person's template box to that person's photo, at least 0.10; faces apart and faces touching are graded separately | apart: PASS 90 %, FAIL under 60 %; touching: PASS 80 %, FAIL under 45 % |
| WRONG_PERSON | K13 | a face looks MORE like the other photo (cos to the other photo at least 0.20 and 0.15 above its own). **Scored on frames where the faces are apart only**: touching faces cross-match even on clean renders (16-18 frames on both clean GPU renders, 2026-12-18), so those frames are counted as information. N/A when the faces touch on almost every frame; the touching frames are then judged by IDENTITY and CONTAMINATION. | PASS up to 1.5 %, FAIL from 5 % |
| CONTAMINATION | K11 | new dark pixels on a lower face (the template does not have them) AND beyond what the customer's own photo has (a bearded customer is not flagged) | PASS up to 1.5 % of frames and none over 0.15, FAIL from 4 % |
| FLICKER | K12 | frame-to-frame change of the residual to the template; a spike is over max(2.0, 4 x median) | any spike, or a mean over 1.25 x a baseline render's, = NEEDS VISUAL REVIEW, never FAIL (1.25 because a render that went through the one-frame repair is re-encoded and measured x1.11) |
| CONTACT | K10 | frames where the two faces touch = the two MOUTH centres closer than 0.25 mean face widths (`MOUTH_CONTACT_RATIO`, measured on rk_sunset_hug: 0.36-0.49 apart, 0.15-0.22 in the kiss; face boxes overlap 20-50 % on every frame there and cannot be used); needs both faces matched on them | NEEDS VISUAL REVIEW if more than half are unmeasurable; the contact sheet shows them |

A frame counted by a scan stands for `stride` frames. Pixel checks (ORIGINAL, CONTAMINATION, FLICKER) look at every frame.
FAIL and NEEDS VISUAL REVIEW renders get a contact sheet (template left, output right, caption = the check that picked the frame); `review/index.html` shows all of them together.

## Categories and profiles

| Category | How it is decided | Default |
|---|---|---|
| `solo` | registry `faces` = 1 | KEEP (solo works today); ladder only after a render FAIL |
| `duo_apart` | 2 people, mouths close on under 10 % of scanned frames | KEEP unless a render FAILs |
| `duo_hug` | 2 people, touching on 10 % or more, or a hug / dance name | rung A unless nothing is rejected |
| `duo_kiss` | touching 10 % or more with a kiss name or category, or 60 % or more | same as hug |
| `group`, `unknown` | 3+ people, or no `faces` number | NEEDS HUMAN |

"How sure": `measured` (from a template scan) or `name only` (id / catalogue category only; no file on this PC). Flags from the scan: `small_face`, `profile_heavy`, `fast_motion`, `long_contact`, `face_loss_risk`, `extra_faces`.

Hug / kiss ladder (`profiles.py`): **A** occlusion + detector 0.15 + plain position (rk_sunset_hug setting C), **B** occlusion_many (optional, motion-blurred hands), **C** a separate part for the contact frames (a person approves the frame ranges). A rung already tried for a template (state history) is never proposed twice; after the last rung the item is NEEDS HUMAN.

**Rejected for hug / kiss templates (never proposed, with evidence):** mask `box` (identity corruption at the kiss), mask `region` (moustache leak in video; the rk_we_one render of 2026-12-18), detector 0.35 or the default 0.5 (pass 2 loses the man's face), the default face selection and tight reference slots (breaks on turned faces; his beard on her), and the contact pack (identity loss on every kiss frame). Most evidence comes from ONE template (rk_sunset_hug) and one pair of photos: a starting point, not proof.

**Preserved:** `rk_sunset_hug` is locked (validated on real GPU renders); the plan only changes a template that carries a rejected setting or whose render FAILed. Everything else is KEEP. The Session 1 one-frame repair (`worker/repair.py`, `OUTPUT_REPAIR_FRAMES`, `OUTPUT_REPAIR_PAD_AFTER`) is untouched; it is a global worker setting, not a per-template one, and it fixes only an isolated bad frame.

## The plan (`SETTINGS_PLAN.json`, `BATCH_REPORT.md`)

Per template: action (`KEEP`, `CHANGE`, `ESCALATE`, `HUMAN REVIEW`, `NEEDS HUMAN`), the target settings, why, and the exact admin API calls it would make (`render-settings`, `face-selection`, `publish`). **It is a plan only.** Three tiers:

- **Shared change**: same category and target, measured by a template scan, no flag that blocks sharing.
- **Provisional shared change**: the same change for templates known only from their name and registry entry (the file is not on this PC). One group, but confirm it with a template scan or the first render before it is applied.
- **Exceptions**: a change is proposed but should not be applied as a group, with the reason (for example `extra_faces`, a third face in the clip).

A template whose own scan FAILs (the people are found on under half of the frames) with nothing rejected is `HUMAN REVIEW`, not a plain KEEP: render it once and read the result before trusting any setting.

## Automatic detector floor (planner only)

**Why.** On `rk_we_one` the detector at 0.15 also accepts a false detection (score 0.19-0.28, bottom edge of the frame, near the burned-in label; no third person). The worker picks faces by `--face-selector-order left-right` / `right-left`, and FaceFusion sorts by the LEFT EDGE of each face box (`sort_faces_by_order`, read in the worker image), so a false box at the edge can take a slot ahead of the real face. That follows from the code; it has not been seen on a render. A lower detector finds more genuine faces at the kiss (rk_sunset_hug: 0.35 loses the man's face), a higher one removes false faces: the rule looks for a score that does both, per template.

**The rule** (`profiles.detector_decision`, data from `quality_core.detection_stats`). The scan tracks the two people through the clip; a detection on a person is GENUINE, any other detection is FALSE (so a weak genuine face is never mistaken for a false one by its rank). Scores are tried lowest first on the admin grid (0.15 to 0.45, step 0.05); the first one that clears ALL of these is chosen:

1. not in a rejected range for hug / kiss (0.35 and above: the second pass loses the man's face at the kiss on rk_sunset_hug) and did not FAIL a render before (state history);
2. at least 0.05 above the whole false-detection distribution: `max(highest, mean + 2 sd)` with 3 or more false detections, `highest + 0.10` with fewer; no false detection seen = no constraint;
3. at most 0.78 x the weakest genuine face (0.78 = the 10th percentile of pass-1-output score / template score for the weaker face on rk_sunset_hug, measured on CPU; one clip). When the scan skipped frames, 0.18 is first taken off the sampled minimum (rk_sunset_hug's weaker face is 0.25 on every frame but 0.43 on every 4th frame; with it a 4th-frame scan gives the same limit as the every-frame scan).

| Decision | Meaning | Plan |
|---|---|---|
| SAFE 0.15 | the validated score clears every rule | proposed as before |
| UNVALIDATED CANDIDATE | a higher score clears every rule, but only 0.15 has ever been proven on a real render | CHANGE marked `unvalidated`, kept out of shared groups, one render check needed |
| NO SAFE THRESHOLD | no score clears every rule | **KEEP, nothing proposed, flagged "Needs administrative review"**; the closest candidate is described as a by-hand test only. The one exception is the mask-only proposal below |
| NO DATA | no scan, fewer than 12 scanned frames, or unreadable scan data | proposal unchanged; the published settings are not touched |

**It never touches rendering.** This is a local planning tool: it is not imported by the worker, the API or the frontend (a test, `PipelineSeparation`, searches `worker/`, `web/lib`, `web/app` and `frontend/src` for any reference), it adds no runtime check, no hard failure and no waiting state, and a missing, partial or malformed scan produces NO DATA and an unchanged plan, never an error. It only writes `SETTINGS_PLAN.json` / `BATCH_REPORT.md`; nothing is applied or published automatically. For hug / kiss templates whose file is on this PC the scanner rescans at every frame once (`--refine-stride 1`, cached; `0` = never) before the rule decides, because a scan that skips frames misses false detections (rk_we_one: 4 found at every 4th frame, 11 at every frame) and the weak end of the genuine faces.

**Results on the templates on this PC (every-frame scans, 2026-12-18):**

| Template | Decision | Genuine faces (min / limit) | False detections | Plan |
|---|---|---|---|---|
| `rk_sunset_hug` (validated) | SAFE 0.15 | 0.25 / 0.20 | none on 245 frames | locked, KEEP; the rule reproduces the validated outcome independently (0.20 above the limit, 0.35 rejected) |
| `rk_london_kiss` | SAFE 0.15 | 0.70 / 0.54 | none on 245 frames | CHANGE: Occlusion, 0.15, position (measured shared change) |
| `rk_duo_sunset_hug_kiss` | SAFE 0.15 | 0.37 / 0.29 | none on 294 frames | already on 0.15: KEEP |
| `rk_we_one` | NO SAFE THRESHOLD | 0.65 / 0.51 | 11, scores 0.155-0.304, bottom edge | detector unchanged; **mask-only proposal: region -> Occlusion, UNVALIDATED, one render check required**; administrative review |
| `rk_love` | NO SAFE THRESHOLD | 0.69 / 0.54 | 2 (frames 240-241, 0.176-0.188, bottom edge) | KEEP, administrative review; **no mask-only proposal** (its mask is already Occlusion, nothing on file supports changing it); only 2 samples, so the margin is widened |
| 9 other hug / kiss templates | NO DATA | - | - | proposal unchanged, provisional group; the published settings are not touched |

### Mask-only proposal (planner only, UNVALIDATED)

When no safe detector score exists, the planner may still propose changing **only the mask**. It does so only when BOTH hold:
1. the published mask is itself a rejected setting for the category (`box`, or `region`, which leaked the man's moustache onto the woman in video), and the category's first rung uses a different mask (Occlusion);
2. the data rules support the detector score that is **published now** (None means the default 0.5): it is at least 0.05 above the false detections' upper bound and not above the genuine-face limit.

What the proposal keeps exactly as published: the detector score, the face selection (left/right position), the enhancer, the mask blur and the mask padding. The call it describes is `POST .../render-settings` plus `publish`, and **never** a face-selection call. The admin endpoint replaces ALL render fields (`parseRenderSettings`), so the body lists every published field, not only the mask.

Marked `unvalidated` and `render_check_required`; it stays out of the shared groups and the report lists it under "Unvalidated proposals that need ONE render check". If either condition fails the template stays KEEP with administrative review and a reason saying which one failed.

For `rk_we_one` the published default 0.50 passes both rules (0.144 above the false detections, only **0.005** under the genuine-face limit 0.505), so the proposal is Occlusion with everything else unchanged. That margin is thin and the default score sits in the range rejected on rk_sunset_hug (where the man's face scored 0.25); here the weakest genuine face scores 0.65, but this is an inference from a scan, not a render result. `rk_love` gets no such proposal. Nothing is applied: the plan is a description of calls, never executed by the planner.

## Batch report format

`<out>/BATCH_REPORT.md` (read it first), `batch_report.json` (everything, for tools), `SETTINGS_PLAN.json` (the plan and the admin calls), `review/index.html` (every FAIL / NEEDS VISUAL REVIEW contact sheet on one page), `results/<id>/result_<label>.json` + `sheet_<label>.png`, `cache/` (template scans, reused only when stride, detector score, scan version and frame range match).
`BATCH_REPORT.md` has: a status count; one table row per active template (category and how sure, people, current mask / detector / face selection, TEMPLATE scan, RENDER, STATUS, plan); the render checks for every checked render; the template scan findings; the templates not scanned; and the settings-change plan.

## How new templates are handled

Any registry entry is processed the same way: classify, propose rung A only if it carries a rejected setting, render once, check, escalate on FAIL, stop at NEEDS HUMAN. `--state` / `--record` keep the history of tried settings per template (by id and sha256) so an experiment is never repeated. What is NOT built yet: the step that applies a plan to the admin (needs the owner's approval of the first batch and the token), the GPU session that renders every template once, and a publish-time hook that runs the template scan automatically.

## Prompts

FaceFusion is not prompt-driven: the swap takes a photo and the settings above, so a per-template text prompt has nothing to act on. A prompt would only matter for a diffusion video-editing engine (for example Wan-Animate, JoyAI, a Flux head-swap), which is a separate engine and was not found practical in the earlier feasibility reports. If one is ever added, its prompt belongs in the same per-category profile.

## CPU test results (2026-12-18, nothing left this PC)

Unit tests: 45 pass. Image used: `mytrend-worker:sls-repair-2` (CPU), photos `testing123.jpg` (left) and `hardik.jpg` (right), the owner's statement of consent on record for this test.

**1. Calibration on 41-frame excerpts of rk_sunset_hug (frames 165-205), five CPU renders with known quality**

| Render | Known from the earlier K tests | Checker |
|---|---|---|
| plain position + 0.15 (clean) | K8 0, K11 0.101 on 1 frame, K13 11 of 11 | **PASS** |
| best CPU render | same | **PASS** |
| plain position + 0.35 | K8 7 frames, K11 0.186 on 6 | **FAIL** (ORIGINAL 7 frames; CONTAMINATION 6 frames; identity review) |
| live setting (0.35) | same | **FAIL** (same) |
| mixed reference + 0.15 | K11 0.246 on 15, K13 1 of 11 | **FAIL** (CONTAMINATION 15 frames; FACES, IDENTITY review) |

**2. The two real GPU renders of rk_sunset_hug (full 245 frames)**

| Render | Checker |
|---|---|
| 12-17, setting C | **NEEDS VISUAL REVIEW**: one frame with a dark patch on the lower face (frame 172, the known defect); everything else PASS |
| 12-18, with the one-frame repair | **PASS**: 0 faces missing, 0 dark-patch frames, flicker x1.11 against 12-17 (under the 1.25 limit) |

**3. The whole catalogue (43 active templates):** after the owner approved copying `rk_we_one` and `rk_london_kiss` from the server to this PC (read-only, sha256 checked against the registry, in `out/batch_quality/server_templates/`), 15 template files are on this PC: PASS 6, NEEDS VISUAL REVIEW 8, FAIL 1, NO DATA 28 (the other 28 are classified from the registry by name). Plan: `rk_london_kiss` (measured: 100 % found, mouths close on 36 % of frames, 2 faces on every frame, no false detection on any of 245 frames) is the first MEASURED shared change (Occlusion, detector 0.15, position); 7 more templates (`rk_hug_kiss`, `rk_late_night`, `rk_mirror`, `rk_raining`, `rk_sunset_romance`, `rk_wall_kiss`, `rk_we_only`) share it provisionally (name only, no detector decision possible); `rk_love` and `rk_we_one` are KEEP + administrative review (NO SAFE THRESHOLD, see the detector floor); `boxer` is HUMAN REVIEW (both people found on only 11 % of its frames); `rk_sunset_hug` is locked; everything else KEEP.

**rk_we_one measured (2026-12-18).** Both people are found on every frame (genuine scores 0.65-0.81, faces 39 % of the width, mouths close on 34 %). A false detection appears at the very bottom edge of the frame (sleeve, hand and the burned-in label area; there is no third person): 4 of 62 frames on a 4th-frame scan (highest 0.278), but **11 frames on an every-frame scan (103-107, 110, 112, 176, 195-197; scores 0.155-0.304)**. At detector 0.15 it is accepted and, with the `right-left` slot order for photo 2, sorts before the woman (its left edge is further right), so on those frames photo 2 would be applied to the false box. The planner's blanket 0.15 is therefore NOT safe for this template, and neither is 0.30: one false detection scores 0.304. The automatic detector floor below turns this into KEEP + administrative review.

**Calibration finding, fixed.** The first version of WRONG_PERSON counted frames where a face looked more like the other person's photo and called both clean GPU renders FAIL (16-18 frames each, the same as the bad renders). While two faces overlap, each face box legitimately matches the other photo, so WRONG_PERSON is now scored on frames where the faces are apart only. The kiss frames are judged by IDENTITY and CONTAMINATION, which separated all five calibration renders correctly. CONTACT also changed from "boxes overlap" (true on every frame of the clip) to "mouths close".

## Limits (be honest about them)

- Thresholds come from rk_sunset_hug (CPU renders and two GPU renders, one pair of photos), and the contact threshold (mouths under 0.25 face widths) from one clip. Recalibrate after the first batch on other templates.
- The detector rule has only been checked against ONE known outcome (rk_sunset_hug: 0.15 works, 0.35 does not). Its constants (margin 0.05, pass-2 factor 0.78, sampling allowance 0.18) come from that clip and one pair of photos; the false-detection effect on the slot order is derived from the FaceFusion code, not seen on a render; a false detection that falls only between sampled frames is invisible to a coarse scan (hug / kiss templates are rescanned at every frame to avoid this, other templates are not evaluated); scores below the scan floor (0.15) are unknown. Both flagged templates need a decision by a person.
- The template scans of `rk_we_one` and `rk_london_kiss` are measured, but no render of either has been checked yet: the owner's `out/new_template.mp4` (rk_we_one, stubble on her face) needs the two photo names it was made with before the checker can judge it.
- The mask-only proposal for `rk_we_one` rests on the CPU video excerpt of 2026-12-16 (region leaks the moustache; Occlusion did not) and on a 0.005 detector margin. A CPU render check on 2026-12-21 (full clip, both masks) FAILED for Region and for Occlusion alike: the man keeps the template face and pass 1 puts his photo on the woman, so the mask-only proposal is not supported (see `out/we_one_mask_check/`); treat it as rejected until the pass-1 face selection on this clip is understood.
- The image-side code (`qc_image.py`) has no unit tests of its own; it is exercised only by these CPU runs.
- Contact sheets show real faces; they stay in the local out folder.
- The identity measure is noisy while two faces overlap; that is why those bands are wider and why a contact sheet exists.
- CONTAMINATION compares with the customer's photo and the template, not with what the person "should" look like; a very unusual customer photo can fool it.
- Only templates whose file is on this PC can be scanned. The rest are classified by name and registry and marked so.
