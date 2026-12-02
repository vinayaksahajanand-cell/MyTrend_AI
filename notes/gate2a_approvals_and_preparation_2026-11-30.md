# Gate 2A: approvals recorded and preparation complete (2026-11-30)

## Owner approvals recorded (this session)
1. The AI label is APPROVED at its current size and design (`worker/assets/ai_label.svg`, baked at 174 x 56 px, bottom-right, into the M3 template). It was not changed.
2. Owner statement: "I confirm P002 depicts an adult aged 18 or older and authorize its use for one private Mytrend_AI technical test."
3. Allowlist ACTIVE for P002 ONLY (`CLAUDE.md`, backup `notes/backup_before_claude_gate2a_1513.md`). P003 line removed; politician images not covered. Checked with the real preflight: `selfies/consent/P002_virat.jpg` and `selfies/img_Virat_Kohli.jpg` PASS; P003 (both copies), `Narendra_Modi.jpg`, `rahul gandhi.jpg`, `amit_shah.jpg`, P001 and P002+P003 together are BLOCKED. `notes/ct_eval/authorized_selfies.json` unchanged.
4. Scope: ONE M3 job through the worker with P002 and the baked-in label. A40, hard cap $0.177 (15 + 3 minutes), clock guards T+15 (no new job) and T+18 (all activity stops). No M2, no tests B or C, no other experiments.
5. NOT approved yet: execution on a GPU. Needs the owner's separate approval with the Pod's details.

## Preparation status (all local; no Pod, upload, GPU, download, install or RunPod contact)
- Real upload script dry run (`.\scripts\gate2a_upload.ps1 ... -OwnerConfirmedAdult -DryRun`, placeholder Pod, no network): preflight PASS for P002, manifests OK (13 verified + 4 enhancers), 13 transfers listed (P002 photo, labelled M3 template, 2 manifests, 4 Pod scripts, `worker.zip`, `verify_swap.py`, registry, hash record, harness config), nothing sent.
- Generated hash record: LF only, 2 lines, hashes equal the real files (P002 `00798ba8...`, labelled template `ff8c3348...`). Generated config: template `m3_ironman_labelled`, photo `/workspace/lab/selfies/P002_virat.jpg`, `owner_confirmed_adult: true`, rate 0.59 (to be confirmed against the console price). (The `_note` text inside the generated config still says "stays false here"; it is only a comment and does not change behaviour.)
- Worker package `out/gate2a_pkg/worker.zip` (sha256 `c322bf41b1bfeccede1d9f2ea1d75d113b01742a7858c3c6d51ee026db048b20`) is current; the worker suite (182 tests) passed in the review earlier today and no code changed since.

## What the owner does next, and what happens then
1. **Deploy** one A40 Pod from the private image (registry credential, SSH key in `PUBLIC_KEY`, TCP 22 exposed, about 30 GB container disk, no network volume). Billing and the T clock start at deploy, so deploy only when you are ready to send the next message straight away.
2. **Send in one message:** the console screenshot (Pod id, host, port, GPU, price per hour) and the execution approval, for example: "I approve executing Gate 2A on Pod <id> at <host>:<port> (A40, $<price>/hr): test A only (M3, label-baked template, P002 allowlisted), hard cap $0.177 (15 + 3 minutes), no model downloads except the verified fetch, I will press Stop."
3. **I then run, in this order, stopping at the first surprise:** read-only Pod check (identity must equal the approved id; ffmpeg version, `sqlite3`, GPU idle, models folder, disk) -> upload (13 files, identity first, SHA-256 verified, zip extracted) -> verified model fetch (about 30 s) -> `python3 -m worker.gate2a_run --config /workspace/lab/gate2a/gate2a_config.json --test A --deploy-epoch <container start minus 60 s>` -> download with hash check into `out\gate2a` and `notes\gate2a_logs`. Then I tell you to press **Stop**. No new job starts after T+15 min and everything ends by T+18 min; at the rate $0.59/hr that is at most $0.177 (estimate until you read the console bill).
4. **Afterwards:** local analysis (frames vs the M3 baseline outside the label, `verify_swap`, metadata tags, label-region numbers, cost record), the Gate 2A report, the cost-reminder block, and the allowlist set back to EXPIRED.

## Still open (not blocking this test)
Manual privacy check of the old Pods (checklist in `notes/gate2a_final_approval_checklist_2026-11-30.md`); stop times or billed amounts of earlier Pods; blind ratings (Sessions 5 and 6, three-source sheet); everything listed as not part of Gate 2A in the checklist.
