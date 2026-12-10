#!/usr/bin/env python
"""Publish dev-admin templates for production: build a bundle (free, offline), then optionally upload it to the R2 bucket (owner-approved, explicit).

WHY: the Template Admin (frontend/devadmin.ts) is development-only. It stores an uploaded video under out/dev_admin/uploads/<id>/<sha256>.mp4 and lists it in a LOCAL registry/catalog
pair (out/dev_admin/local_api/). Nothing there reaches the API catalogue of a deployment or the Serverless worker: the worker reads templates/registry.json and templates/<file>.mp4 from the
bucket (worker/template_sync.py, TEMPLATES_SOURCE=storage), and the admin's local entry cannot be used as it is (nested file path, no baked AI label, which the worker's label-baked finalizer needs).

WHAT `build` DOES (no network, no credentials; writes only under --out, never into out/dev_admin):
  per id it REFUSES unless: the stored upload still has the recorded SHA-256; validation status is "pass" for exactly that SHA;
  the template is at most 10 s. (Owner decision 2026-12-09: template rights are NOT a publishing gate; the rights status is only copied into the registry note.) Then it bakes the AI label into the video (worker/prep_template.py: one H.264 encode), names the file <id>-<12 hex of the baked sha>.mp4, and writes
    <out>/templates/registry.json     worker registry (uploaded to the bucket as templates/registry.json)
    <out>/templates/<file>.mp4        the labelled videos (uploaded as templates/<file>.mp4)
    <out>/api/registry.json           BYTE-IDENTICAL copy of the registry: the API reads the same file the worker reads, so ids, faces and SHA-256 cannot disagree
    <out>/api/catalog.json            display data (title, description, slot labels, order, preview_url) the API lists
    <out>/previews/<id>-<12 hex>.jpg  one still picture per template, taken from the LABELLED video (so the AI label shows); with --preview-base-url the catalog gets
                                      preview_url = <base>/previews/<file> (https only), which the API's production mode needs. The previews folder is uploaded by `apply`
                                      under the key prefix previews/ ; making that prefix publicly readable (CDN or public folder) is a bucket setting, not done here.
    <out>/PUBLISH_MANIFEST.json       ids, hashes and TEMPLATES_REGISTRY_SHA256 (the pin for the worker endpoint)
  and verifies the bundle offline exactly as the worker would (registry loads, every hash matches, template_sync from a folder that mimics the bucket).
  --base-dir <earlier bundle> keeps the templates published earlier (bundles are cumulative: the registry in the bucket is replaced as a whole).

WHAT `apply` DOES (the ONLY step that touches the network; run it only after the owner approved the upload): checks the bundle again, refuses a bucket name that is not --confirm-bucket,
refuses to drop an id that is in the bucket's current registry (unless --allow-removal), uploads videos first and the registry LAST (a registry never points at a missing file), reads the registry
back and compares its hash. Credentials come from the environment (S3_ENDPOINT, S3_BUCKET, S3_ACCESS_KEY_ID, S3_SECRET_ACCESS_KEY), never from a file in the repository.

usage:
  py -3.12 scripts/publish_template.py build  --ids id1,id2 [--admin-dir out/dev_admin] [--out out/publish/<stamp>] [--base-dir DIR] [--mask box|occlusion] [--preview-base-url https://cdn.example.com]
  py -3.12 scripts/publish_template.py verify --bundle DIR
  py -3.12 scripts/publish_template.py apply  --bundle DIR --confirm-bucket NAME [--allow-removal]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from worker import prep_template  # noqa: E402
from worker.config import Limits  # noqa: E402
from worker.storage import LocalStorage, StorageNotFound  # noqa: E402
from worker.template_sync import FILE_NAME_RE, REGISTRY_KEY, sync_templates  # noqa: E402
from worker.templates import TemplateRegistry  # noqa: E402

ID_RE = re.compile(r"^[a-z0-9_]+$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
RESTRICTED = re.compile(r"third.?party|private technical test|technical testing only|not for (public|commercial)|never public", re.I)   # web/lib/catalog_review.ts
LABEL_PNG = os.path.join(REPO, "worker", "assets", "ai_label.png")
PREVIEW_DIR = "previews"
PREVIEW_NAME_RE = re.compile(r"^[a-z0-9_]+-[0-9a-f]{12}\.jpg$")
PREVIEW_BASE_RE = re.compile(r"^https://[A-Za-z0-9.-]+(:\d+)?(/[A-Za-z0-9._~/-]*)?$")


class Refused(Exception):
    pass


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path: str):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path: str, doc) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, indent=2, sort_keys=False)
        fh.write("\n")


# ---------------------------------------------------------------- gate for one admin template
def check_preview_base(url: Optional[str]) -> Optional[str]:
    """None, or an https base address without a query or a trailing slash (the API refuses any preview_url that is not https)."""
    if url is None:
        return None
    u = url.strip().rstrip("/")
    if not PREVIEW_BASE_RE.match(u):
        raise SystemExit("--preview-base-url must be an https address without a query, for example https://cdn.example.com/templates")
    return u


def make_preview(video: str, dest: str, seconds: float) -> None:
    """One JPEG still (540 px wide) from the labelled video, about a third of the way in (at most 1 s). Raises RuntimeError if ffmpeg cannot make it."""
    at = max(0.0, min(1.0, seconds / 3.0))
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "%.2f" % at, "-i", video, "-frames:v", "1", "-vf", "scale=540:-2", "-q:v", "4", dest],
                       capture_output=True, text=True, timeout=120)
    if r.returncode != 0 or not os.path.exists(dest) or os.path.getsize(dest) < 500:
        raise RuntimeError("preview picture could not be made: " + (r.stderr or "")[-160:])


def check_admin_entry(admin_dir: str, tid: str, state: dict, local_registry: dict, local_catalog: dict) -> Tuple[str, dict, dict, dict]:
    """(source path, state entry, local registry entry, local catalog entry) or Refused with the exact reason."""
    if not ID_RE.match(tid):
        raise Refused("invalid id")
    e = (state.get("entries") or {}).get(tid)
    if tid in (state.get("deleted") or []):
        raise Refused("hidden (deleted) in the admin")
    if not e or not e.get("upload"):
        raise Refused("no uploaded video in the admin")
    sha = e["upload"].get("sha256", "")
    path = os.path.join(admin_dir, "uploads", tid, sha + ".mp4")
    if not SHA_RE.match(sha) or not os.path.isfile(path):
        raise Refused("the stored upload file is missing")
    if sha256_file(path) != sha:
        raise Refused("the stored upload no longer matches its recorded SHA-256")
    v = e.get("validation") or {}
    if v.get("status") != "pass" or v.get("sha256") != sha:
        raise Refused("validation is not 'pass' for exactly this file (run the validation in the admin)")
    # Owner decision 2026-12-09: template rights / licence status is not a publishing gate (docs/DECISIONS.md). Consent and 18+ rules for the people in the photos are unaffected.
    lr = next((x for x in local_registry.get("templates", []) if x.get("id") == tid), None)
    lc = (local_catalog.get("templates") or {}).get(tid)
    if not lr or not lc:
        raise Refused("not listed in the admin's local API pair (open the admin once so it regenerates)")
    if lr.get("faces") not in (1, 2):
        raise Refused("faces must be 1 or 2")
    if not str(lc.get("title", "")).strip():
        raise Refused("no title")
    return path, e, lr, lc


def clean_description(text: str) -> str:
    return re.sub(r"\s*\(local demo\)\s*$", "", text or "").strip()


# ---------------------------------------------------------------- bundle build / verify
def build(ids: List[str], admin_dir: str, out: str, base_dir: Optional[str], mask: str, label_png: str = LABEL_PNG, preview_base_url: Optional[str] = None) -> Dict:
    preview_base_url = check_preview_base(preview_base_url)
    if mask not in ("box", "occlusion"):
        raise SystemExit("--mask must be box or occlusion")
    if os.path.exists(out) and os.listdir(out):
        raise SystemExit("refusing to write into a non-empty folder: " + out)
    state = read_json(os.path.join(admin_dir, "state.json"))
    lreg = read_json(os.path.join(admin_dir, "local_api", "registry.json"))
    lcat = read_json(os.path.join(admin_dir, "local_api", "catalog.json"))
    reg: List[dict] = []; cat: Dict[str, dict] = {}
    os.makedirs(os.path.join(out, "templates"), exist_ok=True)
    if base_dir:
        breg = read_json(os.path.join(base_dir, "templates", "registry.json")); bcat = read_json(os.path.join(base_dir, "api", "catalog.json"))
        for t in breg["templates"]:
            if t["id"] in ids:
                continue                                                       # re-published below
            shutil.copy2(os.path.join(base_dir, "templates", t["file"]), os.path.join(out, "templates", t["file"]))
            reg.append(t)
            if t["id"] in bcat["templates"]:
                cat[t["id"]] = bcat["templates"][t["id"]]
    results: Dict[str, str] = {}
    limits = Limits()
    for tid in ids:
        try:
            src, entry, lr, lc = check_admin_entry(admin_dir, tid, state, lreg, lcat)
            facts = entry["upload"].get("facts") or {}
            fps = float(lr.get("fps") or facts.get("fps") or 0)
            if not fps or float(lr.get("frames", 0)) / fps > limits.max_template_seconds + 0.0001:
                raise Refused("longer than %.0f s (or unreadable facts)" % limits.max_template_seconds)
            tmp = os.path.join(out, "templates", "_bake_" + tid + ".mp4")
            baked = prep_template.bake(src, tmp, label_png, 0.35, 0.03)
            final = "%s-%s.mp4" % (tid, baked["sha256"][:12])
            if not FILE_NAME_RE.match(final):
                raise Refused("derived file name is not valid")
            os.replace(tmp, os.path.join(out, "templates", final))
            note = "Published by scripts/publish_template.py. Source file sha256 %s; rights status: %s (owner decision 2026-12-09: not a gate)." % (
                entry["upload"]["sha256"][:16], str((entry.get("rights") or {}).get("status") or "not recorded")[:30])
            if RESTRICTED.search(note):
                raise Refused("the recorded rights status contains a restricted-footage phrase; fix the review record")
            reg.append({"id": tid, "file": final, "sha256": baked["sha256"], "frames": baked["frames"], "fps": fps, "width": baked["width"], "height": baked["height"],
                        "mask": mask, "faces": int(lr["faces"]), "active": True, "label_region": baked["label_region"], "source_sha256": entry["upload"]["sha256"], "note": note})
            c = {"title": str(lc["title"])[:80], "description": clean_description(str(lc.get("description", "")))[:300], "sort": lc.get("sort", 1000)}
            if lr["faces"] == 2:
                c["slot_labels"] = lc.get("slot_labels") or ["Person on the left", "Person on the right"]
            cat[tid] = c
            results[tid] = "built " + final
        except Refused as exc:
            results[tid] = "REFUSED: " + str(exc)
        except (RuntimeError, FileExistsError, ValueError) as exc:
            results[tid] = "FAILED: " + str(exc)[:200]
        finally:
            leftover = os.path.join(out, "templates", "_bake_" + tid + ".mp4")
            if os.path.exists(leftover):
                os.remove(leftover)
    reg.sort(key=lambda t: t["id"])
    previews: Dict[str, str] = {}; preview_errors: Dict[str, str] = {}
    for t in reg:                                                              # a still of every published template (earlier ones too), from the labelled file
        name = "%s-%s.jpg" % (t["id"], t["sha256"][:12])
        try:
            os.makedirs(os.path.join(out, PREVIEW_DIR), exist_ok=True)
            make_preview(os.path.join(out, "templates", t["file"]), os.path.join(out, PREVIEW_DIR, name), float(t["frames"]) / float(t["fps"]))
            previews[t["id"]] = name
            if preview_base_url and t["id"] in cat:
                cat[t["id"]]["preview_url"] = "%s/%s/%s" % (preview_base_url, PREVIEW_DIR, name)
        except (RuntimeError, OSError, ValueError, ZeroDivisionError, subprocess.TimeoutExpired) as exc:
            preview_errors[t["id"]] = str(exc)[:160]
            cat.get(t["id"], {}).pop("preview_url", None)                      # never point at a picture that does not exist
    doc = {"_note": "Production registry published by scripts/publish_template.py.", "templates": reg}
    write_json(os.path.join(out, "templates", "registry.json"), doc)
    os.makedirs(os.path.join(out, "api"), exist_ok=True)
    shutil.copyfile(os.path.join(out, "templates", "registry.json"), os.path.join(out, "api", "registry.json"))
    write_json(os.path.join(out, "api", "catalog.json"), {"_note": "Production catalog published by scripts/publish_template.py.", "templates": {k: cat[k] for k in sorted(cat)}})
    reg_sha = sha256_file(os.path.join(out, "templates", "registry.json"))
    manifest = {"created": datetime.now(timezone.utc).isoformat(timespec="seconds"), "templates_registry_sha256": reg_sha,
                "templates": [{"id": t["id"], "file": t["file"], "sha256": t["sha256"], "faces": t["faces"]} for t in reg], "results": results,
                "preview_base_url": preview_base_url, "previews": previews, "preview_errors": preview_errors}
    write_json(os.path.join(out, "PUBLISH_MANIFEST.json"), manifest)
    if reg:
        verify(out)
    return manifest


def verify(bundle: str) -> str:
    """Offline check of a bundle the way the worker and the API will read it. Returns the registry SHA-256 (the TEMPLATES_REGISTRY_SHA256 pin)."""
    rp, ap = os.path.join(bundle, "templates", "registry.json"), os.path.join(bundle, "api", "registry.json")
    with open(rp, "rb") as a, open(ap, "rb") as b:
        if a.read() != b.read():
            raise Refused("api/registry.json differs from templates/registry.json (the API and the worker would disagree)")
    reg = TemplateRegistry.load(rp, os.path.join(bundle, "templates"))               # same parser as the worker: ids, numbers, faces, label region, duration
    cat = read_json(os.path.join(bundle, "api", "catalog.json"))["templates"]
    doc = read_json(rp)["templates"]
    if sorted(cat) != sorted(t["id"] for t in doc):
        raise Refused("the catalog and the registry list different ids")
    for t in doc:
        if not t.get("label_region"):
            raise Refused("%s has no baked AI label region (the worker would fail it at render)" % t["id"])
        if t["faces"] == 2 and not (isinstance(cat[t["id"]].get("slot_labels"), list) and len(set(cat[t["id"]]["slot_labels"])) == 2):
            raise Refused("%s: a two-person template needs two different slot labels" % t["id"])
        if RESTRICTED.search(t.get("note", "")):
            raise Refused("%s: the note marks restricted footage" % t["id"])
        if sha256_file(os.path.join(bundle, "templates", t["file"])) != t["sha256"]:
            raise Refused("%s: file does not match the registry SHA-256" % t["id"])
    for tid, c in cat.items():                                                     # a preview_url must be https and point at a real JPEG of THIS template inside the bundle
        pu = c.get("preview_url")
        if pu is None:
            continue
        name = str(pu).rsplit("/", 1)[-1]
        if not str(pu).startswith("https://") or not PREVIEW_NAME_RE.match(name) or not name.startswith(tid + "-"):
            raise Refused("%s: preview_url must be an https address ending in %s-<12 hex>.jpg" % (tid, tid))
        pth = os.path.join(bundle, PREVIEW_DIR, name)
        if not os.path.isfile(pth):
            raise Refused("%s: the preview picture %s is missing from the bundle" % (tid, name))
        with open(pth, "rb") as fh:
            if fh.read(3) != b"\xff\xd8\xff":
                raise Refused("%s: the preview picture is not a JPEG" % tid)
    reg_sha = sha256_file(rp)
    mirror = tempfile.mkdtemp(prefix="pubverify_")                                 # a folder that mimics the bucket: the worker's real start-up sync runs against it
    try:
        st = LocalStorage(os.path.join(mirror, "bucket"))
        for name in os.listdir(os.path.join(bundle, "templates")):
            st.put_file("templates/" + name, os.path.join(bundle, "templates", name))
        res = sync_templates(st, os.path.join(mirror, "cache"), registry_sha256=reg_sha)
        if res.unavailable or len(res.downloaded) != len(doc):
            raise Refused("worker start-up sync would exclude: %s" % res.unavailable)
    finally:
        shutil.rmtree(mirror, ignore_errors=True)
    return reg_sha


def apply(bundle: str, confirm_bucket: str, allow_removal: bool, env=os.environ) -> str:
    reg_sha = verify(bundle)
    from worker.storage_s3 import S3Storage
    if env.get("S3_BUCKET") != confirm_bucket:
        raise Refused("S3_BUCKET in the environment is not the bucket named in --confirm-bucket")
    s3 = S3Storage.from_env(env)
    doc = read_json(os.path.join(bundle, "templates", "registry.json"))["templates"]
    tmp = tempfile.mkdtemp(prefix="pubcur_")
    try:
        cur = os.path.join(tmp, "registry.json")
        try:
            s3.get_file(REGISTRY_KEY, cur)
            have = {t["id"] for t in read_json(cur)["templates"]}
        except StorageNotFound:
            have = set()
        dropped = sorted(have - {t["id"] for t in doc})
        if dropped and not allow_removal:
            raise Refused("the bucket's registry has ids this bundle lacks (%s): rebuild with --base-dir or pass --allow-removal" % ", ".join(dropped))
        for t in doc:
            s3.put_file("templates/" + t["file"], os.path.join(bundle, "templates", t["file"]))
        pdir = os.path.join(bundle, PREVIEW_DIR)
        for name in (sorted(os.listdir(pdir)) if os.path.isdir(pdir) else []):                # still pictures next to the videos, before the registry
            if PREVIEW_NAME_RE.match(name):
                s3.put_file("%s/%s" % (PREVIEW_DIR, name), os.path.join(pdir, name))
        s3.put_file(REGISTRY_KEY, os.path.join(bundle, "templates", "registry.json"))        # LAST
        back = os.path.join(tmp, "back.json")
        s3.get_file(REGISTRY_KEY, back)
        if sha256_file(back) != reg_sha:
            raise Refused("the registry read back from the bucket differs from the bundle")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return reg_sha


def main(argv) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    b = sp.add_parser("build"); b.add_argument("--ids", required=True); b.add_argument("--admin-dir", default=os.path.join(REPO, "out", "dev_admin"))
    b.add_argument("--out"); b.add_argument("--base-dir"); b.add_argument("--mask", default="box"); b.add_argument("--preview-base-url")
    v = sp.add_parser("verify"); v.add_argument("--bundle", required=True)
    a = sp.add_parser("apply"); a.add_argument("--bundle", required=True); a.add_argument("--confirm-bucket", required=True); a.add_argument("--allow-removal", action="store_true")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "build":
            out = args.out or os.path.join(REPO, "out", "publish", datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
            m = build([x.strip() for x in args.ids.split(",") if x.strip()], args.admin_dir, out, args.base_dir, args.mask, preview_base_url=args.preview_base_url)
            for k, r in m["results"].items():
                print("%-32s %s" % (k, r))
            if not m["templates"]:
                print("nothing publishable: no bundle content"); return 1
            print("previews: %d made%s%s" % (len(m["previews"]), "" if m["preview_base_url"] else " (no --preview-base-url: the catalog has no preview_url yet)",
                  "; FAILED for: " + ", ".join(sorted(m["preview_errors"])) if m["preview_errors"] else ""))
            print("bundle: %s\nTEMPLATES_REGISTRY_SHA256=%s" % (out, m["templates_registry_sha256"]))
            return 0 if all(r.startswith("built") for r in m["results"].values()) else 2
        if args.cmd == "verify":
            print("OK TEMPLATES_REGISTRY_SHA256=" + verify(args.bundle)); return 0
        print("uploaded; registry verified in the bucket. TEMPLATES_REGISTRY_SHA256=" + apply(args.bundle, args.confirm_bucket, args.allow_removal)); return 0
    except Refused as exc:
        print("REFUSED: %s" % exc); return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
