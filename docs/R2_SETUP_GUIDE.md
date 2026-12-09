> **SUPERSEDED 2026-12-09: storage is DigitalOcean Spaces. Use `docs/SPACES_SETUP_GUIDE.md`.** This Cloudflare R2 guide is kept for history only.

# R2 setup guide (Cloudflare R2 storage for the Serverless test)

Written 2026-12-01. **You do every step in your own browser and terminal. Claude creates no account, bucket, token or payment method, never sees the secret, and does not run the check until you say you ran it.** Nothing here involves RunPod, a GPU or a face image.

Things marked **(unverified)** are from memory about Cloudflare's dashboard and prices; screens and wording change, so trust what you see on the page over this text, and tell me if something differs.

## 0. What you will end up with, and what it costs

You end up with four values for the worker's storage settings:

| Value | Example shape | Secret? |
|---|---|---|
| `S3_ENDPOINT` | `https://<ACCOUNT_ID>.r2.cloudflarestorage.com` | no (but identifies your account) |
| `S3_BUCKET` | `mytrend-test` | no |
| `S3_ACCESS_KEY_ID` | 32 hex characters | treat as private |
| `S3_SECRET_ACCESS_KEY` | 64 hex characters, **shown only once** | **yes** |

Cost **(unverified)**: R2 has a free tier of about 10 GB of storage, 1 million "Class A" (write/list) and 10 million "Class B" (read) operations per month, and **no egress fees**. This project's test uses a few megabytes and a few dozen operations, so the expected bill is **$0**. Beyond the free tier it is about $0.015 per GB-month. **Cloudflare asks for a payment method before R2 can be enabled, even for free use (unverified)**; that is why R2 was postponed earlier. Decision for you: add a card for a $0 expected bill, or use a fallback from `docs/SERVERLESS_TEST_PLAN.md` section 4 (a RunPod network volume, or another S3-compatible free tier). R2 is the recommendation; if you do not want to add a card, stop here and tell me.

Time: about 15 minutes.

## 1. Protect the account first

1. Use a Cloudflare account with an email only you control; turn on two-factor authentication (Profile, Authentication).
2. Never use the "Global API Key". This guide only uses a **bucket-scoped R2 token**.

## 2. Create the bucket

1. Cloudflare dashboard, left menu **R2 Object Storage** (you will be asked to enable R2 and add a payment method the first time) **(unverified)**.
2. **Create bucket**. Name: `mytrend-test` (lowercase letters, digits, hyphens; if taken, add a short suffix). Location: **Automatic**. Storage class: **Standard**. Do not pick a "jurisdiction" (EU/FedRAMP): those buckets use a different endpoint host that the worker config does not expect.
3. Open the bucket, **Settings**:
   - **Public access**: leave the `r2.dev` subdomain **disabled** and add **no custom domain**. The bucket must stay private.
   - **Object lifecycle rules** (if offered): add a rule that **deletes objects under the prefix `uploads/` after 1 day**. This is the project's backstop for selfies (the worker deletes the photo after each job; this catches anything left over). **(unverified: minimum is 1 day)**

## 3. Create the access token

1. R2 Object Storage overview page, **Manage R2 API Tokens** (or "API", right side) **(unverified)**, then **Create API token**.
2. Settings:
   - Token name: `mytrend-pc`
   - Permission: **Object Read & Write** (not Admin)
   - **Specify bucket(s)**: select **only `mytrend-test`** ("Apply to specific buckets only")
   - TTL: **7 days** (or the shortest that covers the test). Client IP filtering: optional, leave empty.
3. **Create**. The next page shows **Access Key ID**, **Secret Access Key** and the **jurisdiction-specific endpoint** `https://<ACCOUNT_ID>.r2.cloudflarestorage.com`. **The secret is shown once.** Copy the three values into a password manager (not a text file, not this chat, not Git). If you lose the secret, delete the token and create a new one.
4. Later, when the endpoint is created, make a **second** token `mytrend-worker` the same way (same bucket only) so you can revoke the worker's access without touching yours. Not needed today.

## 4. Put the values into your PowerShell session (never into a file)

Open a **new PowerShell window** in the project folder and paste this block. The secret is typed at a hidden prompt and exists only in this window; closing the window removes it. Do not use `setx`, `.env` files or notes.

```powershell
cd C:\Users\DREAMWORLD\Downloads\myprojects\mytrend_AI
$env:S3_ENDPOINT = Read-Host "Endpoint (https://<ACCOUNT_ID>.r2.cloudflarestorage.com)"
$env:S3_BUCKET = "mytrend-test"
$env:S3_REGION = "auto"
$env:S3_ACCESS_KEY_ID = Read-Host "Access Key ID"
$sec = Read-Host "Secret Access Key" -AsSecureString
$env:S3_SECRET_ACCESS_KEY = [System.Net.NetworkCredential]::new("", $sec).Password
```

## 5. Run the round-trip check

```powershell
py -3.12 -I scripts/r2_roundtrip.py
```

What it does: writes a few **synthetic** objects (random bytes starting with a text marker; never an image, never a face), reads them back, lists, checks that a missing key reads as "not found", checks that **an unauthenticated request is refused** (the bucket is not public) and that **a wrong secret is refused**, then deletes everything it created. Credentials and the endpoint are never printed. It makes about 20 R2 requests (free tier).

Expected: ten lines starting with `PASS` and the last line `R2 round-trip: ALL CHECKS PASSED`. The script was dry-run against a local stand-in server (11 tests, 3 deliberate breaks caught); it has **not** touched real R2.

If a line says `FAIL`, it ends in a fixed word:

| Word | Likely cause |
|---|---|
| `storage_error` on the first check | wrong endpoint, bucket name, key id or secret (re-copy them; no spaces; the endpoint has no bucket or trailing slash) |
| `BUCKET_IS_PUBLIC` | the `r2.dev` URL or a custom domain is enabled: turn it off, then re-run |
| `accepted_wrong_secret` | should not happen on R2; tell me, do not continue |
| `objects_left_behind` | a delete failed: open the bucket in the dashboard and delete any `uploads/` or `templates/r2-roundtrip-*` objects by hand |
| `no_response` | no internet or a proxy is blocking the unauthenticated probe |

## 6. Tell me the result

Paste **only** the PASS/FAIL lines and the final line. They contain no secrets. Do not paste the endpoint, key id or secret. Then close the PowerShell window (or run `Remove-Item Env:S3_*`).

## 7. What happens next (each needs your separate approval; none is started)

1. Publish the labelled M3 template and the template registry to the bucket from your PC (an upload of a few MB; `publish_templates` verifies hashes first), and compute the registry's SHA-256 for `TEMPLATES_REGISTRY_SHA256`.
2. The source-image permission (`docs/SERVERLESS_TEST_PLAN.md` section 5). Only then does a photo go into `uploads/`.
3. GHCR push, RunPod endpoint, and the paid session with its cap, in the order of the plan.

## 8. Keep it cheap and tidy

- In Cloudflare **Notifications**, add a usage/billing alert if offered **(unverified)**, and look at the R2 **Metrics** page once after the round-trip: it should show a handful of operations and almost 0 bytes.
- When the Serverless test is over: delete the objects (`uploads/`, `outputs/`, `templates/`), delete the bucket (it must be empty first), **delete both tokens** (R2, Manage API Tokens), and remove the payment method if you do not want R2 for later. Deleting tokens is the fast emergency stop: the worker can no longer reach storage.
- If anything looks wrong at any time (unexpected charge, token you do not recognise): delete the token first, ask questions after.
