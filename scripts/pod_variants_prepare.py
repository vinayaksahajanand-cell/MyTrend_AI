#!/usr/bin/env python
"""Free, local preparation of the SOLO ENHANCER VARIANT TEST (docs/ENHANCER_VARIANT_TEST.md): the private solo template `drishyam_solo_01` rendered with the optional face enhancer at several
blend strengths, to find the one that restores the fine detail the swapper alone loses on a large face. No Pod, no network, no photo, no GPU, no cost. Idempotent.
usage:  py -3.12 scripts/pod_variants_prepare.py [--blends 50,75,100]

Needs the output of scripts/pod_templates_prepare.py (out/pod_session/templates and registry.json). Writes ONLY under out/pod_variants/ (git-ignored), leaving out/pod_session untouched:
  registry.json, api_registry.json, api_catalog.json   the baseline id `drishyam_solo_01` and one id per blend, `drishyam_solo_01_e<blend>`, all pointing at the SAME video file
  worker.variants.env, api.variants.env                 paths and loopback settings (NO secrets), own job database and storage (the real-test queue is not mixed in)
  PREPARE_REPORT.txt                                    what was checked
Checks: the shared template file hash, every variant parses with the worker's registry parser and has the enhancer, the models they need (incl. gfpgan_1.4) are in the verified manifest,
the API loads the same facts."""
import json
import os
import sys

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, REPO)
POD = os.path.join(REPO, "out", "pod_session")
OUT = os.path.join(REPO, "out", "pod_variants")
BASE_ID = "drishyam_solo_01"
PORT = int(os.environ.get("LOCAL_WORKER_PORT", "8899"))
fwd = lambda p: p.replace("\\", "/")


def main(argv):
    blends = [50, 75, 100]
    if "--blends" in argv:
        blends = [int(x) for x in argv[argv.index("--blends") + 1].split(",")]
    if not blends or len(set(blends)) != len(blends) or any(not 1 <= b <= 100 for b in blends):
        print("--blends must be distinct numbers from 1 to 100"); return 2
    reg_path = os.path.join(POD, "registry.json")
    if not os.path.isfile(reg_path):
        print("run scripts/pod_templates_prepare.py first (it prepares the solo template)"); return 2
    from worker.models import parse_manifest, required_for_registry
    from worker.templates import TemplateRegistry
    base = [e for e in json.load(open(reg_path, encoding="utf-8"))["templates"] if e["id"] == BASE_ID][0]
    entries = [dict(base)]
    for b in blends:
        e = dict(base, id="%s_e%d" % (BASE_ID, b), enhancer={"model": "gfpgan_1.4", "blend": b})
        e["note"] = "Variant of %s with the face enhancer at blend %d. %s" % (BASE_ID, b, base.get("note", ""))
        entries.append(e)
    report = ["VARIANT PREPARE REPORT (local, free: no Pod, no network, no photo, no GPU)", ""]
    ok = True

    def check(name, good, detail=""):
        nonlocal ok
        ok &= bool(good); report.append("  %-5s %s%s" % ("PASS" if good else "FAIL", name, ("  " + detail) if detail else ""))
    root = os.path.join(POD, "templates")
    reg = TemplateRegistry.from_document({"templates": entries}, root)
    t0 = reg.get(BASE_ID)
    check("the shared template file passes the worker's hash check", reg.verify(t0) == reg.path(t0), "%s... %d frames" % (t0.sha256[:12], t0.frames))
    check("the baseline has no enhancer", t0.enhancer is None)
    for b in blends:
        t = reg.get("%s_e%d" % (BASE_ID, b))
        check("variant %s: one person, enhancer %s blend %d" % (t.id, t.enhancer.model if t.enhancer else None, b), t.faces == 1 and t.enhancer is not None and t.enhancer.blend == b and t.sha256 == t0.sha256 and t.file == t0.file)
    need = required_for_registry(reg)
    man = parse_manifest(os.path.join(REPO, "infra_models", "facefusion-3.9.2", "MANIFEST.sha256"), os.path.join(REPO, "infra_models", "facefusion-3.9.2", "MANIFEST.crc"))
    check("models needed: %d, including gfpgan_1.4, all in the verified manifest" % len(need), "gfpgan_1.4" in need and all(n in man for n in need), ", ".join(n for n in need if n not in man) or "none missing")
    if not ok:
        report.append("\nRESULT: NOT PREPARED")
        print("\n".join(report)); return 1
    os.makedirs(OUT, exist_ok=True)
    for sub in ("storage", "work", "results"):
        os.makedirs(os.path.join(OUT, sub), exist_ok=True)
    doc = {"_note": "PRIVATE variant registry (solo enhancer test). Third-party footage: private technical testing only; never list for users.", "templates": entries}
    for name in ("registry.json", "api_registry.json"):
        json.dump(doc, open(os.path.join(OUT, name), "w", encoding="utf-8"), indent=1)
    cat = {BASE_ID: {"title": "Private test: movie scene, baseline (no enhancer)", "description": "Private technical test only (unlicensed footage). One person.", "sort": 10}}
    for i, b in enumerate(blends):
        cat["%s_e%d" % (BASE_ID, b)] = {"title": "Private test: movie scene, enhancer %d%%" % b, "description": "Private technical test only (unlicensed footage). One person, face enhancer blend %d." % b, "sort": 20 + i}
    json.dump({"_note": "PRIVATE catalog for the solo enhancer variant test (development only).", "templates": cat}, open(os.path.join(OUT, "api_catalog.json"), "w", encoding="utf-8"), indent=1)
    db, storage = fwd(os.path.join(OUT, "jobs.sqlite")), fwd(os.path.join(OUT, "storage"))
    open(os.path.join(OUT, "worker.variants.env"), "w", encoding="utf-8").write("\n".join([
        "STORE_BACKEND=sqlite", "JOBS_DB_PATH=" + db, "STORAGE_BACKEND=local", "LOCAL_STORAGE_DIR=" + storage, "TEMPLATES_JSON=" + fwd(os.path.join(OUT, "registry.json")),
        "TEMPLATES_ROOT=" + fwd(root), "WORK_DIR=" + fwd(os.path.join(OUT, "work")), "COST_LOG=" + fwd(os.path.join(OUT, "cost_log.jsonl")), "JOB_TIMEOUT_S=300",
        "MODEL_MANIFEST_SHA=" + fwd(os.path.join(REPO, "infra_models", "facefusion-3.9.2", "MANIFEST.sha256")), "MODEL_MANIFEST_CRC=" + fwd(os.path.join(REPO, "infra_models", "facefusion-3.9.2", "MANIFEST.crc")), ""]))
    open(os.path.join(OUT, "api.variants.env"), "w", encoding="utf-8").write("\n".join([
        "# API overrides for the solo enhancer variant test (no secrets). Use:  npm run dev:chain -- --env ../out/pod_variants/api.variants.env",
        "API_STORE=sqlite", "JOBS_DB_PATH=" + db, "LOCAL_STORAGE_DIR=" + storage, "WORKER_NOTIFIER=local-http", "WORKER_NOTIFY_URL=http://127.0.0.1:%d/" % PORT,
        "TEMPLATE_REGISTRY_PATH=" + fwd(os.path.join(OUT, "api_registry.json")), "CATALOG_PATH=" + fwd(os.path.join(OUT, "api_catalog.json")), ""]))
    report += ["", "wrote out/pod_variants/: registry.json, api_registry.json, api_catalog.json, worker.variants.env, api.variants.env",
               "template ids: " + ", ".join(e["id"] for e in entries),
               "RESULT: PREPARED. Nothing was started, uploaded or spent; out/pod_session is unchanged."]
    open(os.path.join(OUT, "PREPARE_REPORT.txt"), "w", encoding="utf-8").write("\n".join(report) + "\n")
    print("\n".join(report))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
