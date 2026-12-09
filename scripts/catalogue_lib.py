"""Template catalogue: loader, validator and RELEASE GATES (stdlib only).

Owner decision 2026-12-04: there are NO licence, rights or consent gates here. `rights` is an optional informational note and never blocks a release.
Also removed 2026-12-04: the private-test/mock guard (tier, id and footage-folder checks). `tier` is now an informational label.
The gates that remain are technical (file, format, hash, validation) and owner approval.

catalogue/catalogue.json is the planning source of truth for production CANDIDATES. Nothing here lists, activates or uploads anything:
`release_blockers(entry)` says why an entry may NOT become public, and `check_catalogue()` raises CatalogueError when an entry that is switched on
(release.active = true) fails any gate, so the build refuses to produce output (fail safe).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Dict, List, Optional

ID_RE = re.compile(r"^[a-z0-9_]{1,40}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
CATEGORIES = ("trending_reels", "bollywood_movie_scene", "dance", "action_hero_entry", "dialogue_reaction")
TIERS = ("production_candidate", "private_test")
RIGHTS = ("needs_source", "source_found_unverified", "rights_cleared", "restricted_private")
CHECK = ("not_run", "pass", "fail")
GPU = ("not_planned", "planned", "passed", "failed")
RELEASE = ("candidate", "approved_for_production", "rejected")
MAX_SECONDS = 10.0


class CatalogueError(Exception):
    def __init__(self, problems: List[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def rights_status(entry: dict) -> str:
    """Informational only (no gate): the recorded rights note, or 'unrecorded'."""
    r = entry.get("rights")
    return str(r.get("status", "unrecorded")) if isinstance(r, dict) else "unrecorded"


def load(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _req(d: dict, key: str, kind, problems: List[str], where: str, enum=None):
    v = d.get(key, None) if isinstance(d, dict) else None
    if not isinstance(v, kind) or isinstance(v, bool) and kind is not bool:
        problems.append("%s: %s missing or wrong type" % (where, key))
        return None
    if enum is not None and v not in enum:
        problems.append("%s: %s must be one of %s" % (where, key, ", ".join(map(str, enum))))
    return v


def structure_problems(entry: dict) -> List[str]:
    """Shape and consistency of ONE entry (no filesystem). Empty list = well-formed."""
    p: List[str] = []
    eid = entry.get("id") if isinstance(entry, dict) else None
    w = "entry %r" % (eid,)
    if not isinstance(eid, str) or not ID_RE.fullmatch(eid):
        return ["%s: id must match %s" % (w, ID_RE.pattern)]
    t = _req(entry, "title", str, p, w)
    if t is not None and not (t.strip() and len(t) <= 80):
        p.append("%s: title must be 1-80 characters" % w)
    d = _req(entry, "description", str, p, w)
    if d is not None and len(d) > 300:
        p.append("%s: description is longer than 300 characters" % w)
    _req(entry, "category", str, p, w, CATEGORIES)
    _req(entry, "tier", str, p, w, TIERS)
    faces = entry.get("faces")
    if faces not in (1, 2) or isinstance(faces, bool):
        p.append("%s: faces must be 1 or 2" % w)
    sl = entry.get("slot_labels")
    if faces == 2:
        if not (isinstance(sl, list) and len(sl) == 2 and all(isinstance(s, str) and s.strip() and len(s) <= 40 for s in sl) and sl[0] != sl[1]):
            p.append("%s: a two-person template needs two different slot_labels (max 40 characters each)" % w)
    elif sl is not None:
        p.append("%s: slot_labels only belong to a two-person template" % w)
    tg = entry.get("target")
    if not isinstance(tg, dict) or tg.get("width") not in (720, 1080) or tg.get("height") not in (1280, 1920) or tg["width"] * 16 != tg["height"] * 9:
        p.append("%s: target must be 9:16 at 720x1280 or 1080x1920" % w)
    elif tg.get("fps") != 30 or not isinstance(tg.get("max_duration_s"), (int, float)) or not (0 < tg["max_duration_s"] <= MAX_SECONDS):
        p.append("%s: target fps must be 30 and max_duration_s in (0, 10]" % w)
    sb = entry.get("sourcing_brief")
    if not isinstance(sb, dict) or not isinstance(sb.get("summary"), str) or not sb["summary"].strip():
        p.append("%s: sourcing_brief.summary is required" % w)
    r = entry.get("rights")
    if r is not None and not isinstance(r, dict):                  # informational note only: optional, free-form, never a gate
        p.append("%s: rights must be an object when present" % w)
    f = entry.get("file")
    if f is not None:
        if not isinstance(f, dict):
            p.append("%s: file must be null or an object" % w)
        else:
            if not isinstance(f.get("path"), str) or not f["path"] or os.path.isabs(f["path"]) or ".." in f["path"].replace("\\", "/").split("/"):
                p.append("%s: file.path must be relative without .." % w)
            if not isinstance(f.get("sha256"), str) or not SHA_RE.fullmatch(f["sha256"]):
                p.append("%s: file.sha256 must be 64 hex characters" % w)
            for k in ("frames", "width", "height"):
                if not isinstance(f.get(k), int) or isinstance(f.get(k), bool) or f[k] < 1:
                    p.append("%s: file.%s must be a positive integer" % (w, k))
            if not isinstance(f.get("fps"), (int, float)) or isinstance(f.get("fps"), bool) or f["fps"] <= 0:
                p.append("%s: file.fps must be positive" % w)
            if f.get("mask") not in ("box", "occlusion"):
                p.append("%s: file.mask must be box or occlusion" % w)
    v = entry.get("validation")
    if not isinstance(v, dict) or v.get("technical") not in CHECK or v.get("faces") not in CHECK or v.get("gpu") not in GPU:
        p.append("%s: validation.technical/faces must be one of %s and gpu one of %s" % (w, "/".join(CHECK), "/".join(GPU)))
    rel = entry.get("release")
    if not isinstance(rel, dict) or rel.get("status") not in RELEASE or not isinstance(rel.get("active"), bool):
        p.append("%s: release.status must be one of %s and release.active a boolean" % (w, ", ".join(RELEASE)))
    elif rel["active"] and rel["status"] != "approved_for_production":
        p.append("%s: release.active requires release.status approved_for_production" % w)
    return p


def release_blockers(entry: dict, files_root: Optional[str] = None) -> List[str]:
    """Every reason this entry may NOT be publicly active. Empty list = all gates pass (it is still the owner's switch release.active that turns it on)."""
    b: List[str] = []
    f = entry.get("file")
    if f is None:
        b.append("no source file yet")
    else:
        if f["width"] * 16 != f["height"] * 9 or f["width"] not in (720, 1080):
            b.append("file is %dx%d, not 9:16 at 720/1080 wide" % (f["width"], f["height"]))
        if abs(f["fps"] - 30) > 0.01:
            b.append("file is %s fps, not 30" % f["fps"])
        if f["frames"] / f["fps"] > MAX_SECONDS + 1e-9:
            b.append("file is longer than %g s" % MAX_SECONDS)
        if files_root is not None:
            try:
                full = os.path.join(files_root, *f["path"].replace("\\", "/").split("/"))
                if sha256_file(full) != f["sha256"]:
                    b.append("file hash differs from the recorded sha256")
            except OSError:
                b.append("file not found in the files root")
    v = entry["validation"]
    if v["technical"] != "pass":
        b.append("technical validation is %s" % v["technical"])
    if v["faces"] != "pass":
        b.append("face validation is %s" % v["faces"])
    if entry["release"]["status"] != "approved_for_production":
        b.append("release.status is %s" % entry["release"]["status"])
    elif not (entry["release"].get("approved_by") and entry["release"].get("approved_on")):
        b.append("approved_for_production without approved_by/approved_on")
    return b


def check_catalogue(doc: dict, files_root: Optional[str] = None) -> Dict[str, List[str]]:
    """Validate the whole document. Raises CatalogueError (nothing may be built) on a malformed entry, a duplicate id, or ANY switched-on entry that fails a release gate.
    Returns {id: blockers} for the entries that are not switched on (informational status)."""
    problems: List[str] = []
    if not isinstance(doc, dict) or doc.get("schema_version") != 1 or not isinstance(doc.get("templates"), list):
        raise CatalogueError(["catalogue must be an object with schema_version 1 and a templates list"])
    seen = set()
    status: Dict[str, List[str]] = {}
    for e in doc["templates"]:
        sp = structure_problems(e)
        problems += sp
        if sp:
            continue
        if e["id"] in seen:
            problems.append("duplicate id %s" % e["id"])
            continue
        seen.add(e["id"])
        blockers = release_blockers(e, files_root)
        if e["release"]["active"]:
            for x in blockers:
                problems.append("REFUSED %s: switched on (release.active) but %s" % (e["id"], x))
        else:
            status[e["id"]] = blockers
    if problems:
        raise CatalogueError(problems)
    return status
