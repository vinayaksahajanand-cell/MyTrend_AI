# Common engine-comparison protocol, CPU driver and blind review sheet (Session 4)

Date: 2026-12-24. Status: **prepared, CPU only, not registered, never run on a real engine output.**
No GPU, Pod, model download, paid API, upload, worker change, deployment, push or production change. Nothing is committed. SF1 and SM1 stay `adult_18plus=pending`; the consent preflight still BLOCKS both files, and the driver will not measure while it does.

Code: `.worktrees/session4-quality/scripts/engine_compare/` (7 files, 1,284 lines) and `scripts/test_engine_compare.py` (676 lines, 46 tests). Branch `session4/quality-phase1`, uncommitted.

## 1. What already exists (reused, not rewritten)

| Need | Existing piece | Owner |
|---|---|---|
| Two-person window: identity per person, wrong-person, flicker, both-faces, background change | `scripts/quality_benchmark/m2_fullclip.py`, `bm_background.py` | Session 2 |
| Solo identity | `scripts/identity_measure.py` | main checkout |
| Does the partner's face region change on a one-person render | `template_quality/qc_image.py partner`, run in the worker image | Session 4 Phase 1 |
| Structure, decode and audio checks | `template_quality/newchecks.py` | Session 4 Phase 1 |
| Windows, go/no-go gates, kill rule, 12-line GPU checklist | `out/session2_advanced/ADVANCED_ENGINE_GPU_READINESS.md` | Session 2 |
| Outside-the-matte and own/partner-hull definitions | Session 3 W-criteria (`omp_eval.py`, `score.py`) | Session 3 |
| Consent gate | `scripts/consent_validate.py` | main checkout |
| Pre-registration and blind-sheet patterns | Phase 1 `PRE_REGISTRATION.sha256`, `make_review_sheet.py` | Session 4 Phase 1 |

## 2. What was added

| File | Job |
|---|---|
| `criteria_v1.json` | The protocol as data: 3 windows, seeds, common encode, 25 gates, 2 stages, 11 fairness rules. |
| `ec_core.py` | Manifest rules, parsers for the tools above, gate maths, outcomes, tables. No models. |
| `ec_tools.py` | Builds the command lines of the existing tools; consent preflight; the 14 pinned files. |
| `window_extra.py` | **The only new measurement:** change outside the engine's matte union. |
| `blind_sheet.py` | Engine-blind sheet, separate key, media export, import. |
| `compare.py` | `verify`, `register`, `plan`, `measure --execute`, `grade`, `sheet`, `human-import`. |
| `example_manifest.json`, `README.md` | Two declared engines, zero runs; how to use. |

Everything the owner listed is covered: identity (solo and two-person), partner contamination (hull change and wrong-person), background and body (outside-the-matte, background change), flicker, audio, resolution/frame count/fps (structure gate), processing time (wall time, load time, VRAM, a 245-frame extrapolation marked ESTIMATE) and failure rate (first-attempt and final, Wilson 95 %).

## 3. How the comparison works

**Fixed windows (29 frames each, same photos, same cut for every engine):**

| Window | Source | Frames | People | Photos |
|---|---|---|---|---|
| W1_control | `taekwondo` 1080x1920, 30 fps, has audio | 40-68 | 1 | SM1 |
| W2_overlap | `rk_raining` 243-frame source, 768x1344, 24 fps | source 109-137 | 2 | left SM1, right SF1 |
| W3_profile | `rk_london_kiss` 245-frame, 768x1344, 24 fps | 200-228 | 2 | left SF1, right SM1 |

**Seeds:** primary 20261224 is the only one gated. Two variance seeds (20261225, 20261226) exist for W1 only and are reported, never used to rescue a failure. A deterministic engine declares `deterministic: true` and has seed `null`. One retry, only after a `crash`, same seed; none after OOM or a bad output.

**Steps:** manifest of runs (one entry per attempt) -> `verify` -> `plan` (prints commands, runs nothing) -> `measure --execute` (refuses unless the manifest is clean, the protocol is registered and the consent preflight passes for every photo) -> `grade` -> `comparison.csv` / `comparison.md`. Engines hand over lossless output and the driver encodes it once (libx264 crf 5), so no engine is helped by its own encoder.

**Gates (predetermined, in `criteria_v1.json`):**
- **S0 (control window W1):** run ok, 900 s limit, structure equal to the window, nothing changed outside the matte before encode and p99.9 <= 2 after, identity carried on >= 90 % of frames, human: no face scored 0 and no broken face. Audio is reported, not required.
- **S1 (windows W2 and W3):** own-face change >= 0.12 on >= 90 % of frames, partner-face change <= 0.06 on >= 95 %, human: 0 of 12 frames with partner features and <= 2 of 29 broken, painted-area jump p95 <= 0.10, flicker <= 1.15 (W2) and <= 1.30 (W3), no wrong person on any frame, identity on every non-contact frame, both faces found on every frame.
- S1 only counts after S0 is GO. Any failed no-go gate decides the stage even while other gates are open.
- Denominators are all 29 frames. A frame an engine did not deliver or a tool could not measure counts against it.

**Machine and human are separate.** Machine results go to `machine_results.json`, human gates to `human_gate_results.json`, ratings to `human_results.json`. There is no approval field and no combined score. The table shows a combined *research-evidence* outcome (GO_RESEARCH_EVIDENCE / NEEDS_WORK / NO_GO / PENDING), which means only "the gates for this stage passed on 29-frame windows". It never means release or premium quality, which need at least 120 frames.

**Blind sheet:** rows get neutral codes (R-0001...) in a fixed shuffle; the engine, run and arm live only in a separate key. Each row is a side-by-side image [template | output]. Six template-only anchor rows and four repeated rows per engine check the reviewer's consistency. "Unsure" counts against the engine. Ratings are tied to the output's SHA-256; if an engine is re-rendered after the review, its human gates go back to PENDING_HUMAN. Size: 51 rows for one engine, 96 for two, 141 for three with 4 contact frames in W3. If every W3 frame counts as contact, plan on roughly 70 rows per engine. Review time is UNKNOWN (ESTIMATE: one to two hours for two engines). The reviewer can still guess an engine from its look, so the blind is partial.

## 4. What was checked (and what was not)

- **46 tests pass** (44 in the isolated interpreter, which has no OpenCV; the other 2 run under `py -3.12`). Real files: Session 2's Tier 0 results and Session 4's Phase 1 partner documents. Real ffmpeg on synthetic faceless clips: common encode, truncated-file detection, audio check, media export. I broke the core logic on purpose eight ways: seven were caught at once, the eighth (frame denominators) got through, which showed a weak test; after I strengthened it, all eight are caught. The two later fixes below were checked the same way.
- **CLI smoke runs:** `verify`, `plan` (with the real consent preflight, BLOCKED for both photos), `grade` on empty and synthetic manifests, `sheet --export-media` (92 files, no engine name in any file name or the sheet), `human-import`, `grade --human`. Registration, refusal to register twice and tamper detection worked on a scratch file; the real registration file does not exist.
- **Bugs found and fixed this session:** `grade` silently ignored a `--human` path that did not exist (now an error); ratings were not tied to the file the reviewer saw (now bound to its SHA-256); `measure --execute` would have run with the protocol **not registered**, because "not registered" is a status and not a `verify` problem (now it refuses). Each has a test that fails without the fix.
- **Not verified:** the `m2_fullclip` parser matches Tier 0's `metrics` block, not a fresh full-clip run; the `identity_measure` parser was written from the script's code, not a real result; `measure --execute` has never run; no engine output of any kind has been graded; **no human has rated a single frame**. The thresholds come from the readiness report and Session 3, not from calibration on real engine output. The synthetic ratings I used to test the import carry the reviewer name "PLUMBING TEST (not a person)" and live only in the scratch folder.

## 5. Limits and problems the owner should know

1. **W3 may have no non-contact frames.** Tier 0 found all 20 frames of `rk_london_kiss` 200-219 in contact. The gates for identity on non-contact frames (L2a, L2b) come out NOT_RUN when there are none, never a pass, so S1 could not reach GO. Choices: shift W3 to include more non-contact frames, or drop L2 and rely on the wrong-person gates. I did not change it.
2. **The identity numbers can favour FaceFusion.** Its swapper is built on ArcFace embeddings, and so is the machine identity measure. A second, unrelated recogniser needs a model download and your approval. Until then, the blind human review is the real comparison.
3. **W7 (edge-gradient test) is not implemented;** Session 3's version is not reusable code. Hair and head fit are rated by the human pass but never gated.
4. **The outside-the-matte gates need a matte from the engine wrapper.** An engine with no matte gets NOT_RUN there, so its stage stays PENDING instead of passing. The "before encode" definition in `window_extra.py` uses the same union as the "after encode" one; I did not re-read `omp_run.py` to confirm it matches Session 3's.
5. **FaceFusion has no render on these exact windows.** Tier 0 covers `rk_london_kiss` frames 200-219 only. A fair comparison needs FaceFusion runs on all three windows, which the readiness caps (written for DreamID-V alone) do not include. Its time on these windows is UNKNOWN.
6. **The `taekwondo` template file is not on this PC** (176 frames, registry SHA starts `497385ad`). Only a 12-frame, no-audio stand-in exists, so W1 cannot be cut yet. The live `rk_raining` copy is also not here; the plan uses the 243-frame source.

## 6. Approvals needed before the first GPU benchmark

| # | Needed | Status |
|---|---|---|
| 1 | Your written statement that SF1 and SM1 are depicted as adults (18+), and that their use is extended to this evaluation (`taekwondo`, `rk_raining`, `rk_london_kiss`, private technical use only). The current record covers the Milestone 2 benchmark only. Then `consent_validate.py` must pass for both. | **BLOCKED** (both) |
| 2 | Accept this protocol; then I run `register` once (hashes `criteria_v1.json` and 14 tool files). A change after that is `criteria_v2`. | open |
| 3 | A named human reviewer. | none |
| 4 | Licence position for DreamID-V: research evidence only, since its weights licence is contradictory. | open |
| 5 | W3 choice from section 5, item 1. | open |
| 6 | `rk_raining` input: the 243-frame source (recommended) or the live copy. | open |
| 7 | Get the `taekwondo` template file (a download from live storage, which you must allow). | open |
| 8 | Engine wrapper work for DreamID-V (supplied-condition wrapper, cut and hashed windows, pose/mask videos, composite step and mattes): CPU work, but it cannot be tested on real weights before a Pod exists. | next CPU task |
| 9 | Pod, rate and caps. The readiness report's proposals, **ESTIMATES, nothing approved**: S0 45 min / $0.45, then S1 70 min / $0.70, A40, separate approval each, you deploy the Pod, stop never terminate. Add FaceFusion baseline time (UNKNOWN). | open |
| 10 | About 19 GB weight download onto the Pod, and whether to stage it on the network volume (a paid-storage change). | open |
| 11 | Optional: a second face recogniser (model download). | open |

**I will not start any GPU test automatically.** The next step is your answers to items 1-7.
