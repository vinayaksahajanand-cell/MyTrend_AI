#!/usr/bin/env python3
"""Selfie and participant-record validator (spec: notes/consent/VALIDATOR_REQUIREMENTS.md). CPU only, standard library only.

READ-ONLY: it never writes to the register, the selfies, the signed forms or authorized_selfies.json.
It prints participant codes, file names and check IDs only (never names, contacts or image content).
It fails closed: a missing register, an empty approved-versions list or an unreadable file means INVALID.

  py -3.12 scripts/consent_validate.py validate --register <register.csv> --private-root <PRIVATE> [--authorized <json>]
  py -3.12 scripts/consent_validate.py hash <file> [<file> ...]
  py -3.12 scripts/consent_validate.py selftest        (dummy images and dummy records in a temp folder only)

Checks (all must pass for a participant): V01 register columns, code format and uniqueness; V02 approved non-draft form version;
V03 dates; V04 over 18; V05 signed-form scan present and hash equal; V06 capture in person or live; V07 selfie files named for the
participant, present, hash equal; V08 no unregistered file in the selfie folder; V09 metadata removed and none found; V10 real
JPEG/PNG of at least --min-side pixels; V11 no duplicate image hash; V12 not withdrawn; V13 tags from allowed lists;
V15 every authorized_selfies.json entry maps to a valid participant (this also rejects stock or extra1 paths, V14).
"""
import argparse, collections, contextlib, csv, datetime, hashlib, io, json, os, re, shutil, struct, subprocess, sys, tempfile, zlib

COLUMNS = ("participant_code,form_version,consent_date,signed_form_sha256,over_18_confirmed,capture_method,capture_date,"
           "gender,age_band,skin_tone_1to10,glasses,facial_hair,head_covering,role,selfie_files,selfie_sha256,metadata_removed,"
           "verified_by,verified_date,authorized_in_json_date,withdrawn_date,deletion_confirmed_date,notes").split(",")
CODE_RE = re.compile(r"^P\d{3}$")
SELFIE_RE = re.compile(r"^(P\d{3})_[A-Za-z0-9]+\.(jpg|jpeg|png)$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
REL_DIR = "selfies/consent"
TAGS = {"gender": {"woman", "man", "other", "prefer_not_to_say"}, "age_band": {"18-25", "26-40", "41-60", "61+"},
        "skin_tone_1to10": {str(i) for i in range(1, 11)}, "glasses": {"none", "thin", "thick"},
        "facial_hair": {"none", "stubble", "beard"}, "head_covering": {"open_hair", "dupatta_hijab", "turban", "cap", "other"}}
CAPTURE = {"in_person", "live_call"}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def image_info(b):
    """(kind, width, height, has_metadata) from the file header only, or None if not a JPEG/PNG. No decoding."""
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        pos, w, h, meta = 8, 0, 0, False
        while pos + 8 <= len(b):
            ln, typ = struct.unpack(">I", b[pos:pos + 4])[0], b[pos + 4:pos + 8]
            if typ == b"IHDR":
                w, h = struct.unpack(">II", b[pos + 8:pos + 16])
            if typ in (b"eXIf", b"iTXt", b"tEXt", b"zTXt"):
                meta = True
            if typ == b"IEND":
                break
            pos += 12 + ln
        return ("png", w, h, meta) if w and h else None
    if b[:3] == b"\xff\xd8\xff":
        pos, w, h, meta = 2, 0, 0, False
        while pos + 4 <= len(b) and b[pos] == 0xFF:
            m = b[pos + 1]
            if m == 0xFF:
                pos += 1
                continue
            if m == 0xD8 or m == 0x01 or 0xD0 <= m <= 0xD7:
                pos += 2
                continue
            if m == 0xDA or m == 0xD9:
                break
            ln = struct.unpack(">H", b[pos + 2:pos + 4])[0]
            if m in (0xE1, 0xED):  # APP1 (EXIF/XMP, may hold GPS) and APP13 (IPTC)
                meta = True
            if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
                h, w = struct.unpack(">HH", b[pos + 5:pos + 9])
            pos += 2 + ln
        return ("jpg", w, h, meta) if w and h else None
    return None


def parse_date(s):
    try:
        return datetime.date.fromisoformat(s)
    except (ValueError, TypeError):
        return None


def load_register(path):
    if not os.path.isfile(path):
        return None, "register not found"
    with open(path, newline="", encoding="utf-8-sig") as f:
        rd = csv.DictReader(f)
        names = [c.strip() for c in (rd.fieldnames or [])]
        if sorted(names) != sorted(COLUMNS):
            return None, "register columns do not match the template (missing, extra or renamed)"
        rows = []
        for r in rd:
            bad = None in r or any(v is None for v in r.values())
            rows.append((None if bad else {k.strip(): (v or "").strip() for k, v in r.items()}))
    return rows, None


def validate(register, selfie_dir, private_root, approved, authorized=None, min_side=512, today=None):
    """Returns (results, global_fails). results: {code: [(check_id, message), ...]}; empty list = valid."""
    today = today or datetime.date.today()
    res, gl = {}, []
    rows, err = load_register(register)
    if rows is None:
        return res, [("V01", err)]
    if not approved:
        gl.append(("V02", "no approved form version is listed: nothing can be valid"))
    codes = collections.Counter(r["participant_code"] for r in rows if r)
    registered, hashes = set(), collections.defaultdict(list)
    for i, r in enumerate(rows, 1):
        if r is None:
            res["row%d" % i] = [("V01", "malformed row (wrong number of fields)")]
            continue
        code, f = r["participant_code"], []
        key = code if CODE_RE.match(code) else "row%d" % i
        if not CODE_RE.match(code):
            f.append(("V01", "participant code is not P + 3 digits"))
        elif codes[code] > 1:
            f.append(("V01", "participant code appears more than once"))
        ver = r["form_version"]
        if not ver or "draft" in ver.lower() or ver not in approved:
            f.append(("V02", "form version '%s' is not an approved non-draft version" % ver))
        cd, kd = parse_date(r["consent_date"]), parse_date(r["capture_date"])
        if not cd or not kd:
            f.append(("V03", "consent_date or capture_date is not a valid YYYY-MM-DD date"))
        elif cd > today or kd > today:
            f.append(("V03", "a date is in the future"))
        elif cd > kd:
            f.append(("V03", "consent_date is after capture_date"))
        if r["over_18_confirmed"] != "yes":
            f.append(("V04", "over_18_confirmed is not 'yes'"))
        form_ok = False
        if private_root and cd and ver:
            fp = os.path.join(private_root, "signed_forms", "%s_form_%s_%s.pdf" % (code, ver, cd.strftime("%Y%m%d")))
            if not os.path.isfile(fp):
                f.append(("V05", "signed-form scan not found: %s" % os.path.basename(fp)))
            elif not SHA_RE.match(r["signed_form_sha256"].lower()) or sha256_file(fp) != r["signed_form_sha256"].lower():
                f.append(("V05", "signed-form scan hash does not match the register"))
            else:
                form_ok = True
        if not form_ok and not any(x[0] == "V05" for x in f):
            f.append(("V05", "cannot check the signed form (private root, date or version missing)"))
        if r["capture_method"] not in CAPTURE:
            f.append(("V06", "capture_method must be in_person or live_call"))
        names = [x.strip() for x in r["selfie_files"].split(";") if x.strip()]
        shas = [x.strip().lower() for x in r["selfie_sha256"].split(";") if x.strip()]
        if not names or len(names) != len(shas):
            f.append(("V07", "selfie_files and selfie_sha256 must be non-empty and the same length"))
        else:
            for n, h in zip(names, shas):
                registered.add(n)
                m = SELFIE_RE.match(n)
                p = os.path.join(selfie_dir, n)
                if not m or m.group(1) != code:
                    f.append(("V07", "%s is not named for participant %s" % (n, code)))
                    continue
                if not os.path.isfile(p):
                    f.append(("V07", "%s not found" % n))
                    continue
                if not SHA_RE.match(h) or sha256_file(p) != h:
                    f.append(("V07", "%s hash does not match the register" % n))
                hashes[sha256_file(p)].append((key, n))
                with open(p, "rb") as fh:
                    info = image_info(fh.read())
                if info is None:
                    f.append(("V10", "%s is not a JPEG or PNG" % n))
                elif min(info[1], info[2]) < min_side:
                    f.append(("V10", "%s is smaller than %d px on its short side" % (n, min_side)))
                elif r["metadata_removed"] != "yes" or info[3]:
                    f.append(("V09", "%s still has metadata or metadata_removed is not 'yes'" % n))
        if r["withdrawn_date"]:
            f.append(("V12", "participant has withdrawn"))
        for t, allowed in TAGS.items():
            if r[t] and r[t] not in allowed:
                f.append(("V13", "%s value '%s' is not an allowed tag" % (t, r[t])))
        res[key] = f
    for h, owners in hashes.items():
        if len(owners) > 1:
            for key, n in owners:
                res[key].append(("V11", "%s has the same image hash as %s" % (n, ", ".join(o[1] for o in owners if o[1] != n) or "another entry")))
    if os.path.isdir(selfie_dir):
        for n in sorted(os.listdir(selfie_dir)):
            if os.path.isfile(os.path.join(selfie_dir, n)) and n not in registered:
                gl.append(("V08", "%s is in the selfie folder but not in the register" % n))
    if authorized:
        try:
            with open(authorized, encoding="utf-8") as fh:
                entries = json.load(fh).get("authorized", [])
        except (OSError, ValueError, AttributeError):
            return res, gl + [("V15", "authorized_selfies.json is unreadable")]
        for e in entries:
            fl = str(e.get("file", "")).replace("\\", "/") if isinstance(e, dict) else ""
            n = fl.rsplit("/", 1)[-1]
            m = SELFIE_RE.match(n)
            if fl != "%s/%s" % (REL_DIR, n) or not m:
                gl.append(("V15", "authorized entry '%s' is not under %s/ with a participant file name (stock and extra1 files are never valid)" % (fl, REL_DIR)))
            elif m.group(1) not in res or res[m.group(1)]:
                gl.append(("V15", "authorized entry %s belongs to a participant who is not valid" % n))
            elif n not in registered:
                gl.append(("V15", "authorized entry %s is not in the register" % n))
            elif m.group(1) not in str(e.get("basis", "")):
                gl.append(("V15", "authorized entry %s basis does not name the participant code" % n))
    return res, gl


def report(res, gl):
    for k in sorted(res):
        print("%s %s" % (k, "PASS" if not res[k] else "FAIL " + " ".join(sorted({x[0] for x in res[k]}))))
        for cid, msg in res[k]:
            print("   %s: %s" % (cid, msg))
    for cid, msg in gl:
        print("GLOBAL %s: %s" % (cid, msg))
    ok = sum(1 for v in res.values() if not v)
    print("participants: %d, valid: %d, invalid: %d, global problems: %d" % (len(res), ok, len(res) - ok, len(gl)))
    if not res and not gl:
        print("0 participants registered: nothing is authorized.")
    return 0 if not gl and ok == len(res) else 1


def read_approved(path):
    if not path or not os.path.isfile(path):
        return set()
    with open(path, encoding="utf-8") as f:
        return {l.strip() for l in f if l.strip() and not l.lstrip().startswith("#")}


# ----------------------------------------------------------------------------- preflight (gate called by the Pod upload scripts)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXCEPTION_HEADING = "Private Technical Evaluation Exception (extra1)"


def _same_dir(a, b):
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def preflight(files, register, selfie_dir, private_root, approved, authorized, min_side=512, today=None):
    """Participant mode: may these selfie files go to a Pod? Returns (ok, lines). Fails closed; all-or-nothing; read-only.
    Every file must belong to a participant who passes ALL validator checks (consent, signed-form hash, 18+, approved non-draft form
    version, not withdrawn, hashes, metadata) AND be listed in authorized_selfies.json. Any global problem also blocks."""
    bad = []
    if not files:
        return False, ["BLOCKED: no files were given to check"]
    if not register:
        return False, ["BLOCKED: no register path (set MYTREND_REGISTER or pass --register)"]
    if not authorized or not os.path.isfile(authorized):
        return False, ["BLOCKED: authorized_selfies.json not found, so nothing is authorized"]
    res, gl = validate(register, selfie_dir, private_root, approved, authorized, min_side, today)
    bad += ["global %s: %s" % g for g in gl]
    rows, _ = load_register(register)
    names = collections.defaultdict(set)
    for r in rows or []:
        if r:
            names[r["participant_code"]].update(x.strip() for x in r["selfie_files"].split(";") if x.strip())
    try:
        with open(authorized, encoding="utf-8") as fh:
            entries = [e for e in json.load(fh).get("authorized", []) if isinstance(e, dict)]
    except (OSError, ValueError, AttributeError):
        return False, ["BLOCKED: authorized_selfies.json is unreadable"]
    listed = {str(e.get("file", "")).replace("\\", "/"): str(e.get("basis", "")) for e in entries}
    for f in files:
        path = f if os.path.isabs(f) else os.path.join(ROOT, f)
        n = os.path.basename(path)
        m = SELFIE_RE.match(n)
        if not m:
            bad.append("%s is not a consented participant selfie (stock, extra1 and other files are never allowed in this mode)" % n)
        elif not _same_dir(os.path.dirname(path), selfie_dir):
            bad.append("%s is not inside the consent selfie folder" % n)
        elif not os.path.isfile(path):
            bad.append("%s does not exist" % n)
        elif m.group(1) not in res:
            bad.append("%s: participant %s is not in the register" % (n, m.group(1)))
        elif res[m.group(1)]:
            bad.append("%s: participant %s is not valid (%s)" % (n, m.group(1), " ".join(sorted({x[0] for x in res[m.group(1)]}))))
        elif n not in names[m.group(1)]:
            bad.append("%s is not registered for participant %s" % (n, m.group(1)))
        elif "%s/%s" % (REL_DIR, n) not in listed:
            bad.append("%s is not listed in authorized_selfies.json" % n)
        elif m.group(1) not in listed.get("%s/%s" % (REL_DIR, n), ""):
            bad.append("%s: its authorization entry does not name participant %s" % (n, m.group(1)))
    return (not bad), (["BLOCKED: " + b for b in bad] if bad else ["ok: %d file(s) validated and authorized" % len(files)])


OWNER_HEADING = "## Temporary Exception: Owner's Own Selfie for Initial Sharpness Testing (myselfie)"
OWNER_COPY_RE = re.compile(r"^P001_[A-Za-z0-9]+\.jpg$")


def owner_exception_state(claude_md):
    """(active, sha256, why). Reads ONLY the owner-selfie section of CLAUDE.md: it must still exist, its single status token must be
    ACTIVE, its 18+ token must say confirmed, and it must hold exactly one 64-hex SHA-256 token. Editing the status to EXPIRED or
    deleting the section closes the exception at once. The hash is never hard-coded here: CLAUDE.md is the single source of truth."""
    try:
        text = open(claude_md, encoding="utf-8").read()
    except OSError:
        return False, None, "CLAUDE.md not found"
    i = text.find("\n" + OWNER_HEADING + "\n")
    if i < 0:
        return False, None, "the owner-selfie exception section is not in CLAUDE.md (never added or revoked)"
    j = text.find("\n## ", i + 1 + len(OWNER_HEADING))
    sec = text[i:j if j >= 0 else len(text)]
    st = re.findall(r"MYSELFIE_EXCEPTION_STATUS=(\w+)", sec)
    if st != ["ACTIVE"]:
        return False, None, "the exception status is not exactly one ACTIVE token (expired, revoked or ambiguous)"
    if re.findall(r"MYSELFIE_OWNER_18_PLUS=(\w+)", sec) != ["confirmed"]:
        return False, None, "the owner's written 18+ confirmation token is missing"
    sha = re.findall(r"MYSELFIE_SHA256=([0-9a-f]{64})(?![0-9a-f])", sec)
    if len(sha) != 1 or len(re.findall(r"MYSELFIE_SHA256=", sec)) != 1:
        return False, None, "the section must hold exactly one 64-hex MYSELFIE_SHA256 token"
    return True, sha[0], "ok"


def owner_kind(path, base, selfie_dir):
    """'myselfie' = exactly <base>/selfies/myselfie.jpg ; 'copy' = P001_<label>.jpg directly inside the consent selfie folder ; else None."""
    n = os.path.basename(path)
    if n == "myselfie.jpg" and _same_dir(os.path.dirname(path), os.path.join(base, "selfies")):
        return "myselfie"
    if OWNER_COPY_RE.match(n) and _same_dir(os.path.dirname(path), selfie_dir):
        return "copy"
    return None


SRC_HEADING = "## Source-image allowlist: three-source sharpness test (2026-11-28)"
SRC_LINE_RE = re.compile(r"SRCIMG code=(P\d{3}) name=([A-Za-z0-9_.\-]+) sha256=([0-9a-f]{64}) adult_18plus=(\w+)")


def source_allowlist_state(claude_md):
    """(entries, why). Reads ONLY the allowlist section of CLAUDE.md. Fails closed: the section must exist, hold exactly one ACTIVE
    status token and well-formed `SRCIMG code=P### name=<file> sha256=<64 hex> adult_18plus=<word>` lines (no malformed line, no duplicate
    code, name or hash). Anything else returns no entries. The hashes live only in CLAUDE.md, never in code."""
    try:
        text = open(claude_md, encoding="utf-8").read()
    except OSError:
        return [], "CLAUDE.md not found"
    i = text.find("\n" + SRC_HEADING + "\n")
    if i < 0:
        return [], "the source-image allowlist section is not in CLAUDE.md"
    j = text.find("\n## ", i + 1 + len(SRC_HEADING))
    sec = text[i:j if j >= 0 else len(text)]
    if re.findall(r"SRCIMG_STATUS=(\w+)", sec) != ["ACTIVE"]:
        return [], "the allowlist status is not exactly one ACTIVE token (expired, revoked or ambiguous)"
    found = SRC_LINE_RE.findall(sec)
    if len(found) != sec.count("SRCIMG code=") or not found:
        return [], "the allowlist has a malformed or empty entry"
    entries = [{"code": c, "name": n, "sha": h, "adult": a} for c, n, h, a in found]
    for k in ("code", "name", "sha"):
        if len({e[k] for e in entries}) != len(entries):
            return [], "the allowlist has a duplicate %s" % k
    return entries, "ok"


def _allowlist_check(path, claude_md, base, selfie_dir):
    """None if the file is not an allowlist candidate; else (ok, lines). Candidate = the exact listed file name directly in <base>/selfies,
    or a byte-identical <code>_<label>.jpg directly in the consent folder (its SHA-256 equals the listed one AND its code is the listed one)."""
    entries, _ = source_allowlist_state(claude_md)
    n = os.path.basename(path)
    for e in entries:
        orig = n == e["name"] and _same_dir(os.path.dirname(path), os.path.join(base, "selfies"))
        copy = (re.match(r"^%s_[A-Za-z0-9]+\.jpg$" % e["code"], n) and _same_dir(os.path.dirname(path), selfie_dir)
                and os.path.isfile(path) and sha256_file(path) == e["sha"])
        if not (orig or copy):
            continue
        if not os.path.isfile(path):
            return False, ["BLOCKED: %s does not exist" % n]
        if sha256_file(path) != e["sha"]:
            return False, ["BLOCKED: %s changed since it was listed (its SHA-256 differs from the one recorded in CLAUDE.md); the allowlist does not apply" % n]
        if e["adult"] != "confirmed":
            return False, ["BLOCKED: the owner's written 18+ confirmation for %s (%s) is not recorded in CLAUDE.md (status: %s); every person whose face is used must be an adult" % (n, e["code"], e["adult"])]
        return True, ["ok: %s is a source image listed in CLAUDE.md as %s (exact SHA-256 match, owner 18+ confirmed in writing); any other image still needs the full consent chain" % (n, e["code"])]
    return None


def preflight_participant(files, register, selfie_dir, private_root, approved, authorized, min_side=512, today=None, claude_md=None, base=ROOT):
    """Participant-mode gate = preflight() PLUS one narrow owner-selfie path. A file takes that path only if it is exactly
    selfies/myselfie.jpg, or a P001_<label>.jpg inside the consent folder whose SHA-256 equals the one recorded in the active
    CLAUDE.md section (a byte-identical copy), and only when it is the SOLE file in the call. Every other file (any other name, any
    other bytes, any other person) goes to preflight() unchanged, with the full consent chain. With claude_md=None the exception is off."""
    if claude_md and files:
        exc, rest = [], []
        for f in files:
            path = f if os.path.isabs(f) else os.path.join(base, f)
            kind = owner_kind(path, base, selfie_dir)
            if kind == "myselfie":
                exc.append(path)
            elif kind == "copy" and os.path.isfile(path):
                active, sha, _ = owner_exception_state(claude_md)
                if active and sha256_file(path) == sha:
                    exc.append(path)
                else:
                    rest.append(f)
            else:
                rest.append(f)
        if exc:
            if rest or len(exc) != 1:
                return False, ["BLOCKED: the owner-selfie exception covers exactly one file used alone; it cannot be combined with other files"]
            path = exc[0]; name = os.path.basename(path)
            active, sha, why = owner_exception_state(claude_md)
            if not active:
                return False, ["BLOCKED: owner-selfie exception: " + why]
            if not os.path.isfile(path):
                return False, ["BLOCKED: %s does not exist" % name]
            if sha256_file(path) != sha:
                return False, ["BLOCKED: %s changed since it was authorized (its SHA-256 differs from the one recorded in CLAUDE.md); the exception does not apply" % name]
            return True, ["ok: %s is the owner's own selfie covered by the temporary exception recorded in CLAUDE.md (exact SHA-256 match, owner 18+ confirmed in writing); the full consent chain still applies to every other file" % name]
    if claude_md and files:   # second narrow path: the exact images in the CLAUDE.md source-image allowlist, one per call
        hits, rest = [], []
        for f in files:
            path = f if os.path.isabs(f) else os.path.join(base, f)
            r = _allowlist_check(path, claude_md, base, selfie_dir)
            (rest if r is None else hits).append(f if r is None else r)
        if hits:
            if rest or len(hits) != 1:
                return False, ["BLOCKED: an allowlisted source image covers exactly one file per call; it cannot be combined with other files (run the preflight once per image)"]
            return hits[0]
    return preflight(files, register, selfie_dir, private_root, approved, authorized, min_side, today)


def ungated_upload_scripts(scripts_dir):
    """Names of .ps1 scripts that send something TO a Pod (scp with a local source, sftp, runpodctl) but never call the gate.
    Download scripts (scp whose first argument is the Pod) are ignored. A guard so a new upload script cannot skip the preflight."""
    out = []
    for fn in sorted(os.listdir(scripts_dir)):
        if not fn.endswith(".ps1") or fn == "preflight_gate.ps1":
            continue
        with open(os.path.join(scripts_dir, fn), encoding="utf-8") as fh:
            txt = fh.read()
        sends = [l for l in txt.splitlines() if not l.lstrip().startswith("#") and (
            (re.search(r"\bscp @sshOpts", l) and not re.search(r'\bscp @sshOpts\s+"\$\{dest\}:', l)) or re.search(r"\b(sftp|runpodctl)\b", l))]
        if sends and "Invoke-SelfiePreflight" not in txt:
            out.append(fn)
    return out


def preflight_exception(files, record, base, claude_md):
    """extra1 mode: only the owner-recorded exception assets (notes/extra1/authorization.json, SHA-256 equal) while the exception
    is still written in CLAUDE.md. Not a generic bypass: any other file is blocked."""
    bad = []
    if not files:
        return False, ["BLOCKED: no files were given to check"]
    try:
        with open(record, encoding="utf-8") as fh:
            assets = json.load(fh).get("assets", [])
        want = {str(a["file"]).replace("\\", "/"): str(a["sha256"]).lower() for a in assets}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False, ["BLOCKED: the extra1 authorization record is missing or unreadable"]
    if len(want) != 3:
        bad.append("the authorization record must list exactly 3 assets")
    try:
        with open(claude_md, encoding="utf-8") as fh:
            if EXCEPTION_HEADING not in fh.read():
                bad.append("CLAUDE.md no longer contains the extra1 exception section")
    except OSError:
        bad.append("CLAUDE.md not found, so the exception cannot be confirmed")
    for f in files:
        path = f if os.path.isabs(f) else os.path.join(base, f)
        try:
            rel = os.path.relpath(os.path.realpath(path), os.path.realpath(base)).replace("\\", "/")
        except ValueError:
            rel = ""
        if rel not in want:
            bad.append("%s is not covered by the extra1 exception record" % os.path.basename(path))
        elif not os.path.isfile(path):
            bad.append("%s does not exist" % os.path.basename(path))
        elif sha256_file(path) != want[rel]:
            bad.append("%s changed since it was authorized (hash differs)" % os.path.basename(path))
    return (not bad), (["BLOCKED: " + b for b in bad] if bad else ["ok: %d exception file(s) match their recorded SHA-256" % len(files)])


# ----------------------------------------------------------------------------- self-test (dummy data only)
def _png(w, h, rgb, meta=False):
    def ch(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    raw = (b"\x00" + bytes(rgb) * w) * h
    return (b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + (ch(b"eXIf", b"MM\x00*GPSDUMMY") if meta else b"")
            + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b""))


def _jpg(w, h, tag, meta=False):  # header-valid dummy only; never decoded
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    app1 = (b"\xff\xe1" + struct.pack(">H", 16) + b"Exif\x00\x00GPSDUMMY") if meta else b""
    sof = b"\xff\xc0" + struct.pack(">H", 11) + b"\x08" + struct.pack(">HH", h, w) + b"\x01\x01\x11\x00"
    return b"\xff\xd8" + app0 + app1 + sof + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00" + tag + b"\xff\xd9"


class Env:
    def __init__(self, root):
        self.root = root
        self.sd, self.pv = os.path.join(root, "selfies", "consent"), os.path.join(root, "private")
        os.makedirs(self.sd), os.makedirs(os.path.join(self.pv, "signed_forms")), os.makedirs(os.path.join(self.pv, "identity_key"))
        self.reg, self.auth_path, self.appr = os.path.join(root, "register.csv"), os.path.join(root, "authorized.json"), os.path.join(root, "approved.txt")
        self.approved, self.rows, self.auth = {"v1.0"}, [], {"authorized": []}
        with open(os.path.join(self.pv, "identity_key", "participant_key.csv"), "w") as f:
            f.write("P001,NAME_SHOULD_NOT_APPEAR,PHONE_SHOULD_NOT_APPEAR\n")
        for code, files in (("P001", [("front.png", _png(520, 520, (200, 30, 30))), ("smile.png", _png(520, 520, (30, 200, 30)))]),
                            ("P002", [("front.jpg", _jpg(640, 640, b"dummy-p002"))])):
            self.add(code, files)
        self.auth["authorized"].append({"file": "selfies/consent/P001_front.png", "role": "F1", "basis": "participant P001, form v1.0, signed 2026-11-01", "date": "2026-11-02"})

    def put(self, name, data):
        with open(os.path.join(self.sd, name), "wb") as f:
            f.write(data)

    def add(self, code, files, **over):
        for n, b in files:
            self.put("%s_%s" % (code, n), b)
        form = os.path.join(self.pv, "signed_forms", "%s_form_v1.0_20261101.pdf" % code)
        with open(form, "wb") as f:
            f.write(b"%PDF dummy form " + code.encode())
        r = {c: "" for c in COLUMNS}
        r.update(participant_code=code, form_version="v1.0", consent_date="2026-11-01", capture_date="2026-11-01", over_18_confirmed="yes",
                 capture_method="in_person", signed_form_sha256=sha256_file(form), gender="woman", age_band="26-40", skin_tone_1to10="5",
                 glasses="none", facial_hair="none", head_covering="open_hair", role="F1", metadata_removed="yes", notes="NAME_SHOULD_NOT_APPEAR",
                 selfie_files=";".join("%s_%s" % (code, n) for n, _ in files), selfie_sha256=";".join(hashlib.sha256(b).hexdigest() for _, b in files))
        r.update(over)
        self.rows.append(r)
        return r

    def row(self, code):
        return next(r for r in self.rows if r["participant_code"] == code)

    def write(self, columns=COLUMNS):
        with open(self.reg, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f, lineterminator="\r\n")
            w.writerow(columns)
            for r in self.rows:
                w.writerow([r.get(c, "") for c in columns])
        with open(self.auth_path, "w") as f:
            json.dump(self.auth, f, indent=2)
        with open(self.appr, "w") as f:
            f.write("# approved\n" + "\n".join(sorted(self.approved)) + "\n")

    def run(self, **kw):
        self.write(kw.pop("columns", COLUMNS))
        before = sha256_file(self.auth_path)
        res, gl = validate(kw.pop("register", self.reg), self.sd, self.pv, read_approved(self.appr) if kw.pop("use_file", True) else set(),
                           self.auth_path, **kw)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = report(res, gl)
        assert sha256_file(self.auth_path) == before, "validator modified the authorized json"
        assert "NAME_SHOULD_NOT_APPEAR" not in buf.getvalue() and "PHONE_SHOULD_NOT_APPEAR" not in buf.getvalue(), "personal data in output"
        return res, gl, rc


def selftest():
    real = os.path.join("notes", "ct_eval", "authorized_selfies.json")
    real_before = sha256_file(real) if os.path.isfile(real) else None
    cases, tmps = [], []

    def case(name, setup, expect_p=None, expect_g=None, ok=False, **kw):
        cases.append((name, setup, expect_p or {}, expect_g or set(), ok, kw))

    def tamper(e):  # change a selfie after its hash was registered
        with open(os.path.join(e.sd, "P001_front.png"), "ab") as f:
            f.write(b"x")
    def dup(e):  # P002 registered with the same image bytes as P001
        e.put("P002_front.jpg", open(os.path.join(e.sd, "P001_front.png"), "rb").read())
        e.row("P002")["selfie_files"] = "P002_front.jpg"
        e.row("P002")["selfie_sha256"] = sha256_file(os.path.join(e.sd, "P002_front.jpg"))
    def swap(e, name, data):
        e.put(name, data)
        code = name[:4]
        r = e.row(code); r["selfie_files"] = name; r["selfie_sha256"] = hashlib.sha256(data).hexdigest()
    def notimg(e): swap(e, "P001_front.png", b"this is not an image at all")
    def small(e): swap(e, "P001_front.png", _png(100, 100, (9, 9, 9)))
    def exif(e): swap(e, "P002_front.jpg", _jpg(640, 640, b"exif", meta=True))
    def pngmeta(e): swap(e, "P001_front.png", _png(520, 520, (7, 7, 7), meta=True))
    def noform(e): os.remove(os.path.join(e.pv, "signed_forms", "P001_form_v1.0_20261101.pdf"))
    def badform(e):
        with open(os.path.join(e.pv, "signed_forms", "P001_form_v1.0_20261101.pdf"), "ab") as f: f.write(b"edited")
    def missing(e): os.remove(os.path.join(e.sd, "P002_front.jpg"))
    def wrongcode(e):
        e.row("P002")["selfie_files"] = "P001_smile.png"; e.row("P002")["selfie_sha256"] = sha256_file(os.path.join(e.sd, "P001_smile.png"))
    def lenmis(e): e.row("P001")["selfie_sha256"] = e.row("P001")["selfie_sha256"].split(";")[0]
    def orphan(e): e.put("P009_front.png", _png(520, 520, (1, 2, 3)))
    def stock(e): e.auth["authorized"].append({"file": "selfies/selfie2.jpg", "role": "M1", "basis": "participant P002, form v1.0"})
    def stock_extra1(e): e.auth["authorized"].append({"file": "selfies/img_rohit.jpg", "role": "M1", "basis": "participant P002, form v1.0"})
    def authwithdrawn(e):
        e.row("P002")["withdrawn_date"] = "2026-11-10"
        e.auth["authorized"].append({"file": "selfies/consent/P002_front.jpg", "role": "M1", "basis": "participant P002, form v1.0"})
    def authghost(e): e.auth["authorized"].append({"file": "selfies/consent/P007_front.png", "role": "M1", "basis": "participant P007, form v1.0"})
    def authnobasis(e): e.auth["authorized"][0]["basis"] = "user's own photo"
    def dupcode(e): e.rows.append(dict(e.row("P002")))

    case("valid records pass (P001 PNG, P002 JPEG-header, one authorized entry)", lambda e: None, ok=True)
    case("V01 missing register column", lambda e: None, expect_g={"V01"}, columns=[c for c in COLUMNS if c != "over_18_confirmed"])
    case("V01 duplicate participant code", dupcode, expect_p={"P002": {"V01"}})
    case("V01 bad code format", lambda e: e.row("P002").update(participant_code="P2"), expect_p={"row2": {"V01"}}, expect_g=set())
    case("V02 form version not approved", lambda e: e.row("P001").update(form_version="v9.9"), expect_p={"P001": {"V02", "V05"}})
    case("V02 draft version rejected even if listed", lambda e: (e.approved.add("v0.2 (DRAFT)"), e.row("P001").update(form_version="v0.2 (DRAFT)")), expect_p={"P001": {"V02"}})
    case("V02 empty approved list fails closed", lambda e: None, expect_p={"P001": {"V02"}, "P002": {"V02"}}, expect_g={"V02"}, use_file=False)
    case("V03 consent date in the future", lambda e: e.row("P001").update(consent_date="2099-01-01"), expect_p={"P001": {"V03"}})
    case("V03 consent after capture", lambda e: e.row("P001").update(consent_date="2026-11-05"), expect_p={"P001": {"V03"}})
    case("V04 not confirmed over 18", lambda e: e.row("P002").update(over_18_confirmed="no"), expect_p={"P002": {"V04"}})
    case("V05 signed form missing", noform, expect_p={"P001": {"V05"}})
    case("V05 signed form edited (hash differs)", badform, expect_p={"P001": {"V05"}})
    case("V06 photo received by chat", lambda e: e.row("P002").update(capture_method="received_by_chat"), expect_p={"P002": {"V06"}})
    case("V07 tampered selfie (hash mismatch)", tamper, expect_p={"P001": {"V07"}})
    case("V07 registered file missing", missing, expect_p={"P002": {"V07"}})
    case("V07 file named for another participant", wrongcode, expect_p={"P002": {"V07"}})
    case("V07 hash list length mismatch", lenmis, expect_p={"P001": {"V07"}})
    case("V08 unregistered file in the selfie folder", orphan, expect_g={"V08"})
    case("V09 JPEG with EXIF/GPS segment", exif, expect_p={"P002": {"V09"}})
    case("V09 PNG with eXIf chunk", pngmeta, expect_p={"P001": {"V09"}})
    case("V09 metadata_removed not yes", lambda e: e.row("P002").update(metadata_removed="no"), expect_p={"P002": {"V09"}})
    case("V10 file is not an image", notimg, expect_p={"P001": {"V10"}})
    case("V10 image too small", small, expect_p={"P001": {"V10"}})
    case("V11 same image under two participants", dup, expect_p={"P001": {"V11"}, "P002": {"V11"}})
    case("V12 withdrawn participant", lambda e: e.row("P002").update(withdrawn_date="2026-11-10"), expect_p={"P002": {"V12"}})
    case("V13 tag outside the allowed list", lambda e: e.row("P002").update(glasses="sunglasses"), expect_p={"P002": {"V13"}})
    case("V15 stock selfie path in authorized json", stock, expect_g={"V15"})
    case("V15 extra1 celebrity path in authorized json", stock_extra1, expect_g={"V15"})
    case("V15 entry of a withdrawn participant", authwithdrawn, expect_p={"P002": {"V12"}}, expect_g={"V15"})
    case("V15 entry with no register row", authghost, expect_g={"V15"})
    case("V15 basis does not name the participant", authnobasis, expect_g={"V15"})
    case("empty register and empty selfie folder: zero participants, exit 0", lambda e: (e.rows.clear(), [os.remove(os.path.join(e.sd, n)) for n in os.listdir(e.sd)]), ok=True)
    case("missing register fails closed", lambda e: None, expect_g={"V01"}, register="NO_SUCH_REGISTER.csv")

    fails = 0
    for name, setup, ep, eg, ok, kw in cases:
        tmp = tempfile.mkdtemp(prefix="consent_selftest_"); tmps.append(tmp)
        try:
            e = Env(tmp)
            if name.startswith("empty register"):
                e.auth["authorized"] = []  # no participants, so no authorized entries either
            if name.startswith("V01 bad code"):
                e.auth["authorized"] = []
            setup(e)
            res, gl, rc = e.run(**kw)
            got_p = {k: {x[0] for x in v} for k, v in res.items() if v}
            got_g = {x[0] for x in gl}
            if ok:
                good = rc == 0 and not got_p and not got_g
            else:
                good = rc == 1 and all(got_p.get(k, set()) >= v for k, v in ep.items()) and got_g >= eg and (
                    # participants not named in the expectation must still pass
                    all(k in ep for k in got_p) or name.startswith("V15 stock") or name.startswith("V08") or name.startswith("V15"))
            print("%s  %s%s" % ("PASS" if good else "FAIL", name, "" if good else "   (got participants %s global %s rc %s)" % (got_p, got_g, rc)))
            fails += 0 if good else 1
        except AssertionError as ex:
            print("FAIL  %s   (%s)" % (name, ex)); fails += 1
    # ---- preflight cases: strict participant mode (dummy data only)
    n_pf = 0

    def pf(name, setup, files, ok, want="", **kw):
        nonlocal fails, n_pf
        n_pf += 1
        tmp = tempfile.mkdtemp(prefix="consent_selftest_"); tmps.append(tmp)
        e = Env(tmp); setup(e); e.write()
        before = sha256_file(e.auth_path)
        args = dict(register=e.reg, selfie_dir=e.sd, private_root=e.pv, approved=read_approved(e.appr), authorized=e.auth_path)
        args.update(kw)
        got, lines = preflight(files(e), **args)
        text = "\n".join(lines)
        good = got == ok and want in text and sha256_file(e.auth_path) == before and "NAME_SHOULD_NOT_APPEAR" not in text
        print("%s  preflight: %s%s" % ("PASS" if good else "FAIL", name, "" if good else "   (got %s: %s)" % (got, text[:200])))
        fails += 0 if good else 1

    def auth(e, *names):
        for n in names:
            e.auth["authorized"].append({"file": "selfies/consent/" + n, "role": "F1", "basis": "participant %s, form v1.0" % n[:4]})
    front = lambda e: [os.path.join(e.sd, "P001_front.png")]
    pf("valid, listed participant file passes", lambda e: None, front, True)
    pf("all files of a participant pass when each is listed", lambda e: auth(e, "P001_smile.png"), lambda e: [os.path.join(e.sd, n) for n in ("P001_front.png", "P001_smile.png")], True)
    pf("valid participant but file not listed in authorized_selfies.json", lambda e: None, lambda e: [os.path.join(e.sd, "P001_smile.png")], False, "not listed in authorized_selfies.json")
    pf("withdrawn participant (still listed) is blocked", lambda e: e.row("P001").update(withdrawn_date="2026-11-10"), front, False, "V12")
    pf("age eligibility not confirmed is blocked", lambda e: e.row("P001").update(over_18_confirmed="no"), front, False, "V04")
    pf("unapproved form version is blocked", lambda e: e.row("P001").update(form_version="v9.9"), front, False, "V02")
    pf("draft form version is blocked", lambda e: (e.approved.add("v0.2 (DRAFT)"), e.row("P001").update(form_version="v0.2 (DRAFT)")), front, False, "V02")
    pf("signed form missing is blocked", lambda e: os.remove(os.path.join(e.pv, "signed_forms", "P001_form_v1.0_20261101.pdf")), front, False, "V05")
    pf("tampered selfie (integrity) is blocked", lambda e: open(os.path.join(e.sd, "P001_front.png"), "ab").write(b"x"), front, False, "V07")
    pf("selfie with metadata is blocked", lambda e: (e.put("P001_front.png", _png(520, 520, (4, 4, 4), meta=True)), e.row("P001").update(selfie_files="P001_front.png", selfie_sha256=sha256_file(os.path.join(e.sd, "P001_front.png")))), front, False, "V09")
    pf("an unregistered file in the folder blocks even a valid file", lambda e: e.put("P009_front.png", _png(520, 520, (1, 2, 3))), front, False, "global V08")
    pf("stock selfie outside the consent folder is blocked", lambda e: e.put("../selfie2.jpg", b"stock"), lambda e: [os.path.join(e.root, "selfies", "selfie2.jpg")], False, "not a consented participant selfie")
    pf("participant-named copy outside the consent folder is blocked", lambda e: shutil.copy(os.path.join(e.sd, "P001_front.png"), e.root), lambda e: [os.path.join(e.root, "P001_front.png")], False, "not inside the consent selfie folder")
    pf("no files given is blocked", lambda e: None, lambda e: [], False, "no files")
    pf("missing authorized_selfies.json is blocked", lambda e: None, front, False, "not found", authorized="NO_SUCH.json")
    pf("missing register is blocked", lambda e: None, front, False, "no register path", register="")
    pf("unreadable register is blocked", lambda e: None, front, False, "V01", register="NO_SUCH_REGISTER.csv")
    pf("empty approved-versions list is blocked", lambda e: None, front, False, "V02", approved=set())
    pf("one valid and one unlisted file: all or nothing", lambda e: None, lambda e: [os.path.join(e.sd, n) for n in ("P001_front.png", "P001_smile.png")], False, "not listed")
    pf("participant not in the register is blocked", lambda e: (e.put("P009_front.png", _png(520, 520, (1, 2, 3))), auth(e, "P009_front.png")), lambda e: [os.path.join(e.sd, "P009_front.png")], False, "not in the register")

    # ---- owner-selfie exception (dummy files and a dummy CLAUDE.md in a temp project root; nothing real is read)
    def owner_case(name, ok, want="", files=None, setup=None, md_kw=None, **kw):
        nonlocal fails, n_pf
        n_pf += 1
        tmp = tempfile.mkdtemp(prefix="consent_selftest_"); tmps.append(tmp)
        sel, cons = os.path.join(tmp, "selfies"), os.path.join(tmp, "selfies", "consent")
        os.makedirs(cons)
        data = b"dummy owner photo bytes"
        for p in (os.path.join(sel, "myselfie.jpg"), os.path.join(cons, "P001_front.jpg")):
            open(p, "wb").write(data)
        for p, b in ((os.path.join(sel, "selfie2.jpg"), b"stock one"), (os.path.join(sel, "img_other.jpg"), b"other face"), (os.path.join(sel, "other.jpg"), data),
                     (os.path.join(sel, "myselfie.png"), data), (os.path.join(cons, "me.jpg"), data), (os.path.join(cons, "P002_front.jpg"), data),
                     (os.path.join(cons, "P001_front.png"), data)):
            open(p, "wb").write(b)
        os.makedirs(os.path.join(sel, "sub")); open(os.path.join(sel, "sub", "myselfie.jpg"), "wb").write(data)
        mk = dict(status="ACTIVE", age="confirmed", sha=hashlib.sha256(data).hexdigest(), heading=True, second_sha=False, outside=False)
        mk.update(md_kw or {})
        md = os.path.join(tmp, "CLAUDE.md")
        sec = "%s\n\nowner text\n- status `MYSELFIE_EXCEPTION_STATUS=%s`, age `MYSELFIE_OWNER_18_PLUS=%s`, hash `MYSELFIE_SHA256=%s`%s\n" % (
            OWNER_HEADING, mk["status"], mk["age"], mk["sha"], (" `MYSELFIE_SHA256=" + "a" * 64 + "`") if mk["second_sha"] else "")
        body = "# rules\n\n" + (sec if mk["heading"] and not mk["outside"] else "") + "\n## Another section\n\n" + (sec.split("\n", 1)[1] if mk["outside"] else "") + "text\n"
        if mk["outside"]: body = body.replace("## Another section", "## Another section")
        if md_kw is None or md_kw.get("nomd") is not True:
            open(md, "w", encoding="utf-8").write(body)
        auth = os.path.join(tmp, "authorized.json"); open(auth, "w").write('{"authorized": []}')
        before = (sha256_file(auth), sha256_file(md) if os.path.exists(md) else None)
        if setup: setup(tmp, sel, cons)
        fl = [f(tmp, sel, cons) for f in (files or [lambda t, s, c: os.path.join(s, "myselfie.jpg")])]
        got, lines = preflight_participant(fl, kw.get("register", ""), cons, None, set(), auth, claude_md=md, base=tmp)
        text = "\n".join(lines)
        after = (sha256_file(auth), sha256_file(md) if os.path.exists(md) else None)
        good = got == ok and want in text and before == after
        print("%s  owner exception: %s%s" % ("PASS" if good else "FAIL", name, "" if good else "   (got %s: %s)" % (got, text[:220])))
        fails += 0 if good else 1
    P = lambda *parts: (lambda t, s, c: os.path.join(t, *parts))
    owner_case("the exact approved hash at selfies/myselfie.jpg passes with no register, no authorized entry", True, "owner's own selfie")
    owner_case("a byte-identical copy selfies/consent/P001_<label>.jpg passes", True, "owner's own selfie", files=[P("selfies", "consent", "P001_front.jpg")])
    owner_case("changed bytes at selfies/myselfie.jpg (hash differs): blocked, exception does not apply", False, "changed since it was authorized",
               setup=lambda t, s, c: open(os.path.join(s, "myselfie.jpg"), "ab").write(b"x"))
    owner_case("changed bytes in the P001 copy: falls to the normal chain and is blocked (no register)", False, "no register path",
               files=[P("selfies", "consent", "P001_front.jpg")], setup=lambda t, s, c: open(os.path.join(c, "P001_front.jpg"), "ab").write(b"x"))
    for nm, parts in (("same bytes, wrong file name selfies/other.jpg", ("selfies", "other.jpg")), ("same bytes, wrong extension myselfie.png", ("selfies", "myselfie.png")),
                      ("same bytes, wrong folder selfies/sub/myselfie.jpg", ("selfies", "sub", "myselfie.jpg")), ("same bytes, consent folder but not a P001 name (me.jpg)", ("selfies", "consent", "me.jpg")),
                      ("same bytes, another participant code P002_front.jpg", ("selfies", "consent", "P002_front.jpg")), ("same bytes, P001 name but .png", ("selfies", "consent", "P001_front.png"))):
        owner_case(nm + ": blocked (normal chain)", False, "BLOCKED", files=[P(*parts)])
    owner_case("a stock selfie (selfie2.jpg) is still blocked", False, "BLOCKED", files=[P("selfies", "selfie2.jpg")])
    owner_case("another person's image (different bytes, other name) is still blocked", False, "BLOCKED", files=[P("selfies", "img_other.jpg")])
    owner_case("the exception file combined with another file in one call: blocked", False, "used alone",
               files=[P("selfies", "myselfie.jpg"), P("selfies", "selfie2.jpg")])
    owner_case("status EXPIRED closes the exception", False, "not exactly one ACTIVE", md_kw={"status": "EXPIRED"})
    owner_case("owner 18+ token missing closes the exception", False, "18+ confirmation token is missing", md_kw={"age": "unknown"})
    owner_case("section removed from CLAUDE.md (revoked): blocked", False, "never added or revoked", md_kw={"heading": False})
    owner_case("two hash tokens (ambiguous): blocked", False, "exactly one 64-hex", md_kw={"second_sha": True})
    owner_case("a malformed hash token: blocked", False, "exactly one 64-hex", md_kw={"sha": "abc123"})
    owner_case("the hash recorded in CLAUDE.md differs from the file: blocked", False, "changed since it was authorized", md_kw={"sha": "0" * 64})
    owner_case("CLAUDE.md missing: blocked", False, "CLAUDE.md not found", md_kw={"nomd": True})
    # CLI wiring: the same decision through the command line (exit codes 0 and 1)
    n_pf += 1
    tmp = tempfile.mkdtemp(prefix="consent_selftest_"); tmps.append(tmp)
    os.makedirs(os.path.join(tmp, "selfies", "consent")); data = b"cli dummy"
    open(os.path.join(tmp, "selfies", "myselfie.jpg"), "wb").write(data)
    md = os.path.join(tmp, "CLAUDE.md")
    open(md, "w", encoding="utf-8").write("# r\n\n%s\n\n`MYSELFIE_EXCEPTION_STATUS=ACTIVE` `MYSELFIE_OWNER_18_PLUS=confirmed` `MYSELFIE_SHA256=%s`\n" % (OWNER_HEADING, hashlib.sha256(data).hexdigest()))
    run1 = lambda f: subprocess.run([sys.executable, os.path.abspath(__file__), "preflight", "--files", f, "--claude-md", md, "--base", tmp,
                                     "--selfie-dir", os.path.join(tmp, "selfies", "consent"), "--authorized", os.path.join(tmp, "none.json")], capture_output=True, text=True)
    a1, a2 = run1(os.path.join(tmp, "selfies", "myselfie.jpg")), run1(os.path.join(tmp, "selfies", "other.jpg"))
    good = a1.returncode == 0 and "PREFLIGHT PASS" in a1.stdout and a2.returncode == 1 and "PREFLIGHT BLOCKED" in a2.stdout
    print("%s  owner exception: the command line returns exit 0 for the exact file and exit 1 for any other%s" % ("PASS" if good else "FAIL", "" if good else "   (%s %s)" % (a1.returncode, a2.returncode)))
    fails += 0 if good else 1

    # ---- source-image allowlist (dummy files and a dummy CLAUDE.md in a temp project root; nothing real is read)
    def allow_case(name, ok, want="", files=None, setup=None, md_kw=None):
        nonlocal fails, n_pf
        n_pf += 1
        tmp = tempfile.mkdtemp(prefix="consent_selftest_"); tmps.append(tmp)
        sel, cons = os.path.join(tmp, "selfies"), os.path.join(tmp, "selfies", "consent")
        os.makedirs(cons)
        vir, roh = b"dummy image V", b"dummy image R"
        for p, b in ((os.path.join(sel, "img_virat.jpg"), vir), (os.path.join(sel, "img_rohit.jpg"), roh), (os.path.join(cons, "P002_virat.jpg"), vir),
                     (os.path.join(cons, "P003_rohit.jpg"), roh), (os.path.join(cons, "P003_virat.jpg"), vir), (os.path.join(sel, "virat.jpg"), vir),
                     (os.path.join(sel, "img_other.jpg"), b"another person"), (os.path.join(sel, "myselfie.jpg"), b"owner")):
            open(p, "wb").write(b)
        mk = dict(status="ACTIVE", adult_v="confirmed", adult_r="confirmed", sha_v=hashlib.sha256(vir).hexdigest(), sha_r=hashlib.sha256(roh).hexdigest(),
                  heading=True, outside=False, dup=False, malformed=False, owner=False)
        mk.update(md_kw or {})
        lines = "`SRCIMG_STATUS=%s`\n`SRCIMG code=P002 name=img_virat.jpg sha256=%s adult_18plus=%s`\n`SRCIMG code=%s name=img_rohit.jpg sha256=%s adult_18plus=%s`\n" % (
            mk["status"], mk["sha_v"], mk["adult_v"], "P002" if mk["dup"] else "P003", mk["sha_r"], mk["adult_r"])
        if mk["malformed"]: lines += "`SRCIMG code=P004 name=img_x.jpg sha256=short adult_18plus=confirmed`\n"
        sec = "%s\n\nprose\n%s" % (SRC_HEADING, lines)
        owner = "%s\n\n`MYSELFIE_EXCEPTION_STATUS=ACTIVE` `MYSELFIE_OWNER_18_PLUS=confirmed` `MYSELFIE_SHA256=%s`\n" % (OWNER_HEADING, hashlib.sha256(b"owner").hexdigest()) if mk["owner"] else ""
        body = "# rules\n\n" + owner + ("\n" + sec if mk["heading"] and not mk["outside"] else "") + "\n## Another section\n\n" + (lines if mk["outside"] else "") + "text\n"
        md = os.path.join(tmp, "CLAUDE.md")
        if (md_kw or {}).get("nomd") is not True: open(md, "w", encoding="utf-8").write(body)
        auth = os.path.join(tmp, "authorized.json"); open(auth, "w").write('{"authorized": []}')
        before = (sha256_file(auth), sha256_file(md) if os.path.exists(md) else None)
        if setup: setup(tmp, sel, cons)
        fl = [f(tmp, sel, cons) for f in (files or [lambda t, s, c: os.path.join(s, "img_virat.jpg")])]
        got, ls = preflight_participant(fl, "", cons, None, set(), auth, claude_md=md, base=tmp)
        text = "\n".join(ls)
        good = got == ok and want in text and before == (sha256_file(auth), sha256_file(md) if os.path.exists(md) else None)
        print("%s  allowlist: %s%s" % ("PASS" if good else "FAIL", name, "" if good else "   (got %s: %s)" % (got, text[:230])))
        fails += 0 if good else 1
    Q = lambda *parts: (lambda t, s, c: os.path.join(t, *parts))
    allow_case("listed image (Virat) at its exact name with its exact SHA-256 and 18+ confirmed passes, no register needed", True, "listed in CLAUDE.md as P002")
    allow_case("listed image (Rohit) passes", True, "as P003", files=[Q("selfies", "img_rohit.jpg")])
    allow_case("byte-identical copy selfies/consent/P002_<label>.jpg passes", True, "as P002", files=[Q("selfies", "consent", "P002_virat.jpg")])
    allow_case("byte-identical copy P003_<label>.jpg of the other image passes", True, "as P003", files=[Q("selfies", "consent", "P003_rohit.jpg")])
    allow_case("18+ status pending: blocked with the reason", False, "18+ confirmation for img_virat.jpg (P002) is not recorded", md_kw={"adult_v": "pending"})
    allow_case("18+ pending on the copy as well: blocked", False, "is not recorded", files=[Q("selfies", "consent", "P002_virat.jpg")], md_kw={"adult_v": "pending"})
    allow_case("the other image stays usable while only one is pending", True, "as P003", files=[Q("selfies", "img_rohit.jpg")], md_kw={"adult_v": "pending"})
    allow_case("changed bytes at the listed name: blocked", False, "changed since it was listed", setup=lambda t, s, c: open(os.path.join(s, "img_virat.jpg"), "ab").write(b"x"))
    allow_case("changed bytes in the copy: not covered, falls to the normal chain and is blocked", False, "BLOCKED", files=[Q("selfies", "consent", "P002_virat.jpg")],
               setup=lambda t, s, c: open(os.path.join(c, "P002_virat.jpg"), "ab").write(b"x"))
    allow_case("copy with the right bytes but another participant code (P003_virat.jpg): blocked", False, "BLOCKED", files=[Q("selfies", "consent", "P003_virat.jpg")])
    allow_case("same bytes under an unlisted name (selfies/virat.jpg): blocked", False, "BLOCKED", files=[Q("selfies", "virat.jpg")])
    allow_case("the listed name with the right bytes but in another folder (selfies/sub/): blocked", False, "BLOCKED", files=[Q("selfies", "sub", "img_virat.jpg")],
               setup=lambda t, s, c: (os.makedirs(os.path.join(s, "sub")), open(os.path.join(s, "sub", "img_virat.jpg"), "wb").write(b"dummy image V")))
    allow_case("an image that is not in the allowlist: blocked", False, "BLOCKED", files=[Q("selfies", "img_other.jpg")])
    allow_case("two listed images in one call: blocked (one per call)", False, "exactly one file per call", files=[Q("selfies", "img_virat.jpg"), Q("selfies", "img_rohit.jpg")])
    allow_case("a listed image plus an unlisted one: blocked", False, "exactly one file per call", files=[Q("selfies", "img_virat.jpg"), Q("selfies", "img_other.jpg")])
    allow_case("status EXPIRED closes the allowlist", False, "BLOCKED", md_kw={"status": "EXPIRED"})
    allow_case("section removed: blocked", False, "BLOCKED", md_kw={"heading": False})
    allow_case("tokens placed in another section do not count", False, "BLOCKED", md_kw={"outside": True})
    allow_case("duplicate participant code in the list (ambiguous): fails closed", False, "BLOCKED", md_kw={"dup": True})
    allow_case("a malformed entry makes the whole list invalid (fails closed)", False, "BLOCKED", md_kw={"malformed": True})
    allow_case("a hash in CLAUDE.md that differs from the file: blocked", False, "changed since it was listed", md_kw={"sha_v": "0" * 64})
    allow_case("CLAUDE.md missing: blocked", False, "BLOCKED", md_kw={"nomd": True})
    allow_case("the owner-selfie path is unaffected when both sections exist", True, "owner's own selfie", files=[Q("selfies", "myselfie.jpg")], md_kw={"owner": True})
    allow_case("owner selfie plus a listed image in one call: blocked", False, "used alone", files=[Q("selfies", "myselfie.jpg"), Q("selfies", "img_virat.jpg")], md_kw={"owner": True})
    n_pf += 1
    tmp = tempfile.mkdtemp(prefix="consent_selftest_"); tmps.append(tmp)
    os.makedirs(os.path.join(tmp, "selfies", "consent")); data = b"cli allowlist dummy"
    open(os.path.join(tmp, "selfies", "img_virat.jpg"), "wb").write(data)
    md = os.path.join(tmp, "CLAUDE.md")
    open(md, "w", encoding="utf-8").write("# r\n\n%s\n\n`SRCIMG_STATUS=ACTIVE`\n`SRCIMG code=P002 name=img_virat.jpg sha256=%s adult_18plus=confirmed`\n" % (SRC_HEADING, hashlib.sha256(data).hexdigest()))
    cli = lambda f: subprocess.run([sys.executable, os.path.abspath(__file__), "preflight", "--files", f, "--claude-md", md, "--base", tmp,
                                    "--selfie-dir", os.path.join(tmp, "selfies", "consent"), "--authorized", os.path.join(tmp, "none.json")], capture_output=True, text=True)
    c1, c2 = cli(os.path.join(tmp, "selfies", "img_virat.jpg")), cli(os.path.join(tmp, "selfies", "other.jpg"))
    good = c1.returncode == 0 and "PREFLIGHT PASS" in c1.stdout and c2.returncode == 1 and "PREFLIGHT BLOCKED" in c2.stdout
    print("%s  allowlist: the command line returns exit 0 for a listed image and exit 1 for any other%s" % ("PASS" if good else "FAIL", "" if good else "   (%s %s)" % (c1.returncode, c2.returncode)))
    fails += 0 if good else 1

    # ---- static guard: every PowerShell script that uploads to a Pod must call the gate (reads script text only)
    n_pf += 1
    missing = ungated_upload_scripts(os.path.join(ROOT, "scripts"))
    print("%s  every upload script in scripts/ calls Invoke-SelfiePreflight%s" % ("PASS" if not missing else "FAIL", "" if not missing else "   (ungated: %s)" % ", ".join(missing)))
    fails += 1 if missing else 0

    # ---- preflight cases: extra1 exception mode (dummy record and dummy files)
    def exc(name, mutate, files, ok, want=""):
        nonlocal fails, n_pf
        n_pf += 1
        tmp = tempfile.mkdtemp(prefix="consent_selftest_"); tmps.append(tmp)
        os.makedirs(os.path.join(tmp, "templates", "source")), os.makedirs(os.path.join(tmp, "selfies"))
        data = {"templates/source/vid.mp4": b"dummy video", "selfies/a.jpg": b"dummy image a", "selfies/b.jpg": b"dummy image b"}
        for k, v in data.items():
            with open(os.path.join(tmp, k), "wb") as f:
                f.write(v)
        rec = os.path.join(tmp, "record.json"); cmd = os.path.join(tmp, "CLAUDE.md")
        with open(rec, "w") as f:
            json.dump({"assets": [{"file": k, "sha256": hashlib.sha256(v).hexdigest()} for k, v in data.items()]}, f)
        with open(cmd, "w") as f:
            f.write("## %s\n" % EXCEPTION_HEADING)
        mutate(tmp, rec, cmd)
        got, lines = preflight_exception([os.path.join(tmp, p) for p in files], rec, tmp, cmd)
        good = got == ok and want in "\n".join(lines)
        print("%s  preflight extra1: %s%s" % ("PASS" if good else "FAIL", name, "" if good else "   (got %s: %s)" % (got, lines)))
        fails += 0 if good else 1
    allthree = ["templates/source/vid.mp4", "selfies/a.jpg", "selfies/b.jpg"]
    def edit(p, extra): open(p, "ab").write(extra)
    exc("the 3 recorded assets pass", lambda t, r, c: None, allthree, True)
    exc("an asset changed after it was authorized", lambda t, r, c: edit(os.path.join(t, "selfies", "a.jpg"), b"x"), allthree, False, "changed since it was authorized")
    exc("a file not in the record is blocked", lambda t, r, c: edit(os.path.join(t, "selfies", "c.jpg"), b"other"), allthree + ["selfies/c.jpg"], False, "not covered")
    exc("record missing is blocked", lambda t, r, c: os.remove(r), allthree, False, "record is missing")
    exc("record listing 2 assets is blocked", lambda t, r, c: json.dump({"assets": json.load(open(r))["assets"][:2]}, open(r, "w")), allthree[:2], False, "exactly 3")
    exc("exception removed from CLAUDE.md blocks", lambda t, r, c: open(c, "w").write("# rules without the exception\n"), allthree, False, "no longer contains")
    exc("CLAUDE.md missing blocks", lambda t, r, c: os.remove(c), allthree, False, "CLAUDE.md not found")
    exc("no files given is blocked", lambda t, r, c: None, [], False, "no files")

    for t in tmps:
        shutil.rmtree(t, ignore_errors=True)
    real_after = sha256_file(real) if os.path.isfile(real) else None
    same = real_before == real_after
    print("%s  real authorized_selfies.json untouched (never opened by the test)" % ("PASS" if same else "FAIL"))
    fails += 0 if same else 1
    print("\nTOTAL: %d passed, %d failed" % (len(cases) + n_pf + 1 - fails, fails))
    return 1 if fails else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--register", required=True)
    v.add_argument("--selfie-dir", default=os.path.join("selfies", "consent"))
    v.add_argument("--private-root", default=os.environ.get("MYTREND_PRIVATE_ROOT", ""))
    v.add_argument("--approved", default=os.path.join("notes", "consent", "approved_form_versions.txt"))
    v.add_argument("--authorized", default=None, help="optional: authorized_selfies.json to cross-check (read only)")
    v.add_argument("--min-side", type=int, default=512)
    h = sub.add_parser("hash"); h.add_argument("files", nargs="+")
    sub.add_parser("selftest")
    pf = sub.add_parser("preflight", help="gate for the Pod upload scripts: exit 0 only if every file may be uploaded")
    pf.add_argument("--mode", choices=("participant", "extra1"), default="participant")
    pf.add_argument("--files", nargs="+", required=True)
    env = os.environ.get
    pf.add_argument("--register", default=env("MYTREND_REGISTER", ""))
    pf.add_argument("--private-root", default=env("MYTREND_PRIVATE_ROOT", ""))
    pf.add_argument("--selfie-dir", default=env("MYTREND_SELFIE_DIR", os.path.join(ROOT, "selfies", "consent")))
    pf.add_argument("--approved", default=env("MYTREND_APPROVED_FORMS", os.path.join(ROOT, "notes", "consent", "approved_form_versions.txt")))
    pf.add_argument("--authorized", default=env("MYTREND_AUTHORIZED", os.path.join(ROOT, "notes", "ct_eval", "authorized_selfies.json")))
    pf.add_argument("--record", default=env("MYTREND_EXTRA1_RECORD", os.path.join(ROOT, "notes", "extra1", "authorization.json")))
    pf.add_argument("--claude-md", default=env("MYTREND_CLAUDE_MD", os.path.join(ROOT, "CLAUDE.md")))
    pf.add_argument("--base", default=ROOT, help="folder the record's relative file paths refer to (extra1 mode)")
    a = ap.parse_args()
    if a.cmd == "selftest":
        return selftest()
    if a.cmd == "preflight":
        if a.mode == "extra1":
            ok, lines = preflight_exception(a.files, a.record, a.base, a.claude_md)
        else:
            ok, lines = preflight_participant(a.files, a.register, a.selfie_dir, a.private_root or None, read_approved(a.approved), a.authorized,
                                              claude_md=a.claude_md, base=a.base)
        print("PREFLIGHT %s (mode %s, %d file(s))" % ("PASS" if ok else "BLOCKED", a.mode, len(a.files)))
        for l in lines:
            print("  " + l)
        return 0 if ok else 1
    if a.cmd == "hash":
        for p in a.files:
            print("%s  %s" % (sha256_file(p), os.path.basename(p)))
        return 0
    res, gl = validate(a.register, a.selfie_dir, a.private_root or None, read_approved(a.approved), a.authorized, a.min_side)
    return report(res, gl)


if __name__ == "__main__":
    sys.exit(main())
