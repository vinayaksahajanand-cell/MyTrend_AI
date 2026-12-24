#!/usr/bin/env python3
"""Batch quality scanner for the WHOLE active template catalogue. Written 2026-12-18. Host side: standard library only; the face work runs in the worker image through docker (CPU).

  python scripts/quality/batch_scan.py --registry out/batch_quality/in/registry_live.json [--catalog catalog_live.json] --out out/batch_quality/run1
         [--image mytrend-worker:sls-repair-2] [--search-dirs out,templates] [--manifest renders.json] [--stride-tpl 4] [--stride-render 2] [--score 0.15]
         [--only id1,id2] [--no-scan] [--state state.json] [--record]

What it does, per ACTIVE template of the registry (nothing is changed on any server or template; nothing is copied anywhere; no GPU):
  1. finds the template file ON THIS PC by its sha256 / file name (it never fetches a file; a template that is not here is listed as NOT SCANNED with the reason)
  2. scans it (faces per frame, face size, head turn, contact between two faces, motion) in the worker image, cached by file hash
  3. classifies it (solo / duo_apart / duo_hug / duo_kiss / group / unknown) from the registry, the catalogue and the scan, with the reason and how sure it is
  4. if the manifest lists a rendered OUTPUT for it: runs the render checks (FORMAT, FACES, ORIGINAL, IDENTITY, WRONG_PERSON, CONTAMINATION, FLICKER, CONTACT) and, for FAIL or
     NEEDS VISUAL REVIEW, writes a contact sheet
  5. builds the settings-change PLAN (profiles.py): KEEP / CHANGE / ESCALATE / HUMAN REVIEW / NEEDS HUMAN per template, which ones can share one change, which are exceptions
Outputs in --out: BATCH_REPORT.md, batch_report.json, SETTINGS_PLAN.json, review/index.html (all failing / review sheets together), results/<id>/..., cache/ (scans), jobs/.

renders.json (the manifest, one entry per rendered template; the person photos are the same two for the whole batch unless an entry says otherwise):
  {"photos": ["selfies/a.jpg", "selfies/b.jpg"],
   "renders": {"rk_sunset_hug": {"output": "out/x.mp4", "template": "optional path of the template file", "baseline": "optional older render", "offset": 0, "window": false, "photos": [...]}}}
  window: true = the output is an EXCERPT starting at template frame `offset` (no FORMAT check, only those template frames are scanned).

Status words: PASS, FAIL, NEEDS VISUAL REVIEW; "NO RENDER" (there is no output to check yet); "NOT SCANNED" / "NO DATA" (the template file is not on this PC and nothing was rendered).
Exit code 0 when the report was written (a FAIL is a result, not an error)."""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import subprocess
import sys
import time
from typing import Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import profiles as pf  # noqa: E402
import quality_core as qc  # noqa: E402

SCRIPTS = os.path.dirname(HERE)
SKIP_DIRS = ("node_modules", ".git", "__pycache__", ".venv", ".venv_identity")


# ---------------------------------------------------------------------------------------------- small helpers
def jload(path: str):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def jdump(obj, path: str, **kw) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, **kw)


def wtext(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def sha16(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def run(cmd: List[str], timeout: int = 3600) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def probe(path: str) -> Optional[dict]:
    r = run(["ffprobe", "-v", "error", "-count_frames", "-show_streams", "-show_format", "-of", "json", path], 600)
    if r.returncode != 0:
        return None
    doc = json.loads(r.stdout)
    v = [s for s in doc["streams"] if s["codec_type"] == "video"]
    if not v:
        return None
    v = v[0]
    return {"frames": int(v.get("nb_read_frames", 0)), "w": int(v["width"]), "h": int(v["height"]), "fps": v["r_frame_rate"],
            "tags": tuple(str(v.get(k, "unknown")) for k in ("color_space", "color_primaries", "color_transfer", "color_range")),
            "audio": len([s for s in doc["streams"] if s["codec_type"] == "audio"])}


def index_local_files(dirs: List[str]) -> Dict[str, List[str]]:
    idx: Dict[str, List[str]] = {}
    for root in dirs:
        for dp, dn, fn in os.walk(root):
            dn[:] = [d for d in dn if d not in SKIP_DIRS]
            for f in fn:
                if f.lower().endswith(".mp4"):
                    idx.setdefault(f.lower(), []).append(os.path.join(dp, f))
    return idx


def find_template(entry: dict, idx: Dict[str, List[str]]) -> Optional[str]:
    """A template file ON THIS PC: by the published file's sha256 or name, then by the source file's sha256. Never fetches anything."""
    for key in (str(entry.get("sha256", "")).lower() + ".mp4", str(entry.get("file", "")).lower(), str(entry.get("source_sha256", "")).lower() + ".mp4"):
        if key and key != ".mp4" and key in idx:
            return idx[key][0]
    return None


class Docker:
    """Runs qc_image.py in the worker image with the folders it needs mounted (videos and photos read only, the out folder writable)."""

    def __init__(self, image: str, out_dir: str):
        self.image, self.out_dir, self.mounts = image, os.path.abspath(out_dir), {}

    def cpath(self, host_path: str) -> str:
        d = os.path.abspath(os.path.dirname(host_path))
        if d not in self.mounts:
            self.mounts[d] = "/m%d" % len(self.mounts)
        return self.mounts[d] + "/" + os.path.basename(host_path)

    def go(self, cmd: str, job: dict, name: str) -> subprocess.CompletedProcess:
        os.makedirs(os.path.join(self.out_dir, "jobs"), exist_ok=True)
        jp = os.path.join(self.out_dir, "jobs", name + ".json")
        jdump(job, jp, indent=1)
        args = ["docker", "run", "--rm", "--entrypoint", "sh", "-v", self.out_dir + ":/work", "-v", SCRIPTS + ":/repo:ro"]
        for host, cont in self.mounts.items():
            args += ["-v", host + ":" + cont + ":ro"]
        args += [self.image, "-c", "cd /opt/facefusion && /opt/ffenv/bin/python /repo/quality/qc_image.py %s /work/jobs/%s.json" % (cmd, name)]
        return run(args, 6 * 3600)


# ---------------------------------------------------------------------------------------------- verdict rules (pure)
def template_verdict(cls: dict, features: Optional[dict]) -> str:
    """The TEMPLATE column: can the swap even work on this clip? PASS / FAIL / NEEDS VISUAL REVIEW, or NOT SCANNED when the file is not on this PC."""
    if not features or not features.get("frames_scanned"):
        return "NOT SCANNED"
    if features["found_frac"] < 0.5:
        return qc.FAIL
    if cls["flags"] or features["found_frac"] < 0.9 or cls["category"] in ("group", "unknown"):
        return qc.REVIEW
    return qc.PASS


def needs_refine(category: str, persons: int, have_scan: bool, scan_stride: int, refine_stride: int) -> bool:
    """Is a finer template scan needed for the detector-floor rule? Yes for a measured hug / kiss template scanned with skipped frames: a false detection (rk_we_one: 11 of them,
    the highest 0.304, against 4 and 0.278 on every 4th frame) or the weak end of a genuine face can sit between the sampled frames."""
    return bool(have_scan and persons == 2 and category in pf.CONTACT and refine_stride and 0 < refine_stride < scan_stride)


def final_status(tpl: str, render: Optional[str]) -> str:
    """The one word per template: the render verdict when a render was checked, else the template verdict; NO DATA when neither exists."""
    if render and render != qc.NO_RENDER:
        return render
    if tpl in (qc.PASS, qc.FAIL, qc.REVIEW):
        return tpl + " (template only, no render yet)"
    return "NO DATA"


def md_cell(s) -> str:
    return str(s).replace("|", "/").replace("\n", " ")


# ---------------------------------------------------------------------------------------------- main
def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--registry", required=True)
    ap.add_argument("--catalog")
    ap.add_argument("--out", required=True)
    ap.add_argument("--image", default="mytrend-worker:sls-repair-2")
    ap.add_argument("--search-dirs", default="out,templates", help="comma list of folders searched for template files (by sha256 / file name)")
    ap.add_argument("--manifest")
    ap.add_argument("--stride-tpl", type=int, default=4)
    ap.add_argument("--stride-render", type=int, default=2)
    ap.add_argument("--score", type=float, default=0.15)
    ap.add_argument("--refine-stride", type=int, default=1, help="scan hug / kiss templates again with this frame step for the detector-floor rule (cached; 0 = never)")
    ap.add_argument("--only")
    ap.add_argument("--no-scan", action="store_true", help="classify from the registry only (no docker)")
    ap.add_argument("--state")
    ap.add_argument("--record", action="store_true", help="append the render results to --state (history of tried settings)")
    a = ap.parse_args(argv)

    out = os.path.abspath(a.out)
    os.makedirs(os.path.join(out, "cache"), exist_ok=True)
    reg = jload(a.registry)["templates"]
    cat = jload(a.catalog).get("templates", {}) if a.catalog else {}
    only = set(a.only.split(",")) if a.only else None
    entries = [e for e in reg if e.get("active", True) is not False and (not only or e["id"] in only)]
    manifest = jload(a.manifest) if a.manifest else {"renders": {}}
    state = jload(a.state) if a.state and os.path.exists(a.state) else {}
    idx = index_local_files([d for d in a.search_dirs.split(",") if d and os.path.isdir(d)]) if not a.no_scan else {}
    dk = Docker(a.image, out)
    t_start = time.time()
    rows: List[dict] = []
    for n, e in enumerate(entries, 1):
        tid = e["id"]
        rec = {"id": tid, "registry": {k: e.get(k) for k in ("faces", "mask", "detector_score", "enhancer", "face_slots", "frames", "fps", "width", "height", "sha256", "source_sha256")},
               "catalog_category": (cat.get(tid) or {}).get("category"), "template_file": None, "features": None, "detections": None, "scan_note": None}
        persons = e.get("faces") if isinstance(e.get("faces"), int) else 1
        path = find_template(e, idx) if not a.no_scan else None
        rm = (manifest.get("renders") or {}).get(tid)
        if rm and rm.get("template"):
            path = rm["template"]
        if path is None:
            rec["scan_note"] = "template file is not on this PC (searched %s); it was NOT fetched from any server" % a.search_dirs if not a.no_scan else "scan skipped (--no-scan)"
        else:
            rec["template_file"] = path
            key = os.path.join(out, "cache", "scan_%s_s%d_%g_v2.json" % (sha16(path), a.stride_tpl, a.score))
            if not os.path.exists(key):
                print("[%d/%d] scanning %s (%s)" % (n, len(entries), tid, os.path.basename(path)), flush=True)
                r = dk.go("scan", {"video": dk.cpath(path), "out": "/work/cache/" + os.path.basename(key), "score": a.score, "stride": a.stride_tpl, "persons": persons}, "scan_" + tid)
                if r.returncode != 0 or not os.path.exists(key):
                    rec["scan_note"] = "scan failed: " + (r.stderr or r.stdout)[-300:]
            if os.path.exists(key):
                sc = jload(key)
                rec["features"] = sc["features"]
                rec["detections"] = qc.detection_stats(sc.get("rows") or [], persons, a.score)      # advisory score distributions for the detector-floor rule
        cls = qc.classify(e, rec["features"], cat.get(tid))
        rec["classification"] = cls
        if path and needs_refine(cls["category"], persons, bool(rec["features"]), a.stride_tpl, a.refine_stride):
            rkey = os.path.join(out, "cache", "scan_%s_s%d_%g_v2.json" % (sha16(path), a.refine_stride, a.score))
            if not os.path.exists(rkey):
                print("[%d/%d] rescanning %s at every %d frame(s) for the detector floor" % (n, len(entries), tid, a.refine_stride), flush=True)
                dk.go("scan", {"video": dk.cpath(path), "out": "/work/cache/" + os.path.basename(rkey), "score": a.score, "stride": a.refine_stride, "persons": persons}, "scanR_" + tid)
            if os.path.exists(rkey):
                rec["detections"] = qc.detection_stats(jload(rkey).get("rows") or [], persons, a.score)   # a failed rescan keeps the coarse data: advisory, never an error
        rec["template_verdict"] = template_verdict(cls, rec["features"])

        # render check
        rec["render"] = None
        if rm and rm.get("output") and path:
            photos = rm.get("photos") or manifest.get("photos") or []
            p2p, assumed = qc.photo_to_person(e.get("face_slots"), persons)
            label = tid
            job = {"template": dk.cpath(path), "output": dk.cpath(rm["output"]), "baseline": dk.cpath(rm["baseline"]) if rm.get("baseline") else None,
                   "photos": [dk.cpath(p) for p in photos], "photo_person": p2p, "persons": persons, "category": cls["category"], "score": a.score, "stride": a.stride_render,
                   "offset": int(rm.get("offset", 0)), "template_scan": "/work/cache/scan_%s_s%d_%g_v2.json" % (sha16(path), a.stride_render, a.score),
                   "thresholds": qc.merge_thresholds({}, pf.THRESHOLD_OVERRIDES.get(cls["category"])), "out_dir": "/work/results/" + tid, "label": label, "sheet": "auto", "max_sheet": 12}
            print("[%d/%d] checking the render of %s" % (n, len(entries), tid), flush=True)
            r = dk.go("check", job, "check_" + tid)
            rp = os.path.join(out, "results", tid, "result_%s.json" % label)
            if r.returncode != 0 or not os.path.exists(rp):
                rec["render"] = {"overall": qc.REVIEW, "checks": {"RUN": {"status": qc.REVIEW, "value": "the check did not run: " + (r.stderr or r.stdout)[-300:], "frames": [], "note": ""}}}
            else:
                res = jload(rp)
                res.pop("series", None)
                tp, op = probe(path), probe(rm["output"])
                if tp and op and not rm.get("window"):                       # an excerpt (window: true) is not comparable with the whole template, so no FORMAT check
                    res["checks"] = {"FORMAT": qc.format_check(tp, op, 10), **res["checks"]}
                    res["overall"] = qc.overall(res["checks"])
                res["photo_assumption"] = assumed
                rec["render"] = res
        render_status = (rec["render"] or {}).get("overall")
        rec["status"] = final_status(rec["template_verdict"], render_status)
        rec["plan"] = pf.plan_entry(e, cls, render_status, (state.get(tid) or {}).get("history"), scanned=bool(rec["features"]), template_status=rec["template_verdict"], detections=rec["detections"])
        rows.append(rec)
        if a.record and rec["render"] and a.state:
            st = state.setdefault(tid, {"history": []})
            cur = rec["plan"]["current"]
            st["history"].append({"date": datetime.date.today().isoformat(), "settings": {k: cur[k] for k in ("mask", "detector_score", "face_selection")}, "verdict": render_status, "sha256": e.get("sha256")})

    plan_items = [r["plan"] for r in rows]
    groups = pf.share_groups(plan_items)
    doc = {"generated": datetime.datetime.now().isoformat(timespec="seconds"), "image": a.image, "registry": a.registry, "templates": len(rows), "seconds": round(time.time() - t_start), "rows": rows, "share": groups}
    jdump(doc, os.path.join(out, "batch_report.json"), indent=1, default=str)
    jdump({"generated": doc["generated"], "note": "PLAN ONLY: nothing was applied. Each call needs the owner token and a separate approval; nothing is live until Publish.", "items": plan_items, "share": groups},
          os.path.join(out, "SETTINGS_PLAN.json"), indent=1, default=str)
    if a.record and a.state:
        jdump(state, a.state, indent=1)
    write_markdown(out, doc)
    write_html(out, doc)
    print("report: " + os.path.join(out, "BATCH_REPORT.md"))
    return 0


# ---------------------------------------------------------------------------------------------- report writers
def settings_str(s: dict) -> str:
    return "%s / det %s / %s%s" % (s["mask"], s["detector_score"] if s["detector_score"] is not None else "default", s["face_selection"], " / enh %s" % s["enhancer"] if s["enhancer"] else "")


def write_markdown(out: str, doc: dict) -> None:
    rows = doc["rows"]
    count: Dict[str, int] = {}
    for r in rows:
        k = r["status"].split(" (")[0]
        count[k] = count.get(k, 0) + 1
    L = ["# Batch quality report", "", "Generated %s with image `%s`; %d active templates; %d s. **Nothing was changed on any template, server or GPU.**" % (doc["generated"], doc["image"], doc["templates"], doc["seconds"]), "",
         "Status count: " + ", ".join("%s %d" % (k, v) for k, v in sorted(count.items())), "",
         "Reading the status: PASS / FAIL / NEEDS VISUAL REVIEW come from a rendered output when one was checked, otherwise from the template scan alone and are then marked '(template only, no render yet)'. "
         "NO DATA = the template file is not on this PC and nothing was rendered. A template-only PASS says the swap can find the people on the clip, NOT that a render looks good.", "",
         "## All templates", "", "| template | category (how sure) | people | current settings | TEMPLATE scan | RENDER | STATUS | plan |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        p = r["plan"]
        cl = r["classification"]
        L.append("| %s | %s (%s) | %s | %s | %s | %s | **%s** | %s |" % (r["id"], cl["category"], cl["confidence"], r["registry"]["faces"], md_cell(settings_str(p["current"])), r["template_verdict"],
                                                                      (r["render"] or {}).get("overall", qc.NO_RENDER), r["status"], p["action"]))
    L += ["", "## Render checks", ""]
    any_r = False
    for r in rows:
        if not r["render"]:
            continue
        any_r = True
        L += ["### %s: %s" % (r["id"], r["render"]["overall"]), "", "| check | status | value | frames | note |", "|---|---|---|---|---|"]
        for k, c in r["render"]["checks"].items():
            L.append("| %s | %s | %s | %s | %s |" % (k, c["status"], md_cell(c["value"]), qc.fmt_runs(c.get("frames") or []), md_cell(c.get("note", ""))))
        if r["render"].get("sheet"):
            L.append("")
            L.append("Contact sheet: `%s`" % os.path.relpath(r["render"]["sheet"].replace("/work/", ""), "."))
        L.append("")
    if not any_r:
        L += ["No rendered output was given (no manifest). Pass --manifest to check renders.", ""]
    L += ["## Template scan findings", "", "| template | found faces | touching | face width | turned faces | motion | flags |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        f = r["features"]
        if f:
            L.append("| %s | %d%% | %d%% | %.1f%% of width | %d%% | %.2f | %s |" % (r["id"], round(100 * f["found_frac"]), round(100 * f["contact_frac"]), 100 * f["face_w_frac"], round(100 * f["profile_frac"]), f["motion"], ", ".join(r["classification"]["flags"]) or "-"))
    L += ["", "## Not scanned", ""]
    ns = [r for r in rows if not r["features"]]
    L += ["- %s: %s" % (r["id"], r["scan_note"]) for r in ns] or ["(none)"]
    L += ["", "## Settings-change plan (plan only, nothing applied)", ""]
    sh = doc["share"]
    L.append("**Can share one change** (same category and target, measured, no exception flag):")
    L += ["- `%s`: %s" % (k, ", ".join(v)) for k, v in sh["groups"].items()] or ["- (none)"]
    L += ["", "**Can share one change, provisional** (same category and target, known from the name and registry only - confirm with a template scan or one render before applying):"]
    L += ["- `%s`: %s" % (k, ", ".join(v)) for k, v in sh.get("provisional", {}).items()] or ["- (none)"]
    L += ["", "**Exceptions** (a change is proposed but it should not be applied as a group):"]
    L += ["- %s (%s): %s" % (x["id"], x["category"], "; ".join(x["why"])) for x in sh["exceptions"]] or ["- (none)"]
    det = [r for r in rows if r["plan"].get("detector")]
    if det:
        L += ["", "## Detector floor (hug and kiss templates; advisory, never part of rendering)", "",
              "A score is chosen only if it is outside the rejected range, at least 0.05 above the whole false-detection distribution and under the genuine-face limit. "
              "Only 0.15 has been proven on a real render; any higher score is an UNVALIDATED candidate. No scan = NO DATA = published settings unchanged.", "",
              "| template | decision | score | genuine faces (min / after pass-2 drop) | false detections (n / max / upper bound) | needs at least | why |", "|---|---|---|---|---|---|---|"]
        for r in det:
            d, ev = r["plan"]["detector"], r["plan"]["detector"].get("evidence") or {}
            L.append("| %s | %s | %s | %s | %s | %s | %s |" % (
                r["id"], d["status"], "%.2f" % d["score"] if d["score"] is not None else "-",
                "%.2f / %.2f" % (ev["genuine_min"], ev["pass2_limit"]) if ev else "-",
                "%d / %s / %s" % (ev["false_n"], ev["false_max"] if ev["false_max"] is not None else "-", ev["false_upper_bound"] if ev["false_upper_bound"] is not None else "-") if ev else "-",
                ev.get("needed_threshold") if ev and ev.get("needed_threshold") is not None else "-", md_cell(" ".join(d["reasons"]))[:520]))
    rev = [r for r in rows if r["plan"].get("admin_review")]
    L += ["", "**Needs administrative review** (no safe automatic setting; the published settings are kept):"]
    L += ["- %s" % r["id"] for r in rev] or ["- (none)"]
    rc = [r for r in rows if r["plan"].get("render_check_required")]
    L += ["", "**Unvalidated proposals that need ONE render check before they are accepted** (plan only, nothing applied):"]
    L += ["- %s: %s" % (r["id"], md_cell(json.dumps(r["plan"]["target"]))) for r in rc] or ["- (none)"]
    L += ["", "| template | action | target | why |", "|---|---|---|---|"]
    for r in rows:
        p = r["plan"]
        L.append("| %s | %s | %s | %s |" % (r["id"], p["action"], md_cell(json.dumps(p["target"])) if p["target"] else "-", md_cell("; ".join(p["reasons"]))[:400]))
    L += ["", "Rejected settings and what is NOT a setting are listed in `scripts/quality/profiles.py` (REJECTED_CONTACT, NOT_SETTINGS) with their evidence.", ""]
    wtext(os.path.join(out, "BATCH_REPORT.md"), "\n".join(L))


def write_html(out: str, doc: dict) -> None:
    os.makedirs(os.path.join(out, "review"), exist_ok=True)
    parts = ["<!doctype html><meta charset=utf-8><title>Batch quality review</title><style>body{font:14px sans-serif;margin:20px}img{max-width:100%;border:1px solid #888}h2{margin-top:28px}.FAIL{color:#b00020}.REV{color:#a15c00}td,th{border:1px solid #bbb;padding:3px 6px}table{border-collapse:collapse}</style>",
             "<h1>Failing and NEEDS VISUAL REVIEW renders</h1><p>Generated %s. Left = template, right = output; the caption names the check that picked the frame.</p>" % doc["generated"]]
    n = 0
    for r in doc["rows"]:
        rd = r["render"]
        if not rd or rd["overall"] not in (qc.FAIL, qc.REVIEW):
            continue
        n += 1
        cls = "FAIL" if rd["overall"] == qc.FAIL else "REV"
        parts.append("<h2 class=%s>%s: %s (%s)</h2><table><tr><th>check<th>status<th>value" % (cls, r["id"], rd["overall"], r["classification"]["category"]))
        for k, c in rd["checks"].items():
            if c["status"] in (qc.FAIL, qc.REVIEW):
                parts.append("<tr><td>%s<td>%s<td>%s" % (k, c["status"], c["value"]))
        parts.append("</table>")
        if rd.get("sheet"):
            rel = os.path.relpath(os.path.join(out, "results", r["id"], os.path.basename(rd["sheet"])), os.path.join(out, "review")).replace("\\", "/")
            parts.append("<p><img src='%s'></p>" % rel)
    if not n:
        parts.append("<p>No render is FAIL or NEEDS VISUAL REVIEW in this batch.</p>")
    wtext(os.path.join(out, "review", "index.html"), "\n".join(parts))


if __name__ == "__main__":
    raise SystemExit(main())
