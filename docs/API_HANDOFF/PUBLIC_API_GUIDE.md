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

## 5. Use our templates: fetch the list, then generate
Everything you need to show a template is in one call. From your server:

    curl "$API/v1/templates" -H "Authorization: Bearer $MYTREND_PARTNER_KEY" -H "X-Mytrend-End-User: user-1"

Each template in `templates` has:

| Field | Meaning |
|---|---|
| `id` | the `template_id` you send to `POST /v1/jobs` |
| `title`, `description` | text to show |
| `faces` and `type` | `1` / `solo` = one person, one photo; `2` / `duo` = two people, two photos |
| `category` | `dance`, `trending`, `movie_scene` ... (a machine value: map it to your own label); `null` when none |
| `slot_labels` | duo only: who is person 1 (`photo`) and person 2 (`photo_2`), for example `["Groom", "Bride"]` |
| `preview_url` | https URL of the template video or image to show or play; `null` until one is set |
| `duration_s`, `width`, `height` | size of the template video |
| `section` | `main`, or `private` (romance / kissing, with `private_category`): your app decides whether to show the private ones, but the 18+ and rights declarations are required for every template |

The same response has `categories`: `[{"id": "dance", "count": 4}, ...]`, so you can build filter chips without another call. Filters: `?category=dance`, `?faces=2`, `?section=main` (they combine). `GET /v1/templates/{id}` returns one template.

Then generate with the same key: `POST /v1/jobs` (`template_id`, `photo`, and for a duo `photo_2`, plus the 18+ and rights fields from section 3), poll `GET /v1/jobs/{id}`, and fetch the video with `GET /v1/jobs/{id}/video`. Cache the template list on your side for a few minutes instead of calling it on every screen.

## 6. Not decided yet (owner)
Hosting URL, pricing or credits, and per-key daily caps. Until then use the key only against the owner's own deployment.

## Appendix: your own templates (optional, OFF by default)
The standard plan is that you use OUR templates (section 5). This appendix applies only if the owner turned on `PARTNER_TEMPLATES_ENABLED=1` for your deployment; otherwise these routes answer 404.


A partner can register its **own** template video once and then render jobs with it. Your templates are private to your key: another partner or a normal user cannot see or use them.

1. **Register it** (once per template), from your server:

        curl -X POST $API/v1/partner/templates -H "Authorization: Bearer $MYTREND_PARTNER_KEY"           -F video=@entry.mp4 -F title="Wedding entry" -F faces=2           -F slot_label_1="Groom" -F slot_label_2="Bride" -F rights_confirmed=true

   The video must be a real H.264 MP4 of **at most 10 seconds** (size limit set by the owner, 100 MB by default). `faces` is 1 or 2; a two-person template has two slot labels (who is `photo` and who is `photo_2`).
   `rights_confirmed=true` is your declaration that you own this video or are licensed to use it (without it: `422 CONSENT_NOT_CONFIRMED`). Footage you do not have the rights to must not be sent.
   The `X-Mytrend-End-User` header is not needed for template calls.
2. **Wait for approval.** The answer has `status: pending` and an id like `pt_ab12cd34_wedding_entry`. The server adds the visible "AI Generated" label. By default the owner approves each template (Template admin page, Publish); if the owner enabled automatic approval it is `approved` immediately. A refused template shows `status: rejected` and a `reject_reason`.
   Poll `GET /v1/partner/templates/<id>` until `usable` is `true`. Before that a job with this id answers `404 UNKNOWN_TEMPLATE`.
3. **Render with it**: the normal `POST /v1/jobs` with `template_id=<that id>` and one photo (`photo`) or two (`photo` and `photo_2`), the 18+ and rights fields as in section 3, then poll and download as usual.
4. **Manage**: `GET /v1/partner/templates` lists yours, `DELETE /v1/partner/templates/<id>` removes one (new jobs stop at once; jobs already running finish). The same title can be registered again afterwards.

Limits: at most 20 templates per key by default (`PARTNER_MAX_TEMPLATES`); a duplicate title under the same key is `409`. Your templates also appear in `GET /v1/templates` when you call it with your key (and only then).
