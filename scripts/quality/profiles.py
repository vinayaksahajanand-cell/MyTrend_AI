"""Quality-setting PROFILES per template category, the REJECTED settings (so the system never proposes them again) and the batch settings-change PLAN. Pure logic (stdlib only).

Written 2026-12-18. Nothing here talks to a server or changes a template: it turns registry entries (+ optional template scans and render check results) into a PLAN. Applying a
plan to a live template is a separate step that needs the owner's approval; every plan item carries the exact admin API calls it would make (`calls`).

Rules this module follows
  1. PRESERVE what works. A template is only proposed for a change when (a) it carries a setting that is in the REJECTED list for its category, or (b) a render check FAILed.
     Everything else is KEEP (and "verify by one render" when nothing has been checked). Validated templates (VALIDATED) are never proposed for a change.
  2. One ladder per category: rung A is the first thing to try, B and C are tried only after the previous rung FAILed on a render check, and a rung that is already
     recorded as tried for that template (state history) is never proposed twice. After the last rung the item is NEEDS HUMAN.
  3. Evidence is written next to every rung and every rejection. Most of it comes from ONE template (rk_sunset_hug, one pair of photos): it is a starting point, not a proof.
"""
from __future__ import annotations

import json
from typing import Dict, List, Optional, Any

from quality_core import FAIL, NO_RENDER, PASS, REVIEW  # noqa: F401  (statuses are re-exported for callers)

CONTACT = ("duo_hug", "duo_kiss")
DUO = ("duo_apart", "duo_hug", "duo_kiss")
SHARE_BLOCKERS = ("profile_heavy", "small_face", "fast_motion", "long_contact", "face_loss_risk", "extra_faces")

# Templates whose settings are KNOWN to work (rendered on a real GPU and checked). The plan never changes them.
VALIDATED = {
    "rk_sunset_hug": "setting C (plain position, detector 0.15, Occlusion): real GPU renders 2026-12-17 and 2026-12-18; bad frames about 15 -> 1 (frame 172, repaired by the one-frame repair)",
}

# Evidence-backed REJECTIONS for two-person templates where the faces touch (hug / kiss).
REJECTED_CONTACT = [
    {"key": "mask=box", "test": lambda s: s["mask"] == "box", "why": "Box corrupts identity at the kiss: her face gets his beard and moustache (CPU still check 2026-12-16, rk_duo_sunset_hug_kiss frames 196 and 238)."},
    {"key": "mask=region", "test": lambda s: s["mask"] == "region", "why": "Region leaks the man's moustache onto the woman in VIDEO (CPU 71-frame excerpt 2026-12-16); the owner's rk_we_one render 2026-12-18 shows a stubble patch on her lower face through the kiss (by eye, 22 frames)."},
    {"key": "detector>=0.35", "test": lambda s: (s["detector_score"] is None) or s["detector_score"] >= 0.35, "why": "At 0.35 (and at the default 0.5) the second pass loses the man's face at the kiss, so his side is left unswapped or her face takes his (CPU 2026-12-17, rk_sunset_hug); 0.15 finds him."},
    {"key": "face_selection=default", "test": lambda s: s["face_selection"] == "default", "why": "The default selection follows a face by how it looks and breaks when a face turns sideways, which is what hugs and kisses do (docs/PRODUCTION_ADMIN.md, face selection); position keeps the photos on the left and right person."},
    {"key": "face_selection=reference", "test": lambda s: s["face_selection"] in ("reference", "position_reference"), "why": "A tight reference slot let his beard land on her on 15 frames of rk_sunset_hug (real GPU and CPU, 2026-12-17); plain position for both people did not."},
]
NOT_SETTINGS = [
    "Contact pack / mouth zone: NO-GO on rk_sunset_hug 2026-12-17 (removes the smear but costs the customer's identity on every frame of the kiss; best variant still missed both limits).",
    "Neighbour-blend repair (OUTPUT_REPAIR_FRAMES, global worker setting): fixes ONE isolated bad frame only, cannot fix stubble that lasts for many frames.",
]

PROFILES: Dict[str, dict] = {
    "solo": {
        "summary": "One person. The owner reports solo templates working fine, so the default is KEEP; a ladder only starts after a render check FAILs.",
        "default_action": "keep",
        "ladder": [
            {"rung": "A", "settings": None, "why": "keep the current settings (solo templates work today)"},
            {"rung": "B", "settings": {"mask": "occlusion"}, "why": "Occlusion keeps hands and objects in front of the face (not yet seen on a solo failure)"},
            {"rung": "C", "settings": {"mask": "occlusion", "detector_score": 0.3}, "why": "a lower detector score finds more turned faces (and more false ones); admin range 0.1-0.9"},
        ],
    },
    "duo_apart": {
        "summary": "Two people who do not touch. Position selection keeps photo 1 on the left person and photo 2 on the right person even when a face turns.",
        "default_action": "keep",
        "ladder": [
            {"rung": "A", "settings": {"mask": "occlusion", "face_selection": "position"}, "why": "all masks were clean on the rk_sunset_hug frames without contact (CPU 2026-12-16); position avoids photo mix-ups"},
            {"rung": "B", "settings": {"mask": "occlusion", "face_selection": "position", "detector_score": 0.3}, "why": "finds turned faces"},
            {"rung": "C", "settings": {"mask": "occlusion_many", "face_selection": "position", "detector_score": 0.3}, "why": "hands with motion blur across a face (optional mask, never the default)"},
        ],
    },
    "duo_hug": {
        "summary": "Two people whose faces touch for part of the clip (hug, slow dance). Same family of settings as the validated rk_sunset_hug.",
        "default_action": "keep_unless_rejected",
        "ladder": [
            {"rung": "A", "settings": {"mask": "occlusion", "detector_score": 0.15, "face_selection": "position"}, "why": "rk_sunset_hug setting C: bad frames about 15 -> 1 on a real GPU render (one template, one pair of photos)"},
            {"rung": "B", "settings": {"mask": "occlusion_many", "detector_score": 0.15, "face_selection": "position"}, "why": "helps only motion-blurred hands (-72 % leak vs -19 % on a sharp hand, 2026-12-16); optional, not seen on a kiss"},
            {"rung": "C", "settings": {"parts": "separate part for the contact frames"}, "why": "its own face selection / mask for the contact frames; frame ranges come from the scan (needs a person to approve the ranges)"},
        ],
    },
    "duo_kiss": {
        "summary": "Two people kissing: faces overlap for a long time. The hardest category; the system never proposes the rejected settings below.",
        "default_action": "keep_unless_rejected",
        "ladder": [
            {"rung": "A", "settings": {"mask": "occlusion", "detector_score": 0.15, "face_selection": "position"}, "why": "rk_sunset_hug setting C: bad frames about 15 -> 1 on a real GPU render (one template, one pair of photos); still not proven for a clip where the kiss lasts most of the video"},
            {"rung": "B", "settings": {"mask": "occlusion_many", "detector_score": 0.15, "face_selection": "position"}, "why": "helps only motion-blurred hands; optional"},
            {"rung": "C", "settings": {"parts": "separate part for the contact frames"}, "why": "its own settings for the contact frames; needs a person to approve the frame ranges"},
        ],
    },
    "group": {"summary": "Three or more people: the pipeline swaps one or two faces only.", "default_action": "human", "ladder": []},
    "unknown": {"summary": "The registry entry does not say how many people it has.", "default_action": "human", "ladder": []},
}

# Check thresholds per category on top of quality_core.DEFAULT_THRESHOLDS (initial values, see quality_core).
THRESHOLD_OVERRIDES: Dict[str, dict] = {
    "solo": {},
    "duo_apart": {},
    "duo_hug": {},
    "duo_kiss": {"identity_contact": {"pass": 0.80, "fail": 0.45}},
    "group": {},
    "unknown": {},
}


# ---------------------------------------------------------------------------------------------- current settings


def face_selection_kind(slots: Optional[List[dict]]) -> str:
    """default | position | reference | position_reference | mixed, read from a registry entry's face_slots (see web/lib/face_selection.ts)."""
    if not slots:
        return "default"
    has_ref = ["reference_frame" in s for s in slots]
    if not any(has_ref):
        return "position" if all(s.get("mode") == "position" for s in slots) else "mixed"
    if all(has_ref):
        return "position_reference" if slots[0].get("mode") == "position" else "reference"
    return "position_reference" if slots[0].get("mode") == "position" or "reference_frame" not in slots[0] else "mixed"


def current_settings(entry: dict) -> dict:
    """The settings of a registry entry in one flat shape: mask, detector_score (None = default 0.5), enhancer (None or blend), face_selection, parts (count)."""
    enh = entry.get("enhancer")
    return {"mask": entry.get("mask") or "box", "detector_score": entry.get("detector_score"), "enhancer": (enh or {}).get("blend") if isinstance(enh, dict) else None,
            "mask_blur": entry.get("mask_blur"), "mask_padding": entry.get("mask_padding"),
            "face_selection": face_selection_kind(entry.get("face_slots")) if entry.get("faces") == 2 else "n/a",
            "parts": len(entry.get("parts") or entry.get("segments") or [])}


def rejected_items(category: str, cur: dict) -> List[dict]:
    if category not in CONTACT:
        return []
    return [r for r in REJECTED_CONTACT if r["test"](cur)]


def rung_settings(category: str, rung: dict, cur: dict) -> Optional[dict]:
    """The full settings a rung would give this template (the rung's keys replace the current ones). None when the rung means 'keep'."""
    if rung["settings"] is None:
        return None
    new = dict(cur)
    new.update({k: v for k, v in rung["settings"].items()})
    return new


def same_settings(a: dict, b: dict, keys=("mask", "detector_score", "face_selection")) -> bool:
    return all(a.get(k) == b.get(k) for k in keys)


def calls_for(template_id: str, cur: dict, new: dict) -> List[dict]:
    """The admin API calls that would turn `cur` into `new` (a plan only describes them). Both need the owner token; nothing takes effect until Publish."""
    out = []
    # The endpoint REPLACES the whole set of render fields (web/lib/render_settings.ts parseRenderSettings): a field left out of the body is reset to its default. So the body
    # always carries EVERY published field, changed or not.
    rs = {"mask": new["mask"]}
    if new.get("mask_blur") is not None:
        rs["mask_blur"] = new["mask_blur"]
    if new.get("mask_padding") is not None:
        rs["mask_padding"] = new["mask_padding"]
    if new.get("detector_score") is not None:
        rs["detector_score"] = new["detector_score"]
    if new.get("enhancer"):
        rs["enhancer"] = {"model": "gfpgan_1.4", "blend": new["enhancer"]}
    if any(cur.get(k) != new.get(k) for k in ("mask", "detector_score", "enhancer", "mask_blur", "mask_padding")):
        out.append({"method": "POST", "path": "/v1/admin/templates/%s/render-settings" % template_id, "body": rs,
                    "note": "the endpoint replaces ALL render fields; this body carries every published one"})
    if new.get("face_selection") not in (None, "n/a") and cur.get("face_selection") != new.get("face_selection") and new["face_selection"] in ("position", "default"):
        out.append({"method": "POST", "path": "/v1/admin/templates/%s/face-selection" % template_id, "body": {"mode": new["face_selection"]}})
    if out:
        out.append({"method": "POST", "path": "/v1/admin/templates/%s/publish" % template_id, "body": {}, "note": "makes the change live; use 'Publish again' for a live template"})
    return out


# ---------------------------------------------------------------------------------------------- detector floor
# Chooses a detector score for a hug / kiss template from the scanned score distributions of its genuine and its false face detections (quality_core.detection_stats).
# ADVISORY ONLY: it feeds the settings plan. Nothing here runs in the render pipeline, nothing waits on it, and no missing or malformed scan data can make a render fail:
# without data the decision is "NO DATA" and the published settings stay as they are.
DETECTOR_GRID = (0.15, 0.20, 0.25, 0.30, 0.35, 0.40, 0.45)   # admin step 0.05 (web/lib/render_settings.ts); the rejected list below removes 0.35 and above for hug / kiss
PUBLISHED_DEFAULT_DETECTOR = 0.5   # FaceFusion's default when a template publishes no detector_score (web/lib/render_settings.ts)
DETECTOR_VALIDATED = 0.15     # the only score proven on a real GPU render (rk_sunset_hug, 2026-12-17 and 2026-12-18). Every higher score is an UNVALIDATED candidate.
FALSE_MARGIN = 0.05           # a threshold must sit this far above the upper bound of the false-detection scores (rk_we_one: one false face scored 0.19-0.28 between frames)
FALSE_FEW = 0.10              # extra allowance when fewer than MIN_FALSE_SAMPLES false detections describe the spread
MIN_FALSE_SAMPLES = 3
PASS2_FACTOR = 0.78           # a genuine face's score can fall in the second pass: p10 of (pass-1 output score / template score) for the weaker face of rk_sunset_hug, frames 165-205, CPU (min 0.44, p10 0.78, median 0.92). One clip, one pair of photos.
MIN_SCANNED_FRAMES = 12       # fewer scanned frames cannot describe a score distribution
SAMPLING_ALLOWANCE = 0.18     # a scan that skips frames misses the weak end: rk_sunset_hug's weaker face is 0.25 on every frame but 0.43 on every 4th frame. Taken off the sampled
                              # minimum whenever frames were skipped (one clip; with it the 4th-frame scan gives the same limit as the every-frame scan). Rescan at stride 1 to remove it.


def _detector_rejected(t: float) -> Optional[dict]:
    """The evidence-backed rejection (if any) that applies to detector score t on a hug / kiss template."""
    for r in REJECTED_CONTACT:
        if r["key"].startswith("detector") and r["test"]({"mask": None, "face_selection": None, "detector_score": t}):
            return r
    return None


def _score_limits(stats: dict) -> tuple:
    """(sampling allowance, genuine-face limit, false-detection upper bound or None, threshold needed above it or None) for one template's scan."""
    g, ex = stats["genuine"], stats["extras"]
    allow = SAMPLING_ALLOWANCE if stats.get("stride", 1) > 1 else 0.0
    cap = max(g["min"] - allow, 0.0) * PASS2_FACTOR
    if ex["n"] == 0:
        return allow, cap, None, None
    hi = ex["max"] if ex["n"] < MIN_FALSE_SAMPLES else max(ex["max"], ex["mean"] + 2 * ex["sd"])
    if ex["n"] < MIN_FALSE_SAMPLES:
        hi += FALSE_FEW
    return allow, cap, hi, hi + FALSE_MARGIN


def published_detector_check(stats: Optional[dict], score: Optional[float]) -> dict:
    """Do the data rules (margin above the false detections, under the genuine-face limit) support the detector score that is PUBLISHED now (None = the default 0.5)?
    The rejected range is NOT applied here: it is what is live. Used to decide whether a mask-only change can leave the detector alone."""
    out = {"score": PUBLISHED_DEFAULT_DETECTOR if score is None else score, "ok": False, "margin_ok": False, "genuine_ok": False, "spare_false": None, "spare_genuine": None}
    try:
        if not stats or stats.get("frames", 0) < MIN_SCANNED_FRAMES:
            return out
        _, cap, _, need = _score_limits(stats)
        s = out["score"]
        out["margin_ok"] = need is None or s >= need - 1e-9
        out["genuine_ok"] = s <= cap + 1e-9
        out["spare_false"] = None if need is None else round(s - need, 3)
        out["spare_genuine"] = round(cap - s, 3)
        out["ok"] = out["margin_ok"] and out["genuine_ok"]
        return out
    except (KeyError, TypeError, ValueError, ZeroDivisionError, IndexError, AttributeError):
        return out


def detector_decision(stats: Optional[dict], category: str, history: Optional[List[dict]] = None) -> dict:
    """status: SAFE (0.15, the validated score), UNVALIDATED CANDIDATE (a higher score that clears every rule but was never proven on a render), NO SAFE THRESHOLD (keep the
    published settings and ask for administrative review) or NO DATA. A score is chosen only if ALL of these hold, lowest first:
      1. it is not in the rejected range for hug / kiss (>= 0.35: the second pass loses the man's face at the kiss on rk_sunset_hug) and did not FAIL a render before;
      2. it sits at least FALSE_MARGIN above the upper bound of the false-detection scores, taken from the whole distribution:
         max(highest, mean + 2 sd) with 3 or more samples, highest + FALSE_FEW with fewer (no false detection seen = no constraint);
      3. it is at most PASS2_FACTOR x the weakest genuine face, so genuine faces are not lost when their score drops in the second pass."""
    out: Dict[str, Any] = {"status": "NO DATA", "score": None, "validated": False, "reasons": [], "candidates": [], "evidence": {}}
    try:
        if category not in CONTACT:
            out["reasons"].append("not evaluated: the detector rule covers hug and kiss templates only")
            return out
        if not stats or stats.get("frames", 0) < MIN_SCANNED_FRAMES:
            out["reasons"].append("not evaluated: no template scan (or fewer than %d scanned frames), so the score distribution is unknown; "
                                  "this never affects a render and the published settings stay as they are" % MIN_SCANNED_FRAMES)
            return out
        g, ex = stats["genuine"], stats["extras"]
        allow, cap, hi, need = _score_limits(stats)
        tried_bad = {h["settings"].get("detector_score") for h in (history or []) if h.get("verdict") == FAIL and h.get("settings")}
        out["evidence"] = {"scanned_frames": stats["frames"], "scan_stride": stats.get("stride", 1), "sampling_allowance": allow, "genuine_min": g["min"], "genuine_p05": g["p05"], "genuine_median": g["median"], "pass2_limit": round(cap, 3),
                           "false_n": ex["n"], "false_frames": ex["frames"], "false_max": ex["max"], "false_mean": ex["mean"], "false_sd": ex["sd"],
                           "false_upper_bound": None if hi is None else round(hi, 3), "needed_threshold": None if need is None else round(need, 3)}
        chosen = None
        for t in DETECTOR_GRID:
            rej = _detector_rejected(t)
            left = sum(1 for s in ex["scores"] if s >= t)
            c = {"score": t, "false_excluded": ex["n"] - left, "false_left": left, "margin_ok": need is None or t >= need - 1e-9, "genuine_ok": t <= cap + 1e-9,
                 "rejected": rej["key"] if rej else None, "tried_failed": t in tried_bad}
            if rej:
                c["verdict"] = "rejected (%s)" % rej["key"]
            elif c["tried_failed"]:
                c["verdict"] = "failed an earlier render"
            elif not c["margin_ok"]:
                c["verdict"] = "too close to the false detections (needs at least %.2f)" % need
            elif not c["genuine_ok"]:
                c["verdict"] = "above the genuine-face limit %.2f" % cap
            else:
                c["verdict"] = "clears every rule"
                if chosen is None:
                    chosen = t
            out["candidates"].append(c)
        if chosen is None:
            out["status"] = "NO SAFE THRESHOLD"
            if ex["n"]:
                lo_hi = "%.2f" % ex["max"] if "%.2f" % min(ex["scores"]) == "%.2f" % ex["max"] else "%.2f-%.2f" % (min(ex["scores"]), ex["max"])
                out["reasons"].append("%d false detection(s) scored %s on frames %s (upper bound %.2f, so a threshold of at least %.2f is needed); the genuine faces scored down to %.2f "
                                      "(limit %.2f after the pass-2 drop%s)" % (ex["n"], lo_hi, ex["frames"][:8], hi, need, g["min"], cap,
                                                                                   " and the sampling allowance" if allow else ""))
                allowed = [c for c in out["candidates"] if not c["rejected"] and not c["tried_failed"] and c["genuine_ok"]]
                best = allowed[-1] if allowed else None
                if best and best["false_left"] == 0:
                    out["reasons"].append("the highest allowed score, %.2f, would exclude all %d observed false detections but leaves only %.3f above their upper bound (%.2f needed): "
                                          "an UNVALIDATED candidate to try by hand, not a recommendation" % (best["score"], ex["n"], best["score"] - hi, FALSE_MARGIN))
                elif best is None:
                    out["reasons"].append("no score in the allowed range passes the genuine-face limit")
            else:
                out["reasons"].append("the genuine faces scored down to %.2f, so even %.2f is above the limit after the pass-2 drop%s (%.2f)" % (
                    g["min"], DETECTOR_VALIDATED, " and the sampling allowance" if allow else "", cap))
            return out
        out["score"] = chosen
        if chosen == DETECTOR_VALIDATED:
            out["status"], out["validated"] = "SAFE", True
            out["reasons"].append("detector %.2f: %s; the weakest genuine face scored %.2f (limit after the pass-2 drop %.2f)" % (
                chosen, "no false detection scored %.2f or more on %d scanned frames" % (DETECTOR_VALIDATED, stats["frames"]) if ex["n"] == 0 else "all false detections are excluded", g["min"], cap))
        else:
            out["status"] = "UNVALIDATED CANDIDATE"
            out["reasons"].append("detector %.2f: excludes all %d observed false detections (upper bound %.2f, margin %.2f) and stays under the genuine-face limit %.2f; "
                                  "UNVALIDATED - only %.2f has been proven on a real render, so check it with one render before keeping it" % (chosen, ex["n"], hi, FALSE_MARGIN, cap, DETECTOR_VALIDATED))
        return out
    except (KeyError, TypeError, ValueError, ZeroDivisionError, IndexError, AttributeError) as e:   # scan data is advisory: a malformed value must never raise out of a report
        return {"status": "NO DATA", "score": None, "validated": False, "reasons": ["not evaluated: unreadable scan data (%s); the published settings stay as they are" % type(e).__name__],
                "candidates": [], "evidence": {}}


def _apply_detector(item: dict, new: Optional[dict]) -> Optional[dict]:
    """Applies the detector decision to a proposed settings dict. Returns None when there is no safe threshold: the item then becomes KEEP + administrative review."""
    dec = item.get("detector")
    if not dec or new is None:
        return new
    if dec["status"] == "NO SAFE THRESHOLD":
        item.update(action="KEEP", target=None, calls=[], admin_review=True)
        item["reasons"] += ["ADMINISTRATIVE REVIEW: no safe detector score for this template, so the existing published settings are kept and nothing is proposed"] + dec["reasons"]
        return None
    if dec["status"] in ("SAFE", "UNVALIDATED CANDIDATE") and dec["score"] is not None and "detector_score" in new:
        new = dict(new, detector_score=dec["score"])
        item["reasons"].append("detector floor: " + dec["reasons"][0])
        if dec["status"] == "UNVALIDATED CANDIDATE":
            item["unvalidated"] = True
            item["exceptions"].append("detector %.2f is an unvalidated candidate (one render check needed before it is kept)" % dec["score"])
    return new


def _mask_only(item: dict, entry: dict, cur: dict, cat: str, rej: List[dict], stats: Optional[dict]) -> None:
    """Called when rung A cannot be applied because there is no safe detector score. Turns the KEEP into an UNVALIDATED mask-only CHANGE when ALL of these hold, else leaves
    KEEP + administrative review:
      1. the published MASK is itself rejected for this category (box / region: evidence on file) and rung A's mask differs from it;
      2. the data rules support the PUBLISHED detector score as it stands (margin above the false detections, under the genuine-face limit);
    The proposal keeps the published detector score, face selection, enhancer, blur and padding exactly. It is a plan only and always needs one render check."""
    prof = PROFILES.get(cat) or {}
    ladder = prof.get("ladder") or []
    target_mask = (ladder[0].get("settings") or {}).get("mask") if ladder else None
    bad_masks = [r for r in rej if r["key"].startswith("mask=")]
    if not target_mask:
        return
    if not bad_masks or cur["mask"] == target_mask:
        item["reasons"].append("no mask-only proposal: the published mask (%s) is not a rejected setting, so nothing on file supports changing it" % cur["mask"])
        return
    chk = published_detector_check(stats, cur["detector_score"])
    if not chk["ok"]:
        item["reasons"].append("no mask-only proposal: the data rules do not support the published detector score %.2f either (%s)" % (
            chk["score"], "false detections are not excluded with a margin" if not chk["margin_ok"] else "above the genuine-face limit"))
        return
    new = dict(cur, mask=target_mask)                                  # every other published setting stays exactly as it is
    item.update(action="CHANGE", target={"mask": target_mask, "detector_score": cur["detector_score"], "face_selection": cur["face_selection"]},
                calls=calls_for(item["id"], cur, new), unvalidated=True, render_check_required=True, admin_review=True)
    item["reasons"].append("MASK-ONLY PROPOSAL (UNVALIDATED): %s -> %s (%s); the published detector %.2f%s and face selection (%s) are kept unchanged" % (
        cur["mask"], target_mask, "; ".join(r["why"][:90] for r in bad_masks), chk["score"], " (the default)" if cur["detector_score"] is None else "", cur["face_selection"]))
    item["reasons"].append("the published detector is itself in the range rejected on rk_sunset_hug (where the man's face scored down to 0.25); it is kept because on THIS template the data support it "
                           "(margin %.3f above the false detections, %.3f under the genuine-face limit); that is an inference, not a render result" % (
                               chk["spare_false"] if chk["spare_false"] is not None else 0.0, chk["spare_genuine"]))
    item["exceptions"].append("mask-only proposal is unvalidated: ONE render check is required before the change is accepted")


# ---------------------------------------------------------------------------------------------- plan


def tried_keys(history: Optional[List[dict]]) -> set:
    return {json.dumps(h.get("settings"), sort_keys=True) for h in (history or [])}


NAME_ONLY = "proposal from the name and the registry only (no template scan on this PC)"


def plan_entry(entry: dict, cls: dict, render_status: Optional[str] = None, history: Optional[List[dict]] = None, scanned: bool = False,
               template_status: Optional[str] = None, detections: Optional[dict] = None) -> dict:
    """One plan item. action is one of KEEP, CHANGE, ESCALATE, HUMAN REVIEW, NEEDS HUMAN, each with the reasons and (for CHANGE / ESCALATE) the exact admin calls."""
    tid, cat = entry["id"], cls["category"]
    cur = current_settings(entry)
    prof = PROFILES.get(cat, PROFILES["unknown"])
    item = {"id": tid, "category": cat, "confidence": cls["confidence"], "flags": list(cls["flags"]), "current": cur, "action": "KEEP", "target": None, "reasons": [], "calls": [],
            "rejected": [], "share_group": None, "exceptions": [], "locked": tid in VALIDATED, "detector": None, "admin_review": False, "unvalidated": False, "render_check_required": False}
    if cat in CONTACT and entry.get("faces") == 2:
        item["detector"] = detector_decision(detections, cat, history)          # also shown for locked templates, as information
    rej = rejected_items(cat, cur)
    item["rejected"] = [{"key": r["key"], "why": r["why"]} for r in rej]

    if tid in VALIDATED:
        item["reasons"].append("VALIDATED, never changed by the plan: " + VALIDATED[tid])
        return item
    if prof["default_action"] == "human" or not prof["ladder"]:
        item.update(action="NEEDS HUMAN")
        item["reasons"].append(prof["summary"])
        item["exceptions"].append("no profile for this category")
        return item
    if render_status == PASS:
        item["reasons"].append("render check PASS: keep the settings as they are")
        return item
    if render_status == REVIEW:
        item.update(action="HUMAN REVIEW")
        item["reasons"].append("render check says NEEDS VISUAL REVIEW: look at the contact sheet before any change")
        return item

    if render_status == FAIL:
        done = tried_keys(history) | {json.dumps({k: cur[k] for k in ("mask", "detector_score", "face_selection")}, sort_keys=True)}
        for rung in prof["ladder"]:
            new = rung_settings(cat, rung, cur)
            if new is None or "parts" in (rung["settings"] or {}):
                if new is not None:
                    item.update(action="NEEDS HUMAN", target=rung["settings"])
                    item["reasons"].append("render check FAIL and rungs A-B are used up: rung %s (%s) needs a person to choose the frame ranges" % (rung["rung"], rung["why"]))
                    return item
                continue
            key = json.dumps({k: new[k] for k in ("mask", "detector_score", "face_selection")}, sort_keys=True)
            if key in done:
                continue
            new = _apply_detector(item, new)
            if new is None:
                return item
            item.update(action="ESCALATE", target={k: new[k] for k in ("mask", "detector_score", "face_selection")}, calls=calls_for(tid, cur, new))
            item["reasons"].append("render check FAIL: next untried rung %s - %s" % (rung["rung"], rung["why"]))
            return item
        item.update(action="NEEDS HUMAN")
        item["reasons"].append("render check FAIL and every rung of the %s ladder was already tried" % cat)
        return item

    # no render yet: change only what the evidence rejects
    if rej:
        rung = prof["ladder"][0]
        new = rung_settings(cat, rung, cur)
        new = _apply_detector(item, new)
        if new is None:
            if (item.get("detector") or {}).get("status") == "NO SAFE THRESHOLD":
                _mask_only(item, entry, cur, cat, rej, detections)
            return item
        item.update(action="CHANGE", target={k: new[k] for k in ("mask", "detector_score", "face_selection")}, calls=calls_for(tid, cur, new))
        item["reasons"] += ["carries a rejected setting: " + r["key"] for r in rej]
        item["reasons"].append("proposed: rung %s - %s" % (rung["rung"], rung["why"]))
        if cls["confidence"] != "measured" or not scanned:
            item["exceptions"].append(NAME_ONLY)
    else:
        item["reasons"].append("no rejected setting; keep it and verify by one render" if cat in CONTACT else "keep (nothing rejects it); verify by one render when convenient")
    if template_status == FAIL and render_status is None:
        # the template itself cannot be swapped properly (the people are found on under half of the scanned frames); a setting change cannot be judged without a render
        why = "template scan FAIL: both people are found on under half of the scanned frames - render once and read the result before trusting any setting"
        if item["action"] == "KEEP":
            item["action"] = "HUMAN REVIEW"
        item["reasons"].append(why)
    return item


def share_groups(items: List[dict]) -> dict:
    """Which templates can safely share one settings change and which need an exception.
    SHARED: a CHANGE/ESCALATE item with the same category and target, no flag in SHARE_BLOCKERS and measured.
    PROVISIONAL: the same, but only known from the name and the registry (the template file is not on this PC): one group, to be confirmed by a template scan or the first render before it is applied.
    EXCEPTIONS: every other changing item, with why."""
    groups: Dict[str, List[str]] = {}
    provisional: Dict[str, List[str]] = {}
    exceptions: List[dict] = []
    for it in items:
        if it["action"] not in ("CHANGE", "ESCALATE"):
            continue
        blockers = [f for f in it["flags"] if f in SHARE_BLOCKERS and not (f == "profile_heavy" and it["category"] in CONTACT)] + [e for e in it["exceptions"] if e != NAME_ONLY]   # turned faces are normal in a hug or kiss
        if blockers:
            exceptions.append({"id": it["id"], "category": it["category"], "target": it["target"], "why": blockers})
            continue
        key = it["category"] + " -> " + json.dumps(it["target"], sort_keys=True)
        (provisional if NAME_ONLY in it["exceptions"] else groups).setdefault(key, []).append(it["id"])
        it["share_group"] = key + (" (provisional)" if NAME_ONLY in it["exceptions"] else "")
    return {"groups": groups, "provisional": provisional, "exceptions": exceptions}
