# Template quality system: Phase 3 checker hook plan

Date: 2026-12-24. Status: **PLAN ONLY. Nothing in this file is implemented.** It needs your review and approval before any code is written.

Basis: branch `session4/quality-phase1` at `e710a7a`, on top of `release/stable` (`7585b27`), not pushed. Already committed there and default off: `OUTPUT_KEEP_PASS1` (`7d7cfd7`) and the Phase 1 checker, profiles and tests (`e710a7a`). This plan follows `notes/template_intelligence_quality_system_v1.md` sections 7 and 9 and `notes/template_quality_decisions_2026-12-24.md`. It does not replace them.

Rules this plan keeps: no GPU, Pod, upload, push, deployment or spend now. Labels in this file: **MEASURED** (a number I read from a file or a run), **ESTIMATE** (reasoned, not measured), **UNKNOWN** (not read or not measurable today). No money figures.

## 0. Section map

1. Summary and what changed from the earlier plan
2. Where the hook sits in the job
3. Components and files
4. Flags
5. What the hook does inside a job
6. What it records and where you can read it
7. Template-side scan files
8. Profile guard (second step)
9. `health` fields
10. Packaging and release path
11. Tests and exit criteria
12. Milestones
13. Time, disk and cost
14. Risks and unresolved problems
15. Decisions I need from you

## 1. Summary

**The hook is a measuring step, not a repair.** It runs after the existing output check, reads the finished video and the kept pass-1 file, and records numbers. It never changes the video and never fails a job. **Phase 3 alone makes no MP4 better.** Its value is that Phase 4 can then compare real GPU renders with numbers and with human review.

**Six facts from the worker code change what the earlier plan said.** I read these today at `release/stable`.

| # | Finding | Effect on the plan |
|---|---|---|
| F1 | The key rule in `worker/storage.py` (`KEY_RE`) and the identical one in `web/lib/storage.ts` accept only `outputs/<24 hex>.jpg/png/mp4`. A file `outputs/<id>.quality.json` would be refused. The API's `removeOutput` also deletes only `outputs/<id>.mp4`. | **Decision 4 changes.** "Numbers-only report beside each output in the bucket" needs an API-side change (key rule in two places, deletion, retention). I move it to Phase 5. Phase 3 and 4 record to the worker log and the cost log. See section 6. |
| F2 | The Phase 1 checker is hard-coded to the CPU (`init_facefusion(score, "cpu")`), and its template scan is rebuilt in the job whenever the cached scan does not match. | The worker entry must take a provider setting, and must **never rescan the template inside a job**. CUDA use of the checker is untested (UNKNOWN). |
| F3 | The worker image copies only `worker/*.py`, `verify_swap.py`, `count_faces.py` and `worker_boot.sh`, and the `.dockerignore` allowlist matches. `scripts/template_quality/` is not in the image. | Two packaging edits, both on a `release/stable`-based branch (section 10). |
| F4 | The finalizer is either `LabelBakedFinalizer` (video stream copy, audio re-encoded to AAC 160k) or `FfmpegFinalizer` (label overlay, second H.264 encode, CRF 17). Which one is live is UNKNOWN. | The hook checks the file **before** the finalizer, the same kind of file the Phase 1 thresholds were calibrated on. Audio lag introduced by the finalizer is not seen by the hook. That needs one offline check of a delivered MP4 in Phase 4. |
| F5 | `keep_pass1` keeps nothing for contact parts and one-person jobs. | `PARTNER_CHANGE` cannot run on frames of a contact part. Those ranges are recorded `NOT_RUN`, never `PASS`. |
| F6 | The worker process has no OpenCV. Only the FaceFusion interpreter (`/opt/ffenv/bin/python`) has it. | The checker runs as a **subprocess** (like `SubprocessFaceCounter`). The profile guard is pure Python and runs in the worker process. |

## 2. Where the hook sits in the job

```
claim -> template_verify -> [GUARD, observe only: records, changes nothing]
      -> photos decode -> consent -> render (keeps pass-1 only if OUTPUT_KEEP_PASS1=1)
      -> [repair, off by default] -> checker.check (existing; can fail the job)
      -> [QUALITY HOOK, observe only]  <- new
      -> finalize -> upload -> complete
```

Why after `checker.check` and before the finalizer:

- A job the existing check rejects is retried or failed anyway, so it does not spend hook seconds.
- The Phase 1 thresholds were measured on raw render files, not on label-overlaid ones (F4).
- The hook reads files only. It cannot alter the delivered bytes.

## 3. Components and files

| File | Change | Default |
|---|---|---|
| `worker/quality.py` (new) | `QualityHook` interface, `SubprocessQualityChecker` (same shape as `SubprocessFaceCounter`: python, script, cwd, providers, injectable `exec_fn`), budget logic, report whitelist and summary builder | not built unless flag set |
| `worker/core.py` | `Worker(quality=None)`; one guarded call after `checker.check`; result goes only into `extra["quality"]` and one log line | hook absent = code path unchanged |
| `worker/serverless.py` | read the flags, build the hook, add `health` fields | flags unset |
| `scripts/template_quality/qc_worker.py` (new, runs in the FaceFusion interpreter) | one entry that runs STRUCTURE, AUDIO, the Phase 1 detection checks and `PARTNER_CHANGE`, grades with the ported rules, writes one report file | not run unless the hook calls it |
| `worker/profiles.py` (new, second step) | load the profile and strategy catalogue, call `guard(...)` in `observe` | off |
| `infra/docker/Dockerfile.worker`, `.dockerignore` | copy `scripts/template_quality/*.py` and the baked data (section 10) | n/a |
| `docs/FEATURE_FLAGS.md`, `scripts/release/release_check.py` | one row per flag (rule R6); default-off list (rule R7) | n/a |
| tests | section 11 | n/a |

Reused without change: the checker code ported in Phase 1 (`core.py`, `grading.py`, `newchecks.py`), the report builder `newchecks.build_report`, the profile guard `profile.guard`, and `RunResult.pass1_files`.

## 4. Flags (names PROPOSED)

Earlier plan names (`QUALITY_*`) are replaced to match the existing `OUTPUT_*` family (`OUTPUT_REPAIR_FRAMES`, `OUTPUT_KEEP_PASS1`).

| Variable | Values | Default | Meaning |
|---|---|---|---|
| `OUTPUT_QUALITY_CHECK` | `off`, `cheap`, `full` | `off` | `cheap` = STRUCTURE and AUDIO only: ffprobe and ffmpeg, no detection, no GPU. `full` = every check the template's profile requires. Any other value raises at start-up, naming the variable and the allowed words (the existing `_choice` helper). **Config detail found by reading R7:** the default-off release check treats any truthy config value as ON and a `None` as "not present", so the config key must hold `""` (falsy, not `None`) when off, not the word `off`. |
| `OUTPUT_QUALITY_MAX_S` | seconds, 5 to 600 | 60 (**ESTIMATE**, to be replaced by the Phase 4 measurement) | Hard cap on the hook. Also capped by the time the job has left (section 5). |
| `OUTPUT_QUALITY_GUARD` | `off`, `observe` | `off` | Second step (section 8). There is no `enforce` value in this phase. |
| `OUTPUT_KEEP_PASS1` | `1` or unset | off | Existing flag. `PARTNER_CHANGE` needs it. Without it that check is `NOT_RUN`, so a duo's machine verdict can be at best `INCOMPLETE`. |
| `COUNT_FACES_PROVIDERS` | `cpu`, `cuda` | existing | Reused for the hook's detection checks instead of adding a knob: it names the provider the image's detectors run on. Your call (section 15). |

## 5. What the hook does inside a job

1. **Skip conditions, each recorded with a reason:** mode `off`; template has no profile; shutdown requested; not enough time left.
2. **Budget:** `min(OUTPUT_QUALITY_MAX_S, job_timeout_s - elapsed - reserve)`. The reserve covers finalize and upload and is **ESTIMATE 30 s** until measured. Under 10 s left means `NOT_RUN(reason=budget)`. `JOB_TIMEOUT_S` on the live endpoint is UNKNOWN; the code default is 240 s.
3. **Inputs written to a small job file in the workdir:** template path, output path, photos (for identity), person count and slots, the kept pass-1 files with their `start_frame`, the template scan file, the profile, the provider.
4. **Run:** `qc_worker.py` as a subprocess in the FaceFusion folder. `exec_fn` is injectable for tests. A timeout kills the child. (Whether `repair._run` kills the whole process group: UNKNOWN until I read it; the implementation will verify and test it.)
5. **Order inside the checker:** cheap checks first, then detection checks by priority (contact ranges first, then every 4th frame elsewhere, as in the v1 plan). On the deadline it writes a **partial report**: every check not reached is `NOT_RUN`. A missing check is never `PASS`.
6. **Result:** `OK`, `NOT_RUN(reason)` or `ERROR(reason)`. Any exception, bad exit, missing file or malformed report becomes `ERROR` and the job continues. The hook's verdict never reaches `JobError`. Enforcement is Phase 5 and a separate code path.
7. **Cleanup:** the report file and the kept pass-1 files sit in the job workdir and go with it. Nothing is uploaded.

## 6. What it records and where you can read it

**Record (numbers only), schema `mq_summary_v1` (PROPOSED):**

- `mode`, `status`, `reason`, `seconds` per stage and in total, `budget_s`
- `machine_verdict`: `MACHINE_PASS`, `REVIEW`, `FAIL` or `INCOMPLETE`. The name says machine. It is never a quality PASS.
- per check: status and, where it applies, the measured value and the limit
- flagged frame numbers (capped at 50)
- `profile_id`, `profile_sha256` (first 12), `template_id`, `template_sha256` (first 12)
- `calibration: single-clip`, `enforcement: not_allowed`

**Never recorded:** photos, photo names, photo hashes, frames, face crops, user ids. A test enforces a whitelist of keys.

**Size:** the Phase 1 full reports are 4.2 to 5.7 KB each (**MEASURED**: ten files, 46 KB in all). The summary kept for the log is about 1 KB (**ESTIMATE**).

**Where it goes in Phase 3 and 4:** one `log.info("quality check mode=... status=... machine=...")` line, as the repair already does (`worker/core.py:208`), plus a `quality` key in the cost-log record. The cost log defaults to a local file (`/tmp/mytrend/cost_log.jsonl`) that does not outlive the worker. **How you read endpoint logs today is UNKNOWN** (the RunPod key on this PC returns 401). For the capped Phase 4 session, the session owner reads the log lines and `health`.

**Durable report options (decision 4, revised):**

| Option | API change | Deleted with the output | Verdict |
|---|---|---|---|
| A. Log line and cost log only | none | n/a (log retention UNKNOWN) | **Use in Phase 3 and 4** |
| B. `outputs/<id>.quality.json` | key rule in worker and web; `removeOutput`; retention | needs the delete change | Phase 5, with your approval |
| C. New prefix `reports/` | key rule in both, list and delete code | needs new delete code | not recommended: more surface than B |

## 7. Template-side scan files

The checker needs the **template's** face boxes, tracks and contact flags. They are the same for every job on that template. Phase 1 measured scan files of 14 to 48 KB (**MEASURED**, four cached scans).

- **Rule:** the scan file is keyed by template SHA-256, scan version, stride and detector score. A missing or mismatched file means the template-dependent checks are `NOT_RUN(reason=template_scan_missing)`. The hook **never scans the template inside a job**, because that would roughly double the detection work (**ESTIMATE**).
- **Phase 4 delivery:** baked into the staging image (five templates, under 250 KB, **ESTIMATE**). This needs no API change and no upload to storage.
- **Phase 5 delivery:** `templates/<id>.scan.json`. That key already passes `KEY_RE` (`templates/...json`), so no key-rule change. Publishing it needs the admin publish change (`web/lib/admin_publish.ts`, the same "dependent file first" rule as `registry.json`), which is an API change and needs approval.
- **Offline build:** by the existing Phase 1 `scan` command on this PC, CPU, minutes per video. For the five Phase 1 templates some scans are already cached.

## 8. Profile guard (second step)

Build the guard **after** the hook works. In `observe` it changes nothing and measures nothing about the video, so it does not help Phase 4's comparison.

- `worker/profiles.py` loads the profile for the job's template and the strategy catalogue, calls `profile.guard(entry, profile, catalogue, "observe")`, which returns `{mode, action: ok|flag|refuse, reasons[], strategy}`, and records it. In `observe`, `refuse` is only a recommendation.
- **Single source, no drift:** the image ships `scripts/template_quality/profile.py` and `worker/profiles.py` imports it by file path. If the file is absent the guard records `NOT_RUN`. Alternative: port the code into `worker/` with a test that both copies return identical results on the same inputs. I recommend the first.
- **Profile source:** the six v0 profiles and the catalogue are baked into the staging image (a few KB) with their file hash in `health`. Moving them next to `registry.json` in the bucket is Phase 5 and needs the admin publish change.
- Reasons the guard already produces: `profile_missing`, `profile_stale`, `people_conflict`, `strategy_unknown`, `strategy_rejected`, `unsupported_profile`, `strategy_candidate_only`, `settings_drift:<keys>`, `strategy_not_validated_for_this_template`.

## 9. `health` fields

`health` today does not report the repair flags, so the endpoint's state can only be read from the console. Add, with no secrets and no paths:

`quality`: `{check, max_s, guard, profiles: {count, sha256_12}, scans: {count}}`, `repair`: `{frames, pad_after}`, `keep_pass1`, `count_faces_providers`, `job_timeout_s`.

This closes the blind spot **only if someone can call `health` on the live endpoint. Whether your current access can: UNKNOWN.** An image revision field needs a build argument; the build script has none today (earlier memory note), so it is optional and not planned here.

## 10. Packaging and release path

- **Dockerfile (from `release/stable`, not from `main`):** add `COPY scripts/template_quality/*.py /opt/mytrend/template_quality/` and the baked data folder; add the matching allowlist lines to `Dockerfile.worker.dockerignore`. `main` holds uncommitted edits to both files by someone else and lacks the repair commit, so I do not copy from `main`.
- **No new model.** The checker uses `arcface_w600k_r50`, `yoloface_8n`, `2dfan4`, `fan_68_5` and `xseg_1`, which the v1 plan found in the 15-model manifest. A Phase 3 test will assert that the checker's model list is a subset of the manifest.
- **Local image only.** Build locally, run the full worker suite in it, do not push. A GHCR push, staging endpoint, API flag and GPU session are Phase 4 and each needs your approval.
- **Order of any later change:** image tag, endpoint, API flag, one template. Rollback: previous tag, flags unset.

## 11. Tests and exit criteria

New tests (fake runner and fake checker pattern already in `worker/fakes.py`):

1. **Flags unset:** the job result, cost-log keys and log lines equal a frozen baseline taken from `release/stable`. This is the plan's "byte-identical with flags unset" test.
2. Hook raises, times out, returns garbage, or reports `FAIL`: the job still completes and records `ERROR` or the verdict.
3. Budget arithmetic: skipped under 10 s left; capped by `OUTPUT_QUALITY_MAX_S`; reserve respected.
4. `SubprocessQualityChecker` command line, including provider, deadline and the kill on timeout.
5. Report privacy: only whitelisted keys; no photo path or hash anywhere.
6. Partial report: unreached checks are `NOT_RUN`, never `PASS`.
7. No template rescan in a job: a missing scan file gives `NOT_RUN`.
8. Heartbeats continue while the hook runs (**UNKNOWN until tested**).
9. `health` fields; R6 and R7 release checks. R7 reads the config values (`on = [k for k, v in vals.items() if v]`), so a test asserts the new keys are `""` when unset and that the check passes (see the `OUTPUT_QUALITY_CHECK` row in section 4).
10. In the local image on CPU: `qc_worker.py` run on the Phase 1 renders reproduces the Phase 1 per-check statuses for the three bad renders and the clean one.

**Phase 3 exit criteria:** full worker suite passes (the 4 known unrelated problems listed in the `keep_pass1` report stay as they are, and I report them again); test 1 passes; test 10 matches Phase 1; every flag documented. **CUDA behaviour is not an exit criterion**: it cannot be tested without a GPU.

## 12. Milestones

| Step | Content | Needs from you |
|---|---|---|
| M3a | `worker/quality.py`, core wiring, flags, docs, tests 1 to 9 (fake checker) | approval to write worker code, default off |
| M3b | `qc_worker.py` in the FaceFusion interpreter, provider argument, no-rescan rule, partial reports | none beyond M3a |
| M3c | Dockerfile and allowlist edits, local image, suite in image, test 10 | none (local build, not pushed) |
| M3d | `worker/profiles.py`, guard in `observe`, baked profiles, `health` | none |
| M3e | handoff note: what Phase 4 must approve and measure | none |

I recommend **M3a to M3c first**, then M3d. **Smallest useful stop point: end of M3c.**

## 13. Time, disk and cost

Everything here is an **ESTIMATE** unless marked. It adds to the v1 plan's section 10, which still stands.

| Item | Where | Added per job | Basis |
|---|---|---|---|
| `cheap` mode | worker CPU, no GPU | about 1 to 3 s | ffprobe plus an 8 kHz mono audio decode; **unmeasured** |
| `full` mode | worker GPU | v1 plan: about +9 to +18 s on `rk_sunset_hug` range-targeted (+12 to +24 % of its 73 s warm, **MEASURED** 73 s) | **GPU seconds per scanned frame UNKNOWN**; Session 1's quiet-CPU rate was 0.77 to 1.08 s per scanned frame |
| Checker model load per call | worker | UNKNOWN | the same per-call load `count_faces` already has |
| Kept pass-1 file | worker disk, job only | about 9 MB per 245-frame duo (**MEASURED**, 8.9 MB) | removed with the workdir |
| Report | log and cost log | under 1 KB (**ESTIMATE**) | no storage object in Phase 3 or 4 |
| Added GPU cost | | not stated | convert seconds with the endpoint's rate |

Phase 4 must measure p50 and p95 added seconds per mode on the owner's GPU, and compare GPU numbers with CPU numbers on the same render (section 14, R2).

## 14. Risks and unresolved problems

- **R1. Weak calibration.** The thresholds were measured on one clip with provisional labels (no human has rated any frame). That is why every report says `calibration: single-clip` and `enforcement: not_allowed`. The numeric bar for enforcing a check is **UNKNOWN**.
- **R2. CPU thresholds on GPU.** A different execution provider can change detector scores and embeddings slightly. Until the same render is scored on CPU and on GPU and the two compared, GPU numbers are not comparable with the Phase 1 calibration.
- **R3. Blind spots.** Contact parts have no kept pass-1 (F5). The finalizer's audio re-encode is not seen (F4). The current frame-172 type defect is a WARN at best.
- **R4. Time budget.** The hook runs inside `JOB_TIMEOUT_S`. If the live value is smaller than the sum of render, repair, check and finalize, the hook skips itself. That protects jobs but means no data for slow jobs.
- **R5. Retries.** The hook runs only on the attempt about to be delivered. A retried job records only the last attempt.
- **R6. Observability.** I cannot read the live endpoint now. Without a way to read logs or `health`, a Phase 4 run produces numbers nobody can see.
- **R7. Not covered:** `RemotePodRunner` (it does not keep pass-1 and the checker needs the worker image); the Gate 2a and hosted-Pod paths.
- **R8. Observe-only value.** If Phase 4 shows the checker flags the defects humans see and does not flag clean frames, enforcement and retry (Phase 5, 6) become possible. If not, the hook has still not harmed a job, and the next step is better analysis, not more code in the worker.

Not verified by me: `repair._run` kill semantics; whether heartbeats keep running during a long subprocess; which finalizer is live; the live `JOB_TIMEOUT_S`; whether CUDA runs the checker at all.

## 15. Decisions I need from you

1. **Approve M3a to M3c** (worker code, default off, local image only, not pushed)? M3d after.
2. **Report storage.** Accept log line and cost log only for Phase 3 and 4, and move the bucket object to Phase 5? This revises decision 4 because of finding F1.
3. **Flag names.** `OUTPUT_QUALITY_CHECK`, `OUTPUT_QUALITY_MAX_S`, `OUTPUT_QUALITY_GUARD` instead of the v1 names `QUALITY_*`?
4. **Provider.** Reuse `COUNT_FACES_PROVIDERS` for the hook, or a separate setting?
5. **Profiles and scans for Phase 4.** Baked into the staging image first, bucket delivery in Phase 5?
6. **How can you read the endpoint's logs and `health`?** Without it, Phase 4's results cannot be read. The 401 on the key on this PC is still unresolved.

**Not requested now:** any GHCR push, endpoint change, API change, GPU session, Pod or upload. Each stays a separate approval in Phase 4.
