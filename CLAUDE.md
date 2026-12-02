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

`SRCIMG_STATUS=EXPIRED`
`SRCIMG code=P002 name=PLACEHOLDER_P002.jpg sha256=0000000000000000000000000000000000000000000000000000000000000000 adult_18plus=confirmed`
