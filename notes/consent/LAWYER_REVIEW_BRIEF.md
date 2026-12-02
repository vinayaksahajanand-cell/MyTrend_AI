# Brief for legal review: volunteer face-image test (DRAFT, prepared 2026-11-28)

> **SUPERSEDED (2026-11-28):** the project owner permanently removed the general consent-form and consent-register requirements (and the licence-verification, no-celebrity-likeness and dancer-release rules). This document is kept only as history and is no longer a project requirement. **The 18+ requirement is unchanged.** Record: `CLAUDE.md`, section "Project rules update (2026-11-28)". Removing the rules does not establish legal permission or commercial licensing.

For: an Indian technology / data-protection lawyer. From: the owner of Mytrend_AI (a pre-launch start-up project). This brief and the attached form are **drafts for your review. No legal approval, compliance or adequacy is claimed or implied by us.** Attach: `docs/CONSENT_FORM_DRAFT.md` (v0.2, after the owner has filled the `FILL-` items). Do not send this file with any selfie or personal data; there is none in it.

## 1. What we are doing (facts as the owner will state them)
- Mytrend_AI is a planned web app: an adult uploads a selfie, chooses a dance template, and receives a short (about 10 s) video with their face placed on the dancer (a "face swap"). It is not launched; there are no public users and no payments.
- Before building the app we run a **private technical quality test** with **volunteer adults**. Each volunteer gives 2 to 3 selfies, in person or on a live video call, and we create a few test videos with their face. Volunteers also self-report gender, age band, skin tone (1 to 10 chart), glasses, facial hair and head covering, so that we can check the software works across different faces.
- Target: first 3 to 5 volunteers, then about 10 to 15, then 50 for the project's formal quality bar.

## 2. Data and flow
| Item | Detail |
|---|---|
| Data | Face photos (biometric-like personal data); self-reported tags; participant code; consent date; the signed form (contains name) |
| Where kept | Owner's own computer; signed forms in a separate private location; no cloud storage by us |
| Processing | The photos are sent over SSH to a rented GPU server (RunPod, a cloud GPU rental provider; the owner will state its company details and location from its own terms) for the render; the server's disk is erased when the rental is stopped; the owner verifies no copy remains. The server may be in a data centre outside India and its location can vary |
| Who sees outputs | Only the named raters (to be listed on the form) |
| Never | Published, marketed, shown in demos or pitches, used to train or fine-tune a model, or shared with third parties |
| Retention | Until the end rule on the form (proposed: end of the test or 6 months after signing, whichever is sooner), then deleted; the register keeps code, dates and tags only |
| Withdrawal | Any time; deletion of photos, outputs and any server copy within 7 days; written confirmation |
| Not covered | The future closed beta and any commercial use (separate consent and notice needed later); the dancer's release and music rights (separate) |

## 3. Documents in the package
Form v0.2 (11 owner-fill items); the register template (codes and tags, no names); the records procedure (separate storage of signed forms); the capture protocol (in person or live; no photos via chat). All in `docs/` and `notes/consent/`.

## 4. Questions for you
1. **Applicability and adequacy.** Does the Digital Personal Data Protection Act, 2023 and its rules apply to this test, and is the form's notice and consent adequate (content, plain language, language choice, English and Hindi, the signature mode: wet ink or typed confirmation)? Who is the "data fiduciary" for a sole proprietor or a not-yet-incorporated start-up?
2. **Retention.** Is "end of the test or 6 months, whichever is sooner" acceptable, and is deletion within 7 days of a withdrawal reasonable? How long may the register (code, dates, tags, hash of the signed form) be kept as evidence?
3. **Overseas processing.** Is it adequate to disclose that the photos are processed on rented GPU servers that may be outside India, without naming the country, when the host varies? Should the form name the provider? Is a data-processing agreement with the provider needed for a test of this size (we use the provider's standard terms)?
4. **Sensitive attributes.** Skin tone, gender and head covering (for example a turban or hijab, which may indicate religion) are collected as optional self-reported tags. Should any be dropped or reworded? Is a free-text "other" appropriate?
5. **Counting toward the formal 50.** May pilot volunteers who sign the same form be counted in the later 50-person quality bar, or is a new consent needed?
6. **Raters.** Do people who view outputs for scoring (the owner and any helper) need a confidentiality undertaking?
7. **Thank-you.** May a small thank-you be given, and how should the form word it so consent stays voluntary?
8. **Face-swap specific risk.** Is any additional notice or safeguard advisable because the output can show a person doing something they did not do (even though it stays private)?
9. **Records.** Are there record-keeping or grievance-contact requirements already at test stage?
10. **Next stage.** What must be added for a closed beta (in-app consent log, grievance officer, notice, minors excluded, deletion SLAs), so we design the product accordingly?

## 5. What we are not asking in this engagement
Model or software licensing, template or dancer licensing, payments, platform terms. Those are separate.

## 6. Version
Form v0.2, plan v0.2, brief v0.1, 2026-11-28. Changes after your review will be recorded with a new form version; the register stores the version each volunteer signed.
