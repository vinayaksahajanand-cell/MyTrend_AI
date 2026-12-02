# Proposed first commit (REVISED 2026-12-02): NOTHING STAGED, NOTHING COMMITTED, NOTHING PUSHED

The repository has no commits yet (`main` is empty). This page lists exactly what the first commit contains and what stays out. The exact file list is `docs/FIRST_COMMIT_FILES.txt` (**452 files, about 3.7 MB**), produced by Git itself from `.gitignore` (`git ls-files --others --exclude-standard`), so `git add .` adds exactly that list.

Owner decisions applied in this revision: (1) the repository stays **private**; (2) `CLAUDE.md` is kept, with names and photo hashes replaced by placeholders where that does not break the consent logic; (3) the old RunPod IP and SSH port are redacted; (4) raw per-session logs are excluded, the 22 reports and the useful result CSVs are included; (5) the git author stays `vinayak <vinayak.sahajanand@gmail.com>`.

## 1. What was changed for this revision (nothing deleted; backups are local and ignored)

| Change | Detail |
|---|---|
| `CLAUDE.md` (allowlist section only; the rest untouched) | removed `P002_virat.jpg`, `img_Virat_Kohli.jpg`, "P005 (anush)" and the P002 SHA-256 from the prose and from the machine-readable line; the line is now `SRCIMG code=P002 name=PLACEHOLDER_P002.jpg sha256=0000...0000 adult_18plus=confirmed`: still well-formed, never matches any file, status `EXPIRED`. At the next activation the real file name and SHA-256 are written again (the activation record says so). Not changed on purpose: the project folder path `C:\Users\DREAMWORLD\...` (Claude's instructions need the working directory). Unredacted original: `notes/backup_before_commit_redaction/CLAUDE.md` (ignored, local only) |
| `docs/INFRA_PHASE3_PLAN.md` | the old Pod's public IP and SSH port replaced by `<IP redacted>` and `<port redacted>`; original in `notes/backup_before_commit_redaction/` |
| `.gitignore` | new rule: raw per-session logs `notes/*_logs/*` excluded, `*.csv` result files re-included, per-run `metrics_<run>_*.csv` excluded (the aggregate `metrics_ALL.csv` stays), plus `notes/perf_logs/README_transcribed.txt` (explains the hand-copied PSNR table) |

Verified after the edits: `consent_validate.py selftest` 109 of 109; the real `CLAUDE.md` still parses as "allowlist expired" (fail closed, same as before); all five PowerShell gate tests pass: `test_perf_ps` 26/26, `test_diag2_ps` 43/43, `test_gate2a_ps` 45/45, `test_movie_ps` 43/43, `test_diag_ps` 28/28.

## 2. Secret and private-data scan of the exact 452-file list

* **No credential:** RunPod, GitHub, OpenAI-style, AWS and Supabase key patterns, private-key blocks, JWTs, bearer tokens, database URLs with a real password: none. Hits seen earlier were test fixtures and placeholders (`<fake password>@db.example.invalid`, `TEST_SECRET`); `.env.example` files list names with empty values.
* **No Pod IP or SSH port** (the old one is redacted; the current Pod's IP and port are in no file).
* **Still present, accepted because the repository is private:** first names tied to image codes (Anush, Virat, Rohit) in 6 docs/notes and in test strings; 8-character prefixes of two photo hashes (`00798ba8`, `98d97c8a`) in 6 files (`docs/DUO_POD_TEST_RUNBOOK.md`, `docs/SHARPNESS_TEST_PLAN.md`, `docs/STATUS.md`, `notes/extra1_report.md` and two `notes/gate2a_*` files); your Windows user name in paths; politicians named in rules text; Pod IDs in the reports. **Do not push this repository to a public host.**
* **Reminder:** please confirm the RunPod key that once sat in the root `.env.example` was revoked.

## 3. PROPOSED for the first commit (452 files)

| Area | Files | What |
|---|---|---|
| `scripts/` | 111 | upload/verify/benchmark/report scripts and their tests |
| `web/` | 80 | the HTTP API, tests, dev registry/catalog, lockfile, its own `.gitignore` |
| `worker/` | 67 | the GPU worker, tests, the AI-label asset |
| `docs/` | 58 | design, runbooks, API handoff package (including the synthetic 206 KB `sample_mock_video.mp4`, a colour-bar test pattern without any person), `PERF_PROGRESS.md`, `STATUS.md`, this proposal and the file list |
| `frontend/` | 21 | the app, tests, lockfile, `.env.example` |
| `infra/` | 19 | SQL migrations, Dockerfiles, boot scripts |
| root | 15 | `README.md`, `CLAUDE.md` (redacted), `.gitignore`, `.env.example`, 11 `results*.csv` |
| `notes/` | 77 | **22 reports** (`notes/*.md`, `facefusion_flags.txt`, `perf_report.md`); `movie_template_tests` (11 test-plan documents), `consent` (procedure documents and an empty register template), `ct_eval` (ground truth and the empty authorized-selfie register), `face_maps` (6 small JSON), 2 `diagnosis*` summaries, `perf_logs/README_transcribed.txt`; and **24 result CSVs**: `metrics_ALL.csv` of diag, diag2, duo, movie, perf, quick and sharp runs, `verify_all_*`/`verify_map_*` checker tables (diag, diag2), `sharp_logs/combined.csv` and `measures.csv`, `perf_logs/checker_timing.csv` and `psnr.csv`, `results_s1/s2.csv`, `timing_s1.csv` |
| keepers | 4 | `.gitkeep` in `selfies/`, `templates/`, `out/`, `music/` |

## 4. EXCLUDED (everything stays on disk; nothing deleted)

| Excluded | Reason |
|---|---|
| `selfies/` (32 files), `templates/` (35 videos, 368 MB), `out/` (193 files, 2.5 GB), `music/`, `infra_models/` (2.9 GB) | faces, third-party footage, generated videos, music, licence-restricted weights (existing rules) |
| raw per-session logs in `notes/*_logs/` (about 305 files: FaceFusion output, commands, GPU samples, Pod identity, cost logs, per-run metrics) | **your decision 4**; the aggregate CSVs and the reports carry the results |
| 25 images in `notes/` (41 MB) | face contact sheets, zooms, frame grabs |
| `notes/session5_review/`, `notes/session6_review/`, `notes/sharp_input/`, `notes/extra1*/` | blind-review packs with answer keys and your pending ratings, personal test statements and the private exception record |
| `notes/backup_*` (187 files incl. the new redaction backups) | pre-edit snapshots; Git history replaces them; some hold stale ACTIVE consent lines and the unredacted names/hashes |
| `.worktrees/`, `package-lock.json` (root, empty) | second copy of the repo; stray lockfile |
| `.env*` (except `.env.example`), keys, `.npmrc`, `node_modules/`, `.next/`, `dist/`, caches, venvs, `.claude/`, `*.log`, `*.sqlite`, `*.db`, `storage_local/`, `frontend/.devauth/` | secrets, dependencies, build output, runtime data |

## 5. Verified staging commands (NOT executed; the checks below were run without staging)

Checks already run, all without staging or committing: `git add -n -A .` (dry run) lists **exactly the 452 paths of `docs/FIRST_COMMIT_FILES.txt`** (identical after sorting); `git check-ignore` confirms these are ignored: the P002 image, `web/.env.local`, `frontend/.devauth/users.json`, a benchmark video, a template, a model file, a raw perf log, the review packs, the backups, a face image in `notes/`, root `package-lock.json`, the worktree files, `web/storage_local`; and these are NOT ignored: `CLAUDE.md`, the synthetic sample video, `notes/perf_logs/metrics_ALL.csv`, `notes/perf_report.md`, `worker/runner.py`, `.env.example`. The index is empty and `HEAD` does not exist yet. Git will use `vinayak <vinayak.sahajanand@gmail.com>` as author and committer.

On your approval the commands are:
```
git add .
git diff --cached --name-only | sort | diff - docs/FIRST_COMMIT_FILES.txt && echo "STAGED SET = LIST"    # must print that line and nothing else
git diff --cached --stat | tail -1                                                                        # about 452 files
git commit -m "<message>"
git log --stat -1 | head -5        # author must read: vinayak <vinayak.sahajanand@gmail.com>
```
No `git push` and no remote exists. If `docs/FIRST_COMMIT_FILES.txt` changes after you read it (it includes itself and this page), regenerate it with `git ls-files --others --exclude-standard | sort > docs/FIRST_COMMIT_FILES.txt` before staging; the check above then still holds.
