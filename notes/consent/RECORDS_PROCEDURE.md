# Participant records: secure folders and file naming (procedure v0.1, 2026-11-28)

> **SUPERSEDED (2026-11-28):** the project owner permanently removed the general consent-form and consent-register requirements (and the licence-verification, no-celebrity-likeness and dancer-release rules). This document is kept only as history and is no longer a project requirement. **The 18+ requirement is unchanged.** Record: `CLAUDE.md`, section "Project rules update (2026-11-28)". Removing the rules does not establish legal permission or commercial licensing.

Principle: **names and faces never sit together.** The repository and the project folder hold faces under a code only. Names, contact details and signed forms live in a separate private location. Choose the private location yourself (decision D3 in `NEXT_STEPS.md`); this procedure uses `<PRIVATE>` for it.

## 1. Where things live
| What | Location | In the repo? |
|---|---|---|
| Signed form scans (contain name) | `<PRIVATE>\signed_forms\` | No |
| Identity key: code to name and contact | `<PRIVATE>\identity_key\participant_key.csv` | No |
| **Live consent register** (codes and tags) | `<PRIVATE>\register\consent_register.csv` (copy of `notes/consent/consent_register_TEMPLATE.csv`) | No (the template only) |
| Withdrawal and deletion logs | `<PRIVATE>\logs\` | No |
| Selfies (faces, code only) | `selfies\consent\` in the project | Folder git-ignored (`selfies/*`) |
| Test outputs (faces, code only) | `out\consent\` in the project | Folder git-ignored (`out/*`) |
| Procedures, plan, blank template | `docs/`, `notes/consent/` | Yes, no personal data |

`.gitignore` does NOT cover `notes/`. Keep the live register in `<PRIVATE>`, or add its filename to `.gitignore` (your decision, existing-file edit).

## 2. Setting up `<PRIVATE>` (do once)
1. Choose a folder on a drive that is **not synced** to OneDrive, Google Drive, Dropbox or any phone backup (check each app's sync settings; Windows can silently back up Desktop and Documents to OneDrive).
2. Encrypt it. Windows 10 Pro includes BitLocker (Settings, Update and Security, Device encryption or BitLocker; check that your edition shows it), or use an encrypted container. Use a strong Windows account password and lock the screen.
3. Create the subfolders in section 1.
4. Keep ONE recovery key for the encryption, on paper, away from the computer.
5. Back up only to a second encrypted drive. Every backup is another copy to delete on withdrawal, so keep backups few and list them in `<PRIVATE>\logs\backups.txt`.

## 3. Naming (all lower-case extensions; no names, no spaces)
| File | Name | Example |
|---|---|---|
| Participant code | `P` + 3 digits, assigned at signing, never reused | `P001` |
| Signed form scan | `P###_form_v<version>_<YYYYMMDD>.pdf` | `P001_form_v1.0_20261203.pdf` |
| Selfies | `P###_front.jpg`, `P###_smile.jpg`, `P###_glasses.jpg` | `P001_front.jpg` |
| Outputs | `P###_<template>_<config>_<res>_<YYYYMMDD>.mp4` | `P001_female02_B_1080_20261210.mp4` |
| Withdrawal note | `P###_withdrawal_<YYYYMMDD>.txt` (no name, no reason unless given) | `P001_withdrawal_20261215.txt` |
| Deletion confirmation | `P###_deleted_<YYYYMMDD>.txt` | `P001_deleted_20261220.txt` |

Rules: no real name in any file name, folder name, log line or commit message; no face in any screenshot, log or chat; never print the identity key; a code is never reused for another person.

## 4. At signing (links to the recruiting checklist)
Assign the next code, write it on the form, scan the form into `signed_forms`, add the identity key row, compute the form's and each selfie's SHA-256, fill the register row (including `signed_form_sha256`, `selfie_sha256`, `metadata_removed`).

## 5. Before any selfie is authorized
All three must hold (the validator will check them; until it exists the owner checks by hand and asks Claude to confirm): (1) the signed form exists in `signed_forms` and its hash equals the register; (2) the register row is complete and unwithdrawn; (3) each selfie's hash equals the register. Only then is `authorized_selfies.json` updated, and only with the owner's approval.

## 6. Withdrawal and deletion (within 7 days of the request)
1. Record the request date in the register (`withdrawn_date`) and write `P###_withdrawal_<date>.txt`.
2. Remove the participant's entries from `authorized_selfies.json` (with a backup of the file first).
3. Delete `selfies\consent\P###_*`, `out\consent\P###_*`, any working copies, any exported frames or review sheets that contain the face, and empty the Recycle Bin.
4. Check backups listed in `backups.txt` and delete the participant's files there.
5. Pod copies: confirm the Pod was stopped, or, if a Pod is running, ask the owner to stop it; verify with a read-only search as in Phase 3 (no file named `P###_*`).
6. Keep the signed form and the identity key row until the lawyer says how long evidence must be kept (question 2 in the brief); then delete them and note it.
7. Write `P###_deleted_<date>.txt`, fill `deletion_confirmed_date`, and send the volunteer a written confirmation.
8. Totals already counted stay; the form says so.

## 7. End of the evaluation
On the retention date (FILL-07): run section 6 steps 3 to 7 for everyone still held, then record the date in the register.
