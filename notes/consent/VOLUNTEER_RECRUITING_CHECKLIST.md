# Checklist: recruiting the first 3 to 5 volunteers (2026-11-28)

> **SUPERSEDED (2026-11-28):** the project owner permanently removed the general consent-form and consent-register requirements (and the licence-verification, no-celebrity-likeness and dancer-release rules). This document is kept only as history and is no longer a project requirement. **The 18+ requirement is unchanged.** Record: `CLAUDE.md`, section "Project rules update (2026-11-28)". Removing the rules does not establish legal permission or commercial licensing.

Rule zero: **no selfie is taken and no volunteer is asked to sign until the form is final** (all `FILL-` items done and the lawyer's changes applied, or you decide in writing to proceed on your own responsibility). Asking someone whether they might be willing, without any photo, is fine.

## A. Before you approach anyone
- [ ] `docs/CONSENT_FORM_DRAFT.md` final: no `FILL-` left (`grep FILL- docs/CONSENT_FORM_DRAFT.md` shows nothing), version number updated.
- [ ] Printed copies of the form (2 each: one signed copy stays with you, one with the volunteer), plus the skin-tone chart.
- [ ] Private records folder ready and encrypted (`RECORDS_PROCEDURE.md`).
- [ ] Blank register copied to its private location.
- [ ] A way to take the selfie that you control (your laptop webcam or a phone you own), and a USB cable.
- [ ] Participant codes P001 to P005 reserved in your private notes.

## B. Choosing the first 3 to 5 (cover the known gaps first)
Pick people who differ from each other. A good first round, if you can find them:
- [ ] A clean-shaven darker-skinned man.
- [ ] A woman with glasses.
- [ ] A person aged 41 or over.
- [ ] A man with a beard.
- [ ] One more of either gender; a covered head (dupatta, hijab, turban) if possible.
Only adults, only people who can say no easily. Do not recruit someone who depends on you (employee, student) unless they clearly have a free choice.

## C. The approach (say this, not more)
"I'm testing software that puts a face on a dancer in a 10-second video. It's a private test. I would take 2 or 3 selfies and make a few videos; they are never published and I delete everything afterwards. You can say no or withdraw any time. Can I give you the form to read for a day?"
- [ ] Give the form at least a day before the session, in their language.
- [ ] No money or gift is mentioned unless the lawyer has approved the thank-you wording (FILL-09).

## D. The session (about 20 minutes each)
1. [ ] Re-read the key points aloud: private, 7-day deletion, who sees the videos, RunPod servers.
2. [ ] Let them ask questions; note unanswered ones.
3. [ ] They tick boxes and sign. You write the participant code. Check: over 18 ticked, date, signature.
4. [ ] Take the selfies in front of you (or on a live call): neutral, slight smile, with glasses if worn. No filters.
5. [ ] Copy the files by cable to `selfies/consent/` and rename `P00n_front.jpg`, `P00n_smile.jpg`, `P00n_glasses.jpg`.
6. [ ] Remove location and device metadata; compute SHA-256 for each file (a tested helper comes with the validator).
7. [ ] Scan or photograph the signed form (do not photograph the volunteer with it); store it in the private folder; compute its SHA-256.
8. [ ] Fill the register row. Leave `authorized_in_json_date` empty.
9. [ ] Give the volunteer their copy and your contact for withdrawal.

## E. After the session
- [ ] Do not add anything to `authorized_selfies.json` by hand. Wait for the validator (next stage); until it exists, tell Claude and ask for a manual check.
- [ ] Keep the signed form and the identity key (code to name) only in the private folder.
- [ ] Diarise the end date from FILL-07 for deletion.

## F. If someone withdraws
Follow `RECORDS_PROCEDURE.md` section 6: delete within 7 days, log, confirm in writing.

## G. Stop signs
Stop and ask Claude or the lawyer if: someone seems pressured; a volunteer is under 18 or unsure of their age; someone wants to send photos by chat; someone asks to use the video for themselves or to share it; a volunteer asks for the photos to be used for something else.
