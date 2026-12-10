# Simple API (partner key only)

Three calls, one header. For another backend that wants "photo + category in, video out".

    X-API-Key: mtk_<id>_<secret>          (or  Authorization: Bearer mtk_...  , both work)

The key is issued by the owner (admin page, "API users"). Keep it on your server: never in a browser, a phone app, git or a log.
The `X-Mytrend-End-User` header of the full API is **optional** here. Without it, all your simple tasks belong to one end user and share its limits (for example the cap on videos running at once). Send it, with your own id for the person (1-128 of `A-Z a-z 0-9 _ . @ : -`), when you want each of your users to have separate tasks and limits.

## 1. Choose a category
`GET /v1/categories` -> `{ "categories": [ { "id": "dance", "count": 3 }, ... ] }`
`GET /v1/categories/dance/templates` -> the templates of one category (id, title, faces, preview_url, ...). `GET /v1/templates` lists everything, `?category=dance&faces=1` filters.

## 2. Start a video
`POST /v1/generate`, `multipart/form-data`:

| field | |
|---|---|
| `image` | the photo, JPEG or PNG, up to 10 MB, 256 to 4096 pixels per side |
| `category` | the first template of this category that fits the number of photos is used |
| `template_id` | **or** a specific template (send one of `category` / `template_id`, not both) |
| `age_confirmed` | `true`: the person in the photo is 18 or older |
| `rights_confirmed` | `true`: that person agrees to this video |
| `image_2`, `age_confirmed_2`, `rights_confirmed_2` | only for a two-person template (then `category` picks a two-person template) |

Answer `202`: `{ "task_id": "...", "status": "queued", "template_id": "...", "created": true }`.
Sending the identical request again while that task is still running returns the same task (`200`, `created: false`) instead of starting a second one.

```
curl -X POST http://139.59.41.68/v1/generate -H "X-API-Key: $MYTREND_PARTNER_KEY" \
  -F category=dance -F age_confirmed=true -F rights_confirmed=true -F image=@face.jpg
```

## 3. Get the result
`GET /v1/generate/{task_id}` every few seconds:

| `status` | what you get |
|---|---|
| `queued`, `processing` | `progress` (0-100) and a `message` you can show as it is |
| `completed` | `video_url`: a short-lived download link that needs no key (ask again instead of storing it), `video_url_expires_at`, and `video_available_until` when videos are kept for a limited time |
| `failed` | `message`, `can_retry`, and `error_category`: `photo` = ask your user for another photo, `service` = try again later |

A task is visible only to the key (and end user) that created it; anything else is `404`.

## Errors
Same JSON and codes as the full API: `400 INVALID_REQUEST` (missing or repeated field, neither or both of category / template_id), `404 UNKNOWN_TEMPLATE` (no template of that category for that number of photos), `422 AGE_NOT_CONFIRMED` / `CONSENT_NOT_CONFIRMED`, `401` (missing, wrong or revoked key, or a user token instead of a partner key), `429` (slow down: honour `Retry-After`).

## Notes
- It is a thin layer over `POST /v1/jobs`: the same checks, limits, consent record and GPU queue. Nothing is bypassed.
- Each video runs on the owner's GPU. A finished video is deleted after the owner's retention period.
- Example code: [partner_kit/partner_by_category.py](partner_kit/partner_by_category.py). The formal contract, [openapi.yaml](openapi.yaml), does not list these three routes yet; the full API (`/v1/jobs`) is still the documented contract.

## Category in the URL

The category can be in the path instead of the form. It is the same call and the same answer; poll `GET /v1/generate/{task_id}` as before.

```
# one person
curl -X POST http://139.59.41.68/v1/categories/dance/generate -H "X-API-Key: $KEY" \
  -F image=@me.jpg -F age_confirmed=true -F rights_confirmed=true

# two people (a kissing / duo category): a second photo picks a two-person template
curl -X POST http://139.59.41.68/v1/categories/romance_kissing/generate -H "X-API-Key: $KEY" \
  -F image=@person1.jpg   -F age_confirmed=true   -F rights_confirmed=true \
  -F image_2=@person2.jpg -F age_confirmed_2=true -F rights_confirmed_2=true
```

A category that has no template for that number of photos gives `404 UNKNOWN_TEMPLATE`. A `category` field in the form that differs from the URL gives `400`.
