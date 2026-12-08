#!/usr/bin/env python
"""Free, local preparation of PRIVATE Pod-test templates from the dev admin (Template Admin) uploads. No Pod, no network, no photo, no GPU, no cost. Idempotent (rebuilds out/pod_admin/).

usage:  py -3.12 scripts/pod_templates_prepare_admin.py --ids a,b,c [--two-people x,y] [--admin-dir out/dev_admin] [--out out/pod_admin] [--keep-pod-session]

WHAT IT DOES (the same label baking as scripts/publish_template.py, WITHOUT the production rights gate: this set is for a private technical test on an owner-started Pod only)
  per id it REFUSES unless: the template is not hidden in the admin; the stored upload still has its recorded SHA-256; the face check passes for the number of people it is prepared as
  (the admin's own validation record when it is "pass" for exactly that file, or, for ids listed in --two-people, a fresh run of the same validator with --faces 2).
  Then it bakes the AI label (worker.prep_template.bake), and writes a worker registry + API registry/catalog + env files, like out/pod_session/.
  --two-people: the video really shows two people although the admin lists it as one-person; it is prepared as a TWO-person template (slot labels left/right) in THIS private set only. The admin record is not changed.
  --keep-pod-session (default on): the three templates already prepared in out/pod_session (couch talk, movie scene, cinematic) are copied in, hash-checked, so one Pod session can use all of them.
NOT a consent record: photos still have to be on the CLAUDE.md allowlist for every render. Everything here is marked private technical test, so the API's strict production review withholds it.
WRITES only under --out (default out/pod_admin/, git-ignored). The admin state, uploads and out/pod_session are never modified."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, REPO)
from worker import prep_template  # noqa: E402
from worker.templates import TemplateRegistry  # noqa: E402

LABEL_PNG = os.path.join(REPO, "worker", "assets", "ai_label.png")
PROBE = os.path.join(REPO, ".worktrees", "template-catalogue", "scripts", "catalogue_probe.py")      # read-only use
PROBE_PY = os.path.join(REPO, ".venv_identity", "Scripts", "python.exe")
POD_SESSION = os.path.join(REPO, "out", "pod_session")
NOTE = "Private technical test only (UNLICENSED footage; owner-started Pod; never list for users). Source file sha256 %s. AI label baked bottom-right."
DUO_LABELS = ["Person on the left", "Person on the right"]
WORDING_ID = "pod-test-v1"          # id of the two owner-approved statements shown to the uploader (frontend/.env VITE_CONSENT_AGE_TEXT / VITE_CONSENT_RIGHTS_TEXT)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path, doc):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")


def probe_faces(path, faces):
    """Runs the admin's own validator for `faces` people. Returns (technical, faces_result, first failing detail)."""
    py = PROBE_PY if os.path.exists(PROBE_PY) else sys.executable
    r = subprocess.run([py, "-I", PROBE, "--file", path, "--faces", str(faces), "--json"], capture_output=True, text=True, timeout=300)
    rep = json.loads(r.stdout)
    fc = rep.get("face_check", {})
    bad = [c["name"] + ": " + c["detail"] for c in fc.get("checks", []) if c["status"] != "pass"]
    return rep.get("technical"), fc.get("faces"), (bad[0] if bad else "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", required=True)
    ap.add_argument("--two-people", default="")
    ap.add_argument("--admin-dir", default=os.path.join(REPO, "out", "dev_admin"))
    ap.add_argument("--out", default=os.path.join(REPO, "out", "pod_admin"))
    ap.add_argument("--no-pod-session", action="store_true")
    a = ap.parse_args()
    ids = [x.strip() for x in a.ids.split(",") if x.strip()]
    two = {x.strip() for x in a.two_people.split(",") if x.strip()}
    state = read_json(os.path.join(a.admin_dir, "state.json"))
    lreg = {t["id"]: t for t in read_json(os.path.join(a.admin_dir, "local_api", "registry.json"))["templates"]}
    lcat = read_json(os.path.join(a.admin_dir, "local_api", "catalog.json"))["templates"]
    out = os.path.abspath(a.out)
    if os.path.exists(out):
        shutil.rmtree(out)                                                          # rebuilt from scratch every time (idempotent); only ever our own output folder
    os.makedirs(os.path.join(out, "templates"))
    reg, cat, results = [], {}, {}
    for tid in ids:
        try:
            e = (state.get("entries") or {}).get(tid)
            if tid in (state.get("deleted") or []):
                raise ValueError("hidden (deleted) in the admin")
            if not e or not e.get("upload"):
                raise ValueError("no uploaded video")
            sha = e["upload"]["sha256"]
            src = os.path.join(a.admin_dir, "uploads", tid, sha + ".mp4")
            if not os.path.isfile(src) or sha256_file(src) != sha:
                raise ValueError("stored file missing or its hash changed")
            lr, lc = lreg.get(tid), lcat.get(tid)
            if not lr or not lc:
                raise ValueError("not in the admin's local list")
            faces = 2 if tid in two else int(lr["faces"])
            if tid in two:
                tech, fres, why = probe_faces(src, 2)
                if tech != "pass" or fres != "pass":
                    raise ValueError("face check as two people did not pass (%s %s %s)" % (tech, fres, why))
            else:
                v = e.get("validation") or {}
                if v.get("status") != "pass" or v.get("sha256") != sha:
                    raise ValueError("validation is not 'pass' for exactly this file")
            tmp = os.path.join(out, "templates", "_bake_" + tid + ".mp4")
            b = prep_template.bake(src, tmp, LABEL_PNG, 0.35, 0.03)
            final = "%s_labelled.mp4" % tid
            os.replace(tmp, os.path.join(out, "templates", final))
            fps = float(lr.get("fps") or e["upload"].get("facts", {}).get("fps") or 0)
            reg.append({"id": tid, "file": final, "sha256": b["sha256"], "frames": b["frames"], "fps": fps, "width": b["width"], "height": b["height"], "mask": "box",
                        "faces": faces, "label_region": b["label_region"], "active": True, "note": NOTE % sha[:16]})
            title = str(lc["title"]).strip()[:60]
            c = {"title": "Private test: %s%s" % (title, " (two people)" if faces == 2 else ""),
                 "description": "Private technical test only (unlicensed footage). %s" % ("Two people: the left person and the right person." if faces == 2 else "One person."), "sort": lc.get("sort", 1000)}
            if faces == 2:
                c["slot_labels"] = DUO_LABELS
            cat[tid] = c
            results[tid] = "built (%d person%s)" % (faces, "" if faces == 1 else "s")
        except Exception as exc:                                                    # one bad template never stops the others
            results[tid] = "SKIPPED: " + str(exc)[:200]
    if not a.no_pod_session and os.path.isdir(POD_SESSION):
        pr = read_json(os.path.join(POD_SESSION, "registry.json"))["templates"]
        pc = read_json(os.path.join(POD_SESSION, "api_catalog.json"))["templates"]
        for t in pr:
            if t["id"] in cat or t["id"] not in pc:
                continue
            f = os.path.join(POD_SESSION, "templates", t["file"])
            if os.path.isfile(f) and sha256_file(f) == t["sha256"]:
                shutil.copy2(f, os.path.join(out, "templates", t["file"]))
                reg.append(t); cat[t["id"]] = pc[t["id"]]; results[t["id"]] = "copied from out/pod_session"
            else:
                results[t["id"]] = "SKIPPED: file missing or hash differs in out/pod_session"
    reg.sort(key=lambda t: t["id"])
    write_json(os.path.join(out, "registry.json"), {"_note": "PRIVATE registry for owner-started Pod tests. Third-party or generated footage: private technical testing only; never list for users.", "templates": reg})
    shutil.copyfile(os.path.join(out, "registry.json"), os.path.join(out, "api_registry.json"))
    write_json(os.path.join(out, "api_catalog.json"), {"_note": "PRIVATE catalog (development only: the API's strict review withholds these in production).", "templates": {k: cat[k] for k in sorted(cat)}})
    for name in ("api.pod.env", "worker.pod.env"):                                  # same settings as the proven set, pointed at this folder
        p = os.path.join(POD_SESSION, name)
        if os.path.isfile(p):
            txt = open(p, encoding="utf-8").read().replace("out/pod_session", "out/pod_admin")
            extra = {"api.pod.env": "CONSENT_WORDING_VERSION=%s\n" % WORDING_ID, "worker.pod.env": "CONSENT_WORDING_VERSIONS=%s\n" % WORDING_ID}[name]
            txt = txt.rstrip("\n") + "\n# DECLARATION MODE (owner decision 2026-12-08): the uploader's stored declarations (18+ AND own photo / permission) replace the owner allowlist for this test.\n" + extra
            open(os.path.join(out, name), "w", encoding="utf-8", newline="\n").write(txt)
    for d in ("storage", "work"):
        os.makedirs(os.path.join(out, d), exist_ok=True)
    TemplateRegistry.load(os.path.join(out, "registry.json"), os.path.join(out, "templates"))      # the worker's own parser must accept the whole set
    lines = ["PREPARE REPORT (out/pod_admin): %d templates, worker parser OK" % len(reg)] + ["  %-32s %s" % (k, v) for k, v in results.items()]
    open(os.path.join(out, "PREPARE_REPORT.txt"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
