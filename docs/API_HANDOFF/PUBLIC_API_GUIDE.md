# Public API guide (for other apps)

Use the same endpoints as the normal API (see `openapi.yaml`); only the sign-in differs.

## 1. Get a key
The owner creates it on the API machine and sends it to you once:

    cd web
    node scripts/partner-key.mjs create --name "Your app" --expires 2027-12-31
    node scripts/partner-key.mjs list
    node scripts/partner-key.mjs revoke --id <8 hex>

The key looks like `mtk_<8 hex>_<48 hex>`. Only its hash is stored, so a lost key cannot be shown again; revoke it and create a new one.
Start the API with `PARTNER_KEYS_PATH=<key file>` (see `web/.env.example`). Without it, partner keys are refused.

## 2. Call the API (from YOUR server only)

    Authorization: Bearer mtk_xxxxxxxx_...
    X-Mytrend-End-User: <your own id for the person using your app>

Never put the key in a browser or mobile app. Each distinct `X-Mytrend-End-User` gets its own private job history; one end user can never see another's jobs. The id is hashed and not stored raw.

## 3. Your responsibilities
- When the deployment has a consent wording configured (production), ALSO send `rights_confirmed=true` (and `rights_confirmed_2=true` for two-person templates): the user's declaration "I own this face or have permission from the person shown". Missing = `422 CONSENT_NOT_CONFIRMED`. The API stores it with the job together with the photo SHA-256 and the wording version, and the GPU worker re-checks it before rendering. No ID or liveness check is involved. The wording itself is yours to show; production use needs the owner/legal-approved text.
- Send `age_confirmed=true` (and `age_confirmed_2` for two-person templates) only after YOUR user has confirmed they are 18 or older and have the consent of every person in the photo. You are accountable for that attestation.
- The API's existing rules still apply: template review, consent gate, upload limits, and at most 2 active (queued or processing) jobs per end user (`TOO_MANY_JOBS`, HTTP 429).

## 4. Limits and errors
- Rate limits: one bucket for the whole key plus one per end user, on top of the normal per-IP limit (`RATE_LIMIT_*` in `web/.env.example`). Over the limit gives HTTP 429.
- `UNAUTHENTICATED` (401): key unknown, wrong, revoked, expired or partner keys not enabled (one answer for every cause).
- `INVALID_REQUEST` (400): `X-Mytrend-End-User` missing or malformed.
- `AGE_NOT_CONFIRMED` (422): the 18+ attestation is missing.

## 5. Not decided yet (owner)
Hosting URL, pricing or credits, per-key daily caps, and which templates a partner may see. Until then use the key only against the owner's own deployment.
