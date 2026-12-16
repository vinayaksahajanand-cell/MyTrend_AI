"""Template registry: one JSON entry per template; the worker refuses a template whose file hash differs or whose duration exceeds the limit.
Mask setting per template (owner decision 2026-11-30): "occlusion" = box + occlusion mask (needs xseg_1); "box" = box mask only; "region" (2026-12-14) = box + the face-region mask without
the lips (needs bisenet_resnet_34). An entry may also list `segments` (parts with their own settings); see worker.config.Segment."""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from .config import MASKS, MAX_SEGMENTS, Contact, ContactFile, Enhancer, FaceSlot, Limits, Segment
from .errors import Code, JobError

ID_RE = re.compile(r"^[a-z0-9_]{1,40}$")


@dataclass(frozen=True)
class Template:
    id: str
    file: str                 # path relative to files_root
    sha256: str
    frames: int
    fps: float
    width: int
    height: int
    mask: str                 # "occlusion" | "box" | "region" | "occlusion_many"
    active: bool = True
    face_map: Optional[str] = None
    note: str = ""
    label_region: Optional[Tuple[int, int, int, int]] = None   # (x, y, w, h) of the AI label baked into this template file (Option B); None = not baked
    faces: int = 1                                              # 1 = one person (the default, unchanged); 2 = a duo: TWO source photos, one per dancer
    face_slots: Optional[Tuple[FaceSlot, ...]] = None           # duo only: which face each photo goes on (default: left dancer = photo 1, right dancer = photo 2)
    mask_blur: Optional[float] = None                           # FaceFusion --face-mask-blur (0 to 1, steps of 0.05); None = FaceFusion's own 0.3, no flag (the default, unchanged command)
    mask_padding: Optional[Tuple[int, int, int, int]] = None    # FaceFusion --face-mask-padding top right bottom left (whole percents 0 to 100); None = no flag
    detector_score: Optional[float] = None                      # FaceFusion --face-detector-score (0.1 to 0.9, steps of 0.05): lower finds more turned faces, and more false ones; None = no flag (FaceFusion's 0.5)
    enhancer: Optional[Enhancer] = None                         # add FaceFusion's face enhancer (a two-person template runs it in both passes) (None = swapper only, the default and the unchanged command)
    segments: Optional[Tuple[Segment, ...]] = None              # parts of the template with their own settings (None = the whole clip is one part: the default and the unchanged command)

    @property
    def duration_s(self) -> float:
        return self.frames / self.fps

    def contact_files(self) -> Tuple[ContactFile, ...]:
        """Every matte file the parts of this template need (without duplicates, in order)."""
        seen, out = set(), []
        for seg in self.segments or ():
            for cf in (seg.contact.files() if seg.contact else ()):
                if cf.file not in seen:
                    seen.add(cf.file)
                    out.append(cf)
        return tuple(out)


ENHANCER_KEYS = {"model", "blend"}


def _step05(v, lo: float, hi: float, name: str) -> float:
    """A float FaceFusion accepts: a multiple of 0.05 between lo and hi (FaceFusion 3.9.2 choices.create_float_range(0.0, 1.0, 0.05)); anything else fails the render."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo - 1e-9 <= v <= hi + 1e-9 or abs(v * 20 - round(v * 20)) > 1e-6:
        raise ValueError("invalid %s: a multiple of 0.05 from %g to %g" % (name, lo, hi))
    return round(v * 20) / 20


def _parse_render_tuning(e: dict):
    """(mask_blur, mask_padding, detector_score) of a registry entry; each optional (absent = no flag, the unchanged command). Added 2026-12-11, NOT yet run on a GPU."""
    blur = e.get("mask_blur")
    blur = None if blur is None else _step05(blur, 0.0, 1.0, "mask_blur")
    pad = e.get("mask_padding")
    if pad is not None:
        if not isinstance(pad, list) or len(pad) != 4 or any(isinstance(x, bool) or not isinstance(x, int) or not 0 <= x <= 100 for x in pad):
            raise ValueError("invalid mask_padding: four whole numbers 0 to 100 (top, right, bottom, left)")
        pad = tuple(pad)
    score = e.get("detector_score")
    score = None if score is None else _step05(score, 0.1, 0.9, "detector_score")
    return blur, pad, score


def _parse_enhancer(e: dict, faces: int):
    """The optional `enhancer` entry of a registry template: {"model": "gfpgan_1.4", "blend": 1-100}. A two-person template runs it in BOTH passes (each pass enhances the face it just swapped; added 2026-12-11, NOT yet run on a GPU)."""
    raw = e.get("enhancer")
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) - ENHANCER_KEYS:
        raise ValueError("enhancer must be an object with only: model, blend")
    return Enhancer(**raw)


SLOT_KEYS = {"order", "position", "reference_frame", "distance", "mode"}
SEGMENT_KEYS = {"start", "end", "mask", "face_slots", "enhancer", "mask_blur", "mask_padding", "detector_score", "contact"}
CONTACT_KEYS = {"photo1", "matte_a", "matte_b"}
CONTACT_FILE_KEYS = {"file", "sha256"}


def _parse_contact(raw, faces: int):
    """The optional `contact` of a part: {"photo1": "A"|"B", "matte_a": {"file", "sha256"}, "matte_b": {...}}; only for a two-person template. null = none."""
    if raw is None:
        return None
    if faces != 2:
        raise ValueError("contact protection only belongs to a two-person template")
    if not isinstance(raw, dict) or set(raw) != CONTACT_KEYS:
        raise ValueError("contact must be an object with exactly: photo1, matte_a, matte_b")
    mattes = []
    for k in ("matte_a", "matte_b"):
        m = raw[k]
        if not isinstance(m, dict) or set(m) != CONTACT_FILE_KEYS:
            raise ValueError("contact %s must be an object with exactly: file, sha256" % k)
        mattes.append(ContactFile(file=m["file"], sha256=m["sha256"]))
    return Contact(photo1=raw["photo1"], matte_a=mattes[0], matte_b=mattes[1])


def _parse_segments(e: dict, faces: int, slots, mask: str, enhancer, blur, pad, score):
    """The optional `segments` list of a registry entry -> a tuple of Segment, or None. Each part lists start and end (end exclusive) and any of mask, face_slots, enhancer, mask_blur, mask_padding,
    detector_score; a key left out is INHERITED from the entry itself, a key set to null means "none" (no enhancer, FaceFusion's own value). The parts must cover the entry's frames exactly. An OLDER
    worker never looks at this key (it renders the whole clip with the entry's own settings), so this stays safe for a worker that has not been updated."""
    raw = e.get("segments")
    if raw is None:
        return None
    frames = int(e["frames"])
    if not isinstance(raw, list) or not 2 <= len(raw) <= MAX_SEGMENTS:
        raise ValueError("segments must be a list of 2 to %d parts" % MAX_SEGMENTS)
    out = []
    nxt = 0
    for i, s in enumerate(raw):
        if not isinstance(s, dict) or set(s) - SEGMENT_KEYS:
            raise ValueError("segment %d must be an object with only: %s" % (i + 1, ", ".join(sorted(SEGMENT_KEYS))))
        for k in ("start", "end"):
            if isinstance(s.get(k), bool) or not isinstance(s.get(k), int):
                raise ValueError("segment %d needs a whole number %s" % (i + 1, k))
        if s["start"] != nxt:
            raise ValueError("segment %d must start at frame %d (the parts must follow each other with no gap or overlap)" % (i + 1, nxt))
        nxt = s["end"]
        m = s.get("mask", mask)
        if m not in MASKS:
            raise ValueError("segment %d: invalid mask" % (i + 1))
        if "face_slots" in s:
            _, sslots = _parse_faces({"faces": faces, "face_slots": s["face_slots"]})
        else:
            sslots = slots
        if "enhancer" in s:
            enh = None if s["enhancer"] is None else _parse_enhancer({"enhancer": s["enhancer"]}, faces)
        else:
            enh = enhancer
        tune = {k: s[k] for k in ("mask_blur", "mask_padding", "detector_score") if k in s}
        b, p, sc = _parse_render_tuning(tune)
        out.append(Segment(start=s["start"], end=s["end"], mask=m, face_slots=sslots, enhancer=enh,
                           mask_blur=b if "mask_blur" in s else blur, mask_padding=p if "mask_padding" in s else pad, detector_score=sc if "detector_score" in s else score,
                           contact=_parse_contact(s.get("contact"), faces)))
    if nxt != frames:
        raise ValueError("the parts must end at the template's last frame (%d), the last part ends at %d" % (frames, nxt))
    return tuple(out)


def _parse_faces(e: dict):
    """(faces, face_slots) from a registry entry. A one-person entry (the default) must not carry slots; a duo gets the left/right default when it names none."""
    faces = e.get("faces", 1)
    if isinstance(faces, bool) or faces not in (1, 2):
        raise ValueError("faces must be 1 or 2")
    raw = e.get("face_slots")
    if faces == 1:
        if raw is not None:
            raise ValueError("face_slots only belong to a two-person template")
        return 1, None
    if raw is None:
        return 2, (FaceSlot(position=0), FaceSlot(position=1))
    if not isinstance(raw, list) or len(raw) != 2 or any(not isinstance(x, dict) or set(x) - SLOT_KEYS for x in raw):
        raise ValueError("face_slots must be a list of two objects with only: order, position, reference_frame, distance, mode")
    return 2, tuple(FaceSlot(**x) for x in raw)


class TemplateRegistry:
    def __init__(self, templates: Dict[str, Template], files_root: str, limits: Optional[Limits] = None) -> None:
        self.limits = limits or Limits()
        self.files_root = os.path.abspath(files_root)
        self._t = dict(templates)
        self._verified: Dict[str, Tuple[int, float]] = {}      # id -> (size, mtime) of the file when its hash was last checked
        for t in self._t.values():
            self._check_entry(t)

    def _check_entry(self, t: Template) -> None:
        if not ID_RE.fullmatch(t.id) or not re.fullmatch(r"[0-9a-f]{64}", t.sha256) or t.mask not in MASKS:
            raise ValueError("invalid template entry: %s" % t.id)
        if t.fps <= 0 or t.frames < 1 or t.width < 1 or t.height < 1:
            raise ValueError("invalid template numbers: %s" % t.id)
        if t.duration_s > self.limits.max_template_seconds + 1e-9:
            raise ValueError("template %s is %.2f s, the maximum is %.1f s" % (t.id, t.duration_s, self.limits.max_template_seconds))
        if t.faces not in (1, 2) or isinstance(t.faces, bool):
            raise ValueError("faces must be 1 or 2: %s" % t.id)
        if t.faces == 1 and t.face_slots is not None:
            raise ValueError("face_slots only belong to a two-person template: %s" % t.id)
        if t.faces == 2 and (t.face_slots is None or len(t.face_slots) != 2 or t.face_slots[0] == t.face_slots[1]):
            raise ValueError("a two-person template needs two different face slots: %s" % t.id)
        if t.segments is not None:
            if not 2 <= len(t.segments) <= MAX_SEGMENTS or t.segments[0].start != 0 or t.segments[-1].end != t.frames or any(a.end != b.start for a, b in zip(t.segments, t.segments[1:])):
                raise ValueError("the parts of a template must cover its frames exactly: %s" % t.id)
            if any((s.face_slots is None) != (t.faces == 1) for s in t.segments):
                raise ValueError("every part of a two-person template needs two face slots, and a one-person part none: %s" % t.id)
            if any(s.contact is not None for s in t.segments) and t.faces != 2:
                raise ValueError("contact protection only belongs to a two-person template: %s" % t.id)
        if t.label_region is not None:
            x, y, w, h = t.label_region
            if min(x, y) < 0 or min(w, h) < 1 or x + w > t.width or y + h > t.height:
                raise ValueError("label region outside the frame: %s" % t.id)
        if os.path.isabs(t.file) or ".." in t.file.replace("\\", "/").split("/"):
            raise ValueError("template file must be a relative path inside the files root: %s" % t.id)

    @classmethod
    def load(cls, json_path: str, files_root: str, limits: Optional[Limits] = None) -> "TemplateRegistry":
        with open(json_path, "r", encoding="utf-8") as fh:
            doc = json.load(fh)
        return cls.from_document(doc, files_root, limits)

    @classmethod
    def from_document(cls, doc: dict, files_root: str, limits: Optional[Limits] = None) -> "TemplateRegistry":
        items = {}
        for e in doc["templates"]:
            faces, slots = _parse_faces(e)
            blur, pad, score = _parse_render_tuning(e)
            enh = _parse_enhancer(e, faces)
            segs = _parse_segments(e, faces, slots, e["mask"], enh, blur, pad, score)
            t = Template(id=e["id"], file=e["file"], sha256=e["sha256"], frames=int(e["frames"]), fps=float(e["fps"]), width=int(e["width"]), height=int(e["height"]),
                         mask=e["mask"], active=bool(e.get("active", True)), face_map=e.get("face_map"), note=e.get("note", ""),
                         label_region=tuple(int(v) for v in e["label_region"]) if e.get("label_region") else None, faces=faces, face_slots=slots, enhancer=enh, mask_blur=blur, mask_padding=pad, detector_score=score, segments=segs)
            if t.id in items:
                raise ValueError("duplicate template id: " + t.id)
            items[t.id] = t
        return cls(items, files_root, limits)

    def active_templates(self):
        return [t for t in sorted(self._t.values(), key=lambda t: t.id) if t.active]

    def ids(self):
        return sorted(t.id for t in self._t.values() if t.active)

    def is_available(self, template_id: str) -> bool:
        t = self._t.get(template_id)
        return bool(t and t.active)

    def get(self, template_id: str) -> Template:
        t = self._t.get(template_id)
        if t is None or not t.active:
            raise JobError(Code.TEMPLATE_INVALID, "unknown or inactive template %r" % (template_id,))
        return t

    def path(self, t: Template) -> str:
        p = os.path.abspath(os.path.join(self.files_root, *t.file.replace("\\", "/").split("/")))
        if os.path.commonpath([self.files_root, p]) != self.files_root:
            raise JobError(Code.TEMPLATE_INVALID, "template path escapes the files root")
        return p

    def mark_verified(self, t: Template, size: int, mtime: float) -> None:
        """Record that this template's file was hash-checked (by the caller, e.g. the start-up template sync) while it had this size and mtime. The signature must be
        taken BEFORE the hashing started, so a file replaced during or after the check no longer matches and verify() hashes it again. Saves the second hashing pass
        of the first job after a cold start; it trusts nothing the old cache did not already trust (size and mtime)."""
        if t.id in self._t:
            self._verified[t.id] = (size, mtime)

    def verify_contact(self, t: Template) -> Dict[str, str]:
        """The matte files of a template with contact protection: hash each one (cached while its size and mtime stay the same) and return {file name: path}; {} when the template has none.
        JobError(TEMPLATE_INVALID) on any missing file or hash mismatch."""
        out: Dict[str, str] = {}
        for cf in t.contact_files():
            p = os.path.abspath(os.path.join(self.files_root, cf.file))
            if os.path.commonpath([self.files_root, p]) != self.files_root:
                raise JobError(Code.TEMPLATE_INVALID, "contact file path escapes the files root")
            try:
                st = os.stat(p)
            except OSError:
                raise JobError(Code.TEMPLATE_INVALID, "contact file missing: " + t.id)
            key = "contact:" + cf.file
            sig = (st.st_size, st.st_mtime)
            if self._verified.get(key) != sig:
                h = hashlib.sha256()
                with open(p, "rb") as fh:
                    for chunk in iter(lambda: fh.read(1 << 20), b""):
                        h.update(chunk)
                if h.hexdigest() != cf.sha256:
                    raise JobError(Code.TEMPLATE_INVALID, "contact file hash mismatch: " + t.id)
                self._verified[key] = sig
            out[cf.file] = p
        return out

    def verify(self, t: Template) -> str:
        """Hash the template file (cached while size and mtime stay the same) and return its path; JobError(TEMPLATE_INVALID) on any mismatch."""
        p = self.path(t)
        try:
            st = os.stat(p)
        except OSError:
            raise JobError(Code.TEMPLATE_INVALID, "template file missing: " + t.id)
        sig = (st.st_size, st.st_mtime)
        if self._verified.get(t.id) != sig:
            h = hashlib.sha256()
            with open(p, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            if h.hexdigest() != t.sha256:
                raise JobError(Code.TEMPLATE_INVALID, "template hash mismatch: " + t.id)
            self._verified[t.id] = sig
        return p
