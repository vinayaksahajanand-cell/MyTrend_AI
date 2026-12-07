#!/usr/bin/env python
"""Shows ALL eligible registered templates in the localhost frontend. Free, local, read-only on every source; writes only under out/local_templates/ (git-ignored).
usage:  py -3.12 scripts/local_templates_overlay.py [--variants] [--out DIR]

WHY IT EXISTS (docs/LOCAL_TEMPLATES.md): the plain localhost API (`npm run dev`, web/.env.local) reads ONE registry + catalog pair, web/data/dev/ (the six mock templates). The private real templates
(drishyam_solo_01, duo_couch_talk_1) are registered and listed in a different, private pair (out/pod_session/api_registry.json + api_catalog.json) that only the Pod-mode stack loads through
TEMPLATE_REGISTRY_PATH / CATALOG_PATH (out/pod_session/api.pod.env). So they never appear next to the mock templates. This script merges the pairs into one private overlay and writes an env file
that points the API at it. Nothing else changes: web/data/dev, the registries and the video files are untouched.

Eligibility is the API's own rule (web/lib/catalog.ts): a template is exposed only if it is ACTIVE in its registry AND has an entry in its catalog (not `listed: false`). Entries that are inactive or
have no catalog entry (the drafts in templates/private_test, worker/templates*.example.json, the restricted M2/M3 cuts) are NOT eligible and are never added. Two sources that register the same id must
agree on every fact (the first wins); a conflict stops the script. Sources: web/data/dev (always), out/pod_session (the private real templates), out/pod_m3 (the M3 solo test template, if prepared with pod_templates_prepare.py --m3), out/pod_variants (only with --variants: the enhancer variants).
In this overlay a job on a private template is only SIMULATED by the plain dev API (the sample clip, no face swap); real rendering still needs the Pod-mode stack. The production API's strict review withholds
restricted footage, so this overlay is for localhost development only."""
import argparse
import json
import os
import re
import sys

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
FACTS = ("file", "sha256", "frames", "fps", "width", "height", "faces", "mask", "label_region")
SOURCES = [("web/data/dev (mock templates)", "web/data/dev/registry.json", "web/data/dev/catalog.json", False),
           ("out/pod_session (private real templates)", "out/pod_session/api_registry.json", "out/pod_session/api_catalog.json", False),
           ("out/pod_m3 (private M3 solo test template)", "out/pod_m3/api_registry.json", "out/pod_m3/api_catalog.json", False),
           ("out/dev_admin/local_api (dev admin uploads)", "out/dev_admin/local_api/registry.json", "out/dev_admin/local_api/catalog.json", "admin"),
           ("out/pod_variants (enhancer variants)", "out/pod_variants/api_registry.json", "out/pod_variants/api_catalog.json", True)]
NOTE = " Localhost overlay: the plain dev API only simulates the result (a sample clip)."
# The same words web/lib/catalog_review.ts uses to recognise restricted (third-party, private test) footage. A registry marks that in its FILE-level `_note`, which applies to every entry of the file.
RESTRICTED = re.compile(r"third.?party|private technical test|technical testing only|not for (public|commercial)|never public", re.I)


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def eligible(registry, catalog):
    """[(registry entry, catalog entry)] for entries that are active AND listed, in registry order (the API's rule)."""
    out = []
    for e in registry.get("templates", []):
        c = (catalog.get("templates") or {}).get(e["id"])
        if c and c.get("listed") is not False and e.get("active") is not False:
            out.append((e, c))
    return out


def merge(sources):
    """sources: [(label, registry, catalog)] -> (registry, catalog, report). Raises ValueError on a conflict."""
    seen, reg, cat, report = {}, [], {}, []
    for label, registry, catalog in sources:
        added, skipped = [], []
        for e, c in eligible(registry, catalog):
            if e["id"] in seen:
                prev = seen[e["id"]]
                diff = [k for k in FACTS if prev.get(k) != e.get(k)]
                if diff:
                    raise ValueError("template %s is registered twice with different %s (%s vs earlier source)" % (e["id"], "/".join(diff), label))
                skipped.append(e["id"]); continue
            seen[e["id"]] = e
            e = dict(e)
            file_note = str(registry.get("_note") or "")
            if RESTRICTED.search(file_note) and not RESTRICTED.search(str(e.get("note") or "")):      # keep the restriction: the merged file has its own generic _note, so each entry carries it
                e["note"] = (str(e.get("note") or "") + " | RESTRICTED (from its registry): " + file_note)[:600]
            reg.append(e)
            c = dict(c)
            if label.startswith("out/"):                                    # the private real templates come FIRST (their own order kept), before the mock templates
                c["sort"] = int(c.get("sort", 1000)) - 100
                if c.get("description") is not None:
                    c["description"] = (str(c["description"]) + NOTE)[:300]
            cat[e["id"]] = c
            added.append(e["id"])
        report.append((label, added, skipped, [x["id"] for x in registry.get("templates", []) if x["id"] not in {y[0]["id"] for y in eligible(registry, catalog)}]))
    return ({"_note": "LOCALHOST OVERLAY generated by scripts/local_templates_overlay.py: development only, never the production registry. Active entries of several private registries merged.", "templates": reg},
            {"_note": "LOCALHOST OVERLAY catalog (display data merged from the sources). Development only.", "templates": dict(sorted(cat.items(), key=lambda kv: kv[1].get("sort", 1000)))}, report)


def main(argv):
    ap = argparse.ArgumentParser(description="merge the eligible registered templates into one localhost overlay")
    ap.add_argument("--variants", action="store_true", help="also include the enhancer variants of out/pod_variants")
    ap.add_argument("--admin", action="store_true", help="also include the dev admin uploads of out/dev_admin/local_api")
    ap.add_argument("--out", default=os.path.join(REPO, "out", "local_templates"))
    a = ap.parse_args(argv)
    srcs = []
    for label, rp, cp, optional in SOURCES:
        if optional == "admin" and not a.admin:
            continue
        if optional is True and not a.variants:
            continue
        r, c = os.path.join(REPO, rp), os.path.join(REPO, cp)
        if not (os.path.isfile(r) and os.path.isfile(c)):
            if label.startswith("web/"):
                print("MISSING %s: cannot continue" % rp); return 1
            print("note: %s not found (skipped; run scripts/pod_templates_prepare.py to create it)" % label); continue
        srcs.append((label, load(r), load(c)))
    try:
        reg, cat, report = merge(srcs)
    except ValueError as exc:
        print("CONFLICT: %s" % exc); return 1
    os.makedirs(a.out, exist_ok=True)
    rp, cp, ep = (os.path.join(a.out, n) for n in ("api_registry.json", "api_catalog.json", "api.templates.env"))
    for p, doc in ((rp, reg), (cp, cat)):
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=1)
    fwd = lambda p: p.replace("\\", "/")
    with open(ep, "w", encoding="utf-8") as fh:
        fh.write("# Overrides for the LOCALHOST API (no secrets): show every eligible registered template. Development only.\nTEMPLATE_REGISTRY_PATH=%s\nCATALOG_PATH=%s\n" % (fwd(rp), fwd(cp)))
    for label, added, skipped, ignored in report:
        print("%-44s exposed: %s%s%s" % (label, ", ".join(added) or "(none)", ("  | same id already merged: " + ", ".join(skipped)) if skipped else "", ("  | not eligible: " + ", ".join(ignored)) if ignored else ""))
    print("\n%d template(s) in the overlay: %s" % (len(reg["templates"]), out_ids(reg)))
    print("wrote %s\n      %s\n      %s" % (rp, cp, ep))
    print("\nStart the localhost API with it (PowerShell, in web/; stop the running API first):\n  $env:TEMPLATE_REGISTRY_PATH = \"%s\"; $env:CATALOG_PATH = \"%s\"; npm run dev\n(then reload the app; remove the two variables, or open a new terminal, to go back to the mock templates only)" % (fwd(rp), fwd(cp)))
    return 0


def out_ids(reg):
    return ", ".join(t["id"] for t in reg["templates"])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
