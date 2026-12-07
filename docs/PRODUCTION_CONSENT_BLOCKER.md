# Production photo consent: simplified MVP (implemented 2026-12-07, NOT deployed, wording NOT approved)

Status: code and tests are done locally. Nothing is deployed, no migration is applied to any real database, no credentials were created. **Not legal advice.** Production activation is blocked until the owner/legal approves the consent wording (section 4).

## 1. What the user does (lightweight declaration, no ID checks)
For every person whose face is used the user ticks, in the client UI:
1. "I am 18 or older" -> API field `age_confirmed` (`age_confirmed_2` for person 2).
2. "I own this face, or I have permission from the person shown to use their likeness" -> API field `rights_confirmed` (`rights_confirmed_2` for person 2).

One-person templates need one pair, two-person templates need both pairs and two different photos. A missing, false or non-`true` value is refused with HTTP 422 (`AGE_NOT_CONFIRMED` or `CONSENT_NOT_CONFIRMED`). No ID verification, liveness check or paid verification exists anywhere in this flow, and none is planned for the MVP.

## 2. What is stored and checked
| Step | Where | What |
|---|---|---|
| Record | API, `web/lib/service.ts` + `web/lib/db_pg.ts`, in the SAME transaction as the job | One row per person in `public.photo_consent` (migration `infra/sql/015_photo_consent.sql`, rollback in `infra/sql/rollback/`): job id, slot (1/2), user id, SHA-256 of the exact bytes the API stored, `adult_confirmed`, `rights_confirmed` (both must be true; the database refuses false), wording version id, database-clock time. No job exists without its records. |
| Database rights | `mytrend_api` | INSERT only, and only for its own user's job (row-level security). Cannot read, update or delete. |
| | `mytrend_worker` | SELECT only. |
| Gate | Worker, `worker/consent.py` + hook in `Worker._process_claimed` | After downloading and validating the photo(s) and BEFORE any GPU render: re-hash each photo and require a record for every slot with matching hash, both flags true, and a wording version in `CONSENT_WORDING_VERSIONS`. Anything else fails the job (`CONSENT_NOT_CONFIRMED`, not retryable) and nothing renders. A job with no records (old API, hand-made row) is refused the same way. |
| Production switch | API `CONSENT_WORDING_VERSION` (required in production), worker `CONSENT_WORDING_VERSIONS` (required in production; the gate cannot be configured away) | Both are only an id such as `approved-v1`. Without a wording configured (development) the API behaves as before and stores no record. |

User isolation, the per-user cap, idempotency, the claim gate and the GPU lifecycle are unchanged.

## 3. Development test photos stay separate
The `CLAUDE.md` source-image allowlist (`scripts/consent_validate.py`, `RemotePodRunner` `allowlist_gate`) is untouched and is a different mechanism for owner-approved TEST photos on the persistent Pod. Production declarations never widen it, and it never satisfies the production gate. `CLAUDE.md` was not edited.

## 4. Owner / legal decisions still required before production activation
1. **Approve the consent wording** the client shows next to the two ticks (this repo contains no legal text and invents none), and choose its version id. Put the id in `CONSENT_WORDING_VERSION` (API) and `CONSENT_WORDING_VERSIONS` (worker, comma list so an old version can still be honoured for queued jobs). Changing the wording = a new id.
2. **Retention and erasure** of `photo_consent` rows (they hold a hash, not the photo; migration rollback deletes the audit trail, so decide before using it).
3. **Partner agreements:** whether a partner must accept responsibility for the truth of the declarations before a key is issued.
4. **Frontend UI:** the in-repo frontend does not show the second tick yet (it only runs in development without a wording). Add the approved wording and tick before any production UI.
5. **Deny list / takedown process** for someone who withdraws consent (not built; see the design history below).
6. Apply migration 015 to the production database (owner action), and set the two environment variables.

## 5. What this does not do
It records the user's own statement against the exact photo and enforces it at render time. It cannot prove the statement is true; a user can still declare falsely. Stronger assurance (liveness, ID, age estimation) is a later owner decision with cost.

## 6. Tests
Web `web/test/photo_consent.test.ts` (single, duo, missing confirmations, stored hash and wording); worker `worker/tests/test_consent_gate.py` (single, duo, missing, hash mismatch, swapped photos, unknown wording); real PostgreSQL `worker/tests/test_photo_consent_pg.py` (API-role insert in one transaction, RLS and grants, worker refusal before render for missing record / hash mismatch / unknown wording, rollback leaves no orphan).

---
# Design history (2026-12-07, kept for reference; superseded by the MVP above where they differ)
The first proposal below also had a deny list, partner flags, an `actor` column and optional vendor verification. The MVP deliberately omits them.

## Original blocker analysis and proposed design

Nothing here changes code, the allowlist or any safeguard. It is for the owner's decision. Not legal advice: have the wording and the retention reviewed before launch.

## 1. What exists today
| Layer | What it checks | Limit |
|---|---|---|
| API (`web/lib/service.ts`, `worker/service.py`) | `age_confirmed` must be exactly `true` (and `age_confirmed_2` for two-person templates). One statement: "18 or older and the photo shows you". | **Nothing is stored.** The `jobs` row has no attestation column, so after the request nobody, including the worker, can prove it was given, by whom, for which photo, or under which wording. |
| Pod worker (`RemotePodRunner`, `allowlist_gate`) | The photo's exact SHA-256 must be ACTIVE in the `CLAUDE.md` source-image allowlist. | It is the owner's control for TEST photos (per-activation scope and expiry). A user's photo is never on it, so **every public job is refused** (`photo is not on the active source-image allowlist`). Correct and intentional. |
| Serverless worker (`worker/serverless.py`, `FaceFusionRunner`) | **Nothing about the photo.** Only the test-only bootstrap checks an allowlist. | In production it trusts that the API checked. This is a weaker position than the Pod path and must be closed before launch, not after. |

**The blocker:** there is no production consent record and no worker-side check of one. Until there is, public traffic can either be blocked (Pod path today) or rendered on unverifiable trust (Serverless path). Neither is acceptable for launch.

## 2. Proposed design (smallest version that is verifiable)
Principles: the allowlist stays exactly as it is; production consent is a second, independent gate; both fail closed; the worker never renders a photo without a matching record.

1. **Record, in the same transaction as the job.** New table `public.photo_consent` (owner-applied migration): `job_id`, `slot` (1 or 2), `photo_sha256` (hash of the bytes the API stored), `adult_confirmed`, `consent_confirmed`, `wording_version`, `actor` (partner key id, or `user`), `end_user_hash`, `attested_at` (database clock), unique `(job_id, slot)`. The API role gets INSERT only; the worker role gets SELECT only; nobody gets UPDATE or DELETE. A job row is never inserted without its records (one transaction), so a job without consent cannot exist.
2. **Two explicit statements, versioned.** Split today's single tick into: (a) every person shown is 18 or older, (b) every person shown agrees to their face being used in this video. New field `consent_confirmed`, plus `wording_version` naming the exact text the partner showed. Partners must send both for every slot; a missing or false value is refused (`AGE_NOT_CONFIRMED` / a new `CONSENT_NOT_CONFIRMED`, 422), exactly like today.
3. **Worker gate (`photo_gate`, hook already exists in `RemotePodRunner`; add the same hook to the core `Worker` for Serverless).** Before a render the worker recomputes the SHA-256 of the downloaded photo and requires: a record for `(job_id, slot)` with the same hash, both flags true, `wording_version` in the allowed list, `attested_at` not after the job's creation. Anything else: the job fails with a user-safe photo-category message, the photo is deleted, nothing renders. A database error is retried, never skipped (fail closed).
4. **Keep the owner allowlist as a separate path.** Photos on the active `CLAUDE.md` allowlist (owner's tests) keep working under their scope and expiry; they are recorded with `actor = owner_allowlist`. The two paths never merge, and neither can widen the other.
5. **Deny list and takedown.** A small `public.photo_denylist` (hash, reason, date) checked by the same gate: a person who withdraws consent, or a reported photo, blocks every future job with that hash. Deleting a job already deletes its video; add "delete my data" for the records the owner is required to keep or erase.
6. **Partner accountability.** Each partner key carries a flag that it may attest; the partner agreement states the partner is responsible for the truth of the attestation and for obtaining consent; per-key volume caps limit exposure; revoking a key halts that partner at once; the records give a per-key audit export.
7. **Retention.** Keep the hash and flags, never the photo. Retention period is an owner and legal decision.

## 3. What it does not do (be explicit with the owner)
It makes consent **recorded, tied to the exact photo, and enforced at render time**; it cannot prove the claim is true. A partner can still attest falsely. Stronger assurance is an owner decision with real cost: a liveness plus face-match step so the uploaded photo matches a live capture, age estimation or ID verification by a paid vendor, face-search against a deny list. A reasonable launch ladder: attestation + record + gate + deny list now; add vendor verification before opening to self-serve partners.

## 4. Implementation size and order (after the owner approves the design)
1. Migration for `photo_consent` and `photo_denylist` with role grants (+ rollback), tested on the throwaway Postgres.
2. API: field, transactional insert, OpenAPI and partner-kit update, tests (missing statement, wrong hash, two-person, isolation).
3. Worker: `photo_gate` hook in `Worker`, DB-backed gate, tests (no record, hash mismatch, denylisted, DB down, allowlist path unchanged).
4. Deny and takedown operator commands.
Then re-run the whole PostgreSQL suite. Nothing is deployed by these steps.

## 5. Owner decisions
Wording and its legal review; whether partners attest alone or a verification vendor is required at launch; retention period; deny-list and takedown process; whether partner agreements are required before a key is issued.
