# Consenting-selfie set: where we are and what you do next (2026-11-28)

> **SUPERSEDED (2026-11-28):** the project owner permanently removed the general consent-form and consent-register requirements (and the licence-verification, no-celebrity-likeness and dancer-release rules). This document is kept only as history and is no longer a project requirement. **The 18+ requirement is unchanged.** Record: `CLAUDE.md`, section "Project rules update (2026-11-28)". Removing the rules does not establish legal permission or commercial licensing.

Documentation and CPU work only. No selfie was collected or processed, no volunteer or lawyer was contacted, no Pod or GPU was used, `authorized_selfies.json` is unmodified, the 50-participant quality gate is unchanged, and licensing was not investigated (deferred by you). **No legal approval or compliance is claimed anywhere.**

## 1. Completed work
1. **Reviewed the plan and form** and fixed these problems (originals in `notes/backup_before_consent_step3/`):
   - The form said the dancer video was "original"; the current test templates are stock clips. Reworded to "a short video clip".
   - The form had a sentence about the AI software's licence terms: an unverified licensing claim, so it was removed (licensing is deferred).
   - The plan asserted that the DPDP Act "applies". Reworded to "may apply; the lawyer decides".
   - The plan allowed a 4-band skin-tone pick, the form used a 10-point chart: now one method (10-point chart).
   - The form's bracket notes were mixed with tick-boxes. Now every owner item is `[[FILL-nn: ...]]` (11 items), easy to search.
   - Missing capture rules were added: selfies in person or on a live call, never received by chat or email; no WhatsApp transfer; metadata removal before hashing.
   - Retention, raters and the 7-day deletion now match between plan and form; the lawyer questions live in one place only.
   - The register template gained the columns needed for verification (form hash, capture method, selfie hashes, metadata removed, verified by and date, withdrawal and deletion dates): 23 columns.
2. **Prepared for lawyer review:** `LAWYER_REVIEW_BRIEF.md` (facts, data flow, 10 questions, what is not asked).
3. **Recruiting checklist** for the first 3 to 5 volunteers: `VOLUNTEER_RECRUITING_CHECKLIST.md`.
4. **Secure folder and naming procedure:** `RECORDS_PROCEDURE.md` (separate private folder, code-only names, withdrawal and deletion steps).
5. **Gate verification (task 6), result stated honestly:** the plan and procedure DO require signed consent plus a complete register row before a selfie enters `authorized_selfies.json`. **But nothing enforces it technically today:** no script reads that file, and its own `how_to_authorize` text allows "user's own photo" with no signed form. So it is a written rule only until the validator exists.
6. **Next-stage technical requirements:** `VALIDATOR_REQUIREMENTS.md` (15 checks V01 to V15, commands `validate`, `authorize`, `preflight`, `revoke`, `selftest`, a synthetic-data test plan, acceptance criteria, and a proposed change to the `how_to_authorize` wording that I did NOT apply).

## 2. The placeholders you must complete (all in `docs/CONSENT_FORM_DRAFT.md`)
| ID | What to write | Needs |
|---|---|---|
| FILL-01 | Your full name | you |
| FILL-02 | Capacity: individual, sole proprietor or company name | you / lawyer |
| FILL-03 | Email and phone you will answer for questions and withdrawal | you |
| FILL-04 | Where files are stored (only what is true) | you |
| FILL-05 | What RunPod can tell you about where the computer is | you check RunPod's own terms |
| FILL-06 | Names or roles of everyone who will see the videos, including you | you |
| FILL-07 | The end rule for retention (proposed: end of the test or 6 months after signing, whichever is first) | lawyer to confirm |
| FILL-08 | Where signed forms are kept (the private location) | you |
| FILL-09 | The thank-you wording, or delete the line | lawyer first |
| FILL-10 | Your real protection (disk encryption, strong password, no cloud sync) | you, and do it |
| FILL-11 | Which skin-tone chart you will print and show | you |

After filling: `grep FILL- docs/CONSENT_FORM_DRAFT.md` must show nothing; update the version number; remove the DRAFT box only after the lawyer's changes.

## 3. Decisions waiting for you
| ID | Decision | My recommendation |
|---|---|---|
| D1 | Approve `VALIDATOR_REQUIREMENTS.md` (or change it) | approve; build it after the form is final |
| D2 | Approve changing the `how_to_authorize` wording in `authorized_selfies.json` (section 5 of the spec) | approve, so a manual entry is no longer valid |
| D3 | Where is `<PRIVATE>` (an encrypted, non-synced folder)? | a BitLocker-protected drive or container, not under OneDrive |
| D4 | Do you take part as participant P001? | yes: same form, same checks, no special case |
| D5 | Keep the live register in `<PRIVATE>`, or add its filename to `.gitignore`? (`notes/` is not git-ignored) | keep it in `<PRIVATE>` |
| D6 | Proceed with volunteers before the lawyer replies, or wait? | wait; consent forms are cheap to fix before use and costly after |
| D7 | Keep or drop the head-covering and gender tags (question 4 in the brief) | keep as optional until the lawyer answers |

## 4. Your next actions, in order
1. (30 min) Fill FILL-01 to FILL-11; make the folder and encryption in D3 and FILL-10 real.
2. (10 min) Send the form and `LAWYER_REVIEW_BRIEF.md` to your lawyer. This is your action; I contact no one.
3. (20 min) Read the checklist and shortlist 3 to 5 people by the coverage list (do not ask them to sign yet).
4. Print the skin-tone chart (FILL-11) and the forms once the form is final.
5. Tell me your answers to D1 to D7. After D1 and D3, I build and test the validator on synthetic data (CPU only, no real faces).
6. Still pending from you from earlier: the Session 6 and Session 5 ratings (a reminder is saved).

## 5. What I will not do without you
Collect or process any selfie; edit `authorized_selfies.json`; contact anyone; start any Pod; change the 50-person gate; claim legal approval.

## 6. Files in this package
`docs/CONSENT_AND_SELFIE_SET_PLAN.md` (v0.2), `docs/CONSENT_FORM_DRAFT.md` (v0.2), `notes/consent/`: `consent_register_TEMPLATE.csv`, `LAWYER_REVIEW_BRIEF.md`, `VOLUNTEER_RECRUITING_CHECKLIST.md`, `RECORDS_PROCEDURE.md`, `VALIDATOR_REQUIREMENTS.md`, `NEXT_STEPS.md`.
