# Persistent FaceFusion infrastructure: design v2 (design only, revised 2026-11-27)

Status: **DESIGN ONLY. Nothing is built, installed, uploaded, created or run.** No Pod, R2 bucket or token, registry package or Dockerfile exists. (est.) = estimate; (verify) = check in Phase 2. v1 is backed up in `notes/backup_before_session6_prep/INFRA_DESIGN_v1.md`.

## Update 2026-12-07 (supersedes the statements named here; the original text below is kept as history)
- **Status:** the design above was built in part (image built and pushed privately, sections 14-15; Pods have run). The "DESIGN ONLY / nothing is created" line at the top is historical.
- **Persistence:** R2 is postponed (section 13). The persistence option now being prepared is a **Network Volume in CA-MTL-1 mounted at `/workspace`** (10 GB), as an owner-approved *plan only*: **no volume has been created and no Pod deployed for it**. Prepared procedure: `docs/PHASE1B_SUPERVISED_RUNBOOK.md`. Models live in `/workspace/mytrend_models`.
- **Prices are estimates and must be re-read in the RunPod console before each deploy.** Console read on 2026-12-07: A40 Secure in CA-MTL-1 about **$0.59/hr GPU + $0.004/hr container disk (about $0.594/hr)** against the $0.60/hr ceiling; the **$0.35/hr Community** figure in sections 5, 11, 12 and 13.3 is outdated for this setup (Community cannot be combined with a network volume, and it was not offered on 2026-11-28). Network Volume in CA-MTL-1: only **High-performance** was available (reported by the owner), about **$0.14/GB/month = $1.40/month for 10 GB**, not the $0.07/GB Standard rate quoted in section 5. A40 availability in CA-MTL-1 was low and changing.
- **Behaviour (RunPod docs, second-hand until tested):** a Pod with a network volume can be stopped; the volume persists across stop and terminate; it must be chosen when the Pod is created and cannot be added later; it is tied to its datacenter. The tension noted in section 5 stands: if CA-MTL-1 has no free A40, nothing can be deployed.
- **Open and UNVERIFIED:** the mount path with a network volume (expected `/workspace`), the GHCR credential's validity, whether the SSH host key and the provider boot identity (observed field `startedAt`; there is no `lastStartedAt` in the real record) change when the SAME Pod restarts (not yet seen). The controller's safety defaults are unchanged (`require_provider_boot_id=true`, `provider_boot_id_verified=false`, `auto_start_enabled=false`).

## 0. Decisions recorded (owner, 2026-11-27)
1. **Registry: GHCR**, private, never public. If GHCR access or pricing is a problem, report it before switching to Docker Hub (see section 7 for what I found).
2. **R2: one private bucket `mytrend-infra`.** The GPU Pod gets a bucket-scoped, read-only token. No second bucket for now. Credentials never in source code or logs.
3. **Models:** all 13 model files and their `.hash` files live in R2, not in the image. A verified local backup stays on the Windows PC. Hashes come only from the Session 6 records (`notes/session6_logs/models_after.txt`); none are invented.
4. **Base image:** official NVIDIA CUDA/cuDNN 9 runtime on Ubuntu 24.04 with Python 3.12; exact tag and digest pinned in Phase 2 after the CUDA 13.2 driver question is checked. A CUDA 12 fallback is documented only, not implemented.
5. **Privacy:** extra1 inputs, selfies and evaluation outputs stay local and are never uploaded to R2 by this infrastructure. extra1 authorization restrictions are unchanged.
6. **The Windows PC is the master copy** of source code, scripts, configuration, manifests, reports and evaluation records. R2 holds a mirror of what a Pod needs, nothing more.
7. **Network Volume comparison:** included below, from public RunPod pages (not assumed).

## 1. Goal
When a stopped Pod is no longer available, deploy a replacement in minutes without reinstalling FaceFusion, rebuilding the Python environment, or re-fetching models by hand. Private use only. No change to CLAUDE.md rules, licences or authorization records.

## 2. Facts preserved (verified earlier)
FaceFusion 3.9.2, commit `decc6c9d8f8e014878624452c6e8fe208726b4ec`; Ubuntu 24.04; Python 3.12.3; ffmpeg 6.1.1; driver 595.112.07 with CUDA 13.2 and cuDNN 9 on all three Pods; `onnxruntime-gpu 1.31.0` via `python install.py cuda@13 --skip-conda`; pinned pip packages (gradio 5.50.0, gradio-rangeslider 0.0.8, numpy 2.5.4, onnx 1.23.2, opencv-python-headless 5.0.0.93, tqdm 4.70.1, scipy 1.18.1); 13 models, 1.68 GiB. Today's cold start: rebuild about 2.2 min plus model download about 25 s (Session 6, measured).

## 3. Architecture
- **Image (software only):** `nvidia/cuda:13.2.1-cudnn-runtime-ubuntu24.04` (tag exists on Docker Hub; its compressed amd64 size is about 1.72 GB per the public tag page), plus Python 3.12 (Ubuntu 24.04's default), ffmpeg, git, curl, flock, openssh-server, and rclone or aws-cli. FaceFusion at `/opt/facefusion` pinned to the commit (build fails if `git rev-parse HEAD` differs); venv at `/opt/ffenv` with the pinned packages; a `pip freeze` saved at build time for reproducibility. Expected size 4-7 GB (est.). No models, scripts, selfies, templates, outputs or keys inside.
- **Digest pinning (Phase 2):** a public page shows `sha256:53b6c818b38e88a6dcebb6da861fdd9ceb35e47735ba37b34ca09e68402b096b` for that tag, but it was read from a layer link, so it may be a layer digest, not the image digest. Confirm with `docker buildx imagetools inspect` before pinning. (verify)
- **SSH on a custom image:** RunPod documents that custom templates must expose TCP 22 and run sshd, with the key passed in `PUBLIC_KEY`; their sample installs openssh-server and appends `$PUBLIC_KEY` to `authorized_keys`. The boot script will do this. RunPod's docs name no recommended base other than their own images, so this is tested in Phase 3.
- **R2 (one private bucket `mytrend-infra`):** the Pod token is Object Read only, scoped to this bucket (R2 supports bucket-scoped Object Read tokens through the S3 API). Because the Pod can only read, **nothing is ever written to R2 from a Pod**: outputs and logs return to the PC with the existing hash-checked `scp` scripts.
- **Publishing to R2** happens from the PC only, with a separate bucket-scoped Read & Write token kept in a local, git-ignored `.env`. It is never given to a Pod. (Decision needed: please confirm this second token, since you asked for read-only for the Pod.)
- **Boot script** `/opt/mytrend/boot.sh`: (1) refuse to continue if R2 variables are missing, never print them; (2) fetch manifests; (3) for each of the 13 models and `.hash` files, skip if present and SHA-256 matches, otherwise download and verify, stop on any mismatch; (4) fetch scripts for the pinned tag and verify them; (5) create `/workspace/lab/...`, and symlinks `/workspace/facefusion` to `/opt/facefusion` and `/workspace/ffenv` to `/opt/ffenv` so the older scripts work (Session 6 and extra1 scripts also honour `FF`, `VENV`, `LAB`); (6) start sshd; (7) self-check (CUDA provider listed, `headless-run --help` works, GPU visible) and print `MYTREND_READY` with the Pod id and elapsed time. The Pod id stays readable from PID 1 for the existing identity checks.

## 4. R2 layout (one bucket)
```
mytrend-infra/models/facefusion-3.9.2/<name>.onnx, <name>.hash, MANIFEST.sha256
mytrend-infra/scripts/<tag>/...                       + MANIFEST.sha256   (mirror of the PC copy)
mytrend-infra/wheels/                                  optional pip wheelhouse
```
No selfies, templates, extra1 files, outputs or logs. **Models:** `MANIFEST.sha256` is built from the 13 SHA-256 values in the Session 6 record. The `.hash` file contents equal the CRC32 column of the same record, so they can be checked too.

**Local model backup (Phase 2 step, needs approval):** the PC has no copy of the models. To avoid renting a GPU for this, download the 13 files on the PC from the same public sources FaceFusion uses (GitHub releases, `huggingface.co/facefusion/models-<tag>`), verify every file against the Session 6 SHA-256 and CRC values, keep them in a git-ignored local folder, then publish to R2. About 1.7 GiB download.

## 5. Network Volume vs R2 (from public RunPod pages read 2026-11-27, not assumed; prices and the Community comparison here are OUTDATED, see the 2026-12-07 update at the top)
| | Network Volume | R2 (chosen) |
|---|---|---|
| Cloud type | **Secure Cloud only** ("only available for Pods in the Secure Cloud") | Works with Community Cloud and Secure Cloud |
| Location | Created in one data centre; attached at deploy time and cannot be attached later; GPU options depend on its location, so a Pod is effectively tied to that data centre | Independent of the Pod's location |
| Price | $0.07/GB-month under 1 TB, $0.05 above; high-performance $0.14 (no minimum found). Our 1.7 GiB of models plus software is about $0.12-0.50/month | $0.015/GB-month, 10 GB free, Class A $4.50 per million, Class B $0.36 per million, egress free |
| Restore time | Zero (data already at `/workspace`) | Download at every cold boot, about 1-2 min for 1.7 GiB (est., not measured) |
| Stop behaviour | Retained independently of the Pod | n/a |
| Main risk | **If that data centre has no free GPU, nothing can be deployed**, which is the "Pod no longer available" problem again | Needs a boot download; needs R2 credentials on the Pod |

Not obtainable without contacting RunPod: live GPU availability per data centre. The public data-centre list is at `docs.runpod.io/api-reference-v2/catalog/list-data-centers` (not read).

**Cost finding that matters more than the storage choice:** RunPod's public pricing page (updated 25 Nov 2026) lists the A40 at **$0.35/hr on Community Cloud and $0.59/hr on Secure Cloud**. Our Pods billed $0.59-0.60/hr, which matches the Secure price (I cannot confirm which cloud they used). A 25-minute session would cost about $0.15 on Community versus about $0.25 at the rate we paid. A network volume would lock us into the more expensive Secure Cloud.

## 6. Security and privacy
Private bucket and private image, no public URLs. The Pod token is read-only and bucket-scoped; the write token never leaves the PC. Keys come from RunPod secrets or environment variables, are never written to logs, files or git, and the boot log masks them; rotate if exposed. The image and R2 hold no face data. Model licences are unchanged (several non-commercial or GPL-labelled, see the ledger): they stay out of the image, and R2 stays private.

## 7. GHCR findings (public GitHub docs) and the problem to report
- Private container images are allowed on a free account. **Quota is 500 MB storage and 1 GB data transfer per month on GitHub Free.** The same page says container registry storage and bandwidth are "currently free", subject to change. A 4-7 GB image exceeds the formal quota on a single pull, so this works only because of that "currently free" note. Overage prices were not stated on the page I read.
- **I found no GitHub repository or account link locally:** the project repo has no commits and no remote. GHCR needs a GitHub account and a personal access token. I have not verified which token scopes RunPod needs (read:packages is my expectation). RunPod supports GHCR through its Container Registry Auth (name, registry URL, username, access token).
- Per your instruction I am not switching to Docker Hub. This needs your decision before Phase 2: confirm the GitHub account and accept the "currently free" risk.

## 8. CUDA 13.2 and the fallback
RunPod's public docs I read do not state a host driver requirement for CUDA 13.x or a Pod CUDA filter, so CUDA 13.2 compatibility with other hosts is **unverified**. All three Pods we used reported driver 595.112.07 and CUDA 13.2, which is evidence for those hosts only. Documented fallback (not implemented, not tested): a `cuda@12` build using `onnxruntime-gpu 1.24.4` on an NVIDIA CUDA 12.x cuDNN runtime Ubuntu 24.04 image (exact tag not checked).

## 9. Cold-start estimate (est., none measured)
Image pull on a new host 2-6 min (RunPod does not document image caching), plus models from R2 about 1-2 min: READY in about 3-8 min, against about 3 min today. The benefit is reliability, version pinning and integrity, plus access to the cheaper Community Cloud. It is not guaranteed to be faster; measure in Phase 3.

## 10. Phases
- **Phase 2 (build, separate approval):** download the 13 models to the PC and verify; write the Dockerfile, boot script and manifests; owner creates the bucket and both tokens (I never see secrets); build, push privately to GHCR, publish to R2. Needs several GB of downloads and a GitHub token.
- **Phase 3 (test, separate cost approval):** fresh Community Cloud Pod from the image. Acceptance: READY time recorded; self-check passes; model hashes match; a small Config B render on a Session 6 segment compared with the Session 6 baseline; Pod identity check still works; nothing rebuilt by hand.
- **Rollback:** `pod_setup.sh` stays as the fallback. Nothing existing is modified.

## 11. Open items for the owner
Confirm the GitHub account and the GHCR "currently free" risk; confirm the second (PC-only) R2 write token; decide whether to move to Community Cloud ($0.35/hr) since it works with R2 but not with network volumes; confirm the digest in Phase 2; the part of the original request that was cut off.

## 12. Phase 2 decisions (owner, 2026-11-27) and implementation checklist

**Decisions.** (1) GHCR, private package, never public; the "currently free" storage and bandwidth policy is accepted and **can change** (GitHub's page says so; overage prices were not stated). (2) One private R2 bucket `mytrend-infra`. (3) Two R2 tokens: a read/write token used only on the PC to upload and manage infrastructure files, and a read-only token for the Pod to download models and approved scripts. The PC token never goes into a Pod; no credential is ever printed or committed. (4) All 13 models and `.hash` files stay out of the image, with a verified PC backup and an R2 copy. (5) Community Cloud for non-sensitive technical evaluation; Secure Cloud for real customer selfies and private customer face data; no idle standby GPU. (6) Keep `nvidia/cuda:13.2.1-cudnn-runtime-ubuntu24.04`; verify its exact digest and CUDA compatibility before finalizing; no silent switch. (7) extra1 assets and outputs stay local, never in R2; all extra1 restrictions and `notes/extra1/authorization.json` unchanged. (8) Download only after separate approval. (9) No account is created and no Git remote changed.

**GitHub identity check (local, no secret printed).** The GitHub CLI is logged in on this PC as account `vinayaksahajanand-cell` (stored in the keyring), so the registry namespace would be `ghcr.io/vinayaksahajanand-cell/`. Token scopes are `gist`, `read:org`, `repo`, `workflow`: **no `write:packages` or `read:packages`**, so pushing or pulling a GHCR image would fail until the owner adds package scopes. Docker is installed but logged in to no registry. The project repo has no commits and no remote. No R2 or Cloudflare variables exist locally. It is not confirmed that this GitHub account is the one the owner wants to use.

**Model sources verified (HEAD requests only, nothing downloaded).** For all 13 models the GitHub release asset `https://github.com/facefusion/facefusion-assets/releases/download/models-<tag>/<name>.onnx` exists and its size equals the byte size recorded in Session 6. Tags: models-3.0.0 (2dfan4, fan_68_5, arcface_w600k_r50, bisenet_resnet_34, fairface, kim_vocal_2, gfpgan_1.4, yoloface_8n), models-3.1.0 (xseg_1), models-3.3.0 (hyperswap_1a_256, nsfw_1, nsfw_2, nsfw_3). Hugging Face mirror `huggingface.co/facefusion/models-<tag>/resolve/main/<name>` is the second source. Licence position is unchanged (ledger): hyperswap_1a_256 ResearchRAIL, arcface Non-Commercial, xseg_1 and yoloface GPL-3.0, kim_vocal_2 Non-Commercial, bisenet trained on CelebAMask-HQ, and others unverified. Keeping private copies on the PC and in a private bucket is for the owner's private technical use only, and does not remove those obligations.

**Read-only download and hash-verification plan (NOT approved yet).**
1. Create a new empty local folder `infra_models/facefusion-3.9.2/` (git-ignored; add the ignore rule only with approval).
2. From the GitHub release URLs, download the 13 `.onnx` and 13 `.hash` files (about 1.68 GiB) to that folder, one file at a time, never overwriting; GitHub first, Hugging Face only if GitHub fails for a file.
3. Verify each `.onnx` SHA-256 against `notes/session6_logs/models_after.txt` and each `.hash` content against the CRC32 column of the same record. Any mismatch: delete nothing, stop, report.
4. Write `MANIFEST.sha256` from the Session 6 values only (no invented hashes), plus a verification report.
5. Keep that folder as the PC backup; only then does any R2 upload become possible (separately approved).

**Implementation checklist (all separate approvals; none started).**
1. Owner decides the GitHub account and adds `write:packages` (and `read:packages` for the Pod credential) scopes, or creates a dedicated token.
2. Approve the model download plan above (about 1.68 GiB, free).
3. Owner creates the private bucket `mytrend-infra` and the two bucket-scoped R2 tokens; I never see the values; PC token goes in a local git-ignored `.env`.
4. Upload models and manifest to R2 from the PC; verify by hash.
5. Write Dockerfile, boot script, `MANIFEST` for scripts (files only).
6. Confirm the base image digest (`docker buildx imagetools inspect`) and pin it.
7. Build locally with Docker Desktop (several GB of base layers and build cache); save `pip freeze`.
8. Push privately to GHCR; confirm the package is private.
9. Phase 3 test on a Community Cloud Pod (cost-capped): READY time, self-check, hash check, one small Config B render compared with the Session 6 baseline, Pod identity check.
10. Update runbooks and the stale Pod-ID references; update STATUS and the ledger.

**Estimated cost (est.).** Model download, hashing, R2 storage (about 1.7 GiB, inside the 10 GB free tier), GHCR (currently free), local build: about $0. Local disk: about 1.7 GiB for models plus about 10-15 GB for the image and build cache. Phase 3 GPU test on Community Cloud at the listed A40 price of $0.35/hr: about 20-25 minutes, about $0.12-0.15, to be capped and approved separately. No idle GPU.

**Remaining blockers.** GitHub package scopes missing and the account not confirmed; R2 bucket and tokens do not exist; download not approved; base-image digest and CUDA 13.2 host compatibility unverified; GHCR policy can change; the cut-off part of the original request.

## 13. Revision: Cloudflare R2 postponed (owner, 2026-11-27). This section supersedes every R2 item in sections 0-12.

Reason: the owner does not want to add payment details to Cloudflare now. **R2 is a future optional migration, not a dependency.** No R2 bucket, token or account is needed; none was created.

### 13.1 Revised architecture (temporary Phase 2)
- **Master copy: the Windows PC.** The 13 verified models and `.hash` files (`infra_models/facefusion-3.9.2/`, 1.68 GiB, verified against the Session 6 SHA-256 and CRC records), `MANIFEST.sha256`, all scripts, configuration, manifests, reports and evaluation records.
- **Image: private GHCR, software only.** `nvidia/cuda:13.2.1-cudnn-runtime-ubuntu24.04` plus Python 3.12, ffmpeg, git, curl, flock, openssh-server, FaceFusion 3.9.2 at the pinned commit in `/opt/facefusion`, and the pinned venv in `/opt/ffenv`. **No models inside the image.** Subject to GitHub's "currently free" policy, which can change. Digest and CUDA 13.2 host compatibility still to be verified.
- **Scripts:** delivered from the PC by the existing hash-checked upload scripts at every session (as today). Nothing is pulled from a cloud store.
- **Models on a replacement Pod, two methods:**
  - **Method A (recommended default): the Pod fetches the models from the same public GitHub release URLs FaceFusion itself uses, then verifies them against `MANIFEST.sha256` copied from the PC by `scp` (about 2 KB).** Measured in Session 6: the whole 1.7 GiB arrived in about 25 s, with no PC involvement.
  - **Method B (fallback, and cross-check): PC to Pod over SSH/SCP**, described below. **It requires the PC to be online, awake and connected for the whole transfer**, and it is much slower.
- **Boot script in the image:** starts sshd (key from `PUBLIC_KEY`), creates `/workspace/lab/...` and the compatibility symlinks, runs the self-check (CUDA provider, `headless-run --help`, GPU visible), and prints `MYTREND_READY` with the Pod id. With no R2 it needs no cloud credentials.

### 13.2 Method B: secure PC-to-Pod transfer design
1. Pod identity is verified first (only `RUNPOD_POD_ID` read; must equal the id the owner approved); nothing is sent otherwise.
2. SSH public-key authentication only (the existing ed25519 key); no passwords, no tokens, nothing secret in the transfer; host key accepted once with `StrictHostKeyChecking=accept-new`.
3. Send `MANIFEST.sha256` first, then each model and its `.hash` to a staging folder on the Pod, **one file at a time with a retry per file** (`scp` cannot resume a half-sent file; per-file retry bounds the loss; `rsync --partial` through WSL is an option). No compression (ONNX barely compresses). Optionally 2-3 files in parallel if a single stream is slow (to be measured).
4. On the Pod: `sha256sum -c MANIFEST.sha256` and compare each `.hash` file with the CRC value in the record. Only files that pass are moved into `/opt/facefusion/.assets/models/`. A failing file is renamed to `*.BAD`, never deleted, and the transfer stops with a report.
5. A final local report records file names, sizes, hashes and timings. Nothing is uploaded anywhere else.
Privacy: the model files carry no personal data. extra1 assets, selfies and outputs stay local and are never part of this transfer.

### 13.3 Estimated transfer time and network cost (est.)
- **Measured evidence:** the Session 6 download from the Pod to the PC moved 119 MB in about 99 s including overhead, roughly 1.2 MB/s. The PC-to-Pod upload speed has **not** been measured (home uploads are often slower).
- **Method B for 1.68 GiB (about 1,806 MB):** at 1.2 MB/s about 25 min; at 5 MB/s about 6 min; at 20 MB/s about 1.5 min. Realistic planning figure 6-25 min (est.).
- **Method A:** about 0.5 min (measured in Session 6), plus a manifest check of a few seconds.
- **Cost of the transfer:** the Pod is billed while files arrive. On Community Cloud ($0.35/hr listed) 6-25 min is about $0.04-0.15; at the $0.59-0.60/hr we paid, about $0.06-0.25. Method A adds about $0.00-0.01. I did not verify whether RunPod charges per GB of transfer; the real cost is Pod time. Your internet provider may count the upload against a data cap (unknown).
- **Consequence:** Method B can cost more than an entire evaluation session, and it needs the PC online throughout. It should be used only if GitHub is unreachable from the Pod, or once as a cross-check.

### 13.4 Remaining blockers and open items
- GitHub token lacks package scopes (`write:packages`, `read:packages`); the account is not confirmed as the one to use; GHCR pull on RunPod needs a registry credential with read access, which stays outside the repo.
- Base-image digest and CUDA 13.2 compatibility on other hosts unverified.
- Method B speed unmeasured.
- Docker build, GHCR publish and the Phase 3 test Pod each still need separate approval and, for GPU, a cost cap. Community Cloud for non-sensitive technical evaluation; Secure Cloud for real customer face data.
- R2 migration later (if ever): re-open sections 3-4 and 9 after the owner decides on a payment method; the manifest and boot script are designed so an R2 source can be added without changing the rest.

## 14. Phase 2 build record (2026-11-27): image built LOCALLY, NOT published

Method A is the default (owner). Built with Docker Desktop on the PC from `infra/docker/` (Dockerfile, `boot.sh`, `fetch_models.sh`, `selfcheck.sh`, saved `pip-freeze.txt` with 60 packages). Local tag `mytrend/facefusion-runtime:3.9.2-cuda13.2.1`, image id `sha256:5594bebdaede`, 7.26 GB on disk uncompressed (compressed GHCR size not measured; est. 3-4 GB). **Nothing was pushed, no GHCR package exists, no R2, no RunPod contact, no GPU.**

- **Base:** `nvidia/cuda:13.2.1-cudnn-runtime-ubuntu24.04` pinned to the amd64 manifest digest `sha256:53b6c818b38e88a6dcebb6da861fdd9ceb35e47735ba37b34ca09e68402b096b` (verified with `docker buildx imagetools inspect`; multi-arch index `sha256:1c0c68dbf3258d32b446a02cb4be05c8478b65d320d7856ad33c4bbdf898ca86`). CUDA 13.2 compatibility with other RunPod hosts remains UNVERIFIED; the CUDA 12 fallback stays documented only.
- **Contents verified:** Python 3.12.3; FaceFusion commit `decc6c9d8f8e014878624452c6e8fe208726b4ec` (the build fails otherwise); onnxruntime-gpu 1.31.0 with the CUDA provider listed; ffmpeg 6.1.1; pinned packages as in `pip-freeze.txt`; **0 models, 0 scripts, 0 selfies inside**; `headless-run --help` works.
- **Tests (local, no GPU):** Method A `fetch_models.sh` downloaded 2 small models from GitHub and verified them against the PC manifests (SHA-256 and CRC); a second run skipped them as already verified; a wrong SHA-256 was refused with exit 5 and the files kept as `.BAD`; an unknown model name was refused. Boot: `MYTREND_READY`, SSH key login works, password and keyboard-interactive login refused, `sshd` restarts if killed.
- **Defects found and fixed during testing:** (1) with `sshd` as PID 1 it rewrote its process memory and wiped `/proc/1/environ`, so the Pod-ID check returned nothing; `boot.sh` now stays PID 1 and runs `sshd` in the background (a test with `RUNPOD_POD_ID` returned the right id). (2) SSH offered password login; now key-only.
- **Not tested:** a real GPU run, a real RunPod host (sshd and `PUBLIC_KEY` handling there), the full 13-model fetch in the image (only 2 small models were fetched), image pull time, compressed size.
- **Still blocked:** GHCR push needs a token with `write:packages` (the current one has none) and a separate approval; the Phase 3 test Pod needs a cost cap and approval; Method B (PC-to-Pod transfer) stays a fallback. R2 remains postponed.

## 15. GHCR publish record (2026-11-27)

The owner approved adding the package scope and pushing. The GitHub CLI token on the PC now has `write:packages` (device-login flow approved in the browser; scopes: gist, read:org, repo, workflow, write:packages). Docker on the PC is logged in to `ghcr.io` as `vinayaksahajanand-cell` (stored by Docker's credential store; the token was piped, never printed).

- **Image:** `ghcr.io/vinayaksahajanand-cell/mytrend-facefusion-runtime:3.9.2-cuda13.2.1`, pushed in about 2 minutes. Pushed digest `sha256:5594bebdaede27c9a92ed530611794eef469c62d859060a72cb674d24b8ca900`, identical to the local image id. Untagged extra versions in the package are the build attestation manifests.
- **Visibility: PRIVATE**, confirmed through the GitHub API; anonymous pulls and token requests return HTTP 401.
- **Policy:** GitHub's "currently free" container storage and bandwidth can change.
- **Not done:** no RunPod contact, no GPU run, no R2. A Pod still needs a **read-only registry credential** (a token with `read:packages`, created by the owner, entered in RunPod's container-registry settings and never stored in the repo). The PC's write token must not be given to RunPod. Pull behaviour on a real RunPod host, pull time and the compressed size remain untested; the Phase 3 test Pod needs its own cost cap and approval.
