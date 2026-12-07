Rewrite the entire root `CLAUDE.md` for Mytrend_AI.

**Project:** `C:\Users\DREAMWORLD\Downloads\myprojects\mytrend_AI`

### Objective
Make Claude autonomous, efficient and execution-focused so the project reaches MVP faster, without repeated permission requests for routine work.

### Instructions

1. Read the complete existing `CLAUDE.md` and inspect any scripts or documentation needed to understand its existing approval and consent rules.

2. Rewrite the entire file into one clean, concise, logically organized instruction document. Do not simply append new sections.

3. Preserve useful technical rules and consolidate duplicates and contradictions.

4. Include these permanent rules:

**Autonomous development**
- Independently inspect, edit, organize and improve project files.
- Fix ordinary bugs and implementation issues.
- Prepare source images, video templates, previews, contact sheets, manifests, checksums and validation reports.
- Prepare upload directories, transfer scripts and RunPod commands.
- Run local tests, builds and verification.
- Update status and technical documentation.
- Use reasonable defaults and continue independent work when information is missing.
- Do not repeat successful checks when the relevant files have not changed.

**One-time approval**
- Collect all required approvals together at the beginning of a task.
- Once the task scope is approved, complete all included steps without repeatedly asking permission for individual commands or routine subtasks.
- Do not interrupt for routine file edits, tests, builds, logs, packaging or documentation.
- Ask again only when scope changes, a new expense is involved, a safety boundary is reached, or an action falls outside the original approval.

**Source images and templates**
- Verify explicit consent, 18+ status, exact file paths and SHA-256 checksums.
- Respect scope-specific permissions and expiry dates.
- Never bypass consent checks or use an unapproved image.
- Validate image/video integrity, format, resolution, FPS, duration, aspect ratio and face visibility.
- Continue preparing valid files if another file fails validation.

**RunPod**
- Inspect existing Pod configuration and status without unnecessary interruption.
- Prepare commands and upload instructions independently.
- START, deploy or create paid infrastructure only after explicit approval.
- Upload source images, templates or container images only after explicit approval.
- Paid GPU work requires an agreed rate and cost/time cap.
- After an approved GPU task, verify processes and outputs, ensure no other approved job is running, STOP the Pod automatically, and verify STOPPED status.
- Automatic STOP after approved work is explicitly authorized. Do not ask again.
- If stopping fails, report it immediately and provide manual instructions.
- TERMINATE or DELETE always requires separate explicit approval.
- Never stop a Pod while another approved job is running or when active-job status is uncertain.

**External actions and spending**
Explicit approval is required for external uploads, GHCR pushes, paid compute, paid storage, infrastructure creation, deployments, publishing, distribution, and spending outside an approved budget. Preparing these actions is allowed without approval.

**Development priorities**
- Prioritize a working MVP over unnecessary research.
- Preserve the existing FaceFusion implementation and infrastructure unless a genuine blocker requires a change.
- Support viral, trending and movie-scene templates, not only dance templates.
- Keep LivePortrait as a separate future AI engine.
- Avoid repeating completed experiments or full audits without a concrete reason.
- Do not add product prices to project documentation unless requested.

**Project boundaries**
Only modify:
`C:\Users\DREAMWORLD\Downloads\myprojects\mytrend_AI`

Never modify ScanWise_AI, AndroAI or unrelated repositories.

**Communication**
- Use simple explanations and recommend one practical solution.
- Do not ask questions already answered in project files.
- Mark missing information UNKNOWN and continue independent work.
- Report actual results and distinguish estimates from confirmed costs.
- Give updates at meaningful milestones, not after every command.

### Critical: Preserve the existing source-image allowlist

The existing source-image allowlist is a machine-readable section used by `scripts/consent_validate.py`.

- Inspect the actual on-disk allowlist before editing.
- Preserve its required heading, machine-readable format, exact filenames, hashes, status, scope and expiry information.
- Do not invent, remove, reactivate, expire or modify any consent entry as part of this documentation rewrite.
- Do not assume historical consent is still valid.
- Do not copy an outdated allowlist from this prompt over the actual file.
- Ensure the rewritten document remains compatible with the consent validation script.
- If the existing allowlist conflicts with another instruction, preserve the actual consent state and report the conflict rather than silently changing it.

### Final verification

After rewriting:

1. Check the complete file for contradictions and duplicate rules.
2. Verify that the consent validation script can still read the allowlist.
3. Confirm automatic Pod STOP permission is explicit.
4. Confirm START requires approval and TERMINATE/DELETE requires separate approval.
5. Confirm routine work can proceed without repeated interruptions.
6. Show me a concise summary of the changes.
7. Confirm that only the root `CLAUDE.md` was modified.

**Strict restrictions for this task:** Do not upload anything, start or stop a Pod, deploy infrastructure, push code, change the allowlist, or spend money. This is a documentation-only task.
## Source-image allowlist: three-source sharpness test (2026-11-28)

**This heading is the fixed name the gate script (`scripts/consent_validate.py`) looks for.** Section RESTORED on 2026-12-02 by Claude on the owner's written instruction in this session, because `CLAUDE.md` was overwritten on disk (15:04) by other text that did not contain the allowlist; nothing else in this file was changed. The earlier history (D1 two-person test, expired) is in `notes/backup_before_perf_benchmark_CLAUDE.md`; the overwritten file is kept as `notes/backup_CLAUDE_overwritten_1504.md`.

- **RE-ACTIVATION for the GPU performance benchmark (2026-12-02):** Owner's statement: "Use <P002 image> for the benchmark, I confirm adult and consent". Claude cannot verify identity or age from a photo; this is the owner's written statement that the person shown is 18 or older and agrees to this one private technical test.
  - **Scope:** the GPU performance benchmark of `docs/GPU_BENCHMARK_PLAN.md` / `docs/GPU_BENCHMARK_RUNSHEET.md` ONLY (one Pod session, Pod `06a2r12johmaf2`, cap $0.40 and 40 minutes, A40 at $0.59/hour, no new render after T+32 min), one-person renders and two worker jobs with this one photo. The owner gave the final go-ahead on 2026-12-02 ("just proceed ... the pod is on and chargeable").
  - **Exact file (nothing else is covered):** `<P002 image file in selfies/consent/>` (code P002; its file name, copy and exact SHA-256 are written into this record again at every activation; the unredacted record of the 2026-12-02 activation is kept privately outside the commit). P005, P001, P003, P004 and every other image are NOT covered.
  - **Not allowed:** public sharing or publication, promotion, model training, any other person's image, any further run or Pod session beyond this benchmark.
  - **Expiry:** this activation ends when the benchmark report is delivered, when the image's hash changes, or when the owner revokes it in writing. To end it, change the status below to EXPIRED.

- **Activation ENDED (2026-12-02):** the GPU performance benchmark ran once (Pod `06a2r12johmaf2`) and its report (`notes/perf_report.md`) was delivered, so the activation above has expired. The status below is EXPIRED; any further use of this image needs a new explicit owner decision.

  - **Scope:** ONE solo render of `drishyam_solo_01_s1_labelled.mp4` (worktree `gpu-optimization`, `templates/prep/drishyam_solo_01/`) on one Pod session, owner-started, cap $0.25 at $0.59/hour, no new render after T+18 min, hard stop T+20 min. Still needs the owner's final approval before any upload.
  - **Exact file:** `selfies/consent/P006_sarthabhai.jpg` (code P006, byte-identical copy of `selfies/sarthabhai.jpg`, SHA-256 e38987f5ceec0f92d99e90eac1def53ab22d992ef1f5d5f9a5be15aae68ded17). P002 (benchmark, expired; its placeholder line was removed), P001, P003, P004, P005 and every other image are NOT covered.
  - **Not allowed:** sharing, publication, promotion, model training (for the photo and the output), any other image, any further run or Pod session.
  - **Expiry:** ends when the test report is delivered, when the image's hash changes, or when the owner revokes it in writing. To end it, change the status below to EXPIRED.

- **Activation ENDED (2026-12-03):** the one solo render ran (Pod `hsvre23ul3fkr9`, output `out/solo_drishyam/Q1_P006_sarthabhai.mp4`) and the result was reported, so the activation above has expired. Any further use of this image needs a new explicit owner decision.

- **ACTIVATION for the first two-person private technical GPU test (2026-12-03):** Owner's written statement: "Use P002_virat.jpg left and P003_rohit.JPG right, both adults, approved". Claude cannot verify identity or age from a photo; this is the owner's statement that both persons shown are 18 or older and approved this test. The owner's statement did not list sharing limits, so the same private-technical-test limits as the earlier activations are recorded below; the owner may object or change them in writing.
  - **Scope:** the first two-person test of `docs/DUO_GPU_TEST_RUNSHEET.md` ONLY: template `templates/private_test/duo/duo_couch_talk_1.mp4` (private, unlicensed footage), one Pod session, A40 at $0.59/hour or less, cap 25 minutes and $0.25, no new job after T+20 min, hard stop T+25 min. Photo 1 = P002 on the LEFT person (dark polo), photo 2 = P003 on the RIGHT person (white shirt). This record is NOT permission to deploy, upload, start or run anything: the Pod, the rate and the owner's final go are still required.
  - **Exact files (nothing else is covered):** `selfies/consent/P002_virat.jpg` (byte-identical copy of `selfies/img_Virat_Kohli.jpg`, SHA-256 00798ba8ca4fdaa44eb93528381c83d0ebf0ac8fde82fdfe2c2a85e9f45ede03) and `selfies/consent/P003_rohit.jpg` (byte-identical copy of `selfies/img_rohit.jpg`, SHA-256 0abde6a421edce0bdd3a8c33716fcbb4d1a066d76b3bb8a2b8d77f91301341bd). P006 (solo test, ended), P001, P004, P005 and every other image are NOT covered.
  - **Not allowed:** sharing, publication, promotion, model training (for the photos and the outputs), any other image, any further run or Pod session.
  - **Expiry:** ends when the test report is delivered, when either image's hash changes, or when the owner revokes it in writing. To end it, change the status below to EXPIRED and remove the two lines.

- **Activation ENDED (2026-12-03):** the first two-person test ran once (Pod `hsvre23ul3fkr9`, outputs in `out/duo_test/`) and its report was delivered, so the duo activation above has expired. Any further use of P002 or P003 needs a new explicit owner decision.

- **ACTIVATION for the first real-GPU test of the RemotePodRunner (2026-12-03):** Owner's written messages: "Use P002_virat.jpg and P003_rohit.jpg for the tests, pod rate is $0.59/hr ... do not pause after I start or share pod details", and, answering Claude's question in this session, "Yes, both 18+ and agreed" (the person in each photo is 18 or older and has agreed to these private technical tests only, not for sharing, publishing, promotion or training) and "Solo = P002". Claude cannot verify identity or age from a photo; this is the owner's statement.
  - **Scope:** ONE Pod session, owner-started, A40 at $0.59/hour, cap 25 minutes and $0.25, no new job after T+20 min, hard stop T+25 min, at most 4 render attempts: one SOLO job (`drishyam_solo_01`, photo P002) and one DUO job (`duo_couch_talk_1`, photo 1 = P002 on the LEFT person, photo 2 = P003 on the RIGHT person) through the local frontend and the RemotePodRunner (`docs/FIRST_GPU_TEST_CHECKLIST.md`). Private, unlicensed template footage. The owner asked that the session run through without pausing once the Pod details are shared; the Pod, the rate and the cap are the approved limits, and the model download named in the checklist is part of this session.
  - **Exact files (nothing else is covered):** `selfies/consent/P002_virat.jpg` (SHA-256 00798ba8ca4fdaa44eb93528381c83d0ebf0ac8fde82fdfe2c2a85e9f45ede03) and `selfies/consent/P003_rohit.jpg` (SHA-256 0abde6a421edce0bdd3a8c33716fcbb4d1a066d76b3bb8a2b8d77f91301341bd), both byte-identical to their originals (checked today). P001, P004, P005, P006 and every other image are NOT covered.
  - **Not allowed:** sharing, publication, promotion, model training (for the photos and the outputs), any other image, any further Pod session.
  - **Expiry:** ends when the test report is delivered, when either image's hash changes, or when the owner revokes it in writing. To end it, change the status below to EXPIRED.

- **Activation ENDED (2026-12-03):** the first real-GPU test ran once (Pod `wsq5en2fwfpnmk`: solo `drishyam_solo_01` with P002, then duo `duo_couch_talk_1` with P002 left and P003 right; outputs in `out/pod_session/results/`) and the result was reported, so the activation above has expired. Any further use of P002 or P003 needs a new explicit owner decision.

- **ACTIVATION for the first real M3 GPU test (2026-12-03):** Owner's written statement in this session: "i approve img_rohit.jpg: he is adult and i have consent" and "continue do not pause". Claude cannot verify identity or age from a photo; this is the owner's statement that the person shown is 18 or older and agrees. The statement did not list sharing limits, so the same private-technical-test limits as earlier activations are recorded; the owner may object or change them in writing.
  - **Scope:** ONE Pod session, Pod `jeacfw57ndzbuk` (A40 at $0.59/hour, deployed 18:02 IST), cap 20 minutes and $0.20, no new job after T+15 min, hard stop T+20 min, at most 2 render attempts: one solo job with template `m3_ironman_labelled` and photo P003, through the local frontend and the RemotePodRunner. Private, unlicensed template footage; the 13-model download is part of this session.
  - **Exact file (nothing else is covered):** `selfies/consent/P003_rohit.jpg` (SHA-256 0abde6a421edce0bdd3a8c33716fcbb4d1a066d76b3bb8a2b8d77f91301341bd, byte-identical to `selfies/img_rohit.jpg`, checked today). P002 and every other image are NOT covered.
  - **Not allowed:** sharing, publication, promotion, model training (for the photo and the output), any other image, any further Pod session.
  - **Expiry:** ends when the test report is delivered, when the image's hash changes, or when the owner revokes it in writing. To end it, change the status below to EXPIRED and remove the line.

- **Activation ENDED (2026-12-03):** the first real M3 test ran once (Pod `jeacfw57ndzbuk`: solo `m3_ironman_labelled` with P003, job `15eba770d7be18dccae2cfc5`, output in `out/pod_m3/storage/outputs/`); the owner stopped the Pod at 18:10 IST and the result was reported, so the activation above has expired. Any further use of P003 needs a new explicit owner decision.

- **ACTIVATION for two private technical solo renders (2026-12-07):** Owner's written statements in this session: "i approve mes as P002_virat.jpg , and anush.png both are adult and i have consent of both" and "I approve proceeding with the private technical-test renders using both photos: Render 1: P002_virat.jpg, Render 2: anush.png". Claude cannot verify identity or age from a photo; this is the owner's statement that both persons shown are 18 or older and agreed to this private technical test only.
  - **Scope:** at most two solo renders with template `kling_solo_01_labelled.mp4` (id `kling_solo_01`, SHA-256 29b5e0bfd752d9ce4e93ed9d29cee340aa9f48b059c1636da32ca399dcd015da; changed from Drishyam by the owner on 2026-12-07: "only change the person in brown suit", same photos, same limits, same rate; the Drishyam template is no longer in scope): render 1 with P002 (done), render 2 with P008 (hardik.jpg); on 2026-12-07 the owner replaced `anush.png` by `hardik.jpg` for render 2 ("he is adult and i have consent of him"); `anush.png` / P007 is no longer covered (its entry was removed); the owner asked to continue render 2 and on 2026-12-07 the owner approved one more Pod for render 2 only: at most 8 minutes and a new total of $0.30 for the whole session (the earlier $0.20 total was already about used up). Private test only. NOT covered: any other template (including `templates/source/10.mp4` and any romantic scene), public sharing, publication, promotion, model training. GPU session limits approved by the owner in writing on 2026-12-07: A40, maximum 20 minutes, $0.20 total, 2 attempts, private technical testing only; the Pod is deployed by the owner, and the exact Pod id, host, port, deploy time and displayed price must still be received and validated before any upload or render; never Terminate, Stop only after the authorized job completes; the Network Volume stays intact.
  - **Exact files (nothing else is covered):** `selfies/consent/P002_virat.jpg` (byte-identical copy of `selfies/img_Virat_Kohli.jpg`, SHA-256 00798ba8ca4fdaa44eb93528381c83d0ebf0ac8fde82fdfe2c2a85e9f45ede03) and `selfies/hardik.jpg` (code P008, SHA-256 5171a3f0938d2e8c851141aee52f862da79ec7b8355962ba60434a5bf542ec79; owner statement 2026-12-07: adult, with his consent, private technical test only). P001, P003, P004, P005, P006 and every other image are NOT covered.
  - **Expiry:** ends when the test report is delivered, when either image's hash changes, or when the owner revokes it in writing. To end it, change the status below to EXPIRED and remove the two lines.

`SRCIMG_STATUS=ACTIVE`
`SRCIMG code=P002 name=img_Virat_Kohli.jpg sha256=00798ba8ca4fdaa44eb93528381c83d0ebf0ac8fde82fdfe2c2a85e9f45ede03 adult_18plus=confirmed`
`SRCIMG code=P008 name=hardik.jpg sha256=5171a3f0938d2e8c851141aee52f862da79ec7b8355962ba60434a5bf542ec79 adult_18plus=confirmed`
