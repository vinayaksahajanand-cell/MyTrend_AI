#!/usr/bin/env python3
"""Put the templates that PASSED validation in the local dev admin onto a deployed server, through that server's owner-only production admin API.

For each template: POST /v1/admin/templates (the ORIGINAL source video, title, description, people, slot labels, category) and, with --publish,
POST /v1/admin/templates/<id>/publish (the server bakes the AI label, updates its registry and catalog, uploads to its bucket).

SAFE BY DEFAULT: without --apply nothing is sent anywhere; it prints the plan (what would be uploaded and what is skipped, and why).
With --apply it uploads. The owner token is read from the environment variable ADMIN_OWNER_TOKEN only (never from an argument, never printed).
Idempotent: an id that is already staged on the server is skipped; with --publish it is published again only if you pass --republish.

usage:
  py -3.12 scripts/push_templates_to_admin.py --base-url http://HOST[:PORT]                       # dry run: the plan only
  $env:ADMIN_OWNER_TOKEN="..." ; py -3.12 scripts/push_templates_to_admin.py --base-url http://HOST --apply [--publish] [--ids a,b] [--admin-dir out/dev_admin]

Needs only the Python standard library. Uploading sends the source videos to the server you name: run it only with the owner's approval for that server.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
import uuid
from typing import Dict, List, Optional, Tuple

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
MAX_SECONDS = 10.0
CATEGORY_BY_PREFIX = {"rk": "romance_kissing", "dn": "dance", "ah": "action", "dr": "drama", "bw": "festival"}   # everything else: general
LOCAL_DEMO = re.compile(r"\s*\(local demo\)\s*$", re.I)


def read_json(path: str):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def plan(admin_dir: str, only: Optional[List[str]] = None) -> Tuple[List[dict], Dict[str, str]]:
    """(uploads, skipped): every template with validation 'pass', a local registry entry, a catalog entry, <= 10 s, and its stored source file still on disk."""
    state = read_json(os.path.join(admin_dir, "state.json"))
    reg = {t["id"]: t for t in (lambda r: r["templates"] if isinstance(r, dict) else r)(read_json(os.path.join(admin_dir, "local_api", "registry.json")))}
    cat = read_json(os.path.join(admin_dir, "local_api", "catalog.json")).get("templates", {})
    uploads: List[dict] = []; skipped: Dict[str, str] = {}
    for tid, e in sorted(state.get("entries", {}).items()):
        if only is not None and tid not in only:
            continue
        v = e.get("validation") or {}
        if (v.get("status") if isinstance(v, dict) else v) != "pass":
            skipped[tid] = "validation is not pass"; continue
        r, c = reg.get(tid), cat.get(tid)
        if not r or not c:
            skipped[tid] = "not in the local registry/catalog (add it in the dev admin first)"; continue
        fps = float(r.get("fps") or 0)
        if not fps or float(r.get("frames", 0)) / fps > MAX_SECONDS + 0.0001:
            skipped[tid] = "longer than %.0f s" % MAX_SECONDS; continue
        sha = (e.get("upload") or {}).get("sha256", "")
        src = os.path.join(admin_dir, "uploads", tid, sha + ".mp4")
        if not sha or not os.path.isfile(src):
            skipped[tid] = "stored source file is missing"; continue
        faces = int(r.get("faces") or 1)
        up = {"id": tid, "path": src, "faces": faces, "title": str(c.get("title", tid))[:80], "description": LOCAL_DEMO.sub("", str(c.get("description", "")))[:300],
              "category": CATEGORY_BY_PREFIX.get(tid.split("_", 1)[0], "general"), "bytes": os.path.getsize(src)}
        if faces == 2:
            labels = c.get("slot_labels") or ["Person on the left", "Person on the right"]
            up["slot_labels"] = [str(labels[0])[:40], str(labels[1])[:40]]
        uploads.append(up)
    for tid in (only or []):
        if tid not in state.get("entries", {}):
            skipped[tid] = "unknown id"
    return uploads, skipped


def multipart(fields: Dict[str, str], file_field: str, file_path: str) -> Tuple[bytes, str]:
    b = uuid.uuid4().hex
    out = []
    for k, v in fields.items():
        out.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (b, k, v)).encode("utf-8"))
    with open(file_path, "rb") as fh:
        data = fh.read()
    out.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\nContent-Type: video/mp4\r\n\r\n" % (b, file_field, os.path.basename(file_path))).encode("utf-8"))
    out.append(data); out.append(("\r\n--%s--\r\n" % b).encode("utf-8"))
    return b"".join(out), "multipart/form-data; boundary=" + b


def call(method: str, url: str, token: str, body: Optional[bytes] = None, ctype: Optional[str] = None, timeout: int = 600) -> Tuple[int, dict]:
    h = {"Authorization": "Bearer " + token}
    if ctype:
        h["Content-Type"] = ctype
    req = urllib.request.Request(url, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read(); return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, {"error": {"message": raw[:200].decode("utf-8", "replace")}}


def err_text(body: dict) -> str:
    return str((body.get("error") or {}).get("message") or body)[:160]


def run(base: str, token: str, uploads: List[dict], publish: bool, republish: bool, out=print) -> int:
    base = base.rstrip("/")
    st, body = call("GET", base + "/v1/admin/templates", token)
    if st != 200:
        out("cannot list the server's staged templates (HTTP %d: %s). 401 = wrong token, 404 = the admin is not enabled on that server." % (st, err_text(body))); return 2
    have = {t["id"]: t for t in body.get("templates", [])}
    failed = 0
    for u in uploads:
        tid = u["id"]
        if tid in have:
            out("%-30s already staged on the server" % tid)
        else:
            fields = {"title": u["title"], "faces": str(u["faces"]), "category": u["category"], "id": tid}
            if u["description"]:
                fields["description"] = u["description"]
            if u["faces"] == 2:
                fields["slot_label_1"], fields["slot_label_2"] = u["slot_labels"]
            data, ct = multipart(fields, "video", u["path"])
            st, body = call("POST", base + "/v1/admin/templates", token, data, ct)
            if st not in (200, 201):
                out("%-30s UPLOAD FAILED (HTTP %d: %s)" % (tid, st, err_text(body))); failed += 1; continue
            out("%-30s staged" % tid)
        if publish and (republish or not (have.get(tid) or {}).get("published")):
            st, body = call("POST", "%s/v1/admin/templates/%s/publish" % (base, tid), token, b"", None)
            if st not in (200, 201):
                out("%-30s PUBLISH FAILED (HTTP %d: %s)" % (tid, st, err_text(body))); failed += 1; continue
            pub = body.get("publish") or {}
            out("%-30s published%s" % (tid, "" if pub.get("uploaded", True) else " (prepared, NOT uploaded: the server has no S3_* settings)"))
            if pub.get("registry_sha256"):
                out("%-30s registry pin now %s" % ("", pub["registry_sha256"]))
    return 1 if failed else 0


def main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", required=True); ap.add_argument("--admin-dir", default=os.path.join(REPO, "out", "dev_admin"))
    ap.add_argument("--ids"); ap.add_argument("--apply", action="store_true"); ap.add_argument("--publish", action="store_true"); ap.add_argument("--republish", action="store_true")
    a = ap.parse_args(argv)
    if not re.match(r"^https?://[A-Za-z0-9.\-]+(:\d+)?/?$", a.base_url):
        print("--base-url must look like http://HOST[:PORT] or https://HOST"); return 2
    only = [x.strip() for x in a.ids.split(",") if x.strip()] if a.ids else None
    uploads, skipped = plan(a.admin_dir, only)
    mb = sum(u["bytes"] for u in uploads) / 1048576
    print("PLAN for %s: %d template(s), %.1f MB%s" % (a.base_url, len(uploads), mb, "" if a.apply else "   (DRY RUN: nothing is sent; add --apply to upload)"))
    for u in uploads:
        print("  %-30s %d person(s)  %-16s %5.1f MB  %s" % (u["id"], u["faces"], u["category"], u["bytes"] / 1048576, u["title"]))
    for tid, why in skipped.items():
        print("  skipped %-24s %s" % (tid, why))
    if a.base_url.startswith("http://"):
        print("WARNING: plain http: the owner token and the videos travel unencrypted. Use https when the server has it.")
    if not a.apply:
        return 0
    token = os.environ.get("ADMIN_OWNER_TOKEN", "").strip()
    if not token:
        print("set ADMIN_OWNER_TOKEN in your environment first (the owner token of that server); it is never taken from an argument."); return 2
    return run(a.base_url, token, uploads, a.publish, a.republish)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
