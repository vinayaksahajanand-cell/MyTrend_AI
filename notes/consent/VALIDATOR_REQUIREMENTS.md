# Next-stage technical requirements: participant-record and selfie validator (spec v0.1, 2026-11-28)

> **SUPERSEDED (2026-11-28):** the project owner permanently removed the general consent-form and consent-register requirements (and the licence-verification, no-celebrity-likeness and dancer-release rules). This document is kept only as history and is no longer a project requirement. **The 18+ requirement is unchanged.** Record: `CLAUDE.md`, section "Project rules update (2026-11-28)". Removing the rules does not establish legal permission or commercial licensing.

**Status 2026-11-28 (plan corrected): the read-only core is BUILT as `scripts/consent_validate.py`** (commands `validate`, `hash`, `selftest`; checks V01 to V13 and V15, with V14 covered by the file-name rule in V07 and by V15; 34 dummy-data tests pass). **Update (same day): `preflight` is now built** (`consent_validate.py preflight`, strict participant mode plus a narrow `extra1` exception mode) and **called by the four Pod upload scripts** through `scripts/preflight_gate.ps1` (63 dummy-data tests pass). It needs `MYTREND_REGISTER` and `MYTREND_PRIVATE_ROOT` set (fail closed if not). Manual uploads (a hand-typed `scp`, `runpodctl send`, a web upload) cannot be gated by code. **Still not built:** `authorize --write`, `revoke`, `strip-check`, and the coverage table; the validator never writes anything. The real `notes/ct_eval/authorized_selfies.json` is unchanged. The text below is the original spec.

## 1. Why
Checked 2026-11-28: no script reads `authorized_selfies.json`, and its `how_to_authorize` text allows an entry with the basis "user's own photo" and no signed form or register row. So "signed consent first" is today a written procedure, not a control. This tool makes it a control and re-checks it before every GPU job.

## 2. Scope and constraints
- One Python 3.12 file run with `py -3.12`, standard library only (hashlib, csv, json, argparse, struct), CPU only, **no network, no GPU, no image decoding libraries**. Not part of the app.
- Reads: the live register (path from `--register` or env `MYTREND_REGISTER`), `selfies/consent/`, an approved-versions file `notes/consent/approved_form_versions.txt` (one version per line, owner-maintained), the private records folder (env `MYTREND_PRIVATE_ROOT`) for the signed-form scans, and `authorized_selfies.json`.
- Writes nothing by default. Writes `authorized_selfies.json` only through `authorize --write` (section 4), after a backup.
- **Privacy:** never prints a name, contact or image content; prints codes and file names only; reads the identity key never; no face image in any log; reports saved without personal data.

## 3. Checks (each has an ID and a clear message; any failure = participant NOT valid)
| ID | Check |
|---|---|
| V01 | Register has all 23 template columns; one row per participant code; codes match `P` + 3 digits and are unique |
| V02 | `form_version` is in `approved_form_versions.txt` (a DRAFT version can never be approved) |
| V03 | `consent_date` is a real date, not in the future, and on or before `capture_date` |
| V04 | `over_18_confirmed` is exactly `yes` |
| V05 | The signed-form scan exists in `<PRIVATE>\signed_forms\` as `P###_form_v<version>_<date>.pdf` and its SHA-256 equals `signed_form_sha256` |
| V06 | `capture_method` is `in_person` or `live_call` (never `received_by_chat`, `email`, `social`) |
| V07 | Every file in `selfie_files` exists under `selfies/consent/`, is named `P###_*.jpg` or `.png` with the row's own code, and its SHA-256 equals the matching entry in `selfie_sha256` |
| V08 | No selfie file is unregistered: every `selfies/consent/P###_*` file belongs to a registered row |
| V09 | `metadata_removed` is `yes` and the file has no EXIF or GPS segment (JPEG APP1 scan with `struct`; PNG `eXIf` chunk) |
| V10 | File is a JPEG or PNG by magic bytes, dimensions at least 512 px on the shorter side (read from the header), size under a sane limit |
| V11 | The same hash does not appear under two participants (duplicate or shared photo) |
| V12 | `withdrawn_date` is empty (a withdrawn participant is invalid and must also be absent from `authorized_selfies.json`) |
| V13 | The tags (`gender`, `age_band`, `skin_tone_1to10`, `glasses`, `facial_hair`, `head_covering`) are from the allowed lists or blank |
| V14 | No path in the register or JSON points at `selfies/selfie*.jpg`, `selfies/img_*` or any stock or extra1 file |
| V15 | Every `authorized` entry in the JSON maps to a valid participant (reverse check), and its `basis` text names a participant code and a form version |

## 4. Commands
- `validate` (read-only): prints a table per participant (code, pass or fail, failing check IDs) and a count summary; exit 0 only if all registered participants pass; also lists coverage by tag group against the 50-person plan.
- `authorize P###` (dry-run by default): runs all checks for that participant; if they pass, prints the exact JSON entries it would add (role, basis, date). `--write` adds them only when the owner has approved, after: backup of the JSON to a new timestamped file, atomic write (temp file then rename), and a re-run of V15. It refuses on any failure and never overwrites an existing entry.
- `preflight`: to be called by every GPU run script **before any upload**. Re-validates every file about to be used and exits non-zero if any participant is withdrawn, unverified, hash-mismatched or missing. A withdrawn participant's file can therefore never reach a Pod.
- `revoke P###`: prints the steps and lists the JSON entries to remove; `--write` removes them (with backup). It never deletes image files; deletion follows `RECORDS_PROCEDURE.md` section 6.
- `hash <file>`: prints SHA-256 (and strips nothing); `strip-check <file>`: reports whether metadata is present. Metadata removal itself is done by a separate, reviewed step (re-encode or a segment-removal tool) because it changes the hash; the order is strip, then hash, then register.
- `selftest`: runs the fake-data tests below and exits non-zero on any failure.

## 5. Proposed wording change to `authorized_selfies.json` (NOT applied; needs owner approval)
Replace the `how_to_authorize` sentence so it no longer allows "user's own photo" without proof: "An entry may be added only by `consent_validate.py authorize P### --write` after the signed form, register row and file hashes validate (V01 to V15). Manual entries are invalid; the run scripts call `preflight` and refuse any file that is not listed or fails." If you want your own photo used, it goes through the same form (you are a participant too).

## 6. Test plan (all on synthetic data; no real face, no real person)
- Build a fake register, a fake private folder and fake JPEG and PNG files (solid colours or noise, with and without a hand-made EXIF segment); never use a real face.
- One test per check V01 to V15 failing alone; one fully valid participant passes; a withdrawn participant fails V12; a tampered selfie fails V07; a doubled hash fails V11; a stock file path fails V14; a JSON entry with no register row fails V15.
- `authorize` dry-run changes nothing (byte-identical JSON); `--write` on a copy adds exactly the entries and writes the backup; a failing participant refuses; `preflight` exits non-zero on a withdrawn participant.
- Privacy test: the output of every command is searched for a planted fake name and fake contact and must not contain them.
- Line endings and Windows paths handled (`py -3.12`, `pathlib`).
- Fail closed: a missing register, missing private folder or unreadable file means INVALID, never "assume ok".

## 7. Acceptance criteria
1. All selftest cases pass on the PC with `py -3.12`.
2. With the current empty register, `validate` reports zero participants and `preflight` refuses every file (nothing is authorized).
3. A dry run of `authorize` leaves `authorized_selfies.json` byte-identical (hash compared).
4. No personal data in any output (the privacy test).
5. The spec's 15 checks are implemented one to one, and each failure message names the check ID.

## 8. Not in this spec
Face detection or recognition (no "is this really a face" check; that needs a model), image-quality scoring (done later by the app's selfie check), consent text legality (the lawyer), the app's in-app consent log, licensing.

## 9. Decisions needed from the owner before building
1. Approve this spec (or edit it).
2. Approve the proposed `how_to_authorize` wording (section 5) and, later, the first `--write`.
3. Name the private folder location (`MYTREND_PRIVATE_ROOT`).
4. Say whether you also take part as participant P001 (then you sign the same form).
