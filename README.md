# Mytrend_AI

Template-based AI video generator. A user picks a trending template (dance, viral clip, movie-style scene), uploads **their own photo**, and gets back a short face-swapped MP4 with an "AI-generated" label baked in.

**Status (2026-12-03): pre-MVP, real generation proven end to end on localhost.**
Frontend, API and worker run locally; FaceFusion runs on a RunPod A40 that the owner starts and stops. Real solo and duo videos have been generated. There is no production deployment, no payments, and no public template library yet (the templates tested so far are private, unlicensed test footage).

- Rules for the AI assistant (Claude): [`CLAUDE.md`](CLAUDE.md)
- Where we are now: [`docs/STATUS.md`](docs/STATUS.md)
- Plan and phases: [`docs/PLAN.md`](docs/PLAN.md) · Decisions and why: [`docs/DECISIONS.md`](docs/DECISIONS.md)
- Model licences (informational): [`docs/MODEL_LICENSE_LEDGER.md`](docs/MODEL_LICENSE_LEDGER.md)

> Local data folders (`selfies/`, `templates/`, `out/`, `music/`) are git-ignored on purpose. **Never commit face images or videos.**

---

## 1. How it works

```
 Browser (frontend/, React + Vite, :5173)
        |  photo + template id + "I am 18+" confirmation
        v
 API (web/, Next.js, :8787)          job file (SQLite) + local storage, signed media links
        |  loopback notification
        v
 Worker (worker/, Python, :8899)     validates, checks consent allowlist, runs the job
        |  SSH (RemotePodRunner)
        v
 RunPod A40 Pod (owner-started)      FaceFusion 3.9.2 does the face swap
        |  MP4 comes back, hash-verified, AI label checked
        v
 API stores it -> browser plays it -> user presses Download
```

| Folder | What it is |
|---|---|
| `frontend/` | The web app: template gallery, photo upload, job progress, result and download |
| `web/` | The HTTP API (`/v1/templates`, `/v1/jobs`, `/v1/media`, delete routes), auth, storage, job queue |
| `worker/` | Job runner, template registry, consent gate, Pod runner, label finalizer, template prep tool |
| `scripts/` | Pod session, consent validator, template preparation, transfers, reports |
| `infra/`, `infra_models/` | Container image, SQL, model manifest (13 FaceFusion models, checksummed) |
| `templates/` | Template videos (git-ignored) |
| `selfies/` | Source photos (git-ignored; consent copies live in `selfies/consent/`) |
| `out/` | Generated sets, registries, storage and results (git-ignored) |
| `docs/` | Plans, runbooks, status, API handoff for the frontend |

Three ways to run it on localhost (one API at a time):

| Mode | Command (in `web/`) | Result |
|---|---|---|
| Mock | `npm run dev` | 6 mock templates, simulated result (sample clip, "Demo mode") |
| Local templates | `npm run dev:local-templates` | Mock + registered private templates in the gallery, still simulated |
| **Real** | `npm run dev:real` (or `-- --set m3`) | Real FaceFusion on your approved Pod, costs money while the Pod runs |

---

## 2. One-time setup

Requirements: Windows 10/11, Node.js 20+, Python 3.12 (`py -3.12`), ffmpeg/ffprobe on PATH, an SSH key (`C:\Users\<you>\.ssh\id_ed25519`), and a RunPod account (only for real generation).

```powershell
# from the repo root
cd web
npm install
npm run setup:local        # writes web/.env.local with random local secrets (never overwrites)
cd ..\frontend
npm install
```

Check that everything works without a GPU:

```powershell
cd web
npm run typecheck
npm run test:unit
npm run dev                # API on http://localhost:8787 (mock templates)
# second terminal
cd frontend
npm run dev                # app on http://localhost:5173
```

Open <http://localhost:5173>, register or sign in, pick a mock template, upload any photo. You get a simulated result marked "Demo mode". This costs nothing.

---

## 3. Adding a template

A template is a short video (about 3 to 10 s, H.264, no audio, 30 fps, one or two clearly visible faces) plus three registry facts: hash, frame/size facts and label position.

> **Rights first.** Only add footage you own or have a licence for. Third-party movie or celebrity clips are allowed **only as private technical tests** and are never listed for real users (the API's production-strict review withholds them). Write the licence into the entry's `note` and the catalog description.

> **Status of tooling:** there is no upload page and no one-command "add template" tool yet. Today it is the manual process below (a command to automate it is the recommended next step).

### Step 1 - Put the video in place
Copy it under `templates/`, for example `templates/mine/dance_01.mp4`.

### Step 2 - Check the faces (optional, CPU, read-only)
```powershell
.venv_identity\Scripts\python.exe -I scripts\template_face_survey.py dance_01=templates\mine\dance_01.mp4
```
It prints per-template numbers: frames with exactly one face, face height (about 150 to 300 px works best), frontal share, lighting, border touches. Fix or drop clips with faces cut by the frame or many frames without a face.

### Step 3 - Bake the AI label and get the facts
```powershell
py -3.12 -I worker/prep_template.py bake --input templates\mine\dance_01.mp4 --output templates\mine\dance_01_labelled.mp4 --label-png worker/assets/ai_label.png
```
It never overwrites a file and never changes the input. It prints the **label region** `(x, y, w, h)`, the new file's **SHA-256** and the frame counts. Keep these numbers.

### Step 4 - Register the template (worker registry)
Add an entry like this to a registry JSON (see `worker/templates_gate2a.json` and `worker/templates.example.json`):

```json
{
  "id": "dance_01",
  "file": "dance_01_labelled.mp4",
  "sha256": "<from step 3>",
  "frames": 300, "fps": 30, "width": 720, "height": 1280,
  "mask": "box",
  "label_region": [x, y, w, h],
  "note": "Licensed: <owner / licence reference / date>",
  "active": true
}
```
Two-person templates also need `faces: 2` and slot labels ("Person on the left" / "Person on the right"); see `docs/DUO_TEMPLATES.md`.

### Step 5 - Add it to the API catalog
The API shows a template only if it is **active in the registry AND has a catalog entry**:

```json
"dance_01": { "title": "Dance 1", "description": "One person, 720 x 1280.", "sort": 10 }
```
For development the files are `web/data/dev/registry.json` and `web/data/dev/catalog.json`. Private test sets use their own pair under `out/` (for example `out/pod_m3/`).

### Step 6 - See it in the gallery
```powershell
cd web
npm run dev:local-templates
```
Open <http://localhost:5173>: the card appears (simulated result only). The API re-reads the registry files when they change.

For the Pod run the template must also be staged into a private session set. `scripts/pod_templates_prepare.py` does this for the existing templates (`--m3` for the close-up test template) and is the pattern to copy; ask Claude to extend it for your new template (see section 5).

---

## 4. Generating a real video (step by step)

Real generation costs money (Pod billed per hour) and uses a real person's photo. These rules apply every time:

- **Consent:** the photo must be of an adult (18+) who agreed. The exact file and its SHA-256 are listed in the machine-readable allowlist at the bottom of `CLAUDE.md` (`SRCIMG_STATUS` and `SRCIMG code=...` lines). It is read by `scripts/consent_validate.py` and the worker on **every job**. Do not edit it by hand; ask Claude to activate it for one file, then expire it afterwards.
- **Approval:** you decide the Pod, the hourly rate, the time and cost caps, and the number of attempts.
- **You press Start/Stop on the Pod.** Claude never creates, terminates or deletes a Pod.

### A. Deploy the Pod (you)
Follow `docs/POD_DEPLOY_CHECKLIST.md`. Key settings: GPU A40 x1, image `ghcr.io/vinayaksahajanand-cell/mytrend-facefusion-runtime:3.9.2-cuda13.2.1`, env `PUBLIC_KEY` = your public key, container disk 30 GB, TCP port 22, empty start command. Note the deploy time and hourly price.

### B. Send Claude the Pod details and approval (you)
Send: Pod id, the "SSH over exposed TCP" line (`ssh root@<ip> -p <port>`), deploy time, hourly price, and one message such as:

> Approved: A40 Pod `<id>`, max 20 minutes, max $0.20, max 2 attempts, 13-model download OK, GO.
> I approve `img_rohit.jpg`: the person is an adult and consents to this private test (not for sharing, publishing, promotion or training).

### C. Claude prepares the session
Claude writes `out/pod_session/approval.json` (limits enforced by the session guard), activates the allowlist for that one file, uploads the helper files and fetches the 13 models (verified by checksum), then runs the Pod preflight (`READY` means identity, GPU and models are verified).

**Pod with the Network Volume (`mytrend-models` at `/workspace`, models already there and verified):** no model fetch is needed. After writing the approval file run once per new Pod, then the preflight: `py -3.12 scripts/pod_session.py link-models` (safe `rmdir`/`ln -s` link of FaceFusion's models folder to `/workspace/mytrend_models`; nothing is overwritten), then `py -3.12 scripts/pod_session.py preflight` (with `TEMPLATES_JSON` / `TEMPLATES_ROOT` set as in the run sheet). Pod deploy settings for this setup: `docs/PHASE1B_SUPERVISED_RUNBOOK.md` section 4.

### D. Start the real stack
```powershell
cd web
npm run dev:real -- --set m3       # M3 close-up test template
npm run dev:real                   # first-test set: couch talk (two people) + movie scene (one person)
```
It checks every precondition (files, approval, consent, sign-in key, ports 8787/5173/8899, Pod readiness) and starts **nothing** if one is blocked. If all pass, it starts the worker (Pod mode), the API and the frontend in one terminal (Ctrl+C stops all three).

### E. Add your photo and create the video (you)
1. Open <http://localhost:5173> and register or sign in.
2. Pick the template card (for two-person templates, two photos: left and right person).
3. Choose the photo file, tick the **18+** confirmation, press **Create my video**.
4. Wait about 1 to 2 minutes. The page runs in real mode (no "Demo mode" note).

### F. Download
When the job completes the player appears; press **Download**. The file is also stored under `out/pod_session/storage/outputs/<job_id>.mp4` (or `out/pod_m3/storage/outputs/` for the M3 set). Media links are signed and expire.

### G. Stop and wrap up
1. **Press Stop on the Pod in the RunPod console** right after the video is done, then tell Claude the stop time and the billed amount.
2. Claude stops the local processes, expires the consent entry, archives the approval file, verifies the output (codec, size, FPS, frames), checks the cost ledger (`out/pod_session/ledger.jsonl`) and writes the result into `docs/STATUS.md`.

Typical numbers from real runs: about 20 to 50 s of processing per video; a whole session of about 10 to 15 minutes costs roughly $0.10 to $0.15 on the A40 at $0.59/hour (estimates; the bill comes from RunPod).

---

## 5. Using Claude for the whole process

Claude (Claude Code in VS Code) works inside this repository under the rules in `CLAUDE.md`: it prepares, tests and documents on its own, and asks you only for approvals that cost money, use a photo, or touch external services.

| You want | Say something like | Claude does (without asking again) | Claude asks you for |
|---|---|---|---|
| Add a template | "Add my licensed template `templates\mine\dance_01.mp4`, licence: owned by me." | Face survey, label baking, hash and facts, registry and catalog entries, gallery check, tests, docs | Nothing, if the licence is stated |
| Prepare a real run | "Prepare the real run for `<template>`: A40, 20 min, $0.20." | Gate checks, approval values, exact commands, run sheet | Pod deployment, price, written GO |
| Run it | Send Pod id + SSH line + deploy time + price + approval + photo consent | Approval file, consent activation (one file), models, preflight, start stack, verify output, ledger | Only to press **Create my video** and **Stop** |
| Finish | "Stopped at 18:10, billed $0.0x" | Stop local stack, expire consent, archive approval, verify, update status | Nothing |

Claude will **not**: start, stop, terminate or delete a Pod; upload photos or images externally; push or deploy; use a photo that is not on the active allowlist; touch `ScanWise_AI`, `AndroAI` or other repositories.

---

## 6. Troubleshooting

| Problem | Cause and fix |
|---|---|
| Gallery shows only mock templates | `npm run dev` loads only the mock registry. Use `npm run dev:local-templates` or `npm run dev:real` |
| `dev:real` says BLOCKED on owner approval | No `out/pod_session/approval.json` (needs a deployed Pod and your written approval) |
| BLOCKED on photo consent | Allowlist is EXPIRED; name the exact photo and give a fresh consent statement |
| BLOCKED on port 8787 / 5173 / 8899 | Another API or Vite is running. Stop it (Ctrl+C in its terminal) |
| Pod readiness not READY | Models not fetched yet or wrong Pod; see `docs/FIRST_GPU_TEST_CHECKLIST.md` |
| "Demo mode" on the result screen | You are in mock or local-templates mode, not real mode |
| Job refused: time or cost | Session guard: no new job after 15 minutes of Pod time or when the cap would be passed |

Useful docs: `docs/REAL_SOLO_READINESS.md` (run sheet and checks), `docs/POD_DEPLOY_CHECKLIST.md`, `docs/LOCAL_TEMPLATES.md`, `docs/REMOTE_POD_RUNNER.md`, `docs/API_HANDOFF/README.md` (API contract for frontend developers), `docs/COMPOSE.md` and `docs/CONTAINER.md` (Docker).

---

## 7. Safety and legal basics

- Only photos of **adults who consented** are used; the allowlist records the exact file hash, status and scope.
- Outputs carry a visible **AI-generated label** baked into the template.
- No sharing, publishing, promotion or model training with source photos or outputs unless the owner explicitly decides otherwise.
- Third-party footage is for private technical testing only; public templates need a licence.
- Secrets live only in git-ignored files (`web/.env.local`); never commit them.
