# Pod deploy checklist (written 2026-11-28, from the Phase 3 attempts)

Why this exists: in one day five Pods were started for Phase 3 and four were unusable or wrong (no image, key refused, host unreachable, price different from the plan). Each mistake cost idle GPU time. Run this list BEFORE you click Deploy and again right after. The Pod belongs to you: Claude never starts, stops, terminates or modifies a Pod and cannot see its state (API returns 401).

**Update 2026-12-07 (Phase 1A console inspection; every price below is an ESTIMATE that must be re-read in the RunPod console before each deploy):** the target setup is now **A40 Secure in CA-MTL-1 with one Network Volume mounted at `/workspace`**. The old "no network volume" rule and the $0.35/hr Community assumption are superseded (the volume form and the A40 price below are from the console on 2026-12-07; the Network Volume has NOT been created yet). The step-by-step supervised procedure, with commands, is `docs/PHASE1B_SUPERVISED_RUNBOOK.md` (prepared, not approved, not run). Sections A and B below apply to every Pod; items marked (volume) apply to the Network Volume setup.

## A. Before Deploy (the deploy page)
1. **Price and cloud type.** Read the total per hour in the right-hand summary. On 2026-12-07 the A40 on Secure in CA-MTL-1 showed **$0.59/hr GPU + $0.004/hr container disk (about $0.594/hr in total, shown rounded as $0.59)** against the **$0.60/hr ceiling**: a margin of about $0.006, so a one-cent rise breaks it. The older Phase 3 cap assumed $0.35/hr (Community A40, listed 2026-11-25); the A40 offered on 2026-11-28 was $0.59/hr and Community was not offered. Community is not used for the Network Volume setup (network volumes need Secure Cloud and one datacenter). If the price is above the approved ceiling or differs from the approved cap, STOP and tell Claude; the cap is `minutes x price / 60` and must be re-approved.
2. **GPU and region:** A40 x1 only; Region = **Specific region, CA-MTL-1 only**; Filter cloud type = **Secure**. A different GPU, datacenter or cloud needs a different approval (the policy matches these exactly). A40 availability in CA-MTL-1 was low and changing (one to two of three bars) on 2026-12-07; no GPU may be available.
3. **Image:** the Deploy page must show `ghcr.io/vinayaksahajanand-cell/mytrend-facefusion-runtime:3.9.2-cuda13.2.1@sha256:5594bebdaede27c9a92ed530611794eef469c62d859060a72cb674d24b8ca900` (digest `sha256:5594bebdaede27c9a92ed530611794eef469c62d859060a72cb674d24b8ca900`). The template itself stores only the tag (checked 2026-12-07); the digest appeared on the Deploy page under "Has overrides". A tag can be re-pushed, so **do not deploy unless the digest is shown and equals this one**. Read the end of the line; screenshots often crop it.
4. **Registry credential:** a credential named `ghcr.io` (type Docker) is selected on the template `mytrend-facefusion-runtime` (seen 2026-12-07). **Whether the token is valid has never been tested**; it should be the read-only (`read:packages`) token entered by you. The PC write token never goes to RunPod. Never show a token in a screenshot.
5. **Environment variable `PUBLIC_KEY`** = the contents of `C:\Users\DREAMWORLD\.ssh\id_ed25519.pub` (public half only, starts with `ssh-ed25519`). Without it the image accepts no login (key-only SSH). Not seen in the 2026-12-07 inspection: check it on the Deploy page.
6. **Container disk 30 GB**, **TCP port 22 exposed (label ssh)**, no HTTP ports, **start command empty**. (volume) **Storage > Add volume: one Network Volume at `/workspace`** (the template's own Volume disk stays 0 GB at `/workspace`; a network volume can only be attached when the Pod is created). Without the volume the models are erased at Stop (old behaviour).
7. **Pod name** is free text; the Pod ID is what matters. Pod IDs change with every new Pod; the Network Volume ID does not.
8. (volume) **Network Volume:** 10 GB in CA-MTL-1, High-performance (Standard was reported not selectable there), about $0.14/GB/month = about **$1.40/month** (estimate, re-read on the form), billed whether or not a Pod runs. It is not part of the hourly, session or daily GPU ceilings.

## B. Right after Deploy (about 1 minute)
1. Wait for "Running". Note the clock time: the cap counts from here.
2. From the Connect tab copy the **"SSH over exposed TCP"** line (`ssh root@<ip> -p <port> ...`). The proxy line (`...@ssh.runpod.io`) cannot do scp or commands; do not send it.
3. Send Claude: the direct line, the Pod ID (shown top-left of the Pod page), and the sentence "Approved Pod ID: <id>. Approved: <GPU> at $<rate>/hr, cap <minutes> minutes and $<amount>, for <scope>."
4. Claude then runs ONE read-only check (about 20 s): Pod ID read from `/proc/1/environ` equals the approved ID; GPU name; `/opt/mytrend`, `/opt/facefusion`, `/opt/ffenv` exist; disk 30 GB. Anything missing: stop and report; nothing is uploaded.
5. (volume) The same check also confirms the volume: `mountpoint /workspace` succeeds and `df -h /workspace` shows the 10 GB network volume (not the container disk). If not mounted at `/workspace`: Stop; do not fetch models.
6. The Pod's SSH host key is new for every new Pod and probably after every restart (the image regenerates it at each start; UNVERIFIED). Take it from the RunPod web terminal and pin it before any automated connection (`docs/PHASE1B_SUPERVISED_RUNBOOK.md` section 6). Never accept an unknown host key blindly.

## C. What went wrong on 2026-11-28 (observed; causes not established)
| Pod | Observation | Likely area (unverified) |
|---|---|---|
| `6kr59812lhsi1t` | Running, but PID 1 `docker-init`, no `/opt/mytrend`, no boot log, 50 GB disk | template not applied (image or settings) |
| `skq0zwlhuavkug` (names `short_teal_trout` / `harsh_aqua_toad`) | `Permission denied (publickey)`; only the proxy line was first sent | `PUBLIC_KEY` missing or different |
| `1kpgs1yhtid1jr` (`elderly_blush_wolverine`) | Image present, A40, 30 GB; the run did not proceed and the host later refused connections | Pod stopped or port released |
| `oqha1ij7kcbw1u` (`vicious_peach_canidae`) | Everything correct; Phase 3 infrastructure checks passed | none |

## D. Failure rules
- No login within 10 minutes of Running, wrong ID, missing image folders, or a different price: you Stop the Pod; Claude changes nothing on it.
- One pass per Pod session (Phase 3, container disk only): Phase 3 stage 2 requires 0 of 13 models, so a second pass on the same Pod fails by design. With a Network Volume the models persist and this limitation does not apply to that setup.
- Never run anything not named in the approval (an accidental upload on 2026-11-28 was removed on request; see `docs/INFRA_PHASE3_PLAN.md` section 10.4).

## E. When done
1. Claude downloads and hash-verifies the outputs and logs, then reports the CLAUDE.md "GPU WORK COMPLETED - COST REMINDER" block.
2. **You press Stop** (never Terminate unless you decide to), then tell Claude the stop time. Check the billing page for the real amount.
3. Stopping erases the container disk (and the generated SSH host keys). Without a Network Volume the models and manifests are fetched again on the next Pod (about 25 s, Method A). With the Network Volume at `/workspace` the models in `/workspace/mytrend_models` should survive (RunPod's docs say so; **never verified here**; the supervised test checks it). The volume keeps billing (about $1.40/month, estimate) until you delete it: deleting it and Terminate are separate decisions, never part of a routine Stop.
