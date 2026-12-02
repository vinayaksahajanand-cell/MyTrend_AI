# Plan

Estimates are full-time; part-time multiply by about 1.5-2.

| # | Phase | Time | Done when |
|---|---|---|---|
| 0 | Foundations and gates | 2-3 days | Repo, docs, `.gitignore`, test assets ready, accounts open |
| 1 | First AI video | 3-4 days | One good 10 s MP4 from the GPU, render time logged |
| 2 | Quality and resolution tuning | 5-7 days | Winning config; 80%+ acceptable on 50 selfies at 720p and 1080p |
| 3 | Production worker | 4-5 days | RunPod endpoint, models baked in; measured cold start and cost per successful video |
| 4 | App MVP | 10-14 days | Auth, upload (18+ confirmation), templates, status, library, credits ledger, minimal admin, moderation |
| 5 | Payments | 3-4 days | Razorpay orders + webhooks; auto-refund on failure |
| 6 | Closed beta | 7-10 days | 30-100 users; first ~200 outputs reviewed by hand; metrics meet targets |

## Gates
- After Phase 2: quality bar must pass before any app code.
- Before Phase 6: no public users or payments until the AI label and the privacy protections in `CLAUDE.md` are in place. (The licensing-path and licensing-compliance gates were removed on 2026-11-28.)

## Quality bar (Phase 2)
- 3 blind raters score each output 1-5 on identity and 1-5 on artifacts; "acceptable" = 4+ on both.
- 80%+ acceptable on 50 adult (18+) selfies at 720p AND 1080p, reported per group (skin tone, beard, glasses, gender).
- Measured seconds per video on an L4 and cost per successful video (include cold start, failures, retries, payment fees).

## Phase 1 config ladder (change one thing at a time)
A swapper only -> B + face enhancer -> C + expression restorer -> D + pixel boost 512 -> E different swapper.
Tune: mask blur, occlusion mask, enhancer blend (0.5-0.8), face selector mode. Add colour and grain matching in FFmpeg if the face looks pasted on.

## Later (not v1)
2K/4K tiers only after a resolution-ladder test proves face quality holds; template-side precompute to cut GPU time.
