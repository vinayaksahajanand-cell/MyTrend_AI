# Decisions

Format: date - decision - reason.

- 2026-11-26 - Face swap on pre-recorded real footage (not full-body generation) - realism and cost; only the face is synthetic.
- 2026-11-26 - Validate the AI pipeline before any app code - biggest unknown is output quality.
- 2026-11-26 - Develop on an hourly GPU Pod, move to RunPod Serverless later - Pods are easier to debug; Serverless fits production.
- 2026-11-26 - Local PC has no NVIDIA GPU (Intel UHD 630, 16 GB RAM) - all inference runs on RunPod.
- 2026-11-26 - Tune quality on a cheaper GPU; use an L4 only for the final timing/cost benchmark.
- 2026-11-26 - Drop BullMQ/Celery/Redis and the FastAPI worker - RunPod endpoints queue jobs; use the `handler` plus a Postgres jobs table.
- 2026-11-26 - Try FaceFusion's built-in expression_restorer before integrating LivePortrait separately.
- 2026-11-26 - v1 resolutions: 720p and 1080p only; 2K/4K after a resolution-ladder quality test.
- 2026-11-26 - Camera-only selfie capture and 18+ only for v1 - reduces misuse of other people's photos; avoids parental-consent duties.
- 2026-11-26 - Project name is Mytrend_AI (earlier drafts also said DanceFace Lab).
- 2026-11-26 - Serverless prices (runpod.io/pricing, per hour, read from the page): "24 GB: L4, A5000, 3090, MIG 24GB" $0.75; "24 GB PRO: 4090" $1.34; "16 GB: A4000/A4500/RTX 4000/2000" $0.58; "48 GB: A6000, A40" $1.22; "32 GB PRO: 5090" $1.89; "48 GB PRO: L40/L40S/6000 Ada" $1.89. Pricing is per GPU group, so L4 cannot be selected alone in Serverless. Confirm flex vs active and per-second rate in the console. A 4090 must render in under about 56% of the 24 GB group's time to be cheaper per video - benchmark both.
- SUPERSEDED 2026-11-28 (was OPEN) - Model licensing path (buy InsightFace licence / clean models only / managed API bridge). No longer a decision gate; see the 2026-11-28 entry below.
- 2026-11-28 - Owner permanently removed the general consent-form and consent-register requirements, the licence-verification and licence-ledger requirements, the blanket "No celebrity likeness" restriction and the written dancer-release requirement, with the phase gates and test-plan prerequisites that depended on them. Kept: the 18+ requirement (every person whose face is used must be an adult), spending safeguards, Pod controls, cost reminders, AI labelling, privacy protections and technical quality gates. This does not establish legal permission or commercial licensing. Record: `CLAUDE.md`, section "Project rules update (2026-11-28)".
- 2026-12-09 - Owner decision, in writing in this session: "delete commercial license and template rights blockers permanently". Template rights / licence status and commercial licensing of models and template footage are no longer blockers or gates for publishing or deployment. Code: `scripts/publish_template.py` no longer requires `rights_cleared` (it still requires an unchanged file, validation `pass`, at most 10 s, the baked AI label and the offline bundle check); the rights status is only copied into the registry note. Unchanged: the 18+ requirement and the per-photo consent declarations for every person whose face is used, spending and Pod safeguards, AI labelling, privacy protections and the technical quality gates. This does not establish legal permission or commercial licensing; the legal and commercial risk of using unlicensed footage or non-commercial model licences is the owner's. Supersedes the 'commercial licensing UNRESOLVED' and 'rights-cleared template' items in `docs/STATUS.md` and `docs/SERVERLESS_DEPLOYMENT_SEQUENCE.md`.
