#!/usr/bin/env python
"""Free, local preparation of the two PRIVATE test templates for the first real GPU test (RemotePodRunner). No Pod, no network, no photo, no GPU, no cost. Idempotent.
usage:  py -3.12 scripts/pod_templates_prepare.py          the two first-test templates -> out/pod_session/
        py -3.12 scripts/pod_templates_prepare.py --m3     the M3 close-up solo test template -> out/pod_m3/ (a SEPARATE private set: out/pod_session and its tests stay exactly as they are)

READS (never modified, hashes re-checked after copying):
  m3    templates/gate2a/M3_ironman_seg0.6-5.2_sq496_labelled.mp4 + worker/templates_gate2a.json   (--m3 only: the labelled square close-up, id m3_ironman_labelled; unlicensed third-party footage, private test)
  duo   templates/private_test/duo/duo_couch_talk_1.mp4 + templates_private_duo.json          (Session 1 material)
  solo  .worktrees/gpu-optimization/templates/prep/drishyam_solo_01/ (clip + registry_entry.draft.json)   (Session 2 worktree: read-only)
VALIDATES each template: SHA-256 equals the draft's; ffprobe facts (H.264, size, fps, frame count, no audio, <= 10 s) equal the draft's; the label region lies inside the frame; the worker's own
registry parser accepts the entry; the REAL label finalizer (ffmpeg, no cv2) accepts the clip with its label region (a template compared with itself must pass the label check and get its metadata).
WRITES only under out/pod_session/ (git-ignored): templates/ (copies), registry.json (the worker registry: the two real ids, active ONLY in this private copy), api_registry.json + api_catalog.json
(what the API loads for the real test; titles say "Private test"), worker.pod.env and api.pod.env (paths and loopback settings, NO secrets), PREPARE_REPORT.txt.
The repository's drafts stay inactive; the development catalog (web/data/dev, the mock templates) is untouched."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, REPO)
OUT = os.path.join(REPO, "out", "pod_session")
SOURCES = [
    {"id": "duo_couch_talk_1", "dir": os.path.join(REPO, "templates", "private_test", "duo"), "draft": "templates_private_duo.json",
     "catalog": {"title": "Private test: couch talk (two people)", "description": "Private technical test only (unlicensed footage). Two people: the left man and the right man.",
                 "slot_labels": ["Person on the left", "Person on the right"], "sort": 10}},
    {"id": "drishyam_solo_01", "dir": os.path.join(REPO, ".worktrees", "gpu-optimization", "templates", "prep", "drishyam_solo_01"), "draft": "registry_entry.draft.json",
     "catalog": {"title": "Private test: movie scene (one person)", "description": "Private technical test only (unlicensed footage). One person.", "sort": 20}},
]
# The M3 solo test set (--m3): ONE already prepared, labelled template of the private catalogue, written to its OWN folder so that out/pod_session (and the tests that read it) is unchanged.
M3_OUT = os.path.join(REPO, "out", "pod_m3")
M3_SOURCES = [
    {"id": "m3_ironman_labelled", "dir": os.path.join(REPO, "templates", "gate2a"), "draft": os.path.join(REPO, "worker", "templates_gate2a.json"),
     "catalog": {"title": "Private test: close-up scene (one person, square)", "description": "Private technical test only (unlicensed footage). One person, a square 496 x 496 close-up with the AI label baked in.", "sort": 5}},
]
RESTRICTED = ("third-party", "private technical test", "technical testing only")
PORT = int(os.environ.get("LOCAL_WORKER_PORT", "8899"))


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries", "stream=codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,nb_read_frames,pix_fmt", "-of", "json", path],
                       capture_output=True, text=True, timeout=120)
    streams = json.loads(r.stdout)["streams"]
    v = [s for s in streams if s["codec_type"] == "video"]
    return v[0], [s for s in streams if s["codec_type"] != "video"]


def fwd(p):
    return p.replace("\\", "/")


def validate(src, report):
    """Returns (entry, ok). Every line of the report states a fact that was measured here."""
    ok = True
    def check(name, good, detail=""):
        nonlocal ok
        ok &= bool(good)
        report.append("  %-5s %s%s" % ("PASS" if good else "FAIL", name, ("  " + detail) if detail else ""))
    draft = json.load(open(os.path.join(src["dir"], src["draft"]), encoding="utf-8"))
    entry = [e for e in draft["templates"] if e["id"] == src["id"]][0]
    path = os.path.join(src["dir"], entry["file"])
    report.append("%s  (%s)" % (src["id"], os.path.relpath(path, REPO).replace("\\", "/")))
    check("file exists", os.path.isfile(path), "%d bytes" % (os.path.getsize(path) if os.path.isfile(path) else 0))
    if not os.path.isfile(path):
        return entry, False
    got = sha256(path)
    check("SHA-256 equals the draft's", got == entry["sha256"], got[:16] + "...")
    v, others = probe(path)
    num, den = (int(x) for x in v["r_frame_rate"].split("/"))
    fps = num / den
    check("H.264, yuv420p", v["codec_name"] == "h264" and v["pix_fmt"] == "yuv420p", "%s %s" % (v["codec_name"], v["pix_fmt"]))
    check("size equals the draft's", (v["width"], v["height"]) == (entry["width"], entry["height"]), "%dx%d" % (v["width"], v["height"]))
    check("constant fps equals the draft's", abs(fps - float(entry["fps"])) < 1e-6 and v["r_frame_rate"] == v["avg_frame_rate"], v["r_frame_rate"])
    check("decoded frame count equals the draft's", int(v["nb_read_frames"]) == int(entry["frames"]), "%s frames" % v["nb_read_frames"])
    check("duration <= 10 s", int(v["nb_read_frames"]) / fps <= 10.0, "%.2f s" % (int(v["nb_read_frames"]) / fps))
    check("no audio stream", not others, "%d non-video stream(s)" % len(others))
    x, y, w, h = entry["label_region"]
    check("label_region is inside the frame", min(x, y) >= 0 and min(w, h) >= 1 and x + w <= entry["width"] and y + h <= entry["height"], "[x,y,w,h]=%s" % entry["label_region"])
    from worker.templates import TemplateRegistry
    try:
        reg = TemplateRegistry.from_document({"templates": [dict(entry, active=True)]}, src["dir"])
        t = reg.get(src["id"])
        check("the worker's registry parser accepts the entry", True, "faces=%d slots=%s" % (t.faces, "-" if not t.face_slots else len(t.face_slots)))
        check("the worker's hash check accepts the file", reg.verify(t) == reg.path(t))
    except Exception as exc:
        check("the worker's registry parser accepts the entry", False, type(exc).__name__ + ": " + str(exc)[:120]); return entry, False
    # the REAL label finalizer on the clip itself: a template compared with itself must pass the label-region check and receive its metadata (ffmpeg only; no cv2)
    from worker.provenance import LabelBakedFinalizer, ProvenanceSpec
    with tempfile.TemporaryDirectory() as td:
        dst = os.path.join(td, "final.mp4")
        try:
            prov = LabelBakedFinalizer(6.0).finalize(path, dst, ProvenanceSpec("a" * 24, src["id"], "2026-12-03T00:00:00Z", template_path=path, label_region=tuple(entry["label_region"])))
            check("real label finalizer: label region check and metadata", prov.ai_label_applied and prov.metadata_applied and os.path.getsize(dst) > 0, prov.detail[:80])
        except Exception as exc:
            check("real label finalizer: label region check and metadata", False, type(exc).__name__ + ": " + str(exc)[:100])
    return entry, ok


def main(argv=None):
    global OUT
    argv = sys.argv[1:] if argv is None else argv
    sources = SOURCES
    if "--m3" in argv:
        sources, OUT = M3_SOURCES, M3_OUT
    os.makedirs(os.path.join(OUT, "templates"), exist_ok=True)
    report = ["PREPARE REPORT %s  (local, free: no Pod, no network, no photo, no GPU)" % time.strftime("%Y-%m-%d %H:%M:%S"), ""]
    entries, all_ok = [], True
    for src in sources:
        entry, ok = validate(src, report)
        all_ok &= ok
        entries.append((src, entry, ok))
        report.append("")
    if not all_ok:
        report.append("RESULT: NOT PREPARED (see the FAIL lines); nothing was written except this report")
        open(os.path.join(OUT, "PREPARE_REPORT.txt"), "w", encoding="utf-8").write("\n".join(report) + "\n"); print("\n".join(report)); return 1
    reg_entries = []
    for src, entry, _ in entries:
        dst = os.path.join(OUT, "templates", entry["file"])
        if not (os.path.isfile(dst) and sha256(dst) == entry["sha256"]):
            shutil.copyfile(os.path.join(src["dir"], entry["file"]), dst)
        assert sha256(dst) == entry["sha256"], "copy verification failed"
        report.append("copied and re-hashed: %s/templates/%s  %s..." % (os.path.relpath(OUT, REPO).replace("\\", "/"), entry["file"], entry["sha256"][:16]))
        note = entry.get("note", "") or ""
        if not any(w in note.lower() for w in RESTRICTED):
            note = (note + " | " if note else "") + "Private technical test only (UNLICENSED third-party footage)."          # the restriction travels with every entry
        e = dict(entry, active=True, note=note)
        e.pop("_note", None)
        reg_entries.append(e)
    registry = {"_note": "PRIVATE registry copy for the %s. Third-party footage: private technical testing only; never list for users. Active ONLY in this copy." % ("M3 solo real GPU test" if OUT == M3_OUT else "first real GPU test"), "templates": reg_entries}
    for name in ("registry.json", "api_registry.json"):
        json.dump(registry, open(os.path.join(OUT, name), "w", encoding="utf-8"), indent=1)
    json.dump({"_note": "PRIVATE catalog for the first real GPU test (development only: the API's strict review withholds these third-party templates in production).",
               "templates": {s["id"]: s["catalog"] for s, _, _ in entries}}, open(os.path.join(OUT, "api_catalog.json"), "w", encoding="utf-8"), indent=1)
    storage, db = fwd(os.path.join(OUT, "storage")), fwd(os.path.join(OUT, "jobs.sqlite"))
    os.makedirs(os.path.join(OUT, "storage"), exist_ok=True); os.makedirs(os.path.join(OUT, "work"), exist_ok=True)
    open(os.path.join(OUT, "worker.pod.env"), "w", encoding="utf-8").write("\n".join([
        "STORE_BACKEND=sqlite", "JOBS_DB_PATH=" + db, "STORAGE_BACKEND=local", "LOCAL_STORAGE_DIR=" + storage, "TEMPLATES_JSON=" + fwd(os.path.join(OUT, "registry.json")),
        "TEMPLATES_ROOT=" + fwd(os.path.join(OUT, "templates")), "WORK_DIR=" + fwd(os.path.join(OUT, "work")), "COST_LOG=" + fwd(os.path.join(OUT, "cost_log.jsonl")),
        "JOB_TIMEOUT_S=300", "MODEL_MANIFEST_SHA=" + fwd(os.path.join(REPO, "infra_models", "facefusion-3.9.2", "MANIFEST.sha256")),
        "MODEL_MANIFEST_CRC=" + fwd(os.path.join(REPO, "infra_models", "facefusion-3.9.2", "MANIFEST.crc")), ""]))
    open(os.path.join(OUT, "api.pod.env"), "w", encoding="utf-8").write("\n".join([
        "# API overrides for the real GPU test (no secrets). Use:  npm run dev:real%s   (or npm run dev:chain -- --env ../%s/api.pod.env)" % (" -- --set m3" if OUT == M3_OUT else "", os.path.relpath(OUT, REPO).replace("\\", "/")),
        "API_STORE=sqlite", "JOBS_DB_PATH=" + db, "LOCAL_STORAGE_DIR=" + storage, "WORKER_NOTIFIER=local-http", "WORKER_NOTIFY_URL=http://127.0.0.1:%d/" % PORT,
        "TEMPLATE_REGISTRY_PATH=" + fwd(os.path.join(OUT, "api_registry.json")), "CATALOG_PATH=" + fwd(os.path.join(OUT, "api_catalog.json")), ""]))
    report += ["", "wrote: registry.json, api_registry.json, api_catalog.json, worker.pod.env, api.pod.env (all under %s/)" % os.path.relpath(OUT, REPO).replace("\\", "/"),
               "template ids: " + ", ".join(e["id"] for e in reg_entries),
               "RESULT: PREPARED (all checks passed). Nothing was started, uploaded or spent. The drafts in the repository and the Session 2 worktree are unchanged."]
    open(os.path.join(OUT, "PREPARE_REPORT.txt"), "w", encoding="utf-8").write("\n".join(report) + "\n")
    print("\n".join(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
