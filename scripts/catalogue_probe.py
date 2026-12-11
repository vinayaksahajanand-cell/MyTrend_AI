"""Technical + face validation of template VIDEO files (read-only; writes only an optional report into an isolated folder).

TECHNICAL validation is NOT rights approval. A file that passes here is only technically suitable. Rights stay exactly as recorded in catalogue/catalogue.json
(needs_source until the owner records real evidence); this tool never reads, changes or implies them, and never edits the catalogue (it only PROPOSES validation fields).

Technical rules (ffprobe + one full decode with ffmpeg; stdlib only):
  container   .mp4 extension, MP4 container (not QuickTime/other)          codec   H.264 (pix_fmt yuv420p is a warning if different)
  aspect      vertical 9:16 within 1% (rotation metadata taken into account)  size   any 9:16 video 540 to 2160 px wide (720x1280 and 1080x1920 are the usual ones)
  fps         24 to 60 and constant frame rate                                length  0 < duration <= 15 s (and >= 1 s)
  (EASIER RULES, owner request 2026-12-10: size and fps used to be exactly 1080x1920 / 720x1280 and exactly 30 fps; the worker accepts any size and fps, only the 15 s limit is firm.)
  integrity   clean full decode (no decoder errors), counted frames agree with the declared count, a readable video stream
  optional    size equals the catalogue entry's target; sha256 equals the recorded file.sha256
Face rules (yoloface_8n detector FaceFusion already uses, CPU, numpy + onnxruntime; model must ALREADY exist on this PC, nothing is downloaded):
  N evenly spaced frames; at least 55% must show EXACTLY the expected number of faces (1 or 2) (was 90%: with the usual 12 samples that means 7 of 12 instead of 11 of 12);
  the smallest face must reach target.min_face_px (median);
  (no horizontal-separation rule for duos: removed by the owner 2026-12-09). Without the model or numpy the face check is "unavailable" (never a pass).
  Two-person templates also get an ADVISORY "duo_pose" check (status warn, never fail, does not change `faces`): half or more of the faces turned away from the camera = see docs/DUO_TEMPLATES.md section 7.

Refuses personal photos (the selfies/consent folders) and anything that is not an .mp4 (see refuse_reason). No private-test footage guard (owner decision 2026-12-04).

  py -3.12 -I scripts/catalogue_probe.py --file clip.mp4 [--faces 1|2] [--min-face-px N] [--no-faces] [--json]
  .venv_identity\\Scripts\\python.exe -I scripts/catalogue_probe.py --catalogue [--files-root D] [--write [--out-dir D]]      (face check needs numpy + onnxruntime)
Exit codes: 0 = every probed file passes (or nothing to probe), 1 = at least one failure, 2 = refused / bad usage.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from fractions import Fraction
from typing import Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalogue_lib as C  # noqa: E402

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
RIGHTS_NOTE = "Rights are not assessed by this tool and there is no rights gate (owner decision 2026-12-04); the catalogue's rights note is informational only."
BANNED_DIRS = {"selfies", "consent"}                       # personal photos and their consent copies are never read
BANNED_NAME = re.compile(r"virat|rohit|sarth", re.I)        # names of the personal photos
FPS_TOL = 0.01
ASPECT_TOL = 0.01
FACE_RATIO = 0.55
FRONTAL_YAW = 0.22                        # same 2D head-turn proxy and limit as scripts/template_face_survey.py (|nose x - eye-mid x| / eye span); NOT a true angle
FPS_MIN, FPS_MAX = 24.0, 60.0
MIN_WIDTH, MAX_WIDTH = 540, 2160          # any vertical 9:16 size in this width range passes the resolution check


# ------------------------------------------------------------------ safety
def refuse_reason(path: str) -> Optional[str]:
    """Why this file must not be read by the validator (personal photos), or None."""
    parts = [x.lower() for x in os.path.normpath(os.path.abspath(path)).replace("\\", "/").split("/")]
    for x in parts[:-1]:
        if x in BANNED_DIRS:
            return "the file is under a personal-photo folder (%s)" % x
    name = os.path.basename(path)
    if BANNED_NAME.search(name):
        return "the file name matches a personal photo"
    if os.path.splitext(name)[1].lower() != ".mp4":
        return "only .mp4 videos are validated (images and other files are refused)"
    return None


# ------------------------------------------------------------------ ffprobe / ffmpeg
def _run(cmd, timeout=180):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except FileNotFoundError:
        return 127, "", "%s not found on PATH" % cmd[0]
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"


def _fps(s: str) -> Optional[float]:
    try:
        f = Fraction(s)
        return float(f) if f > 0 else None
    except (ValueError, ZeroDivisionError):
        return None


def probe_video(path: str) -> Dict:
    """Facts about the file. info['readable'] is False (with info['error']) when ffprobe cannot read a video stream."""
    info: Dict = {"readable": False, "error": None, "size_bytes": os.path.getsize(path) if os.path.exists(path) else 0}
    if not os.path.isfile(path) or info["size_bytes"] == 0:
        info["error"] = "file missing or empty"
        return info
    rc, out, err = _run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", path])
    if rc != 0:
        info["error"] = (err.strip().splitlines() or ["ffprobe failed"])[-1]
        return info
    try:
        j = json.loads(out)
    except ValueError:
        info["error"] = "ffprobe output unreadable"
        return info
    vs = [s for s in j.get("streams", []) if s.get("codec_type") == "video"]
    if not vs:
        info["error"] = "no video stream"
        return info
    v = vs[0]
    fmt = j.get("format", {})
    w, h = int(v.get("width", 0)), int(v.get("height", 0))
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(round(float(sd["rotation"]))) % 360
    rot = int(v.get("tags", {}).get("rotate", rot)) % 360 if v.get("tags", {}).get("rotate") else rot
    if rot in (90, 270):
        w, h = h, w
    dur = None
    for src in (v.get("duration"), fmt.get("duration")):
        try:
            dur = float(src)
            break
        except (TypeError, ValueError):
            continue
    nb = int(v["nb_frames"]) if str(v.get("nb_frames", "")).isdigit() else None
    info.update(readable=True, format_name=fmt.get("format_name", ""), major_brand=fmt.get("tags", {}).get("major_brand"), codec=v.get("codec_name"), profile=v.get("profile"),
                pix_fmt=v.get("pix_fmt"), width=w, height=h, rotation=rot, fps=_fps(v.get("avg_frame_rate", "")), r_fps=_fps(v.get("r_frame_rate", "")),
                nb_frames_declared=nb, duration_s=dur, video_streams=len(vs), has_audio=any(s.get("codec_type") == "audio" for s in j["streams"]))
    return info


def decode_integrity(path: str) -> Dict:
    """One full decode of the video stream: {'clean': bool, 'errors': [..], 'frames': int|None}."""
    rc, _, err = _run(["ffmpeg", "-v", "error", "-xerror", "-i", path, "-map", "0:v:0", "-f", "null", "-"], timeout=300)
    errors = [l for l in err.strip().splitlines() if l.strip()]
    rc2, out, _ = _run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", path], timeout=300)
    frames = None
    if rc2 == 0:
        m = re.match(r"\s*(\d+)", out.strip().split("\n")[0] if out.strip() else "")
        frames = int(m.group(1)) if m else None
    return {"clean": rc == 0 and not errors, "errors": errors[:5], "frames": frames}


# ------------------------------------------------------------------ technical rules
def _chk(name: str, status: str, detail: str) -> Dict:
    return {"name": name, "status": status, "detail": detail}


def resolution_tier(w: int, h: int) -> str:
    if (w, h) == (1080, 1920):
        return "1080p"
    if (w, h) == (720, 1280):
        return "720p"
    return "other"


def technical_checks(info: Dict, decode: Optional[Dict], path: str, entry: Optional[dict] = None) -> List[Dict]:
    ck: List[Dict] = []
    if not info["readable"]:
        return [_chk("readable", "fail", "unreadable: %s" % info["error"])]
    ck.append(_chk("readable", "pass", "ffprobe reads a video stream"))
    ext_ok = os.path.splitext(path)[1].lower() == ".mp4"
    cont_ok = "mp4" in (info["format_name"] or "") and info.get("major_brand") != "qt  "
    ck.append(_chk("container", "pass" if ext_ok and cont_ok else "fail", "%s, extension %s%s" % (info["format_name"], os.path.splitext(path)[1] or "(none)", "" if ext_ok and cont_ok else " (need an MP4 file)")))
    ck.append(_chk("codec", "pass" if info["codec"] == "h264" else "fail", "%s %s" % (info["codec"], info.get("profile") or "") + ("" if info["codec"] == "h264" else " (need H.264)")))
    ck.append(_chk("pix_fmt", "pass" if info["pix_fmt"] == "yuv420p" else "warn", "%s" % info["pix_fmt"] + ("" if info["pix_fmt"] == "yuv420p" else " (yuv420p is the safe choice for every player)")))
    w, h = info["width"], info["height"]
    aspect_ok = h > 0 and w < h and abs(w / h - 9 / 16) <= ASPECT_TOL
    ck.append(_chk("aspect_9x16", "pass" if aspect_ok else "fail", "%dx%d = %.4f (need vertical 9:16 = 0.5625)" % (w, h, w / h if h else 0)))
    tier = resolution_tier(w, h)
    size_ok = tier != "other" or (aspect_ok and MIN_WIDTH <= w <= MAX_WIDTH)
    ck.append(_chk("resolution", "pass" if size_ok else "fail", "%dx%d -> %s" % (w, h, tier if tier != "other" else ("%d px wide, accepted" % w if size_ok else "need a 9:16 video between %d and %d px wide" % (MIN_WIDTH, MAX_WIDTH)))))
    fps, rfps = info["fps"], info["r_fps"]
    fps_ok = bool(fps and FPS_MIN - FPS_TOL <= fps <= FPS_MAX + FPS_TOL)
    ck.append(_chk("frame_rate", "pass" if fps_ok else "fail", "%s fps (need %d to %d)" % (round(fps, 3) if fps else "unknown", FPS_MIN, FPS_MAX)))
    cfr = bool(fps and rfps and abs(fps - rfps) <= 0.005 * rfps)
    ck.append(_chk("constant_frame_rate", "pass" if cfr else "fail", "avg %s vs base %s fps" % (round(fps, 3) if fps else "?", round(rfps, 3) if rfps else "?") + ("" if cfr else " (variable frame rate)")))
    frames = decode["frames"] if decode and decode["frames"] else info["nb_frames_declared"]
    dur = (frames / fps) if frames and fps else info["duration_s"]
    if dur is None:
        ck.append(_chk("duration", "fail", "duration unknown"))
    else:
        bad = dur > C.MAX_SECONDS + 1e-3 or dur < 1.0
        ck.append(_chk("duration", "fail" if bad else "pass", "%.2f s (need 1 to 15 s)" % dur))
    if decode is not None:
        ck.append(_chk("decode_clean", "pass" if decode["clean"] else "fail", "full decode clean" if decode["clean"] else "decoder errors: %s" % "; ".join(decode["errors"]) if decode["errors"] else "decode failed"))
        declared = info["nb_frames_declared"]
        if declared is not None and decode["frames"] is not None:
            ok = abs(declared - decode["frames"]) <= 1
            ck.append(_chk("frame_count", "pass" if ok else "fail", "declared %d, decoded %d" % (declared, decode["frames"])))
    if info["video_streams"] > 1:
        ck.append(_chk("single_video_stream", "warn", "%d video streams (only the first is used)" % info["video_streams"]))
    if entry is not None:
        tg = entry["target"]
        ck.append(_chk("matches_catalogue_target", "pass" if (w, h) == (tg["width"], tg["height"]) else "fail", "file %dx%d, catalogue target %dx%d" % (w, h, tg["width"], tg["height"])))
        f = entry.get("file")
        if f is not None:
            ck.append(_chk("matches_recorded_sha256", "pass" if C.sha256_file(path) == f["sha256"] else "fail", "file hash vs catalogue file.sha256"))
    return ck


def technical_report(path: str, entry: Optional[dict] = None) -> Dict:
    reason = refuse_reason(path)
    if reason:
        raise ValueError("REFUSED %s: %s" % (path, reason))
    info = probe_video(path)
    decode = decode_integrity(path) if info["readable"] else None
    checks = technical_checks(info, decode, path, entry)
    tier = resolution_tier(info.get("width", 0), info.get("height", 0)) if info["readable"] else "unknown"
    fails = [c for c in checks if c["status"] == "fail"]
    return {"file": os.path.basename(path), "info": info, "decode": decode, "checks": checks, "technical": "pass" if not fails else "fail", "failures": [c["name"] for c in fails],
            "resolution_tier": tier, "meets_720p": tier == "720p", "meets_1080p": tier == "1080p", "rights": RIGHTS_NOTE}


# ------------------------------------------------------------------ faces
def find_model_dir() -> Optional[str]:
    """An EXISTING yoloface_8n.onnx (never downloads): $MYTREND_MODEL_DIR, this checkout's infra_models, or the main checkout's (via git)."""
    cands = [os.environ.get("MYTREND_MODEL_DIR"), os.path.join(REPO, "infra_models", "facefusion-3.9.2")]
    rc, out, _ = _run(["git", "-C", REPO, "rev-parse", "--git-common-dir"], 20)
    if rc == 0 and out.strip():
        common = os.path.abspath(os.path.join(REPO, out.strip()))
        cands.append(os.path.join(os.path.dirname(common), "infra_models", "facefusion-3.9.2"))
    return next((c for c in cands if c and os.path.isfile(os.path.join(c, "yoloface_8n.onnx"))), None)


class FaceUnavailable(Exception):
    pass


def load_detector(model_dir: Optional[str] = None):
    """The FaceFusion detector from scripts/identity_measure.py, loading ONLY yoloface_8n. Raises FaceUnavailable (no model / no numpy / no onnxruntime)."""
    model_dir = model_dir or find_model_dir()
    if not model_dir:
        raise FaceUnavailable("yoloface_8n.onnx not found on this PC (set MYTREND_MODEL_DIR; nothing is downloaded)")
    try:
        import importlib
        import onnxruntime as ort
        im = importlib.import_module("identity_measure")
    except ImportError as e:
        raise FaceUnavailable("needs numpy + onnxruntime (run with .venv_identity): %s" % e)
    so = ort.SessionOptions()
    so.log_severity_level = 3
    m = im.Models.__new__(im.Models)
    m.det = ort.InferenceSession(os.path.join(model_dir, "yoloface_8n.onnx"), so, providers=["CPUExecutionProvider"])
    return m, im


def face_yaw(lm5) -> float:
    """2D head-turn proxy from the 5 detector landmarks (left eye, right eye, nose, left mouth, right mouth): |nose x - eye-mid x| / eye distance.
    About 0 when the face looks at the camera, above FRONTAL_YAW (0.22) for a clearly turned head, large in profile. A proxy, not a measured angle."""
    (lx, ly), (rx, ry), (nx, _) = (float(lm5[0][0]), float(lm5[0][1])), (float(lm5[1][0]), float(lm5[1][1])), (float(lm5[2][0]), float(lm5[2][1]))
    span = max(1e-6, ((rx - lx) ** 2 + (ry - ly) ** 2) ** 0.5)
    return abs(nx - (lx + rx) / 2.0) / span


def box_overlap(a, b) -> float:
    """Intersection area of two [x1,y1,x2,y2] boxes divided by the area of the SMALLER box (0 = apart, 1 = one face inside the other)."""
    iw, ih = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    if iw <= 0 or ih <= 0:
        return 0.0
    return (iw * ih) / max(1e-9, min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])))


def sample_faces(path: str, samples: int, detector) -> List[List[Dict]]:
    """Faces per sampled frame: dicts with box [x1,y1,x2,y2], score and lm5 (5 landmarks, or None if the detector gives none). Frame pixels are decoded in memory and never saved."""
    m, im = detector
    total = decode_integrity(path)["frames"] or 0
    if total < 1:
        return []
    idxs = sorted({int(round(i * (total - 1) / max(1, samples - 1))) for i in range(samples)})
    out = []
    for img in im.read_frames(path, idxs):
        out.append([{"box": [float(v) for v in f["box"]], "score": float(f.get("score", 1.0)),
                     "lm5": [[float(p[0]), float(p[1])] for p in f["lm5"]] if f.get("lm5") is not None else None} for f in m.detect(img)])
    return out


def sample_boxes(path: str, samples: int, detector) -> List[List[List[float]]]:
    """Face boxes [x1,y1,x2,y2] per sampled frame (see sample_faces)."""
    return [[f["box"] for f in frame] for frame in sample_faces(path, samples, detector)]


def evaluate_faces(per_frame: List[List[List[float]]], expected: int, width: int, min_face_px: Optional[int] = None) -> Dict:
    """Pure rules on detected boxes (no model needed): see the module docstring."""
    if expected not in (1, 2):
        raise ValueError("expected faces must be 1 or 2")
    n = len(per_frame)
    ck: List[Dict] = []
    if n == 0:
        return {"faces": "fail", "frames_sampled": 0, "counts": {}, "checks": [_chk("frames_readable", "fail", "no frame could be sampled")]}
    counts: Dict[int, int] = {}
    for boxes in per_frame:
        counts[len(boxes)] = counts.get(len(boxes), 0) + 1
    exact = [b for b in per_frame if len(b) == expected]
    ratio = len(exact) / n
    ck.append(_chk("face_count", "pass" if ratio >= FACE_RATIO else "fail",
                   "%d of %d sampled frames show exactly %d face(s) (need >= %d%%); histogram %s" % (len(exact), n, expected, int(FACE_RATIO * 100), dict(sorted(counts.items())))))
    if exact and min_face_px:
        smallest = sorted((min(b[3] - b[1] for b in boxes) for boxes in exact))
        med = smallest[len(smallest) // 2]
        ck.append(_chk("face_size", "pass" if med >= min_face_px else "fail", "median smallest face %.0f px high (need >= %d px)" % (med, min_face_px)))
    fails = [c for c in ck if c["status"] == "fail"]
    return {"faces": "fail" if fails else "pass", "frames_sampled": n, "counts": {str(k): v for k, v in sorted(counts.items())}, "checks": ck}


POSE_TURNED_SHARE = 0.5      # advisory: at least half of the faces of the two-face frames are turned away from the camera


def evaluate_duo_pose(per_frame: List[List[Dict]]) -> List[Dict]:
    """ADVISORY check for two-person templates (never a failure, so `faces` and `suggested_validation` stay as they were): how many of the faces of the two-face frames are turned away from the camera.
    Measured with scripts/duo_face_tune.py (2026-12-10) on the project's duo templates: front-facing couch clip 0% turned, car clip 18%, the six profile / kiss clips 62% to 100%. A turned face is the case
    where FaceFusion's default reference-face selection (reference frame 0, distance 0.3) skips a dancer's face in a large share of the frames. No landmarks (fake detector) = no check."""
    faces = [f for fr in per_frame if len(fr) == 2 for f in fr]
    if not faces or any(f.get("lm5") is None for f in faces):
        return []
    turned = sum(1 for f in faces if face_yaw(f["lm5"]) >= FRONTAL_YAW)
    share = turned / len(faces)
    warn = share >= POSE_TURNED_SHARE
    detail = "%d of %d faces in the two-face frames are turned away from the camera (%.0f%%, head-turn proxy >= %.2f)" % (turned, len(faces), 100 * share, FRONTAL_YAW)
    if warn:
        detail += ("; the default duo face selection can skip such a face in many frames: run scripts/duo_face_tune.py on this template and use its face_slots / selection mode "
                   "(docs/DUO_TEMPLATES.md section 7)")
    return [_chk("duo_pose", "warn" if warn else "pass", detail)]


def face_report(path: str, expected: int, min_face_px: Optional[int], width: int, samples: int = 12, detector=None) -> Dict:
    reason = refuse_reason(path)
    if reason:
        raise ValueError("REFUSED %s: %s" % (path, reason))
    try:
        det = detector or load_detector()
    except FaceUnavailable as e:
        return {"faces": "unavailable", "reason": str(e), "checks": []}
    per_frame = sample_faces(path, samples, det)
    rep = evaluate_faces([[f["box"] for f in fr] for fr in per_frame], expected, width, min_face_px)
    if expected == 2 and rep["frames_sampled"]:
        rep["checks"] = rep["checks"] + evaluate_duo_pose(per_frame)       # advisory only: rep["faces"] was decided above and is not touched
    return rep


# ------------------------------------------------------------------ whole file / catalogue
def validate_file(path: str, expected_faces: Optional[int], min_face_px: Optional[int] = None, entry: Optional[dict] = None, samples: int = 12, detector=None) -> Dict:
    rep = technical_report(path, entry)
    if expected_faces is None:
        rep["face_check"] = {"faces": "not_run", "checks": []}
    elif rep["technical"] == "fail" and not rep["info"]["readable"]:
        rep["face_check"] = {"faces": "not_run", "reason": "file unreadable", "checks": []}
    else:
        rep["face_check"] = face_report(path, expected_faces, min_face_px, rep["info"]["width"], samples, detector)
    fc = rep["face_check"]["faces"]
    rep["suggested_validation"] = {"technical": rep["technical"], "faces": fc if fc in ("pass", "fail") else "not_run"}      # a PROPOSAL: never written to the catalogue
    return rep


def validate_catalogue(doc: dict, files_root: str, samples: int = 12, detector=None) -> List[Dict]:
    out = []
    for e in doc["templates"]:
        f = e.get("file")
        row = {"id": e["id"], "category": e["category"], "faces_expected": e["faces"], "rights_status": C.rights_status(e), "release_active": e["release"]["active"]}
        if f is None:
            row.update(status="no_file", note="needs a source file (nothing to validate)")
        else:
            p = os.path.join(files_root, *f["path"].replace("\\", "/").split("/"))
            try:
                row.update(status="validated", report=validate_file(p, e["faces"], e["target"].get("min_face_px"), e, samples, detector))
            except ValueError as err:
                row.update(status="refused", note=str(err))
        out.append(row)
    return out


def render_markdown(rows: List[Dict]) -> str:
    L = ["# Catalogue technical validation (generated)", "", "**Technical validation only.** " + RIGHTS_NOTE, "",
         "| id | category | file | technical | faces | tier | rights note (informational) | note |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if r["status"] != "validated":
            L.append("| %s | %s | %s | - | - | - | %s | %s |" % (r["id"], r["category"], r["status"], r["rights_status"], r.get("note", "")))
            continue
        rep = r["report"]
        L.append("| %s | %s | %s | %s | %s | %s | %s | %s |" % (r["id"], r["category"], rep["file"], rep["technical"], rep["face_check"]["faces"], rep["resolution_tier"], r["rights_status"],
                                                             ", ".join(rep["failures"]) or "-"))
    return "\n".join(L) + "\n"


def render_text(rep: Dict) -> str:
    L = ["%s: TECHNICAL %s | faces %s | tier %s (720p=%s, 1080p=%s)" % (rep["file"], rep["technical"].upper(), rep["face_check"]["faces"], rep["resolution_tier"], rep["meets_720p"], rep["meets_1080p"])]
    for c in rep["checks"] + rep["face_check"].get("checks", []):
        L.append("  [%-4s] %-26s %s" % (c["status"].upper(), c["name"], c["detail"]))
    if rep["face_check"].get("reason"):
        L.append("  faces: %s" % rep["face_check"]["reason"])
    L.append("  rights: " + rep["rights"])
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--file")
    ap.add_argument("--faces", type=int, choices=(1, 2), help="expected number of faces (omit with --file to skip the face check)")
    ap.add_argument("--min-face-px", type=int)
    ap.add_argument("--no-faces", action="store_true")
    ap.add_argument("--catalogue", nargs="?", const=os.path.join(REPO, "catalogue", "catalogue.json"))
    ap.add_argument("--files-root", default=os.path.join(REPO, "templates"))
    ap.add_argument("--samples", type=int, default=12)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--write", action="store_true", help="write validation.json + VALIDATION.md into --out-dir (default: print only)")
    ap.add_argument("--out-dir", default=os.path.join(REPO, "out", "catalogue", "validation"))
    a = ap.parse_args(argv)
    if bool(a.file) == bool(a.catalogue):
        print("give exactly one of --file or --catalogue")
        return 2
    try:
        if a.file:
            rep = validate_file(a.file, None if a.no_faces else a.faces, a.min_face_px, None, a.samples)
            print(json.dumps(rep, indent=2) if a.json else render_text(rep))
            return 0 if rep["technical"] == "pass" and rep["face_check"]["faces"] in ("pass", "not_run", "unavailable") else 1
        import catalogue_build as B
        out_dir = B.safe_out_dir(a.out_dir)
        doc = C.load(a.catalogue)
        C.check_catalogue(doc, a.files_root)
        rows = validate_catalogue(doc, a.files_root, a.samples)
    except ValueError as e:
        print(str(e))
        return 2
    except C.CatalogueError as e:
        print("REFUSED: " + "; ".join(e.problems))
        return 2
    md = render_markdown(rows)
    print(md)
    bad = [r for r in rows if r["status"] == "validated" and (r["report"]["technical"] == "fail" or r["report"]["face_check"]["faces"] == "fail")]
    print("%d entries: %d validated, %d without a file, %d failing | catalogue.json NOT modified" % (len(rows), sum(r["status"] == "validated" for r in rows), sum(r["status"] == "no_file" for r in rows), len(bad)))
    if a.write:
        os.makedirs(out_dir, exist_ok=True)
        with open(os.path.join(out_dir, "validation.json"), "w", encoding="utf-8", newline="\n") as fh:
            json.dump(rows, fh, indent=2)
        with open(os.path.join(out_dir, "VALIDATION.md"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(md)
        print("written to %s" % out_dir)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
