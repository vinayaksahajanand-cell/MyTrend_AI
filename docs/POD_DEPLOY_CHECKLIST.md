# Pod deploy checklist (written 2026-11-28, from the Phase 3 attempts)

Why this exists: in one day five Pods were started for Phase 3 and four were unusable or wrong (no image, key refused, host unreachable, price different from the plan). Each mistake cost idle GPU time. Run this list BEFORE you click Deploy and again right after. The Pod belongs to you: Claude never starts, stops, terminates or modifies a Pod and cannot see its state (API returns 401).

## A. Before Deploy (the deploy page)
1. **Price and cloud type.** Read the total per hour in the right-hand summary. The Phase 3 cap assumed $0.35/hr (Community A40); the A40 offered on 2026-11-28 was **$0.59/hr** and Community was not offered. If the price is not the one in the approved cap, STOP and tell Claude; the cap is `minutes x price / 60` and must be re-approved.
2. **GPU:** the one you approved (A40 x1). A different GPU needs a different approval (the scripts check for an A40).
3. **Image:** exactly `ghcr.io/vinayaksahajanand-cell/mytrend-facefusion-runtime:3.9.2-cuda13.2.1` (digest `sha256:5594bebdaede27c9a92ed530611794eef469c62d859060a72cb674d24b8ca900`). Read the end of the tag; screenshots often crop it.
4. **Registry credential:** the read-only (`read:packages`) token entered in RunPod's container-registry settings by you. The PC write token never goes to RunPod.
5. **Environment variable `PUBLIC_KEY`** = the contents of `C:\Users\DREAMWORLD\.ssh\id_ed25519.pub` (public half only, starts with `ssh-ed25519`). Without it the image accepts no login (key-only SSH).
6. **Container disk 30 GB**, **TCP port 22 exposed**, **start command empty**, **no network volume**.
7. **Pod name** is free text; the Pod ID is what matters.

## B. Right after Deploy (about 1 minute)
1. Wait for "Running". Note the clock time: the cap counts from here.
2. From the Connect tab copy the **"SSH over exposed TCP"** line (`ssh root@<ip> -p <port> ...`). The proxy line (`...@ssh.runpod.io`) cannot do scp or commands; do not send it.
3. Send Claude: the direct line, the Pod ID (shown top-left of the Pod page), and the sentence "Approved Pod ID: <id>. Approved: <GPU> at $<rate>/hr, cap <minutes> minutes and $<amount>, for <scope>."
4. Claude then runs ONE read-only check (about 20 s): Pod ID read from `/proc/1/environ` equals the approved ID; GPU name; `/opt/mytrend`, `/opt/facefusion`, `/opt/ffenv` exist; disk 30 GB. Anything missing: stop and report; nothing is uploaded.

## C. What went wrong on 2026-11-28 (observed; causes not established)
| Pod | Observation | Likely area (unverified) |
|---|---|---|
| `6kr59812lhsi1t` | Running, but PID 1 `docker-init`, no `/opt/mytrend`, no boot log, 50 GB disk | template not applied (image or settings) |
| `skq0zwlhuavkug` (names `short_teal_trout` / `harsh_aqua_toad`) | `Permission denied (publickey)`; only the proxy line was first sent | `PUBLIC_KEY` missing or different |
| `1kpgs1yhtid1jr` (`elderly_blush_wolverine`) | Image present, A40, 30 GB; the run did not proceed and the host later refused connections | Pod stopped or port released |
| `oqha1ij7kcbw1u` (`vicious_peach_canidae`) | Everything correct; Phase 3 infrastructure checks passed | none |

## D. Failure rules
- No login within 10 minutes of Running, wrong ID, missing image folders, or a different price: you Stop the Pod; Claude changes nothing on it.
- One pass per Pod session: Phase 3 stage 2 requires 0 of 13 models, so a second pass on the same Pod fails by design.
- Never run anything not named in the approval (an accidental upload on 2026-11-28 was removed on request; see `docs/INFRA_PHASE3_PLAN.md` section 10.4).

## E. When done
1. Claude downloads and hash-verifies the outputs and logs, then reports the CLAUDE.md "GPU WORK COMPLETED - COST REMINDER" block.
2. **You press Stop** (never Terminate unless you decide to), then tell Claude the stop time. Check the billing page for the real amount.
3. Stopping erases the container disk: models and manifests are fetched again on the next Pod (about 25 s, Method A).
