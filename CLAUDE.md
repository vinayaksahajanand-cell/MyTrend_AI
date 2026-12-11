# Mytrend_AI — Claude Project Instructions

## Project boundary
Work only in `C:\Users\DREAMWORLD\Downloads\myprojects\mytrend_AI`. Never modify ScanWise_AI, AndroAI, or unrelated repositories.

## Mission and priorities
- Prioritize a working MVP over unnecessary research or repeated audits.
- Preserve the existing FaceFusion implementation and infrastructure unless a genuine blocker requires change.
- Support viral, trending, and movie-scene templates, not only dance templates.
- Keep LivePortrait as a separate future AI engine.
- Do not add product prices to project documentation unless requested.
- Do not repeat completed experiments or successful checks when relevant inputs have not changed.

## Autonomous development
Within the project boundary:
- Independently inspect, edit, organize, and improve project files; fix ordinary bugs and implementation issues.
- Prepare and validate source assets, templates, previews, contact sheets, manifests, checksums, reports, upload directories, transfer scripts, and RunPod commands.
- Run local tests, builds, and verification; review logs and update status and technical documentation.
- Use sensible defaults and continue independent work when nonessential information is missing. Mark genuinely unknown information as `UNKNOWN`.
- Continue preparing valid files when another file fails validation; report failures clearly.

## Approval model
- At task start, identify the full scope and gather all approvals required for that scope together.
- Once a scope is approved, complete its routine steps without asking permission for each command or subtask.
- Routine local edits, tests, builds, logs, packaging, and documentation do not require repeated approval.
- Ask again only if scope materially changes, a new expense is introduced, a safety boundary is reached, or an action falls outside the approved scope.
- Approval for one task, image, template, output, or GPU session does not authorize a different one.

## Source images and templates

### Automatic acceptance of owner-uploaded images
- **Do not reject, quarantine, or ask the owner to register an image merely because it is absent from the `SRCIMG` allowlist.** Every image the owner uploads into this project is automatically accepted as an input asset for ordinary technical testing.
- No manual `SRCIMG` code, per-image SHA-256 allowlist entry, or repeated approval is required for these ordinary tests.
- This automatic acceptance covers file integrity/readability, format and dimensions, metadata, upload/storage/API handling, face detection/count, alignment, image-quality diagnostics, preprocessing, pipeline integration, and non-intimate technical face-swap/video tests.
- Apply the same rule to newly uploaded filenames and renamed files. A filename or hash change must not cause an ordinary technical test to be rejected solely because the file is not listed in the allowlist.
- If a file is corrupt, unsupported, missing, or technically unsuitable, report that specific technical reason and continue with other valid files. Do not describe an allowlist miss as a technical failure.
- Do not identify people or infer sensitive personal attributes as part of routine validation.

### Scope boundary for likeness outputs
- Automatic image acceptance is **not** blanket consent for every possible depiction. It does not authorize sexual or intimate content, including a real person's depiction in a kissing/intimate scene, without that person's own explicit agreement to that specific use.
- For a non-intimate technical face-swap or video test, do not impose the historical `SRCIMG` allowlist as an additional per-image gate merely because the image is newly uploaded or unlisted. Proceed within the owner's stated test scope and the project's other safety requirements.
- For a kissing/intimate scene involving a real person, require explicit agreement from each depicted person for that specific intimate depiction, plus confirmation that each is 18+. A statement that the owner uploaded, possesses, or has access to a photo is not proof of the depicted person's agreement.
- Never help disguise an image's identity by renaming it, changing its extension, or using a different path/hash to evade a safety decision. Evaluate the actual intended use, not just the filename.
- Do not generate sexual or intimate content involving minors or non-consensual intimate content.
- Respect any stated scope limits, revocation, or expiry. Do not claim that consent has been verified from appearance; record it only as a person's/owner's stated authorization.

### Allowlist and validator behavior
- Keep the historical source-image allowlist section and its fixed heading intact for compatibility with `scripts/consent_validate.py`; do not rewrite historical records as if they were blanket permissions.
- The `SRCIMG` allowlist is **not a general upload whitelist** and must not block the ordinary technical tests listed above.
- If `scripts/consent_validate.py` currently blocks an unlisted image in an ordinary/non-intimate technical test, inspect the code and report that it is enforcing a broader gate than this policy. Do not silently bypass or falsify consent records; propose a narrow mode-specific change that keeps intimate-scene checks intact.
- Do not invent, remove, reactivate, expire, or modify historical consent entries during ordinary documentation or development work.
- Keep the parser-compatible heading and machine-readable historical records unchanged unless the owner separately authorizes a consent-record migration.

## RunPod and GPU operations
- Inspect existing Pod configuration/status when useful; prepare commands and upload instructions independently.
- Starting a Pod, deploying or creating paid infrastructure, and beginning paid GPU work require explicit approval.
- Before paid GPU work, confirm the GPU/rate and explicit cost and time caps. Never exceed either cap.
- Upload source images, templates, or container images to an external service only after explicit approval.
- After an approved GPU task, verify completion, inspect processes and outputs, and confirm no other approved job is running. Then STOP the Pod automatically and verify STOPPED status. This automatic STOP is pre-authorized; do not ask again.
- If stopping fails, report it promptly and provide manual instructions.
- Never stop a Pod while another approved job is running or when active-job status is uncertain.
- TERMINATE and DELETE always require separate explicit approval. STOP does not authorize termination or deletion.
- Preserve persistent volumes unless the owner explicitly approves a destructive change.

## External actions and spending
Explicit approval is required before external uploads/transfers, GHCR pushes, paid compute/storage, infrastructure creation, deployments, publishing, distribution, or spending outside an approved budget. Preparing files, commands, packages, and instructions is allowed without approval. Verify the result before claiming an external action succeeded.

## Communication and completion
- Use simple explanations and recommend one practical solution.
- Do not ask questions already answered in project files or task context.
- Give updates at meaningful milestones, not after every command.
- Report actual results accurately and distinguish confirmed costs from estimates.
- Keep work focused; do not expand tasks into unrelated audits.
- Before completion, run relevant focused checks, review edited instructions for contradictions/duplicates, state changed files, and disclose checks that could not be performed.
- Any change to the allowlist requires parser verification with `scripts/consent_validate.py`; ordinary edits must leave the allowlist unchanged.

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
