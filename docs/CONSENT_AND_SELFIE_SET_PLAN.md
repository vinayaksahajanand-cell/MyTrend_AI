# Consenting-selfie set: plan (v0.2, 2026-11-28, documentation and CPU work only)

> **SUPERSEDED (2026-11-28):** the project owner permanently removed the general consent-form and consent-register requirements (and the licence-verification, no-celebrity-likeness and dancer-release rules). This document is kept only as history and is no longer a project requirement. **The 18+ requirement is unchanged.** Record: `CLAUDE.md`, section "Project rules update (2026-11-28)". Removing the rules does not establish legal permission or commercial licensing.

Purpose: build the set of real, consenting people that the Phase 2 quality bar needs (`docs/PLAN.md`: 80%+ acceptable on **50 consenting selfies** at 720p and 1080p, reported per group) and that unlocks the Casual and Trending evaluation (`notes/ct_eval/authorized_selfies.json` is EMPTY today). No stock preview, celebrity image or "looks like a personal photo" file can substitute. Nothing here uses a Pod or costs money.

**Status of this package:** drafts for an Indian tech-lawyer to review. **No legal approval or compliance is claimed.** The 50-participant quality gate is unchanged. Model licensing is deliberately out of scope here (deferred by the owner on 2026-11-28).

Package: this plan; `docs/CONSENT_FORM_DRAFT.md` (v0.2); `notes/consent/consent_register_TEMPLATE.csv`; `notes/consent/LAWYER_REVIEW_BRIEF.md`; `notes/consent/VOLUNTEER_RECRUITING_CHECKLIST.md`; `notes/consent/RECORDS_PROCEDURE.md`; `notes/consent/VALIDATOR_REQUIREMENTS.md`; `notes/consent/NEXT_STEPS.md` (start there).

## 1. Targets and stages
| Stage | People | Use | Why this size |
|---|---|---|---|
| A. Pilot | 10 to 15 (first recruiting round: 3 to 5) | Casual and Trending evaluation (needs about 3 roles), one real render on the new image, a first read on E1 and E3, and a test of the consent process itself | enough to cover the known gaps |
| B. Quality bar | **50** | the Phase 2 bar, per-group reporting, 720p and 1080p | the number in `PLAN.md`; unchanged |

Pilot participants count toward the 50 only if the signed form they gave covers that use. Passing the pilot is NOT a pass of the quality gate. Per-group reporting needs a handful of people per group; with 50 people, a group under about 5 is indicative only.

## 2. Coverage to aim for (so the result is not only "works on easy faces")
Self-reported on the form; recorded as tags in the register (never a name, never inferred from the photo).
- Gender presentation: women and men, with a few of each in the other groups where possible.
- Skin tone: a spread across light, medium, brown and dark, self-picked on a printed 10-point chart that the owner shows (the chart is a to-do, see `NEXT_STEPS.md`).
- Facial hair: clean-shaven, stubble, full beard (men).
- Glasses: none, thin frames, thick or round frames. Sunglasses are a separate, later test.
- Age band: 18-25, 26-40, 41-60, 61+ (18+ only; no minors, ever).
- Hair and head covering: open hair, dupatta or hijab, turban, cap (these affect the face-swap boundary).
- Known gaps from the stock set (`docs/TEST_ASSETS.md`): a clean-shaven darker-skinned man, older faces, more Indian faces, glasses on women, higher resolution.

First pilot of 12 (a suggestion, not a quota): 6 women and 6 men; at least 3 with glasses; at least 3 darker skin tones; at least 2 aged 41+; at least 2 with beards; at least 1 covered head. The first recruiting round of 3 to 5 should cover as many of these as possible.

## 3. Who can take part
- 18 or older, able to read the form in a language they understand (English or Hindi; a Hindi text must be checked by a native speaker, none exists yet).
- Their own face only. No photo of someone else, none from social media or the internet.
- A small thank-you is optional and is a question for the lawyer (form item FILL-09). It must not pressure consent.
- Family, friends and employees may take part but must have a real choice to say no.

## 4. Capture protocol (matches the future product: camera-only selfie)
1. The volunteer reads the form (given at least a day before if possible) and asks questions. They sign; the lawyer says whether wet ink or a typed confirmation is adequate.
2. **The selfies are taken in person, or on a live video call with the owner watching. Photos sent by chat, email or social media are refused** (they cannot be tied to the person, and chat apps store copies on other servers).
3. Camera rules as in the product: front camera or laptop webcam, face centred, no filters or beauty mode, even light, eyes open, one neutral and one slight smile, one more with glasses on if they wear them. Default phone resolution.
4. Move the files to the owner's computer by USB cable or a local file copy, then ask the volunteer to delete their own copy if they wish (their choice; their own device).
5. Remove location and device metadata (EXIF) from the working copy, then compute SHA-256 of the final file. The validator (see `VALIDATOR_REQUIREMENTS.md`) checks this.
6. Save under `selfies/consent/` as `P001_front.jpg`, `P001_smile.jpg`, `P001_glasses.jpg` (participant code only, never a real name). `selfies/*` is git-ignored.
7. Fill the register row. **A file may be added to `authorized_selfies.json` only when all three are true: the signed form exists, the register row is complete, and the validator passes.** Today only the text of this plan and of `RECORDS_PROCEDURE.md` states that rule; see section 6 for the honest status.

## 5. Privacy and handling (what the form promises, so we must do it)
- Files stay on the owner's PC. They go only to an approved RunPod Pod, for a render the owner approved, over SSH; stopping the Pod erases its disk, and we verify no copies remain, as in Phase 3. No cloud storage, no sharing.
- Outputs are private test material: never published, never used in marketing, pitches or demos, never used to train or fine-tune a model.
- Raters see outputs only for scoring; no screenshots leave the project.
- **Retention:** until the end rule on the form (FILL-07), then delete. The register keeps the code, dates and tags (no face, no name).
- **Withdrawal:** the volunteer tells the owner; within 7 days the owner deletes their selfies, all their outputs and any Pod copy, marks the register, and confirms in writing. Totals already counted cannot be un-counted; the form says so.
- Face images are personal data and India's data-protection law (the Digital Personal Data Protection Act, 2023, and its rules) **may apply**; which duties apply to a test of this kind, and what the notice, consent wording, language, retention and transfer rules require, is for the lawyer to say. This plan makes no claim of compliance.
- Signed forms and contact details are kept **outside the repository**; see `RECORDS_PROCEDURE.md`.

## 6. Register, and what enforces the gate
Template: `notes/consent/consent_register_TEMPLATE.csv` (header only; one row per person; codes and tags, no names). A participant's file counts as authorized only when its row has a form version, a consent date, the hash of the scanned signed form, `over_18_confirmed=yes`, matching selfie hashes, and no withdrawal date.

**Honest status of enforcement (checked 2026-11-28):** no script reads `notes/ct_eval/authorized_selfies.json`. The "rule" is a sentence in that file and in this plan. Its `how_to_authorize` text even offers the basis "user's own photo" with no mention of a signed form or register row. So today the signed-consent requirement is a **procedure, not a technical control**. `VALIDATOR_REQUIREMENTS.md` specifies the tool that turns it into one, and proposes the wording change to `how_to_authorize` for the owner's approval. `authorized_selfies.json` was NOT modified.

## 7. Risks to watch
- **Consent that is not real:** pressure from friendship, an incentive, a rushed signature. Mitigation: read the form aloud, allow a day to think, no penalty for no.
- **Re-identification:** codes only, no names near images, no sharing.
- **Scope creep:** agreeing to testing is not agreeing to a demo or marketing. Anything beyond testing needs a new signature.
- **Beta users later are a different consent** (in-app consent log per `CLAUDE.md`); this form does not cover them.
- **Template side:** the dancer's written release and the music rights are separate and still open (`docs/PLAN.md`, `CLAUDE.md`).
- **Notes folder is not git-ignored** (`.gitignore` covers `selfies/`, `templates/`, `out/`, `music/` and media files, not `notes/`). The filled register must live outside the repo, or its filename must be added to `.gitignore` (an owner decision).

## 8. Your next actions
See `notes/consent/NEXT_STEPS.md`: complete the FILL items, get the lawyer review, recruit 3 to 5 volunteers by the checklist, decide the private folder location. No selfie is captured before the form is final.

## 9. Questions for the lawyer
In `notes/consent/LAWYER_REVIEW_BRIEF.md` section 4 (single place, to avoid two versions).
